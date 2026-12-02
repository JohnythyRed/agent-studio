import { Archive, ArchiveRestore, MessageSquare, RotateCcw, Trash2, Users, ListTodo } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useToast } from "../components/ui";
import { api, type ArchiveItem, type ItemKind, type ItemRef, type TrashItem } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";

const ICONS: Record<ItemKind, React.ReactNode> = {
  rooms: <Users size={14} />,
  conversations: <MessageSquare size={14} />,
  tasks: <ListTodo size={14} />,
};

function linkFor(item: ItemRef & { room_id: string | null }): string {
  if (item.kind === "rooms") return `/rooms/${item.id}`;
  if (item.kind === "conversations") return `/rooms/${item.room_id}/c/${item.id}`;
  return `/tasks?task=${item.id}`;
}

/** Archive (kept but out of the way) and trash (restorable for 30 days). */
export default function TrashPage() {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "archive" ? "archive" : "trash";
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="row">
            <Archive size={22} /> {t("trash.title")}
          </h1>
          <p className="subtitle">{t("trash.subtitle")}</p>
        </div>
      </div>
      <div className="tabs">
        <button className={tab === "trash" ? "active" : ""} onClick={() => setParams({}, { replace: true })}>
          <Trash2 size={14} /> {t("trash.tabTrash")}
        </button>
        <button
          className={tab === "archive" ? "active" : ""}
          onClick={() => setParams({ tab: "archive" }, { replace: true })}
        >
          <Archive size={14} /> {t("trash.tabArchive")}
        </button>
      </div>
      {tab === "trash" ? <TrashList /> : <ArchiveList />}
    </div>
  );
}

