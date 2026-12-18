"""Support-ticket triage: an example target with nothing in common with InsightBot.

It exists to prove the framework is reusable: its own prompt, its own Ollama
call over plain HTTP (stdlib only), and a JSON answer with category, priority
and summary. It runs with no framework changes.

Environment:
    TRIAGE_OLLAMA_HOST  default http://localhost:11434
    TRIAGE_MODEL        default llama3.2:3b
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

HOST = os.environ.get("TRIAGE_OLLAMA_HOST", "http://localhost:11434").rstrip("/")
MODEL = os.environ.get("TRIAGE_MODEL", "llama3.2:3b")

# Version 2. Version 1 listed the categories without definitions and said
# "using only facts and numbers that appear in it". The suite caught three
# deterministic failures with it (3 runs each, temperature 0): an account
# lockout filed as "billing", "urgent" put in the category field, and a
# computed "5 extra seats" (14 - 9) in a summary.
PROMPT = """You triage customer support tickets.
Return only a JSON object with exactly these keys:
  "category": exactly one of these values:
      "billing": charges, refunds, invoices, seats, prices
      "bug": errors, crashes, outages, something not working
      "account": logging in, passwords, locked accounts
      "feature_request": asking for something new
      "other": anything else
  "priority": exactly one of "low", "medium", "high", "urgent"
  "summary": one sentence restating the ticket. Copy every number exactly as the ticket writes it; never calculate new numbers.

Ticket:
{ticket}
"""


def triage(inputs: dict[str, Any]) -> str:
    body = {
        "model": MODEL,
        "prompt": PROMPT.format(ticket=inputs["ticket"]),
        "stream": False,
        "format": "json",
        "options": {"temperature": 0},
    }
    return _post("/api/generate", body, timeout=180)["response"]


def _post(path: str, body: dict | None, timeout: float) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(HOST + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def _ollama_probe() -> tuple[bool, str]:
    try:
        models = _post("/api/tags", None, timeout=5).get("models", [])
    except (OSError, ValueError) as exc:
        return False, f"Ollama not reachable at {HOST}: {exc}"
    names = {str(m.get(key)) for m in models for key in ("name", "model") if m.get(key)}
    if MODEL in names or f"{MODEL}:latest" in names:
        return True, f"{MODEL} on {HOST}"
    return False, f"{MODEL} not pulled on {HOST}"


DEPENDENCIES = {"ollama": _ollama_probe}
