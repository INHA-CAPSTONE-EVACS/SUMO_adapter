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
import { toRerouteAction } from '../dist/RouteActionMapper.js';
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
const routeErrors = [];
const coordinator = new ClientReactionCoordinator(
  new DriverBehaviorModel(),
  dispatcher,
  id => manager.getState(id),
  error => routeErrors.push(error),
  id => manager.emergencyLaneIndexNear(id),
);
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
  edgeId: 'edge-1',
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

// 5. 경로 이벤트 수신 → REROUTE가 enqueue되고 waypoints 마지막이 목적지
const ambulance = { ...snapshot, vehicleId: 'amb0', vehicleType: 'EMERGENCY' };
await manager.createVehicle(ambulance, 20.0);
await sleep(300);
assert.equal(gatewayConns.length, 2, '긴급차량도 Gateway에 연결되어야 한다');

const waypoints = [
  { latitude: 37.451, longitude: 126.651 },
  { latitude: 37.452, longitude: 126.652 },
];
const destination = { latitude: 37.453, longitude: 126.653 };
const routeMessage = (routeVersion, details) => ({
  type: 'EMERGENCY_ROUTE_UPDATED',
  dispatchId: 'dispatch-1',
  eventId: `event-${routeVersion}`,
  routeVersion,
  details,
});
const details = { destination, waypoints, congestedSegments: ['edge-a'], estimatedTravelSeconds: 95 };

received.actions.length = 0;
gatewayConns[1].emit('emergency.route.updated', routeMessage(1, details));
await sleep(300);
await dispatcher.dispatchPending(20.0);
await sleep(200);
assert.equal(received.actions.length, 1, '경로 갱신은 반응 지연 없이 바로 전달되어야 한다');
assert.deepEqual(received.actions[0], {
  vehicleId: 'amb0',
  action: 'REROUTE',
  waypoints: [...waypoints, destination],
  routeVersion: 1,
  executeAt: 20.0,
});
assert.deepEqual(received.actions[0].waypoints.at(-1), destination, 'waypoints 마지막이 목적지여야 한다');
assert.equal(routeErrors.length, 0);

// 6. 불량 payload → enqueue하지 않고 onError로만 통지
const badDetails = [
  undefined,
  null,
  { ...details, waypoints: 'not-an-array' },
  { ...details, waypoints: [null] },
  { ...details, waypoints: [{ latitude: '37.45', longitude: 126.65 }] },
  { ...details, destination: undefined },
  { ...details, destination: { latitude: 37.45 } },
];
badDetails.forEach((bad, index) => {
  gatewayConns[1].emit('emergency.route.updated', routeMessage(2 + index, bad));
});
await sleep(300);
await dispatcher.dispatchPending(30.0);
await sleep(200);
assert.equal(received.actions.length, 1, '불량 payload는 전달되지 않아야 한다');
assert.equal(routeErrors.length, badDetails.length, '불량 payload는 onError로 통지되어야 한다');

// JSON으로 표현할 수 없는 값(NaN/Infinity)은 변환 함수에서 직접 확인한다
const state = manager.getState('amb0');
assert.equal(toRerouteAction(routeMessage(NaN, details), state), undefined);
assert.equal(
  toRerouteAction(routeMessage(1, { ...details, destination: { latitude: Infinity, longitude: 126.65 } }), state),
  undefined,
);

// 7. 구독 해제 → 알림·경로 리스너가 모두 떨어져야 한다
const released = [];
coordinator.register('fake', {
  onAlert: () => () => released.push('alert'),
  onRoute: () => () => released.push('route'),
});
coordinator.unregister('fake');
assert.deepEqual(released, ['alert', 'route']);
await manager.removeVehicle('amb0');

// 8. 양보 방향: 긴급차량이 쓰는 차로를 피해서 비킨다
const alert = alertVersion => ({
  type: 'YIELD_ALERT_ISSUED',
  alertId: `alert-${alertVersion}`,
  alertVersion,
  expiresAt: new Date(Date.now() + 60_000).toISOString(),
});

received.actions.length = 0;
// edge-1: 긴급차량이 2차로(index 2)로 달린다
await manager.createVehicle({ ...snapshot, vehicleId: 'amb1', vehicleType: 'EMERGENCY', laneIndex: 2 }, 40.0);
await manager.createVehicle({ ...snapshot, vehicleId: 'other', laneIndex: 1 }, 40.0);
await manager.createVehicle({ ...snapshot, vehicleId: 'blocker', laneIndex: 2 }, 40.0);
// edge-2: 편도 1차로에 긴급차량과 같은 차로
await manager.createVehicle(
  { ...snapshot, vehicleId: 'amb2', vehicleType: 'EMERGENCY', laneIndex: 0, laneCount: 1, edgeId: 'edge-2' },
  40.0,
);
await manager.createVehicle(
  { ...snapshot, vehicleId: 'single', laneIndex: 0, laneCount: 1, edgeId: 'edge-2' },
  40.0,
);
await sleep(300);

assert.equal(manager.emergencyLaneIndexNear('blocker'), 2, '같은 엣지 긴급차량 차로를 찾아야 한다');
assert.equal(manager.emergencyLaneIndexNear('single'), 0, '엣지별로 긴급차량을 구분해야 한다');

coordinator.onAlert('other', alert(2));
coordinator.onAlert('single', alert(3));
await dispatcher.dispatchPending(45.0);
await sleep(200);
assert.equal(received.actions.length, 0, '긴급차량 차로가 아니면 움직이지 않는다(편도 1차로는 감속도 안 한다)');

coordinator.onAlert('blocker', alert(4));
await dispatcher.dispatchPending(45.0);
await sleep(200);
assert.equal(received.actions.length, 1, '긴급차량 차로의 차량만 비켜야 한다');
assert.equal(received.actions[0].vehicleId, 'blocker');
assert.equal(received.actions[0].action, 'CHANGE_LANE');
assert.equal(received.actions[0].targetLaneIndex, 1, '긴급차량 차로에서 벗어나야 한다');

for (const id of ['amb1', 'other', 'blocker', 'amb2', 'single']) await manager.removeVehicle(id);

await bridge.disconnect();
bridgeServer.close();
await gatewayServer.close();
console.log('smoke OK:', {
  locations: received.locations.length,
  acks: received.acks.length,
  actions: received.actions.length,
});
process.exit(0);
