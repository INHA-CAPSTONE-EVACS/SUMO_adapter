// 브리지 워치독·재연결 실측: 프레임이 끊긴 half-open 상태를 흉내내고
// TraciBridgeClient가 스스로 끊고 다시 붙어 프레임을 재개하는지 본다.
import { WebSocketServer } from 'ws';
import { TraciBridgeClient } from '../dist/TraciBridgeClient.js';

const PORT = 8899;
const frame = (t, n) => JSON.stringify({
  type: 'SUMO_FRAME',
  payload: {
    simulationTime: t,
    vehicles: Array.from({ length: n }, (_, i) => ({
      vehicleId: `V${i}`, vehicleType: 'NORMAL', latitude: 37.4, longitude: 126.6,
      speedMps: 1, headingDegrees: 0, laneIndex: 0, laneCount: 2, edgeId: 'E0',
    })),
    departedVehicleIds: [],
    arrivedVehicleIds: [],
  },
});

const server = new WebSocketServer({ port: PORT });
let connections = 0;
server.on('connection', socket => {
  connections++;
  const generation = connections;
  let t = 0;
  // 1세대는 3프레임만 보내고 영구히 침묵한다(= TCP는 살아 있는데 데이터만 끊긴 상태).
  const limit = generation === 1 ? 3 : Infinity;
  const timer = setInterval(() => {
    if (t >= limit) return;
    socket.send(frame(++t, 5));
  }, 200);
  socket.on('close', () => clearInterval(timer));
});

const received = [];
const client = new TraciBridgeClient(`ws://127.0.0.1:${PORT}`, e => console.error('onError', e.message));
client.onFrame(f => received.push(f.simulationTime));
await client.connect();

const sleep = ms => new Promise(r => setTimeout(r, ms));
await sleep(1000);
const beforeStall = received.length;
const statsStalled = client.stats();
await sleep(5000); // STALE_FRAME_MS(1500ms) 경과 → terminate → 재연결 → 2세대 프레임 재개
const after = client.stats();

await client.disconnect();
server.close();

const ok =
  beforeStall >= 3 &&
  after.reconnects >= 1 &&
  after.frames > 0 &&
  connections >= 2 &&
  received.length > beforeStall;
console.log(JSON.stringify({
  beforeStall, statsStalledFrames: statsStalled.frames,
  totalFrames: received.length, reconnects: after.reconnects,
  framesLast5s: after.frames, serverConnections: connections, bridgeUp: after.connected,
}));
console.log(ok ? 'WATCHDOG OK' : 'WATCHDOG FAIL');
process.exit(ok ? 0 : 1);
