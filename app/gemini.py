"""One place for every Gemini call, so no call can skip the token ledger."""
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from google import genai
from google.genai import errors

from .config import settings
from .pricing import cost_usd

log = logging.getLogger(__name__)


class ModelUnavailable(RuntimeError):
    """Gemini could not answer. The message is safe to log."""


@dataclass(frozen=True)
class CallRecord:
    stage: str
    model: str
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    thinking_tokens: int
    cost_usd: float
    latency_ms: int


Recorder = Callable[[CallRecord], None]


@dataclass(frozen=True)
class ModelReply:
    text: str
    steps: list[dict[str, Any]]          # sent back unchanged when a tool was called
    tool_calls: list[dict[str, Any]]     # id, name, arguments


class Gemini:
    def __init__(self, record: Recorder, client: Any = None):
        if client is None and not settings.gemini_api_key:
            raise ModelUnavailable("GEMINI_API_KEY is not set")
        self._client = client or genai.Client(api_key=settings.gemini_api_key)
        self._record = record

    def run(self, *, stage: str, model: str, input: Any, system: str | None = None, tools: list | None = None,
            tool_choice: Any = None, schema: dict | None = None, thinking: str | None = None,
            max_output_tokens: int = 4096) -> ModelReply:
        config: dict[str, Any] = {"max_output_tokens": max_output_tokens}
        if thinking:
            config["thinking_level"] = thinking
        if tool_choice:
            config["tool_choice"] = tool_choice
        body: dict[str, Any] = {
            "model": model, "input": input, "generation_config": config,
            # Google keeps requests for up to 55 days by default. Resumes and chats should not be.
            "store": False,
        }
        if system:
            body["system_instruction"] = system
        if tools:
            body["tools"] = tools
        if schema:
            body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}

        started = time.monotonic()
        try:
            result = self._client.interactions.create(timeout=60, **body)
        except errors.APIError as exc:
            log.warning("Gemini %s failed: status %s", stage, getattr(exc, "code", "?"))
            raise ModelUnavailable(f"Gemini returned an error during {stage}") from exc
        except Exception as exc:  # timeouts and connection errors come from the HTTP layer
            log.warning("Gemini %s failed: %s", stage, type(exc).__name__)
            raise ModelUnavailable(f"Gemini could not be reached during {stage}") from exc

        self._save_usage(stage, model, result.usage, int((time.monotonic() - started) * 1000))
        steps = result.steps or []
        calls = [{"id": s.id, "name": s.name, "arguments": dict(s.arguments or {})}
                 for s in steps if s.type == "function_call"]
        if result.status not in ("completed", "requires_action"):
            raise ModelUnavailable(f"Gemini stopped early during {stage}: {result.status}")
        return ModelReply(result.output_text or "", [s.model_dump(mode="json", exclude_none=True) for s in steps], calls)

    def _save_usage(self, stage: str, model: str, usage: Any, latency_ms: int) -> None:
        def count(name: str) -> int:
            return int(getattr(usage, name, None) or 0)
        tokens = (count("total_input_tokens") + count("total_tool_use_tokens"), count("total_cached_tokens"),
                  count("total_output_tokens"), count("total_thought_tokens"))
        self._record(CallRecord(stage, model, *tokens, cost_usd(model, *tokens), latency_ms))
