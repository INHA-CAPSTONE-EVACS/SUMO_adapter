import WebSocket from 'ws';
import type { ActionResult, BridgeMessage, SumoFrame, Unsubscribe, VehicleAction } from './contracts.js';

/**
 * Python Adapter와 양방향 통신을 수행한다. 통신은 websocket으로 이뤄진다.
 */
export class TraciBridgeClient {
  private socket?: WebSocket;
  private readonly frameListeners = new Set<(frame: SumoFrame) => void>();
  private readonly resultListeners = new Set<(result: ActionResult) => void>();

  constructor(
    private readonly url: string,
    private readonly onError: (error: unknown) => void = () => {},
  ) {}

  /** Python Adapter에 WebSocket 연결 */
  connect(): Promise<void> {
    return new Promise((resolve, reject) => {
      const socket = new WebSocket(this.url);
      this.socket = socket;
      socket.once('open', () => resolve());
      socket.once('error', error => reject(error));
      socket.on('message', raw => this.handleMessage(raw.toString()));
    });
  }

  /** SUMO 차량 상태 프레임 수신 이벤트 등록 */
  onFrame(callback: (frame: SumoFrame) => void): Unsubscribe {
    this.frameListeners.add(callback);
    return () => this.frameListeners.delete(callback);
  }

  /** 차량 제어 명령 처리 결과 수신 이벤트 등록 */
  onActionResult(callback: (result: ActionResult) => void): Unsubscribe {
    this.resultListeners.add(callback);
    return () => this.resultListeners.delete(callback);
  }

  /** 차량 제어 명령을 Python Adapter로 전송 */
  async sendAction(action: VehicleAction): Promise<void> {
    const socket = this.socket;
    if (!socket || socket.readyState !== WebSocket.OPEN) throw new Error('bridge is not connected');
    const message: BridgeMessage = { type: 'VEHICLE_ACTION', payload: action };
    await new Promise<void>((resolve, reject) => {
      socket.send(JSON.stringify(message), error => (error ? reject(error) : resolve()));
    });
  }

  /** WebSocket 연결 종료 */
  async disconnect(): Promise<void> {
    const socket = this.socket;
    this.socket = undefined;
    if (!socket) return;
    await new Promise<void>(resolve => {
      socket.once('close', () => resolve());
      socket.close();
    });
  }

  private handleMessage(raw: string): void {
    let message: BridgeMessage;
    try {
      message = JSON.parse(raw) as BridgeMessage;
    } catch (error) {
      this.onError(error);
      return;
    }
    if (message.type === 'SUMO_FRAME') for (const listener of this.frameListeners) listener(message.payload);
    else if (message.type === 'ACTION_RESULT') for (const listener of this.resultListeners) listener(message.payload);
  }
}
