"""SUMO 시뮬레이터의 TraCI API에 직접 접근한다.

SUMO와의 직접적인 의존성을 이 클래스에 집중시켜 상위 클래스가
TraCI API의 상세 구현을 알 필요가 없도록 한다.
"""
from __future__ import annotations

import math
import os
from typing import Any, cast

import traci

from contracts import GeoPoint, RouteInfo, TraciConfig, VehicleAction

#: waypoint를 엣지에 붙일 때 허용하는 최대 거리(m).
#: convertRoad는 네트워크 밖 좌표도 거리와 무관하게 가장 가까운 엣지로 붙여버리므로,
#: 이 값을 넘으면 조용히 엉뚱한 길로 보내는 대신 요청을 거절한다.
MAX_SNAP_DISTANCE_M = float(os.environ.get("EVACS_MAX_SNAP_DISTANCE_M", "150"))
#: 차량 주행 가능 엣지를 찾을 때 탐색을 넓혀가는 반경(m).
_SNAP_PROBE_RADII_M = (20, 40, 80)
#: 선분 진행 방향과 엣지 방향의 허용 오차(도). 이걸 넘으면 반대 방향 엣지나
#: 횡단 도로에 붙은 것으로 보고 경유지에서 버린다.
MAX_BEARING_DIFF_DEG = float(os.environ.get("EVACS_MAX_BEARING_DIFF_DEG", "60"))
#: 방위각 1도를 거리 몇 m로 환산해 후보를 고를지. 가까운 엣지와 방향이 맞는 엣지가
#: 경합할 때 방향에 가중치를 준다.
_BEARING_WEIGHT_M_PER_DEG = 0.5
#: 지점 방위각을 잴 때 엣지를 따라 보는 구간 길이(m).
_LOCAL_BEARING_SPAN_M = 10.0
#: 이 길이(m) 미만의 선분은 방향 정보가 없다고 보고 건너뛴다. 교차로 중앙 꼭짓점
#: 주변에는 1~2m짜리 선분이 생기고, 그 방위각은 도로 방향과 무관한 잡음이다.
_MIN_SEGMENT_M = 3.0
#: 이 길이(m) 이하의 선분은 "엣지 폴리라인 꼭짓점"으로 보고 중점+방향으로 스냅한다.
#: 더 긴 선분은 경유점이 드문드문한 요청이라 방향 정보가 없다고 보고 방향을 무시한다.
DENSE_SEGMENT_MAX_M = float(os.environ.get("EVACS_DENSE_SEGMENT_MAX_M", "120"))
#: 적용 결과가 서버가 준 경유점 폴리라인 길이의 이 배수를 넘으면 비정상 우회로 본다.
MAX_ROUTE_DETOUR_RATIO = float(os.environ.get("EVACS_MAX_ROUTE_DETOUR_RATIO", "2.0"))
#: 우회 비율을 잴 때의 최소 기준 거리(m). 짧은 경로에서 비율이 과민해지는 것을 막는다.
_MIN_DETOUR_BASE_M = 200.0
#: 경유지 하나를 받을지 볼 때의 최소 기준 거리(m). 꼭짓점 간격이 몇 m밖에 안 되므로
#: 이 바닥값이 없으면 정상 경유지도 비율에 걸려 전부 버려진다.
_MIN_LEG_BASE_M = 150.0
#: 유턴을 만드는 경유지를 떼어내며 다시 검사하는 최대 횟수.
_UTURN_PRUNE_ROUNDS = 4


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """두 좌표를 잇는 선분의 방위각(북=0, 시계방향, 0~360)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360


def _bearing_diff_deg(a: float, b: float) -> float:
    """두 방위각의 차이(0~180)."""
    return abs((a - b + 180) % 360 - 180)


def _reverse_edge_id(edge_id: str) -> str:
    """SUMO/OSM 네트워크의 반대 방향 엣지 ID(`E1` ↔ `-E1`)."""
    return edge_id[1:] if edge_id.startswith("-") else f"-{edge_id}"


def _polyline_length_m(points: list[GeoPoint]) -> float:
    """경유점 폴리라인의 길이(m). 서버가 의도한 경로 길이의 기준값이다."""
    return sum(
        _haversine_m(a.latitude, a.longitude, b.latitude, b.longitude)
        for a, b in zip(points, points[1:])
    )


def _cumulative_lengths_m(points: list[GeoPoint]) -> list[float]:
    """선분 index별 "폴리라인 시작부터의 누적 거리(m)". 길이는 len(points)."""
    cumulative = [0.0]
    for a, b in zip(points, points[1:]):
        cumulative.append(
            cumulative[-1] + _haversine_m(a.latitude, a.longitude, b.latitude, b.longitude)
        )
    return cumulative


class TraciGateway:
    def __init__(self) -> None:
        self._connected = False
        #: 엣지별 차선 수 캐시. net 로딩 후 불변이고 매 스텝 전 차량에 대해 묻게 되므로
        #: TraCI 왕복을 줄이려고 캐시한다.
        self._lane_counts: dict[str, int] = {}
        #: 네트워크 엣지 ID 집합. 없는 엣지를 TraCI에 묻지 않기 위한 것.
        self._edge_ids: set[str] | None = None

    # --- 연결 -------------------------------------------------------------
    def connect(self, config: TraciConfig) -> None:
        """외부에서 이미 실행 중인 SUMO TraCI 서버에 연결한다."""
        traci.init(port=config.port, host=config.host, numRetries=config.num_retries)
        if config.order:
            # 다중 클라이언트 모드에서는 반드시 순서를 선언해야 한다.
            # 선언하지 않으면 SUMO가 스텝 동기화를 하지 못하고 멈춘다.
            traci.setOrder(config.order)
        self._connected = True

    def disconnect(self) -> None:
        if not self._connected:
            return
        self._connected = False
        try:
            traci.close(False)
        except Exception:  # 이미 닫힌 연결은 무시한다
            pass

    # --- 조회 -------------------------------------------------------------
    def read_frame(self) -> dict[str, Any]:
        """현재 차량 상태를 구성하는 원시 데이터(RawVehicleData)를 조회한다."""
        vehicles: list[dict[str, Any]] = []
        for vehicle_id in traci.vehicle.getIDList():
            x, y = traci.vehicle.getPosition(vehicle_id)
            longitude, latitude = traci.simulation.convertGeo(x, y)
            edge_id, lane_count = self._road_and_lane_count(vehicle_id)
            vehicles.append(
                {
                    "vehicleId": vehicle_id,
                    "typeId": traci.vehicle.getTypeID(vehicle_id),
                    "latitude": latitude,
                    "longitude": longitude,
                    "speedMps": traci.vehicle.getSpeed(vehicle_id),
                    "headingDegrees": traci.vehicle.getAngle(vehicle_id),
                    "laneIndex": traci.vehicle.getLaneIndex(vehicle_id),
                    "laneCount": lane_count,
                    "edgeId": edge_id,
                }
            )
        return {
            "simulationTime": traci.simulation.getTime(),
            "vehicles": vehicles,
            "departedVehicleIds": list(traci.simulation.getDepartedIDList()),
            "arrivedVehicleIds": list(traci.simulation.getArrivedIDList()),
        }

    def get_state(self, vehicle_id: str) -> dict[str, Any] | None:
        if vehicle_id not in traci.vehicle.getIDList():
            return None
        x, y = traci.vehicle.getPosition(vehicle_id)
        longitude, latitude = traci.simulation.convertGeo(x, y)
        edge_id, lane_count = self._road_and_lane_count(vehicle_id)
        return {
            "vehicleId": vehicle_id,
            "latitude": latitude,
            "longitude": longitude,
            "speedMps": traci.vehicle.getSpeed(vehicle_id),
            "headingDegrees": traci.vehicle.getAngle(vehicle_id),
            "laneIndex": traci.vehicle.getLaneIndex(vehicle_id),
            "laneCount": lane_count,
            "edgeId": edge_id,
        }

    def _road_and_lane_count(self, vehicle_id: str) -> tuple[str, int]:
        """차량이 올라가 있는 엣지 ID와 그 엣지의 편도 차선 수.

        두 값을 read_frame/get_state 양쪽에서 쓰므로 한 곳에서만 만든다.
        교차로 내부(':'로 시작하는 내부 엣지)에서는 그 연결로의 차선 수가 나오므로
        본선보다 작게 보일 수 있다.
        """
        road_id = cast(str, traci.vehicle.getRoadID(vehicle_id))
        count = self._lane_counts.get(road_id)
        if count is None:
            count = cast(int, traci.edge.getLaneNumber(road_id))
            self._lane_counts[road_id] = count
        return road_id, count

    # --- 제어 -------------------------------------------------------------
    def apply_action(self, action: VehicleAction) -> RouteInfo | None:
        """요청한 차량 제어 명령을 TraCI에 전달한다.

        REROUTE만 적용 결과(RouteInfo)를 돌려주고, 나머지는 None이다.
        """
        vehicle_id = action.vehicleId
        if action.action == "SLOW_DOWN":
            target = action.targetSpeedMps if action.targetSpeedMps is not None else 2.0
            traci.vehicle.slowDown(vehicle_id, target, 3.0)
        elif action.action == "CHANGE_LANE":
            target_lane = action.targetLaneIndex if action.targetLaneIndex is not None else 0
            traci.vehicle.changeLane(vehicle_id, target_lane, 3.0)
        elif action.action == "RESUME":
            # -1 로 되돌리면 차량이 vType 기본 최고속도/차선 선택으로 복귀한다.
            traci.vehicle.setSpeed(vehicle_id, -1)
        elif action.action == "REROUTE":
            return self.reroute(vehicle_id, action.waypoints or [], action.roadSegments)
        # NO_ACTION 은 ActionExecutor 에서 걸러지므로 여기까지 오지 않는다.
        return None

    # --- 경로 변경 ---------------------------------------------------------
    def reroute(
        self,
        vehicle_id: str,
        waypoints: list[GeoPoint],
        road_segments: list[str] | None = None,
    ) -> RouteInfo:
        """주행 중인 차량의 남은 경로를 waypoints 대로 다시 깐다.

        마지막 waypoint가 목적지, 앞은 경유지다. 출발점은 받지 않는다 —
        서버가 계산한 시점의 위치를 넣으면 왕복 지연 동안 차가 지나쳐버려
        "이미 통과한 엣지로 시작하는 경로"가 되어 적용이 깨지기 때문이다.
        항상 **호출 시점의 현재 엣지**를 기준으로 이어붙인다.

        경유점은 꼭짓점이 아니라 "꼭짓점 사이 선분"으로 해석한다. 교차로 정중앙
        꼭짓점을 그대로 스냅하면 반대 방향 엣지나 횡단 도로에 붙어 유턴·뺑뺑이를
        만들기 때문이다(`_snap_waypoints`). 그 뒤 이미 지나친 구간을 떼고 앞으로
        이어지는 경유지만 남기며(`_forward_via`), 적용 결과가 폴리라인 길이 대비
        과하게 부풀면 경유지를 버리고 목적지만 다시 잡는다.

        실패는 전부 ValueError로 올린다(ActionExecutor가 reason으로 환원).
        """
        if not waypoints and not road_segments:
            raise ValueError("waypoints is empty")

        current_edge = cast(str, traci.vehicle.getRoadID(vehicle_id))
        if current_edge.startswith(":"):
            # 교차로 내부 엣지에서도 changeTarget 자체는 동작한다(SUMO가 진출 엣지를
            # 기준으로 다시 깐다). 다만 "현재 엣지"로 비교·필터링하는 데는 쓸 수 없으니
            # 경로상 아직 남은 첫 일반 엣지를 기준으로 삼는다.
            current_edge = next(
                (edge for edge in self._remaining_route(vehicle_id) if not edge.startswith(":")),
                "",
            )

        if road_segments:
            direct = self._reroute_by_segments(vehicle_id, current_edge, road_segments)
            if direct is not None:
                return direct

        if not waypoints:
            raise ValueError("waypoints is empty and direct roadSegments routing failed")

        entries, destination, max_snap = self._snap_waypoints(waypoints)
        if destination == current_edge:
            raise ValueError("vehicle is already on the destination edge")

        via = self._forward_via(vehicle_id, current_edge, entries, destination, waypoints)
        via = self._prune_uturn_via(current_edge, via, destination)
        route = self._apply_route(vehicle_id, via, destination)

        # 비정상 우회 방어: 경유지 때문에 경로가 부풀었으면 목적지만 다시 잡는다.
        # (여기까지 오면 서버가 준 목적지는 어차피 반영된 상태이므로 거절하지 않는다.)
        latitude, longitude = self._vehicle_geo(vehicle_id)
        expected = _polyline_length_m(waypoints) + _haversine_m(
            latitude, longitude, waypoints[0].latitude, waypoints[0].longitude
        )
        budget = MAX_ROUTE_DETOUR_RATIO * max(expected, _MIN_DETOUR_BASE_M)
        if via and self._route_distance(route) > budget:
            via = []
            route = self._apply_route(vehicle_id, via, destination)

        return RouteInfo(
            edgeCount=len(route),
            distanceM=round(self._route_distance(route), 1),
            travelTimeS=round(
                sum(cast(float, traci.edge.getTraveltime(edge)) for edge in route), 1
            ),
            viaEdgeIds=via,
            destinationEdgeId=destination,
            maxSnapDistanceM=round(max_snap, 1),
            routeMode="waypoints_fallback",
        )

    def _reroute_by_segments(
        self,
        vehicle_id: str,
        current_edge: str,
        road_segments: list[str],
    ) -> RouteInfo | None:
        """서버가 계산한 SUMO 엣지 시퀀스를 setRoute로 직접 적용한다.

        좌표 역추정과 SUMO 자체 changeTarget 라우터 개입을 건너뛰므로,
        직진 구간에서 샛길로 임의 이탈하거나 반대편 차선으로 스냅되는 문제를 막는다.
        적용할 수 없으면 None을 돌려 기존 waypoints 기반 경로 변경으로 폴백한다.
        """
        if not current_edge:
            print(
                f"[sumo-adapter] roadSegments fallback ({vehicle_id}): empty current_edge",
                flush=True,
            )
            return None
        cleaned = [edge for edge in road_segments if edge and not edge.startswith(":")]
        if not cleaned:
            print(
                f"[sumo-adapter] roadSegments fallback ({vehicle_id}): empty cleaned segments",
                flush=True,
            )
            return None
        if current_edge in cleaned:
            target_edges = cleaned[cleaned.index(current_edge):]
        else:
            try:
                veh_type = cast(str, traci.vehicle.getTypeID(vehicle_id))
                bridge = traci.simulation.findRoute(current_edge, cleaned[0], vType=veh_type)
            except traci.TraCIException as error:
                print(
                    f"[sumo-adapter] roadSegments fallback ({vehicle_id}): "
                    f"bridge findRoute({current_edge} -> {cleaned[0]}) failed: {error}",
                    flush=True,
                )
                return None
            bridge_edges = list(bridge.edges) if bridge and bridge.edges else []
            if not bridge_edges or bridge_edges[0] != current_edge or len(bridge_edges) > 10:
                print(
                    f"[sumo-adapter] roadSegments fallback ({vehicle_id}): "
                    f"invalid bridge {current_edge} -> {cleaned[0]} (len={len(bridge_edges)})",
                    flush=True,
                )
                return None
            target_edges = bridge_edges[:-1] + cleaned

        # 연속 중복 제거
        deduped: list[str] = []
        for edge in target_edges:
            if not deduped or deduped[-1] != edge:
                deduped.append(edge)
        if len(deduped) < 2:
            print(
                f"[sumo-adapter] roadSegments fallback ({vehicle_id}): "
                f"too few edges after dedup ({deduped})",
                flush=True,
            )
            return None

        try:
            traci.vehicle.setRoute(vehicle_id, deduped)
        except traci.TraCIException as error:
            print(
                f"[sumo-adapter] roadSegments fallback ({vehicle_id}): "
                f"setRoute failed ({deduped[0]}..{deduped[-1]}, n={len(deduped)}): {error}",
                flush=True,
            )
            return None

        route = self._remaining_route(vehicle_id)
        if not route:
            print(
                f"[sumo-adapter] roadSegments fallback ({vehicle_id}): empty remaining route",
                flush=True,
            )
            return None
        distance_m = round(self._route_distance(route), 1)
        print(
            f"[sumo-adapter] roadSegments direct setRoute OK ({vehicle_id}): "
            f"{route[0]} -> {route[-1]} ({len(route)} edges, {distance_m}m)",
            flush=True,
        )
        return RouteInfo(
            edgeCount=len(route),
            distanceM=distance_m,
            travelTimeS=round(
                sum(cast(float, traci.edge.getTraveltime(edge)) for edge in route), 1
            ),
            viaEdgeIds=list(route[1:-1]),
            destinationEdgeId=route[-1],
            maxSnapDistanceM=0.0,
            routeMode="direct_segments",
        )

    def _apply_route(self, vehicle_id: str, via: list[str], destination: str) -> list[str]:
        """경유지·목적지를 실제로 적용하고 남은 경로를 돌려준다.

        setVia만 호출하면 아무 일도 일어나지 않는다. changeTarget까지 불러야 반영된다.
        """
        traci.vehicle.setVia(vehicle_id, via)
        traci.vehicle.changeTarget(vehicle_id, destination)
        route = self._remaining_route(vehicle_id)
        if not route or route[-1] != destination:
            raise ValueError(f"route not applied (destination {destination} unreachable)")
        return route

    def _snap_waypoints(
        self, waypoints: list[GeoPoint]
    ) -> tuple[list[tuple[int, str]], str, float]:
        """경유점 폴리라인을 방향이 검증된 엣지 시퀀스로 바꾼다.

        반환: ([(선분 index, 경유 엣지)], 목적지 엣지, maxSnapDistanceM).
        선분 index를 함께 돌려주는 이유는, 차량이 폴리라인의 어디까지 왔는지로
        이미 지나친 경유지를 떼어내기 위해서다(`_forward_via`).

        - 경유지는 `waypoints[i] → waypoints[i+1]` **선분의 중점 + 방위각**으로 스냅한다.
          꼭짓점(특히 교차로 정중앙)을 직접 스냅하면 반대 방향 엣지나 횡단 도로에
          붙어 유턴을 유발한다.
        - 선분이 `DENSE_SEGMENT_MAX_M`보다 길면 경유점이 드문드문한 요청이다. 이때
          선분 방향은 도로 방향이 아니라 "먼 두 점을 이은 직선"이라 방향 판정에 쓸 수
          없으므로, 시작 꼭짓점을 방향 무시로 스냅한다(예전 동작).
        - 방향이 맞는 엣지를 못 찾은 선분은 그냥 버린다. 경유지는 힌트일 뿐이고,
          하나 빠져도 목적지까지의 경로는 SUMO가 이어준다.
        - 목적지는 버릴 수 없으므로 방향 스냅이 실패하면 방향 무시 스냅으로 떨어지고,
          거리 제한을 넘으면 요청을 거절한다.
        """
        entries: list[tuple[int, str]] = []
        max_snap = 0.0
        for index in range(len(waypoints) - 1):
            start, end = waypoints[index], waypoints[index + 1]
            segment_m = _haversine_m(start.latitude, start.longitude, end.latitude, end.longitude)
            if segment_m < _MIN_SEGMENT_M:
                continue
            if segment_m <= DENSE_SEGMENT_MAX_M:
                bearing = _bearing_deg(
                    start.latitude, start.longitude, end.latitude, end.longitude
                )
                found = self._snap_directional(
                    (start.latitude + end.latitude) / 2,
                    (start.longitude + end.longitude) / 2,
                    bearing,
                )
            else:
                found = self._snap_without_bearing(start.latitude, start.longitude)
            if found is None:
                continue
            edge, distance = found
            if distance > MAX_SNAP_DISTANCE_M:
                continue
            max_snap = max(max_snap, distance)
            if entries and entries[-1][1] == edge:
                continue
            entries.append((index, edge))

        last = waypoints[-1]
        destination, distance = self._snap_destination(waypoints)
        if distance > MAX_SNAP_DISTANCE_M:
            raise ValueError(
                f"destination is {distance:.0f}m away from the network "
                f"(limit {MAX_SNAP_DISTANCE_M:.0f}m, {last.latitude:.5f},{last.longitude:.5f})"
            )
        max_snap = max(max_snap, distance)
        return entries, destination, max_snap

    def _snap_without_bearing(self, latitude: float, longitude: float) -> tuple[str, float] | None:
        """방향을 무시한 스냅. 실패는 예외가 아니라 None(경유지는 버려도 된다)."""
        try:
            return self._snap_to_drivable_edge(latitude, longitude)
        except ValueError:
            return None

    def _snap_destination(self, waypoints: list[GeoPoint]) -> tuple[str, float]:
        """목적지 좌표를 엣지에 붙인다. 진입 도로 선분 방향을 우선 쓰고, 없으면 방향을 무시한다."""
        last = waypoints[-1]
        # RouteActionMapper가 [...waypoints, destination]으로 붙이므로,
        # waypoints[-2]→waypoints[-1]은 도로 진행 방향이 아니라 클릭 지점 방향일 수 있다.
        # 직전 도로 선분(waypoints[-3]→waypoints[-2]) 방향을 먼저 시도해 반대편 차선 스냅을 막는다.
        if len(waypoints) >= 3:
            approach_bearing = _bearing_deg(
                waypoints[-3].latitude,
                waypoints[-3].longitude,
                waypoints[-2].latitude,
                waypoints[-2].longitude,
            )
            found = self._snap_directional(last.latitude, last.longitude, approach_bearing)
            if found is not None:
                return found
        if len(waypoints) >= 2:
            previous = waypoints[-2]
            bearing = _bearing_deg(
                previous.latitude, previous.longitude, last.latitude, last.longitude
            )
            found = self._snap_directional(last.latitude, last.longitude, bearing)
            if found is not None:
                return found
        return self._snap_to_drivable_edge(last.latitude, last.longitude)

    def _forward_via(
        self,
        vehicle_id: str,
        current_edge: str,
        entries: list[tuple[int, str]],
        destination: str,
        waypoints: list[GeoPoint],
    ) -> list[str]:
        """이미 지나친 경유지를 떼고, 이어서 갈 수 있는 경유지만 남긴다.

        - 차량이 폴리라인의 **어느 선분까지 왔는지**(현재 위치에 가장 가까운 선분)를
          찾아 그 이전 선분에서 나온 경유지는 모두 버린다. 통신 지연 사이에 차가
          앞질러 간 구간을 남겨두면 SUMO가 그 엣지를 다시 밟으려고 유턴시킨다.
        - 후보 안에 `current_edge`가 있으면 그 이후만 남긴다(더 확실한 신호).
        - 남은 후보는 **폴리라인 상의 이동 거리와 실제 경로 비용을 맞춰 보며** 하나씩
          받는다. 스냅이 평행한 다른 도로나 역방향 엣지를 집으면(교차로 주변에서
          실제로 일어난다) 거기까지 가는 경로 비용이 폴리라인 호 길이보다 몇 배로
          뛰므로 그 후보만 버릴 수 있다.
        - "목적지까지 남은 거리가 줄어드는지"로는 거르지 않는다. 우회 경로는 원래
          최단경로보다 길고 처음엔 목적지에서 멀어지기도 하므로, 그걸로 걸러내면
          서버가 지시한 우회를 통째로 버리고 최단경로로 되돌아가 버린다.
        """
        if not current_edge:
            # 현재 엣지를 특정할 수 없으면 앞뒤 판정이 불가능하다. 경유지 없이
            # 목적지만 잡는 것이 유턴을 만들지 않는 유일한 선택이다.
            return []

        passed = self._current_segment_index(vehicle_id, waypoints)
        cumulative = _cumulative_lengths_m(waypoints)
        remaining = [(index, edge) for index, edge in entries if index >= passed]
        edge_ids = [edge for _, edge in remaining]
        if current_edge in edge_ids:
            cut = edge_ids.index(current_edge) + 1
            remaining = remaining[cut:]

        latitude, longitude = self._vehicle_geo(vehicle_id)
        # 첫 경유지까지는 폴리라인 밖(차량 현재 위치 → 폴리라인)의 거리도 허용해야 한다.
        approach = _haversine_m(
            latitude, longitude, waypoints[0].latitude, waypoints[0].longitude
        )
        via: list[str] = []
        start = current_edge
        start_offset = cumulative[min(passed, len(cumulative) - 1)]
        for index, edge in remaining:
            if edge in (start, current_edge, destination) or edge in via:
                continue
            leg = self._route_distance_between(start, edge)
            if leg is None:
                continue
            # 경유지는 선분 중점에서 뽑았으므로 폴리라인 상 위치도 중점으로 본다.
            offset = (cumulative[index] + cumulative[index + 1]) / 2
            arc = max(offset - start_offset, 0.0) + (approach if not via else 0.0)
            if leg > MAX_ROUTE_DETOUR_RATIO * max(arc, _MIN_LEG_BASE_M):
                # 폴리라인에서 조금 움직였는데 경로 비용은 몇 배다 = 평행한 다른 도로나
                # 역방향 엣지에 스냅된 경유지. 이것만 버리고 다음 후보로 간다.
                continue
            via.append(edge)
            start = edge
            start_offset = offset
        if via and self._route_distance_between(via[-1], destination) is None:
            # 마지막 경유지에서 목적지로 못 가면 경유지 전체가 쓸모없다.
            return []
        return via

    def _prune_uturn_via(self, current_edge: str, via: list[str], destination: str) -> list[str]:
        """경유지 체인을 실제 경로로 펼쳐 보고, 유턴을 만드는 경유지를 버린다.

        스냅은 교차로 주변에서 평행한 다른 도로나 역방향 엣지를 집을 수 있고(네트워크
        구조상 완전히 막을 수 없다), 그 하나가 `setVia`를 통해 유턴·블록 뺑뺑이를
        만든다. 그래서 적용 전에 `findRoute`로 체인을 펼쳐 **같은 도로를 양방향으로
        밟는 구간**이 생기는지 보고, 원인이 된 경유지만 떼낸다.
        """
        if not current_edge or not via:
            return via
        for _ in range(_UTURN_PRUNE_ROUNDS):
            chain = self._chain_edges(current_edge, via, destination)
            if chain is None:
                return []
            both_ways = {
                edge for edge in chain if _reverse_edge_id(edge) in chain
            }
            culprit = next((edge for edge in via if edge in both_ways), None)
            if culprit is None:
                # 남은 역방향 쌍은 경유지 탓이 아니다(목적지 자체가 반대 차도 등).
                return via
            via = [edge for edge in via if edge != culprit]
            if not via:
                return []
        return via

    def _chain_edges(
        self, current_edge: str, via: list[str], destination: str
    ) -> set[str] | None:
        """현재 엣지 → 경유지들 → 목적지를 findRoute로 이어붙인 엣지 집합."""
        chain: set[str] = {current_edge}
        start = current_edge
        for target in [*via, destination]:
            if start == target:
                continue
            try:
                stage = cast(
                    Any, traci.simulation.findRoute(start, target, routingMode=0)
                )
            except traci.TraCIException:
                return None
            if not stage.edges:
                return None
            chain.update(stage.edges)
            start = target
        return chain

    def _current_segment_index(self, vehicle_id: str, waypoints: list[GeoPoint]) -> int:
        """차량 현재 위치에 가장 가까운 폴리라인 선분의 index.

        이 값보다 앞선 선분은 이미 지나온 구간으로 본다. 차량이 폴리라인 시작점에
        아직 도달하지 않았으면 0이 나와 아무것도 떼지 않는다.
        """
        if len(waypoints) < 2:
            return 0
        latitude, longitude = self._vehicle_geo(vehicle_id)
        best_index = 0
        best_distance = float("inf")
        for index in range(len(waypoints) - 1):
            start, end = waypoints[index], waypoints[index + 1]
            distance = _haversine_m(
                latitude,
                longitude,
                (start.latitude + end.latitude) / 2,
                (start.longitude + end.longitude) / 2,
            )
            if distance < best_distance:
                best_distance = distance
                best_index = index
        return best_index

    def _vehicle_geo(self, vehicle_id: str) -> tuple[float, float]:
        """차량의 현재 위치를 (위도, 경도)로."""
        x, y = traci.vehicle.getPosition(vehicle_id)
        longitude, latitude = traci.simulation.convertGeo(x, y)
        return latitude, longitude

    def _route_distance_between(self, from_edge: str, to_edge: str) -> float | None:
        """두 엣지 사이 자유흐름 최단경로 길이(m). 경로가 없으면 None."""
        if from_edge == to_edge:
            return 0.0
        try:
            stage = cast(Any, traci.simulation.findRoute(from_edge, to_edge, routingMode=0))
        except traci.TraCIException:
            return None
        if not stage.edges:
            return None
        return float(stage.length)

    def _known_edges(self) -> set[str]:
        """네트워크의 엣지 ID 집합. net 로딩 후 불변이라 한 번만 읽는다."""
        if self._edge_ids is None:
            self._edge_ids = set(cast("list[str]", traci.edge.getIDList()))
        return self._edge_ids

    def _local_bearing(self, edge_id: str, pos: float, lane_index: int) -> float | None:
        """엣지의 `pos` 지점에서의 진행 방향(방위각).

        엣지 전체의 시작→끝 방위각을 쓰면 안 된다. 곡선 엣지는 지점별 방향이 수십 도
        차이나서, 멀쩡한 엣지가 방향 불일치로 걸러지고 엉뚱한 역방향 엣지가 대신
        뽑힌다(실측으로 확인).
        """
        try:
            length = cast(float, traci.lane.getLength(f"{edge_id}_{lane_index}"))
        except traci.TraCIException:
            return None
        back = max(pos - _LOCAL_BEARING_SPAN_M / 2, 0.0)
        ahead = min(back + _LOCAL_BEARING_SPAN_M, length)
        if ahead - back < 0.5:
            return None
        try:
            x1, y1 = traci.simulation.convert2D(edge_id, back, lane_index)
            x2, y2 = traci.simulation.convert2D(edge_id, ahead, lane_index)
        except traci.TraCIException:
            return None
        # net 좌표는 x=동, y=북(UTM)이라 북 기준 방위각은 atan2(dx, dy)다.
        return math.degrees(math.atan2(x2 - x1, y2 - y1)) % 360

    def _snap_directional(
        self, latitude: float, longitude: float, bearing: float
    ) -> tuple[str, float] | None:
        """좌표 주변에서 진행 방향이 bearing과 맞는 일반 엣지를 찾는다.

        반대 방향 엣지(`-E1`)와 횡단 도로를 걸러내는 유일한 장치다. 양방향 도로는
        두 방향이 형상을 공유해 convertRoad가 반대 방향을 돌려줄 수 있으므로,
        스냅된 엣지의 역방향 ID도 후보에 넣고(방향은 180° 반대) 방위각으로 고른다.
        """
        best: tuple[float, str, float] | None = None
        for probe_lat, probe_lon in self._probe_points(latitude, longitude):
            try:
                edge, pos, lane_index, distance = self._snap(
                    probe_lat, probe_lon, latitude, longitude
                )
            except traci.TraCIException:
                continue
            if distance > MAX_SNAP_DISTANCE_M or edge.startswith(":"):
                continue
            local = self._local_bearing(edge, pos, lane_index)
            if local is None:
                continue
            reverse = _reverse_edge_id(edge)
            candidates = [(edge, local)]
            if reverse in self._known_edges():
                candidates.append((reverse, (local + 180) % 360))
            for candidate, candidate_bearing in candidates:
                diff = _bearing_diff_deg(candidate_bearing, bearing)
                if diff > MAX_BEARING_DIFF_DEG:
                    continue
                score = distance + diff * _BEARING_WEIGHT_M_PER_DEG
                if best is None or score < best[0]:
                    best = (score, candidate, distance)
        if best is None:
            return None
        return best[1], best[2]

    def _probe_points(self, latitude: float, longitude: float) -> list[tuple[float, float]]:
        """좌표 자신 + 주변 8방위 탐색점. 교차로 정중앙에서 주변 엣지를 집어오기 위한 것."""
        points = [(latitude, longitude)]
        for radius_m in _SNAP_PROBE_RADII_M:
            for bearing in range(0, 360, 45):
                theta = math.radians(bearing)
                points.append(
                    (
                        latitude + (radius_m * math.cos(theta)) / 111320,
                        longitude
                        + (radius_m * math.sin(theta))
                        / (111320 * math.cos(math.radians(latitude))),
                    )
                )
        return points

    def _remaining_route(self, vehicle_id: str) -> list[str]:
        """아직 지나지 않은 구간만 남긴 경로."""
        route = list(traci.vehicle.getRoute(vehicle_id))
        index = cast(int, traci.vehicle.getRouteIndex(vehicle_id))
        return route[max(index, 0):]

    def _route_distance(self, route: list[str]) -> float:
        return sum(self._edge_length(edge) for edge in route)

    def _edge_length(self, edge_id: str) -> float:
        return cast(float, traci.lane.getLength(f"{edge_id}_0"))

    def _snap_to_drivable_edge(self, latitude: float, longitude: float) -> tuple[str, float]:
        """위경도를 출발·도착으로 쓸 수 있는 일반 엣지에 붙인다. 반환: (edgeId, 원점과의 거리 m).

        좌표가 교차로 한가운데면 convertRoad가 내부 엣지(':'로 시작)를 돌려주는데
        changeTarget/setVia는 내부 엣지를 받지 못한다. 그래서 주변을 조금씩 벌려가며
        일반 엣지를 다시 찾는다. (app.py의 snap_to_drivable_edge와 같은 전략)

        도로망에서 많이 벗어난 좌표는 convertRoad 자체가 "No matching lane found"로
        던지므로, 그것도 ValueError로 환원해 요청 거절 사유로 돌려준다.
        """
        try:
            edge, _, _, distance = self._snap(latitude, longitude)
        except traci.TraCIException as error:
            raise ValueError(f"waypoint is outside the network ({error})") from error
        if not edge.startswith(":"):
            return edge, distance

        best: tuple[str, float] | None = None
        for probe_lat, probe_lon in self._probe_points(latitude, longitude)[1:]:
            try:
                probe_edge, _, _, probe_distance = self._snap(
                    probe_lat, probe_lon, latitude, longitude
                )
            except traci.TraCIException:
                continue
            if probe_edge.startswith(":"):
                continue
            if best is None or probe_distance < best[1]:
                best = (probe_edge, probe_distance)
        if best:
            return best
        raise ValueError("no drivable edge near waypoint")

    def _snap(
        self,
        latitude: float,
        longitude: float,
        origin_lat: float | None = None,
        origin_lon: float | None = None,
    ) -> tuple[str, float, int, float]:
        """단일 좌표를 가장 가까운 엣지에 붙인다. 반환: (edgeId, 차선 위치, 차선 index, 거리 m).

        거리는 origin_* 이 주어지면 그 기준으로 잰다(탐색점이 아니라 원래 요청 좌표
        기준이어야 응답의 maxSnapDistanceM이 말이 된다).
        """
        edge, pos, lane_index = traci.simulation.convertRoad(
            longitude, latitude, isGeo=True, vClass="passenger"
        )
        snapped_lon, snapped_lat = traci.simulation.convert2D(edge, pos, lane_index, toGeo=True)
        base_lat = origin_lat if origin_lat is not None else latitude
        base_lon = origin_lon if origin_lon is not None else longitude
        return edge, pos, lane_index, _haversine_m(base_lat, base_lon, snapped_lat, snapped_lon)

    def exists(self, vehicle_id: str) -> bool:
        return vehicle_id in traci.vehicle.getIDList()

    def step(self) -> None:
        """시뮬레이션을 한 스텝 진행한다(단독 테스트 모드 전용).

        운영 구성에서는 스텝을 진행하는 주체가 따로 있으므로 호출하지 않는다.
        """
        traci.simulationStep()
