"""Hosted-sampler upstream for the Pi capture proxy (SPEC.md section 3).

Pi speaks OpenAI Chat Completions. Hosted training services sample from token IDs, so this module
renders Pi's messages to tokens with the model family's own renderer, samples on the backend, and
parses the completion back into an OpenAI assistant message with tool calls. `CaptureProxyServer`
keeps doing the guard screening, turn capture and SSE; it calls `HostedChatUpstream` in place of
its vLLM HTTP upstream.

The Inkling family uses `tml-renderers` (`renderers.Inkling2`, written against tml-renderers 0.4.2).
The renderer, not this module, owns Inkling's chat and tool-call format.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .backends.base import Sampler, SamplingSpec

logger = logging.getLogger(__name__)

META_KEY = "pi_coevolve"

# Our own mapping of named levels to Inkling's effort float in [0, 1]. Thinking Machines documents
# the float range but not named levels, so these values are a starting point, not vendor guidance.
EFFORT_LEVELS: dict[str, float] = {"low": 0.2, "medium": 0.5, "high": 0.8}


def resolve_effort(value: Any) -> float | None:
    """Turn a config value ("low", 0.3, None, "none") into an effort float or None."""
    if value is None:
        return None
    if isinstance(value, str):
        key = value.strip().lower()
        if key in ("", "none", "off"):
            return None
        if key in EFFORT_LEVELS:
            return EFFORT_LEVELS[key]
        try:
            value = float(key)
        except ValueError as exc:
            raise ValueError(f"unknown reasoning_effort {value!r}; use low, medium, high or a float") from exc
    effort = float(value)
    if not 0.0 <= effort <= 1.0:
        raise ValueError(f"reasoning_effort must be in [0, 1], got {effort}")
    return effort


@dataclass
class ParsedAssistant:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning: str | None = None
    parse_error: str | None = None


class RenderAdapter(Protocol):
    """Model-family renderer: OpenAI messages to prompt tokens, completion tokens to a message."""

    family: str

    def render(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> tuple[list[int], Any]: ...

    def parse(self, parser: Any, completion_tokens: list[int]) -> ParsedAssistant: ...

    def stop(self) -> list[int] | list[str] | str | None: ...


def _content_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") in (None, "text"):
                parts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return str(content)


def merge_assistant_dicts(dicts: list[dict[str, Any]], parse_error: str | None = None) -> ParsedAssistant:
    """Fold the parser's OpenAI-shaped output into one assistant message for Pi.

    A completion can parse into several model-authored messages (thinking, text, tool calls). Pi
    expects one assistant message per request, so text is joined and tool calls are concatenated.
    Every tool call gets an id, since Pi echoes it back on the tool result.
    """
    texts: list[str] = []
    reasoning: list[str] = []
    calls: list[dict[str, Any]] = []
    for d in dicts:
        if d.get("role") != "assistant":
            continue
        text = _content_text(d.get("content"))
        if text:
            texts.append(text)
        if d.get("reasoning_content"):
            reasoning.append(str(d["reasoning_content"]))
        for call in d.get("tool_calls") or []:
            fn = dict(call.get("function") or {})
            args = fn.get("arguments", "")
            fn["arguments"] = args if isinstance(args, str) else json.dumps(args)
            calls.append(
                {
                    "id": call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                    "type": call.get("type") or "function",
                    "function": fn,
                }
            )
    return ParsedAssistant(
        content="\n".join(texts),
        tool_calls=calls,
        reasoning="\n".join(reasoning) or None,
        parse_error=parse_error,
    )


class Inkling2Adapter:
    """Inkling 2 renderer and parser from `tml-renderers`.

    tml-renderers 0.4.2 documents `Inkling2` for Inkling 2 Small. Inkling 2 Mini is assumed to use
    the same TMLv0 grammar and tokenizer; `scripts/tinker_preflight.py` is where to confirm it.
    """

    family = "inkling"

    def __init__(self, effort: float | None = None) -> None:
        try:
            from tml_renderers import chat, renderers  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - needs the optional extra
            raise RuntimeError('the Inkling shim needs tml-renderers: pip install -e ".[tinker]"') from exc
        self._chat = chat
        self._renderer = renderers.Inkling2(effort=effort)

    def render(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> tuple[list[int], Any]:
        chat = self._chat
        native = chat.OpenAIMessage.from_openai_chat_dicts(messages, tools=tools or None)
        spans, parser = self._renderer.render_for_completion(native)
        ids: list[int] = []
        for span in spans:
            inner = span.span
            if not isinstance(inner, chat.EncodedTextTokenSpan):
                raise ValueError(f"Pi rollouts are text-only; got a {type(inner).__name__} prompt span")
            ids.extend(int(t) for t in inner.tokens)
        return ids, parser

    def parse(self, parser: Any, completion_tokens: list[int]) -> ParsedAssistant:
        chat = self._chat
        error: str | None = None
        try:
            messages = list(parser.parse_tokens(completion_tokens))
        except ValueError as exc:
            messages = list(getattr(exc, "completed_messages", None) or [])
            kind = getattr(exc, "kind", None)
            error = type(kind).__name__ if kind is not None else type(exc).__name__
        dicts = chat.OpenAIMessage.to_openai_chat_dicts(chat.OpenAIMessage.from_messages(messages)) if messages else []
        return merge_assistant_dicts(dicts, parse_error=error)

    def stop(self) -> list[int] | list[str] | str | None:
        return self._renderer.stop()


def make_render_adapter(model_family: str, effort: Any = None) -> RenderAdapter:
    if model_family == "inkling":
        return Inkling2Adapter(effort=resolve_effort(effort))
    raise ValueError(
        f"no hosted render adapter for model family {model_family!r}; the qwen3 family still runs on local vLLM"
    )


class HostedChatUpstream:
    """Callable upstream for `CaptureProxyServer(upstream=...)`.

    Returns a vLLM-shaped chat completion (`prompt_token_ids`, `choices[0].token_ids`,
    `choices[0].logprobs.content`) so the proxy's existing capture code reads it unchanged, plus a
    `pi_coevolve` metadata block the proxy strips before replying to Pi.
    """

    def __init__(
        self,
        adapter: RenderAdapter,
        sampler_provider: Callable[[], Sampler],
        max_seq_len: int,
        default_max_tokens: int,
        max_concurrency: int = 8,
        model_name: str = "inkling2-mini-pi",
    ) -> None:
        self.adapter = adapter
        self.sampler_provider = sampler_provider
        self.max_seq_len = int(max_seq_len)
        self.default_max_tokens = int(default_max_tokens)
        self.model_name = model_name
        self._sem = threading.BoundedSemaphore(max(1, int(max_concurrency)))
        self._lock = threading.Lock()
        self._last_tokens: dict[str, list[int]] = {}

    def forget_session(self, session_id: str) -> None:
        with self._lock:
            self._last_tokens.pop(session_id, None)

    def _prefix_mismatch(self, session_id: str, prompt_ids: list[int]) -> bool | None:
        with self._lock:
            prev = self._last_tokens.get(session_id)
        if prev is None:
            return None
        return prompt_ids[: len(prev)] != prev

    def _requested_max_tokens(self, payload: dict[str, Any]) -> int:
        for key in ("max_completion_tokens", "max_tokens"):
            if payload.get(key):
                return int(payload[key])
        return self.default_max_tokens

    def __call__(self, payload: dict[str, Any], session_id: str) -> dict[str, Any]:
        messages = list(payload.get("messages") or [])
        tools = payload.get("tools") or None
        prompt_ids, parser = self.adapter.render(messages, tools)
        mismatch = self._prefix_mismatch(session_id, prompt_ids)

        temperature = float(payload.get("temperature", 1.0))
        top_p = float(payload.get("top_p", 1.0))
        budget = self.max_seq_len - len(prompt_ids)
        max_tokens = min(self._requested_max_tokens(payload), budget)

        # The sampler is read per request so a weight refresh never leaves a stale client in use.
        sampler = self.sampler_provider()
        meta: dict[str, Any] = {
            "model_family": self.adapter.family,
            "sampler_name": getattr(sampler, "name", None),
            "prefix_mismatch": mismatch,
            "parse_error": None,
            "temperature": temperature,
            "top_p": top_p,
        }

        if max_tokens <= 0:
            # SPEC.md 4.2: never sample past the shared context limit; end the turn as "length".
            meta["context_exhausted"] = True
            return self._response(prompt_ids, [], [], ParsedAssistant(), "length", meta)

        spec = SamplingSpec(max_tokens=max_tokens, temperature=temperature, top_p=top_p, stop=self.adapter.stop())
        with self._sem:
            seq = sampler.sample(prompt_ids, spec, n=1)[0]

        parsed = self.adapter.parse(parser, seq.tokens)
        meta["parse_error"] = parsed.parse_error
        with self._lock:
            self._last_tokens[session_id] = prompt_ids + list(seq.tokens)

        if parsed.tool_calls:
            finish = "tool_calls"
        elif str(seq.stop_reason).lower() in ("length", "max_tokens"):
            finish = "length"
        else:
            finish = "stop"
        return self._response(prompt_ids, seq.tokens, seq.logprobs, parsed, finish, meta)

    def _response(
        self,
        prompt_ids: list[int],
        comp_ids: list[int],
        logprobs: list[float],
        parsed: ParsedAssistant,
        finish: str,
        meta: dict[str, Any],
    ) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": parsed.content}
        if parsed.tool_calls:
            message["tool_calls"] = parsed.tool_calls
        if parsed.reasoning:
            message["reasoning_content"] = parsed.reasoning
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex[:16]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": self.model_name,
            "prompt_token_ids": list(prompt_ids),
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": finish,
                    "token_ids": list(comp_ids),
                    "logprobs": {"content": [{"logprob": float(x)} for x in logprobs]},
                }
            ],
            "usage": {
                "prompt_tokens": len(prompt_ids),
                "completion_tokens": len(comp_ids),
                "total_tokens": len(prompt_ids) + len(comp_ids),
            },
            META_KEY: meta,
        }
