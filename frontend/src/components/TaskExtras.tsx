import {
  Link2,
  ListChecks,
  Lock,
  Plus,
  Repeat,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  api,
  type BoardTask,
  type ChecklistItem,
  type TaskRecurrence,
  type TaskRef,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";

const FREQS: TaskRecurrence["freq"][] = [
  "daily",
  "weekly",
  "monthly",
  "yearly",
];

/** Subtasks of a task while editing it. */
export function ChecklistEditor({
  items,
  onChange,
}: {
  items: ChecklistItem[];
  onChange: (v: ChecklistItem[]) => void;
}) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const add = () => {
    if (!text.trim()) return;
    onChange([...items, { text: text.trim(), done: false }]);
    setText("");
  };
  return (
    <div className="field">
      <span className="row" style={{ gap: 6 }}>
        <ListChecks size={15} /> {t("checklist.title")}
      </span>
      <div className="stack" style={{ gap: 4 }}>
        {items.map((item, i) => (
          <div key={item.id ?? i} className="row checklist-edit">
            <input
              type="checkbox"
              checked={item.done}
              onChange={(e) =>
                onChange(
                  items.map((x, j) =>
                    j === i ? { ...x, done: e.target.checked } : x,
                  ),
                )
              }
            />
            <input
              style={{ flex: 1 }}
              value={item.text}
              onChange={(e) =>
                onChange(
                  items.map((x, j) =>
                    j === i ? { ...x, text: e.target.value } : x,
                  ),
                )
              }
            />
            <button
              type="button"
              className="icon-btn"
              onClick={() => onChange(items.filter((_, j) => j !== i))}
            >
              <Trash2 size={14} />
            </button>
          </div>
        ))}
        <div className="row">
          <input
            style={{ flex: 1 }}
            value={text}
            placeholder={t("checklist.add")}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                add();
              }
            }}
          />
          <button type="button" onClick={add} disabled={!text.trim()}>
            <Plus size={15} />
          </button>
        </div>
      </div>
    </div>
  );
}

/** Ticking subtasks in the task's detail. */
export function ChecklistView({
  items,
  canCheck,
  onCheck,
}: {
  items: ChecklistItem[];
  canCheck: boolean;
  onCheck: (id: string, done: boolean) => void;
}) {
  const { t } = useI18n();
  if (items.length === 0) return null;
  const done = items.filter((i) => i.done).length;
  return (
    <div className="checklist">
      <div className="row" style={{ gap: 8 }}>
        <ListChecks size={15} />
        <strong>{t("checklist.title")}</strong>
        <span className="muted small-text">
          {done}/{items.length}
        </span>
        <div className="checklist-bar">
          <div style={{ width: `${(100 * done) / items.length}%` }} />
        </div>
      </div>
      {items.map((item) => (
        <label
          key={item.id}
          className={`check ${item.done ? "checklist-done" : ""}`}
        >
          <input
            type="checkbox"
            checked={item.done}
            disabled={!canCheck || !item.id}
            onChange={(e) => item.id && onCheck(item.id, e.target.checked)}
          />
          <span>{item.text}</span>
        </label>
      ))}
    </div>
  );
}

export function recurrenceText(
  t: ReturnType<typeof useI18n>["t"],
  r: TaskRecurrence | null | undefined,
): string {
  if (!r) return "";
  const key =
    r.interval > 1 ? `recur.everyN.${r.freq}` : `recur.every.${r.freq}`;
  const base = t(key as I18nKey, { count: r.interval });
  return r.until
    ? `${base} ${t("recur.untilShort", { date: new Date(r.until).toLocaleDateString() })}`
    : base;
}

