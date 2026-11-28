"""SUMO에서 현재 차량의 상태 정보를 수집하고 데이터 프레임을 구성한다."""
from __future__ import annotations

from contracts import SumoFrame, VehicleSnapshot
from traci_gateway import TraciGateway

#: 긴급차량으로 취급할 SUMO vType ID 접두사.
EMERGENCY_TYPE_PREFIX = "emergency"


class StateCollector:
    def __init__(self, gateway: TraciGateway) -> None:
        self._gateway = gateway

    def collect(self) -> SumoFrame:
        """현재 시뮬레이션의 차량 데이터를 수집하여 하나의 프레임을 생성한다."""
        raw = self._gateway.read_frame()
        vehicles = [
            VehicleSnapshot(
                vehicleId=item["vehicleId"],
                vehicleType="EMERGENCY"
                if str(item["typeId"]).startswith(EMERGENCY_TYPE_PREFIX)
                else "NORMAL",
                latitude=item["latitude"],
                longitude=item["longitude"],
                speedMps=item["speedMps"],
                headingDegrees=item["headingDegrees"],
                laneIndex=item["laneIndex"],
                laneCount=item["laneCount"],
                edgeId=item["edgeId"],
            )
            for item in raw["vehicles"]
        ]
        return SumoFrame(
            simulationTime=raw["simulationTime"],
            vehicles=vehicles,
            departedVehicleIds=raw["departedVehicleIds"],
            arrivedVehicleIds=raw["arrivedVehicleIds"],
        )
