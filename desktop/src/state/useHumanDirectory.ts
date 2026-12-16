import { useCallback, useEffect, useRef, useState } from "react";
import { useApp } from "./AppContext";
import { translateReason } from "../i18n/translations";
import type { Human } from "../types/reef";

type Page = { humans: Human[]; next_cursor?: string };

// Core paginates the caller's own projection. Apply a complete generation
// atomically so a stale people list cannot overwrite a newer admin action.
export function useHumanDirectory(enabled: boolean, initial?: Human) {
  const { request, lang, pushToast } = useApp();
  const [humans, setHumans] = useState<Human[]>(initial ? [initial] : []);
  const generation = useRef(0);
  const refresh = useCallback(async () => {
    const token = ++generation.current;
    const people: Human[] = [];
    const seen = new Set<string>();
    let restarted = false;
    let cursor = "";
    do {
      const reply = await request<Page>("humans", cursor ? { cursor } : {});
      if (generation.current !== token) return;
      if (reply.reason === "snapshot_changed" && !restarted) {
        restarted = true;
        people.length = 0;
        seen.clear();
        cursor = "";
      } else if (reply.status !== "known" || !reply.result?.humans) {
        pushToast("warning", translateReason(reply.reason, lang));
        return;
      } else {
        people.push(...reply.result.humans);
        cursor = reply.result.next_cursor || "";
        if (!cursor) break;
        if (seen.has(cursor)) {
          pushToast("warning", translateReason("snapshot_changed", lang));
          return;
        }
        seen.add(cursor);
      }
    } while (generation.current === token);
    setHumans(people);
  }, [request, lang, pushToast]);
  useEffect(() => {
    if (enabled) void refresh();
    return () => { ++generation.current; };
  }, [enabled, refresh]);
  return { humans, refresh };
}
