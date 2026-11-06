"""Python Adapter와 Client Adapter 사이의 통신을 관리한다 (WebSocket 서버)."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

import websockets
from websockets.asyncio.server import ServerConnection, serve

from contracts import ActionResult, SumoFrame, VehicleAction

ActionHandler = Callable[[VehicleAction], Awaitable[ActionResult] | ActionResult]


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
        self._server = await serve(self._handle_client, self._host, self._port)
        print(f"[bridge] listening on ws://{self._host}:{self._port}", flush=True)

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
        try:
            async for raw in connection:
                await self._handle_message(raw)
        except websockets.ConnectionClosed:
            pass
        finally:
            self._clients.discard(connection)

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
        await asyncio.gather(
            *(client.send(payload) for client in list(self._clients)),
            return_exceptions=True,
        )
