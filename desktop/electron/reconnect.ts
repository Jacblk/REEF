/** Bounded reconnect after an unexpected bridge loss. Mutations are not replayed. */

export const RECONNECT_LIMIT = 8;
const CAP_MS = 30_000;

export function reconnectDelayMs(attempt: number, random = 0): number | null {
  if (!Number.isInteger(attempt) || attempt < 0 || attempt >= RECONNECT_LIMIT) return null;
  const unit = Math.min(1, Math.max(0, random));
  const base = Math.min(CAP_MS, 1_000 * 2 ** attempt);
  return Math.round(base * (1 + 0.2 * unit));
}

export function shouldReconnect(detail: string | null, profileId: string | null, cycleActive: boolean): boolean {
  return cycleActive && Boolean(profileId) && (detail === "bridge_disconnected" || detail === "local_service_lost");
}
