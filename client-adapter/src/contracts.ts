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

/** DriverBehaviorModel이 결정할 수 있는 행동. */
export type VehicleActionType = 'SLOW_DOWN' | 'CHANGE_LANE' | 'RESUME' | 'NO_ACTION';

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
}

/** ActionExecutor 실행 결과. */
export interface ActionResult {
  vehicleId: string;
  action: VehicleActionType;
  success: boolean;
  reason?: string;
}

/** 브리지 WebSocket 메시지 봉투. */
export type BridgeMessage =
  | { type: 'SUMO_FRAME'; payload: SumoFrame }
  | { type: 'VEHICLE_ACTION'; payload: VehicleAction }
  | { type: 'ACTION_RESULT'; payload: ActionResult };
