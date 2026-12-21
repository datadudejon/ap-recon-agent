from __future__ import annotations

import base64

from app.providers.base import LLMProvider

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore


class OpenAICompatibleProvider(LLMProvider):
    """Works with OpenAI and any OpenAI-compatible endpoint (DeepSeek, Groq,
    OpenRouter, Ollama, …) — the endpoint is set purely by base_url + model."""

    name = "openai-compat"

    def __init__(
        self,
        api_key: str = "",
        model: str = "gpt-4o",
        base_url: str = "https://api.openai.com/v1",
    ) -> None:
        if OpenAI is None:
            raise ImportError("openai is not installed. Run: pip install openai")
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        self._client = None

    def _ensure_client(self):
        if self._client is None:
            self._client = OpenAI(api_key=self._api_key, base_url=self._base_url)
        return self._client

    def is_ready(self) -> bool:
        return bool(self._api_key)

    def extract_invoice(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        data_url = f"data:{mime_type};base64,{b64}"
        system = (
            "You are a document-understanding engine. Extract the following fields from the "
            "invoice image and return ONLY valid JSON (no markdown fences):\n"
            '{"vendor_name": str, "invoice_number": str, "invoice_date": "YYYY-MM-DD or null", '
            '"due_date": "YYYY-MM-DD or null", "po_number": "str or null", "currency": "str (e.g. NGN, USD)", '
            '"total_amount": float, "line_items": [{"description": str, "quantity": float, "unit_price": float, '
            '"line_total": float}], "extraction_confidence": "high|medium|low"}\n'
            "If a field is not present on the invoice use null or an empty string. "
            "Set extraction_confidence to 'low' if the image is blurry or hard to read."
        )
        resp = self._ensure_client().chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Extract the invoice fields as JSON."},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )
        return resp.choices[0].message.content or "{}"

    def chat(
        self,
        system_prompt: str,
        messages: list[dict],
        response_json: bool = False,
    ) -> str:
        kwargs: dict = {
            "model": self._model,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
            "temperature": 0,
        }
        if response_json:
            kwargs["response_format"] = {"type": "json_object"}
        resp = self._ensure_client().chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""
