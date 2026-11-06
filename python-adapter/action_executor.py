"""Client Adapter에서 요청한 차량 제어 명령을 SUMO에 적용한다."""
from __future__ import annotations

from contracts import ActionResult, VehicleAction
from traci_gateway import TraciGateway


class ActionExecutor:
    def __init__(self, gateway: TraciGateway) -> None:
        self._gateway = gateway

    def execute(self, action: VehicleAction) -> ActionResult:
        """행동 명령을 검증하고 해당 차량의 제어 API를 호출한다."""
        if action.action == "NO_ACTION":
            return ActionResult(action.vehicleId, action.action, True, "no-op")
        if not self._gateway.exists(action.vehicleId):
            return ActionResult(action.vehicleId, action.action, False, "vehicle not in simulation")
        try:
            self._gateway.apply_action(action)
        except Exception as error:  # TraCI 예외를 결과로 환원한다
            return ActionResult(action.vehicleId, action.action, False, str(error))
        return ActionResult(action.vehicleId, action.action, True)
