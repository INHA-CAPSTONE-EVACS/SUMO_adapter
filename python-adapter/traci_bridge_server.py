"""Python Adapter와 Client Adapter 사이의 통신을 관리한다 (WebSocket 서버)."""
from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Awaitable, Callable

import websockets
from websockets.asyncio.server import ServerConnection, serve

from contracts import ActionResult, SumoFrame, VehicleAction

ActionHandler = Callable[[VehicleAction], Awaitable[ActionResult] | ActionResult]

#: 프레임 한 건을 클라이언트에 밀어넣는 데 허용하는 시간(초).
#: 넘으면 그 클라이언트를 끊는다 — 느린 클라이언트 하나가 step 루프를 붙잡으면
#: TraCI 동기화 장벽이 멈춰 **SUMO 전체가 정지한다**(실제로 겪음).
SEND_TIMEOUT_S = float(os.environ.get("EVACS_BRIDGE_SEND_TIMEOUT_S", "5"))
#: keepalive. 노드 간 TCP가 half-open으로 죽는 것을 서버 쪽에서도 감지해야 한다.
PING_INTERVAL_S = float(os.environ.get("EVACS_BRIDGE_PING_INTERVAL_S", "10"))
PING_TIMEOUT_S = float(os.environ.get("EVACS_BRIDGE_PING_TIMEOUT_S", "10"))


class TraciBridgeServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self._host = host
        self._port = port
        self._clients: set[ServerConnection] = set()
        self._server: Any = None
        self._on_action: ActionHandler | None = None

    def on_action(self, handler: ActionHandler) -> None:
        """차량 제어 명령 수신 시 호출할 ActionExecutor 핸들러를 등록한다."""
        self._on_action = handler

    async def start(self) -> None:
        """WebSocket 서버 시작."""
        self._server = await serve(
            self._handle_client,
            self._host,
            self._port,
            ping_interval=PING_INTERVAL_S,
            ping_timeout=PING_TIMEOUT_S,
        )
        print(
            f"[bridge] listening on ws://{self._host}:{self._port} "
            f"(ping {PING_INTERVAL_S:.0f}/{PING_TIMEOUT_S:.0f}s,"
            f" send timeout {SEND_TIMEOUT_S:.0f}s)",
            flush=True,
        )

    async def publish_frame(self, frame: SumoFrame) -> None:
        """수집한 SUMO 차량 상태를 Node.js로 전달한다."""
        await self._broadcast({"type": "SUMO_FRAME", "payload": frame.to_dict()})

    async def publish_result(self, result: ActionResult) -> None:
        await self._broadcast({"type": "ACTION_RESULT", "payload": result.to_dict()})

    async def stop(self) -> None:
        """서버 종료 및 연결 정리."""
        for client in list(self._clients):
            await client.close()
        self._clients.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    # --- 내부 ------------------------------------------------------------
    async def _handle_client(self, connection: ServerConnection) -> None:
        self._clients.add(connection)
        peer = self._peer(connection)
        print(f"[bridge] 클라이언트 접속: {peer} (총 {len(self._clients)}개)", flush=True)
        try:
            async for raw in connection:
                await self._handle_message(raw)
        except websockets.ConnectionClosed:
            pass
        finally:
            self._clients.discard(connection)
            print(f"[bridge] 클라이언트 해제: {peer} (총 {len(self._clients)}개)", flush=True)

    async def _handle_message(self, raw: str | bytes) -> None:
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            return
        if message.get("type") != "VEHICLE_ACTION" or self._on_action is None:
            return
        action = VehicleAction.from_dict(message["payload"])
        result = self._on_action(action)
        if asyncio.iscoroutine(result):
            result = await result
        await self.publish_result(result)

    async def _broadcast(self, message: dict[str, Any]) -> None:
        if not self._clients:
            return
        payload = json.dumps(message)
        clients = list(self._clients)
        results = await asyncio.gather(
            *(self._send(client, payload) for client in clients),
            return_exceptions=True,
        )
        # 전송 실패를 삼키지 않는다. 삼키면 "프레임을 보내고 있다"고 착각하게 된다.
        for client, outcome in zip(clients, results):
            if not isinstance(outcome, BaseException):
                continue
            if isinstance(outcome, websockets.ConnectionClosed):
                continue  # _handle_client의 해제 로그로 이미 보인다
            print(
                f"[bridge] 전송 실패 → 연결 종료: {self._peer(client)}"
                f" ({type(outcome).__name__}: {outcome})",
                flush=True,
            )
            self._clients.discard(client)
            await self._close_quietly(client)

    async def _send(self, client: ServerConnection, payload: str) -> None:
        """느린 클라이언트에 영원히 매달리지 않도록 타임아웃을 건다."""
        await asyncio.wait_for(client.send(payload), timeout=SEND_TIMEOUT_S)

    async def _close_quietly(self, client: ServerConnection) -> None:
        try:
            await client.close()
        except Exception:
            pass

    @staticmethod
    def _peer(client: ServerConnection) -> str:
        try:
            host, port = client.remote_address[:2]
            return f"{host}:{port}"
        except Exception:
            return "unknown"
