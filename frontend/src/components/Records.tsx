import {
  ChevronDown,
  ChevronRight,
  Download,
  Table2,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type RecordTable, type RoomRecord } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import { useToast } from "./ui";

function formatDate(iso: string) {
  return new Date(
    iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`,
  ).toLocaleDateString();
}

function Value({ value }: { value: unknown }) {
  if (typeof value === "string") {
    return /^https?:\/\/\S+$/.test(value) ? (
      <a href={value} target="_blank" rel="noreferrer noopener">
        {value}
      </a>
    ) : (
      <span style={{ whiteSpace: "pre-wrap" }}>{value}</span>
    );
  }
  if (Array.isArray(value) && value.every((v) => typeof v !== "object")) {
    return (
      <span>
        {value.map((v, i) => (
          <span key={i}>
            {i > 0 && ", "}
            <Value value={v} />
          </span>
        ))}
      </span>
    );
  }
  if (value && typeof value === "object") {
    return (
      <code className="small-text" style={{ whiteSpace: "pre-wrap" }}>
        {JSON.stringify(value, null, 1)}
      </code>
    );
  }
  return <span>{String(value ?? "")}</span>;
}

/** Drawer with the room's records: the tables its agents keep across runs (found offers, applications …). */
export default function RecordsDrawer({
  roomId,
  onClose,
}: {
  roomId: string;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const mayEdit = can("rooms", "edit", roomId);
  const [tables, setTables] = useState<RecordTable[] | null>(null);
  const [table, setTable] = useState<string>("");
  const [status, setStatus] = useState<string | undefined>(undefined);
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<{ total: number; items: RoomRecord[] }>();
  const [open, setOpen] = useState<number | null>(null);

  const loadTables = useCallback(
    () =>
      api.records
        .tables(roomId)
        .then((list) => {
          setTables(list);
          setTable((cur) =>
            list.some((x) => x.name === cur) ? cur : (list[0]?.name ?? ""),
          );
        })
        .catch(toast.error),
    [roomId, toast.error],
  );
  useEffect(() => {
    loadTables();
  }, [loadTables]);

  const loadRows = useCallback(() => {
    if (!table) return setRows(undefined);
    api.records
      .rows(roomId, table, { status, q })
      .then(setRows)
      .catch(toast.error);
  }, [roomId, table, status, q, toast.error]);
  useEffect(() => {
    const id = setTimeout(loadRows, 250);
    return () => clearTimeout(id);
  }, [loadRows]);

  const current = tables?.find((x) => x.name === table);

  const changeStatus = async (r: RoomRecord, value: string) => {
    try {
      await api.records.update(roomId, table, r.id, { status: value });
      loadRows();
      loadTables();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="drawer" style={{ width: "min(760px, 100%)" }}>
      <div className="modal-header">
        <h2 className="row">
          <Table2 size={18} /> {t("records.title")}
        </h2>
        <button className="ghost icon" onClick={onClose} aria-label="close">
          <X size={18} />
        </button>
      </div>
      <div className="modal-body stack">
        <p className="field-hint" style={{ margin: 0 }}>
          {t("records.hint")}
        </p>
        {tables?.length === 0 && (
          <div className="muted">{t("records.empty")}</div>
        )}
        {tables && tables.length > 0 && (
          <div className="row wrap">
            {tables.map((x) => (
              <button
                key={x.name}
                className={`small${x.name === table ? " primary" : ""}`}
                onClick={() => {
                  setTable(x.name);
                  setStatus(undefined);
                  setOpen(null);
                }}
              >
                {x.name} <span className="badge">{x.count}</span>
              </button>
            ))}
          </div>
        )}
        {current && (
          <>
            <div className="row wrap">
              <select
                value={status ?? "\u0000"}
                onChange={(e) =>
                  setStatus(
                    e.target.value === "\u0000" ? undefined : e.target.value,
                  )
                }
                aria-label={t("records.status")}
              >
                <option value={"\u0000"}>{t("records.allStatuses")}</option>
                {Object.entries(current.statuses).map(([s, n]) => (
                  <option key={s} value={s}>
                    {(s || "—") + ` (${n})`}
                  </option>
                ))}
              </select>
              <input
                value={q}
                placeholder={t("records.search")}
                onChange={(e) => setQ(e.target.value)}
                style={{ flex: 1, minWidth: 160 }}
              />
              <a
                className="btn"
                style={{ textDecoration: "none" }}
                href={api.records.csvUrl(roomId, table)}
                download
              >
                <Download size={13} /> CSV
              </a>
              <a
                className="btn"
                style={{ textDecoration: "none" }}
                href={api.records.pdfUrl(roomId, table)}
                download
              >
                <Download size={13} /> PDF
              </a>
              {mayEdit && (
                <button
                  className="small danger"
                  title={t("records.deleteTable")}
                  onClick={async () => {
                    if (
                      !confirm(t("records.confirmDeleteTable", { name: table }))
                    )
                      return;
                    try {
                      await api.records.removeTable(roomId, table);
                      loadTables();
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  <Trash2 size={13} />
                </button>
              )}
            </div>
            {rows && (
              <div className="muted small-text">
                {t("records.count", { n: rows.total })}
              </div>
            )}
            <div className="stack" style={{ gap: 6 }}>
              {rows?.items.map((r) => (
                <div key={r.id} className="card" style={{ padding: 10 }}>
                  <div className="row wrap" style={{ gap: 8 }}>
                    <button
                      className="ghost icon"
                      onClick={() => setOpen(open === r.id ? null : r.id)}
                      aria-label={t("records.detail")}
                    >
                      {open === r.id ? (
                        <ChevronDown size={15} />
                      ) : (
                        <ChevronRight size={15} />
                      )}
                    </button>
                    <strong>#{r.number}</strong>
                    <span style={{ flex: 1, minWidth: 160 }}>{r.key}</span>
                    {mayEdit ? (
                      <input
                        className="small"
                        defaultValue={r.status}
                        aria-label={t("records.status")}
                        style={{ width: 150 }}
                        onBlur={(e) =>
                          e.target.value !== r.status &&
                          changeStatus(r, e.target.value)
                        }
                        onKeyDown={(e) =>
                          e.key === "Enter" &&
                          (e.target as HTMLInputElement).blur()
                        }
                      />
                    ) : (
                      <span className="badge">{r.status || "—"}</span>
                    )}
                    <span className="muted small-text">
                      {formatDate(r.created_at)}
                    </span>
                    {mayEdit && (
                      <button
                        className="ghost icon"
                        title={t("common.delete")}
                        onClick={async () => {
                          if (
                            !confirm(
                              t("common.confirmDelete", {
                                name: `#${r.number}`,
                              }),
                            )
                          )
                            return;
                          try {
                            await api.records.remove(roomId, table, r.id);
                            loadRows();
                            loadTables();
                          } catch (e) {
                            toast.error(e);
                          }
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    )}
                  </div>
                  {open === r.id && (
                    <table className="small-text" style={{ marginTop: 8 }}>
                      <tbody>
                        {Object.entries(r.data).map(([k, v]) => (
                          <tr key={k}>
                            <td
                              className="muted"
                              style={{ verticalAlign: "top", paddingRight: 10 }}
                            >
                              {k}
                            </td>
                            <td style={{ overflowWrap: "anywhere" }}>
                              <Value value={v} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
