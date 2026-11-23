"""REROUTE 동작을 실제 SUMO에 붙여서 검증한다 (어댑터/브리지 없이 단독 실행).

app.py가 쓰는 포트와 겹치지 않게 전용 TraCI 포트로 SUMO를 직접 띄운다.

    cd python-adapter
    ./.venv/bin/python tools/test_reroute.py [시나리오 디렉터리]
"""
from __future__ import annotations

import os
import random
import subprocess
import sys
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_SCENARIO = ROOT.parents[1] / "EVACS-Test" / "scenario-inhadae-wide"
TRACI_PORT = int(os.environ.get("EVACS_TEST_TRACI_PORT", "8899"))


def ensure_proj_data() -> None:
    """macOS EclipseSUMO는 proj.db가 중첩 프레임워크 안에 있어 convertGeo가 깨진다."""
    if os.environ.get("PROJ_DATA"):
        return
    framework = Path("/Library/Frameworks/EclipseSUMO.framework")
    if not framework.is_dir():
        return
    found = subprocess.run(
        ["find", str(framework), "-name", "proj.db"], capture_output=True, text=True
    ).stdout.split("\n")
    if found and found[0]:
        os.environ["PROJ_DATA"] = str(Path(found[0]).parent)


def main() -> int:
    scenario = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_SCENARIO
    net_file = scenario / "roads.net.xml"
    route_file = scenario / "cars.rou.xml"
    for path in (net_file, route_file):
        if not path.is_file():
            print(f"FAIL 파일 없음: {path}")
            return 1

    ensure_proj_data()
    import traci  # noqa: E402 (PROJ_DATA 설정 후 import)

    from contracts import GeoPoint  # noqa: E402
    from traci_gateway import TraciGateway  # noqa: E402

    print(f"[test] SUMO 기동 (net 로딩에 수십 초 걸릴 수 있다): {scenario.name}")
    traci.start(
        ["sumo", "-n", str(net_file), "-r", str(route_file), "--no-step-log", "true"],
        port=TRACI_PORT,
    )
    failures: list[str] = []
    try:
        gateway = TraciGateway()
        # traci.start가 이미 연결을 잡았으므로 connect()는 부르지 않는다.

        for _ in range(200):
            traci.simulationStep()
            if traci.vehicle.getIDList():
                break
        vehicles = traci.vehicle.getIDList()
        if not vehicles:
            print("FAIL 차량이 한 대도 출발하지 않았다")
            return 1
        vehicle_id = vehicles[0]

        # 승용차가 다닐 수 있는 일반 엣지 중에서 목적지/경유지를 뽑는다.
        drivable = [
            edge
            for edge in traci.edge.getIDList()
            if not edge.startswith(":") and cast(int, traci.edge.getLaneNumber(edge)) > 0
        ]
        random.seed(7)

        def edge_to_geo(edge_id: str) -> GeoPoint:
            length = cast(float, traci.lane.getLength(f"{edge_id}_0"))
            lon, lat = traci.simulation.convert2D(edge_id, length / 2, 0, toGeo=True)
            return GeoPoint(latitude=lat, longitude=lon)

        before = list(traci.vehicle.getRoute(vehicle_id))

        # 1. 목적지만 주고 리라우팅
        destination = None
        info = None
        for candidate in random.sample(drivable, min(60, len(drivable))):
            if candidate == traci.vehicle.getRoadID(vehicle_id):
                continue
            try:
                info = gateway.reroute(vehicle_id, [edge_to_geo(candidate)])
            except Exception:
                continue
            destination = candidate
            break
        if destination is None or info is None:
            print("FAIL 도달 가능한 목적지를 하나도 못 찾았다")
            return 1
        after = list(traci.vehicle.getRoute(vehicle_id))
        print(f"[test] 목적지 변경: {before[-1]} → {after[-1]} ({info.edgeCount}엣지 {info.distanceM:.0f}m)")
        if after[-1] != info.destinationEdgeId:
            failures.append("목적지가 요청한 엣지와 다르다")
        if after == before:
            failures.append("경로가 그대로다")
        if info.distanceM <= 0:
            failures.append("distanceM이 0 이하")

        # 2. 경유지를 끼워서 리라우팅 → 경유 엣지가 실제 경로에 포함돼야 한다
        for candidate in random.sample(drivable, min(60, len(drivable))):
            try:
                via_info = gateway.reroute(
                    vehicle_id, [edge_to_geo(candidate), edge_to_geo(destination)]
                )
            except Exception:
                continue
            route = list(traci.vehicle.getRoute(vehicle_id))
            print(f"[test] 경유지 적용: via={via_info.viaEdgeIds} → {via_info.destinationEdgeId}")
            if via_info.viaEdgeIds and not all(e in route for e in via_info.viaEdgeIds):
                failures.append("경유 엣지가 적용된 경로에 없다")
            if route[-1] != via_info.destinationEdgeId:
                failures.append("경유지를 넣었더니 목적지가 바뀌었다")
            break
        else:
            failures.append("경유지 리라우팅이 한 번도 성공하지 않았다")

        # 3. 도로망에서 멀리 떨어진 좌표는 거절돼야 한다
        try:
            gateway.reroute(vehicle_id, [GeoPoint(latitude=35.0, longitude=129.0)])
        except ValueError as error:
            print(f"[test] 먼 좌표 거절 OK: {error}")
        else:
            failures.append("도로망 밖 좌표가 거절되지 않았다")

        # 4. waypoints가 비면 거절돼야 한다
        try:
            gateway.reroute(vehicle_id, [])
        except ValueError:
            print("[test] 빈 waypoints 거절 OK")
        else:
            failures.append("빈 waypoints가 거절되지 않았다")

        # 5. 교차로 내부(':' 엣지)에 있는 차량도 리라우팅돼야 한다.
        #    (changeTarget은 내부 엣지에서도 동작한다 — 실측으로 확인)
        inside = None
        for _ in range(600):
            traci.simulationStep()
            inside = next(
                (
                    v
                    for v in traci.vehicle.getIDList()
                    if cast(str, traci.vehicle.getRoadID(v)).startswith(":")
                ),
                None,
            )
            if inside:
                break
        if inside is None:
            failures.append("교차로 내부 차량을 못 찾아 5번을 검증하지 못했다")
        else:
            for candidate in random.sample(drivable, min(60, len(drivable))):
                try:
                    info_inside = gateway.reroute(inside, [edge_to_geo(candidate)])
                except Exception:
                    continue
                print(
                    f"[test] 교차로 내부 리라우팅 OK: {inside}"
                    f" → {info_inside.destinationEdgeId} ({info_inside.edgeCount}엣지)"
                )
                break
            else:
                failures.append("교차로 내부 차량 리라우팅이 전부 실패했다")
    finally:
        traci.close(False)

    if failures:
        for message in failures:
            print(f"FAIL {message}")
        return 1
    print("PASS reroute")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
