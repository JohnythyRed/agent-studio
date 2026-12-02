import { CheckCircle2, ChevronDown, ChevronRight, FlaskConical, Loader2, Play, Plus, Square, Trash2, X, XCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Field, Markdown, formatCost, useToast } from "../components/ui";
import {
  api,
  type EvalCase,
  type EvalCheck,
  type EvalResultRow,
  type EvalRunRow,
  type EvalSetInput,
  type EvalSetRow,
  type Room,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { RoomTabs } from "../components/RoomTabs";

const CHECKS: EvalCheck["type"][] = ["contains", "not_contains", "regex", "json_schema", "max_cost_usd", "max_tokens", "status"];

function when(iso: string | null) {
  return iso ? new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`).toLocaleString() : "—";
}

function PassBar({ summary }: { summary: EvalRunRow["summary"] }) {
  const total = summary.cases || 1;
  return (
    <div className="pass-bar" title={`${summary.passed}/${summary.cases}`}>
      <div className="ok" style={{ width: `${(summary.passed / total) * 100}%` }} />
      <div className="bad" style={{ width: `${(summary.failed / total) * 100}%` }} />
      <div className="err" style={{ width: `${(summary.errors / total) * 100}%` }} />
    </div>
  );
}

export default function RoomEvals() {
  const { roomId, setId } = useParams();
  const navigate = useNavigate();
  const { t } = useI18n();
  const toast = useToast();
  const [room, setRoom] = useState<Room | null>(null);
  const [sets, setSets] = useState<EvalSetRow[]>([]);

  const load = useCallback(async () => {
    if (!roomId) return;
    const [r, list] = await Promise.all([api.rooms.get(roomId), api.evals.list(roomId)]);
    setRoom(r);
    setSets(list);
  }, [roomId]);
  useEffect(() => {
    load().catch(() => navigate("/rooms"));
  }, [load, navigate]);

  if (!room) return null;
  const canEdit = room.my_level === "edit";

  const create = async () => {
    try {
      const s = await api.evals.create(room.id, {
        name: t("evals.newName"),
        description: "",
        judge: {},
        pass_score: 7,
        cases: [{ name: "", input: t("evals.sampleInput"), expected: "", criteria: "", checks: [] }],
      });
      await load();
      navigate(`/rooms/${room.id}/evals/${s.id}`);
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="page wide-page">
      <RoomTabs room={room} />
      <div className="page-header">
        <div>
          <h1 className="row">
            <FlaskConical size={22} /> {t("evals.title")}
          </h1>
          <p className="subtitle">{t("evals.subtitle")}</p>
        </div>
        {canEdit && (
          <button className="primary" onClick={create}>
            <Plus size={16} /> {t("evals.new")}
          </button>
        )}
      </div>
      <div className="split">
        <div className="card" style={{ padding: 8 }}>
          {sets.length === 0 && <div className="muted small-text" style={{ padding: 8 }}>{t("evals.empty")}</div>}
          <div className="list">
            {sets.map((s) => (
              <button
                key={s.id}
                className={`list-item${s.id === setId ? " active" : ""}`}
                onClick={() => navigate(`/rooms/${room.id}/evals/${s.id}`)}
              >
                <div style={{ minWidth: 0, width: "100%" }}>
                  <div className="title">{s.name}</div>
                  <div className="meta">
                    {t("evals.cases", { n: s.case_count })}
                    {s.last_run && ` · ${s.last_run.summary.passed}/${s.last_run.summary.cases} ✓`}
                  </div>
                  {s.last_run && <PassBar summary={s.last_run.summary} />}
                </div>
              </button>
            ))}
          </div>
        </div>
        {setId ? (
          <SetDetail key={setId} setId={setId} canEdit={canEdit} onChanged={load} onDeleted={() => navigate(`/rooms/${room.id}/evals`)} />
        ) : (
          <div className="empty">{t("evals.select")}</div>
        )}
      </div>
    </div>
  );
}

function SetDetail({
  setId,
  canEdit,
  onChanged,
  onDeleted,
}: {
  setId: string;
  canEdit: boolean;
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<EvalSetInput | null>(null);
  const [runs, setRuns] = useState<EvalRunRow[]>([]);
  const [openRun, setOpenRun] = useState<string | null>(null);
  const [tab, setTab] = useState<"cases" | "runs">("cases");
  const [autoApprove, setAutoApprove] = useState(false);

  const loadRuns = useCallback(() => api.evals.runs(setId).then(setRuns).catch(() => {}), [setId]);
  useEffect(() => {
    api.evals
      .get(setId)
      .then((s) => setDraft({ name: s.name, description: s.description, judge: s.judge, pass_score: s.pass_score, cases: s.cases }))
      .catch(toast.error);
    loadRuns();
  }, [setId, loadRuns, toast.error]);

  // Refresh while something is running.
  const running = runs.some((r) => r.status === "running");
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !running) onChanged(); // a run just finished: refresh the list
    wasRunning.current = running;
    if (!running) return;
    const id = setInterval(loadRuns, 2000);
    return () => clearInterval(id);
  }, [running, loadRuns, onChanged]);

  if (!draft) return <Loader2 className="spin" />;
  const set = (p: Partial<EvalSetInput>) => setDraft({ ...draft, ...p });
  const setCase = (i: number, p: Partial<EvalCase>) => set({ cases: draft.cases.map((c, j) => (j === i ? { ...c, ...p } : c)) });

  const save = async () => {
    try {
      const saved = await api.evals.update(setId, draft);
      setDraft({ ...draft, cases: saved.cases });
      toast.ok(t("common.saved"));
      onChanged();
    } catch (e) {
      toast.error(e);
    }
  };

  const start = async () => {
    try {
      const run = await api.evals.start(setId, autoApprove);
      setTab("runs");
      setOpenRun(run.id);
      loadRuns();
      onChanged();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="card stack">
      <div className="row wrap">
        <fieldset disabled={!canEdit} className="plain-fieldset" style={{ flex: 1 }}>
          <input value={draft.name} onChange={(e) => set({ name: e.target.value })} style={{ fontWeight: 600, fontSize: 16 }} />
        </fieldset>
        <label className="check small-text" title={t("evals.autoApproveHint")}>
          <input type="checkbox" checked={autoApprove} onChange={(e) => setAutoApprove(e.target.checked)} />
          {t("evals.autoApprove")}
        </label>
        <button className="primary" onClick={start} disabled={running}>
          <Play size={15} /> {t("evals.run")}
        </button>
      </div>
      <div className="tabs">
        <button className={tab === "cases" ? "active" : ""} onClick={() => setTab("cases")}>
          {t("evals.tabCases", { n: draft.cases.length })}
        </button>
        <button className={tab === "runs" ? "active" : ""} onClick={() => setTab("runs")}>
          {t("evals.tabRuns", { n: runs.length })}
        </button>
      </div>

      {tab === "cases" && (
        <fieldset disabled={!canEdit} className="plain-fieldset stack">
          <div className="grid-2">
            <Field label={t("common.description")}>
              <input value={draft.description} onChange={(e) => set({ description: e.target.value })} />
            </Field>
            <Field label={t("evals.passScore")} hint={t("evals.passScoreHint")}>
              <input
                type="number"
                min={0}
                max={10}
                step={0.5}
                value={draft.pass_score}
                onChange={(e) => set({ pass_score: Number(e.target.value) })}
              />
            </Field>
          </div>
          {draft.cases.map((c, i) => (
            <CaseEditor
              key={c.id ?? `new-${i}`}
              index={i}
              value={c}
              onChange={(p) => setCase(i, p)}
              onRemove={() => set({ cases: draft.cases.filter((_, j) => j !== i) })}
            />
          ))}
          {canEdit && (
            <div className="row">
              <button onClick={() => set({ cases: [...draft.cases, { name: "", input: "", expected: "", criteria: "", checks: [] }] })}>
                <Plus size={15} /> {t("evals.addCase")}
              </button>
              <div className="spacer" />
              <button
                className="danger"
                onClick={async () => {
                  if (!confirm(t("common.confirmDelete", { name: draft.name }))) return;
                  try {
                    await api.evals.remove(setId);
                    onChanged();
                    onDeleted();
                  } catch (e) {
                    toast.error(e);
                  }
                }}
              >
                <Trash2 size={15} />
              </button>
              <button className="primary" onClick={save}>
                {t("common.save")}
              </button>
            </div>
          )}
        </fieldset>
      )}

      {tab === "runs" && (
        <div className="stack" style={{ gap: 8 }}>
          {runs.length === 0 && <div className="muted">{t("evals.noRuns")}</div>}
          {runs.map((r, i) => (
            <div key={r.id} className="eval-run">
              <button className="eval-run-head" onClick={() => setOpenRun(openRun === r.id ? null : r.id)}>
                {openRun === r.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                <span className="small-text">{when(r.started_at)}</span>
                <span className={`badge ${r.status === "completed" ? "ok" : r.status === "running" ? "accent" : "warn"}`}>
                  {t(`evals.status.${r.status}` as I18nKey)}
                </span>
                <strong>
                  {r.summary.passed}/{r.summary.cases}
                </strong>
                <PassBar summary={r.summary} />
                {r.summary.avg_score !== null && <span className="small-text">⌀ {r.summary.avg_score}</span>}
                <span className="small-text muted">{formatCost(r.summary.cost_usd)}</span>
                {r.user && <span className="small-text muted">{r.user}</span>}
              </button>
              {openRun === r.id && <RunResults runId={r.id} previous={runs[i + 1]?.id} onChanged={loadRuns} />}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function CaseEditor({
  index,
  value,
  onChange,
  onRemove,
}: {
  index: number;
  value: EvalCase;
  onChange: (p: Partial<EvalCase>) => void;
  onRemove: () => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(!value.id);
  const setCheck = (i: number, p: Partial<EvalCheck>) =>
    onChange({ checks: value.checks.map((c, j) => (j === i ? { ...c, ...p } : c)) });
  return (
    <div className="eval-case">
      <div className="row">
        <button className="ghost icon" type="button" onClick={() => setOpen((o) => !o)}>
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>
        <strong className="small-text">#{index + 1}</strong>
        <input
          value={value.name}
          placeholder={t("evals.caseName")}
          onChange={(e) => onChange({ name: e.target.value })}
          style={{ flex: 1 }}
        />
        <span className="muted small-text" style={{ maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {!open && value.input}
        </span>
        <button className="ghost icon" type="button" onClick={onRemove} title={t("common.delete")}>
          <X size={14} />
        </button>
      </div>
      {open && (
        <div className="stack" style={{ gap: 8, marginTop: 8 }}>
          <Field label={t("evals.input")}>
            <textarea rows={3} value={value.input} onChange={(e) => onChange({ input: e.target.value })} />
          </Field>
          <div className="grid-2">
            <Field label={t("evals.expected")} hint={t("evals.expectedHint")}>
              <textarea rows={3} value={value.expected} onChange={(e) => onChange({ expected: e.target.value })} />
            </Field>
            <Field label={t("evals.criteria")} hint={t("evals.criteriaHint")}>
              <textarea rows={3} value={value.criteria} onChange={(e) => onChange({ criteria: e.target.value })} />
            </Field>
          </div>
          <div>
            <div className="small-text muted" style={{ marginBottom: 4 }}>
              {t("evals.checks")}
            </div>
            {value.checks.map((c, i) => (
              <div key={i} className="row" style={{ marginBottom: 6 }}>
                <select value={c.type} onChange={(e) => setCheck(i, { type: e.target.value as EvalCheck["type"], value: "" })} style={{ width: 220 }}>
                  {CHECKS.map((k) => (
                    <option key={k} value={k}>
                      {t(`evals.check.${k}` as I18nKey)}
                    </option>
                  ))}
                </select>
                <input
                  value={typeof c.value === "string" || typeof c.value === "number" ? String(c.value) : JSON.stringify(c.value ?? "")}
                  placeholder={t(`evals.checkHint.${c.type}` as I18nKey)}
                  onChange={(e) => {
                    const raw = e.target.value;
                    let v: unknown = raw;
                    if (c.type === "json_schema") {
                      try {
                        v = JSON.parse(raw);
                      } catch {
                        v = raw;
                      }
                    } else if (c.type === "max_cost_usd" || c.type === "max_tokens") v = raw === "" ? "" : Number(raw);
                    setCheck(i, { value: v });
                  }}
                />
                <button className="ghost icon" type="button" onClick={() => onChange({ checks: value.checks.filter((_, j) => j !== i) })}>
                  <X size={14} />
                </button>
              </div>
            ))}
            <button className="small" type="button" onClick={() => onChange({ checks: [...value.checks, { type: "contains", value: "" }] })}>
              <Plus size={13} /> {t("evals.addCheck")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function RunResults({ runId, previous, onChanged }: { runId: string; previous?: string; onChanged: () => void }) {
  const { t } = useI18n();
  const [data, setData] = useState<(EvalRunRow & { results: EvalResultRow[] }) | null>(null);
  const [before, setBefore] = useState<Record<string, boolean | null>>({});
  const [expanded, setExpanded] = useState<number | null>(null);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = () =>
      api.evals.run(runId).then((d) => {
        setData(d);
        if (d.status === "running") timer = setTimeout(tick, 1500);
      });
    tick();
    return () => clearTimeout(timer);
  }, [runId]);

  useEffect(() => {
    if (!previous) return;
    api.evals
      .run(previous)
      .then((d) => setBefore(Object.fromEntries(d.results.filter((r) => r.case_id).map((r) => [r.case_id!, r.passed]))))
      .catch(() => {});
  }, [previous]);

  if (!data) return <Loader2 className="spin" size={16} />;
  return (
    <div className="stack" style={{ gap: 6, padding: "8px 0 4px 22px" }}>
      {data.status === "running" && (
        <div>
          <button
            className="small"
            onClick={async () => {
              await api.evals.cancel(runId);
              onChanged();
            }}
          >
            <Square size={12} /> {t("evals.stop")}
          </button>
        </div>
      )}
      {data.error && <div className="notice error">{data.error}</div>}
      {data.results.map((r) => {
        const was = r.case_id ? before[r.case_id] : undefined;
        const change = was === undefined || was === null || r.passed === null ? null : was === r.passed ? null : r.passed ? "up" : "down";
        return (
          <div key={r.id} className="eval-result">
            <button className="eval-run-head" onClick={() => setExpanded(expanded === r.id ? null : r.id)}>
              {r.status === "running" || r.status === "pending" ? (
                <Loader2 size={15} className={r.status === "running" ? "spin" : ""} />
              ) : r.passed ? (
                <CheckCircle2 size={15} className="ok-text" />
              ) : (
                <XCircle size={15} className="error-text" />
              )}
              <span>{r.case_name || `#${r.position + 1}`}</span>
              {change && <span className={`badge ${change === "up" ? "ok" : "danger"}`}>{t(`evals.change.${change}` as I18nKey)}</span>}
              <div className="spacer" />
              {r.score !== null && <span className="badge">{t("review.score", { score: r.score })}</span>}
              {r.checks
                .filter((c) => !c.passed)
                .map((c, i) => (
                  <span key={i} className="badge danger" title={c.detail}>
                    {t(`evals.check.${c.type}` as I18nKey)}
                  </span>
                ))}
              <span className="small-text muted">{formatCost(r.cost_usd)}</span>
            </button>
            {expanded === r.id && (
              <div className="stack" style={{ gap: 6, padding: "6px 0 6px 22px" }}>
                {r.feedback && <div className="notice">{r.feedback}</div>}
                <div className="small-text">
                  {r.checks.map((c, i) => (
                    <div key={i}>
                      {c.passed ? "✓" : "✗"} {t(`evals.check.${c.type}` as I18nKey)}: <span className="muted">{c.detail}</span>
                    </div>
                  ))}
                </div>
                {r.answer && (
                  <div className="eval-answer">
                    <Markdown text={r.answer} />
                  </div>
                )}
                {r.conversation_id && (
                  <Link className="small-text" to={`/rooms/${data.room_id}/c/${r.conversation_id}`}>
                    {t("evals.openConversation")}
                  </Link>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
