import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler

import pytest

from eval_framework.checks import run_check
from eval_framework.checks.judge import OllamaJudge, build_prompt, parse_verdict, tally
from tests.conftest import FakeJudge, make_ctx

YES = "VERDICT: YES\nREASON: grounded in context"
NO = "VERDICT: NO\nREASON: invents a number"
JUNK = "I am not sure what you mean."


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("VERDICT: YES\nREASON: ok", True),
        ("verdict - no\nreason: bad", False),
        ("**VERDICT:** **YES**", True),
        ("Yes, the answer is fine.", True),
        ("  no. It invents numbers.", False),
        ("The verdict is unclear", None),
        ("VERDICT: YESTERDAY", None),
        ("", None),
    ],
)
def test_parse_verdict(reply, expected):
    assert parse_verdict(reply) is expected


@pytest.mark.parametrize(
    ("votes", "threshold", "verdict", "variance", "unstable"),
    [
        ([True, True, True], 0.25, True, 0.0, False),
        ([False, False, False], 0.25, False, 0.0, False),
        ([True, True, False], 0.25, True, 0.3333, True),  # any dissent at N=3 is unstable
        ([True, True, False], 0.4, True, 0.3333, False),
        ([True, False], 0.25, None, 0.5, True),  # tie: no strict majority
        ([True, True, False, False], 0.9, None, 0.5, True),  # tie even with a lax threshold
        ([True, True, None], 0.25, True, 0.3333, True),  # abstention counts against the majority
        ([True, None, None], 0.9, None, 0.6667, True),  # 1 of 3 is not a strict majority
        ([True, True, True, True, False], 0.25, True, 0.2, False),  # N=5 tolerates one dissent
        ([True, True, True, False, False], 0.25, True, 0.4, True),
    ],
)
def test_tally(votes, threshold, verdict, variance, unstable):
    result = tally(votes, threshold)
    assert result["verdict"] is verdict
    assert result["variance"] == variance
    assert result["unstable"] is unstable


def test_tally_needs_votes():
    with pytest.raises(ValueError):
        tally([], 0.25)


def judge(answer, replies, prompt_inputs=None, ctx_runs=3, **config):
    fake = FakeJudge(replies)
    ctx = make_ctx(prompt_inputs or {"question": "Q?", "context": "ctx"}, judge=fake, runs=ctx_runs)
    result = run_check(answer, {"type": "judge", "rubric": "Is it grounded?", **config}, ctx)
    return result, fake


def test_unanimous_yes_passes():
    result, fake = judge("ok", [YES])
    assert result.passed and not result.unstable
    assert result.variance == 0.0
    assert result.reason == "YES 3/3: grounded in context"
    assert len(fake.prompts) == 3


def test_unanimous_no_fails():
    result, _ = judge("bad", [NO])
    assert not result.passed and not result.unstable and result.reason.startswith("NO 3/3")


def test_split_vote_is_unstable():
    result, _ = judge("meh", [YES, YES, NO])
    assert result.unstable and result.passed  # majority verdict is kept for the record
    assert result.details["votes"] == ["YES", "YES", "NO"]
    assert "unstable" in result.reason


def test_unparseable_replies_are_abstentions():
    result, _ = judge("meh", [YES, JUNK, JUNK])
    assert result.unstable and not result.passed
    assert result.details["abstain"] == 2
    assert "unparseable 2" in result.reason


def test_runs_and_threshold_can_be_overridden_per_check():
    result, fake = judge("ok", [YES, YES, YES, YES, NO], ctx_runs=3, runs=5, unstable_threshold=0.25)
    assert len(fake.prompts) == 5
    assert result.passed and not result.unstable


def test_prompt_has_inputs_answer_and_rubric():
    _, fake = judge("THE ANSWER", [YES], prompt_inputs={"question": "Q?", "context": [{"text": "1,234"}]})
    prompt = fake.prompts[0]
    for section in ("INPUTS", "ASSISTANT ANSWER", "RUBRIC", "VERDICT: YES or NO"):
        assert section in prompt
    assert "THE ANSWER" in prompt and "Is it grounded?" in prompt and "1,234" in prompt


def test_include_inputs_selects_what_the_judge_sees():
    _, fake = judge("x", [YES], prompt_inputs={"question": "Q?", "secret": "HIDDEN"}, include_inputs=["question"])
    assert "HIDDEN" not in fake.prompts[0] and "Q?" in fake.prompts[0]
    _, fake = judge("x", [YES], include_inputs=[])
    assert "(none)" in fake.prompts[0]


def test_build_prompt_renders_non_string_inputs_as_json():
    prompt = build_prompt("a", "r", {"sql_result": {"total": 5}})
    assert 'sql_result: {"total": 5}' in prompt


@pytest.mark.parametrize(
    "config",
    [{"rubric": ""}, {"rubric": "ok", "runs": 0}, {"rubric": "ok", "include_inputs": ["missing"]}],
)
def test_bad_judge_config_is_an_error(config):
    ctx = make_ctx({"question": "Q"}, judge=FakeJudge())
    result = run_check("x", {"type": "judge", **config}, ctx)
    assert result.details.get("error") is True


def test_judge_backend_failure_is_an_error():
    class Broken(FakeJudge):
        def complete(self, prompt):
            raise TimeoutError("timed out")

    result = run_check("x", {"type": "judge", "rubric": "ok"}, make_ctx({}, judge=Broken()))
    assert result.details.get("error") is True and "TimeoutError" in result.reason


# ---------------------------------------------------------------- OllamaJudge over real HTTP


class _FakeOllama(BaseHTTPRequestHandler):
    models = [{"name": "llama3.2:3b", "model": "llama3.2:3b"}, {"name": "tiny:latest"}]
    last_body: dict = {}

    def do_GET(self):
        self._send({"models": self.models})

    def do_POST(self):
        _FakeOllama.last_body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._send({"response": "VERDICT: YES\nREASON: ok"})

    def _send(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def ollama_host():
    # TCPServer, not HTTPServer: HTTPServer's bind does a reverse DNS lookup that is slow on macOS.
    server = socketserver.TCPServer(("127.0.0.1", 0), _FakeOllama)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_ollama_judge_availability(ollama_host):
    assert OllamaJudge("llama3.2:3b", ollama_host).available()[0]
    assert OllamaJudge("tiny", ollama_host).available()[0]  # name:latest is accepted
    ok, detail = OllamaJudge("llama3.2:70b", ollama_host).available()
    assert not ok and detail == f"llama3.2:70b not pulled on {ollama_host}"


def test_ollama_judge_unreachable():
    ok, detail = OllamaJudge("x", "http://127.0.0.1:9").available()
    assert not ok and "not reachable" in detail


def test_ollama_judge_sends_temperature(ollama_host):
    reply = OllamaJudge("llama3.2:3b", ollama_host, temperature=0.7).complete("grade this")
    assert reply.startswith("VERDICT: YES")
    assert _FakeOllama.last_body["options"] == {"temperature": 0.7}
    assert _FakeOllama.last_body["stream"] is False
