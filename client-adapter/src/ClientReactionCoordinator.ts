import type { ClientRuntime, Unsubscribe, YieldAlertIssued } from '@evacs/client-core';
import type { ActionDispatcher } from './ActionDispatcher.js';
import type { DriverBehaviorModel } from './DriverBehaviorModel.js';
import type { VehicleState } from './contracts.js';

/**
 * 클라이언트에서 발생한 양보 알림을 차량 행동 결정 및 실행 과정에 연결한다.
 */
export class ClientReactionCoordinator {
  private readonly subscriptions = new Map<string, Unsubscribe>();

  constructor(
    private readonly behavior: DriverBehaviorModel,
    private readonly dispatcher: ActionDispatcher,
    /** VirtualVehicleManager.getState() 주입. 순환 의존을 피하기 위해 함수로 받는다. */
    private readonly getState: (vehicleId: string) => VehicleState | undefined,
  ) {}

  /** 특정 차량의 SharedClient 알림 이벤트 구독 등록 */
  register(vehicleId: string, runtime: ClientRuntime): void {
    this.unregister(vehicleId);
    const unsubscribe = runtime.onAlert(alert => this.onAlert(vehicleId, alert));
    this.subscriptions.set(vehicleId, unsubscribe);
  }

  /** 양보 알림 수신 시 차량 행동 결정 요청 및 실행 예약 */
  onAlert(vehicleId: string, alert: YieldAlertIssued | null): void {
    const state = this.getState(vehicleId);
    if (!state) return;
    const action = this.behavior.reaction(alert, state);
    if (action.action === 'NO_ACTION') return;
    this.dispatcher.enqueue(action);
  }

  /** 차량 종료 시 알림 이벤트 구독 해제 */
  unregister(vehicleId: string): void {
    this.subscriptions.get(vehicleId)?.();
    this.subscriptions.delete(vehicleId);
  }
}
