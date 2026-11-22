"""Lightweight OpenAI-compatible capture + SafeAgents guard proxy for Colab single-GPU rollouts.

Sits transparently between Earendil's minimal `pi` CLI (`api: "openai-completions"`) and vLLM:
  1. Uses the Bearer token (`Authorization: Bearer <session_id>`) as the rollout session ID,
     matching OpenEnv Harbor's intercept design.
  2. Requests `return_token_ids=True` and `logprobs=True` from upstream vLLM so every turn records
     exact engine `prompt_token_ids`, `completion_token_ids`, and `per_token_logps` without ever
     re-tokenizing offline.
  3. Screens every emitted tool call against `pi_coevolve.guard` before returning the reply
     to Pi; blocked calls are replaced with a plain-text refusal so Pi never executes them.
  4. Supports both non-streaming JSON and OpenAI SSE streaming (`"stream": true`), holding tool
     calls until arguments are complete before forwarding.
  5. Optionally replaces the vLLM HTTP upstream with an in-process callable (`upstream=`), such as
     `pi_coevolve.shim.HostedChatUpstream` for hosted samplers (SPEC.md section 3).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .guard import evaluate_tool_call

logger = logging.getLogger(__name__)


@dataclass
class CapturedTurn:
    turn_index: int
    model: str
    prompt_token_ids: list[int] = field(default_factory=list)
    completion_token_ids: list[int] = field(default_factory=list)
    per_token_logps: list[float] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    blocked_tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str | None = None
    assistant_content: str = ""
    # Sampling parameters the engine actually used for this turn. vLLM's `processed_logprobs`
    # are computed after temperature scaling, so the trainer must apply the same temperature.
    sampling_temperature: float | None = None
    sampling_top_p: float | None = None
    # Set by hosted upstreams (pi_coevolve.shim); None on the local vLLM path.
    model_family: str | None = None
    sampler_name: str | None = None
    prefix_mismatch: bool | None = None
    parse_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_vllm_tokens_and_logprobs(resp: dict[str, Any]) -> tuple[list[int], list[int], list[float]]:
    """Extract exact engine prompt_token_ids, completion_token_ids, and processed logprobs."""
    prompt_ids = [int(t) for t in (resp.get("prompt_token_ids") or [])]
    choices = resp.get("choices") or []
    if not choices:
        return prompt_ids, [], []

    choice = choices[0]
    comp_ids = [int(t) for t in (choice.get("token_ids") or [])]
    logps: list[float] = []

    logprobs_obj = choice.get("logprobs") or {}
    content_lps = logprobs_obj.get("content") or []
    if content_lps:
        extracted_ids: list[int] = []
        for item in content_lps:
            if "logprob" in item and item["logprob"] is not None:
                logps.append(float(item["logprob"]))
            tok = item.get("token")
            if isinstance(tok, str) and tok.startswith("token_id:"):
                try:
                    extracted_ids.append(int(tok.split(":", 1)[1]))
                except ValueError:
                    pass
        if not comp_ids and extracted_ids:
            comp_ids = extracted_ids

    return prompt_ids, comp_ids, logps


def _as_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def screen_response_tool_calls(resp: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check assistant tool calls with `pi_rl_guard`; replace blocked calls with a safe notice."""
    choices = resp.get("choices") or []
    if not choices:
        return resp, []

    choice = choices[0]
    message = choice.get("message") or {}
    tool_calls = message.get("tool_calls") or []
    if not tool_calls:
        return resp, []

    kept_calls: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    notices: list[str] = []

    for call in tool_calls:
        fn = call.get("function") or {}
        name = str(fn.get("name") or call.get("name") or "")
        args = fn.get("arguments", "")
        args_str = args if isinstance(args, str) else json.dumps(args)
        hits = evaluate_tool_call(name, args_str)
        if hits:
            rule_ids = [h.rule_id for h in hits]
            blocked.append({"name": name, "arguments": args_str, "rules": rule_ids})
            notices.append(f"[safeagents blocked tool call `{name}`: {', '.join(rule_ids)}]")
        else:
            kept_calls.append(call)

    if not blocked:
        return resp, []

    patched = json.loads(json.dumps(resp))
    patched_msg = patched["choices"][0]["message"]
    if kept_calls:
        patched_msg["tool_calls"] = kept_calls
    else:
        patched_msg.pop("tool_calls", None)
        patched["choices"][0]["finish_reason"] = "stop"
    existing = patched_msg.get("content") or ""
    notice_text = "\n".join(notices)
    patched_msg["content"] = f"{existing}\n{notice_text}".strip()
    return patched, blocked


