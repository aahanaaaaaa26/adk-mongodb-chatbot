"""Thread-safe async-to-sync bridge for executing Google ADK Runner inside Streamlit."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types as genai_types

logger = logging.getLogger(__name__)


@dataclass
class AgentTurnResult:
    """Structured result of a single conversational turn with the ADK agent."""

    response_text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_responses: list[dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None


class ADKChatRunner:
    """Hosts Google ADK Runner on a dedicated background event loop.

    Streamlit executes top-to-bottom synchronously on each UI interaction.
    Calling `asyncio.run()` repeatedly can close loops underneath cached HTTP clients
    (`Event loop is closed`). Hosting a single daemon event loop thread avoids that
    bug completely while keeping `runner.run_async()` fast and thread-safe.
    """

    def __init__(self, agent: LlmAgent, app_name: str = "adk_mongodb_chatbot") -> None:
        self.agent = agent
        self.app_name = app_name
        self.session_service = InMemorySessionService()
        self.runner = Runner(
            agent=self.agent,
            app_name=self.app_name,
            session_service=self.session_service,
        )

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="adk-event-loop", daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    async def _ensure_session(self, user_id: str, session_id: str) -> None:
        existing = await self.session_service.get_session(
            app_name=self.app_name,
            user_id=user_id,
            session_id=session_id,
        )
        if existing is None:
            await self.session_service.create_session(
                app_name=self.app_name,
                user_id=user_id,
                session_id=session_id,
            )

    async def _send_message_async(
        self,
        user_id: str,
        session_id: str,
        message: str,
    ) -> AgentTurnResult:
        started = time.perf_counter()
        last_exc: Exception | None = None

        # Retry once on transient Gemini 503/429 high-demand spikes
        for attempt in range(2):
            tool_calls: list[dict[str, Any]] = []
            tool_responses: list[dict[str, Any]] = []
            final_chunks: list[str] = []
            fallback_chunks: list[str] = []

            try:
                await self._ensure_session(user_id=user_id, session_id=session_id)

                content = genai_types.Content(
                    role="user",
                    parts=[genai_types.Part.from_text(text=message)],
                )

                async for event in self.runner.run_async(
                    user_id=user_id,
                    session_id=session_id,
                    new_message=content,
                ):
                    event_content = getattr(event, "content", None)
                    parts = getattr(event_content, "parts", None) or []
                    for part in parts:
                        fn_call = getattr(part, "function_call", None)
                        if fn_call is not None:
                            raw_args = getattr(fn_call, "args", None)
                            tool_calls.append(
                                {
                                    "name": getattr(fn_call, "name", "unknown"),
                                    "args": dict(raw_args) if raw_args is not None else {},
                                }
                            )
                        fn_resp = getattr(part, "function_response", None)
                        if fn_resp is not None:
                            raw_resp = getattr(fn_resp, "response", None)
                            tool_responses.append(
                                {
                                    "name": getattr(fn_resp, "name", "unknown"),
                                    "response": dict(raw_resp) if isinstance(raw_resp, dict) else raw_resp,
                                }
                            )
                        text_part = getattr(part, "text", None)
                        if text_part:
                            if hasattr(event, "is_final_response") and event.is_final_response():
                                final_chunks.append(text_part)
                            else:
                                fallback_chunks.append(text_part)

                elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
                response_text = "".join(final_chunks).strip() or "".join(fallback_chunks).strip()
                if not response_text:
                    response_text = "The request was processed, but the agent did not return a text response."

                return AgentTurnResult(
                    response_text=response_text,
                    tool_calls=tool_calls,
                    tool_responses=tool_responses,
                    elapsed_ms=elapsed_ms,
                )
            except Exception as exc:
                last_exc = exc
                lower = str(exc).lower()
                is_transient = "503" in lower or "unavailable" in lower or "high demand" in lower
                if is_transient and attempt == 0 and not tool_calls:
                    await asyncio.sleep(1.5)
                    continue
                raise

        if last_exc:
            raise last_exc
        return AgentTurnResult(response_text="The request could not be completed.")

    def send_message(
        self,
        user_id: str,
        session_id: str,
        message: str,
        timeout_seconds: float = 90.0,
    ) -> AgentTurnResult:
        """Synchronously execute one conversational turn against the ADK Runner."""
        future = asyncio.run_coroutine_threadsafe(
            self._send_message_async(user_id=user_id, session_id=session_id, message=message),
            self._loop,
        )
        try:
            return future.result(timeout=timeout_seconds)
        except TimeoutError:
            future.cancel()
            return AgentTurnResult(
                response_text="",
                error="The AI agent timed out while processing your request. Please try again.",
            )
        except Exception as exc:
            logger.exception("ADK execution error: %s", exc)
            msg = str(exc)
            lower = msg.lower()
            if "api key" in lower or "permission denied" in lower or "401" in lower or "403" in lower:
                friendly = (
                    "Gemini API authentication failed. Please check that `GOOGLE_API_KEY` in `.env` "
                    "is valid and has access to the configured model."
                )
            elif "quota" in lower or "429" in lower or "resource_exhausted" in lower:
                friendly = "Gemini API rate limit or quota reached. Please wait briefly and retry."
            elif "503" in lower or "unavailable" in lower or "high demand" in lower:
                friendly = (
                    "Gemini is temporarily busy (high demand). Please wait a few seconds and send your message again."
                )
            elif "not found" in lower and "model" in lower:
                friendly = (
                    f"Configured Gemini model `{self.agent.model}` was not found or is unavailable. "
                    "Try setting `GEMINI_MODEL=gemini-2.5-flash` in `.env`."
                )
            else:
                friendly = f"Agent error: {msg}"
            return AgentTurnResult(response_text="", error=friendly)

    def reset_session(self, user_id: str, session_id: str) -> None:
        """Reset conversation memory in ADK without affecting persisted MongoDB data."""
        async def _reset() -> None:
            try:
                await self.session_service.delete_session(
                    app_name=self.app_name,
                    user_id=user_id,
                    session_id=session_id,
                )
            except Exception:
                pass
            await self.session_service.create_session(
                app_name=self.app_name,
                user_id=user_id,
                session_id=session_id,
            )

        future = asyncio.run_coroutine_threadsafe(_reset(), self._loop)
        try:
            future.result(timeout=10.0)
        except Exception as exc:
            logger.warning("Failed to reset ADK session cleanly: %s", exc)

    def close(self) -> None:
        """Stop the dedicated background event loop cleanly."""
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)
