import {
  Activity,
  BookOpen,
  Bot,
  FileText,
  KeyRound,
  ListTodo,
  MessageSquare,
  Plug,
  Search,
  Server,
  Shield,
  User,
  Users,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type SearchResults } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Dropdown } from "../components/ui";

/** The searchable sections, in the order of the menu. */
const SECTIONS: { id: SearchType; label: I18nKey }[] = [
  { id: "conversations", label: "search.conversations" },
  { id: "rooms", label: "search.rooms" },
  { id: "files", label: "search.files" },
  { id: "tasks", label: "search.tasks" },
  { id: "knowledge", label: "search.knowledge" },
  { id: "mcp", label: "nav.mcp" },
  { id: "connectors", label: "nav.connectors" },
  { id: "keys", label: "nav.keys" },
  { id: "users", label: "nav.users" },
  { id: "roles", label: "nav.roles" },
  { id: "activity", label: "nav.activity" },
];
type SearchType = keyof SearchResults["results"];
const ALL = SECTIONS.map((s) => s.id);

/** datetime-local value (local time, no zone) → ISO string for the API. */
const toIso = (local: string) => (local ? new Date(local).toISOString() : "");
/** Date → datetime-local value in local time. */
function toLocal(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Search across the app; filters by section and time window. All filters live in the URL. */
export default function SearchPage() {
  const { t, lang } = useI18n();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const typesParam = params.get("types");
  const types: SearchType[] = typesParam === null ? ALL : (typesParam.split(",").filter((x) => ALL.includes(x as SearchType)) as SearchType[]);
  const since = params.get("since") ?? "";
  const until = params.get("until") ?? "";
  const [text, setText] = useState(q);
  const [data, setData] = useState<SearchResults | null>(null);
  const [loading, setLoading] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };
  const setTypes = (list: SearchType[]) =>
    update({ types: list.length === ALL.length ? null : list.join(",") || "none" });
  const toggle = (id: SearchType) =>
    setTypes(types.includes(id) ? types.filter((x) => x !== id) : ALL.filter((x) => x === id || types.includes(x)));
  const preset = (days: number) => {
    const from = new Date();
    if (days === 0) from.setHours(0, 0, 0, 0);
    else from.setDate(from.getDate() - days);
    update({ since: toLocal(from), until: null });
  };
  const filtered = types.length !== ALL.length || since || until;

  useEffect(() => {
    input.current?.focus();
  }, []);
  const key = `${q}|${types.join(",")}|${since}|${until}`;
  useEffect(() => {
    setText(q);
    if (q.trim().length < 2 || !types.length) return setData(null);
    setLoading(true);
    api
      .search(q, { types: types.join(","), since: toIso(since), until: toIso(until) })
      .then(setData)
      .catch(() => setData(null))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const r = data?.results;
  const when = (at: string) => new Date(at).toLocaleString(lang);
  return (
    <div className="page">
      <h1>{t("search.title")}</h1>
      <div className="card search-filters">
        <div className="search-window">
          <Dropdown
            className="search-types-dropdown"
            label={
              types.length === ALL.length
                ? t("search.allSections")
                : types.length
                  ? t("search.sectionsSome", { count: types.length })
                  : t("search.sectionsNone")
            }
          >
            <div className="check-list">
              <label className="check">
                <input
                  type="checkbox"
                  checked={types.length === ALL.length}
                  ref={(el) => {
                    if (el) el.indeterminate = types.length > 0 && types.length < ALL.length;
                  }}
                  onChange={(e) => setTypes(e.target.checked ? ALL : [])}
                />
                <b>{t("search.all")}</b>
              </label>
              {SECTIONS.map((s) => (
                <label key={s.id} className="check">
                  <input type="checkbox" checked={types.includes(s.id)} onChange={() => toggle(s.id)} />
                  {t(s.label)}
                </label>
              ))}
            </div>
          </Dropdown>
          <label className="inline-field">
            {t("search.since")}
            <input
              type="datetime-local"
              value={since}
              max={until || undefined}
              onChange={(e) => update({ since: e.target.value })}
            />
          </label>
          <label className="inline-field">
            {t("search.until")}
            <input
              type="datetime-local"
              value={until}
              min={since || undefined}
              onChange={(e) => update({ until: e.target.value })}
            />
          </label>
          <div className="search-presets">
            <button type="button" className="ghost small" onClick={() => preset(0)}>
              {t("search.today")}
            </button>
            <button type="button" className="ghost small" onClick={() => preset(7)}>
              {t("search.days7")}
            </button>
            <button type="button" className="ghost small" onClick={() => preset(30)}>
              {t("search.days30")}
            </button>
            {filtered && (
              <button type="button" className="ghost small" onClick={() => update({ types: null, since: null, until: null })}>
                {t("search.clearFilters")}
              </button>
            )}
          </div>
        </div>
      </div>
      <form
        className="search-input big-search"
        onSubmit={(e) => {
          e.preventDefault();
          update({ q: text.trim() });
        }}
      >
        <Search size={18} />
        <input ref={input} value={text} placeholder={t("search.placeholder")} onChange={(e) => setText(e.target.value)} />
      </form>
      {!types.length && <div className="muted">{t("search.pickSection")}</div>}
      {loading && <div className="muted">{t("search.searching")}</div>}
      {data && data.total === 0 && <div className="muted">{t("search.nothing", { q: data.query })}</div>}
      {r && (
        <div className="stack">
          <Section icon={<MessageSquare size={16} />} title="search.conversations" count={r.conversations?.length}>
            {r.conversations?.map((c) => (
              <Hit
                key={c.conversation_id}
                to={`/rooms/${c.room_id}/c/${c.conversation_id}`}
                title={c.title || "…"}
                meta={`${c.room_name} · ${when(c.at)}`}
                text={c.snippet}
                q={q}
              />
            ))}
          </Section>
          <Section icon={<Users size={16} />} title="search.rooms" count={r.rooms?.length}>
            {r.rooms?.map((x) => (
              <Hit
                key={x.agent_id ?? x.room_id}
                to={x.kind === "agent" ? `/rooms/${x.room_id}/team/${x.agent_id}` : `/rooms/${x.room_id}`}
                title={x.name}
                icon={x.kind === "agent" ? <Bot size={13} /> : undefined}
                meta={x.kind === "agent" ? t("search.agentIn", { room: x.room_name ?? "" }) : t("search.room")}
                text={x.snippet}
                q={q}
              />
            ))}
          </Section>
          <Section icon={<FileText size={16} />} title="search.files" count={r.files?.length}>
            {r.files?.map((f) => (
              <Hit
                key={`${f.room_id}/${f.path}`}
                href={api.rooms.fileUrl(f.room_id, f.path)}
                title={f.path}
                meta={f.room_name}
                text={f.snippet}
                q={q}
              />
            ))}
          </Section>
          <Section icon={<ListTodo size={16} />} title="search.tasks" count={r.tasks?.length}>
            {r.tasks?.map((x) => (
              <Hit
                key={x.task_id}
                to={`/tasks?task=${x.task_id}`}
                title={x.title}
                meta={`${x.room_name} · ${t(`tasks.status.${x.status}` as I18nKey)}`}
                text={x.snippet}
                q={q}
              />
            ))}
          </Section>
          <Section icon={<BookOpen size={16} />} title="search.knowledge" count={r.knowledge?.length}>
            {r.knowledge?.map((k, i) => (
              <Hit
                key={`${k.kb_id}-${k.document_id ?? i}`}
                to={`/knowledge/${k.kb_id}`}
                title={k.title || t("search.memory")}
                meta={k.kb_name}
                text={k.snippet}
                q={q}
              />
            ))}
          </Section>
          <Section icon={<Server size={16} />} title="nav.mcp" count={r.mcp?.length}>
            {r.mcp?.map((x) => (
              <Hit key={x.id} to="/mcp" title={x.name} meta={t("nav.mcp")} text={x.snippet} q={q} />
            ))}
          </Section>
          <Section icon={<Plug size={16} />} title="nav.connectors" count={r.connectors?.length}>
            {r.connectors?.map((x) => (
              <Hit key={x.id} to="/connectors" title={x.name} meta={x.kind} text={x.snippet} q={q} />
            ))}
          </Section>
          <Section icon={<KeyRound size={16} />} title="nav.keys" count={r.keys?.length}>
            {r.keys?.map((x) => (
              <Hit
                key={x.id}
                to={x.room_id ? `/rooms/${x.room_id}` : "/keys"}
                title={x.label}
                meta={x.room_name ? `${x.provider} · ${x.room_name}` : x.provider}
                text={x.snippet}
                q={q}
              />
            ))}
          </Section>
          <Section icon={<User size={16} />} title="nav.users" count={r.users?.length}>
            {r.users?.map((x) => (
              <Hit key={x.id} to="/users" title={x.display_name || x.username} meta={x.username} text={x.snippet} q={q} />
            ))}
          </Section>
          <Section icon={<Shield size={16} />} title="nav.roles" count={r.roles?.length}>
            {r.roles?.map((x) => (
              <Hit key={x.id} to="/roles" title={x.name} meta={t("nav.roles")} text={x.snippet} q={q} />
            ))}
          </Section>
          <Section icon={<Activity size={16} />} title="nav.activity" count={r.activity?.length}>
            {r.activity?.map((x) => (
              <Hit
                key={x.id}
                to="/activity"
                title={x.label[lang] ?? x.label.en}
                meta={`${x.username || "—"} · ${when(x.at)}`}
                text={x.snippet}
                q={q}
              />
            ))}
          </Section>
        </div>
      )}
    </div>
  );
}

function Section({
  icon,
  title,
  count,
  children,
}: {
  icon: ReactNode;
  title: I18nKey;
  count?: number;
  children: ReactNode;
}) {
  const { t } = useI18n();
  if (!count) return null;
  return (
    <div className="card search-section">
      <h3 className="row">
        {icon} {t(title)} <span className="badge">{count}</span>
      </h3>
      {children}
    </div>
  );
}

function Hit({
  to,
  href,
  title,
  meta,
  text,
  q,
  icon,
}: {
  to?: string;
  href?: string;
  title: string;
  meta: string;
  text: string;
  q: string;
  icon?: ReactNode;
}) {
  const body = (
    <>
      <div className="search-hit-title">
        {icon} {title} <span className="muted small-text">· {meta}</span>
      </div>
      <div className="small-text search-snippet">{highlight(text, q)}</div>
    </>
  );
  return to ? (
    <Link className="search-hit" to={to}>
      {body}
    </Link>
  ) : (
    <a className="search-hit" href={href} target="_blank" rel="noreferrer">
      {body}
    </a>
  );
}

const fold = (s: string) =>
  s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();

/** Marks the query's words in the snippet (diacritics-insensitive). */
function highlight(text: string, q: string): ReactNode {
  const words = fold(q)
    .split(/\s+/)
    .filter((w) => w.length > 2);
  if (!words.length) return text;
  // NFKD folding can change the length; work per character to keep the original text.
  const folded = [...text].map((c) => fold(c));
  const flat = folded.join("");
  const marks = new Array(flat.length).fill(false);
  for (const w of words)
    for (let i = flat.indexOf(w); i >= 0; i = flat.indexOf(w, i + 1))
      marks.fill(true, i, i + w.length);
  const out: ReactNode[] = [];
  let pos = 0;
  let buf = "";
  let marked = false;
  [...text].forEach((c, i) => {
    const m = marks[pos] ?? false;
    pos += folded[i].length;
    if (m !== marked && buf) {
      out.push(marked ? <mark key={out.length}>{buf}</mark> : buf);
      buf = "";
    }
    marked = m;
    buf += c;
  });
  if (buf) out.push(marked ? <mark key={out.length}>{buf}</mark> : buf);
  return out;
}
