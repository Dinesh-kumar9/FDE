"""One place for every Gemini call, so no call can skip the token ledger."""
import logging
import re
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, TypeVar

from google import genai
from google.genai import types

from .config import settings
from .pricing import cost_usd

log = logging.getLogger(__name__)
T = TypeVar("T")

EMBEDDING_MODEL = "gemini-embedding-2"
DIMENSIONS = 768  # of the 3,072 available. Google recommends it as the smallest size with near-peak quality.

# A normal reply takes 1 to 5 seconds. When the model is overloaded, about 1 call in 4 fails or hangs, but another one
# usually gets through. So after PATIENCE seconds we ask again, keep the first try open, and use whichever answers first.
TRIES = 3
PATIENCE = 6.0  # sooner would pay twice for replies that are only a little slow
LONGEST = 20.0

_tries = ThreadPoolExecutor(64, thread_name_prefix="gemini")


class ModelUnavailable(RuntimeError):
    """Gemini could not answer. The message is safe to log."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def with_backup(work: Callable[[str], T], model: str) -> T:
    """Do the work with a model. If that fails, start again once: with the backup model if there is one, or with the
    same model if it rejected the request, which can happen halfway through a turn and rarely happens twice."""
    try:
        return work(model)
    except ModelUnavailable as exc:
        second = settings.backup_model or (model if exc.status == 400 else "")
        if not second:
            raise
        log.warning("%s. Starting again with %s.", exc, second)
        return work(second)


@lru_cache
def _shared_client() -> genai.Client:
    """One client for the whole app, so requests reuse open connections."""
    if not settings.gemini_api_key:
        raise ModelUnavailable("GEMINI_API_KEY is not set")
    # The SDK would silently try five times, which looks like a frozen app. We decide ourselves when to try again.
    return genai.Client(api_key=settings.gemini_api_key, http_options=types.HttpOptions(
        retry_options=types.HttpRetryOptions(attempts=1)))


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
    content: types.Content             # goes back to the model unchanged in the next call, as Gemini 3 models require
    tool_calls: list[types.FunctionCall]


def said(role: str, text: str) -> types.Content:
    """One chat message in the form Gemini reads. role is "user", or anything else for the model."""
    return types.Content(role="user" if role == "user" else "model", parts=[types.Part(text=text)])


def tool_results(results: list[tuple[types.FunctionCall, dict]]) -> types.Content:
    """What the tools returned. Gemini expects the results of one step together."""
    return types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
        id=call.id, name=call.name, response=output)) for call, output in results])


class Gemini:
    def __init__(self, record: Recorder):
        self._client = _shared_client()
        self._record = record

    def run(self, *, stage: str, model: str, contents: list[types.Content], system: str, tools: list[dict] | None = None,
            must_call: str | None = None, may_call: bool = True, schema: dict | None = None, thinking: str = "low",
            max_output_tokens: int = 4096) -> ModelReply:
        """must_call names a tool the model has to use. may_call=False makes it answer without tools."""
        config = types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_output_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=thinking),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),  # the agent runs its own tools
            http_options=types.HttpOptions(timeout=int(LONGEST * 1000)))
        if tools:
            config.tools = [types.Tool(function_declarations=[types.FunctionDeclaration(**tool) for tool in tools])]
            mode = "ANY" if must_call else "AUTO" if may_call else "NONE"
            config.tool_config = types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
                mode=mode, allowed_function_names=[must_call] if must_call else None))
        if schema:
            config.response_mime_type, config.response_json_schema = "application/json", schema

        def send():
            started = time.monotonic()
            result = self._client.models.generate_content(model=model, contents=contents, config=config)
            self._save_usage(stage, model, result.usage_metadata, started)  # also when it comes too late to be used: it is billed
            return result
        try:
            result = _first_reply(send)
        except Exception as exc:  # error replies, timeouts and connection problems
            raise ModelUnavailable(f"{model} failed during {stage}: {_reason(exc)}", _status(exc)) from exc
        answer = result.candidates[0] if result.candidates else None
        if not answer or answer.finish_reason != types.FinishReason.STOP or not answer.content or not answer.content.parts:
            raise ModelUnavailable(f"{model} stopped early during {stage}: {answer.finish_reason if answer else 'no reply'}")
        parts = answer.content.parts
        return ModelReply("".join(p.text for p in parts if p.text and not p.thought), answer.content,
                          [p.function_call for p in parts if p.function_call])

    def embed(self, texts: list[str], stage: str) -> list[list[float]]:
        """One vector per text, each of length 1, so a dot product is their cosine similarity."""
        started = time.monotonic()
        try:
            result = self._client.models.embed_content(
                model=EMBEDDING_MODEL,
                contents=[types.Content(parts=[types.Part(text=t)]) for t in texts],  # one Content each, or it returns one vector for all
                config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS,
                                                http_options=types.HttpOptions(
                                                    timeout=8_000, retry_options=types.HttpRetryOptions(attempts=2))))
        except Exception as exc:
            raise ModelUnavailable(f"{EMBEDDING_MODEL} failed during {stage}: {_reason(exc)}", _status(exc)) from exc
        tokens = int(getattr(result.usage_metadata, "prompt_token_count", None) or 0)
        self._record(CallRecord(stage, EMBEDDING_MODEL, tokens, 0, 0, 0, cost_usd(EMBEDDING_MODEL, tokens, 0, 0, 0),
                                int((time.monotonic() - started) * 1000)))
        return [e.values for e in result.embeddings]

    def _save_usage(self, stage: str, model: str, usage: Any, started: float) -> None:
        def count(name: str) -> int:
            return int(getattr(usage, name, None) or 0)
        tokens = (count("prompt_token_count") + count("tool_use_prompt_token_count"), count("cached_content_token_count"),
                  count("candidates_token_count"), count("thoughts_token_count"))
        self._record(CallRecord(stage, model, *tokens, cost_usd(model, *tokens),
                                int((time.monotonic() - started) * 1000)))


def _first_reply(send: Callable[[], T]) -> T:
    """Send up to TRIES times and return the first reply. Raises the last error if none comes within LONGEST seconds."""
    running: set[Future] = set()
    error: Exception = TimeoutError("no reply")
    deadline = time.monotonic() + LONGEST
    for n in range(1, TRIES + 1):
        running.add(_tries.submit(send))
        until = deadline if n == TRIES else min(deadline, time.monotonic() + PATIENCE)
        while running:
            done, running = wait(running, max(0, until - time.monotonic()), FIRST_COMPLETED)
            for future in done:
                if (failed := future.exception()) is None:
                    return future.result()
                error = failed
                if (_status(failed) or 500) < 500:  # a usage limit or a wrong request: asking again won't help
                    raise failed
            if not done or n < TRIES:
                break  # nothing came in time, or a try failed: start the next one
    raise error


def _status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return status if isinstance(status, int) else None


def _reason(exc: Exception) -> str:
    status, text = _status(exc), str(exc)
    if status == 400:
        return f"request rejected: {text[:200]}"
    if status != 429:
        return f"{type(exc).__name__}, status {status}"
    # Google and the Alumnx address word their limits differently. The owner needs to know which one was reached.
    limit = next((name for name, words in (("per day", "per ?day"), ("per minute", "per ?minute"), ("budget", "budget"))
                  if re.search(words, text, re.I)), "not named")
    return f"usage limit reached ({limit})"
