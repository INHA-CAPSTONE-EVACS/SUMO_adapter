#!/usr/bin/env node
/**
 * Gateway 접속 진단. `nc -z`로 포트가 열려 보이는데 어댑터가 timeout 날 때 쓴다.
 *
 *   node tools/probe-gateway.mjs http://<ec2>:8080
 *   EVACS_GATEWAY_URL=http://<ec2>:8080 node tools/probe-gateway.mjs
 *
 * nc는 TCP 핸드셰이크만 본다 — "포트 열림"은 Socket.IO 서버가 거기 있다는 뜻이 아니고,
 * WebSocket 업그레이드가 통한다는 뜻도 아니다. 아래 4단계로 어느 층에서 끊기는지 가른다.
 *
 *   1. TCP        — nc -z 와 동일
 *   2. HTTP        — 아무 HTTP 응답이 오나 (리버스 프록시/다른 앱 여부)
 *   3. Engine.IO   — /socket.io/?EIO=4&transport=polling 이 `0{"sid":...}`를 주나
 *   4. WebSocket   — transports:['websocket'] 로 붙고 connection.ready 가 오나 (어댑터와 동일)
 *
 * 3은 되고 4가 안 되면 업그레이드를 막는 리버스 프록시(nginx/ALB)다.
 * 1만 되고 2/3이 안 되면 그 포트의 프로세스가 Socket.IO 서버가 아니거나 HTTPS다.
 */
import net from 'node:net';
import { io } from 'socket.io-client';

const RAW = process.argv[2] ?? process.env.EVACS_GATEWAY_URL ?? 'http://127.0.0.1:8080';
const TIMEOUT = Number(process.env.PROBE_TIMEOUT_MS ?? 8000);
const url = new URL(RAW);
const port = Number(url.port || (url.protocol === 'https:' ? 443 : 80));

const ok = (s) => console.log(`  \u001b[32mOK\u001b[0m   ${s}`);
const bad = (s) => console.log(`  \u001b[31mFAIL\u001b[0m ${s}`);

function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(`${label} ${ms}ms 초과`)), ms).unref()),
  ]);
}

function tcp() {
  return new Promise((resolve, reject) => {
    const sock = net.createConnection({ host: url.hostname, port });
    sock.setTimeout(TIMEOUT);
    sock.once('connect', () => (sock.destroy(), resolve()));
    sock.once('timeout', () => (sock.destroy(), reject(new Error('TCP timeout'))));
    sock.once('error', (e) => (sock.destroy(), reject(e)));
  });
}

async function http() {
  const res = await withTimeout(fetch(new URL('/', url), { redirect: 'manual' }), TIMEOUT, 'HTTP');
  return `${res.status} ${res.headers.get('server') ?? ''} ${res.headers.get('x-powered-by') ?? ''}`.trim();
}

async function engineio() {
  const probe = new URL(`${url.pathname.replace(/\/$/, '')}/socket.io/`, url);
  probe.searchParams.set('EIO', '4');
  probe.searchParams.set('transport', 'polling');
  const res = await withTimeout(fetch(probe), TIMEOUT, 'Engine.IO');
  const body = (await res.text()).slice(0, 200);
  if (!body.startsWith('0{')) throw new Error(`Socket.IO 핸드셰이크가 아님: ${res.status} ${body}`);
  const info = JSON.parse(body.slice(1));
  return `sid=${info.sid} upgrades=[${info.upgrades}] pingTimeout=${info.pingTimeout}`;
}

function socketio(transports) {
  return new Promise((resolve, reject) => {
    const socket = io(RAW, {
      query: { vehicleId: 'PROBE_0001', vehicleType: 'GENERAL' },
      transports,
      reconnection: false,
      forceNew: true,
      timeout: TIMEOUT,
    });
    const done = (err, msg) => {
      clearTimeout(timer);
      socket.removeAllListeners();
      socket.disconnect();
      err ? reject(err) : resolve(msg);
    };
    const timer = setTimeout(
      () => done(new Error(`${TIMEOUT}ms 안에 connection.ready 없음 (connected=${socket.connected})`)),
      TIMEOUT + 1500,
    );
    socket.once('connection.ready', () => done(null, `connection.ready (transport=${socket.io.engine.transport.name})`));
    socket.once('connect_error', (e) => done(new Error(`connect_error: ${e.message}`)));
    socket.once('disconnect', (r) => done(new Error(`connection.ready 전에 끊김: ${r} (서버가 세션을 거절)`)));
  });
}

const steps = [
  ['1. TCP        ', () => tcp().then(() => `${url.hostname}:${port} 연결됨`)],
  ['2. HTTP       ', http],
  ['3. Engine.IO  ', engineio],
  ['4. WS 업그레이드', () => socketio(['websocket'])],
  ['5. polling 폴백', () => socketio(['polling', 'websocket'])],
];

console.log(`\n[probe] ${RAW} (timeout ${TIMEOUT}ms)\n`);
const failed = [];
for (const [label, fn] of steps) {
  try {
    ok(`${label} ${await fn()}`);
  } catch (e) {
    bad(`${label} ${e.message}`);
    failed.push(label.trim());
  }
}

console.log('');
if (!failed.length) console.log('[probe] 전부 통과 — 어댑터도 붙어야 한다.');
else if (failed.includes('1. TCP')) console.log('[probe] 포트 자체가 안 열렸다 — 보안그룹/서버 기동 확인.');
else if (failed.includes('3. Engine.IO'))
  console.log('[probe] 그 포트의 프로세스가 Socket.IO 서버가 아니거나 HTTPS다 (https:// 로 다시 시도).');
else if (failed.includes('4. WS 업그레이드'))
  console.log(
    '[probe] HTTP는 되는데 WebSocket 업그레이드가 막힌다 — 앞단 nginx/ALB에\n' +
      '        Upgrade/Connection 헤더 전달(또는 ALB 리스너 WebSocket 허용)이 필요하다.\n' +
      "        임시 회피: EvacsWsTransport의 transports를 ['polling','websocket']로.",
  );
else console.log('[probe] 위 FAIL 줄을 보라.');
process.exit(failed.length ? 1 : 0);
