import { withBase } from "./building";
// Browser notifications for approvals, questions and finished runs (all rooms, while the app is open).
import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useI18n } from "./i18n";

export type NotifyPrefs = { enabled: boolean; approvals: boolean; questions: boolean; finished: boolean };

type FeedItem = {
  type: "approval_required" | "question_asked" | "run_finished";
  run_id: string;
  room_id: string;
  room_name: string;
  conversation_id: string;
  agent_name: string | null;
  tool?: string;
  question?: string;
  status?: string;
  answer?: string;
  error?: string | null;
};

const KEY = "agent-studio.notifications";
const DEFAULTS: NotifyPrefs = { enabled: false, approvals: true, questions: true, finished: true };
const CHANGED = "notifications:changed";

export const notificationsSupported = () => typeof window !== "undefined" && "Notification" in window;

export function loadPrefs(): NotifyPrefs {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || "{}") };
  } catch {
    return DEFAULTS;
  }
}

export function savePrefs(prefs: NotifyPrefs) {
  try {
    localStorage.setItem(KEY, JSON.stringify(prefs));
  } catch {
    /* private mode: prefs live for this page only */
  }
  window.dispatchEvent(new Event(CHANGED));
}

/** Listens to the app-wide event feed and shows notifications; mount once inside the router. */
export function useBrowserNotifications() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const [prefs, setPrefs] = useState(loadPrefs);
  // Read through a ref: route changes must not reconnect the feed (events could slip through meanwhile).
  const path = useRef(location.pathname);
  path.current = location.pathname;

  useEffect(() => {
    const onChange = () => setPrefs(loadPrefs());
    window.addEventListener(CHANGED, onChange);
    return () => window.removeEventListener(CHANGED, onChange);
  }, []);

  useEffect(() => {
    if (!prefs.enabled || !notificationsSupported() || Notification.permission !== "granted") return;
    const source = new EventSource(withBase("/api/events/stream"));
    source.addEventListener("notify", (ev) => {
      const item = JSON.parse((ev as MessageEvent).data) as FeedItem;
      const wanted =
        (item.type === "approval_required" && prefs.approvals) ||
        (item.type === "question_asked" && prefs.questions) ||
        (item.type === "run_finished" && prefs.finished);
      if (!wanted) return;
      // Already looking at that conversation: nothing to announce.
      const here = path.current.endsWith(`/c/${item.conversation_id}`);
      if (here && document.visibilityState === "visible" && document.hasFocus()) return;
      const agent = item.agent_name ?? "";
      let title: string;
      let body: string;
      if (item.type === "approval_required") {
        title = t("notify.approval", { room: item.room_name });
        body = t("notify.approvalBody", { agent, tool: item.tool ?? "" });
      } else if (item.type === "question_asked") {
        title = t("notify.question", { room: item.room_name, agent });
        body = item.question ?? "";
      } else {
        const ok = item.status === "completed";
        title = t(ok ? "notify.finished" : "notify.failed", { room: item.room_name });
        body = ok ? (item.answer ?? "") : (item.error ?? item.status ?? "");
      }
      const n = new Notification(title, { body: body.slice(0, 240), tag: `${item.run_id}:${item.type}`, icon: "/favicon.svg" });
      n.onclick = () => {
        window.focus();
        navigate(`/rooms/${item.room_id}/c/${item.conversation_id}`);
        n.close();
      };
    });
    return () => source.close();
  }, [prefs, navigate, t]);
}

export function NotificationsListener() {
  useBrowserNotifications();
  return null;
}
