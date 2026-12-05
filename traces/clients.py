"""Model clients for trace generation.

* ``OpenAICompatClient``: any OpenAI-compatible /chat/completions endpoint: Tinker's
  OpenAI-compatible API (beta), Baseten, vLLM, OpenRouter, a hosted teacher. Uses native
  ``tools`` when the endpoint accepts them, else falls back to Qwen/Hermes-style
  ``<tool_call>{...}</tool_call>`` text (``tool_protocol="auto"``).
* ``TinkerSDKClient``: Tinker's native sampler via the ``tinker`` SDK and a
  ``tinker_cookbook`` renderer. Slower to set up, but returns token ids and logprobs,
  which RL needs. UNTESTED here (no key in this sandbox); API names follow Tinker's docs.
* ``ScriptedClient``: replays fixed tool calls. Offline tests only; its traces are
  labeled provider="scripted" and the SFT filter always drops them.

API keys are read from an environment variable named by the caller and are never stored
in traces or printed.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
THINK_RE = re.compile(r"<think>(.*?)</think>", re.S)


@dataclass
class ParsedCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatResponse:
    content: str
    tool_calls: list[ParsedCall]
    finish_reason: str | None
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int = 0
    reasoning: str | None = None
    prompt_token_ids: list[int] | None = None
    completion_token_ids: list[int] | None = None
    logprobs: list[float] | None = None
    usage_estimated: bool = False
    served_model: str | None = None  # the model name the endpoint says answered, if it reports one


class ChatClient(Protocol):
    provider: str
    model: str
    base_url: str | None
    temperature: float
    max_tokens: int

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ChatResponse: ...


def approx_tokens(obj: Any) -> int:
    return max(1, len(json.dumps(obj, ensure_ascii=False)) // 4)


def tools_as_text(tools: list[dict[str, Any]]) -> str:
    """Tool block in the Qwen/Hermes format, for endpoints without native tool calling."""
    sigs = "\n".join(json.dumps(t["function"], ensure_ascii=False) for t in tools)
    return (
        "\n\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\n"
        "You are provided with function signatures within <tools></tools> XML tags:\n<tools>\n"
        f"{sigs}\n</tools>\n\nFor each function call, return a json object with function name and arguments "
        'within <tool_call></tool_call> XML tags:\n<tool_call>\n{"name": <function-name>, "arguments": <args-json-object>}\n</tool_call>'
    )


def to_text_protocol(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Canonical OpenAI messages -> plain-text messages with tool calls/results inlined."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "system":
            out.append({"role": "system", "content": (m.get("content") or "") + tools_as_text(tools)})
        elif m["role"] == "assistant" and m.get("tool_calls"):
            calls = "".join(
                "\n<tool_call>\n" + json.dumps({"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")},
                                               ensure_ascii=False) + "\n</tool_call>"
                for c in m["tool_calls"])
            out.append({"role": "assistant", "content": (m.get("content") or "") + calls})
        elif m["role"] == "tool":
            block = f"<tool_response>\n{m.get('content') or ''}\n</tool_response>"
            if out and out[-1]["role"] == "user" and out[-1]["content"].startswith("<tool_response>"):
                out[-1]["content"] += "\n" + block
            else:
                out.append({"role": "user", "content": block})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


def parse_text_tool_calls(text: str) -> tuple[str, list[ParsedCall], str | None]:
    reasoning = None
    mt = THINK_RE.search(text)
    if mt:
        reasoning = mt.group(1).strip()
        text = THINK_RE.sub("", text)
    calls = []
    for m in TOOL_CALL_RE.finditer(text):
        try:
            obj = json.loads(m.group(1))
            args = obj.get("arguments", {})
            if isinstance(args, str):
                args = json.loads(args)
            calls.append(ParsedCall(f"call_{uuid.uuid4().hex[:10]}", str(obj["name"]), dict(args)))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
    content = TOOL_CALL_RE.sub("", text).strip()
    return content, calls, reasoning


class EndpointError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status, self.body = status, body


@dataclass
class OpenAICompatClient:
    base_url: str
    model: str
    api_key_env: str = "OPENAI_API_KEY"
    temperature: float = 0.6
    max_tokens: int = 4096
    tool_protocol: str = "auto"  # auto | native | text
    provider: str = "openai-compatible"
    timeout_s: float = 300.0
    extra_body: dict[str, Any] = field(default_factory=dict)

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = os.environ.get(self.api_key_env, "")
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(self.base_url.rstrip("/") + "/chat/completions",
                                     data=json.dumps(payload).encode(), headers=headers, method="POST")
        delay = 2.0
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="replace")
                if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise EndpointError(e.code, body) from None
            except urllib.error.URLError:
                if attempt < 3:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise
        raise RuntimeError("unreachable")

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ChatResponse:
        base = {"model": self.model, "temperature": self.temperature, "max_tokens": self.max_tokens, **self.extra_body}
        if not tools:
            resp = self._post({**base, "messages": messages})
            return self._from_native(resp, messages)
        if self.tool_protocol in ("auto", "native"):
            try:
                resp = self._post({**base, "messages": messages, "tools": tools, "tool_choice": "auto"})
                return self._from_native(resp, messages)
            except EndpointError as e:
                if self.tool_protocol == "native" or e.status not in (400, 404, 422):
                    raise
                self.tool_protocol = "text"  # endpoint rejected `tools`; switch for the rest of the run
        resp = self._post({**base, "messages": to_text_protocol(messages, tools)})
        msg = (resp.get("choices") or [{}])[0].get("message") or {}
        content, calls, reasoning = parse_text_tool_calls(msg.get("content") or "")
        return self._finish(resp, content, calls, reasoning or msg.get("reasoning_content"), messages)

    def _from_native(self, resp: dict[str, Any], messages) -> ChatResponse:
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function") or {}
            raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except json.JSONDecodeError:
                args = {"_unparsed": raw}
            calls.append(ParsedCall(c.get("id") or f"call_{uuid.uuid4().hex[:10]}", fn.get("name", ""), args))
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or msg.get("reasoning")
        if not calls and "<tool_call>" in content:  # model wrote text tool calls despite native tools
            content, calls, r2 = parse_text_tool_calls(content)
            reasoning = reasoning or r2
        return self._finish(resp, content, calls, reasoning, messages)

    def _finish(self, resp, content, calls, reasoning, messages) -> ChatResponse:
        usage = resp.get("usage") or {}
        choice = (resp.get("choices") or [{}])[0]
        est = not usage
        pt = int(usage.get("prompt_tokens") or approx_tokens(messages))
        ct = int(usage.get("completion_tokens") or approx_tokens(content) + sum(approx_tokens(c.arguments) for c in calls))
        cached = int(((usage.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0)
        return ChatResponse(content, calls, choice.get("finish_reason"), pt, ct, cached, reasoning, usage_estimated=est,
                            served_model=resp.get("model"))


class TinkerSDKClient:
    """Native Tinker sampling with token ids + logprobs (for RL rollouts). UNTESTED in this repo's CI.

    Follows Tinker's documented API: ServiceClient().create_sampling_client(base_model=...),
    sampling_client.sample(prompt=ModelInput, num_samples=1, sampling_params=SamplingParams(...)),
    and tinker_cookbook renderers (get_renderer(name, tokenizer), build_generation_prompt,
    get_stop_sequences). Tools go in the system prompt as text and tool calls are parsed from
    the decoded completion, so it does not depend on renderer tool-call support.
    """

    provider = "tinker"
    base_url = None

    def __init__(self, model: str, renderer: str = "qwen3", temperature: float = 0.8, max_tokens: int = 4096,
                 model_path: str | None = None):
        import tinker  # noqa: F401  (pip install tinker tinker-cookbook)
        from tinker_cookbook import renderers, tokenizer_utils

        if not os.environ.get("TINKER_API_KEY"):
            raise RuntimeError("TINKER_API_KEY is not set")
        self.tinker = tinker
        self.model, self.temperature, self.max_tokens = model, temperature, max_tokens
        sc = tinker.ServiceClient()
        kw = {"model_path": model_path} if model_path else {"base_model": model}
        self.sampler = sc.create_sampling_client(**kw)
        self.tokenizer = tokenizer_utils.get_tokenizer(model)
        self.renderer = renderers.get_renderer(renderer, self.tokenizer)

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ChatResponse:
        text_msgs = to_text_protocol(messages, tools)
        prompt = self.renderer.build_generation_prompt(text_msgs)
        params = self.tinker.types.SamplingParams(max_tokens=self.max_tokens, temperature=self.temperature,
                                                  stop=self.renderer.get_stop_sequences())
        fut = self.sampler.sample(prompt=prompt, num_samples=1, sampling_params=params)
        result = fut.result() if hasattr(fut, "result") else fut
        seq = result.sequences[0]
        text = self.tokenizer.decode(seq.tokens, skip_special_tokens=True)
        content, calls, reasoning = parse_text_tool_calls(text)
        prompt_ids = prompt.to_ints()
        return ChatResponse(content, calls, getattr(seq, "stop_reason", None), len(prompt_ids), len(seq.tokens), 0,
                            reasoning, prompt_ids, list(seq.tokens), list(getattr(seq, "logprobs", None) or []))


class ScriptedClient:
    """Emits a fixed list of tool calls, one per turn, then a final message. For offline tests."""

    provider = "scripted"
    base_url = None
    temperature = 0.0
    max_tokens = 0

    def __init__(self, calls: list[tuple[str, dict[str, Any]]], final: str = "Done.", model: str = "scripted-oracle"):
        self.calls, self.final, self.model, self.i = list(calls), final, model, 0

    def chat(self, messages, tools) -> ChatResponse:
        if self.i < len(self.calls):
            name, args = self.calls[self.i]
            self.i += 1
            return ChatResponse("", [ParsedCall(f"call_{self.i}", name, args)], "tool_calls", approx_tokens(messages), 20)
        return ChatResponse(self.final, [], "stop", approx_tokens(messages), 10)


def make_client(provider: str, model: str, base_url: str | None = None, api_key_env: str | None = None,
                temperature: float = 0.6, max_tokens: int = 4096, tool_protocol: str = "auto", renderer: str = "qwen3") -> ChatClient:
    if provider == "tinker-oai":
        return OpenAICompatClient(base_url or os.environ.get("TINKER_OAI_BASE_URL",
                                  "https://tinker.thinkingmachines.dev/services/tinker-prod/oai/api/v1"),
                                  model, api_key_env or "TINKER_API_KEY", temperature, max_tokens, tool_protocol, provider="tinker-oai")
    if provider == "tinker":
        return TinkerSDKClient(model, renderer=renderer, temperature=temperature, max_tokens=max_tokens)
    if provider == "openai-compatible":
        if not base_url:
            raise ValueError("--base-url is required for openai-compatible")
        return OpenAICompatClient(base_url, model, api_key_env or "OPENAI_API_KEY", temperature, max_tokens, tool_protocol)
    raise ValueError(f"unknown provider {provider!r}")
