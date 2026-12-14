import type { ReefDesktopAPI } from "../../electron/preload";
import { createBrowserClient, DemoCoreBackend } from "./demoBackend";

declare global {
  interface Window {
    reef?: ReefDesktopAPI;
  }
}

let cachedFallback: ReefDesktopAPI | null = null;
let sharedDemoBackend: DemoCoreBackend | null = null;

export function getDemoBackend(): DemoCoreBackend {
  if (!sharedDemoBackend) {
    sharedDemoBackend = new DemoCoreBackend();
  }
  return sharedDemoBackend;
}

/**
 * Returns the Electron preload API when running inside Electron, or the
 * in-memory interactive preview client when running in a browser or test runner.
 */
export function getReefClient(): ReefDesktopAPI {
  if (typeof window !== "undefined" && window.reef) {
    return window.reef;
  }
  if (!cachedFallback) {
    cachedFallback = createBrowserClient(getDemoBackend());
  }
  return cachedFallback;
}
