import type { YieldAlertIssued } from '@evacs/client-core';
import type { VehicleAction, VehicleState } from './contracts.js';

/** 운전자 반응 지연(초). 알림 수신 직후가 아니라 사람처럼 늦게 반응한다. */
const REACTION_DELAY_SECONDS = 1.5;
/** 양보 시 목표 감속 속도(m/s). */
const YIELD_SPEED_MPS = 2.0;

/**
 * 양보 알림을 받은 가상 운전자의 행동을 결정한다.
 * 알림이 해제(null)되면 정상 주행으로 복귀한다.
 */
export class DriverBehaviorModel {
  reaction(alert: YieldAlertIssued | null, state: VehicleState): VehicleAction {
    const base = { vehicleId: state.vehicleId, executeAt: state.simulationTime + REACTION_DELAY_SECONDS };

    // 양보 상황 종료 후 정상 주행으로 복귀
    if (!alert) return { ...base, action: 'RESUME' };

    // 긴급차량 본인은 양보할 필요가 없다
    if (state.vehicleType === 'EMERGENCY') return { ...base, action: 'NO_ACTION' };

    // 우측 차선이 있으면 이동 경로 확보를 위해 차선 변경, 없으면 감속
    if (state.laneIndex > 0) {
      return { ...base, action: 'CHANGE_LANE', targetLaneIndex: state.laneIndex - 1, alertId: alert.alertId };
    }
    if (state.speedMps > YIELD_SPEED_MPS) {
      return { ...base, action: 'SLOW_DOWN', targetSpeedMps: YIELD_SPEED_MPS, alertId: alert.alertId };
    }
    return { ...base, action: 'NO_ACTION', alertId: alert.alertId };
  }
}
