from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _truthy(val: str) -> bool:
    return val.strip().lower() in ("1", "true", "yes", "on")


class Settings:
    """Config-driven settings.

    Both the extraction (vision) step and the reasoning (agent) step are
    independently configurable, so any model can be swapped by editing .env —
    no code changes. Providers may be:
      - gemini                      (native Google SDK, supports vision)
      - openai | openai-compat      (any OpenAI-compatible endpoint)
      - deepseek | openrouter | groq | ollama  (aliases for openai-compat)
    """

    def __init__(self) -> None:
        # ---- Extraction (vision) step ----
        self.EXTRACTION_PROVIDER = os.getenv("EXTRACTION_PROVIDER", "gemini").lower()
        self.EXTRACTION_MODEL = os.getenv(
            "EXTRACTION_MODEL", self._default_model(self.EXTRACTION_PROVIDER)
        )
        self.EXTRACTION_BASE_URL = os.getenv("EXTRACTION_BASE_URL", "")
        self.EXTRACTION_API_KEY = os.getenv("EXTRACTION_API_KEY", "")

        # ---- Reasoning (agent) step ----
        self.REASONING_PROVIDER = os.getenv(
            "REASONING_PROVIDER", self.EXTRACTION_PROVIDER
        ).lower()
        self.REASONING_MODEL = os.getenv(
            "REASONING_MODEL", self._default_model(self.REASONING_PROVIDER)
        )
        self.REASONING_BASE_URL = os.getenv("REASONING_BASE_URL", "")
        self.REASONING_API_KEY = os.getenv("REASONING_API_KEY", "")

        # ---- Shared keys (fallbacks) ----
        self.GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
        self.OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
        # Optional: real Slack delivery for the "send message" action.
        self.SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")
        # Optional: real email delivery via SMTP. If omitted, messages are
        # recorded in the local outbox instead.
        self.SMTP_HOST = os.getenv("SMTP_HOST", "")
        self.SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
        self.SMTP_USER = os.getenv("SMTP_USER", "")
        self.SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
        self.SMTP_FROM = os.getenv("SMTP_FROM", os.getenv("SMTP_USER", ""))

        # ---- Behaviour ----
        self.AMOUNT_TOLERANCE_PCT = float(os.getenv("AMOUNT_TOLERANCE_PCT", "1.0"))
        self.MAX_AGENT_STEPS = int(os.getenv("MAX_AGENT_STEPS", "6"))
        self.PLANNING_ENABLED = _truthy(os.getenv("PLANNING_ENABLED", "true"))
        self.CRITIC_ENABLED = _truthy(os.getenv("CRITIC_ENABLED", "false"))
        self.CRITIC_ALWAYS = _truthy(os.getenv("CRITIC_ALWAYS", "false"))
        self.FASTPATH_WHEN_CLEAN = _truthy(os.getenv("FASTPATH_WHEN_CLEAN", "false"))
        self.CACHE_ENABLED = _truthy(os.getenv("CACHE_ENABLED", "true"))
        self.PDF_RENDER_DPI = int(os.getenv("PDF_RENDER_DPI", "200"))

        # ---- Critic provider (optional; defaults to the reasoning provider) ----
        self.CRITIC_PROVIDER = os.getenv("CRITIC_PROVIDER", self.REASONING_PROVIDER).lower()
        self.CRITIC_MODEL = os.getenv("CRITIC_MODEL") or (
            self.REASONING_MODEL
            if self.CRITIC_PROVIDER == self.REASONING_PROVIDER
            else self._default_model(self.CRITIC_PROVIDER)
        )
        self.CRITIC_BASE_URL = os.getenv("CRITIC_BASE_URL", "")
        self.CRITIC_API_KEY = os.getenv("CRITIC_API_KEY", "")

        # ---- Data paths ----
        self.PO_CSV = PROJECT_ROOT / os.getenv("PO_CSV", "data/purchase_orders.csv")
        self.GRN_CSV = PROJECT_ROOT / os.getenv("GRN_CSV", "data/delivery_receipts.csv")
        self.RECON_LOG_CSV = PROJECT_ROOT / os.getenv("RECON_LOG_CSV", "data/recon_log.csv")
        self.CACHE_DIR = PROJECT_ROOT / os.getenv("CACHE_DIR", "data/.cache")
        self.OUTBOX_CSV = PROJECT_ROOT / os.getenv("OUTBOX_CSV", "data/outbox.csv")
        self.PAYMENTS_CSV = PROJECT_ROOT / os.getenv("PAYMENTS_CSV", "data/payments.csv")
        self.MEMORY_JSON = PROJECT_ROOT / os.getenv("MEMORY_JSON", "data/memory.json")
        self.APPROVERS_JSON = PROJECT_ROOT / os.getenv("APPROVERS_JSON", "data/approvers.json")
        self.APPROVALS_CSV = PROJECT_ROOT / os.getenv("APPROVALS_CSV", "data/approvals.csv")

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _default_model(provider: str) -> str:
        p = provider.lower()
        if p == "gemini":
            return "gemini-3.5-flash-lite"
        if p == "deepseek":
            return "deepseek-flash"
        return "gpt-4o"

    @staticmethod
    def _default_base_url(provider: str) -> str:
        p = provider.lower()
        return {
            "deepseek": "https://api.deepseek.com",
            "openrouter": "https://openrouter.ai/api/v1",
            "groq": "https://api.groq.com/openai/v1",
            "ollama": "http://localhost:11434/v1",
            "openai": "https://api.openai.com/v1",
            "openai-compat": "https://api.openai.com/v1",
        }.get(p, "")

    @staticmethod
    def _provider_env_key(provider: str) -> str:
        """Look for a provider-specific key, e.g. DEEPSEEK_API_KEY, GROQ_API_KEY."""
        name = provider.strip().upper().replace("-", "_")
        return os.getenv(f"{name}_API_KEY", "")

    def resolve_extraction_api_key(self) -> str:
        if self.EXTRACTION_API_KEY:
            return self.EXTRACTION_API_KEY
        provider_key = self._provider_env_key(self.EXTRACTION_PROVIDER)
        if provider_key:
            return provider_key
        if self.EXTRACTION_PROVIDER == "gemini":
            return self.GEMINI_API_KEY
        return self.OPENAI_API_KEY

    def resolve_reasoning_api_key(self) -> str:
        if self.REASONING_API_KEY:
            return self.REASONING_API_KEY
        provider_key = self._provider_env_key(self.REASONING_PROVIDER)
        if provider_key:
            return provider_key
        if self.REASONING_PROVIDER == "gemini":
            return self.GEMINI_API_KEY
        return self.OPENAI_API_KEY

    def resolve_extraction_base_url(self) -> str:
        return self.EXTRACTION_BASE_URL or self._default_base_url(self.EXTRACTION_PROVIDER)

    def resolve_reasoning_base_url(self) -> str:
        return self.REASONING_BASE_URL or self._default_base_url(self.REASONING_PROVIDER)

    def resolve_critic_api_key(self) -> str:
        if self.CRITIC_API_KEY:
            return self.CRITIC_API_KEY
        if self.CRITIC_PROVIDER == self.REASONING_PROVIDER:
            return self.resolve_reasoning_api_key()
        provider_key = self._provider_env_key(self.CRITIC_PROVIDER)
        if provider_key:
            return provider_key
        if self.CRITIC_PROVIDER == "gemini":
            return self.GEMINI_API_KEY
        return self.OPENAI_API_KEY

    def resolve_critic_base_url(self) -> str:
        if self.CRITIC_BASE_URL:
            return self.CRITIC_BASE_URL
        if self.CRITIC_PROVIDER == self.REASONING_PROVIDER:
            return self.resolve_reasoning_base_url()
        return self._default_base_url(self.CRITIC_PROVIDER)


settings = Settings()
