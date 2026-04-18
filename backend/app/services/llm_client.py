from __future__ import annotations

import json
from typing import Any

from app.config import settings


class LLMClient:
    """OpenAI-compatible chat client."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout_seconds: int | None = None,
    ) -> None:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError(
                "openai package is not installed. Run `pip install -r requirements.txt` first."
            ) from exc

        api_key = api_key if api_key is not None else settings.llm_api_key
        base_url = base_url if base_url is not None else settings.llm_base_url
        model = model if model is not None else settings.llm_model_id
        temperature = temperature if temperature is not None else settings.llm_temperature
        max_tokens = max_tokens if max_tokens is not None else settings.llm_max_tokens
        timeout_seconds = timeout_seconds if timeout_seconds is not None else settings.llm_timeout_seconds

        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout_seconds,
        )
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    def chat_text(self, system_prompt: str, user_prompt: str) -> str:
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        return response.choices[0].message.content or ""

    def chat_text_with_meta(self, system_prompt: str, user_prompt: str) -> tuple[str, dict[str, Any]]:
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content or ""
        usage = getattr(response, "usage", None)
        usage_payload: dict[str, Any] = {}
        if usage:
            usage_payload = {
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
            }
        meta = {
            "request_id": getattr(response, "id", None),
            "model": getattr(response, "model", None),
            "usage": usage_payload,
        }
        return content, meta

    def chat_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        prompt = (
            f"{user_prompt}\n\n"
            "Return JSON only. Do not include markdown fences or extra text."
        )
        text = self.chat_text(system_prompt, prompt)
        return self._parse_json_object(text)

    def chat_json_with_meta(self, system_prompt: str, user_prompt: str) -> tuple[dict[str, Any], dict[str, Any]]:
        prompt = (
            f"{user_prompt}\n\n"
            "Return JSON only. Do not include markdown fences or extra text."
        )
        text, meta = self.chat_text_with_meta(system_prompt, prompt)
        return self._parse_json_object(text), meta

    @staticmethod
    def _parse_json_object(text: str) -> dict[str, Any]:
        """Best-effort JSON object parsing for noisy model outputs.

        Some providers prepend/append prose, code fences, or emit multiple JSON chunks.
        We parse the first valid JSON value and require it to be an object.
        """
        cleaned = (text or "").strip()
        if not cleaned:
            raise json.JSONDecodeError("empty response", cleaned, 0)

        # Fast path: strict JSON.
        try:
            payload = json.loads(cleaned)
            if not isinstance(payload, dict):
                raise ValueError(f"expected JSON object but got {type(payload).__name__}")
            return payload
        except Exception:
            pass

        # Remove common markdown code fences.
        fenced = cleaned
        if fenced.startswith("```"):
            lines = fenced.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            fenced = "\n".join(lines).strip()

        decoder = json.JSONDecoder()

        # Try from the beginning first (handles `Extra data` by consuming first JSON value).
        for candidate in (fenced, cleaned):
            if not candidate:
                continue
            try:
                obj, _end = decoder.raw_decode(candidate)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue

        # Scan for first plausible JSON start char and decode from there.
        for candidate in (fenced, cleaned):
            if not candidate:
                continue
            starts = [idx for idx, ch in enumerate(candidate) if ch in "{["]
            for start in starts:
                try:
                    obj, _end = decoder.raw_decode(candidate[start:])
                    if isinstance(obj, dict):
                        return obj
                except Exception:
                    continue

        # Raise original style error for caller fallback path.
        raise json.JSONDecodeError("no valid JSON object found", cleaned, 0)
