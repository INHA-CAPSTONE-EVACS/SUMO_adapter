"""관제 서버가 차량 제어 명령을 직접 넣는 HTTP API (stdlib만 사용).

브리지 WebSocket(`TraciBridgeServer`)은 Client Adapter 전용이고, 이쪽은
**서버/운영자가 어댑터에 직접 쏘는 입구**다. 둘 다 결국 같은 `ActionExecutor`로
들어가므로 입구만 다르고 동작은 동일하다.

    POST /reroute   VehicleAction payload (action 생략 가능, REROUTE로 간주)
    GET  /health

TraCI 호출은 전용 스레드 하나로 직렬화해야 하므로, HTTP 핸들러 스레드에서
직접 부르지 않고 asyncio 루프의 핸들러로 넘긴다.
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Coroutine

from contracts import ActionResult, VehicleAction

ActionHandler = Callable[[VehicleAction], Coroutine[Any, Any, ActionResult]]

#: 한 요청이 TraCI 스레드를 기다리는 최대 시간(초).
#: 스텝 장벽에 걸려 있으면 다음 스텝까지 기다리게 되므로 넉넉히 준다.
REQUEST_TIMEOUT_S = 15.0


class ControlApiServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8767) -> None:
        self._host = host
        self._port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self, loop: asyncio.AbstractEventLoop, handler: ActionHandler) -> None:
        handler_class = _make_handler(loop, handler)
        self._httpd = ThreadingHTTPServer((self._host, self._port), handler_class)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="control-api", daemon=True
        )
        self._thread.start()
        print(f"[control] listening on http://{self._host}:{self._port}", flush=True)

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        self._thread = None


def _make_handler(
    loop: asyncio.AbstractEventLoop, handler: ActionHandler
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802 (stdlib 규약)
            if self.path.rstrip("/") in ("/health", ""):
                self._send(200, {"ok": True})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.rstrip("/") != "/reroute":
                self._send(404, {"ok": False, "error": "not found"})
                return
            try:
                payload = self._read_json()
            except ValueError as error:
                self._send(400, {"ok": False, "error": str(error)})
                return

            payload.setdefault("action", "REROUTE")
            payload.setdefault("executeAt", 0.0)
            try:
                action = VehicleAction.from_dict(payload)
            except (KeyError, TypeError, ValueError) as error:
                self._send(400, {"ok": False, "error": f"invalid payload: {error}"})
                return
            if action.action != "REROUTE":
                self._send(400, {"ok": False, "error": "action must be REROUTE"})
                return
            if not action.waypoints:
                self._send(400, {"ok": False, "error": "waypoints is required"})
                return

            future = asyncio.run_coroutine_threadsafe(handler(action), loop)
            try:
                result = future.result(timeout=REQUEST_TIMEOUT_S)
            except TimeoutError:
                future.cancel()
                self._send(504, {"ok": False, "error": "adapter did not respond in time"})
                return
            except Exception as error:  # 핸들러 내부 예외
                self._send(500, {"ok": False, "error": str(error)})
                return
            # 거절도 정상 응답이다. 실패 원인은 reason에 담긴다.
            self._send(200 if result.success else 409, result.to_dict())

        # --- 내부 --------------------------------------------------------
        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("empty body")
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as error:
                raise ValueError(f"invalid json: {error}") from error
            if not isinstance(payload, dict):
                raise ValueError("body must be a json object")
            return payload

        def _send(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib 시그니처)
            # stdlib 기본 로그는 stderr로 한 줄씩 쏟아진다. 어댑터 로그 형식에 맞춘다.
            print(f"[control] {self.address_string()} {format % args}", flush=True)

    return Handler