/** Repeat when done: daily/weekly/monthly/yearly every N, optionally until a date. */
export function RecurrenceEditor({
  value,
  onChange,
}: {
  value: TaskRecurrence | null | undefined;
  onChange: (v: TaskRecurrence | null) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="field">
      <span className="row" style={{ gap: 6 }}>
        <Repeat size={15} /> {t("recur.title")}
      </span>
      <div className="row wrap" style={{ gap: 8 }}>
        <select
          style={{ width: "auto" }}
          value={value?.freq ?? ""}
          onChange={(e) =>
            onChange(
              e.target.value
                ? {
                    ...(value ?? { interval: 1 }),
                    freq: e.target.value as TaskRecurrence["freq"],
                  }
                : null,
            )
          }
        >
          <option value="">{t("recur.none")}</option>
          {FREQS.map((f) => (
            <option key={f} value={f}>
              {t(`recur.freq.${f}` as I18nKey)}
            </option>
          ))}
        </select>
        {value && (
          <>
            <span className="muted small-text">{t("recur.everyN")}</span>
            <input
              type="number"
              min={1}
              max={365}
              style={{ width: 80 }}
              value={value.interval}
              onChange={(e) =>
                onChange({
                  ...value,
                  interval: Math.max(1, Number(e.target.value) || 1),
                })
              }
            />
            <span className="muted small-text">{t("recur.until")}</span>
            <input
              type="date"
              style={{ width: "auto" }}
              value={value.until ?? ""}
              onChange={(e) =>
                onChange({ ...value, until: e.target.value || null })
              }
            />
          </>
        )}
      </div>
      {value && (
        <span className="field-hint">
          {t("recur.hint", { what: recurrenceText(t, value) })}
        </span>
      )}
    </div>
  );
}

/** Picks the tasks (of any room you can see) this one waits for. */
export function DependencyPicker({
  taskId,
  value,
  onChange,
}: {
  taskId?: string;
  value: string[];
  onChange: (ids: string[]) => void;
}) {
  const { t } = useI18n();
  const [all, setAll] = useState<BoardTask[]>([]);
  const [q, setQ] = useState("");
  useEffect(() => {
    api.tasks
      .list({})
      .then(setAll)
      .catch(() => {});
  }, []);
  const byId = useMemo(() => new Map(all.map((x) => [x.id, x])), [all]);
  const found = q.trim()
    ? all
        .filter((x) => x.id !== taskId && !value.includes(x.id))
        .filter((x) =>
          `${x.title} ${x.room_name} ${x.id}`
            .toLowerCase()
            .includes(q.trim().toLowerCase()),
        )
        .slice(0, 8)
    : [];
  return (
    <div className="field">
      <span className="row" style={{ gap: 6 }}>
        <Link2 size={15} /> {t("deps.title")}
      </span>
      <span className="field-hint">{t("deps.hint")}</span>
      <div className="row wrap" style={{ gap: 6 }}>
        {value.map((id) => {
          const dep = byId.get(id);
          return (
            <span key={id} className="chip active">
              {dep ? `${dep.title} · ${dep.room_name}` : t("deps.hidden")}
              <button
                type="button"
                className="chip-x"
                onClick={() => onChange(value.filter((x) => x !== id))}
              >
                <X size={12} />
              </button>
            </span>
          );
        })}
      </div>
      <div className="search-input">
        <Search size={14} />
        <input
          value={q}
          placeholder={t("deps.search")}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      {found.length > 0 && (
        <div className="dep-results">
          {found.map((x) => (
            <button
              type="button"
              key={x.id}
              className="dep-result"
              onClick={() => {
                onChange([...value, x.id]);
                setQ("");
              }}
            >
              <span className="truncate">{x.title}</span>
              <span className="badge">{x.room_name}</span>
              <span className={`badge status-${x.status}`}>
                {t(`tasks.status.${x.status}` as I18nKey)}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Dependencies (or dependents) in the task's detail. */
export function TaskRefs({
  title,
  items,
  onOpen,
}: {
  title: I18nKey;
  items: TaskRef[];
  onOpen: (id: string) => void;
}) {
  const { t } = useI18n();
  if (items.length === 0) return null;
  return (
    <div className="stack" style={{ gap: 4 }}>
      <strong className="small-text">{t(title)}</strong>
      {items.map((d) => (
        <div key={d.id} className="row small-text" style={{ gap: 8 }}>
          {d.status === "done" ? "✓" : <Lock size={12} />}
          {d.hidden ? (
            <span className="muted">{t("deps.hidden")}</span>
          ) : (
            <button
              type="button"
              className="link-btn"
              onClick={() => onOpen(d.id)}
            >
              {d.title}
            </button>
          )}
          {d.room_name && <span className="badge">{d.room_name}</span>}
          <span className={`badge status-${d.status}`}>
            {t(`tasks.status.${d.status}` as I18nKey)}
          </span>
        </div>
      ))}
    </div>
  );
}
