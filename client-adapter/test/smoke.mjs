/**
 * 브리지/게이트웨이를 가짜 WebSocket 서버로 대체한 연동 스모크 테스트.
 * SUMO 없이 Client Adapter 체인(프레임 수신 → 클라이언트 생성 → 알림 → 행동 전달)을 검증한다.
 */
import { WebSocketServer } from 'ws';
import { Server as IoServer } from 'socket.io';
import assert from 'node:assert/strict';
import { ActionDispatcher } from '../dist/ActionDispatcher.js';
import { ClientReactionCoordinator } from '../dist/ClientReactionCoordinator.js';
import { DriverBehaviorModel } from '../dist/DriverBehaviorModel.js';
import { EvacsWsTransport } from '../dist/EvacsWsTransport.js';
import { TraciBridgeClient } from '../dist/TraciBridgeClient.js';
import { VirtualVehicleManager } from '../dist/VirtualVehicleManager.js';

const BRIDGE_PORT = 18765;
const GATEWAY_PORT = 18080;

const received = { locations: [], acks: [], actions: [] };

// --- 가짜 Python Adapter (브리지 서버) ---
const bridgeServer = new WebSocketServer({ port: BRIDGE_PORT });
let bridgeConn;
bridgeServer.on('connection', socket => {
  bridgeConn = socket;
  socket.on('message', raw => {
    const message = JSON.parse(raw.toString());
    if (message.type === 'VEHICLE_ACTION') received.actions.push(message.payload);
  });
});

// --- 가짜 EVACS Gateway (evacs-ws-server와 같은 Socket.IO 계약) ---
const gatewayServer = new IoServer(GATEWAY_PORT);
const gatewayConns = [];
gatewayServer.on('connection', socket => {
  const { vehicleId, vehicleType } = socket.handshake.query;
  if (!vehicleId || !vehicleType) {
    socket.disconnect(true);
    return;
  }
  gatewayConns.push(socket);
  socket.emit('connection.ready', { vehicleId, vehicleType, connectedAt: new Date().toISOString() });
  socket.on('location.update', (payload, ack) => {
    received.locations.push(payload);
    ack?.({ status: 'ACCEPTED', sequence: payload.sequence });
  });
  socket.on('yield.alert.ack', payload => received.acks.push(payload));
});

// --- Client Adapter 조립 ---
const onError = error => console.error('[smoke]', error);
const bridge = new TraciBridgeClient(`ws://127.0.0.1:${BRIDGE_PORT}`, onError);
const dispatcher = new ActionDispatcher(bridge, onError);
let manager;
const coordinator = new ClientReactionCoordinator(new DriverBehaviorModel(), dispatcher, id => manager.getState(id));
manager = new VirtualVehicleManager({
  coordinator,
  createTransport: () => new EvacsWsTransport(`http://127.0.0.1:${GATEWAY_PORT}`),
  onError,
});

await bridge.connect();

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const snapshot = {
  vehicleId: 'veh0',
  vehicleType: 'NORMAL',
  latitude: 37.45,
  longitude: 126.65,
  speedMps: 11.0,
  headingDegrees: 90,
  laneIndex: 1,
  laneCount: 3,
};

// 1. 신규 차량 → SharedClient 생성 및 Gateway 연결
await manager.createVehicle(snapshot, 10.0);
await sleep(300);
assert.equal(gatewayConns.length, 1, '차량당 Gateway 연결 1개');

// 2. 위치 갱신 → 서버로 위치 전송
manager.updateVehicle({ ...snapshot, speedMps: 12.0 }, 11.0);
await sleep(1300);
assert.ok(received.locations.length >= 1, '위치 업데이트가 Gateway로 전송되어야 한다');
assert.equal(received.locations[0].vehicleId, 'veh0');
assert.equal(received.locations[0].laneIndex, 1, '차선 번호가 서버 payload에 실려야 한다');
assert.equal(received.locations[0].laneCount, 3, '도로 전체 차선 수가 서버 payload에 실려야 한다');

// 3. 양보 알림 수신 → 행동 결정 → 예약 → 실행 시점에 브리지로 전달
gatewayConns[0].emit('yield.alert', {
  type: 'YIELD_ALERT_ISSUED',
  alertId: 'alert-1',
  alertVersion: 1,
  expiresAt: new Date(Date.now() + 60_000).toISOString(),
});
await sleep(300);
assert.ok(received.acks.length >= 1, '알림 ACK가 전송되어야 한다');

await dispatcher.dispatchPending(11.0);
assert.equal(received.actions.length, 0, '반응 지연 전에는 전달되지 않는다');

await dispatcher.dispatchPending(13.0);
await sleep(200);
assert.equal(received.actions.length, 1, '반응 지연 후 행동이 전달되어야 한다');
assert.equal(received.actions[0].action, 'CHANGE_LANE');
assert.equal(received.actions[0].targetLaneIndex, 0);

// 4. 차량 종료 → 정리
await manager.removeVehicle('veh0');
assert.equal(manager.getState('veh0'), undefined);

await bridge.disconnect();
bridgeServer.close();
await gatewayServer.close();
console.log('smoke OK:', {
  locations: received.locations.length,
  acks: received.acks.length,
  actions: received.actions.length,
});
process.exit(0);
