#!/usr/bin/env bash
# 4개 프로세스를 올바른 순서로 띄우고, Ctrl+C 한 번으로 전부 내린다.
#
#   ./tools/run-all.sh
#
# 교차로 하나만 잘라낸 시나리오로 돌리려면(차량이 교차로에 집중돼 양보 관찰이 쉽다):
#
#   EVACS_SCENARIO_DIR=../scenario-inhadae ./tools/run-all.sh
#
# (경로는 app.py의 작업 디렉터리 = EVACS-SUMO-Continuous 기준)
#
# 다중 클라이언트 TraCI는 클라이언트 하나가 끊기면 SUMO가 통째로 종료된다.
# 그래서 app.py와 어댑터는 생명주기를 같이 가져가야 한다 — 이 스크립트가 그걸 묶는다.
#
# 로그: /tmp/evacs-*.log
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$HERE/.."
CONTINUOUS="${EVACS_CONTINUOUS_DIR:-$ROOT/../EVACS-Test/EVACS-SUMO-Continuous}"
BRIDGE_PORT="${EVACS_BRIDGE_PORT:-8766}"
GATEWAY_PORT="${MOCK_GATEWAY_PORT:-8080}"
CONTROL_PORT="${EVACS_CONTROL_PORT:-8767}"

PIDS=()

# --- 사전 점검 (trap 설치 전에 한다) ---------------------------------------
# cleanup()은 패턴으로 프로세스를 죽이므로, trap을 걸어둔 뒤에 여기서 exit하면
# 이미 떠 있던 남의 프로세스까지 정리해 버린다. 반드시 trap보다 먼저.
need() { [[ -x "$1" ]] || { echo "[run-all] 없음: $1" >&2; exit 1; }; }
need "$CONTINUOUS/.venv/bin/python"
need "$ROOT/python-adapter/.venv/bin/python"
[[ -f "$ROOT/client-adapter/dist/main.js" ]] || {
  echo "[run-all] client-adapter를 먼저 빌드하세요: cd client-adapter && npm install && npm run build" >&2
  exit 1
}

# 이전 실행이 남아 있으면 포트 충돌로 조용히 실패한다. 먼저 걸러낸다.
for port_desc in "8000:지도 UI(app.py)" "8001:GPS WebSocket(app.py)" "8813:SUMO TraCI" "$GATEWAY_PORT:가짜 Gateway" "$BRIDGE_PORT:브리지" "$CONTROL_PORT:제어 API"; do
  port="${port_desc%%:*}"
  desc="${port_desc#*:}"
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "[run-all] 포트 $port 이 이미 사용 중입니다 ($desc). 이전 실행이 남아 있는지 확인하세요:" >&2
    lsof -nP -iTCP:"$port" -sTCP:LISTEN >&2
    exit 1
  fi
done

# --- 여기서부터 우리가 띄운 것만 존재한다 ------------------------------------
cleanup() {
  echo
  echo "[run-all] 종료 중..."
  # `( ... ) &` 는 서브셸 PID를 주므로 자식까지 같이 내려야 한다.
  for pid in "${PIDS[@]}"; do
    pkill -P "$pid" 2>/dev/null
    kill "$pid" 2>/dev/null
  done
  sleep 1
  for pid in "${PIDS[@]}"; do
    pkill -9 -P "$pid" 2>/dev/null
    kill -9 "$pid" 2>/dev/null
  done
  # Flask 개발 서버는 리로더 자식 프로세스를 띄우므로 PID 트리만으로는 다 안 죽는다.
  pkill -f "EVACS-SUMO-Continuous.*app\.py" 2>/dev/null
  pkill -f "tools/mock-gateway\.mjs" 2>/dev/null
  pkill -f "python-adapter.*main\.py" 2>/dev/null
  pkill -f "client-adapter.*dist/main\.js" 2>/dev/null
  pkill -f "sumo -n .*roads.net.xml" 2>/dev/null
  wait 2>/dev/null
  echo "[run-all] 완료"
}
trap cleanup EXIT INT TERM

rm -f /tmp/evacs-apppy.log /tmp/evacs-gateway.log /tmp/evacs-python.log /tmp/evacs-client.log

