import { ClientRuntime } from '@evacs/client-core';
import type { ClientReactionCoordinator } from './ClientReactionCoordinator.js';
import { SumoLocationProvider } from './SumoLocationProvider.js';
import type { VehicleSnapshot, VehicleState } from './contracts.js';
import type { WsTransport } from '@evacs/client-core';

interface VehicleSession {
  runtime: ClientRuntime;
  provider: SumoLocationProvider;
  state: VehicleState;
}

export interface VirtualVehicleManagerOptions {
  coordinator: ClientReactionCoordinator;
  /** 차량 1대당 하나의 전송 객체를 만든다. */
  createTransport: (snapshot: VehicleSnapshot) => WsTransport;
  onError?: (error: unknown) => void;
}

/**
 * SUMO 차량별 가상 클라이언트의 생명주기를 관리한다.
 * 인스턴스는 차량과 1대 1로 연결되며 독립적으로 관리한다.
 */
export class VirtualVehicleManager {
  private readonly vehicles = new Map<string, VehicleSession>();

  constructor(private readonly options: VirtualVehicleManagerOptions) {}

  /** 새로운 차량에 대응하는 SharedClient 인스턴스 생성 */
  async createVehicle(snapshot: VehicleSnapshot, simulationTime: number): Promise<void> {
    if (this.vehicles.has(snapshot.vehicleId)) return;

    const provider = new SumoLocationProvider();
    const runtime = new ClientRuntime({
      profile: { vehicleId: snapshot.vehicleId, vehicleType: snapshot.vehicleType },
      locationSource: provider,
      transport: this.options.createTransport(snapshot),
      onError: this.options.onError,
    });

    const session: VehicleSession = { runtime, provider, state: { ...snapshot, simulationTime } };
    this.vehicles.set(snapshot.vehicleId, session);

    this.options.coordinator.register(snapshot.vehicleId, runtime);
    await runtime.start();
  }

  /** 차량 상태 갱신 및 LocationProvider에 위치 공급 */
  updateVehicle(snapshot: VehicleSnapshot, simulationTime: number): void {
    const session = this.vehicles.get(snapshot.vehicleId);
    if (!session) return;
    session.state = { ...snapshot, simulationTime };
    session.provider.pushLocation({
      latitude: snapshot.latitude,
      longitude: snapshot.longitude,
      speedMps: snapshot.speedMps,
      headingDegrees: snapshot.headingDegrees,
      laneIndex: snapshot.laneIndex,
      laneCount: snapshot.laneCount,
      measuredAt: new Date().toISOString(),
    });
  }

  /** 차량의 SharedClient 종료 및 관리 목록에서 제거 */
  async removeVehicle(vehicleId: string): Promise<void> {
    const session = this.vehicles.get(vehicleId);
    if (!session) return;
    this.vehicles.delete(vehicleId);
    this.options.coordinator.unregister(vehicleId);
    await session.runtime.dispose();
  }

  /** 특정 차량의 최신 상태 조회 */
  getState(vehicleId: string): VehicleState | undefined {
    return this.vehicles.get(vehicleId)?.state;
  }

  /**
   * 같은 엣지에서 가장 가까운 긴급차량이 달리는 차로(0-based). 없으면 undefined.
   *
   * 양보 알림은 어느 차로를 비워야 하는지 알려주지 않으므로, 어댑터가 프레임으로
   * 이미 받고 있는 긴급차량 상태에서 직접 구한다(서버 계약 변경 없음).
   */
  emergencyLaneIndexNear(vehicleId: string): number | undefined {
    const state = this.vehicles.get(vehicleId)?.state;
    if (!state) return undefined;
    let laneIndex: number | undefined;
    let nearest = Infinity;
    for (const session of this.vehicles.values()) {
      const other = session.state;
      if (other.vehicleType !== 'EMERGENCY') continue;
      if (other.edgeId !== state.edgeId) continue;
      // 같은 엣지 안에서의 순위만 가리면 되므로 위경도 제곱거리로 충분하다.
      const distance =
        (other.latitude - state.latitude) ** 2 + (other.longitude - state.longitude) ** 2;
      if (distance < nearest) {
        nearest = distance;
        laneIndex = other.laneIndex;
      }
    }
    return laneIndex;
  }

  /**
   * Gateway 접속 상태별 차량 수. 실서버에 붙일 때 "몇 대가 실제로 연결됐는지"를
   * 볼 수 있는 유일한 창이다 — 없으면 LocationReporter의
   * `WebSocket is not connected` 스택만 반복돼 원인 판별이 안 된다.
   */
  statusSummary(): Record<string, number> {
    const counts: Record<string, number> = {};
    for (const session of this.vehicles.values()) {
      const status = session.runtime.getStatus();
      counts[status] = (counts[status] ?? 0) + 1;
    }
    return counts;
  }

  /** 관리 중인 모든 가상 클라이언트 종료 */
  async stopAll(): Promise<void> {
    const ids = [...this.vehicles.keys()];
    await Promise.all(ids.map(id => this.removeVehicle(id)));
  }
}
