# EVACS SUMO Adapter

상세설계서 "SUMO adapter 상세 설계"(26~40p)의 스켈레톤 구현입니다.

```
외부 SUMO 시뮬레이터
   │ TraCI
┌──┴──────────────── python-adapter (SUMO Adapter) ────────────────┐
│ TraciGateway → StateCollector → TraciBridgeServer → ActionExecutor│
└──────────────────────────┬────────────────────────────────────────┘
                           │ WebSocket (SUMO_FRAME / VEHICLE_ACTION / ACTION_RESULT)
┌──────────────────────────┴──── client-adapter (Client Adapter) ───┐
│ TraciBridgeClient → VirtualVehicleManager → SumoLocationProvider  │
│                        ↓ 차량 1대 = ClientRuntime 1개 (SharedClient)│
│ ClientReactionCoordinator → DriverBehaviorModel → ActionDispatcher │
└──────────────────────────┬────────────────────────────────────────┘
                           │ WebSocket
                    EVACS Gateway 서버
```

`SharedClient`는 React Native 클라이언트와 동일한 코드인
[`@evacs/client-core`](https://github.com/INHA-CAPSTONE-EVACS/client-core)를
npm으로 설치해 사용합니다. 서버 입장에서 실제 앱인지 SUMO 가상 차량인지
구분할 필요가 없도록 하는 것이 목표입니다.

## 구성요소 ↔ 파일 매핑

| 상세설계서 구성요소 | 파일 |
| --- | --- |
| ClientReactionCoordinator | `client-adapter/src/ClientReactionCoordinator.ts` |
| DriverBehaviorModel | `client-adapter/src/DriverBehaviorModel.ts` |
| ActionDispatcher | `client-adapter/src/ActionDispatcher.ts` |
| TraciBridgeClient | `client-adapter/src/TraciBridgeClient.ts` |
| VirtualVehicleManager | `client-adapter/src/VirtualVehicleManager.ts` |
| SumoLocationProvider | `client-adapter/src/SumoLocationProvider.ts` |
| SharedClient | `@evacs/client-core`의 `ClientRuntime` (npm 의존성) |
| TraciBridgeServer | `python-adapter/traci_bridge_server.py` |
| StateCollector | `python-adapter/state_collector.py` |
| ActionExecutor | `python-adapter/action_executor.py` |
| TraciGateway | `python-adapter/traci_gateway.py` |
| (설계서 외) 경로 변경 HTTP API | `python-adapter/control_api.py` |

## 실행 (실제 SUMO 연동 테스트)

**상황은 `EVACS-SUMO-Continuous/app.py`가 만들고, 어댑터는 거기에 붙는다.**
SUMO도 app.py가 띄우므로 따로 실행하지 않는다.
EVACS 서버가 아직 없으므로 **가짜 Gateway**로 대신한다.

### 한 줄로 전부 띄우기 (권장)

```sh
cd evacs-sumo-adapter/client-adapter && npm install && npm run build   # 최초 1회
cd evacs-sumo-adapter && ./tools/run-all.sh
```

app.py → 가짜 Gateway → SUMO Adapter → Client Adapter를 올바른 순서로 띄우고,
**Ctrl+C 한 번으로 전부 내린다.** 로그는 `/tmp/evacs-{apppy,gateway,python,client}.log`.

순서와 생명주기를 묶는 이유는 아래 "함께 살고 함께 죽는다" 절 참고.
파이썬 venv 두 개(`EVACS-SUMO-Continuous/.venv`, `python-adapter/.venv`)는 미리 만들어 둬야 한다.

### 수동으로 띄우기

<details>
<summary>터미널 4개를 직접 쓰는 경우</summary>

#### 터미널 1 — 상황 생성 (app.py가 SUMO까지 띄움)

```sh
cd EVACS-Test/EVACS-SUMO-Continuous
source .venv/bin/activate
EVACS_NUM_CLIENTS=2 python app.py
```

`EVACS_NUM_CLIENTS=2`가 핵심이다. SUMO를 `--num-clients 2`로 띄우고 app.py가
`setOrder(1)`로 1번 클라이언트가 된다. 빼먹으면 app.py가 TraCI 포트를 독점해
어댑터가 `Connection refused`로 붙지 못한다.

주의: 이 모드에서 `traci.start()`는 **2번 클라이언트가 붙을 때까지 반환되지 않는다.**
즉 어댑터를 띄우기 전까지 app.py는 아무 로그도 찍지 않고 멈춰 있는 게 정상이다.
`[EVACS] TraCI 다중 클라이언트 모드...` 로그는 어댑터가 붙은 뒤에야 나온다.
(roads.net.xml이 23MB라 SUMO 네트워크 로딩에만 20~40초 걸린다)

지도 UI는 평소대로 http://127.0.0.1:8000 에서 보면 된다.
차량 수·생성 간격·속도·일시정지는 전부 여기서 조절한다.

| 환경변수 | 기본값 | 설명 |
| --- | --- | --- |
| `EVACS_NUM_CLIENTS` | `1` | 2로 두면 어댑터를 붙일 수 있다(1이면 기존 동작 그대로) |
| `EVACS_TRACI_PORT` | `8813` | TraCI 포트 |

#### 터미널 2 — 가짜 EVACS Gateway

```sh
cd evacs-sumo-adapter/client-adapter
npm install            # 최초 1회 (@evacs/client-core를 GitHub에서 받아온다)
npm run mock-gateway
```

실제 `evacs-ws-server`에 붙일 때는 이 터미널을 띄우지 않고
`./tools/run-no-gateway.sh`를 쓴다(가짜 Gateway만 빠진 `run-all.sh`).
가짜 Gateway도 실서버와 같은 Socket.IO 계약을 쓴다.

#### 터미널 3 — SUMO Adapter (Python)

```sh
cd evacs-sumo-adapter/python-adapter
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
EVACS_BRIDGE_PORT=8766 python main.py
```

#### 터미널 4 — Client Adapter (Node.js)

```sh
cd evacs-sumo-adapter/client-adapter
npm run build
EVACS_BRIDGE_URL=ws://127.0.0.1:8766 npm start
```

</details>

- 기본이 **attached 모드**다(`EVACS_STANDALONE=0`). 어댑터는 2번 TraCI 클라이언트로
  붙어 상태를 읽고 제어만 한다. 다중 클라이언트 모드에서는 모든 클라이언트가
  `simulationStep()`을 호출해야 SUMO가 한 스텝 나아가므로 어댑터도 step을 호출하지만,
  이는 동기화 장벽에 참여하는 것이지 시뮬레이션을 주도하는 게 아니다.
  진행 속도·일시정지·차량 투입은 전부 app.py가 쥔다.
- 브리지 기본 포트는 8765지만 이 맥에서는 다른 프로세스가 점유 중이라 8766을 쓴다.

| 환경변수 (SUMO Adapter) | 기본값 | 설명 |
| --- | --- | --- |
| `EVACS_TRACI_HOST` / `EVACS_TRACI_PORT` | `127.0.0.1` / `8813` | SUMO TraCI 서버 |
| `EVACS_TRACI_ORDER` | `2` | 다중 클라이언트 실행 순서(app.py가 1) |
| `EVACS_BRIDGE_HOST` / `EVACS_BRIDGE_PORT` | `127.0.0.1` / `8765` | 브리지 WebSocket 서버 |
| `EVACS_STANDALONE` | `0` | 1이면 app.py 없이 어댑터가 단독으로 SUMO를 돌린다 |
| `EVACS_COLLECT_INTERVAL` | `1.0` | standalone 모드에서만 쓰는 수집 주기(초) |

| 환경변수 (Client Adapter) | 기본값 | 설명 |
| --- | --- | --- |
| `EVACS_BRIDGE_URL` | `ws://127.0.0.1:8765` | Python Adapter |
| `EVACS_GATEWAY_URL` | `http://127.0.0.1:8080` | EVACS WS 서버(Socket.IO, 경로는 기본 `/socket.io`) |

### 함께 살고 함께 죽는다 (중요)

다중 클라이언트 TraCI에서는 **클라이언트 하나가 끊기면 SUMO가 통째로 종료된다.**
어댑터만 재시작할 수 없고, app.py도 같이 죽으면서 이런 에러를 낸다.

```
Error: tcpip::Socket::recvAndCheck @ recv: peer shutdown
traci.exceptions.FatalTraCIError: Connection closed by SUMO.
```

TraCI의 구조적 제약이라 app.py 쪽에서 복구할 방법이 없다. **전부 다시 시작해야 한다.**
`run-all.sh`가 이 묶음을 대신 관리한다(하나가 죽으면 나머지도 정리하고 종료).

같은 이유로 **TraCI 포트에 접속해 보는 방식으로 준비 상태를 확인하면 안 된다.**
`nc -z`나 `/dev/tcp` 접속이 2번 클라이언트로 집계되고, 끊는 순간 SUMO가 죽는다.
`run-all.sh`는 접속하지 않고 `lsof`로 LISTEN 상태만 본다.

### app.py 없이 단독으로 돌리기 (선택)

어댑터만 빠르게 확인하고 싶을 때 쓴다. SUMO를 직접 띄우고 어댑터가 유일한 클라이언트가 된다.

```sh
cd evacs-sumo-adapter/python-adapter
./tools/run-sumo.sh                                   # 터미널 A
EVACS_STANDALONE=1 EVACS_BRIDGE_PORT=8766 python main.py   # 터미널 B
```

`run-sumo.sh`는 macOS EclipseSUMO가 못 찾는 `proj.db` 경로(`PROJ_DATA`)를 자동으로
잡아준다. 직접 `sumo`를 치면 위경도 변환이 깨진다.

### 확인하기

```sh
# 현재 붙어 있는 가상 클라이언트 목록 (SUMO 차량 ID 그대로)
curl http://127.0.0.1:8080/vehicles

# 양보 알림 발송 (특정 차량: ?vehicleId=3)
curl http://127.0.0.1:8080/alert

# 양보 알림 해제 → RESUME
curl http://127.0.0.1:8080/clear
```

## 경로 변경 API (REROUTE)

관제 서버가 **주행 중인 차량의 남은 경로를 바꾸는** 입구다.
브리지 WebSocket과 같은 `ActionExecutor`로 들어가며, 입구만 HTTP로 열어둔 것이다.

```sh
curl -X POST http://127.0.0.1:8767/reroute \
  -H 'Content-Type: application/json' \
  -d '{
    "vehicleId": "EVACS_EMG_CALL_000",
    "routeVersion": 3,
    "waypoints": [
      { "latitude": 37.44859, "longitude": 126.64988 },
      { "latitude": 37.45093, "longitude": 126.65776 }
    ]
  }'
```

```json
{ "vehicleId": "EVACS_EMG_CALL_000", "action": "REROUTE", "success": true,
  "reason": null, "routeVersion": 3,
  "route": { "edgeCount": 27, "distanceM": 2123.0, "travelTimeS": 330.0,
             "viaEdgeIds": ["471689462#2"], "destinationEdgeId": "-1223158575#8",
             "maxSnapDistanceM": 15.3 } }
```

| 필드 | 설명 |
| --- | --- |
| `waypoints` | **마지막이 목적지, 앞은 경유지.** 출발점(현재 위치)은 넣지 않는다 |
| `routeVersion` | 서버가 매기는 단조증가 값. 이미 적용한 값 이하면 거절된다(선택) |
| `route.maxSnapDistanceM` | waypoint를 엣지에 붙이며 벌어진 최대 거리. 150m 초과면 요청 거절 |

- **출발점을 넣지 마라.** 서버가 계산한 시점의 위치를 맨 앞에 넣으면 왕복 지연 동안
  차가 그 엣지를 지나쳐 버려 "이미 통과한 엣지로 시작하는 경로"가 되고 적용이 깨진다.
  어댑터가 항상 **호출 시점의 현재 엣지**에서 이어붙인다.
- **엣지 ID가 아니라 좌표로 보낸다.** net을 재생성하면 엣지 ID가 바뀌므로
  서버 계약에 박으면 시나리오 교체마다 깨진다. 좌표→엣지 변환은 어댑터 안에서만 한다.
- 적용은 `setVia()` + `changeTarget()` 순서다. `setVia()`만 부르면 아무 일도 안 일어난다.
- 경유지가 많으면 라우팅 비용이 스텝을 민다. **꺾이는 지점만 추려 10개 이하**로 보낸다.
- 거절도 HTTP 200/409의 정상 응답이고 사유는 `reason`에 담긴다
  (`vehicle not in simulation`, `stale routeVersion (applied N)`,
  `waypoint[0] is 176m away from the network`, `waypoint is outside the network`,
  `route not applied (destination ... unreachable)`).

| 환경변수 | 기본값 | 설명 |
| --- | --- | --- |
| `EVACS_CONTROL_HOST` / `EVACS_CONTROL_PORT` | `127.0.0.1` / `8767` | 제어 API |
| `EVACS_MAX_SNAP_DISTANCE_M` | `150` | waypoint 스냅 허용 거리 |

실제 SUMO에 붙여 검증하려면(어댑터·브리지 없이 단독):

```sh
cd python-adapter && ./.venv/bin/python tools/test_reroute.py [시나리오 디렉터리]
```

기대되는 로그:

```
# 터미널 2 (Gateway)
[gateway] + EVACS_CAR_000000 (총 56대)
[loc] EVACS_CAR_000000 #16 37.46408,126.64403 12.5m/s
[gateway] YIELD_ALERT_ISSUED alert-1 → 1대
[ack] EVACS_CAR_000000 alert-1 v1

# 터미널 3 (Python Adapter)
[action] EVACS_CAR_000000 CHANGE_LANE @129.5 → ok
[action] EVACS_CAR_000000 RESUME @137.5 → ok
```

`[ack]`가 찍히면 SharedClient가 알림을 받아 ACK까지 보낸 것이고,
`[action] ... → ok`가 찍히면 결정된 행동이 TraCI로 SUMO에 실제 적용된 것이다.
알림 직후가 아니라 **1.5초 뒤**(`executeAt`)에 찍히는 게 정상이다 — 운전자 반응 지연.

`curl .../vehicles`로 센 가상 클라이언트 수는 app.py의 `on_road`(지도 UI 차량 수)와
같아야 한다. 어댑터를 시뮬레이션 도중에 붙여도 현재 주행 중인 차량 전부를 잡는다.

## 단위/통합 스모크 테스트 (SUMO 없이)

```sh
cd client-adapter && npm test
```

SUMO와 EVACS 서버를 가짜 WebSocket 서버로 대체해
`프레임 수신 → 가상 클라이언트 생성 → 위치 전송 → 양보 알림 ACK →
행동 결정 → 반응 지연 후 제어 명령 전달 → 차량 종료` 전 구간을 검증합니다.

## 설계 메모

- **상황의 주인은 app.py다.** 차량 투입 정책, 진행 속도, 일시정지, 지도 UI는 모두
  `EVACS-SUMO-Continuous`가 쥐고 있고 어댑터는 거기에 붙기만 한다. 어댑터가
  `simulationStep()`을 호출하는 건 다중 클라이언트 동기화 장벽 때문이지
  시뮬레이션을 주도하기 때문이 아니다.
- **TraCI 호출은 전용 단일 스레드에서 직렬 실행된다.** TraCI는 스레드 안전하지 않고,
  다중 클라이언트 모드의 `simulationStep()`은 다른 클라이언트를 기다리며 블로킹된다.
  이 스레드가 없으면 app.py를 일시정지하는 순간 어댑터의 asyncio 루프가 통째로 멈춰
  WebSocket 응답이 끊긴다. (일시정지/재개 중에도 브리지가 살아있는지 확인했다)
- **차량 생성은 `departedVehicleIds`가 아니라 "관리 목록에 없는 차량"으로 판단한다.**
  departed 목록만 보면 어댑터가 도중에 붙거나 재연결했을 때 이미 출발한 차량을
  영영 잡지 못한다.

## 아직 확정되지 않은 부분 (TODO)

- **양보 알림 ACK 수신부.** `client-adapter/src/EvacsWsTransport.ts`는
  `evacs-ws-server`(NestJS + Socket.IO) 계약으로 구현되어 있습니다
  (핸드셰이크 query → `connection.ready`, `location.update` + ACK 콜백,
  `yield.alert` 수신). 다만 서버에 `YIELD_ALERT_ACKNOWLEDGED` 수신부가 아직 없어
  ACK은 `yield.alert.ack`로 발사 후 성공 처리합니다. `YIELD_ALERT_CLEARED`
  (`yield.alert.cleared`)도 서버 미구현이라 리스너만 걸려 있습니다.
- **긴급차량 판별.** 현재는 SUMO vType ID가 `emergency`로 시작하는지로 판단합니다
  (`python-adapter/state_collector.py`). app.py는 아직 긴급차량을 투입하지 않으므로
  양보 시나리오를 제대로 보려면 app.py에 긴급차량 투입 기능이 필요합니다.
- **DriverBehaviorModel 정교화.** 현재는 "우측 차선 있으면 차선 변경, 없으면 감속,
  알림 해제 시 복귀" 수준의 규칙입니다. 반응 지연 1.5초, 양보 속도 2.0m/s 고정값.
