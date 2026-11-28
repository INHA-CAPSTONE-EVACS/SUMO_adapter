"""느린(멈춘) 브리지 클라이언트가 step 루프를 붙잡지 못하는지 확인한다.

실제 사고: 노드 간 TCP가 half-open이 되어 `client.send()`가 영구히 매달리고,
main.py의 `await server.publish_frame(frame)`이 그대로 멈춰 TraCI 장벽 →
SUMO 전체가 정지했다. publish_frame은 반드시 유한 시간에 돌아와야 한다.

실행: ./.venv/bin/python tools/test_bridge_send_timeout.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("EVACS_BRIDGE_SEND_TIMEOUT_S", "1")

from contracts import SumoFrame  # noqa: E402
from traci_bridge_server import SEND_TIMEOUT_S, TraciBridgeServer  # noqa: E402


class StuckClient:
    """send가 영원히 끝나지 않는 클라이언트(half-open TCP 흉내)."""

    def __init__(self) -> None:
        self.closed = False
        self.remote_address = ("10.0.0.9", 55555)

    async def send(self, _payload: str) -> None:
        await asyncio.sleep(3600)

    async def close(self) -> None:
        self.closed = True


async def main() -> int:
    server = TraciBridgeServer()
    stuck = StuckClient()
    server._clients.add(stuck)  # type: ignore[arg-type]

    frame = SumoFrame(simulationTime=1.0, vehicles=[], departedVehicleIds=[], arrivedVehicleIds=[])
    started = time.monotonic()
    await server.publish_frame(frame)
    elapsed = time.monotonic() - started

    ok = elapsed < SEND_TIMEOUT_S + 1 and stuck.closed and not server._clients
    print(
        f"elapsed={elapsed:.2f}s timeout={SEND_TIMEOUT_S}s closed={stuck.closed} "
        f"clients={len(server._clients)}"
    )
    print("SEND TIMEOUT OK" if ok else "SEND TIMEOUT FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
