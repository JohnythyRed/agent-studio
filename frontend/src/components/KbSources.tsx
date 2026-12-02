import {
  Cloud,
  FolderSync,
  Globe,
  Link2,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Rss,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import {
  api,
  type KBSource,
  type KBSourceInput,
  type KBSourceKind,
  type KnowledgeBase,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, Modal, Switch, useToast } from "./ui";

const KINDS: KBSourceKind[] = ["folder", "web", "rss", "gdrive"];
const ICONS: Record<KBSourceKind, ReactNode> = {
  folder: <FolderSync size={16} />,
  web: <Globe size={16} />,
  rss: <Rss size={16} />,
  gdrive: <Cloud size={16} />,
};
const INTERVALS = [0, 15, 60, 360, 1440, 10080];

type SyncInfo = { roots: string[]; oauth_callback: string };

function summary(s: KBSource): string {
  const c = s.config;
  if (s.kind === "folder") return String(c.path ?? "");
  if (s.kind === "web") {
    const urls = (c.urls as string[] | undefined) ?? [];
    return [
      urls[0],
      urls.length > 1 ? `+${urls.length - 1}` : "",
      c.sitemap ? `sitemap` : "",
    ]
      .filter(Boolean)
      .join(" ");
  }
  if (s.kind === "rss") return String(c.url ?? "");
  return `Drive: ${String(c.folder_id ?? "")}`;
}

async function connectGoogle(kbId: string, sourceId: string) {
  const { url } = await api.kb.oauthStart(kbId, sourceId);
  window.location.href = url;
}

/** Synced sources of a knowledge base: folder, web pages, RSS/Atom, Google Drive. */
export function SourcesTab({
  kb,
  onChange,
}: {
  kb: KnowledgeBase;
  onChange: () => void;
}) {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const canEdit = can("knowledge", "edit", kb.id);
  const [sources, setSources] = useState<KBSource[] | null>(null);
  const [info, setInfo] = useState<SyncInfo | null>(null);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<{
    kind: KBSourceKind;
    source: KBSource | null;
  } | null>(null);
  const [removing, setRemoving] = useState<KBSource | null>(null);

  const load = useCallback(
    async () => setSources(await api.kb.sources(kb.id)),
    [kb.id],
  );
  useEffect(() => {
    load().catch(toast.error);
    api.kb
      .syncInfo()
      .then(setInfo)
      .catch(() => {});
  }, [load, toast.error]);

  const syncing = sources?.some((s) => s.status === "syncing");
  useEffect(() => {
    if (!syncing) return;
    const timer = setInterval(() => {
      load().catch(() => {});
      onChange();
    }, 2000);
    return () => clearInterval(timer);
  }, [syncing, load, onChange]);

  const syncNow = async (s: KBSource) => {
    try {
      await api.kb.syncSource(kb.id, s.id);
      await load();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="stack">
      <div className="row">
        <p className="muted small-text" style={{ margin: 0 }}>
          {t("kbsrc.intro")}
        </p>
        <div className="spacer" />
        {canEdit && (
          <button className="primary" onClick={() => setAdding(true)}>
            <Plus size={15} /> {t("kbsrc.add")}
          </button>
        )}
      </div>
      {sources?.length === 0 && <div className="muted">{t("kbsrc.none")}</div>}
      {sources?.map((s) => (
        <div key={s.id} className="card kb-source">
          <div className="row">
            {ICONS[s.kind]}
            <strong>{s.name || t(`kbsrc.kind.${s.kind}` as I18nKey)}</strong>
            <span className="muted small-text kb-source-summary">
              {summary(s)}
            </span>
            <div className="spacer" />
            <span
              className={`badge ${{ ok: "ok", error: "danger", syncing: "accent", idle: "" }[s.status]}`}
            >
              {s.status === "syncing" && <Loader2 size={11} className="spin" />}{" "}
              {t(`kbsrc.status.${s.status}`)}
            </span>
            <span className="badge">
              {s.interval_minutes
                ? t("kbsrc.every", {
                    label: intervalLabel(t, s.interval_minutes),
                  })
                : t("kbsrc.manual")}
            </span>
            {!s.enabled && (
              <span className="badge warn">{t("kbsrc.disabled")}</span>
            )}
          </div>
          <div className="muted small-text" style={{ marginTop: 6 }}>
            {t("kbsrc.documents", { count: s.documents })}
            {s.last_sync_at && (
              <>
                {" · "}
                {t("kbsrc.lastSync")}:{" "}
                {new Date(s.last_sync_at).toLocaleString()}
                {" · "}
                {t("kbsrc.stats", {
                  added: s.stats.added ?? 0,
                  updated: s.stats.updated ?? 0,
                  removed: s.stats.removed ?? 0,
                  unchanged: s.stats.unchanged ?? 0,
                })}
                {s.stats.failed
                  ? ` · ${t("kbsrc.failed", { count: s.stats.failed })}`
                  : ""}
              </>
            )}
            {s.next_sync_at &&
              s.enabled &&
              ` · ${t("kbsrc.next")}: ${new Date(s.next_sync_at).toLocaleString()}`}
          </div>
          {s.last_error && (
            <div className="error-text small-text">{s.last_error}</div>
          )}
          {s.kind === "gdrive" && !s.connected && (
            <div className="notice small-text">
              {t("kbsrc.gdrive.notConnected")}
            </div>
          )}
          {canEdit && (
            <div className="row wrap" style={{ marginTop: 10 }}>
              <button
                className="small"
                disabled={s.status === "syncing"}
                onClick={() => syncNow(s)}
              >
                <RefreshCw size={13} /> {t("kbsrc.syncNow")}
              </button>
              {s.kind === "gdrive" && (
                <button
                  className="small"
                  onClick={() => connectGoogle(kb.id, s.id).catch(toast.error)}
                >
                  <Link2 size={13} />{" "}
                  {s.connected
                    ? t("kbsrc.gdrive.reconnect")
                    : t("kbsrc.gdrive.connect")}
                </button>
              )}
              <button
                className="small"
                onClick={() => setEditing({ kind: s.kind, source: s })}
              >
                <Pencil size={13} /> {t("common.edit")}
              </button>
              <button className="small danger" onClick={() => setRemoving(s)}>
                <Trash2 size={13} />
              </button>
            </div>
          )}
        </div>
      ))}

      {adding && (
        <Modal title={t("kbsrc.add")} onClose={() => setAdding(false)}>
          <div className="kb-source-kinds">
            {KINDS.map((k) => (
              <button
                key={k}
                className="kb-source-kind"
                onClick={() => {
                  setAdding(false);
                  setEditing({ kind: k, source: null });
                }}
              >
                {ICONS[k]}
                <strong>{t(`kbsrc.kind.${k}` as I18nKey)}</strong>
                <span className="muted small-text">
                  {t(`kbsrc.kindHint.${k}` as I18nKey)}
                </span>
              </button>
            ))}
          </div>
        </Modal>
      )}
      {editing && (
        <SourceDialog
          kb={kb}
          kind={editing.kind}
          source={editing.source}
          info={info}
          onClose={() => setEditing(null)}
          onSaved={async (saved, isNew) => {
            setEditing(null);
            await load();
            onChange();
            toast.ok(t("common.saved"));
            if (saved.kind === "gdrive" && !saved.connected && isNew) {
              await connectGoogle(kb.id, saved.id).catch(toast.error);
            }
          }}
        />
      )}
      {removing && (
        <Modal
          title={t("kbsrc.removeTitle")}
          onClose={() => setRemoving(null)}
          footer={
            <>
              <button onClick={() => setRemoving(null)}>
                {t("common.cancel")}
              </button>
              {[true, false].map((keep) => (
                <button
                  key={String(keep)}
                  className={keep ? "" : "danger"}
                  onClick={async () => {
                    try {
                      await api.kb.removeSource(kb.id, removing.id, keep);
                      setRemoving(null);
                      await load();
                      onChange();
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  {keep ? t("kbsrc.removeKeep") : t("kbsrc.removeAll")}
                </button>
              ))}
            </>
          }
        >
          <p>{t("kbsrc.removeText", { count: removing.documents })}</p>
        </Modal>
      )}
    </div>
  );
}

function intervalLabel(t: ReturnType<typeof useI18n>["t"], minutes: number) {
  if (minutes % 10080 === 0) return t("kbsrc.interval.week");
  if (minutes % 1440 === 0) return t("kbsrc.interval.day");
  if (minutes % 60 === 0) return t("kbsrc.interval.hours", { n: minutes / 60 });
  return t("kbsrc.interval.minutes", { n: minutes });
}

function SourceDialog({
  kb,
  kind,
  source,
  info,
  onClose,
  onSaved,
}: {
  kb: KnowledgeBase;
  kind: KBSourceKind;
  source: KBSource | null;
  info: SyncInfo | null;
  onClose: () => void;
  onSaved: (s: KBSource, isNew: boolean) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const defaults: Record<KBSourceKind, Record<string, unknown>> = {
    folder: { path: "", recursive: true, patterns: [], delete_missing: true },
    web: {
      urls: [],
      sitemap: "",
      crawl: false,
      max_pages: 50,
      delete_missing: true,
    },
    rss: { url: "", max_items: 50, full_page: false, delete_missing: false },
    gdrive: {
      folder_id: "",
      client_id: "",
      recursive: true,
      delete_missing: true,
    },
  };
  const [name, setName] = useState(source?.name ?? "");
  const [interval, setEvery] = useState(
    source?.interval_minutes ?? (kind === "folder" ? 60 : 1440),
  );
  const [enabled, setEnabled] = useState(source?.enabled ?? true);
  const [config, setConfig] = useState<Record<string, unknown>>({
    ...defaults[kind],
    ...(source?.config ?? {}),
  });
  const [clientSecret, setClientSecret] = useState("");
  const [saving, setSaving] = useState(false);
  const set = (patch: Record<string, unknown>) =>
    setConfig((c) => ({ ...c, ...patch }));
  const str = (k: string) => String(config[k] ?? "");
  const bool = (k: string) => Boolean(config[k]);
  const lines = (k: string) =>
    ((config[k] as string[] | undefined) ?? []).join("\n");
  const redirect = `${window.location.origin}${info?.oauth_callback ?? "/api/kb/oauth/google/callback"}`;
  const intervals = INTERVALS.includes(interval)
    ? INTERVALS
    : [...INTERVALS, interval];

  const save = async () => {
    setSaving(true);
    const body: KBSourceInput = {
      kind,
      name,
      config,
      interval_minutes: interval || null,
      enabled,
      client_secret: kind === "gdrive" && clientSecret ? clientSecret : null,
    };
    try {
      const saved = source
        ? await api.kb.updateSource(kb.id, source.id, body)
        : await api.kb.createSource(kb.id, body);
      onSaved(saved, !source);
    } catch (e) {
      toast.error(e);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      wide={kind === "gdrive"}
      title={`${t(`kbsrc.kind.${kind}` as I18nKey)}${source ? ` – ${source.name || summary(source)}` : ""}`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" disabled={saving} onClick={save}>
            {saving && <Loader2 size={14} className="spin" />}{" "}
            {kind === "gdrive" && !source
              ? t("kbsrc.gdrive.saveConnect")
              : t("common.save")}
          </button>
        </>
      }
    >
      <div className="stack">
        <Field label={t("kbsrc.name")}>
          <input
            value={name}
            placeholder={t(`kbsrc.kind.${kind}` as I18nKey)}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>

        {kind === "folder" && (
          <>
            <Field
              label={t("kbsrc.folder.path")}
              hint={t("kbsrc.folder.pathHint", {
                roots: info?.roots.join(", ") ?? "…",
              })}
            >
              <input
                value={str("path")}
                placeholder="manuals"
                onChange={(e) => set({ path: e.target.value })}
              />
            </Field>
            <Field
              label={t("kbsrc.folder.patterns")}
              hint={t("kbsrc.folder.patternsHint")}
            >
              <input
                value={((config.patterns as string[] | undefined) ?? []).join(
                  ", ",
                )}
                placeholder="*.md, docs/*.pdf"
                onChange={(e) =>
                  set({
                    patterns: e.target.value
                      .split(",")
                      .map((p) => p.trim())
                      .filter(Boolean),
                  })
                }
              />
            </Field>
            <Switch
              checked={bool("recursive")}
              onChange={(v) => set({ recursive: v })}
              label={t("kbsrc.recursive")}
            />
          </>
        )}

        {kind === "web" && (
          <>
            <Field label={t("kbsrc.web.urls")} hint={t("kbsrc.web.urlsHint")}>
              <textarea
                rows={4}
                value={lines("urls")}
                placeholder="https://example.com/docs/"
                onChange={(e) =>
                  set({
                    urls: e.target.value
                      .split("\n")
                      .map((u) => u.trim())
                      .filter(Boolean),
                  })
                }
              />
            </Field>
            <Field
              label={t("kbsrc.web.sitemap")}
              hint={t("kbsrc.web.sitemapHint")}
            >
              <input
                value={str("sitemap")}
                placeholder="https://example.com/sitemap.xml"
                onChange={(e) => set({ sitemap: e.target.value })}
              />
            </Field>
            <Switch
              checked={bool("crawl")}
              onChange={(v) => set({ crawl: v })}
              label={t("kbsrc.web.crawl")}
            />
            <Field label={t("kbsrc.web.maxPages")}>
              <input
                type="number"
                min={1}
                max={500}
                value={Number(config.max_pages ?? 50)}
                onChange={(e) => set({ max_pages: Number(e.target.value) })}
              />
            </Field>
          </>
        )}

        {kind === "rss" && (
          <>
            <Field label={t("kbsrc.rss.url")}>
              <input
                value={str("url")}
                placeholder="https://example.com/feed.xml"
                onChange={(e) => set({ url: e.target.value })}
              />
            </Field>
            <Field label={t("kbsrc.rss.maxItems")}>
              <input
                type="number"
                min={1}
                max={500}
                value={Number(config.max_items ?? 50)}
                onChange={(e) => set({ max_items: Number(e.target.value) })}
              />
            </Field>
            <Switch
              checked={bool("full_page")}
              onChange={(v) => set({ full_page: v })}
              label={t("kbsrc.rss.fullPage")}
            />
          </>
        )}

        {kind === "gdrive" && (
          <>
            <div className="notice small-text gdrive-guide">
              <strong>{t("kbsrc.gdrive.guideTitle")}</strong>
              <ol>
                <li>
                  {t("kbsrc.gdrive.step1")}{" "}
                  <a
                    href="https://console.cloud.google.com/projectcreate"
                    target="_blank"
                    rel="noreferrer"
                  >
                    console.cloud.google.com
                  </a>
                </li>
                <li>
                  {t("kbsrc.gdrive.step2")}{" "}
                  <a
                    href="https://console.cloud.google.com/apis/library/drive.googleapis.com"
                    target="_blank"
                    rel="noreferrer"
                  >
                    Google Drive API
                  </a>
                </li>
                <li>{t("kbsrc.gdrive.step3")}</li>
                <li>
                  {t("kbsrc.gdrive.step4")}
                  <code
                    className="copyable"
                    onClick={() => navigator.clipboard?.writeText(redirect)}
                  >
                    {redirect}
                  </code>
                </li>
                <li>{t("kbsrc.gdrive.step5")}</li>
                <li>{t("kbsrc.gdrive.step6")}</li>
              </ol>
            </div>
            <Field label={t("kbsrc.gdrive.clientId")}>
              <input
                value={str("client_id")}
                placeholder="1234567890-abc.apps.googleusercontent.com"
                onChange={(e) => set({ client_id: e.target.value })}
              />
            </Field>
            <Field
              label={t("kbsrc.gdrive.clientSecret")}
              hint={
                source?.has_client_secret
                  ? t("kbsrc.gdrive.secretKept")
                  : undefined
              }
            >
              <input
                type="password"
                autoComplete="off"
                value={clientSecret}
                placeholder={
                  source?.has_client_secret ? "••••••••" : "GOCSPX-…"
                }
                onChange={(e) => setClientSecret(e.target.value)}
              />
            </Field>
            <Field
              label={t("kbsrc.gdrive.folder")}
              hint={t("kbsrc.gdrive.folderHint")}
            >
              <input
                value={str("folder_id")}
                placeholder="https://drive.google.com/drive/folders/…"
                onChange={(e) => set({ folder_id: e.target.value })}
              />
            </Field>
            <Switch
              checked={bool("recursive")}
              onChange={(v) => set({ recursive: v })}
              label={t("kbsrc.recursive")}
            />
          </>
        )}

        <Switch
          checked={bool("delete_missing")}
          onChange={(v) => set({ delete_missing: v })}
          label={t("kbsrc.deleteMissing")}
        />
        <div className="row wrap">
          <Field label={t("kbsrc.interval")}>
            <select
              value={interval}
              onChange={(e) => setEvery(Number(e.target.value))}
            >
              {intervals.map((m) => (
                <option key={m} value={m}>
                  {m ? intervalLabel(t, m) : t("kbsrc.manual")}
                </option>
              ))}
            </select>
          </Field>
          <Switch
            checked={enabled}
            onChange={setEnabled}
            label={t("kbsrc.enabled")}
          />
        </div>
      </div>
    </Modal>
  );
}
