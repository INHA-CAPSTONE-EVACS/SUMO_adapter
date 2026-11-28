import WebSocket from 'ws';
import type { ActionResult, BridgeMessage, SumoFrame, Unsubscribe, VehicleAction } from './contracts.js';

/** 프레임이 이 시간(ms) 동안 안 오면 연결이 죽은 것으로 보고 끊고 다시 붙는다. */
const STALE_FRAME_MS = Number(process.env.EVACS_BRIDGE_STALE_MS ?? 15000);
/** 워치독 점검 주기(ms). */
const WATCHDOG_INTERVAL_MS = Number(process.env.EVACS_BRIDGE_WATCHDOG_MS ?? 5000);
/** 재연결 백오프 상한(ms). */
const MAX_BACKOFF_MS = 10000;

/** 브리지 상태 지표. "연결은 됐는데 데이터가 안 흐른다"를 로그 한 줄로 가르기 위한 값. */
export interface BridgeStats {
  connected: boolean;
  /** 마지막 프레임 수신 후 경과(초). 한 번도 못 받았으면 null. */
  lastFrameAgeS: number | null;
  /** 조회 시 리셋되는 누적 프레임 수. */
  frames: number;
  /** 마지막 프레임의 차량 수. */
  lastFrameVehicles: number;
  /** 재연결 횟수(누적). */
  reconnects: number;
}

/**
 * Python Adapter와 양방향 통신을 수행한다. 통신은 websocket으로 이뤄진다.
 *
 * 연결이 조용히 죽는 것(노드 간 TCP half-open)은 반드시 스스로 감지해야 한다.
 * 감지하지 못하면 프레임이 끊겨도 프로세스는 살아 있고, `LocationReporter`는
 * "값이 바뀔 때만" 보내므로 **에러 한 줄 없이 위치 전송이 0건**이 된다.
 * (실제 사고: 2분간 ws-server 위치 수신 0, 로그는 `connected=178`로 정상 표시.)
 */
export class TraciBridgeClient {
  private socket?: WebSocket;
  private readonly frameListeners = new Set<(frame: SumoFrame) => void>();
  private readonly resultListeners = new Set<(result: ActionResult) => void>();
  private watchdog?: ReturnType<typeof setInterval>;
  private retryTimer?: ReturnType<typeof setTimeout>;
  private retryCount = 0;
  private closed = false;
  private lastFrameAt?: number;
  private frames = 0;
  private lastFrameVehicles = 0;
  private reconnects = 0;

  constructor(
    private readonly url: string,
    private readonly onError: (error: unknown) => void = () => {},
  ) {}

  /** Python Adapter에 WebSocket 연결. 최초 연결만 reject하고 이후는 자동 재연결한다. */
  connect(): Promise<void> {
    this.closed = false;
    return new Promise((resolve, reject) => {
      this.open(error => (error ? reject(error) : resolve()));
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

  /** 상태 요약용 지표. `frames`는 호출 시 리셋된다. */
  stats(): BridgeStats {
    const frames = this.frames;
    this.frames = 0;
    return {
      connected: this.socket?.readyState === WebSocket.OPEN,
      lastFrameAgeS: this.lastFrameAt === undefined ? null : (Date.now() - this.lastFrameAt) / 1000,
      frames,
      lastFrameVehicles: this.lastFrameVehicles,
      reconnects: this.reconnects,
    };
  }

  /** WebSocket 연결 종료 */
  async disconnect(): Promise<void> {
    this.closed = true;
    if (this.watchdog) clearInterval(this.watchdog);
    this.watchdog = undefined;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
    const socket = this.socket;
    this.socket = undefined;
    if (!socket) return;
    await new Promise<void>(resolve => {
      socket.once('close', () => resolve());
      socket.close();
    });
  }

  // --- 내부 ---------------------------------------------------------------
  private open(settle?: (error?: Error) => void): void {
    const socket = new WebSocket(this.url);
    this.socket = socket;
    let settled = false;
    const done = (error?: Error) => {
      if (settled) return;
      settled = true;
      settle?.(error);
    };

    socket.on('open', () => {
      this.retryCount = 0;
      // 프레임을 아직 못 받은 상태에서 워치독이 곧바로 끊지 않도록 기준점을 잡는다.
      this.lastFrameAt = Date.now();
      this.startWatchdog();
      done();
    });
    socket.on('message', raw => this.handleMessage(raw.toString()));
    // 연결 후의 error/close를 반드시 받아야 한다. 안 받으면 조용히 멈춘다.
    socket.on('error', error => {
      this.onError(error);
      done(error as Error);
    });
    socket.on('close', (code, reason) => {
      if (this.socket !== socket) return;
      this.socket = undefined;
      if (this.closed) return;
      console.error(
        `[bridge] 연결 끊김 code=${code} reason=${reason?.toString() || '(없음)'} — 재연결합니다`,
      );
      done(new Error(`bridge closed before open (code=${code})`));
      this.scheduleReconnect();
    });
  }

  private startWatchdog(): void {
    if (this.watchdog) return;
    this.watchdog = setInterval(() => {
      if (this.closed) return;
      const socket = this.socket;
      if (!socket) return;
      const age = Date.now() - (this.lastFrameAt ?? 0);
      if (age < STALE_FRAME_MS) return;
      // half-open TCP에는 close 이벤트가 오지 않는다. terminate로 강제 종료해야
      // close 핸들러가 돌고 재연결 경로를 탄다.
      console.error(`[bridge] ${(age / 1000).toFixed(1)}초간 프레임 없음 — 끊고 재연결합니다`);
      socket.terminate();
    }, WATCHDOG_INTERVAL_MS);
    this.watchdog.unref();
  }

  private scheduleReconnect(): void {
    if (this.closed || this.retryTimer) return;
    const delay = Math.min(1000 * 2 ** Math.min(this.retryCount++, 4), MAX_BACKOFF_MS);
    this.retryTimer = setTimeout(() => {
      this.retryTimer = undefined;
      if (this.closed) return;
      this.reconnects++;
      console.log(`[bridge] 재연결 시도 #${this.reconnects}: ${this.url}`);
      this.open(error => {
        if (error) this.scheduleReconnect();
        else console.log(`[bridge] 재연결 성공: ${this.url}`);
      });
    }, delay);
    this.retryTimer.unref();
  }

  private handleMessage(raw: string): void {
    let message: BridgeMessage;
    try {
      message = JSON.parse(raw) as BridgeMessage;
    } catch (error) {
      this.onError(error);
      return;
    }
    if (message.type === 'SUMO_FRAME') {
      this.lastFrameAt = Date.now();
      this.frames++;
      this.lastFrameVehicles = message.payload.vehicles.length;
      for (const listener of this.frameListeners) listener(message.payload);
    } else if (message.type === 'ACTION_RESULT') {
      for (const listener of this.resultListeners) listener(message.payload);
    }
  }
}
