import { expect, it } from "vitest";
import { RECONNECT_LIMIT, reconnectDelayMs, shouldReconnect } from "./reconnect";

it("waits longer after each unexpected disconnect and then stops", () => {
  expect(reconnectDelayMs(0, 0)).toBe(1000);
  expect(reconnectDelayMs(0, 1)).toBe(1200);
  expect(reconnectDelayMs(2, 0)).toBe(4000);
  expect(reconnectDelayMs(RECONNECT_LIMIT - 1, 0)).toBe(30_000);
  expect(reconnectDelayMs(RECONNECT_LIMIT, 0)).toBeNull();
  expect(shouldReconnect("bridge_disconnected", "reef-local", true)).toBe(true);
  expect(shouldReconnect("local_service_lost", "reef-local", true)).toBe(true);
  expect(shouldReconnect("bridge_disconnected", "reef-local", false)).toBe(false);
  expect(shouldReconnect(null, "reef-local", true)).toBe(false);
  expect(shouldReconnect("ssh_password_required", "remote", true)).toBe(false);
});
