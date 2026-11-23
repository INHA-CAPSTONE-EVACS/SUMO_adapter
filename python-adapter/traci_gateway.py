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


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


class TraciGateway:
    def __init__(self) -> None:
        self._connected = False
        #: 엣지별 차선 수 캐시. net 로딩 후 불변이고 매 스텝 전 차량에 대해 묻게 되므로
        #: TraCI 왕복을 줄이려고 캐시한다.
        self._lane_counts: dict[str, int] = {}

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
            vehicles.append(
                {
                    "vehicleId": vehicle_id,
                    "typeId": traci.vehicle.getTypeID(vehicle_id),
                    "latitude": latitude,
                    "longitude": longitude,
                    "speedMps": traci.vehicle.getSpeed(vehicle_id),
                    "headingDegrees": traci.vehicle.getAngle(vehicle_id),
                    "laneIndex": traci.vehicle.getLaneIndex(vehicle_id),
                    "laneCount": self._lane_count(vehicle_id),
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
        return {
            "vehicleId": vehicle_id,
            "latitude": latitude,
            "longitude": longitude,
            "speedMps": traci.vehicle.getSpeed(vehicle_id),
            "headingDegrees": traci.vehicle.getAngle(vehicle_id),
            "laneIndex": traci.vehicle.getLaneIndex(vehicle_id),
            "laneCount": self._lane_count(vehicle_id),
        }

    def _lane_count(self, vehicle_id: str) -> int:
        """차량이 올라가 있는 엣지의 편도 차선 수.

        교차로 내부(':'로 시작하는 내부 엣지)에서는 그 연결로의 차선 수가 나오므로
        본선보다 작게 보일 수 있다.
        """
        road_id = traci.vehicle.getRoadID(vehicle_id)
        count = self._lane_counts.get(road_id)
        if count is None:
            count = traci.edge.getLaneNumber(road_id)
            self._lane_counts[road_id] = count
        return count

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
            return self.reroute(vehicle_id, action.waypoints or [])
        # NO_ACTION 은 ActionExecutor 에서 걸러지므로 여기까지 오지 않는다.
        return None

    # --- 경로 변경 ---------------------------------------------------------
    def reroute(self, vehicle_id: str, waypoints: list[GeoPoint]) -> RouteInfo:
        """주행 중인 차량의 남은 경로를 waypoints 대로 다시 깐다.

        마지막 waypoint가 목적지, 앞은 경유지다. 출발점은 받지 않는다 —
        서버가 계산한 시점의 위치를 넣으면 왕복 지연 동안 차가 지나쳐버려
        "이미 통과한 엣지로 시작하는 경로"가 되어 적용이 깨지기 때문이다.
        항상 **호출 시점의 현재 엣지**를 기준으로 이어붙인다.

        실패는 전부 ValueError로 올린다(ActionExecutor가 reason으로 환원).
        """
        if not waypoints:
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

        edges: list[str] = []
        max_snap = 0.0
        for index, point in enumerate(waypoints):
            edge, distance = self._snap_to_drivable_edge(point.latitude, point.longitude)
            if distance > MAX_SNAP_DISTANCE_M:
                raise ValueError(
                    f"waypoint[{index}] is {distance:.0f}m away from the network "
                    f"(limit {MAX_SNAP_DISTANCE_M:.0f}m)"
                )
            max_snap = max(max_snap, distance)
            # 연속 중복과 현재 엣지는 경유지로 의미가 없다.
            if edges and edges[-1] == edge:
                continue
            edges.append(edge)

        destination = edges[-1]
        via = [edge for edge in edges[:-1] if edge != current_edge]
        if destination == current_edge:
            raise ValueError("vehicle is already on the destination edge")

        # setVia만 호출하면 아무 일도 일어나지 않는다. changeTarget까지 불러야 반영된다.
        traci.vehicle.setVia(vehicle_id, via)
        traci.vehicle.changeTarget(vehicle_id, destination)

        route = self._remaining_route(vehicle_id)
        if not route or route[-1] != destination:
            raise ValueError(f"route not applied (destination {destination} unreachable)")
        return RouteInfo(
            edgeCount=len(route),
            distanceM=round(sum(self._edge_length(edge) for edge in route), 1),
            travelTimeS=round(
                sum(cast(float, traci.edge.getTraveltime(edge)) for edge in route), 1
            ),
            viaEdgeIds=via,
            destinationEdgeId=destination,
            maxSnapDistanceM=round(max_snap, 1),
        )

    def _remaining_route(self, vehicle_id: str) -> list[str]:
        """아직 지나지 않은 구간만 남긴 경로."""
        route = list(traci.vehicle.getRoute(vehicle_id))
        index = cast(int, traci.vehicle.getRouteIndex(vehicle_id))
        return route[max(index, 0):]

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
            edge, distance = self._snap(latitude, longitude)
        except traci.TraCIException as error:
            raise ValueError(f"waypoint is outside the network ({error})") from error
        if not edge.startswith(":"):
            return edge, distance

        best: tuple[str, float] | None = None
        for radius_m in _SNAP_PROBE_RADII_M:
            for bearing in range(0, 360, 45):
                theta = math.radians(bearing)
                probe_lat = latitude + (radius_m * math.cos(theta)) / 111320
                probe_lon = longitude + (radius_m * math.sin(theta)) / (
                    111320 * math.cos(math.radians(latitude))
                )
                try:
                    probe_edge, probe_distance = self._snap(probe_lat, probe_lon, latitude, longitude)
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
    ) -> tuple[str, float]:
        """단일 좌표를 가장 가까운 엣지에 붙이고 (edgeId, 거리 m)를 돌려준다.

        거리는 origin_* 이 주어지면 그 기준으로 잰다(탐색점이 아니라 원래 요청 좌표
        기준이어야 응답의 maxSnapDistanceM이 말이 된다).
        """
        edge, pos, lane_index = traci.simulation.convertRoad(
            longitude, latitude, isGeo=True, vClass="passenger"
        )
        snapped_lon, snapped_lat = traci.simulation.convert2D(edge, pos, lane_index, toGeo=True)
        base_lat = origin_lat if origin_lat is not None else latitude
        base_lon = origin_lon if origin_lon is not None else longitude
        return edge, _haversine_m(base_lat, base_lon, snapped_lat, snapped_lon)

    def exists(self, vehicle_id: str) -> bool:
        return vehicle_id in traci.vehicle.getIDList()

    def step(self) -> None:
        """시뮬레이션을 한 스텝 진행한다(단독 테스트 모드 전용).

        운영 구성에서는 스텝을 진행하는 주체가 따로 있으므로 호출하지 않는다.
        """
        traci.simulationStep()
