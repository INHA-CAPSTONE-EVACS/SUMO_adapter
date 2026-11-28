/**
 * 가짜 EVACS Gateway. `evacs-ws-server`(NestJS + Socket.IO) 없이 Client Adapter를
 * 끝까지 돌려보기 위한 도구다. 와이어 계약은 실서버와 동일하게 맞춘다.
 *
 *   node tools/mock-gateway.mjs
 *
 * - Socket.IO http://127.0.0.1:8080 (기본 경로 /socket.io)
 *     query { vehicleId, vehicleType } → `connection.ready` emit
 *     `location.update` 수신 → ACK `{ status, sequence }`
 *     `yield.alert` 전송
 * - http://127.0.0.1:8080/vehicles  : 현재 접속 중인 가상 차량 목록
 * - http://127.0.0.1:8080/alert     : 양보 알림 발송 (?vehicleId=veh0, 생략 시 전체)
 * - http://127.0.0.1:8080/clear     : 양보 알림 해제 (?vehicleId=veh0, 생략 시 전체)
 */
import http from 'node:http';
import { Server } from 'socket.io';

const PORT = Number(process.env.MOCK_GATEWAY_PORT ?? 8080);

/** vehicleId → { socket, locations } */
const vehicles = new Map();
let alertSeq = 0;

const server = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const targets = url.searchParams.has('vehicleId')
    ? [url.searchParams.get('vehicleId')].filter(id => vehicles.has(id))
    : [...vehicles.keys()];

  if (url.pathname === '/vehicles') {
    return json(res, [...vehicles.entries()].map(([id, v]) => ({ vehicleId: id, locations: v.locations })));
  }
  if (url.pathname === '/alert') {
    const alertId = `alert-${++alertSeq}`;
    for (const id of targets) {
      vehicles.get(id).socket.emit('yield.alert', {
        type: 'YIELD_ALERT_REQUESTED',
        alertId,
        decisionVersion: 1,
        expiresAt: new Date(Date.now() + 60_000).toISOString(),
      });
    }
    console.log(`[gateway] YIELD_ALERT_REQUESTED ${alertId} → ${targets.length}대`);
    return json(res, { alertId, sent: targets });
  }
  if (url.pathname === '/clear') {
    const alertId = `alert-${alertSeq}`;
    for (const id of targets) {
      vehicles.get(id).socket.emit('yield.alert.cleared', { type: 'YIELD_ALERT_CLEAR_REQUESTED', alertId });
    }
    console.log(`[gateway] YIELD_ALERT_CLEAR_REQUESTED ${alertId} → ${targets.length}대`);
    return json(res, { alertId, sent: targets });
  }
  res.writeHead(404).end();
});

const ioServer = new Server(server, { cors: { origin: '*' } });

ioServer.on('connection', socket => {
  const query = socket.handshake.query ?? {};
  const vehicleId = typeof query.vehicleId === 'string' ? query.vehicleId : undefined;
  const vehicleType = typeof query.vehicleType === 'string' ? query.vehicleType : undefined;
  if (!vehicleId || !vehicleType) {
    // 실서버와 같은 동작: 식별 정보가 없으면 세션을 만들지 않고 끊는다.
    console.log('[gateway] 식별 정보 누락으로 연결 종료');
    socket.disconnect(true);
    return;
  }

  // 같은 차량의 이전 연결은 끊는다(실서버 SessionRegistry와 동일).
  const previous = vehicles.get(vehicleId);
  if (previous) previous.socket.disconnect(true);
  vehicles.set(vehicleId, { socket, locations: 0 });
  socket.emit('connection.ready', { vehicleId, vehicleType, connectedAt: new Date().toISOString() });
  console.log(`[gateway] + ${vehicleId} (총 ${vehicles.size}대)`);

  socket.on('location.update', (payload, ack) => {
    const entry = vehicles.get(vehicleId);
    if (entry) {
      entry.locations += 1;
      if (entry.locations % 5 === 1) {
        const kmh = (payload.speedMps * 3.6).toFixed(1);
        const heading = Math.round(payload.headingDegrees);
        const lane = payload.laneIndex == null ? '' : ` lane ${payload.laneIndex + 1}/${payload.laneCount ?? '?'}`;
        console.log(`[loc] ${vehicleId} #${payload.sequence} ${payload.latitude.toFixed(5)},${payload.longitude.toFixed(5)} ${kmh}km/h ${heading}°(${compass(heading)})${lane}`);
      }
    }
    if (typeof ack === 'function') ack({ status: 'ACCEPTED', sequence: payload.sequence });
  });

  socket.on('yield.alert.ack', payload => {
    console.log(`[ack] ${vehicleId} ${payload.alertId} v${payload.decisionVersion}`);
  });

  socket.on('disconnect', () => {
    // 재연결로 교체된 뒤 들어온 종료 이벤트가 새 세션을 지우지 않게 한다.
    if (vehicles.get(vehicleId)?.socket === socket) vehicles.delete(vehicleId);
    console.log(`[gateway] - ${vehicleId} (총 ${vehicles.size}대)`);
  });
});

function json(res, body) {
  res.writeHead(200, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body, null, 2));
}

/** SUMO 방위각(0=북, 시계방향)을 8방위 약어로. */
function compass(deg) {
  const names = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  return names[Math.round(((deg % 360) + 360) % 360 / 45) % 8];
}

server.listen(PORT, '127.0.0.1', () => {
  console.log(`[gateway] mock EVACS gateway (Socket.IO): http://127.0.0.1:${PORT}`);
  console.log(`[gateway] 알림 발송: curl "http://127.0.0.1:${PORT}/alert"`);
});
