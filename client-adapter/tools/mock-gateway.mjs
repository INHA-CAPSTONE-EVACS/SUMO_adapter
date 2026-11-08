/**
 * 가짜 EVACS Gateway. 실제 서버가 준비되기 전에 Client Adapter를 끝까지 돌려보기 위한 도구다.
 *
 *   node tools/mock-gateway.mjs
 *
 * - ws://127.0.0.1:8080/ws/vehicle  : 차량별 WebSocket 연결 수신
 * - http://127.0.0.1:8080/vehicles  : 현재 접속 중인 가상 차량 목록
 * - http://127.0.0.1:8080/alert     : 양보 알림 발송 (?vehicleId=veh0, 생략 시 전체)
 * - http://127.0.0.1:8080/clear     : 양보 알림 해제 (?vehicleId=veh0, 생략 시 전체)
 */
import http from 'node:http';
import { WebSocketServer } from 'ws';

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
      vehicles.get(id).socket.send(JSON.stringify({
        type: 'YIELD_ALERT_ISSUED',
        alertId,
        alertVersion: 1,
        expiresAt: new Date(Date.now() + 60_000).toISOString(),
      }));
    }
    console.log(`[gateway] YIELD_ALERT_ISSUED ${alertId} → ${targets.length}대`);
    return json(res, { alertId, sent: targets });
  }
  if (url.pathname === '/clear') {
    const alertId = `alert-${alertSeq}`;
    for (const id of targets) {
      vehicles.get(id).socket.send(JSON.stringify({ type: 'YIELD_ALERT_CLEARED', alertId }));
    }
    console.log(`[gateway] YIELD_ALERT_CLEARED ${alertId} → ${targets.length}대`);
    return json(res, { alertId, sent: targets });
  }
  res.writeHead(404).end();
});

const wss = new WebSocketServer({ server, path: '/ws/vehicle' });

wss.on('connection', (socket, req) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  const vehicleId = url.searchParams.get('vehicleId') ?? `unknown-${Math.random()}`;
  vehicles.set(vehicleId, { socket, locations: 0 });
  console.log(`[gateway] + ${vehicleId} (총 ${vehicles.size}대)`);

  socket.on('message', raw => {
    const message = JSON.parse(raw.toString());
    if (message.event === 'VEHICLE_LOCATION_UPDATED') {
      const entry = vehicles.get(vehicleId);
      entry.locations += 1;
      const p = message.payload;
      if (entry.locations % 5 === 1) {
        const kmh = (p.speedMps * 3.6).toFixed(1);
        const heading = Math.round(p.headingDegrees);
        const lane = p.laneIndex == null ? '' : ` lane ${p.laneIndex + 1}/${p.laneCount ?? '?'}`;
        console.log(`[loc] ${vehicleId} #${p.sequence} ${p.latitude.toFixed(5)},${p.longitude.toFixed(5)} ${kmh}km/h ${heading}°(${compass(heading)})${lane}`);
      }
    } else if (message.event === 'YIELD_ALERT_ACKNOWLEDGED') {
      console.log(`[ack] ${vehicleId} ${message.payload.alertId} v${message.payload.alertVersion}`);
    }
    socket.send(JSON.stringify({ requestId: message.requestId, accepted: true }));
  });

  socket.on('close', () => {
    vehicles.delete(vehicleId);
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
  console.log(`[gateway] mock EVACS gateway: ws://127.0.0.1:${PORT}/ws/vehicle`);
  console.log(`[gateway] 알림 발송: curl "http://127.0.0.1:${PORT}/alert"`);
});
