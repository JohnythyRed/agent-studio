import { Download, Search } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { IdBadge, useToast } from "../components/ui";
import {
  api,
  type AuditEntry,
  type AuditFilters,
  type Room,
  type UserRow,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";

const SOURCES = [
  "ui",
  "api",
  "channel",
  "schedule",
  "webhook",
  "agent",
  "system",
];

/** The activity log: who did what, from where. Everybody sees their own; "audit: view" sees everyone's. */
export default function ActivityPage() {
  const { t, pick } = useI18n();
  const toast = useToast();
  const [filters, setFilters] = useState<AuditFilters>({});
  const [items, setItems] = useState<AuditEntry[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [allUsers, setAllUsers] = useState(false);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [open, setOpen] = useState<number | null>(null);

  const load = useCallback(
    async (f: AuditFilters, before?: number | null) => {
      try {
        const data = await api.audit.list(f, before);
        setItems((prev) => (before ? [...prev, ...data.items] : data.items));
        setNext(data.next_before_id);
        setAllUsers(data.all_users);
      } catch (e) {
        toast.error(e);
      }
    },
    [toast],
  );

  useEffect(() => {
    load(filters);
  }, [filters, load]);
  useEffect(() => {
    api.rooms
      .list()
      .then(setRooms)
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (allUsers)
      api.users
        .list()
        .then(setUsers)
        .catch(() => {});
  }, [allUsers]);

  const set = (patch: AuditFilters) => setFilters((f) => ({ ...f, ...patch }));
  const roomName = (id: string | null) => rooms.find((r) => r.id === id)?.name;

  return (
    <div className="page wide-page">
      <div className="page-header">
        <div>
          <h1>{t("activity.title")}</h1>
          <p className="subtitle">
            {allUsers ? t("activity.subtitleAll") : t("activity.subtitleMine")}
          </p>
        </div>
        <a className="button-link" href={api.audit.csvUrl(filters)}>
          <Download size={15} /> CSV
        </a>
      </div>

      <div className="card activity-filters">
        <div className="search-input">
          <Search size={14} />
          <input
            placeholder={t("activity.search")}
            defaultValue={filters.q}
            onKeyDown={(e) =>
              e.key === "Enter" &&
              set({ q: (e.target as HTMLInputElement).value })
            }
            onBlur={(e) =>
              e.target.value !== (filters.q ?? "") && set({ q: e.target.value })
            }
          />
        </div>
        {allUsers && (
          <select
            value={filters.user_id ?? ""}
            onChange={(e) => set({ user_id: e.target.value })}
          >
            <option value="">{t("activity.allUsers")}</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.display_name || u.username}
              </option>
            ))}
          </select>
        )}
        <select
          value={filters.source ?? ""}
          onChange={(e) => set({ source: e.target.value })}
        >
          <option value="">{t("activity.allSources")}</option>
          {SOURCES.map((s) => (
            <option key={s} value={s}>
              {t(`activity.source.${s}` as I18nKey)}
            </option>
          ))}
        </select>
        <select
          value={filters.room_id ?? ""}
          onChange={(e) => set({ room_id: e.target.value })}
        >
          <option value="">{t("activity.allRooms")}</option>
          {rooms.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
        <label className="inline-field">
          {t("activity.since")}
          <input
            type="date"
            value={filters.since?.slice(0, 10) ?? ""}
            onChange={(e) =>
              set({ since: e.target.value ? `${e.target.value}T00:00:00` : "" })
            }
          />
        </label>
        <label className="inline-field">
          {t("activity.until")}
          <input
            type="date"
            value={filters.until?.slice(0, 10) ?? ""}
            onChange={(e) =>
              set({ until: e.target.value ? `${e.target.value}T23:59:59` : "" })
            }
          />
        </label>
      </div>

      {items.length === 0 ? (
        <div className="muted">{t("activity.empty")}</div>
      ) : (
        <div className="card activity-list" style={{ padding: 0 }}>
          {items.map((e) => (
            <div key={e.id} className={`activity-row${e.ok ? "" : " failed"}`}>
              <button
                className="activity-main"
                onClick={() => setOpen(open === e.id ? null : e.id)}
              >
                <span className="activity-time">
                  {new Date(e.at).toLocaleString()}
                </span>
                <span className="activity-who">
                  <strong>{e.username || t("activity.system")}</strong>
                  <span className={`badge source-${e.source}`}>
                    {t(`activity.source.${e.source}` as I18nKey)}
                  </span>
                  {e.source_detail && (
                    <span className="muted small-text">{e.source_detail}</span>
                  )}
                </span>
                <span className="activity-what">
                  {pick(e.label)}
                  {(e.target_name || roomName(e.room_id)) && (
                    <span className="muted">
                      {" "}
                      · {e.target_name || roomName(e.room_id)}
                    </span>
                  )}
                </span>
                {e.status !== null && (
                  <span className={`badge ${e.ok ? "" : "danger"}`}>
                    {e.ok ? t("activity.ok") : e.status}
                  </span>
                )}
              </button>
              {open === e.id && (
                <div className="activity-detail small-text">
                  <div>
                    <code>{e.action}</code>
                  </div>
                  {e.room_id && roomName(e.room_id) && (
                    <div>
                      {t("activity.room")}:{" "}
                      <Link to={`/rooms/${e.room_id}`}>
                        {roomName(e.room_id)}
                      </Link>
                    </div>
                  )}
                  {e.target_id && (
                    <div>
                      <IdBadge id={e.target_id} label={e.target_type} />
                    </div>
                  )}
                  {e.ip && <div>IP: {e.ip}</div>}
                  {Object.keys(e.details).length > 0 && (
                    <pre>{JSON.stringify(e.details, null, 2)}</pre>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      {next && (
        <button style={{ marginTop: 12 }} onClick={() => load(filters, next)}>
          {t("activity.more")}
        </button>
      )}
    </div>
  );
}
