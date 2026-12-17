import { useCallback, useEffect, useRef } from "react";

interface Page<Row> {
  rows: Row[];
  next: string;
  human?: string;
}

interface Sweep<Row> {
  items: Map<string, Row>;
  visited: Set<string>;
  next: string;
  human?: string;
}

// Fetch at most one directory page per background tick. Walk fresh cursors
// to the depth already displayed, then replace that window together. A
// foreground read supersedes this sweep and never waits on a polling tick.
export function useDirectoryReader<Row>(
  fetchPage: (cursor: string) => Promise<Page<Row> | null>, key: (item: Row) => string,
) {
  const generation = useRef(0);
  const busy = useRef(false);
  const depth = useRef(1);
  const partial = useRef<Sweep<Row> | null>(null);

  useEffect(() => () => {
    generation.current++;
    busy.current = false;
    depth.current = 1;
    partial.current = null;
  }, [fetchPage]);

  return useCallback(async (cursor: string, background: boolean, target?: string | null) => {
    if (background && busy.current) return;
    const revision = ++generation.current;
    const sweep: Sweep<Row> = (background && partial.current) || {
      items: new Map(), visited: new Set(), next: cursor,
    };
    partial.current = null;
    busy.current = true;
    try {
      do {
        const position = sweep.next;
        const page = await fetchPage(position);
        if (!page || revision !== generation.current) return;
        if (sweep.human && page.human !== sweep.human) return;
        sweep.human = page.human;
        sweep.visited.add(position);
        for (const item of page.rows) sweep.items.set(key(item), item);
        sweep.next = page.next;
        if (sweep.next && sweep.visited.has(sweep.next)) return;
        if (background && sweep.next && sweep.visited.size < depth.current) {
          partial.current = sweep;
          return;
        }
      } while (!background && !cursor && sweep.next &&
        (sweep.visited.size < depth.current || (target && !sweep.items.has(target))));
      depth.current = cursor ? depth.current + 1 : sweep.visited.size;
      return { rows: Array.from(sweep.items.values()), next: sweep.next, human: sweep.human };
    } finally {
      if (generation.current === revision) busy.current = false;
    }
  }, [fetchPage, key]);
}
