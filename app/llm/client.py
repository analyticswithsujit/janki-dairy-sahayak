"""LLM clients. Any OpenAI-compatible endpoint works (Ollama, vLLM, llama.cpp server, free hosted tiers).

`RulesLLM` is a null client: the system runs fully offline with the deterministic Hinglish parser and
templates, which is also what the tests use.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class LLM(Protocol):
    name: str

    def chat(self, system: str, user: str, json_mode: bool = False, temperature: float = 0.2) -> str | None: ...


@dataclass
class RulesLLM:
    name: str = "rules"

    def chat(self, system: str, user: str, json_mode: bool = False, temperature: float = 0.2) -> str | None:
        return None  # callers fall back to rules/templates


@dataclass
class OpenAICompatLLM:
    """Retries transient failures (timeouts, connection errors, 429 and 5xx) with jittered backoff, inside one
    overall time budget, then returns None so the caller falls back to rules/templates. Every failure is
    logged with its kind, status and attempt, so a silent fall-back to rules shows up in the logs."""
    base_url: str
    model: str
    api_key: str = "none"
    timeout_s: float = 20.0
    max_retries: int = 2
    name: str = "openai_compat"
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    stats: dict = field(default_factory=lambda: {"calls": 0, "failures": 0, "retries": 0}, repr=False)

    def chat(self, system: str, user: str, json_mode: bool = False, temperature: float = 0.2) -> str | None:
        if "qwen3" in self.model.lower():
            system = system + "\n/no_think"   # Qwen3: skip the reasoning block for latency
        body = {"model": self.model, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if self.model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"   # short extraction and rewording: keep latency down
        self.stats["calls"] += 1
        deadline = time.monotonic() + self.timeout_s
        for attempt in range(self.max_retries + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                break
            kind, status, retry_after = None, None, None
            try:
                r = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions", json=body, timeout=remaining,
                               headers={"Authorization": f"Bearer {self.api_key}"})
                status = r.status_code
                if status in RETRY_STATUS:
                    kind = "http_retryable"
                    retry_after = r.headers.get("retry-after")
                else:
                    r.raise_for_status()
                    text = r.json()["choices"][0]["message"]["content"] or ""
                    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
            except (httpx.TimeoutException, httpx.TransportError) as e:
                kind = type(e).__name__
            except httpx.HTTPStatusError as e:
                kind = "http_error"           # 400/401/404...: retrying will not help
                try:                          # e.g. "model_not_found", "model_decommissioned"; never secrets
                    err = e.response.json().get("error", {})
                    kind = f"http_error:{err.get('code') or err.get('type') or ''}".rstrip(":")
                except (ValueError, AttributeError):
                    pass
            except (KeyError, IndexError, ValueError):
                kind = "bad_response"         # not an OpenAI-shaped reply
            log.warning("llm call failed", extra={"llm_model": self.model, "kind": kind, "status": status,
                                                  "attempt": attempt + 1})
            if kind.startswith("http_error") or kind == "bad_response" or attempt == self.max_retries:
                break
            backoff = min(float(retry_after) if retry_after and retry_after.isdigit() else 0.5 * 2 ** attempt, 4.0)
            backoff *= random.uniform(0.8, 1.2)  # noqa: S311 - jitter, not security
            if time.monotonic() + backoff >= deadline:
                break
            self.stats["retries"] += 1
            self.sleep(backoff)
        self.stats["failures"] += 1
        log.error("llm unavailable, falling back to rules/templates", extra={"llm_model": self.model})
        return None


def parse_json(text: str | None) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group())
    except json.JSONDecodeError:
        return None


@lru_cache
def get_llm() -> LLM:
    s = get_settings()
    if s.llm_provider == "openai_compat":
        key = s.llm_api_key
        if key in ("", "ollama") and s.llm_base_url.rstrip("/") == s.stt_base_url.rstrip("/") and s.stt_api_key:
            key = s.stt_api_key   # one free Groq key serves both speech-to-text and the LLM
        return OpenAICompatLLM(s.llm_base_url, s.llm_model, key, s.llm_timeout_s, s.llm_max_retries)
    return RulesLLM()
