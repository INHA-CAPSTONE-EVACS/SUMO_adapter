"""SUMO Adapter 진입점.

기본 구성은 **attached 모드**다. 상황(차량 투입·주행)은 `EVACS-SUMO-Continuous/app.py`가
만들고, 이 어댑터는 두 번째 TraCI 클라이언트로 붙어 상태를 읽고 제어 명령만 적용한다.

다중 클라이언트 모드에서 SUMO는 **모든 클라이언트가 simulationStep()을 호출해야**
한 스텝 진행한다. 따라서 이 어댑터도 매 스텝 step()을 호출하지만, 이는 시뮬레이션을
"주도"하는 것이 아니라 동기화 장벽(barrier)에 참여하는 것이다. 진행 속도·일시정지·
차량 투입 정책은 전부 app.py가 쥔다.

모든 TraCI 호출은 전용 단일 스레드에서 직렬 실행한다.
(TraCI는 스레드 안전하지 않고, step()은 다른 클라이언트를 기다리며 블로킹된다.
 asyncio 루프를 막지 않으려면 별도 스레드가 필요하다.)
"""
from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from action_executor import ActionExecutor
from contracts import ActionResult, TraciConfig, VehicleAction
from control_api import ControlApiServer
from state_collector import StateCollector
from traci_bridge_server import TraciBridgeServer
from traci_gateway import TraciGateway

#: 1이면 standalone 모드 — 이 어댑터가 유일한 TraCI 클라이언트로 SUMO를 직접 돌린다.
#: 0(기본)이면 attached 모드 — app.py가 1번 클라이언트, 어댑터가 2번.
STANDALONE = os.environ.get("EVACS_STANDALONE", "0") == "1"
#: standalone 모드에서만 쓰는 수집 주기. attached 모드의 속도는 app.py가 정한다.
COLLECT_INTERVAL_SECONDS = float(os.environ.get("EVACS_COLLECT_INTERVAL", "1.0"))


async def main() -> None:
    config = TraciConfig(
        host=os.environ.get("EVACS_TRACI_HOST", "127.0.0.1"),
        port=int(os.environ.get("EVACS_TRACI_PORT", "8813")),
        order=0 if STANDALONE else int(os.environ.get("EVACS_TRACI_ORDER", "2")),
    )

    gateway = TraciGateway()
    collector = StateCollector(gateway)
    executor = ActionExecutor(gateway)

    # 모든 TraCI 호출을 직렬화하는 전용 스레드
    traci_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="traci")
    loop = asyncio.get_running_loop()

    async def on_traci_thread(fn, *args):
        return await loop.run_in_executor(traci_pool, fn, *args)

    # 1. SUMO TraCI 연결
    try:
        await on_traci_thread(gateway.connect, config)
    except Exception as error:
        print(f"[sumo-adapter] TraCI 연결 실패: {error}", flush=True)
        if not STANDALONE:
            print(
                "  체크리스트:\n"
                "  1) app.py를 EVACS_NUM_CLIENTS=2 로 실행했는가?\n"
                "     (환경변수 없이 실행하면 app.py가 포트를 독점해 'Connection refused'가 난다)\n"
                "  2) app.py 로그에 '[EVACS] TraCI 다중 클라이언트 모드' 가 찍혔는가?\n"
                f"  3) 포트가 맞는가? 지금 {config.host}:{config.port} 로 시도했다.\n"
                "     (roads.net.xml 로딩에 20~40초 걸린다. 위 로그가 뜬 뒤에 붙일 것)\n"
                "  app.py 없이 단독으로 돌리려면 EVACS_STANDALONE=1 을 쓴다.",
                flush=True,
            )
        traci_pool.shutdown(wait=False)
        raise SystemExit(1)
    mode = "standalone" if STANDALONE else f"attached(order={config.order})"
    print(f"[sumo-adapter] traci connected: {config.host}:{config.port} [{mode}]", flush=True)

    # 2. Client Adapter와 통신할 WebSocket 서버 시작
    server = TraciBridgeServer(
        host=os.environ.get("EVACS_BRIDGE_HOST", "127.0.0.1"),
        port=int(os.environ.get("EVACS_BRIDGE_PORT", "8765")),
    )

    async def handle_action(action: VehicleAction) -> ActionResult:
        result = await on_traci_thread(executor.execute, action)
        status = "ok" if result.success else f"fail({result.reason})"
        detail = ""
        if result.route is not None:
            detail = (
                f" → {result.route.destinationEdgeId}"
                f" ({result.route.edgeCount}엣지 {result.route.distanceM:.0f}m"
                f" {result.route.travelTimeS:.0f}s, snap {result.route.maxSnapDistanceM:.0f}m)"
            )
        print(
            f"[action] {action.vehicleId} {action.action} @{action.executeAt:.1f}"
            f" → {status}{detail}",
            flush=True,
        )
        return result

    server.on_action(handle_action)
    await server.start()

    # 2-1. 관제 서버/운영자가 직접 쏘는 HTTP 입구 (브리지와 같은 ActionExecutor로 들어간다)
    control = ControlApiServer(
        host=os.environ.get("EVACS_CONTROL_HOST", "127.0.0.1"),
        port=int(os.environ.get("EVACS_CONTROL_PORT", "8767")),
    )
    control.start(loop, handle_action)

    def step_and_collect():
        # attached 모드에서도 step()을 호출해야 SUMO가 진행된다(동기화 장벽).
        gateway.step()
        return collector.collect()

    # 3. 스텝 동기화 + 상태 수집 + 프레임 전송
    try:
        while True:
            frame = await on_traci_thread(step_and_collect)
            for vehicle_id in frame.arrivedVehicleIds:
                executor.forget(vehicle_id)
            await server.publish_frame(frame)
            if STANDALONE:
                await asyncio.sleep(COLLECT_INTERVAL_SECONDS)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        control.stop()
        await server.stop()
        await on_traci_thread(gateway.disconnect)
        traci_pool.shutdown(wait=False)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
