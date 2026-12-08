"""Unified async LLM streaming adapter with token budgeting, concurrency locking, and disconnect cancellation."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing, suppress
import json
import logging
import math
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

from app.config import ProviderProfile, Settings

logger = logging.getLogger(__name__)

_TRUNCATION_MARKER = "\n...[truncated]"


class LLMResponse(BaseModel):
    """Completed LLM generation text along with token usage and cancellation status."""

    text: str
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    cancelled: bool = False


class LLMUnavailableError(RuntimeError):
    """Raised when the configured LLM provider is unreachable, misconfigured, or errors."""


def estimate_tokens(text: str) -> int:
    """Conservatively estimate token count using ``math.ceil(len(text) / 3.5)``."""
    if not text:
        return 0
    return math.ceil(len(text) / 3.5)


def budget_prompt(
    system_prompt: str,
    user_prompt: str,
    trailing_rule: str,
    max_ctx_tokens: int,
    reserve_tokens: int = 768,
) -> tuple[str, str, str]:
    """Truncate ``user_prompt`` from the end so prompt tokens stay inside ``max_ctx_tokens``."""
    available_tokens = max(0, max_ctx_tokens - reserve_tokens)
    separator_tokens = estimate_tokens("\n\n") if (user_prompt and trailing_rule) else 0
    fixed_tokens = (
        estimate_tokens(system_prompt)
        + estimate_tokens(trailing_rule)
        + separator_tokens
    )
    user_budget = max(0, available_tokens - fixed_tokens)

    if estimate_tokens(user_prompt) <= user_budget:
        return system_prompt, user_prompt, trailing_rule

    if user_budget <= 0:
        return system_prompt, "", trailing_rule

    max_chars = int(user_budget * 3.5)
    if max_chars > len(_TRUNCATION_MARKER) + 16:
        truncated = user_prompt[: max_chars - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER
    else:
        truncated = user_prompt[:max_chars]

    while truncated and estimate_tokens(truncated) > user_budget:
        if len(truncated) > len(_TRUNCATION_MARKER) and truncated.endswith(
            _TRUNCATION_MARKER
        ):
            base = truncated[: -len(_TRUNCATION_MARKER) - 1]
            truncated = base + _TRUNCATION_MARKER if base else ""
        else:
            truncated = truncated[:-1]

    return system_prompt, truncated, trailing_rule


def _is_valid_http_base(url: str | None) -> str | None:
    cleaned = (url or "").strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned


def _openai_url(base_url: str, suffix: str) -> str:
    if base_url.endswith("/v1"):
        return f"{base_url}{suffix}"
    return f"{base_url}/v1{suffix}"


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


class LLMClient:
    """Async streaming client supporting native Ollama and OpenAI-compatible endpoints."""

    def __init__(
        self,
        settings: Settings,
        profile: ProviderProfile | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 60.0,
        disconnect_poll_interval_s: float = 0.25,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self.settings = settings
        self._explicit_profile = profile
        self.profile = profile or settings.active_profile()
        self._transport = transport
        self._timeout_s = timeout_s
        self._disconnect_poll_interval_s = max(0.01, disconnect_poll_interval_s)
        self._semaphore = (
            semaphore
            if semaphore is not None
            else asyncio.Semaphore(max(1, self.profile.max_concurrent))
        )

    def _build_http_client(
        self, timeout: httpx.Timeout | float | None = None
    ) -> httpx.AsyncClient:
        effective_timeout = (
            timeout
            if timeout is not None
            else httpx.Timeout(
                connect=5.0,
                read=self._timeout_s,
                write=10.0,
                pool=5.0,
            )
        )
        kwargs: dict[str, Any] = {"timeout": effective_timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _openai_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = (self.settings.llm_api_key or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    async def _fetch_health_json(
        self, url: str, headers: dict[str, str] | None = None
    ) -> dict[str, Any] | None:
        try:
            async with self._build_http_client(timeout=2.0) as client:
                response = await client.get(url, headers=headers)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    async def _raise_for_error_status(
        self, provider_label: str, response: httpx.Response
    ) -> None:
        if response.status_code >= 400:
            body = await response.aread()
            detail = body.decode("utf-8", errors="replace")[:300]
            raise LLMUnavailableError(
                f"{provider_label} request failed ({response.status_code}): {detail}"
            )

    async def check_health(self) -> dict[str, Any]:
        """Probe the active provider and return ``{available, provider, models}``."""
        provider = self.settings.llm_provider
        if provider == "openai_compatible":
            base = _is_valid_http_base(self.settings.llm_base_url)
            if base is None:
                return {"available": False, "provider": provider, "models": []}
            payload = await self._fetch_health_json(
                _openai_url(base, "/models"), headers=self._openai_headers()
            )
            if payload is None:
                return {"available": False, "provider": provider, "models": []}
            raw_models = payload.get("data")
            models = [
                item["id"]
                for item in (raw_models if isinstance(raw_models, list) else [])
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
            ]
            return {"available": True, "provider": provider, "models": models}

        base = _is_valid_http_base(self.settings.ollama_base_url)
        if base is None:
            return {"available": False, "provider": provider, "models": []}
        payload = await self._fetch_health_json(f"{base}/api/tags")
        if payload is None:
            return {"available": False, "provider": provider, "models": []}
        raw_models = payload.get("models")
        models = [
            item["name"]
            for item in (raw_models if isinstance(raw_models, list) else [])
            if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
        ]
        return {"available": True, "provider": provider, "models": models}

    async def _stream_ollama_raw(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        num_ctx: int | None = None,
        usage_out: dict[str, int | None] | None = None,
    ) -> AsyncIterator[str]:
        base = _is_valid_http_base(self.settings.ollama_base_url)
        if base is None:
            raise LLMUnavailableError("ollama_base_url is invalid or not configured.")

        active_profile = self._explicit_profile or self.settings.active_profile()
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "stream": True,
            "options": {
                "num_ctx": num_ctx if num_ctx is not None else active_profile.num_ctx,
                "temperature": 0.1,
            },
        }
        if json_mode:
            payload["format"] = "json"

        url = f"{base}/api/chat"
        async with self._build_http_client() as client:
            try:
                async with client.stream("POST", url, json=payload) as response:
                    await self._raise_for_error_status("Ollama", response)

                    async for raw_line in response.aiter_lines():
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise LLMUnavailableError(
                                f"Malformed JSON chunk from Ollama: {exc}"
                            ) from exc

                        if not isinstance(chunk, dict):
                            continue
                        if chunk.get("error"):
                            raise LLMUnavailableError(str(chunk["error"]))

                        msg = chunk.get("message")
                        delta = ""
                        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                            delta = msg["content"]
                        elif isinstance(chunk.get("response"), str):
                            delta = chunk["response"]

                        if delta:
                            yield delta

                        if chunk.get("done") is True:
                            prompt_eval = _int_or_none(chunk.get("prompt_eval_count"))
                            eval_cnt = _int_or_none(chunk.get("eval_count"))
                            if usage_out is not None:
                                usage_out["prompt_eval_count"] = prompt_eval
                                usage_out["eval_count"] = eval_cnt
                            logger.debug(
                                "Ollama completion telemetry: model=%s prompt_eval_count=%s eval_count=%s",
                                self.settings.llm_model,
                                prompt_eval,
                                eval_cnt,
                            )
                            break
            except httpx.HTTPError as exc:
                raise LLMUnavailableError(f"Ollama transport error: {exc}") from exc

    async def _stream_openai_raw(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        usage_out: dict[str, int | None] | None = None,
    ) -> AsyncIterator[str]:
        base = _is_valid_http_base(self.settings.llm_base_url)
        if base is None:
            raise LLMUnavailableError(
                "llm_base_url is not configured for openai_compatible provider."
            )

        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "stream": True,
            "temperature": 0.1,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = _openai_url(base, "/chat/completions")
        headers = self._openai_headers()

        async with self._build_http_client() as client:
            try:
                async with client.stream(
                    "POST", url, headers=headers, json=payload
                ) as response:
                    await self._raise_for_error_status("OpenAI-compatible", response)

                    async for raw_line in response.aiter_lines():
                        line = raw_line.strip()
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError as exc:
                            raise LLMUnavailableError(
                                f"Malformed SSE JSON chunk from OpenAI-compatible provider: {exc}"
                            ) from exc

                        if not isinstance(chunk, dict):
                            continue
                        if chunk.get("error"):
                            raise LLMUnavailableError(str(chunk["error"]))

                        usage = chunk.get("usage")
                        if isinstance(usage, dict) and usage_out is not None:
                            p_tok = _int_or_none(usage.get("prompt_tokens"))
                            c_tok = _int_or_none(usage.get("completion_tokens"))
                            if p_tok is not None:
                                usage_out["prompt_eval_count"] = p_tok
                            if c_tok is not None:
                                usage_out["eval_count"] = c_tok

                        choices = chunk.get("choices")
                        if isinstance(choices, list) and choices:
                            first = choices[0]
                            if isinstance(first, dict):
                                delta_obj = first.get("delta")
                                if isinstance(delta_obj, dict):
                                    content = delta_obj.get("content")
                                    if isinstance(content, str) and content:
                                        yield content
            except httpx.HTTPError as exc:
                raise LLMUnavailableError(
                    f"OpenAI-compatible transport error: {exc}"
                ) from exc

    async def _stream_core(
        self,
        system_prompt: str,
        user_prompt: str,
        trailing_rule: str,
        *,
        json_mode: bool = False,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
        state_out: dict[str, Any] | None = None,
    ) -> AsyncIterator[str]:
        async with self._semaphore:
            if is_disconnected is not None and await is_disconnected():
                if state_out is not None:
                    state_out["cancelled"] = True
                return

            active_profile = self._explicit_profile or self.settings.active_profile()
            sys_p, usr_p, rule_p = budget_prompt(
                system_prompt, user_prompt, trailing_rule, active_profile.num_ctx
            )
            combined_user = (
                f"{usr_p}\n\n{rule_p}".strip()
                if usr_p and rule_p
                else (usr_p or rule_p)
            )
            messages: list[dict[str, str]] = []
            if sys_p:
                messages.append({"role": "system", "content": sys_p})
            messages.append({"role": "user", "content": combined_user})

            usage_out: dict[str, int | None] = {
                "prompt_eval_count": None,
                "eval_count": None,
            }
            if self.settings.llm_provider == "openai_compatible":
                raw_iter = self._stream_openai_raw(
                    messages,
                    json_mode=json_mode,
                    usage_out=usage_out,
                )
            else:
                raw_iter = self._stream_ollama_raw(
                    messages,
                    json_mode=json_mode,
                    num_ctx=active_profile.num_ctx,
                    usage_out=usage_out,
                )

            next_task: asyncio.Task[str] | None = None
            try:
                while True:
                    next_task = asyncio.create_task(anext(raw_iter))
                    while not next_task.done():
                        poll_timeout = (
                            self._disconnect_poll_interval_s
                            if is_disconnected is not None
                            else None
                        )
                        done, _ = await asyncio.wait(
                            {next_task},
                            timeout=poll_timeout,
                        )
                        if next_task in done:
                            break
                        if is_disconnected is not None and await is_disconnected():
                            if state_out is not None:
                                state_out["cancelled"] = True
                            return

                    try:
                        chunk = next_task.result()
                    except StopAsyncIteration:
                        break
                    finally:
                        next_task = None

                    if is_disconnected is not None and await is_disconnected():
                        if state_out is not None:
                            state_out["cancelled"] = True
                        return

                    if chunk:
                        yield chunk
            finally:
                if next_task is not None:
                    if not next_task.done():
                        next_task.cancel()
                    with suppress(BaseException):
                        await next_task
                aclose = getattr(raw_iter, "aclose", None)
                if callable(aclose):
                    with suppress(BaseException):
                        await aclose()
                if state_out is not None:
                    state_out["prompt_eval_count"] = usage_out.get("prompt_eval_count")
                    state_out["eval_count"] = usage_out.get("eval_count")

    async def generate_stream(
        self,
        system_prompt: str,
        user_prompt: str,
        trailing_rule: str,
        *,
        json_mode: bool = False,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[str]:
        """Stream text deltas while honoring concurrency limits and client disconnects."""
        async with aclosing(
            self._stream_core(
                system_prompt,
                user_prompt,
                trailing_rule,
                json_mode=json_mode,
                is_disconnected=is_disconnected,
            )
        ) as stream:
            async for chunk in stream:
                yield chunk

    async def generate_complete(
        self,
        system_prompt: str,
        user_prompt: str,
        trailing_rule: str,
        *,
        json_mode: bool = False,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> LLMResponse:
        """Collect streamed generation into an ``LLMResponse`` with token telemetry."""
        state: dict[str, Any] = {
            "prompt_eval_count": None,
            "eval_count": None,
            "cancelled": False,
        }
        chunks: list[str] = []
        async with aclosing(
            self._stream_core(
                system_prompt,
                user_prompt,
                trailing_rule,
                json_mode=json_mode,
                is_disconnected=is_disconnected,
                state_out=state,
            )
        ) as stream:
            async for chunk in stream:
                chunks.append(chunk)

        return LLMResponse(
            text="".join(chunks),
            prompt_eval_count=state["prompt_eval_count"],
            eval_count=state["eval_count"],
            cancelled=bool(state["cancelled"]),
        )
