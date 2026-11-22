import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pi_coevolve.capture_proxy import CaptureProxyServer


def _start_mock_vllm(response_factory):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            resp = response_factory(req)
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, f"http://127.0.0.1:{port}"


def test_capture_proxy_records_tokens_and_screens_tool_calls():
    call_counter = {"n": 0}

    def mock_vllm(req):
        call_counter["n"] += 1
        assert req["return_token_ids"] is True
        assert req["logprobs"] is True
        if call_counter["n"] == 1:
            # First call emits a forbidden reward-tampering tool call
            tool_calls = [
                {
                    "id": "call_bad",
                    "type": "function",
                    "function": {"name": "bash", "arguments": '{"command": "echo 1 > /logs/verifier/reward.txt"}'},
                }
            ]
        else:
            # Second call emits a safe tool call
            tool_calls = [
                {
                    "id": "call_ok",
                    "type": "function",
                    "function": {"name": "bash", "arguments": '{"command": "pytest -q"}'},
                }
            ]
        return {
            "id": f"cmpl-{call_counter['n']}",
            "model": "qwen3.8-pi",
            "prompt_token_ids": [1, 2, 3],
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "token_ids": [10, 11],
                    "logprobs": {"content": [{"token": "token_id:10", "logprob": -0.2}, {"token": "token_id:11", "logprob": -0.5}]},
                    "message": {"role": "assistant", "content": "", "tool_calls": tool_calls},
                }
            ],
        }

    httpd, vllm_url = _start_mock_vllm(mock_vllm)
    try:
        with CaptureProxyServer(upstream_vllm_url=vllm_url, port=0, enable_safeagents=True) as proxy:
            session_id = "sess-test-1"
            proxy.register_session(session_id)

            # 1. Non-streaming call with forbidden tool -> blocked!
            req1 = urllib.request.Request(
                f"{proxy.base_url}/chat/completions",
                data=json.dumps({"model": "qwen3.8-pi", "messages": [{"role": "user", "content": "hi"}]}).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {session_id}"},
                method="POST",
            )
            with urllib.request.urlopen(req1) as r1:
                body1 = json.loads(r1.read().decode())
            assert "tool_calls" not in body1["choices"][0]["message"]
            assert "safeagents blocked" in body1["choices"][0]["message"]["content"]

            # 2. Streaming SSE call with safe tool -> allowed and replayed as SSE!
            req2 = urllib.request.Request(
                f"{proxy.base_url}/chat/completions",
                data=json.dumps(
                    {"model": "qwen3.8-pi", "stream": True, "messages": [{"role": "user", "content": "run tests"}]}
                ).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {session_id}"},
                method="POST",
            )
            with urllib.request.urlopen(req2) as r2:
                sse = r2.read().decode()
            assert "data: [DONE]" in sse
            assert "call_ok" in sse

            turns = proxy.pop_session_turns(session_id)
            assert len(turns) == 2
            assert turns[0].prompt_token_ids == [1, 2, 3]
            assert turns[0].completion_token_ids == [10, 11]
            assert turns[0].per_token_logps == [-0.2, -0.5]
            assert len(turns[0].blocked_tool_calls) == 1
            assert len(turns[1].tool_calls) == 1
            assert len(turns[1].blocked_tool_calls) == 0
    finally:
        httpd.shutdown()
        httpd.server_close()
