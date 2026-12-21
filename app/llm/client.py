"""LLM clients. Any OpenAI-compatible endpoint works (Ollama, vLLM, llama.cpp server, free hosted tiers).

`RulesLLM` is a null client: the system runs fully offline with the deterministic Hinglish parser and
templates, which is also what the tests use.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import httpx

from app.config import get_settings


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
    base_url: str
    model: str
    api_key: str = "none"
    timeout_s: float = 20.0
    name: str = "openai_compat"

    def chat(self, system: str, user: str, json_mode: bool = False, temperature: float = 0.2) -> str | None:
        if "qwen3" in self.model.lower():
            system = system + "\n/no_think"   # Qwen3: skip the reasoning block for latency
        body = {"model": self.model, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            r = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions", json=body, timeout=self.timeout_s,
                           headers={"Authorization": f"Bearer {self.api_key}"})
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"] or ""
        except (httpx.HTTPError, KeyError, ValueError):
            return None
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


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
        return OpenAICompatLLM(s.llm_base_url, s.llm_model, s.llm_api_key, s.llm_timeout_s)
    return RulesLLM()
