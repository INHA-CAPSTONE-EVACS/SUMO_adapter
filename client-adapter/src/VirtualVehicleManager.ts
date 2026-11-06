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

  /** 관리 중인 모든 가상 클라이언트 종료 */
  async stopAll(): Promise<void> {
    const ids = [...this.vehicles.keys()];
    await Promise.all(ids.map(id => this.removeVehicle(id)));
  }
}
