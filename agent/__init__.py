"""Google ADK Agent package.

Also exposes `root_agent` so evaluators can optionally run this exact agent via:
    adk run agent
    adk web
"""

from __future__ import annotations

from agent.agent import create_store_agent
from agent.runner import ADKChatRunner, AgentTurnResult
from config import load_settings
from db.client import MongoDatabaseManager
from db.repository import StoreRepository

# Lazily create root_agent only when accessed by ADK CLI/web so importing
# `agent.runner` or `agent.tools` in tests/Streamlit does not open an extra client.
_settings = load_settings()


def __getattr__(name: str):
    if name == "root_agent":
        db_manager = MongoDatabaseManager(
            uri=_settings.mongodb_uri,
            db_name=_settings.mongodb_db_name,
            timeout_ms=_settings.mongodb_timeout_ms,
        )
        repo = StoreRepository(
            db_manager=db_manager,
            read_only_provider=lambda: _settings.read_only_mode,
        )
        return create_store_agent(repository=repo, model=_settings.gemini_model)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["ADKChatRunner", "AgentTurnResult", "create_store_agent"]
