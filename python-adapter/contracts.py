"""Client Adapter ↔ SUMO Adapter 공유 계약 (client-adapter/src/contracts.ts 와 1:1 대응)."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Literal

VehicleType = Literal["NORMAL", "EMERGENCY"]
VehicleActionType = Literal["SLOW_DOWN", "CHANGE_LANE", "RESUME", "NO_ACTION"]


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

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "VehicleAction":
        return cls(
            vehicleId=str(raw["vehicleId"]),
            action=raw["action"],
            executeAt=float(raw.get("executeAt", 0.0)),
            targetSpeedMps=raw.get("targetSpeedMps"),
            targetLaneIndex=raw.get("targetLaneIndex"),
            alertId=raw.get("alertId"),
        )


@dataclass(slots=True)
class ActionResult:
    vehicleId: str
    action: VehicleActionType
    success: bool
    reason: str | None = None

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
