import { ActionDispatcher } from './ActionDispatcher.js';
import { ClientReactionCoordinator } from './ClientReactionCoordinator.js';
import { DriverBehaviorModel } from './DriverBehaviorModel.js';
import { EvacsWsTransport, readAndResetLocationStats } from './EvacsWsTransport.js';
import { TraciBridgeClient } from './TraciBridgeClient.js';
import { VirtualVehicleManager } from './VirtualVehicleManager.js';
import type { SumoFrame } from './contracts.js';

const BRIDGE_URL = process.env.EVACS_BRIDGE_URL ?? 'ws://127.0.0.1:8765';
// evacs-ws-server(Socket.IO)의 기본 포트. 경로는 Socket.IO 기본값(/socket.io)을 쓴다.
const GATEWAY_URL = process.env.EVACS_GATEWAY_URL ?? 'http://127.0.0.1:8080';

// 차량 수십 대가 매초 같은 에러를 던지므로(LocationReporter가 1초 주기)
// 그대로 찍으면 스택 수백 줄에 원인이 묻힌다. 같은 메시지는 모아서 센다.
const errorCounts = new Map<string, number>();
const onError = (error: unknown) => {
  const key = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  const seen = errorCounts.get(key) ?? 0;
  errorCounts.set(key, seen + 1);
  // 첫 1건만 스택까지 보여주고, 나머지는 아래 상태 요약에서 횟수로 본다.
  if (seen === 0) console.error('[client-adapter]', error);
};

async function main(): Promise<void> {
  // 1. Python Adapter 연결
  const bridge = new TraciBridgeClient(BRIDGE_URL, onError);

  // 2. 행동 결정/전달 체인 구성
  const dispatcher = new ActionDispatcher(bridge, onError);
  const behavior = new DriverBehaviorModel();
  let manager: VirtualVehicleManager;
  const coordinator = new ClientReactionCoordinator(
    behavior,
    dispatcher,
    id => manager.getState(id),
    onError,
    id => manager.emergencyLaneIndexNear(id),
  );

  // 3. 차량별 가상 클라이언트 관리자
  manager = new VirtualVehicleManager({
    coordinator,
    createTransport: () => new EvacsWsTransport(GATEWAY_URL),
    onError,
  });

  // 4. 프레임 수신 → 차량 생성/갱신/제거 → 예약 행동 전달
  bridge.onFrame((frame: SumoFrame) => {
    void handleFrame(frame, manager, dispatcher);
  });
  bridge.onActionResult(result => {
    if (!result.success) console.warn('[action failed]', result.vehicleId, result.action, result.reason);
  });

  await bridge.connect();
  console.log(`[client-adapter] bridge connected: ${BRIDGE_URL}`);
  console.log(`[client-adapter] gateway target: ${GATEWAY_URL}`);

  // 5초마다 Gateway 접속 상태 요약. 실서버에 붙였을 때 "연결은 됐는데 거부"인지
  // "접속 자체가 안 되는지"를 이 한 줄로 가른다.
  const statusTimer = setInterval(() => {
    const summary = manager.statusSummary();
    const total = Object.values(summary).reduce((a, b) => a + b, 0);
    const parts = Object.entries(summary).map(([k, v]) => `${k}=${v}`);
    const errors = [...errorCounts.entries()].map(([k, v]) => `${k} x${v}`);
    errorCounts.clear();
    // 브리지·위치 지표를 같이 찍는다. `connected=N`은 Socket.IO 상태일 뿐이라
    // 프레임이 끊겨 위치 전송이 0건이 된 상태와 구분되지 않는다(실제로 겪은 사고).
    const bridgeStats = bridge.stats();
    const location = readAndResetLocationStats();
    const age =
      bridgeStats.lastFrameAgeS === null ? '없음' : `${bridgeStats.lastFrameAgeS.toFixed(1)}s`;
    console.log(
      `[gateway] 차량 ${total}대 ${parts.join(' ') || '(없음)'}` +
        ` | bridge=${bridgeStats.connected ? 'up' : 'down'} frames=${bridgeStats.frames}` +
        ` last=${age} vehicles=${bridgeStats.lastFrameVehicles}` +
        ` reconnects=${bridgeStats.reconnects}` +
        ` | loc sent=${location.sent} ok=${location.accepted}` +
        (errors.length ? ` | 최근 5초 에러: ${errors.join(', ')}` : ''),
    );
  }, 5000);
  statusTimer.unref();

  const shutdown = async () => {
    clearInterval(statusTimer);
    await manager.stopAll();
    await bridge.disconnect();
    process.exit(0);
  };
  process.on('SIGINT', () => void shutdown());
  process.on('SIGTERM', () => void shutdown());
}

async function handleFrame(
  frame: SumoFrame,
  manager: VirtualVehicleManager,
  dispatcher: ActionDispatcher,
): Promise<void> {
  for (const snapshot of frame.vehicles) {
    // departedVehicleIds에만 의존하지 않는다. 어댑터가 시뮬레이션 도중에 붙거나
    // 재연결하면 이미 출발한 차량은 departed 목록에 다시 나타나지 않기 때문이다.
    if (manager.getState(snapshot.vehicleId) === undefined) {
      await manager.createVehicle(snapshot, frame.simulationTime);
    } else {
      manager.updateVehicle(snapshot, frame.simulationTime);
    }
  }

  for (const vehicleId of frame.arrivedVehicleIds) {
    dispatcher.clearVehicle(vehicleId);
    await manager.removeVehicle(vehicleId);
  }

  await dispatcher.dispatchPending(frame.simulationTime);
}

main().catch(error => {
  onError(error);
  process.exit(1);
});