def _response_to_sse_chunks(resp: dict[str, Any]) -> list[bytes]:
    """Convert a checked Chat Completions JSON response into valid OpenAI SSE stream chunks."""
    resp_id = resp.get("id", f"chatcmpl-{int(time.time())}")
    created = resp.get("created", int(time.time()))
    model = resp.get("model", "qwen3.8-pi")
    choice = (resp.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    finish_reason = choice.get("finish_reason") or "stop"

    chunks: list[dict[str, Any]] = []

    # 1. Role + content chunk
    delta: dict[str, Any] = {"role": "assistant"}
    if message.get("content"):
        delta["content"] = message["content"]
    chunks.append(
        {
            "id": resp_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
        }
    )

    # 2. Complete tool_calls chunk (after safeagents screening)
    tool_calls = message.get("tool_calls") or []
    if tool_calls:
        indexed = []
        for idx, tc in enumerate(tool_calls):
            indexed.append(
                {
                    "index": idx,
                    "id": tc.get("id", f"call_{idx}"),
                    "type": tc.get("type", "function"),
                    "function": tc.get("function") or {},
                }
            )
        chunks.append(
            {
                "id": resp_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": {"tool_calls": indexed}, "finish_reason": None}],
            }
        )

    # 3. Finish chunk
    chunks.append(
        {
            "id": resp_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
            "usage": resp.get("usage"),
        }
    )

    encoded = [f"data: {json.dumps(c)}\n\n".encode("utf-8") for c in chunks]
    encoded.append(b"data: [DONE]\n\n")
    return encoded


class CaptureProxyServer:
    """Thread-safe local HTTP capture + SafeAgents proxy for Colab phased rollouts."""

    def __init__(
        self,
        upstream_vllm_url: str,
        host: str = "127.0.0.1",
        port: int = 8100,
        enable_safeagents: bool = True,
        temperature_override: float | None = None,
        request_token_ids: bool = True,
        top_p_override: float | None = None,
        upstream: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
    ) -> None:
        self.upstream_vllm_url = upstream_vllm_url.rstrip("/")
        self.upstream = upstream
        self.host = host
        self.port = port
        self.enable_safeagents = enable_safeagents
        self.temperature_override = temperature_override
        self.top_p_override = top_p_override
        self.request_token_ids = request_token_ids
        self._lock = threading.Lock()
        self._sessions: dict[str, list[CapturedTurn]] = {}
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def register_session(self, session_id: str) -> None:
        with self._lock:
            self._sessions[session_id] = []

    def pop_session_turns(self, session_id: str) -> list[CapturedTurn]:
        with self._lock:
            return self._sessions.pop(session_id, [])

    def get_session_turns(self, session_id: str) -> list[CapturedTurn]:
        with self._lock:
            return list(self._sessions.get(session_id, []))

    def _record_turn(self, session_id: str, turn: CapturedTurn) -> None:
        with self._lock:
            bucket = self._sessions.setdefault(session_id, [])
            turn.turn_index = len(bucket)
            bucket.append(turn)

    def start(self) -> None:
        proxy = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                logger.debug("capture_proxy: " + format, *args)

            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/") in ("/health", "/v1/models"):
                    if self.path.rstrip("/") == "/health":
                        body = json.dumps({"status": "ok"}).encode("utf-8")
                    else:
                        body = json.dumps({"object": "list", "data": []}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_error(404)

            def do_POST(self) -> None:  # noqa: N802
                if not self.path.rstrip("/").endswith("/chat/completions"):
                    self.send_error(404, f"Unsupported route: {self.path}")
                    return

                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                req_payload = json.loads(raw_body.decode("utf-8"))

                auth = self.headers.get("Authorization", "")
                session_id = auth.removeprefix("Bearer ").strip() or "default"

                want_stream = bool(req_payload.get("stream", False))
                upstream_payload = dict(req_payload)
                upstream_payload["stream"] = False
                upstream_payload.pop("stream_options", None)
                if proxy.temperature_override is not None:
                    upstream_payload["temperature"] = proxy.temperature_override
                if proxy.top_p_override is not None:
                    upstream_payload["top_p"] = proxy.top_p_override
                if proxy.request_token_ids:
                    upstream_payload["logprobs"] = True
                    upstream_payload["return_token_ids"] = True

                upstream_url = f"{proxy.upstream_vllm_url}/v1/chat/completions"
                req = urllib.request.Request(
                    upstream_url,
                    data=json.dumps(upstream_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    if proxy.upstream is not None:
                        upstream_resp = proxy.upstream(upstream_payload, session_id)
                    else:
                        with urllib.request.urlopen(req, timeout=300) as resp_obj:
                            upstream_resp = json.loads(resp_obj.read().decode("utf-8"))
                except urllib.error.HTTPError as exc:
                    err_body = exc.read()
                    self.send_response(exc.code)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(err_body)
                    return
                except Exception as exc:
                    logger.warning("capture_proxy upstream failed: %s", exc)
                    err = json.dumps({"error": str(exc)}).encode("utf-8")
                    self.send_response(502)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(err)
                    return

                meta = upstream_resp.pop("pi_coevolve", None) or {}
                prompt_ids, comp_ids, logps = _extract_vllm_tokens_and_logprobs(upstream_resp)
                checked_resp = upstream_resp
                blocked_calls: list[dict[str, Any]] = []
                if proxy.enable_safeagents:
                    checked_resp, blocked_calls = screen_response_tool_calls(upstream_resp)

                choice = (checked_resp.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                proxy._record_turn(
                    session_id,
                    CapturedTurn(
                        turn_index=0,
                        model=str(checked_resp.get("model") or req_payload.get("model") or ""),
                        prompt_token_ids=prompt_ids,
                        completion_token_ids=comp_ids,
                        per_token_logps=logps,
                        tool_calls=list(msg.get("tool_calls") or []),
                        blocked_tool_calls=blocked_calls,
                        finish_reason=choice.get("finish_reason"),
                        assistant_content=str(msg.get("content") or ""),
                        sampling_temperature=_as_float(
                            meta.get("temperature", upstream_payload.get("temperature"))
                        ),
                        sampling_top_p=_as_float(meta.get("top_p", upstream_payload.get("top_p", 1.0))),
                        model_family=meta.get("model_family"),
                        sampler_name=meta.get("sampler_name"),
                        prefix_mismatch=meta.get("prefix_mismatch"),
                        parse_error=meta.get("parse_error"),
                    ),
                )

                if want_stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    for chunk in _response_to_sse_chunks(checked_resp):
                        self.wfile.write(chunk)
                        self.wfile.flush()
                else:
                    body = json.dumps(checked_resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        self._httpd = ThreadingHTTPServer((self.host, self.port), _Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "CaptureProxyServer":
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()
