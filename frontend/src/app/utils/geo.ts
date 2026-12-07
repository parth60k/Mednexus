/**
 * Deterministic Haversine straight-line distance in kilometres.
 * Returns null if coordinates are missing or invalid.
 * Does not invent road travel times.
 */

const EARTH_RADIUS_KM = 6371.0088;

export function isValidCoordinate(lat: number | null | undefined, lon: number | null | undefined): boolean {
  if (typeof lat !== "number" || typeof lon !== "number") return false;
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return false;
  return lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180;
}

export function haversineKm(
  lat1: number | null | undefined,
  lon1: number | null | undefined,
  lat2: number | null | undefined,
  lon2: number | null | undefined,
): number | null {
  if (!isValidCoordinate(lat1, lon1) || !isValidCoordinate(lat2, lon2)) {
    return null;
  }
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const phi1 = toRad(lat1 as number);
  const phi2 = toRad(lat2 as number);
  const dPhi = toRad((lat2 as number) - (lat1 as number));
  const dLambda = toRad((lon2 as number) - (lon1 as number));

  const a =
    Math.sin(dPhi / 2) ** 2 +
    Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLambda / 2) ** 2;
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
  return Math.round(EARTH_RADIUS_KM * c * 100) / 100;
}
