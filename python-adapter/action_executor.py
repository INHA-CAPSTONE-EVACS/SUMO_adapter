"""Client Adapter에서 요청한 차량 제어 명령을 SUMO에 적용한다."""
from __future__ import annotations

from contracts import ActionResult, VehicleAction
from traci_gateway import TraciGateway


class ActionExecutor:
    def __init__(self, gateway: TraciGateway) -> None:
        self._gateway = gateway
        #: 차량별로 마지막에 적용한 routeVersion. 뒤늦게 도착한 옛 요청이
        #: 새 경로를 덮어쓰는 것을 막는다(왕복 지연 때문에 순서가 뒤집힐 수 있다).
        self._route_versions: dict[str, int] = {}

    def execute(self, action: VehicleAction) -> ActionResult:
        """행동 명령을 검증하고 해당 차량의 제어 API를 호출한다."""
        if action.action == "NO_ACTION":
            return ActionResult(action.vehicleId, action.action, True, "no-op")
        if not self._gateway.exists(action.vehicleId):
            return ActionResult(
                action.vehicleId, action.action, False, "vehicle not in simulation",
                action.routeVersion,
            )
        if action.action == "REROUTE":
            stale = self._stale_reason(action)
            if stale:
                return ActionResult(
                    action.vehicleId, action.action, False, stale, action.routeVersion
                )
        try:
            route = self._gateway.apply_action(action)
        except Exception as error:  # TraCI 예외를 결과로 환원한다
            return ActionResult(
                action.vehicleId, action.action, False, str(error), action.routeVersion
            )
        if action.action == "REROUTE" and action.routeVersion is not None:
            self._route_versions[action.vehicleId] = action.routeVersion
        return ActionResult(
            action.vehicleId, action.action, True, None, action.routeVersion, route
        )

    def forget(self, vehicle_id: str) -> None:
        """차량이 시뮬레이션을 빠져나갔을 때 routeVersion 기록을 정리한다."""
        self._route_versions.pop(vehicle_id, None)

    def _stale_reason(self, action: VehicleAction) -> str | None:
        """이미 적용한 버전 이하의 요청이면 거절 사유를 돌려준다."""
        if action.routeVersion is None:
            return None
        applied = self._route_versions.get(action.vehicleId)
        if applied is not None and action.routeVersion <= applied:
            return f"stale routeVersion (applied {applied})"
        return None
