// The unread count of the notification center: polled, and pushed live through the app-wide feed.
import { useEffect, useState } from "react";
import { api } from "./api";
import { withBase } from "./building";

const CHANGED = "inbox:changed";

/** Tell every counter to reload (after marking notifications read). */
export const inboxChanged = () => window.dispatchEvent(new Event(CHANGED));

export function useUnread(enabled = true): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const load = () =>
      api.notifications
        .unread()
        .then((r) => alive && setCount(r.unread))
        .catch(() => {});
    load();
    const timer = setInterval(load, 60_000);
    window.addEventListener(CHANGED, load);
    let source: EventSource | null = null;
    try {
      source = new EventSource(withBase("/api/events/stream"));
      source.addEventListener("notify", (ev) => {
        const item = JSON.parse((ev as MessageEvent).data) as { type: string };
        if (item.type === "inbox") load();
      });
    } catch {
      /* no EventSource: polling is enough */
    }
    return () => {
      alive = false;
      clearInterval(timer);
      window.removeEventListener(CHANGED, load);
      source?.close();
    };
  }, [enabled]);
  return count;
}
