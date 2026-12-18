"""Thin adapter between the eval framework and InsightBot.

It imports InsightBot's own prompt builders, intent classifier and Ollama
client, and duplicates none of their logic. Each target takes a case's
prompt_inputs dict and returns the raw answer as a str.

InsightBot is found at $INSIGHTBOT_PATH, which defaults to vendor/insightbot
(a clone of its GitHub main). The regression demo points it at a mutated copy.

Settings come from InsightBot's get_settings(), so OLLAMA_HOST and
OLLAMA_MODEL (default llama3.2:1b) are InsightBot's variables, not ours.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
INSIGHTBOT_PATH = Path(os.environ.get("INSIGHTBOT_PATH") or REPO_ROOT / "vendor" / "insightbot").resolve()

if not (INSIGHTBOT_PATH / "llm" / "prompts.py").is_file():
    raise ImportError(
        f"InsightBot not found at {INSIGHTBOT_PATH}. Clone it with "
        "`git clone --depth 1 https://github.com/mithileshkabadi/InsightBot vendor/insightbot` "
        "or set INSIGHTBOT_PATH."
    )
sys.path.insert(0, str(INSIGHTBOT_PATH))

from core.config import get_settings  # noqa: E402
from core.intent_service import classify_message  # noqa: E402
from llm.ollama_client import OllamaClient  # noqa: E402
from llm.prompts import build_attendance_answer_prompt, build_rag_prompt  # noqa: E402


def classify(inputs: dict[str, Any]) -> str:
    """Route a message through InsightBot's classifier (rules, then optional LLM fallback).

    inputs: message (str), use_llm (bool, default False). With use_llm False
    the LLM fallback returns at once without calling Ollama.

    `rag` is InsightBot's own routing flag: app/graph/nodes.classify_route
    sends rag -> RAG, any other known intent -> SQL, unknown -> fallback.
    """
    settings = dataclasses.replace(get_settings(), use_llm=bool(inputs.get("use_llm", False)))
    result = classify_message(inputs["message"], settings)
    return json.dumps(
        {
            "intent": result.get("intent"),
            "rag": bool(result.get("rag", False)),
            "classification_source": result.get("classification_source"),
            "confidence": result.get("confidence"),
            "params": result.get("params") or {},
        },
        default=str,
    )


def attendance_answer(inputs: dict[str, Any]) -> str:
    """Rewrite a SQL result into prose with InsightBot's attendance answer prompt.

    inputs: question (str), intent (str), sql_result (the query's `data` dict).
    """
    prompt = build_attendance_answer_prompt(inputs["question"], inputs["intent"], inputs["sql_result"])
    return _client().generate(prompt)


def rag_answer(inputs: dict[str, Any]) -> str:
    """Answer from retrieved summaries with InsightBot's RAG prompt.

    inputs: question (str), retrieved_context (list of {id, text, metadata}).
    """
    prompt = build_rag_prompt(inputs["question"], inputs["retrieved_context"])
    return _client().generate(prompt)


def _client() -> OllamaClient:
    settings = get_settings()
    return OllamaClient(settings.ollama_host, settings.ollama_model)


def _ollama_probe() -> tuple[bool, str]:
    """Ollama is reachable and InsightBot's model is pulled.

    InsightBot's own OllamaClient.health_check() only checks reachability.
    """
    settings = get_settings()
    host, model = settings.ollama_host.rstrip("/"), settings.ollama_model
    try:
        response = requests.get(f"{host}/api/tags", timeout=5)
        response.raise_for_status()
        models = response.json().get("models", [])
    except (requests.RequestException, ValueError) as exc:
        return False, f"Ollama not reachable at {host}: {exc}"
    names = {str(m.get(key)) for m in models for key in ("name", "model") if m.get(key)}
    if model in names or f"{model}:latest" in names:
        return True, f"{model} on {host}"
    return False, f"{model} not pulled on {host}"


DEPENDENCIES = {"ollama": _ollama_probe}
