"""测试夹具：本地可编程 OpenAI 兼容模拟服务（SSE 文本流）。"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class MockChunk:
    text: str = ""
    delay: float = 0.0
    finish_reason: str | None = None


@dataclass
class MockTurn:
    chunks: list[MockChunk] = field(default_factory=list)
    status: int = 200
    error_body: dict[str, object] | None = None


class MockOpenAIServer:
    """在 127.0.0.1 上提供 /v1/chat/completions 流式响应。

    记录收到的每个请求（路径、Authorization、请求体），便于断言请求归属。
    """

    def __init__(self, turns: list[MockTurn] | None = None) -> None:
        self.turns: list[MockTurn] = list(turns or [])
        self.requests: list[dict[str, object]] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802 - http.server 约定
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    body = {}
                with outer._lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "authorization": self.headers.get("Authorization"),
                            "body": body,
                        }
                    )
                    turn = outer.turns.pop(0) if outer.turns else MockTurn(
                        chunks=[MockChunk(text="", finish_reason="stop")]
                    )

                if turn.error_body is not None or turn.status != 200:
                    payload = json.dumps(
                        turn.error_body
                        or {"error": {"message": "mock error", "type": "invalid_request_error"}}
                    ).encode("utf-8")
                    self.send_response(turn.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                for chunk in turn.chunks:
                    if chunk.delay > 0 and outer._stop.wait(chunk.delay):
                        break
                    delta: dict[str, object] = {"role": "assistant", "content": chunk.text}
                    event = {
                        "id": "chatcmpl-mock",
                        "object": "chat.completion.chunk",
                        "model": body.get("model", "mock"),
                        "choices": [
                            {
                                "index": 0,
                                "delta": delta,
                                "finish_reason": chunk.finish_reason,
                            }
                        ],
                    }
                    data = f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()
                    try:
                        self.wfile.write(data)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        return
                try:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    def wait_for_requests(self, count: int, timeout: float = 3.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if len(self.requests) >= count:
                    return True
            time.sleep(0.01)
        return False
