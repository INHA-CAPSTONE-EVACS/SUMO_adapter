import { io, type Socket } from 'socket.io-client';
import type {
  Ack,
  LocationUpdateDto,
  OutboundEvent,
  ServerEvent,
  Unsubscribe,
  VehicleProfile,
  WsTransport,
  YieldAlertAcknowledged,
} from '@evacs/client-core';

/**
 * EVACS Gateway 전송 구현. `evacs-ws-server`(NestJS + Socket.IO)의 계약에 맞춘다.
 *
 * - 핸드셰이크: `io(url, { query: { vehicleId, vehicleType } })`
 *   → 서버 `WsGateway.handleConnection()`이 세션을 등록하고 `connection.ready`를 emit한다.
 *     식별 정보가 없으면 서버가 바로 `disconnect(true)` 하므로, 연결 완료 판정은
 *     소켓의 `connect`가 아니라 **`connection.ready` 수신**으로 한다.
 * - 위치 전송: `location.update` + ACK 콜백 → `{ status: 'ACCEPTED'|'REJECTED', sequence, reason }`
 * - 알림 수신: `yield.alert` → client-core의 `YieldAlertIssued`와 동일 형태.
 *   알림은 `yield.alert.cleared`(`YIELD_ALERT_CLEARED`)를 받을 때만 꺼진다 —
 *   클라이언트는 `expiresAt`으로 스스로 끄지 않는다(만료 시에도 서버가 해제를 보낸다).
 * - 경로 갱신: `emergency.route.updated` → client-core의 `EmergencyRouteUpdated`와 동일 형태
 *
 * 재연결은 client-core의 `EvacsWsClient`가 `onClose` → 백오프로 처리한다.
 * Socket.IO 자체 재연결을 켜면 두 겹이 되어 소켓이 중복 생성되므로 `reconnection: false`.
 */
export const LOCATION_UPDATE_EVENT = 'location.update';
export const CONNECTION_READY_EVENT = 'connection.ready';
export const YIELD_ALERT_EVENT = 'yield.alert';
export const YIELD_ALERT_CLEARED_EVENT = 'yield.alert.cleared';
export const ROUTE_UPDATE_EVENT = 'emergency.route.updated';
export const YIELD_ALERT_ACK_EVENT = 'yield.alert.ack';

/**
 * 위치 전송 집계. 차량 수백 대가 각자 소켓을 쓰므로 개별 로그는 쓸 수 없고,
 * "지금 실제로 몇 건이 서버에 꽂히고 있나"를 5초 요약 한 줄로 보기 위한 카운터다.
 * 조회(`readAndResetLocationStats`) 시 리셋한다.
 */
let locationSent = 0;
let locationAccepted = 0;

export function readAndResetLocationStats(): { sent: number; accepted: number } {
  const stats = { sent: locationSent, accepted: locationAccepted };
  locationSent = 0;
  locationAccepted = 0;
  return stats;
}

/** 서버 `LocationAck`. */
interface LocationAckReply {
  status: 'ACCEPTED' | 'REJECTED';
  sequence: number;
  reason?: string;
}

export class EvacsWsTransport implements WsTransport {
  private socket?: Socket;
  private readonly messageListeners = new Set<(event: ServerEvent) => void>();
  private readonly closeListeners = new Set<() => void>();

  constructor(
    private readonly url: string,
    private readonly ackTimeoutMs = 5000,
  ) {}

  connect(profile: VehicleProfile): Promise<void> {
    return new Promise((resolve, reject) => {
      // forceNew: 기본 동작은 같은 URL의 Manager(엔진 연결)를 재사용해 여러 차량이
      // 소켓 하나를 공유하게 된다. 차량마다 별도 세션이어야 하므로 반드시 새로 만든다.
      const socket = io(this.url, {
        query: { vehicleId: profile.vehicleId, vehicleType: profile.vehicleType },
        transports: ['websocket'],
        reconnection: false,
        forceNew: true,
      });
      this.socket = socket;

      const settle = (error?: Error) => {
        socket.off(CONNECTION_READY_EVENT, onReady);
        socket.off('connect_error', onError);
        socket.off('disconnect', onEarlyDisconnect);
        if (error) {
          socket.disconnect();
          if (this.socket === socket) this.socket = undefined;
          reject(error);
          return;
        }
        socket.on('disconnect', () => {
          for (const listener of this.closeListeners) listener();
        });
        resolve();
      };
      const onReady = () => settle();
      const onError = (error: Error) => settle(error);
      // 식별 정보 누락/세션 거절은 ready 없이 끊기는 형태로 나타난다.
      const onEarlyDisconnect = (reason: string) =>
        settle(new Error(`gateway rejected the connection before ${CONNECTION_READY_EVENT}: ${reason}`));

      socket.once(CONNECTION_READY_EVENT, onReady);
      socket.once('connect_error', onError);
      socket.once('disconnect', onEarlyDisconnect);

      socket.on(YIELD_ALERT_EVENT, (message: ServerEvent) => this.emitMessage(message));
      socket.on(YIELD_ALERT_CLEARED_EVENT, (message: ServerEvent) => this.emitMessage(message));
      socket.on(ROUTE_UPDATE_EVENT, (message: ServerEvent) => this.emitMessage(message));
    });
  }

  async send(event: OutboundEvent, payload: LocationUpdateDto | YieldAlertAcknowledged): Promise<Ack> {
    const socket = this.socket;
    if (!socket || !socket.connected) throw new Error('gateway is not connected');

    if (event === 'VEHICLE_LOCATION_UPDATED') {
      locationSent++;
      const reply = (await socket
        .timeout(this.ackTimeoutMs)
        .emitWithAck(LOCATION_UPDATE_EVENT, payload)) as LocationAckReply;
      const accepted = reply?.status === 'ACCEPTED';
      if (accepted) locationAccepted++;
      return { accepted, raw: reply };
    }

    // 서버에 `YIELD_ALERT_ACKNOWLEDGED` 수신부가 아직 없다(설계서 범위 밖).
    // ACK을 기다리면 타임아웃으로 client-core가 알림 처리를 실패로 본다 → 발사 후 성공 처리.
    socket.emit(YIELD_ALERT_ACK_EVENT, payload);
    return { accepted: true };
  }

  onMessage(callback: (event: ServerEvent) => void): Unsubscribe {
    this.messageListeners.add(callback);
    return () => this.messageListeners.delete(callback);
  }

  onClose(callback: () => void): Unsubscribe {
    this.closeListeners.add(callback);
    return () => this.closeListeners.delete(callback);
  }

  async close(): Promise<void> {
    const socket = this.socket;
    this.socket = undefined;
    if (!socket) return;
    // 의도적인 종료다. onClose(재연결 유도)를 울리지 않도록 리스너를 먼저 떼어낸다.
    socket.removeAllListeners();
    socket.disconnect();
  }

  private emitMessage(message: ServerEvent): void {
    if (!message || typeof (message as { type?: unknown }).type !== 'string') return;
    for (const listener of this.messageListeners) listener(message);
  }
}
