import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Clock,
  Loader2,
  MessageSquare,
  Wallet,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { formatCost } from "../components/ui";
import { api, type Dashboard, type PendingItem } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";

/** Home page of a building: what runs, waits, is late or broke – everything in one place, refreshed. */
export default function DashboardPage() {
  const { t } = useI18n();
  const { user } = useAuth();
  const [data, setData] = useState<Dashboard | null>(null);
  const [pending, setPending] = useState<{ items: PendingItem[]; reviews: unknown[] }>({ items: [], reviews: [] });
  const load = useCallback(() => {
    api.dashboard().then(setData).catch(() => {});
    api
      .pending()
      .then(setPending)
      .catch(() => {});
  }, []);
  useEffect(() => {
    load();
    const timer = setInterval(load, 10000);
    return () => clearInterval(timer);
  }, [load]);
  if (!data) return null;
  const when = (iso: string) => new Date(iso).toLocaleString();
  const limit = data.spend.month_limit_usd;
  return (
    <div className="page wide-page">
      <div className="page-header">
        <div>
          <h1>{t("dash.hello", { name: user.display_name || user.username })}</h1>
          <p className="subtitle">{user.building?.name}</p>
        </div>
      </div>
      <div className="dash-tiles">
        <Tile icon={<Loader2 size={18} />} label={t("dash.running")} value={data.running.length} to="/rooms" />
        <Tile
          icon={<Zap size={18} />}
          label={t("dash.waiting")}
          value={pending.items.length + pending.reviews.length}
          to="/quick"
          warn={pending.items.length + pending.reviews.length > 0}
        />
        <Tile
          icon={<CalendarClock size={18} />}
          label={t("dash.overdue")}
          value={data.overdue.length}
          to="/tasks"
          warn={data.overdue.length > 0}
        />
        <Tile
          icon={<Wallet size={18} />}
          label={data.spend.scope === "app" ? t("dash.spendApp") : t("dash.spendMe")}
          value={formatCost(data.spend.month_usd)}
          hint={`${t("dash.today")} ${formatCost(data.spend.today_usd)}${limit != null ? ` · ${t("dash.limit")} ${formatCost(limit)}` : ""}`}
          meter={limit ? Math.min(1, data.spend.month_usd / limit) : undefined}
          to="/settings"
        />
      </div>
      <div className="dash-grid">
        <Panel title={t("dash.runningNow")} icon={<Loader2 size={16} />} empty={t("dash.nothingRuns")}>
          {data.running.map((r) => (
            <Link key={r.id} className="dash-row" to={`/rooms/${r.room_id}/c/${r.conversation_id}`}>
              <span className="dash-title">{r.conversation_title || "…"}</span>
              <span className="muted small-text">
                {r.room_name} · {when(r.started_at)}
                {r.waiting ? ` · ${t("dash.needsYou")}` : ""}
              </span>
            </Link>
          ))}
        </Panel>
        <Panel title={t("dash.tasksLate")} icon={<CalendarClock size={16} />} empty={t("dash.noLate")}>
          {[...data.overdue.map((x) => ({ ...x, late: true })), ...data.due_soon.map((x) => ({ ...x, late: false }))].map(
            (task) => (
              <Link key={task.id} className="dash-row" to={`/tasks?task=${task.id}`}>
                <span className="dash-title">{task.title}</span>
                <span className={`small-text ${task.late ? "error-text" : "muted"}`}>
                  {task.room_name} · {task.due_date ? new Date(task.due_date).toLocaleDateString() : ""}
                </span>
              </Link>
            ),
          )}
        </Panel>
        <Panel title={t("dash.toReview")} icon={<CheckCircle2 size={16} />} empty={t("dash.noReview")}>
          {data.review.map((task) => (
            <Link key={task.id} className="dash-row" to={`/tasks?task=${task.id}`}>
              <span className="dash-title">{task.title}</span>
              <span className="muted small-text">{task.room_name}</span>
            </Link>
          ))}
        </Panel>
        <Panel title={t("dash.failed")} icon={<AlertTriangle size={16} />} empty={t("dash.noFailed")}>
          {data.failed.map((r) => (
            <Link key={r.id} className="dash-row" to={`/rooms/${r.room_id}/c/${r.conversation_id}`}>
              <span className="dash-title">{r.conversation_title || "…"}</span>
              <span className="error-text small-text">
                {r.room_name} · {t(`run.status.${r.status}` as I18nKey)}
                {r.error ? ` – ${r.error.slice(0, 120)}` : ""}
              </span>
            </Link>
          ))}
        </Panel>
        <Panel title={t("dash.recent")} icon={<MessageSquare size={16} />} empty={t("dash.noRecent")}>
          {data.recent.map((c) => (
            <Link key={c.id} className="dash-row" to={`/rooms/${c.room_id}/c/${c.id}`}>
              <span className="dash-title">{c.title || "…"}</span>
              <span className="muted small-text">
                <Clock size={11} /> {c.room_name} · {when(c.updated_at)}
              </span>
            </Link>
          ))}
        </Panel>
      </div>
    </div>
  );
}

function Tile({
  icon,
  label,
  value,
  hint,
  to,
  warn,
  meter,
}: {
  icon: ReactNode;
  label: string;
  value: ReactNode;
  hint?: string;
  to: string;
  warn?: boolean;
  meter?: number;
}) {
  return (
    <Link to={to} className={`card dash-tile${warn ? " warn" : ""}`}>
      <div className="row muted small-text">
        {icon} {label}
      </div>
      <div className="dash-value">{value}</div>
      {meter !== undefined && (
        <div className="dash-meter">
          <div style={{ width: `${Math.round(meter * 100)}%` }} className={meter > 0.8 ? "high" : ""} />
        </div>
      )}
      {hint && <div className="muted small-text">{hint}</div>}
    </Link>
  );
}

function Panel({ title, icon, empty, children }: { title: string; icon: ReactNode; empty: string; children: ReactNode[] }) {
  return (
    <div className="card dash-panel">
      <h3 className="row">
        {icon} {title}
      </h3>
      {children.length ? children : <div className="muted small-text">{empty}</div>}
    </div>
  );
}
