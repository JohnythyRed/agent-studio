import { Ban, Search, Trash2 } from "lucide-react";
import { useState } from "react";
import type { ApiTokenRow } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";

/** Quick validity choices for a new API key (days; null = no limit). */
const QUICK: { key: string; days: number | null; label: I18nKey }[] = [
  { key: "1d", days: 1, label: "tokens.valid.day" },
  { key: "7d", days: 7, label: "tokens.valid.week" },
  { key: "30d", days: 30, label: "tokens.valid.month" },
  { key: "90d", days: 90, label: "tokens.valid.months3" },
  { key: "never", days: null, label: "tokens.valid.never" },
];

export type Expiry = { choice: string; date: string };
export const DEFAULT_EXPIRY: Expiry = { choice: "30d", date: "" };

/** The chosen validity as an ISO timestamp for the API (null = no limit). */
export function expiryIso(e: Expiry): string | null {
  if (e.choice === "date")
    return e.date ? new Date(`${e.date}T23:59:59`).toISOString() : null;
  const days = QUICK.find((q) => q.key === e.choice)?.days;
  if (days == null) return null;
  return new Date(Date.now() + days * 86400_000).toISOString();
}

/** Validity of a new key: 1 day, a week, a month, 3 months, no limit – or a date of your choice. */
export function ExpiryPicker({
  value,
  onChange,
}: {
  value: Expiry;
  onChange: (e: Expiry) => void;
}) {
  const { t } = useI18n();
  const tomorrow = new Date(Date.now() + 86400_000).toISOString().slice(0, 10);
  return (
    <div className="expiry-picker">
      <div className="segmented">
        {QUICK.map((q) => (
          <button
            key={q.key}
            type="button"
            className={value.choice === q.key ? "active" : ""}
            onClick={() => onChange({ ...value, choice: q.key })}
          >
            {t(q.label)}
          </button>
        ))}
        <button
          type="button"
          className={value.choice === "date" ? "active" : ""}
          onClick={() =>
            onChange({ choice: "date", date: value.date || tomorrow })
          }
        >
          {t("tokens.valid.date")}
        </button>
      </div>
      {value.choice === "date" && (
        <input
          type="date"
          min={tomorrow}
          value={value.date}
          onChange={(e) => onChange({ choice: "date", date: e.target.value })}
          style={{ width: "auto" }}
        />
      )}
    </div>
  );
}

/** Timestamps from the API may come without a zone (SQLite): they are UTC. */
const when = (iso: string | null | undefined) =>
  iso
    ? new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`).toLocaleString()
    : "—";

/** API keys with a filter (name, status); expire early (stays listed) or delete. */
export function TokenList({
  tokens,
  ownerId,
  onExpire,
  onDelete,
}: {
  tokens: ApiTokenRow[];
  /** Whose keys these are – "created by" is shown when someone else made a key. */
  ownerId?: string;
  onExpire: (t: ApiTokenRow) => void;
  onDelete: (t: ApiTokenRow) => void;
}) {
  const { t } = useI18n();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  if (!tokens.length)
    return <div className="muted small-text">{t("account.noTokens")}</div>;
  const needle = q.trim().toLowerCase();
  const shown = tokens.filter(
    (tk) =>
      (!status || tk.status === status) &&
      (!needle ||
        tk.name.toLowerCase().includes(needle) ||
        tk.hint.toLowerCase().includes(needle)),
  );
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="row wrap token-filters">
        <div className="search-input" style={{ maxWidth: 320 }}>
          <Search size={14} />
          <input
            value={q}
            placeholder={t("tokens.filter")}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          style={{ width: "auto" }}
        >
          <option value="">{t("tokens.status.all")}</option>
          <option value="active">{t("tokens.status.active")}</option>
          <option value="expired">{t("tokens.status.expired")}</option>
          <option value="revoked">{t("tokens.status.revoked")}</option>
        </select>
        <span className="muted small-text">
          {t("tokens.count", { shown: shown.length, all: tokens.length })}
        </span>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>{t("common.name")}</th>
              <th>{t("account.token")}</th>
              <th>{t("tokens.state")}</th>
              <th>{t("account.lastUsed")}</th>
              <th>{t("account.expires")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {shown.map((tk) => (
              <tr
                key={tk.id}
                className={tk.status !== "active" ? "muted-row" : undefined}
              >
                <td>
                  {tk.name}
                  {tk.created_by && tk.created_by !== ownerId && (
                    <div className="muted small-text">
                      {t("users.tokenCreatedBy", {
                        name: tk.created_by_name || "—",
                      })}
                    </div>
                  )}
                </td>
                <td>
                  <code>{tk.hint}</code>
                </td>
                <td>
                  <span
                    className={`badge ${tk.status === "active" ? "ok" : tk.status === "revoked" ? "danger" : "warn"}`}
                  >
                    {t(`tokens.status.${tk.status}` as I18nKey)}
                  </span>
                  {tk.revoked_at && (
                    <div className="muted small-text">
                      {t("tokens.revokedBy", {
                        name: tk.revoked_by_name || "—",
                        at: when(tk.revoked_at),
                      })}
                    </div>
                  )}
                </td>
                <td className="small-text">{when(tk.last_used_at)}</td>
                <td className="small-text">
                  {tk.expires_at ? when(tk.expires_at) : t("account.never")}
                </td>
                <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                  {tk.status === "active" && (
                    <button
                      className="ghost icon"
                      title={t("tokens.expireNow")}
                      onClick={() => onExpire(tk)}
                    >
                      <Ban size={14} />
                    </button>
                  )}
                  <button
                    className="ghost icon"
                    title={t("tokens.delete")}
                    onClick={() => onDelete(tk)}
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
