import type { LocationSource, Unsubscribe, VehicleLocation } from '@evacs/client-core';

/**
 * SUMO 차량의 위치 데이터를 실제 GPS와 동일한 인터페이스로 제공한다.
 * SharedClient(ClientRuntime)는 이 객체가 SUMO에서 온 좌표인지 알 필요가 없다.
 */
export class SumoLocationProvider implements LocationSource {
  private readonly subscribers = new Set<(location: VehicleLocation) => void>();
  private running = false;
  private latest?: VehicleLocation;

  /** 위치 데이터 공급 시작 */
  async start(): Promise<void> {
    this.running = true;
    if (this.latest) this.emit(this.latest);
  }

  subscribe(callback: (location: VehicleLocation) => void): Unsubscribe {
    this.subscribers.add(callback);
    return () => this.subscribers.delete(callback);
  }

  /** 새로운 위치 정보 저장 및 구독자에게 전달 */
  pushLocation(location: VehicleLocation): void {
    this.latest = location;
    if (this.running) this.emit(location);
  }

  /** 위치 공급 종료 및 구독 정리 */
  stop(): void {
    this.running = false;
  }

  private emit(location: VehicleLocation): void {
    for (const subscriber of this.subscribers) subscriber(location);
  }
}