# 1) 상황 생성 — app.py가 SUMO까지 띄운다 (반드시 다중 클라이언트 모드로)
echo "[run-all] app.py 시작 (EVACS_NUM_CLIENTS=2)"
( cd "$CONTINUOUS" && EVACS_NUM_CLIENTS=2 ./.venv/bin/python app.py ) > /tmp/evacs-apppy.log 2>&1 &
PIDS+=($!)

# SUMO가 TraCI 포트를 열 때까지 기다린다. 두 가지 함정이 있다.
#  1) app.py의 로그를 기다리면 안 된다 — --num-clients 2 에서는 모든 클라이언트가
#     붙어야 traci.start()가 반환되므로 app.py는 어댑터가 붙기 전까지 블로킹된다.
#  2) 포트에 실제로 접속해 확인하면 안 된다(/dev/tcp, nc -z 등) — 그 접속이
#     2번 클라이언트로 집계되고, 끊는 순간 SUMO가 'peer shutdown'으로 종료된다.
# 따라서 접속하지 않고 LISTEN 상태만 들여다본다.
echo "[run-all] SUMO 네트워크 로딩 대기 중 (최대 180초)..."
TRACI_PORT="${EVACS_TRACI_PORT:-8813}"
ready=0
for _ in $(seq 1 180); do
  if lsof -nP -iTCP:"$TRACI_PORT" -sTCP:LISTEN 2>/dev/null | grep -q sumo; then
    ready=1
    break
  fi
  kill -0 "${PIDS[0]}" 2>/dev/null || { echo "[run-all] app.py가 죽었습니다. /tmp/evacs-apppy.log 확인" >&2; exit 1; }
  sleep 1
done
[[ "$ready" == 1 ]] || { echo "[run-all] SUMO가 $TRACI_PORT 포트를 열지 않았습니다. /tmp/evacs-apppy.log 확인" >&2; exit 1; }
echo "[run-all] SUMO TraCI 포트 열림"

# 2) 가짜 EVACS Gateway
( cd "$ROOT/client-adapter" && MOCK_GATEWAY_PORT="$GATEWAY_PORT" node tools/mock-gateway.mjs ) > /tmp/evacs-gateway.log 2>&1 &
PIDS+=($!)

# 3) SUMO Adapter — 접속하는 순간 시뮬레이션이 진행되기 시작한다
( cd "$ROOT/python-adapter" && EVACS_BRIDGE_PORT="$BRIDGE_PORT" EVACS_CONTROL_PORT="$CONTROL_PORT" ./.venv/bin/python main.py ) > /tmp/evacs-python.log 2>&1 &
PIDS+=($!)
sleep 5

# 4) Client Adapter
( cd "$ROOT/client-adapter" \
    && EVACS_BRIDGE_URL="ws://127.0.0.1:$BRIDGE_PORT" \
       EVACS_GATEWAY_URL="http://127.0.0.1:$GATEWAY_PORT" \
       node dist/main.js ) > /tmp/evacs-client.log 2>&1 &
PIDS+=($!)

cat <<EOF

[run-all] 전부 실행됨
  지도 UI        http://127.0.0.1:8000
  가상 클라이언트  curl http://127.0.0.1:$GATEWAY_PORT/vehicles
  양보 알림       curl http://127.0.0.1:$GATEWAY_PORT/alert
  알림 해제       curl http://127.0.0.1:$GATEWAY_PORT/clear
  경로 변경       curl -X POST http://127.0.0.1:$CONTROL_PORT/reroute -H 'Content-Type: application/json' \\
                    -d '{"vehicleId":"EVACS_EMG_CALL_000","routeVersion":1,"waypoints":[{"latitude":37.45093,"longitude":126.65776}]}'
  로그           tail -f /tmp/evacs-{apppy,gateway,python,client}.log

Ctrl+C 로 전부 종료합니다.
EOF

# 하나라도 죽으면(= SUMO 종료) 전부 내린다
while true; do
  for pid in "${PIDS[@]}"; do
    kill -0 "$pid" 2>/dev/null || { echo "[run-all] 프로세스 $pid 종료 감지 — 전부 내립니다"; exit 1; }
  done
  sleep 2
done
