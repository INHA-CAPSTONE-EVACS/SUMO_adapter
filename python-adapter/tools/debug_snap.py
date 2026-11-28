"""REROUTE 경유점 스냅 디버그: 선분별로 어떤 엣지가 왜 뽑혔는지 찍는다.

    cd python-adapter && ./.venv/bin/python tools/debug_snap.py [시나리오]
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from test_reroute import DEFAULT_SCENARIO, TRACI_PORT, ensure_proj_data  # noqa: E402


def main() -> int:
    scenario = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_SCENARIO
    ensure_proj_data()
    import traci  # noqa: E402

    from contracts import GeoPoint  # noqa: E402
    import traci_gateway as tg  # noqa: E402

    traci.start(
        [
            "sumo",
            "-n",
            str(scenario / "roads.net.xml"),
            "-r",
            str(scenario / "cars.rou.xml"),
            "--no-step-log",
            "true",
        ],
        port=TRACI_PORT,
    )
    try:
        gateway = tg.TraciGateway()
        for _ in range(200):
            traci.simulationStep()
            if traci.vehicle.getIDList():
                break
        drivable = [e for e in traci.edge.getIDList() if not e.startswith(":")]
        plan = None
        for subject in traci.vehicle.getIDList():
            start_edge = cast(str, traci.vehicle.getRoadID(subject))
            if start_edge.startswith(":"):
                continue
            for candidate in drivable[:400]:
                stage = cast(Any, traci.simulation.findRoute(start_edge, candidate, routingMode=0))
                if len(stage.edges) >= 8:
                    plan = (subject, start_edge, list(stage.edges))
                    break
            if plan:
                break
        assert plan
        subject, start_edge, planned = plan
        print(f"subject={subject} start={start_edge}")
        print(f"planned={planned}")

        waypoints: list[GeoPoint] = []
        for index, edge in enumerate(planned[1:]):
            vertices = []
            for x, y in cast(list, traci.lane.getShape(f"{edge}_0")):
                lon, lat = traci.simulation.convertGeo(x, y)
                vertices.append(GeoPoint(latitude=lat, longitude=lon))
            if index and waypoints:
                a, b = waypoints[-1], vertices[0]
                waypoints.append(
                    GeoPoint(
                        latitude=(a.latitude + b.latitude) / 2,
                        longitude=(a.longitude + b.longitude) / 2,
                    )
                )
            waypoints.extend(vertices)

        for index in range(len(waypoints) - 1):
            a, b = waypoints[index], waypoints[index + 1]
            seg = tg._haversine_m(a.latitude, a.longitude, b.latitude, b.longitude)
            if seg < tg._MIN_SEGMENT_M:
                print(f"seg{index:02d} len={seg:5.1f}m  (너무 짧아 건너뜀)")
                continue
            bearing = tg._bearing_deg(a.latitude, a.longitude, b.latitude, b.longitude)
            mid_lat, mid_lon = (a.latitude + b.latitude) / 2, (a.longitude + b.longitude) / 2
            found = gateway._snap_directional(mid_lat, mid_lon, bearing)
            raw = gateway._snap(mid_lat, mid_lon)
            local = gateway._local_bearing(raw[0], raw[1], raw[2])
            mark = "" if (found and found[0] in planned) else "  <-- 계획 밖"
            print(
                f"seg{index:02d} len={seg:5.1f}m bearing={bearing:6.1f}"
                f" raw={raw[0]:>18s} pos={raw[1]:6.1f} local={local if local is None else round(local,1)}"
                f" -> {found[0] if found else None}{mark}"
            )
    finally:
        traci.close(False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
