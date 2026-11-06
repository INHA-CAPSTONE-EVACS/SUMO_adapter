import type { TraciBridgeClient } from './TraciBridgeClient.js';
import type { VehicleAction } from './contracts.js';

/**
 * 결정된 차량 행동을 관리하고 실행 시점에 도달하면 Python Adapter에 전달한다.
 */
export class ActionDispatcher {
  private pending: VehicleAction[] = [];

  constructor(
    private readonly bridge: TraciBridgeClient,
    private readonly onError: (error: unknown) => void = () => {},
  ) {}

  /** 차량 행동 명령을 대기열에 등록 */
  enqueue(action: VehicleAction): void {
    if (action.action === 'NO_ACTION') return;
    this.pending.push(action);
  }

  /** 실행 시점에 도달한 명령을 Python Adapter로 전달 */
  async dispatchPending(simulationTime: number): Promise<void> {
    const ready = this.pending.filter(action => action.executeAt <= simulationTime);
    if (ready.length === 0) return;
    this.pending = this.pending.filter(action => action.executeAt > simulationTime);
    for (const action of ready) {
      try {
        await this.bridge.sendAction(action);
      } catch (error) {
        this.onError(error);
      }
    }
  }

  /** 특정 차량에 예약된 행동 명령 제거 */
  clearVehicle(vehicleId: string): void {
    this.pending = this.pending.filter(action => action.vehicleId !== vehicleId);
  }
}
