import { AlertTriangle, BarChart3, TrendingDown } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { formatCost, useToast } from "../components/ui";
import { api, type EvalTrend, type Floor, type Room, type StatsData } from "../lib/api";
import { useI18n } from "../lib/i18n";

const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 100)} %`);
const num = (v: number | null | undefined, digits = 1) => (v == null ? "—" : v.toFixed(digits));

function duration(seconds: number | null): string {
  if (seconds == null) return "—";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

/** Success, ratings, cost and time per room and agent, tool errors, test trends and floor budgets. */
export default function StatsPage() {
  const { t } = useI18n();
  const toast = useToast();
  const [days, setDays] = useState(30);
  const [roomId, setRoomId] = useState("");
  const [floorId, setFloorId] = useState("");
  const [rooms, setRooms] = useState<Room[]>([]);
  const [floors, setFloors] = useState<Floor[]>([]);
  const [data, setData] = useState<StatsData | null>(null);
  useEffect(() => {
    api.rooms.list().then(setRooms).catch(() => {});
    api.floors.list().then(setFloors).catch(() => {});
  }, []);
  useEffect(() => {
    api
      .stats({ days, room_id: roomId, floor_id: floorId })
      .then(setData)
      .catch(toast.error);
  }, [days, roomId, floorId, toast.error]);
  const roomName = useMemo(() => new Map(rooms.map((r) => [r.id, r.name])), [rooms]);

  return (
    <div className="page wide-page">
      <div className="page-header">
        <div>
          <h1 className="row">
            <BarChart3 size={22} /> {t("stats.title")}
          </h1>
          <p className="subtitle">{t("stats.subtitle")}</p>
        </div>
      </div>
      <div className="card row wrap stats-filters">
        <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[7, 30, 90, 365].map((d) => (
            <option key={d} value={d}>
              {t("stats.lastDays", { days: d })}
            </option>
          ))}
        </select>
        <select
          value={floorId}
          onChange={(e) => {
            setFloorId(e.target.value);
            setRoomId("");
          }}
        >
          <option value="">{t("stats.allFloors")}</option>
          {floors.map((f) => (
            <option key={f.id} value={f.id}>
              {f.name}
            </option>
          ))}
          <option value="none">{t("floors.none")}</option>
        </select>
        <select value={roomId} onChange={(e) => setRoomId(e.target.value)}>
          <option value="">{t("activity.allRooms")}</option>
          {rooms
            .filter((r) => !floorId || (r.floor_id ?? "none") === floorId)
            .map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
        </select>
      </div>

      {data && (
        <div className="stack">
          <div className="dash-tiles" style={{ marginBottom: 0 }}>
            <StatTile label={t("stats.runs")} value={String(data.totals.runs)} />
            <StatTile label={t("stats.success")} value={pct(data.totals.success_rate)} />
            <StatTile label={t("stats.cost")} value={formatCost(data.totals.cost_usd)} />
            <StatTile
              label={t("stats.toolErrors")}
              value={pct(data.totals.tool_calls ? data.totals.tool_errors / data.totals.tool_calls : null)}
              hint={t("stats.ofCalls", { errors: data.totals.tool_errors, calls: data.totals.tool_calls })}
            />
            <StatTile label={t("stats.tasksDone")} value={String(data.totals.tasks_done)} />
          </div>

          <div className="dash-grid stats-grid">
            <div className="card">
              <h3 className="chart-title">{t("stats.dailyRuns")}</h3>
              <DailyBars
                values={data.daily.map((d) => ({
                  date: d.date,
                  value: d.runs,
                  label: `${new Date(d.date).toLocaleDateString()}: ${t("stats.runsTip", { runs: d.runs, failed: d.failed })}`,
                }))}
              />
            </div>
            <div className="card">
              <h3 className="chart-title">{t("stats.dailyCost")}</h3>
              <DailyBars
                values={data.daily.map((d) => ({
                  date: d.date,
                  value: d.cost_usd,
                  label: `${new Date(d.date).toLocaleDateString()}: ${formatCost(d.cost_usd)}`,
                }))}
              />
            </div>
          </div>

          <div className="card">
            <h3>{t("stats.rooms")}</h3>
            <div className="table-wrap">
              <table className="stats-table">
                <thead>
                  <tr>
                    <th>{t("stats.room")}</th>
                    <th>{t("stats.runs")}</th>
                    <th>{t("stats.success")}</th>
                    <th>{t("stats.rating")}</th>
                    <th>{t("stats.avgTime")}</th>
                    <th>{t("stats.cost")}</th>
                    <th>{t("stats.perRun")}</th>
                    <th>{t("stats.toolErrors")}</th>
                    <th>{t("stats.tasksDone")}</th>
                    <th>{t("stats.perTask")}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rooms.map((r) => (
                    <tr key={r.room_id}>
                      <td>
                        <Link to={`/rooms/${r.room_id}`}>{r.name}</Link>
                      </td>
                      <td>{r.runs}</td>
                      <td>
                        <Meter value={r.success_rate} />
                      </td>
                      <td>{r.rating_avg == null ? "—" : `${num(r.rating_avg)} / 5 (${r.ratings})`}</td>
                      <td>{duration(r.avg_duration_s)}</td>
                      <td>{formatCost(r.cost_usd)}</td>
                      <td>{r.avg_cost_usd == null ? "—" : formatCost(r.avg_cost_usd)}</td>
                      <td title={t("stats.ofCalls", { errors: r.tool_errors, calls: r.tool_calls })}>
                        {pct(r.tool_error_rate)}
                      </td>
                      <td>{r.tasks_done}</td>
                      <td>
                        {r.avg_task_hours == null
                          ? "—"
                          : `${duration(r.avg_task_hours * 3600)} · ${formatCost(r.avg_task_cost_usd ?? 0)}`}
                      </td>
                    </tr>
                  ))}
                  {data.rooms.length === 0 && (
                    <tr>
                      <td colSpan={10} className="muted">
                        {t("stats.none")}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="dash-grid stats-grid">
            <div className="card">
              <h3>{t("stats.agents")}</h3>
              <div className="table-wrap">
                <table className="stats-table">
                  <thead>
                    <tr>
                      <th>{t("stats.agent")}</th>
                      <th>{t("stats.runs")}</th>
                      <th>{t("stats.success")}</th>
                      <th>{t("stats.cost")}</th>
                      <th>{t("stats.toolErrors")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.agents.map((a) => (
                      <tr key={a.agent_id ?? a.name}>
                        <td>
                          {a.room_id ? <Link to={`/rooms/${a.room_id}/team`}>{a.name}</Link> : a.name}
                          <div className="muted small-text">{a.room_name}</div>
                        </td>
                        <td>{a.runs}</td>
                        <td>
                          <Meter value={a.success_rate} />
                        </td>
                        <td>{formatCost(a.cost_usd)}</td>
                        <td title={t("stats.ofCalls", { errors: a.tool_errors, calls: a.tool_calls })}>
                          {pct(a.tool_error_rate)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="card">
              <h3>{t("stats.tools")}</h3>
              <div className="table-wrap">
                <table className="stats-table">
                  <thead>
                    <tr>
                      <th>{t("stats.tool")}</th>
                      <th>{t("stats.calls")}</th>
                      <th>{t("stats.errors")}</th>
                      <th>{t("stats.errorRate")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.tools.map((x) => (
                      <tr key={x.tool}>
                        <td>
                          <code>{x.tool}</code>
                        </td>
                        <td>{x.calls}</td>
                        <td>{x.errors}</td>
                        <td>{pct(x.error_rate)}</td>
                      </tr>
                    ))}
                    {data.tools.length === 0 && (
                      <tr>
                        <td colSpan={4} className="muted">
                          {t("stats.none")}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          <div className="dash-grid stats-grid">
            <div className="card">
              <h3>{t("stats.evals")}</h3>
              <p className="field-hint">{t("stats.evalsHint")}</p>
              {data.evals.length === 0 && <div className="muted small-text">{t("stats.noEvals")}</div>}
              <div className="stack">
                {data.evals.map((e) => (
                  <EvalRow key={e.set_id} trend={e} roomName={roomName.get(e.room_id) ?? ""} />
                ))}
              </div>
            </div>
            <div className="card">
              <h3>{t("stats.floorBudgets")}</h3>
              <p className="field-hint">{t("stats.floorBudgetsHint")}</p>
              {data.floors.length === 0 && <div className="muted small-text">{t("stats.noFloors")}</div>}
              <div className="stack">
                {data.floors.map((f) => {
                  const share = f.share ?? 0;
                  const level = share >= 1 ? "critical" : share >= 0.8 ? "warning" : "";
                  return (
                    <div key={f.floor_id} className="stack" style={{ gap: 4 }}>
                      <div className="row">
                        <strong>{f.name}</strong>
                        <div className="spacer" />
                        <span className="small-text">
                          {formatCost(f.spent_month_usd)}
                          {f.budget_usd != null ? ` / ${formatCost(f.budget_usd)}` : ` · ${t("stats.noBudget")}`}
                        </span>
                      </div>
                      {f.budget_usd != null && (
                        <>
                          <div className="dash-meter" title={pct(f.share)}>
                            <div
                              className={level === "critical" ? "high" : level === "warning" ? "warn" : ""}
                              style={{ width: `${Math.min(100, share * 100)}%` }}
                            />
                          </div>
                          {level && (
                            <span className={`small-text row ${level === "critical" ? "error-text" : "warn-text"}`}>
                              <AlertTriangle size={12} />{" "}
                              {level === "critical" ? t("stats.budgetSpent") : t("stats.budgetNear")}
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function StatTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card dash-tile">
      <div className="muted small-text">{label}</div>
      <div className="dash-value">{value}</div>
      {hint && <div className="muted small-text">{hint}</div>}
    </div>
  );
}

function Meter({ value }: { value: number | null }) {
  if (value == null) return <span className="muted">—</span>;
  return (
    <span className="row stats-meter" style={{ gap: 6 }}>
      <span className="dash-meter" style={{ width: 60 }}>
        <div style={{ width: `${value * 100}%` }} />
      </span>
      {pct(value)}
    </span>
  );
}

/** One series of daily bars (zero days included), with a hover label per day. */
function DailyBars({ values }: { values: { date: string; value: number; label: string }[] }) {
  const { t } = useI18n();
  const max = Math.max(...values.map((v) => v.value), 0);
  const [hover, setHover] = useState<number | null>(null);
  const W = 600;
  const H = 120;
  const gap = 2;
  const bw = Math.max(2, W / values.length - gap);
  return (
    <div className="daily-chart">
      <div className="small-text muted daily-tip">
        {hover != null ? values[hover].label : max === 0 ? t("stats.none") : "\u00a0"}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" onMouseLeave={() => setHover(null)}>
        <line x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} className="chart-axis" />
        {values.map((v, i) => {
          const h = max ? Math.max(v.value > 0 ? 2 : 0, (v.value / max) * (H - 4)) : 0;
          const x = i * (bw + gap);
          return (
            <g key={v.date} onMouseEnter={() => setHover(i)}>
              <rect x={x} y={0} width={bw + gap} height={H} fill="transparent" />
              <rect
                x={x}
                y={H - h}
                width={bw}
                height={h}
                rx={Math.min(2, bw / 2)}
                className={`chart-bar${hover === i ? " active" : ""}`}
              >
                <title>{v.label}</title>
              </rect>
            </g>
          );
        })}
      </svg>
      <div className="row small-text muted">
        <span>{values.length ? new Date(values[0].date).toLocaleDateString() : ""}</span>
        <div className="spacer" />
        <span>{values.length ? new Date(values[values.length - 1].date).toLocaleDateString() : ""}</span>
      </div>
    </div>
  );
}

function EvalRow({ trend, roomName }: { trend: EvalTrend; roomName: string }) {
  const { t } = useI18n();
  const pts = trend.points.filter((p) => p.pass_rate != null);
  const W = 160;
  const H = 32;
  const path = pts
    .map((p, i) => `${pts.length === 1 ? W / 2 : (i / (pts.length - 1)) * W},${H - 2 - (p.pass_rate ?? 0) * (H - 4)}`)
    .join(" ");
  const last = pts[pts.length - 1];
  return (
    <div className="row wrap eval-trend" style={{ gap: 10 }}>
      <div style={{ minWidth: 0, flex: 1 }}>
        <Link to={`/rooms/${trend.room_id}/evals`}>
          <strong>{trend.name}</strong>
        </Link>
        <div className="muted small-text">{roomName}</div>
      </div>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t("stats.passTrend")}>
        <title>
          {pts.map((p) => `${new Date(p.at).toLocaleDateString()}: ${pct(p.pass_rate)}`).join("\n")}
        </title>
        {pts.length > 1 && <polyline points={path} className="chart-line" />}
        {last && (
          <circle
            cx={pts.length === 1 ? W / 2 : W}
            cy={H - 2 - (last.pass_rate ?? 0) * (H - 4)}
            r={3}
            className="chart-dot"
          />
        )}
      </svg>
      <span className="small-text" style={{ minWidth: 48, textAlign: "right" }}>
        {pct(last?.pass_rate)}
      </span>
      {trend.regression.length > 0 && (
        <span className="badge danger row" title={trend.regression.join("; ")}>
          <TrendingDown size={12} /> {t("stats.regression")}
        </span>
      )}
    </div>
  );
}
