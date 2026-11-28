import type { EmergencyRouteUpdated } from '@evacs/client-core';
import type { GeoPoint, VehicleAction, VehicleState } from './contracts.js';

/** 서버 `emergency.route.updated`의 details 중 REROUTE에 쓰는 부분. client-core에는 unknown으로 열려 있다. */
interface RouteDetails {
  destination: GeoPoint;
  waypoints: GeoPoint[];
  roadSegments?: string[];
}

/**
 * 긴급차량 경로 갱신 이벤트를 REROUTE 행동으로 변환한다. 불량 페이로드면 undefined.
 * 운전자의 판단이 아니라 관제 지시이므로 반응 지연 없이 현재 시뮬레이션 시각에 실행한다.
 */
export function toRerouteAction(route: EmergencyRouteUpdated, state: VehicleState): VehicleAction | undefined {
  const { routeVersion, details } = route;
  if (!Number.isFinite(routeVersion) || !isRouteDetails(details)) return undefined;
  const segments = Array.isArray(details.roadSegments)
    && details.roadSegments.length > 0
    && details.roadSegments.every((segment) => typeof segment === 'string' && segment.trim().length > 0)
    ? details.roadSegments
    : undefined;
  return {
    vehicleId: state.vehicleId,
    action: 'REROUTE',
    // 서버는 경유지와 목적지를 나눠 보내고, python-adapter는 마지막 원소를 목적지로 본다.
    waypoints: [...details.waypoints, details.destination],
    ...(segments ? { roadSegments: segments } : {}),
    routeVersion,
    executeAt: state.simulationTime,
  };
}

function isRouteDetails(value: unknown): value is RouteDetails {
  if (typeof value !== 'object' || value === null) return false;
  const { destination, waypoints } = value as Record<string, unknown>;
  return isGeoPoint(destination) && Array.isArray(waypoints) && waypoints.every(isGeoPoint);
}

function isGeoPoint(value: unknown): value is GeoPoint {
  if (typeof value !== 'object' || value === null) return false;
  const { latitude, longitude } = value as Record<string, unknown>;
  return Number.isFinite(latitude) && Number.isFinite(longitude);
}
