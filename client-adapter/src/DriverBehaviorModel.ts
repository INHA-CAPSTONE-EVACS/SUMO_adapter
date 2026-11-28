import type { YieldAlertIssued } from '@evacs/client-core';
import type { VehicleAction, VehicleState } from './contracts.js';

/** 운전자 반응 지연(초). 알림 수신 직후가 아니라 사람처럼 늦게 반응한다. */
const REACTION_DELAY_SECONDS = 1.5;

/** 양보 행동을 결정할 때 참고하는 주변 정보. */
export interface YieldContext {
  /**
   * 긴급차량이 달려오는 차로(0-based). 같은 엣지에 긴급차량이 없으면 undefined.
   * 알림 계약에 `avoidLaneIndex`가 생기면 그 값으로 대체한다.
   */
  avoidLaneIndex?: number;
}

/**
 * 양보 알림을 받은 가상 운전자의 행동을 결정한다.
 * 알림이 해제(null)되면 정상 주행으로 복귀한다.
 */
export class DriverBehaviorModel {
  reaction(
    alert: YieldAlertIssued | null,
    state: VehicleState,
    context: YieldContext = {},
  ): VehicleAction {
    const base = { vehicleId: state.vehicleId, executeAt: state.simulationTime + REACTION_DELAY_SECONDS };

    // 양보 상황 종료 후 정상 주행으로 복귀
    if (!alert) return { ...base, action: 'RESUME' };

    // 긴급차량 본인은 양보할 필요가 없다
    if (state.vehicleType === 'EMERGENCY') return { ...base, action: 'NO_ACTION' };

    const target = this.yieldLaneIndex(state, context.avoidLaneIndex);
    if (target === undefined) return { ...base, action: 'NO_ACTION', alertId: alert.alertId };
    return { ...base, action: 'CHANGE_LANE', targetLaneIndex: target, alertId: alert.alertId };
  }

  /**
   * 비켜줄 차로를 고른다. 비킬 수 없거나 비킬 필요가 없으면 undefined.
   *
   * 편도 1차로에서는 감속하지 않는다 — 긴급차량 앞에 느린 벽을 세우는 역효과라
   * 아무것도 하지 않는 편이 낫다(실제 양보는 서브레인 측면 이동이 필요하다).
   */
  private yieldLaneIndex(state: VehicleState, avoidLaneIndex?: number): number | undefined {
    const right = state.laneIndex - 1;
    const left = state.laneIndex + 1;
    const hasRight = right >= 0;
    const hasLeft = left <= state.laneCount - 1;

    // 긴급차량 차로를 모를 때의 기본값: 오른쪽으로 비킨다.
    if (avoidLaneIndex === undefined) return hasRight ? right : undefined;

    // 긴급차량 차로가 아니면 이미 비켜 있다. 여기서 움직이면 오히려 긴급차량
    // 차로로 들어가 막아버릴 수 있다.
    if (state.laneIndex !== avoidLaneIndex) return undefined;
    if (hasRight) return right;
    if (hasLeft) return left;
    return undefined;
  }
}
