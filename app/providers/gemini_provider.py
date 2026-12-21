from __future__ import annotations

import json

from app.providers.base import LLMProvider

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover
    genai = None  # type: ignore
    types = None  # type: ignore


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str = "", model: str = "gemini-2.5-flash") -> None:
        if genai is None:
            raise ImportError("google-genai is not installed. Run: pip install google-genai")
        self._api_key = api_key
        self._model = model
        self._client = None

    def _ensure_client(self):
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def is_ready(self) -> bool:
        return bool(self._api_key)

    def extract_invoice(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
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
        client = self._ensure_client()
        resp = client.models.generate_content(
            model=self._model,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                "Extract the invoice fields as JSON.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                temperature=0,
            ),
        )
        return resp.text or "{}"

    def chat(
        self,
        system_prompt: str,
        messages: list[dict],
        response_json: bool = False,
    ) -> str:
        contents = []
        for m in messages:
            role = "user" if m["role"] in ("user", "tool") else "model"
            text = m.get("content", "")
            if not isinstance(text, str):
                text = json.dumps(text)
            contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
        cfg = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0,
            response_mime_type="application/json" if response_json else "text/plain",
        )
        client = self._ensure_client()
        resp = client.models.generate_content(
            model=self._model,
            contents=contents,
            config=cfg,
        )
        return resp.text or ""
