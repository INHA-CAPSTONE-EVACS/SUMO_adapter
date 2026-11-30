/**
 * Client Adapter ↔ SUMO(Python) Adapter 사이의 공유 계약.
 * 상세설계서 "SUMO adapter 상세 설계" 26~40p 기준.
 */

export type Unsubscribe = () => void;

/** SUMO 차량 유형. */
export type VehicleType = 'NORMAL' | 'EMERGENCY';

/** StateCollector가 수집하는 차량 1대의 원시 상태. */
export interface VehicleSnapshot {
  vehicleId: string;
  vehicleType: VehicleType;
  latitude: number;
  longitude: number;
  speedMps: number;
  headingDegrees: number;
  /** 진행방향 기준 가장 오른쪽 차선이 0. */
  laneIndex: number;
  /** 현재 도로(엣지)의 편도 전체 차선 수. */
  laneCount: number;
  /**
   * 현재 엣지 ID. 긴급차량이 같은 도로의 어느 차로로 오는지 판별하는 데만 쓴다.
   * 서버 계약(`VehicleLocation`)에는 넣지 않는다 — 실제 앱이 알 수 없는 값이다.
   */
  edgeId: string;
}

/** StateCollector.collect()가 구성하는 시뮬레이션 1스텝 프레임. */
export interface SumoFrame {
  simulationTime: number;
  vehicles: VehicleSnapshot[];
  departedVehicleIds: string[];
  arrivedVehicleIds: string[];
}

/** VirtualVehicleManager가 보관하는 차량별 최신 상태. */
export interface VehicleState extends VehicleSnapshot {
  simulationTime: number;
}

/** DriverBehaviorModel이 결정할 수 있는 행동. REROUTE는 서버/관제가 직접 지시한다. */
export type VehicleActionType = 'SLOW_DOWN' | 'CHANGE_LANE' | 'RESUME' | 'NO_ACTION' | 'REROUTE';

/** 위경도 한 점. */
export interface GeoPoint {
  latitude: number;
  longitude: number;
}

/** 어떤 차량이 어떤 행동을 언제 수행할지 정의한다. */
export interface VehicleAction {
  vehicleId: string;
  action: VehicleActionType;
  /** 실행 예정 시뮬레이션 시각(초). 운전자 반응 지연을 표현한다. */
  executeAt: number;
  /** SLOW_DOWN 목표 속도(m/s). */
  targetSpeedMps?: number;
  /** CHANGE_LANE 목표 차선. */
  targetLaneIndex?: number;
  /** 행동을 유발한 양보 알림 식별자. */
  alertId?: string;
  /** REROUTE 전용. 마지막이 목적지, 앞은 경유지. 출발점(현재 위치)은 넣지 않는다. */
  waypoints?: GeoPoint[];
  /** REROUTE 전용(선택). 서버가 계산한 SUMO 엣지 ID 시퀀스. 있으면 좌표 역추정 없이 setRoute로 직접 적용한다. */
  roadSegments?: string[];
  /** REROUTE 전용. 서버가 매기는 단조증가 값. 이미 적용한 값 이하면 무시된다. */
  routeVersion?: number;
}

/** REROUTE 적용 후의 경로 요약. */
export interface RouteInfo {
  /** 남은 경로의 엣지 수(이미 지나온 구간 제외). */
  edgeCount: number;
  distanceM: number;
  travelTimeS: number;
  viaEdgeIds: string[];
  destinationEdgeId: string;
  /** waypoint를 엣지에 붙이면서 벌어진 최대 거리(m). */
  maxSnapDistanceM: number;
  /** 적용 방식: roadSegments setRoute 직결 또는 waypoints 폴백. */
  routeMode?: 'direct_segments' | 'waypoints_fallback';
}

/** ActionExecutor 실행 결과. */
export interface ActionResult {
  vehicleId: string;
  action: VehicleActionType;
  success: boolean;
  reason?: string;
  routeVersion?: number;
  route?: RouteInfo;
}

/** 브리지 WebSocket 메시지 봉투. */
export type BridgeMessage =
  | { type: 'SUMO_FRAME'; payload: SumoFrame }
  | { type: 'VEHICLE_ACTION'; payload: VehicleAction }
  | { type: 'ACTION_RESULT'; payload: ActionResult };
