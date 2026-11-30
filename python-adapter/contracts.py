"""Client Adapter ↔ SUMO Adapter 공유 계약 (client-adapter/src/contracts.ts 와 1:1 대응)."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Literal

VehicleType = Literal["NORMAL", "EMERGENCY"]
VehicleActionType = Literal["SLOW_DOWN", "CHANGE_LANE", "RESUME", "NO_ACTION", "REROUTE"]


@dataclass(slots=True)
class GeoPoint:
    latitude: float
    longitude: float

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "GeoPoint":
        return cls(latitude=float(raw["latitude"]), longitude=float(raw["longitude"]))


@dataclass(slots=True)
class RouteInfo:
    """REROUTE 적용 후의 경로 요약. 서버가 반영 여부를 확인하는 근거."""

    #: 남은 경로의 엣지 수(이미 지나온 구간 제외).
    edgeCount: int
    distanceM: float
    travelTimeS: float
    viaEdgeIds: list[str]
    destinationEdgeId: str
    #: waypoint를 엣지에 붙이면서 벌어진 최대 거리. 크면 좌표가 도로망 밖이라는 뜻.
    maxSnapDistanceM: float
    #: 적용 방식: "direct_segments" (roadSegments setRoute 직결) 또는 "waypoints_fallback".
    routeMode: str = "waypoints_fallback"


@dataclass(slots=True)
class VehicleSnapshot:
    vehicleId: str
    vehicleType: VehicleType
    latitude: float
    longitude: float
    speedMps: float
    headingDegrees: float
    #: 진행방향 기준 가장 오른쪽 차선이 0.
    laneIndex: int
    #: 현재 도로(엣지)의 편도 전체 차선 수.
    laneCount: int
    #: 현재 엣지 ID. 긴급차량이 어느 차로로 오는지 판별할 때만 쓰고 서버로는 보내지 않는다.
    edgeId: str


@dataclass(slots=True)
class SumoFrame:
    simulationTime: float
    vehicles: list[VehicleSnapshot] = field(default_factory=list)
    departedVehicleIds: list[str] = field(default_factory=list)
    arrivedVehicleIds: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class VehicleAction:
    vehicleId: str
    action: VehicleActionType
    executeAt: float
    targetSpeedMps: float | None = None
    targetLaneIndex: int | None = None
    alertId: str | None = None
    #: REROUTE 전용. 마지막 원소가 목적지, 앞은 경유지. 출발점(현재 위치)은 넣지 않는다.
    waypoints: list[GeoPoint] | None = None
    #: REROUTE 전용(선택). 서버가 계산한 SUMO 엣지 ID 시퀀스. 있으면 setRoute로 직접 적용한다.
    roadSegments: list[str] | None = None
    #: REROUTE 전용. 서버가 매기는 단조증가 값. 이미 적용한 값 이하면 무시한다.
    routeVersion: int | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "VehicleAction":
        waypoints = raw.get("waypoints")
        road_segments = raw.get("roadSegments")
        route_version = raw.get("routeVersion")
        return cls(
            vehicleId=str(raw["vehicleId"]),
            action=raw["action"],
            executeAt=float(raw.get("executeAt", 0.0)),
            targetSpeedMps=raw.get("targetSpeedMps"),
            targetLaneIndex=raw.get("targetLaneIndex"),
            alertId=raw.get("alertId"),
            waypoints=[GeoPoint.from_dict(p) for p in waypoints] if waypoints else None,
            roadSegments=[str(s) for s in road_segments] if isinstance(road_segments, list) and road_segments else None,
            routeVersion=int(route_version) if route_version is not None else None,
        )


@dataclass(slots=True)
class ActionResult:
    vehicleId: str
    action: VehicleActionType
    success: bool
    reason: str | None = None
    #: REROUTE 요청의 routeVersion을 그대로 돌려준다(서버가 반영 여부를 맞춰보는 용도).
    routeVersion: int | None = None
    route: RouteInfo | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TraciConfig:
    host: str = "127.0.0.1"
    port: int = 8813
    label: str = "evacs-adapter"
    num_retries: int = 10
    #: 다중 클라이언트 모드에서의 실행 순서. app.py가 1번이므로 어댑터는 2번.
    #: 0이면 setOrder를 호출하지 않는다(단독 클라이언트 모드).
    order: int = 0
