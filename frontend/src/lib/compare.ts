// The comparison tray: runs you marked "add to comparison" (kept in this browser).
import { useEffect, useState } from "react";

const KEY = "agent-studio.compare";
const CHANGED = "compare:changed";
export const MAX_COMPARE = 6;

function read(): string[] {
  try {
    const ids = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(ids) ? ids.filter((x) => typeof x === "string").slice(0, MAX_COMPARE) : [];
  } catch {
    return [];
  }
}

function write(ids: string[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(ids.slice(0, MAX_COMPARE)));
  } catch {
    /* private mode */
  }
  window.dispatchEvent(new Event(CHANGED));
}

export function useCompareTray() {
  const [ids, setIds] = useState(read);
  useEffect(() => {
    const sync = () => setIds(read());
    window.addEventListener(CHANGED, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(CHANGED, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);
  return {
    ids,
    has: (id: string) => ids.includes(id),
    add: (...more: string[]) => write([...ids, ...more.filter((x) => !ids.includes(x))]),
    remove: (id: string) => write(ids.filter((x) => x !== id)),
    toggle: (id: string) => write(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]),
    clear: () => write([]),
    full: ids.length >= MAX_COMPARE,
  };
}
