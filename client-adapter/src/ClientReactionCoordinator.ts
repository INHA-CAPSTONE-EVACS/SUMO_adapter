import type { ClientRuntime, EmergencyRouteUpdated, Unsubscribe, YieldAlertIssued } from '@evacs/client-core';
import type { ActionDispatcher } from './ActionDispatcher.js';
import type { DriverBehaviorModel } from './DriverBehaviorModel.js';
import { toRerouteAction } from './RouteActionMapper.js';
import type { VehicleState } from './contracts.js';

/**
 * 클라이언트에서 발생한 양보 알림과 경로 갱신을 차량 행동 결정 및 실행 과정에 연결한다.
 */
export class ClientReactionCoordinator {
  private readonly subscriptions = new Map<string, Unsubscribe[]>();

  constructor(
    private readonly behavior: DriverBehaviorModel,
    private readonly dispatcher: ActionDispatcher,
    /** VirtualVehicleManager.getState() 주입. 순환 의존을 피하기 위해 함수로 받는다. */
    private readonly getState: (vehicleId: string) => VehicleState | undefined,
    private readonly onError: (error: unknown) => void = () => {},
    /**
     * 같은 도로에서 긴급차량이 쓰는 차로. VirtualVehicleManager 주입.
     * 주지 않으면 "오른쪽으로 비킨다" 기본 규칙으로 떨어진다.
     */
    private readonly getAvoidLaneIndex: (vehicleId: string) => number | undefined = () => undefined,
  ) {}

  /** 특정 차량의 SharedClient 알림·경로 이벤트 구독 등록 */
  register(vehicleId: string, runtime: ClientRuntime): void {
    this.unregister(vehicleId);
    this.subscriptions.set(vehicleId, [
      runtime.onAlert(alert => this.onAlert(vehicleId, alert)),
      runtime.onRoute(route => this.onRoute(vehicleId, route)),
    ]);
  }

  /** 양보 알림 수신 시 차량 행동 결정 요청 및 실행 예약 */
  onAlert(vehicleId: string, alert: YieldAlertIssued | null): void {
    const state = this.getState(vehicleId);
    if (!state) return;
    const action = this.behavior.reaction(alert, state, {
      avoidLaneIndex: alert ? this.getAvoidLaneIndex(vehicleId) : undefined,
    });
    if (action.action === 'NO_ACTION') return;
    this.dispatcher.enqueue(action);
  }

  /** 경로 갱신 수신 시 REROUTE 실행 예약. 불량 페이로드는 통지만 하고 버린다 */
  onRoute(vehicleId: string, route: EmergencyRouteUpdated): void {
    const state = this.getState(vehicleId);
    if (!state) return;
    const action = toRerouteAction(route, state);
    if (!action) {
      this.onError(new Error(`invalid EMERGENCY_ROUTE_UPDATED payload for ${vehicleId}`));
      return;
    }
    this.dispatcher.enqueue(action);
  }

  /** 차량 종료 시 알림·경로 이벤트 구독 해제 */
  unregister(vehicleId: string): void {
    for (const unsubscribe of this.subscriptions.get(vehicleId) ?? []) unsubscribe();
    this.subscriptions.delete(vehicleId);
  }
}
