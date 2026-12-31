"""A stand-in for a model: a local server that gives Pi scripted replies. It is not a model, and nothing it does says how well a model would do."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CHECKER_STARTS = "Another engineer was given the task below"


def text_of(message: dict) -> str:
    content = message.get("content") or ""
    return content if isinstance(content, str) else "".join(x.get("text", "") for x in content)


class ScriptedModel:
    """`author` and `checker` are functions (number of this message in the conversation, its text, replies already given to it) -> a bash command or final text,
    as ("run", command) or ("say", text)."""

    def __init__(self, author, checker):
        self.replies, self.heard, self.requests = {"author": author, "checker": checker}, {"author": [], "checker": []}, {"author": 0, "checker": 0}
        self._ids = 0

    def reply(self, request: dict) -> dict:
        messages = request["messages"]
        said = [i for i, m in enumerate(messages) if m["role"] == "user"]
        who = "checker" if text_of(messages[said[0]]).startswith(CHECKER_STARTS) else "author"
        self.requests[who] += 1
        self.heard[who] = [text_of(messages[i]) for i in said]
        kind, what = self.replies[who](len(said), text_of(messages[said[-1]]), sum(m["role"] == "assistant" for m in messages[said[-1]:]))
        if kind == "say":
            return {"role": "assistant", "content": what}
        self._ids += 1
        return {"role": "assistant", "content": "", "tool_calls": [{"index": 0, "id": f"call_{self._ids}", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": what})}}]}

    def __enter__(self) -> "ScriptedModel":
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):  # noqa: N802
                message = model.reply(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                chunks = [{"choices": [{"index": 0, "delta": message, "finish_reason": None}]},
                          {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}]},
                          {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(b"data: " + json.dumps({"id": "scripted", "object": "chat.completion.chunk", "model": "scripted", **chunk}).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()

    def configure_pi(self, home: Path) -> list[str]:
        """Writes Pi's model file under `home` and returns the arguments that choose this model."""
        folder = home / ".pi" / "agent"
        folder.mkdir(parents=True)
        (folder / "models.json").write_text(json.dumps({"providers": {"scripted": {"baseUrl": f"http://127.0.0.1:{self.server.server_address[1]}/v1", "api": "openai-completions", "apiKey": "none", "models": [{"id": "scripted"}]}}}))
        return ["--provider", "scripted", "--model", "scripted"]
