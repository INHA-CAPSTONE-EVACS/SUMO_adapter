"""SUMO 시뮬레이터의 TraCI API에 직접 접근한다.

SUMO와의 직접적인 의존성을 이 클래스에 집중시켜 상위 클래스가
TraCI API의 상세 구현을 알 필요가 없도록 한다.
"""
from __future__ import annotations

from typing import Any

import traci

from contracts import TraciConfig, VehicleAction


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
    def apply_action(self, action: VehicleAction) -> None:
        """요청한 차량 제어 명령을 TraCI에 전달한다."""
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
        # NO_ACTION 은 ActionExecutor 에서 걸러지므로 여기까지 오지 않는다.

    def exists(self, vehicle_id: str) -> bool:
        return vehicle_id in traci.vehicle.getIDList()

    def step(self) -> None:
        """시뮬레이션을 한 스텝 진행한다(단독 테스트 모드 전용).

        운영 구성에서는 스텝을 진행하는 주체가 따로 있으므로 호출하지 않는다.
        """
        traci.simulationStep()
