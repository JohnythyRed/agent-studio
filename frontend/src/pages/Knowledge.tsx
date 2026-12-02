import {
  AlertTriangle,
  ArrowLeft,
  Eye,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type DragEvent,
} from "react";
import { GuideEmpty } from "../components/GuideEmpty";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import KbEditor, { KIND_ICONS } from "../components/KbEditor";
import { SourcesTab } from "../components/KbSources";
import { Field, IdBadge, Modal, useToast } from "../components/ui";
import {
  api,
  type KBDocument,
  type KnowledgeBase,
  type Memory,
  type Room,
  type SearchHit,
} from "../lib/api";
import { useData } from "../lib/data";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";
import { SortSelect } from "../components/SortSelect";
import { sortItems, useUiPrefs } from "../lib/uiprefs";

function formatSize(bytes: number) {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} kB`;
}

function modelLabel(kb: KnowledgeBase) {
  return kb.embedding.model
    ? `${kb.embedding.provider} · ${kb.embedding.model}`
    : "";
}

export default function KnowledgePage() {
  const { kbId } = useParams();
  return kbId ? <KnowledgeDetail kbId={kbId} /> : <KnowledgeList />;
}

function KnowledgeList() {
  const { sortOf } = useUiPrefs();
  const { t } = useI18n();
  const { can } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const [kbs, setKbs] = useState<KnowledgeBase[] | null>(null);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    api.kb.list().then(setKbs).catch(toast.error);
  }, [toast.error]);

  return (
    <div className={`page${can("knowledge", "edit") ? "" : " no-create"}`}>
      <div className="page-header">
        <div>
          <h1>{t("kb.title")}</h1>
          <p className="subtitle">{t("kb.subtitle")}</p>
        </div>
        <button
          className="primary create-only"
          onClick={() => setCreating(true)}
        >
          <Plus size={16} /> {t("kb.new")}
        </button>
      </div>

      {kbs?.length === 0 && (
        <GuideEmpty topic="knowledge">
          <div className="empty">{t("kb.empty")}</div>
        </GuideEmpty>
      )}
      {kbs && kbs.length > 1 && (
        <div className="row" style={{ marginBottom: 10 }}>
          <SortSelect
            list="knowledge"
            modes={["az", "za", "newest", "oldest", "updated"]}
            fallback="az"
          />
        </div>
      )}
      <div className="card-grid">
        {sortItems(kbs ?? [], sortOf("knowledge", "az"), {
          id: (x) => x.id,
          name: (x) => x.name,
          created: (x) => x.created_at,
          updated: (x) => x.updated_at,
        }).map((kb) => (
          <Link
            key={kb.id}
            to={`/knowledge/${kb.id}`}
            className="card room-card"
          >
            <div className="row">
              {KIND_ICONS[kb.kind]}
              <strong style={{ fontSize: 15 }}>{kb.name}</strong>
              <div className="spacer" />
              <span className="badge accent">{t(`kb.kind.${kb.kind}`)}</span>
            </div>
            {kb.description && (
              <div className="muted small-text">{kb.description}</div>
            )}
            <div
              className="row wrap small-text muted"
              style={{ marginTop: "auto" }}
            >
              {kb.kind !== "memory" && (
                <span>
                  {kb.documents} · {formatSize(kb.size_bytes)}
                </span>
              )}
              <span>{t("kb.chunks", { count: kb.chunks })}</span>
              {modelLabel(kb) && <span>· {modelLabel(kb)}</span>}
              {kb.contextual?.enabled && (
                <span className="badge">{t("kb.contextual")}</span>
              )}
              {kb.stale > 0 && (
                <span className="badge warn">
                  <AlertTriangle size={11} /> {t("kb.stale")}
                </span>
              )}
            </div>
          </Link>
        ))}
      </div>

      {creating && (
        <KbEditor
          kb={null}
          onClose={() => setCreating(false)}
          onSaved={(kb) => navigate(`/knowledge/${kb.id}`)}
        />
      )}
    </div>
  );
}

type Tab = "documents" | "sources" | "memories" | "search";

function KnowledgeDetail({ kbId }: { kbId: string }) {
  const { t } = useI18n();
  const { can } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const [kb, setKb] = useState<KnowledgeBase | null>(null);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [tab, setTab] = useState<Tab>("documents");
  const [editing, setEditing] = useState(false);

  const reload = useCallback(async () => {
    try {
      const next = await api.kb.get(kbId);
      setKb(next);
      return next;
    } catch {
      navigate("/knowledge");
    }
  }, [kbId, navigate]);

  const [params, setParams] = useSearchParams();
  useEffect(() => {
    const wanted = params.get("tab");
    reload().then(
      (k) =>
        k &&
        setTab(
          k.kind === "memory"
            ? "memories"
            : wanted === "sources"
              ? "sources"
              : "documents",
        ),
    );
    api.rooms
      .list()
      .then(setRooms)
      .catch(() => {});
    // Back from the Google OAuth consent screen.
    const oauth = params.get("oauth");
    if (oauth) {
      const message = t(`kbsrc.oauth.${oauth}` as I18nKey);
      if (oauth === "ok") toast.ok(message);
      else toast.error(new Error(message));
      setParams({}, { replace: true });
    }
  }, [reload]);

  if (!kb) return null;
  const usedIn = rooms.filter((r) => kb.room_ids.includes(r.id));

  return (
    <div className={`page${can("knowledge", "edit", kbId) ? "" : " readonly"}`}>
      <Link
        to="/knowledge"
        className="muted small-text row"
        style={{ textDecoration: "none", marginBottom: 10 }}
      >
        <ArrowLeft size={14} /> {t("kb.title")}
      </Link>
      <div className="page-header">
        <div>
          <div className="row">
            {KIND_ICONS[kb.kind]}
            <h1 style={{ margin: 0 }}>{kb.name}</h1>
            <span className="badge accent">{t(`kb.kind.${kb.kind}`)}</span>
          </div>
          {kb.description && <p className="subtitle">{kb.description}</p>}
          <IdBadge id={kb.id} />
          <div className="row wrap small-text muted" style={{ marginTop: 6 }}>
            {modelLabel(kb) && <span>{modelLabel(kb)}</span>}
            {kb.kind !== "memory" && (
              <span>
                · {kb.chunking.size}/{kb.chunking.overlap}
              </span>
            )}
            {kb.contextual?.enabled && (
              <span>
                · {t("kb.contextual")}: {kb.contextual.model}
              </span>
            )}
            <span>· {t("kb.chunks", { count: kb.chunks })}</span>
          </div>
        </div>
        <div className="row">
          <button className="edit-only" onClick={() => setEditing(true)}>
            <Pencil size={15} /> {t("kb.settings")}
          </button>
          <button
            className="danger edit-only"
            onClick={async () => {
              if (!confirm(t("common.confirmDelete", { name: kb.name })))
                return;
              await api.kb.remove(kb.id);
              navigate("/knowledge");
            }}
          >
            <Trash2 size={15} />
          </button>
        </div>
      </div>

      {kb.stale > 0 && (
        <div className="notice row" style={{ marginBottom: 16 }}>
          <AlertTriangle size={15} />
          {t("kb.staleWarning", { count: kb.stale })}
          <div className="spacer" />
          <button
            className="small edit-only"
            onClick={async () => {
              try {
                await api.kb.reindex(kb.id);
                await reload();
              } catch (e) {
                toast.error(e);
              }
            }}
          >
            <RefreshCw size={13} /> {t("kb.reindex")}
          </button>
        </div>
      )}

      <div className="small-text muted" style={{ marginBottom: 16 }}>
        {usedIn.length ? (
          <>
            {t("kb.usedIn")}:{" "}
            {usedIn.map((r, i) => (
              <span key={r.id}>
                {i > 0 && ", "}
                <Link to={`/rooms/${r.id}`}>{r.name}</Link>
              </span>
            ))}
          </>
        ) : (
          t("kb.notUsed")
        )}
      </div>

      <div className="tabs">
        {kb.kind === "memory" ? (
          <button
            className={tab === "memories" ? "active" : ""}
            onClick={() => setTab("memories")}
          >
            {t("kb.memories")}
          </button>
        ) : (
          <>
            <button
              className={tab === "documents" ? "active" : ""}
              onClick={() => setTab("documents")}
            >
              {t("kb.documents")}
            </button>
            <button
              className={tab === "sources" ? "active" : ""}
              onClick={() => setTab("sources")}
            >
              {t("kb.sources")}
            </button>
          </>
        )}
        <button
          className={tab === "search" ? "active" : ""}
          onClick={() => setTab("search")}
        >
          {t("kb.search")}
        </button>
      </div>

      {tab === "documents" && <DocumentsTab kb={kb} onChange={reload} />}
      {tab === "sources" && <SourcesTab kb={kb} onChange={reload} />}
      {tab === "memories" && <MemoriesTab kb={kb} onChange={reload} />}
      {tab === "search" && <SearchTab kb={kb} />}

      {editing && (
        <KbEditor
          kb={kb}
          onClose={() => setEditing(false)}
          onSaved={(next) => {
            setKb(next);
            setEditing(false);
            toast.ok(t("common.saved"));
          }}
        />
      )}
    </div>
  );
}

function DocumentsTab({
  kb,
  onChange,
}: {
  kb: KnowledgeBase;
  onChange: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [docs, setDocs] = useState<KBDocument[] | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [preview, setPreview] = useState<KBDocument | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(
    async () => setDocs(await api.kb.documents(kb.id)),
    [kb.id],
  );
  useEffect(() => {
    load();
  }, [load]);

  // Poll while something is being indexed.
  const busy = docs?.some(
    (d) => d.status === "pending" || d.status === "processing",
  );
  useEffect(() => {
    if (!busy) return;
    const id = setInterval(async () => {
      await load();
    }, 1500);
    return () => clearInterval(id);
  }, [busy, load]);
  const wasBusy = useRef(false);
  useEffect(() => {
    if (wasBusy.current && !busy) onChange();
    wasBusy.current = !!busy;
  }, [busy, onChange]);

  const uploadFiles = async (files: File[]) => {
    if (!files.length) return;
    setUploading(true);
    try {
      const results = await api.kb.upload(kb.id, files);
      for (const r of results) {
        if (r.status === "duplicate")
          toast.error(t("kb.duplicate", { name: r.filename }));
        if (r.status === "rejected")
          toast.error(
            t("kb.rejected", { name: r.filename, error: r.error ?? "" }),
          );
      }
      await load();
      onChange();
    } catch (e) {
      toast.error(e);
    } finally {
      setUploading(false);
    }
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    uploadFiles(Array.from(e.dataTransfer.files));
  };

  return (
    <div className="stack">
      <div
        className={`dropzone edit-only${dragging ? " active" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => input.current?.click()}
      >
        {uploading ? (
          <Loader2 className="spin" size={20} />
        ) : (
          <Upload size={20} />
        )}
        <span>{uploading ? t("kb.uploading") : t("kb.drop")}</span>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          accept=".pdf,.docx,.txt,.md,.markdown,.html,.htm,.csv"
          onChange={(e) => {
            uploadFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
      </div>

      {docs?.length === 0 && <div className="muted">{t("kb.noDocuments")}</div>}
      {docs && docs.length > 0 && (
        <div className="card" style={{ padding: 0 }}>
          <table>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td style={{ maxWidth: 360 }}>
                    <strong style={{ wordBreak: "break-word" }}>
                      {d.filename}
                    </strong>
                    <div className="muted small-text">
                      {d.source_id && (
                        <span className="badge" title={d.source_key ?? ""}>
                          <RefreshCw size={10} /> {t("kb.fromSource")}
                        </span>
                      )}{" "}
                      {formatSize(d.size)}
                      {d.pages ? ` · ${t("kb.pages", { count: d.pages })}` : ""}
                      {d.status === "ready"
                        ? ` · ${t("kb.chunks", { count: d.chunk_count })}`
                        : ""}
                    </div>
                    {d.error && (
                      <div className="error-text small-text">{d.error}</div>
                    )}
                  </td>
                  <td style={{ width: 220 }}>
                    <div className="row">
                      <span
                        className={`badge ${{ ready: "ok", error: "danger", processing: "accent", pending: "" }[d.status]}`}
                      >
                        {t(`kb.status.${d.status}`)}
                      </span>
                      {d.stale && (
                        <span className="badge warn">{t("kb.stale")}</span>
                      )}
                    </div>
                    {d.status === "processing" && (
                      <div className="progress" style={{ marginTop: 6 }}>
                        <div
                          style={{ width: `${Math.round(d.progress * 100)}%` }}
                        />
                      </div>
                    )}
                  </td>
                  <td>
                    <div className="row" style={{ justifyContent: "flex-end" }}>
                      {d.status === "ready" && (
                        <button
                          className="small"
                          onClick={() => setPreview(d)}
                          title={t("kb.preview")}
                        >
                          <Eye size={14} />
                        </button>
                      )}
                      {d.status === "error" && (
                        <button
                          className="small edit-only"
                          onClick={async () => {
                            await api.kb.retry(kb.id, d.id);
                            load();
                          }}
                        >
                          <RotateCcw size={14} /> {t("kb.retry")}
                        </button>
                      )}
                      <button
                        className="small danger edit-only"
                        onClick={async () => {
                          if (
                            !confirm(
                              t("common.confirmDelete", { name: d.filename }),
                            )
                          )
                            return;
                          await api.kb.removeDocument(kb.id, d.id);
                          await load();
                          onChange();
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {preview && (
        <DocumentPreview
          kbId={kb.id}
          doc={preview}
          onClose={() => setPreview(null)}
        />
      )}
    </div>
  );
}

function DocumentPreview({
  kbId,
  doc,
  onClose,
}: {
  kbId: string;
  doc: KBDocument;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [data, setData] = useState<Awaited<
    ReturnType<typeof api.kb.document>
  > | null>(null);
  useEffect(() => {
    api.kb.document(kbId, doc.id).then(setData);
  }, [kbId, doc.id]);
  return (
    <Modal wide title={doc.filename} onClose={onClose}>
      <IdBadge id={doc.id} />
      {!data ? (
        <Loader2 className="spin" />
      ) : (
        <div className="stack" style={{ gap: 8 }}>
          {data.chunks.map((c, i) => (
            <div key={c.id} className="hit">
              <div className="row small-text muted">
                <strong>#{i + 1}</strong>
                {c.meta.page && (
                  <span>{t("kb.page", { page: c.meta.page })}</span>
                )}
                {c.meta.heading && <span>§ {c.meta.heading}</span>}
              </div>
              {c.context && (
                <div className="hit-context">
                  <strong>{t("kb.context")}:</strong> {c.context}
                </div>
              )}
              <div className="hit-text">{c.text}</div>
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

function SearchTab({ kb }: { kb: KnowledgeBase }) {
  const { t } = useI18n();
  const toast = useToast();
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    if (!query.trim()) return;
    setBusy(true);
    try {
      setHits(await api.kb.search(kb.id, query));
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stack">
      <div className="row">
        <input
          value={query}
          placeholder={t("kb.searchPlaceholder")}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && run()}
        />
        <button
          className="primary"
          onClick={run}
          disabled={busy || !query.trim()}
        >
          {busy ? <Loader2 size={15} className="spin" /> : <Search size={15} />}
        </button>
      </div>
      {hits?.length === 0 && <div className="muted">{t("kb.noHits")}</div>}
      {hits?.map((h, i) => (
        <div key={h.chunk_id} className="hit">
          <div className="row wrap small-text">
            <strong>#{i + 1}</strong>
            <span>{h.filename ?? t("kb.kind.memory")}</span>
            {h.meta.page && (
              <span className="muted">
                {t("kb.page", { page: h.meta.page })}
              </span>
            )}
            {h.meta.heading && (
              <span className="muted">§ {h.meta.heading}</span>
            )}
            <div className="spacer" />
            {h.sources.map((s) => (
              <span key={s} className="badge">
                {s === "semantic"
                  ? t("kb.sourceSemantic")
                  : t("kb.sourceKeyword")}
              </span>
            ))}
            <span className="muted">{h.score.toFixed(4)}</span>
          </div>
          {h.context && (
            <div className="hit-context">
              <strong>{t("kb.context")}:</strong> {h.context}
            </div>
          )}
          <div className="hit-text">{h.text}</div>
        </div>
      ))}
    </div>
  );
}

function MemoriesTab({
  kb,
  onChange,
}: {
  kb: KnowledgeBase;
  onChange: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const { agents } = useData();
  const [items, setItems] = useState<Memory[] | null>(null);
  const [editing, setEditing] = useState<Memory | "new" | null>(null);
  const load = useCallback(
    async () => setItems(await api.kb.memories(kb.id)),
    [kb.id],
  );
  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="stack">
      <div className="row">
        <div className="spacer" />
        <button className="primary edit-only" onClick={() => setEditing("new")}>
          <Plus size={15} /> {t("kb.addMemory")}
        </button>
      </div>
      {items?.length === 0 && <div className="empty">{t("kb.noMemories")}</div>}
      {items?.map((m) => {
        const agent = m.meta.agent;
        const known = agents.find((a) => a.name === agent);
        return (
          <div key={m.id} className="hit">
            <div className="row wrap small-text muted">
              <span>{new Date(m.created_at).toLocaleString()}</span>
              <span>
                ·{" "}
                {agent
                  ? t("kb.byAgent", { agent: known?.name ?? agent })
                  : t("kb.manual")}
              </span>
              {(m.meta.tags ?? []).map((tag) => (
                <span key={tag} className="badge">
                  {tag}
                </span>
              ))}
              <div className="spacer" />
              <button
                className="small ghost edit-only"
                onClick={() => setEditing(m)}
              >
                <Pencil size={13} />
              </button>
              <button
                className="small ghost danger edit-only"
                onClick={async () => {
                  if (
                    !confirm(
                      t("common.confirmDelete", {
                        name: m.content.slice(0, 40),
                      }),
                    )
                  )
                    return;
                  await api.kb.removeMemory(kb.id, m.id);
                  await load();
                  onChange();
                }}
              >
                <Trash2 size={13} />
              </button>
            </div>
            <div className="hit-text">{m.content}</div>
          </div>
        );
      })}
      {editing && (
        <MemoryDialog
          memory={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSave={async (content, tags) => {
            try {
              if (editing === "new")
                await api.kb.addMemory(kb.id, content, tags);
              else await api.kb.editMemory(kb.id, editing.id, content, tags);
              setEditing(null);
              await load();
              onChange();
            } catch (e) {
              toast.error(e);
            }
          }}
        />
      )}
    </div>
  );
}

function MemoryDialog({
  memory,
  onClose,
  onSave,
}: {
  memory: Memory | null;
  onClose: () => void;
  onSave: (content: string, tags: string[]) => void;
}) {
  const { t } = useI18n();
  const [content, setContent] = useState(memory?.content ?? "");
  const [tags, setTags] = useState((memory?.meta.tags ?? []).join(", "));
  return (
    <Modal
      title={memory ? t("common.edit") : t("kb.addMemory")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            disabled={!content.trim()}
            onClick={() =>
              onSave(
                content,
                tags
                  .split(",")
                  .map((x) => x.trim())
                  .filter(Boolean),
              )
            }
          >
            {t("common.save")}
          </button>
        </>
      }
    >
      <div className="stack">
        <textarea
          autoFocus
          rows={5}
          value={content}
          placeholder={t("kb.memoryPlaceholder")}
          onChange={(e) => setContent(e.target.value)}
        />
        <Field label={t("kb.tags")}>
          <input value={tags} onChange={(e) => setTags(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}
