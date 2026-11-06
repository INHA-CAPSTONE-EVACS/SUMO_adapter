#!/usr/bin/env bash
# 테스트용 SUMO 실행 스크립트.
# - TraCI 서버 모드(--remote-port)로 띄운다.
# - macOS EclipseSUMO.pkg는 proj.db가 중첩 프레임워크 안에 있어 PROJ_DATA 지정이 필요하다.
#   (지정하지 않으면 convertGeo가 실패해 위경도가 0 또는 오류가 된다)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCENARIO_DIR="${EVACS_SCENARIO_DIR:-$HERE/../../../EVACS-Test/scenario}"
PORT="${EVACS_TRACI_PORT:-8813}"
MAX_VEHICLES="${EVACS_MAX_VEHICLES:-10}"

if [[ -z "${PROJ_DATA:-}" || ! -f "${PROJ_DATA}/proj.db" ]]; then
  found="$(find /Library/Frameworks/EclipseSUMO.framework -name proj.db 2>/dev/null | head -1 || true)"
  [[ -z "$found" && -f /opt/homebrew/share/proj/proj.db ]] && found=/opt/homebrew/share/proj/proj.db
  if [[ -n "$found" ]]; then
    export PROJ_DATA="$(dirname "$found")"
    export PROJ_LIB="$PROJ_DATA"
    echo "[sumo] PROJ_DATA=$PROJ_DATA"
  else
    echo "[sumo] 경고: proj.db를 찾지 못했습니다. 위경도 변환이 실패할 수 있습니다." >&2
  fi
fi

exec sumo \
  -n "$SCENARIO_DIR/roads.net.xml" \
  -r "$SCENARIO_DIR/cars.rou.xml" \
  --remote-port "$PORT" \
  --max-num-vehicles "$MAX_VEHICLES" \
  --step-length 1 \
  --no-warnings true
