"""Centralized application configuration loaded from environment variables."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

# Load .env file if present without overriding explicitly exported env vars
load_dotenv(override=False)


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int, minimum: int = 100) -> int:
    if not value:
        return default
    try:
        parsed = int(value.strip())
        return max(parsed, minimum)
    except ValueError:
        return default


def redact_mongo_uri(uri: str) -> str:
    """Redact username/password credentials from a MongoDB URI for safe display/logging."""
    if not uri:
        return ""
    try:
        parts = urlsplit(uri)
        if "@" in parts.netloc:
            _, host_part = parts.netloc.rsplit("@", 1)
            safe_netloc = f"***:***@{host_part}"
            return urlunsplit((parts.scheme, safe_netloc, parts.path, parts.query, parts.fragment))
        return uri
    except Exception:
        return re.sub(r"://[^@/]+@", "://***:***@", uri)


@dataclass(frozen=True)
class Settings:
    """Immutable application settings."""

    google_api_key: str
    use_vertex_ai: bool
    gemini_model: str
    mongodb_uri: str
    mongodb_db_name: str
    mongodb_timeout_ms: int
    read_only_mode: bool
    adk_app_name: str

    @property
    def has_api_key(self) -> bool:
        key = self.google_api_key.strip()
        return bool(key) and key != "your_gemini_api_key_here"

    @property
    def safe_mongodb_uri(self) -> str:
        return redact_mongo_uri(self.mongodb_uri)


def load_settings() -> Settings:
    """Read and normalize runtime configuration from environment variables."""
    api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or ""
    # Ensure google-adk/google-genai consistently see GOOGLE_API_KEY when GEMINI_API_KEY is supplied
    if api_key and not os.getenv("GOOGLE_API_KEY"):
        os.environ["GOOGLE_API_KEY"] = api_key

    return Settings(
        google_api_key=api_key,
        use_vertex_ai=_parse_bool(os.getenv("GOOGLE_GENAI_USE_VERTEXAI"), default=False),
        gemini_model=(os.getenv("GEMINI_MODEL") or "gemini-2.5-flash").strip(),
        mongodb_uri=(os.getenv("MONGODB_URI") or "mongodb://127.0.0.1:27017").strip(),
        mongodb_db_name=(os.getenv("MONGODB_DB_NAME") or "store_assistant_db").strip(),
        mongodb_timeout_ms=_parse_int(os.getenv("MONGODB_TIMEOUT_MS"), default=5000, minimum=500),
        read_only_mode=_parse_bool(os.getenv("READ_ONLY_MODE"), default=False),
        adk_app_name=(os.getenv("ADK_APP_NAME") or "adk_mongodb_chatbot").strip(),
    )