function useSelection() {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const toggle = (id: string, on: boolean) =>
    setSelected((s) => {
      const next = new Set(s);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  return { selected, setSelected, toggle };
}

function TrashList() {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<TrashItem[]>([]);
  const [days, setDays] = useState(30);
  const { selected, setSelected, toggle } = useSelection();
  const load = useCallback(
    () =>
      api.trash
        .list()
        .then((r) => {
          setItems(r.items);
          setDays(r.retention_days);
        })
        .catch(toast.error),
    [toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);
  const refs = (ids: Set<string>) => items.filter((i) => ids.has(i.id)).map(({ kind, id }) => ({ kind, id }));
  const restore = async (which: ItemRef[]) => {
    try {
      const r = await api.trash.restore(which);
      if (r.failed.length) toast.error(r.failed.map((f) => f.error).join("; "));
      else toast.ok([t("trash.restored", { count: r.done.length }), ...r.notes].join(" · "));
    } catch (e) {
      toast.error(e);
    }
    setSelected(new Set());
    load();
  };
  const remove = async (which: ItemRef[]) => {
    if (!confirm(t("trash.deleteConfirm", { count: which.length }))) return;
    await api.trash.remove(which).catch(toast.error);
    setSelected(new Set());
    load();
  };
  return (
    <div className="stack">
      <p className="field-hint">{t("trash.hint", { days })}</p>
      <BulkBar count={selected.size} onClear={() => setSelected(new Set())}>
        <button onClick={() => restore(refs(selected))}>
          <RotateCcw size={14} /> {t("trash.restore")}
        </button>
        <button className="danger" onClick={() => remove(refs(selected))}>
          <Trash2 size={14} /> {t("trash.deleteForever")}
        </button>
      </BulkBar>
      {items.length === 0 && <div className="card muted">{t("trash.empty")}</div>}
      <div className="card trash-list">
        {items.map((item) => (
          <div key={item.id} className="trash-row">
            <input
              type="checkbox"
              checked={selected.has(item.id)}
              onChange={(e) => toggle(item.id, e.target.checked)}
              aria-label={item.name}
            />
            <span className="badge row" style={{ gap: 4 }}>
              {ICONS[item.kind]} {t(`trash.kind.${item.kind}` as I18nKey)}
            </span>
            <div className="trash-main">
              <strong className="truncate">{item.name || "…"}</strong>
              <div className="muted small-text">
                {item.kind !== "rooms" && `${item.room_name} · `}
                {t("trash.deletedBy", {
                  name: item.deleted_by_name || "—",
                  at: new Date(item.deleted_at).toLocaleString(),
                })}{" "}
                · {t("trash.until", { date: new Date(item.expires_at).toLocaleDateString() })}
              </div>
            </div>
            <button className="small" onClick={() => restore([{ kind: item.kind, id: item.id }])}>
              <RotateCcw size={13} /> {t("trash.restore")}
            </button>
            <button
              className="small danger"
              title={t("trash.deleteForever")}
              onClick={() => remove([{ kind: item.kind, id: item.id }])}
            >
              <Trash2 size={13} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

function ArchiveList() {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<ArchiveItem[]>([]);
  const { selected, setSelected, toggle } = useSelection();
  const load = useCallback(() => api.trash.archive().then((r) => setItems(r.items)).catch(toast.error), [toast.error]);
  useEffect(() => {
    load();
  }, [load]);
  const act = async (which: ArchiveItem[], action: "unarchive" | "trash") => {
    if (action === "trash" && !confirm(t("bulk.trashConfirm", { count: which.length }))) return;
    for (const kind of ["rooms", "conversations", "tasks"] as ItemKind[]) {
      const ids = which.filter((i) => i.kind === kind).map((i) => i.id);
      if (!ids.length) continue;
      try {
        const r = await api.bulk({ kind, ids, action });
        if (r.failed.length) toast.error(r.failed.map((f) => f.error).join("; "));
      } catch (e) {
        toast.error(e);
      }
    }
    setSelected(new Set());
    load();
  };
  const chosen = items.filter((i) => selected.has(i.id));
  return (
    <div className="stack">
      <p className="field-hint">{t("trash.archiveHint")}</p>
      <BulkBar count={selected.size} onClear={() => setSelected(new Set())}>
        <button onClick={() => act(chosen, "unarchive")}>
          <ArchiveRestore size={14} /> {t("trash.unarchive")}
        </button>
        <button className="danger" onClick={() => act(chosen, "trash")}>
          <Trash2 size={14} /> {t("bulk.trash")}
        </button>
      </BulkBar>
      {items.length === 0 && <div className="card muted">{t("trash.archiveEmpty")}</div>}
      <div className="card trash-list">
        {items.map((item) => (
          <div key={item.id} className="trash-row">
            <input
              type="checkbox"
              disabled={!item.can_manage}
              checked={selected.has(item.id)}
              onChange={(e) => toggle(item.id, e.target.checked)}
              aria-label={item.name}
            />
            <span className="badge row" style={{ gap: 4 }}>
              {ICONS[item.kind]} {t(`trash.kind.${item.kind}` as I18nKey)}
            </span>
            <div className="trash-main">
              <Link to={linkFor(item)}>
                <strong className="truncate">{item.name || "…"}</strong>
              </Link>
              <div className="muted small-text">
                {item.kind !== "rooms" && `${item.room_name} · `}
                {t("trash.archivedAt", { at: new Date(item.archived_at).toLocaleString() })}
              </div>
            </div>
            {item.can_manage && (
              <button className="small" onClick={() => act([item], "unarchive")}>
                <ArchiveRestore size={13} /> {t("trash.unarchive")}
              </button>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/** The bar shown while some items are selected. */
export function BulkBar({
  count,
  onClear,
  children,
}: {
  count: number;
  onClear: () => void;
  children: React.ReactNode;
}) {
  const { t } = useI18n();
  if (!count) return null;
  return (
    <div className="bulk-bar card row wrap">
      <strong>{t("bulk.selected", { count })}</strong>
      <div className="spacer" />
      {children}
      <button className="ghost" onClick={onClear}>
        {t("common.cancel")}
      </button>
    </div>
  );
}
