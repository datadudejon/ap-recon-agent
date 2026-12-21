from __future__ import annotations

from abc import ABC, abstractmethod


class LLMProvider(ABC):
    """Provider-agnostic interface for the two capabilities we need.

    1. extract_invoice  — vision: turn an invoice image into a JSON string.
    2. chat             — text in / text out (we drive the agent loop with
                          structured JSON actions, so no native function-calling
                          API is required — works identically on all providers).
    """

    name: str = "base"

    @abstractmethod
    def extract_invoice(self, image_bytes: bytes, mime_type: str = "image/png") -> str:
        """Return a JSON string describing the extracted invoice fields."""

    @abstractmethod
    def chat(
        self,
        system_prompt: str,
        messages: list[dict],
        response_json: bool = False,
    ) -> str:
        """Return the assistant's text response for a multi-turn conversation."""

    def is_ready(self) -> bool:
        return True


def _normalise_kind(provider: str) -> str:
    p = provider.strip().lower()
    if p == "gemini":
        return "gemini"
    # every other supported provider speaks the OpenAI-compatible protocol
    return "openai"


def make_provider(provider: str, api_key: str, model: str, base_url: str = "") -> LLMProvider:
    kind = _normalise_kind(provider)
    if kind == "gemini":
        from app.providers.gemini_provider import GeminiProvider

        return GeminiProvider(api_key=api_key, model=model)
    from app.providers.openai_provider import OpenAICompatibleProvider

    return OpenAICompatibleProvider(
        api_key=api_key, model=model, base_url=base_url or "https://api.openai.com/v1"
    )


def get_extraction_provider() -> LLMProvider:
    from app.config import settings

    return make_provider(
        settings.EXTRACTION_PROVIDER,
        settings.resolve_extraction_api_key(),
        settings.EXTRACTION_MODEL,
        settings.resolve_extraction_base_url(),
    )


def get_reasoning_provider() -> LLMProvider:
    from app.config import settings

    return make_provider(
        settings.REASONING_PROVIDER,
        settings.resolve_reasoning_api_key(),
        settings.REASONING_MODEL,
        settings.resolve_reasoning_base_url(),
    )


def get_critic_provider() -> LLMProvider:
    from app.config import settings

    return make_provider(
        settings.CRITIC_PROVIDER,
        settings.resolve_critic_api_key(),
        settings.CRITIC_MODEL,
        settings.resolve_critic_base_url(),
    )
