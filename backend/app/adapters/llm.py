"""One small adapter for every LLM provider. Each returns (parsed_json, input_tokens, output_tokens).

Providers (LLM_PROVIDER):
  rules  - no LLM at all; the deterministic parsers are used (default, no key needed)
  openai - any OpenAI-compatible Chat Completions API (OpenAI, Groq, OpenRouter, vLLM, Ollama's /v1, ...)
  gemini - Google Gemini REST API (generateContent with a response schema)
  ollama - a local Ollama server (/api/chat with a JSON schema in "format")
All calls use temperature 0 and ask for JSON that matches a schema; the result is validated afterwards anyway.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

import httpx

from app.config import settings

log = logging.getLogger("supplyguard.llm")


class LLMError(Exception):
    pass


class LLMClient:
    name = "rules"
    enabled = False

    async def complete_json(self, system: str, user: str, schema: dict, schema_name: str) -> tuple[dict, int, int]:
        raise LLMError("no LLM configured (LLM_PROVIDER=rules)")

    async def close(self) -> None:
        pass


class _HTTPClient(LLMClient):
    enabled = True

    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.model = settings.llm_model
        if not self.model:
            raise LLMError(f"LLM_MODEL must be set for LLM_PROVIDER={self.name}")
        self.http = httpx.AsyncClient(timeout=settings.llm_timeout_s, transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    async def _post(self, url: str, body: dict, headers: Optional[dict] = None) -> dict:
        try:
            r = await self.http.post(url, json=body, headers=headers or {})
        except httpx.HTTPError as e:
            raise LLMError(f"{self.name} request failed: {e!r}") from e
        if r.status_code >= 400:
            raise LLMError(f"{self.name} returned HTTP {r.status_code}: {r.text[:300]}")
        return r.json()


def _parse(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"model did not return valid JSON: {text[:200]}") from e


class OpenAICompatibleClient(_HTTPClient):
    name = "openai"

    async def complete_json(self, system, user, schema, schema_name):
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": schema_name, "schema": schema, "strict": True}},
        }
        headers = {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}
        data = await self._post(settings.llm_base_url.rstrip("/") + "/chat/completions", body, headers)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"unexpected response shape: {str(data)[:200]}") from e
        usage = data.get("usage") or {}
        return _parse(content), int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


def _gemini_schema(schema):
    """Gemini's responseSchema takes an OpenAPI subset: drop keys it does not accept."""
    if isinstance(schema, dict):
        return {k: _gemini_schema(v) for k, v in schema.items() if k not in ("additionalProperties", "$schema")}
    if isinstance(schema, list):
        return [_gemini_schema(v) for v in schema]
    return schema


class GeminiClient(_HTTPClient):
    name = "gemini"

    async def complete_json(self, system, user, schema, schema_name):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "responseSchema": _gemini_schema(_nullable_to_gemini(schema))},
        }
        data = await self._post(url, body, {"x-goog-api-key": settings.llm_api_key})
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"unexpected response shape: {str(data)[:200]}") from e
        usage = data.get("usageMetadata") or {}
        return _parse(text), int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))


def _nullable_to_gemini(schema):
    """Turn {"type": ["string", "null"]} into {"type": "string", "nullable": true} for Gemini."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k == "type" and isinstance(v, list):
                types = [t for t in v if t != "null"]
                out["type"] = types[0] if types else "string"
                if "null" in v:
                    out["nullable"] = True
            else:
                out[k] = _nullable_to_gemini(v)
        return out
    if isinstance(schema, list):
        return [_nullable_to_gemini(v) for v in schema]
    return schema


class OllamaClient(_HTTPClient):
    name = "ollama"

    async def complete_json(self, system, user, schema, schema_name):
        body = {"model": self.model, "stream": False, "format": schema, "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        data = await self._post(settings.ollama_url.rstrip("/") + "/api/chat", body)
        try:
            text = data["message"]["content"]
        except KeyError as e:
            raise LLMError(f"unexpected response shape: {str(data)[:200]}") from e
        return _parse(text), int(data.get("prompt_eval_count", 0)), int(data.get("eval_count", 0))


def make_client(transport: Optional[httpx.AsyncBaseTransport] = None) -> LLMClient:
    provider = settings.llm_provider
    try:
        if provider == "openai":
            return OpenAICompatibleClient(transport)
        if provider == "gemini":
            return GeminiClient(transport)
        if provider == "ollama":
            return OllamaClient(transport)
    except LLMError as e:
        log.error("%s; falling back to rules", e)
    if provider not in ("rules", "", "none"):
        log.warning("LLM provider %r not available, using the rule-based extractor", provider)
    return LLMClient()
