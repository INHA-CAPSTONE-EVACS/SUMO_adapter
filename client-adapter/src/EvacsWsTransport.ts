import WebSocket from 'ws';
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
 * EVACS Gateway WebSocket 전송 구현(잠정).
 *
 * client-core는 전송 계층을 호스트가 구현하도록 열어 두었다. 이 구현은
 * `{ event, requestId, payload }` 요청 / `{ requestId, accepted }` 응답 봉투를 가정한다.
 * Gateway 계약이 확정되면 이 파일만 교체하면 된다. React Native 클라이언트도
 * 동일 계약으로 자체 전송을 구현한다.
 */
export class EvacsWsTransport implements WsTransport {
  private socket?: WebSocket;
  private sequence = 0;
  private readonly pending = new Map<string, (ack: Ack) => void>();
  private readonly messageListeners = new Set<(event: ServerEvent) => void>();
  private readonly closeListeners = new Set<() => void>();

  constructor(
    private readonly url: string,
    private readonly ackTimeoutMs = 5000,
  ) {}

  connect(profile: VehicleProfile): Promise<void> {
    return new Promise((resolve, reject) => {
      const url = `${this.url}?vehicleId=${encodeURIComponent(profile.vehicleId)}&vehicleType=${encodeURIComponent(profile.vehicleType)}`;
      const socket = new WebSocket(url);
      this.socket = socket;
      socket.once('open', () => resolve());
      socket.once('error', error => reject(error));
      socket.on('message', raw => this.handleMessage(raw.toString()));
      socket.on('close', () => {
        for (const listener of this.closeListeners) listener();
      });
    });
  }

  send(event: OutboundEvent, payload: LocationUpdateDto | YieldAlertAcknowledged): Promise<Ack> {
    const socket = this.socket;
    if (!socket || socket.readyState !== WebSocket.OPEN) return Promise.reject(new Error('gateway is not connected'));
    const requestId = `${Date.now()}-${++this.sequence}`;
    return new Promise<Ack>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(requestId);
        reject(new Error(`ack timeout: ${event}`));
      }, this.ackTimeoutMs);
      this.pending.set(requestId, ack => {
        clearTimeout(timer);
        resolve(ack);
      });
      socket.send(JSON.stringify({ event, requestId, payload }), error => {
        if (!error) return;
        clearTimeout(timer);
        this.pending.delete(requestId);
        reject(error);
      });
    });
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
    await new Promise<void>(resolve => {
      socket.once('close', () => resolve());
      socket.close();
    });
  }

  private handleMessage(raw: string): void {
    let message: { requestId?: string; accepted?: boolean; type?: string };
    try {
      message = JSON.parse(raw);
    } catch {
      return;
    }
    if (message.requestId) {
      const resolver = this.pending.get(message.requestId);
      this.pending.delete(message.requestId);
      resolver?.({ accepted: message.accepted !== false, raw: message });
      return;
    }
    if (message.type) for (const listener of this.messageListeners) listener(message as unknown as ServerEvent);
  }
}
