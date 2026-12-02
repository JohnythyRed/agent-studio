import {
  BookOpenCheck,
  Download,
  GitBranch,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Field,
  IdBadge,
  Markdown,
  Modal,
  Switch,
  useToast,
} from "../components/ui";
import {
  api,
  type SkillCandidate,
  type SkillDetail,
  type SkillInfo,
  type SkillInput,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";

type Tab = "mine" | "library" | "import";

/** Skills: instructions in the SKILL.md format that agents load only when a task needs them. */
export default function SkillsPage() {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const canEdit = can("skills", "edit");
  const [tab, setTab] = useState<Tab>("mine");
  const [skills, setSkills] = useState<SkillInfo[] | null>(null);
  const [editing, setEditing] = useState<SkillDetail | "new" | null>(null);
  const load = useCallback(
    () => api.skills.list().then(setSkills).catch(toast.error),
    [toast],
  );
  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>{t("skills.title")}</h1>
          <p className="subtitle">{t("skills.subtitle")}</p>
        </div>
        {canEdit && tab === "mine" && (
          <button className="primary" onClick={() => setEditing("new")}>
            <Plus size={16} /> {t("skills.new")}
          </button>
        )}
      </div>
      <div className="segmented" role="tablist" style={{ marginBottom: 16 }}>
        <button
          className={tab === "mine" ? "active" : ""}
          onClick={() => setTab("mine")}
        >
          {t("skills.tab.mine")} ({skills?.length ?? 0})
        </button>
        <button
          className={tab === "library" ? "active" : ""}
          onClick={() => setTab("library")}
        >
          {t("skills.tab.library")}
        </button>
        {canEdit && (
          <button
            className={tab === "import" ? "active" : ""}
            onClick={() => setTab("import")}
          >
            {t("skills.tab.import")}
          </button>
        )}
      </div>

      {tab === "mine" && skills && (
        <div className="stack">
          {skills.length === 0 && (
            <div className="card muted">{t("skills.empty")}</div>
          )}
          {skills.map((s) => (
            <div
              key={s.id}
              className={`card skill-card${s.enabled ? "" : " disabled"}`}
            >
              <div className="row wrap">
                <code className="skill-name">{s.name}</code>
                <span className="badge">v{s.version}</span>
                {s.user_invoked && (
                  <span className="badge">{t("skills.userInvoked")}</span>
                )}
                {!s.enabled && <span className="badge">{t("skills.off")}</span>}
                <SourceBadge s={s} />
                <div className="spacer" />
                <button
                  className="ghost small"
                  onClick={async () => {
                    try {
                      setEditing(await api.skills.get(s.id));
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  {canEdit ? <Pencil size={14} /> : <BookOpenCheck size={14} />}{" "}
                  {canEdit ? t("common.edit") : t("skills.read")}
                </button>
              </div>
              <p className="small-text" style={{ margin: "6px 0 0" }}>
                {s.description}
              </p>
              <div className="small-text muted" style={{ marginTop: 6 }}>
                {s.used_by.agents.length + s.used_by.rooms.length === 0
                  ? t("skills.unused")
                  : t("skills.usedBy", {
                      who: [
                        ...s.used_by.rooms.map(
                          (r) => `${t("skills.room")} ${r}`,
                        ),
                        ...s.used_by.agents,
                      ].join(", "),
                    })}
              </div>
            </div>
          ))}
        </div>
      )}
      {tab === "library" && <Library canEdit={canEdit} onChange={load} />}
      {tab === "import" && canEdit && (
        <Import
          onDone={() => {
            load();
            setTab("mine");
          }}
        />
      )}
      {editing && (
        <SkillEditor
          skill={editing === "new" ? null : editing}
          readOnly={!canEdit}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
    </div>
  );
}

function SourceBadge({ s }: { s: SkillInfo }) {
  const { t } = useI18n();
  const src = s.source || {};
  if (src.kind === "builtin")
    return (
      <span className="badge accent">
        {t("skills.fromLibrary", { who: src.author ?? "" })}
      </span>
    );
  if (src.kind === "github")
    return (
      <span className="badge">
        <GitBranch size={11} />{" "}
        {(src.url ?? "").replace("https://github.com/", "")}
      </span>
    );
  if (src.kind === "upload")
    return <span className="badge">{t("skills.uploaded")}</span>;
  return null;
}

function Library({
  canEdit,
  onChange,
}: {
  canEdit: boolean;
  onChange: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [data, setData] = useState<Awaited<
    ReturnType<typeof api.skills.library>
  > | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const load = useCallback(
    () => api.skills.library().then(setData).catch(toast.error),
    [toast],
  );
  useEffect(() => {
    load();
  }, [load]);
  if (!data) return null;
  const install = async (c: SkillCandidate) => {
    setBusy(c.name);
    try {
      await api.skills.installBuiltin(c.name);
      toast.ok(
        c.installed
          ? t("skills.updated", { name: c.name })
          : t("skills.added", { name: c.name }),
      );
      await load();
      onChange();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="stack">
      <p className="field-hint" style={{ marginTop: 0 }}>
        {t("skills.libraryHint", {
          who: data.source.author,
          license: data.source.license,
        })}{" "}
        <a href={data.source.url} target="_blank" rel="noreferrer">
          {data.source.url.replace("https://", "")}
        </a>
      </p>
      <div className="card-grid">
        {data.skills.map((c) => (
          <div key={c.name} className="card stack skill-card">
            <div className="row wrap">
              <code className="skill-name">{c.name}</code>
              {c.user_invoked && (
                <span className="badge">{t("skills.userInvoked")}</span>
              )}
              {c.installed && (
                <span className="badge ok">{t("skills.installed")}</span>
              )}
            </div>
            <p className="small-text" style={{ margin: 0 }}>
              {c.description}
            </p>
            {canEdit && (!c.installed || c.changed) && (
              <div className="row" style={{ marginTop: "auto" }}>
                <button
                  className={c.installed ? "small" : "primary small"}
                  disabled={busy === c.name}
                  onClick={() => install(c)}
                >
                  {c.installed ? (
                    <RefreshCw size={14} />
                  ) : (
                    <Download size={14} />
                  )}{" "}
                  {c.installed ? t("skills.update") : t("skills.add")}
                </button>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function Import({ onDone }: { onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [url, setUrl] = useState("");
  const [note, setNote] = useState(true);
  const [preview, setPreview] = useState<Awaited<
    ReturnType<typeof api.skills.previewImport>
  > | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };
  const report = (list: { name: string; created: boolean }[]) =>
    toast.ok(
      t("skills.imported", { names: list.map((s) => s.name).join(", ") }),
    );
  return (
    <div className="stack">
      <div className="card stack">
        <h3 className="row" style={{ margin: 0 }}>
          <GitBranch size={16} /> {t("skills.fromGithub")}
        </h3>
        <p className="field-hint" style={{ margin: 0 }}>
          {t("skills.githubHint")}
        </p>
        <div className="row wrap">
          <input
            id="skill-import-url"
            value={url}
            placeholder="mattpocock/skills  ·  https://github.com/owner/repo/tree/main/skills"
            onChange={(e) => setUrl(e.target.value)}
            style={{ flex: 1, minWidth: 240 }}
          />
          <button
            disabled={busy || url.trim().length < 3}
            onClick={() =>
              run(async () => {
                const p = await api.skills.previewImport(url.trim());
                setPreview(p);
                setPicked(
                  new Set(
                    p.skills.filter((s) => !s.installed).map((s) => s.name),
                  ),
                );
              })
            }
          >
            {t("skills.look")}
          </button>
        </div>
        {preview && (
          <div className="stack" style={{ gap: 6 }}>
            <div className="small-text muted">
              {t("skills.found", {
                count: preview.skills.length,
                repo: preview.repository,
              })}
            </div>
            {preview.skills.map((s) => (
              <label key={s.name} className="check skill-pick">
                <input
                  type="checkbox"
                  checked={picked.has(s.name)}
                  onChange={(e) =>
                    setPicked((cur) => {
                      const next = new Set(cur);
                      if (e.target.checked) next.add(s.name);
                      else next.delete(s.name);
                      return next;
                    })
                  }
                />
                <span>
                  <code>{s.name}</code>{" "}
                  {s.installed && (
                    <span className="badge ok">{t("skills.installed")}</span>
                  )}
                  <span className="small-text muted"> · {s.description}</span>
                </span>
              </label>
            ))}
          </div>
        )}
        <Switch
          checked={note}
          onChange={setNote}
          label={t("skills.languageNote")}
        />
        {preview && (
          <div>
            <button
              className="primary"
              disabled={busy || picked.size === 0}
              onClick={() =>
                run(async () => {
                  const r = await api.skills.importGithub(
                    url.trim(),
                    [...picked],
                    note,
                  );
                  report(r.skills);
                  onDone();
                })
              }
            >
              <Download size={15} />{" "}
              {t("skills.importN", { count: picked.size })}
            </button>
          </div>
        )}
      </div>
      <div className="card stack">
        <h3 className="row" style={{ margin: 0 }}>
          <Upload size={16} /> {t("skills.fromFile")}
        </h3>
        <p className="field-hint" style={{ margin: 0 }}>
          {t("skills.fileHint")}
        </p>
        <input
          ref={fileRef}
          type="file"
          accept=".md,.zip"
          hidden
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (!file) return;
            run(async () => {
              const r = await api.skills.upload(file, note);
              report(r.skills);
              onDone();
            });
          }}
        />
        <div>
          <button disabled={busy} onClick={() => fileRef.current?.click()}>
            <Upload size={15} /> {t("skills.chooseFile")}
          </button>
        </div>
      </div>
    </div>
  );
}

function SkillEditor({
  skill,
  readOnly,
  onClose,
  onSaved,
}: {
  skill: SkillDetail | null;
  readOnly: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<SkillInput>(() => ({
    name: skill?.name ?? "",
    description: skill?.description ?? "",
    body: skill?.body ?? "",
    files: skill?.file_contents ?? {},
    enabled: skill?.enabled ?? true,
    user_invoked: skill?.user_invoked ?? false,
  }));
  const [preview, setPreview] = useState(false);
  const [file, setFile] = useState<string | null>(null);
  const set = (p: Partial<SkillInput>) => setDraft((d) => ({ ...d, ...p }));
  const save = async () => {
    try {
      if (skill) await api.skills.update(skill.id, draft);
      else await api.skills.create(draft);
      toast.ok(t("common.saved"));
      onSaved();
    } catch (e) {
      toast.error(e);
    }
  };
  const files = Object.keys(draft.files ?? {}).sort();
  return (
    <Modal
      wide
      title={skill ? skill.name : t("skills.new")}
      onClose={onClose}
      footer={
        <>
          {skill && !readOnly && (
            <button
              className="danger"
              style={{ marginRight: "auto" }}
              onClick={async () => {
                if (
                  !window.confirm(
                    t("skills.deleteConfirm", { name: skill.name }),
                  )
                )
                  return;
                try {
                  await api.skills.remove(skill.id);
                  onSaved();
                } catch (e) {
                  toast.error(e);
                }
              }}
            >
              <Trash2 size={14} /> {t("common.delete")}
            </button>
          )}
          <button onClick={onClose}>
            {readOnly ? t("common.close") : t("common.cancel")}
          </button>
          {!readOnly && (
            <button
              className="primary"
              disabled={
                !draft.name.trim() ||
                !draft.description.trim() ||
                !draft.body.trim()
              }
              onClick={save}
            >
              {skill ? t("common.save") : t("common.create")}
            </button>
          )}
        </>
      }
    >
      <fieldset disabled={readOnly} className="plain-fieldset stack">
        {skill && (
          <div className="row wrap" style={{ gap: 8 }}>
            <IdBadge id={skill.id} />
            <span className="badge">v{skill.version}</span>
            <SourceBadge s={skill} />
          </div>
        )}
        <div className="grid-2">
          <Field label={t("skills.name")} hint={t("skills.nameHint")}>
            <input
              id="skill-name"
              className="mono"
              value={draft.name}
              onChange={(e) => set({ name: e.target.value })}
            />
          </Field>
          <Field
            label={t("common.description")}
            hint={t("skills.descriptionHint")}
          >
            <input
              id="skill-description"
              value={draft.description}
              onChange={(e) => set({ description: e.target.value })}
            />
          </Field>
        </div>
        <div className="row wrap" style={{ gap: 18 }}>
          <Switch
            checked={draft.enabled}
            onChange={(v) => set({ enabled: v })}
            label={t("skills.enabled")}
          />
          <Switch
            checked={draft.user_invoked}
            onChange={(v) => set({ user_invoked: v })}
            label={t("skills.userInvokedLabel")}
          />
        </div>
        <div className="row">
          <strong>{t("skills.body")}</strong>
          <div className="spacer" />
          <button
            type="button"
            className="ghost small"
            onClick={() => setPreview((p) => !p)}
          >
            {preview ? t("common.edit") : t("skills.preview")}
          </button>
        </div>
        {preview ? (
          <div className="card skill-preview">
            <Markdown text={draft.body} />
          </div>
        ) : (
          <textarea
            id="skill-body"
            className="mono"
            rows={16}
            value={draft.body}
            onChange={(e) => set({ body: e.target.value })}
          />
        )}
        {files.length > 0 && (
          <div className="stack" style={{ gap: 6 }}>
            <strong>{t("skills.files")}</strong>
            <div className="row wrap">
              {files.map((f) => (
                <button
                  key={f}
                  type="button"
                  className={`small${file === f ? " primary" : ""}`}
                  onClick={() => setFile(file === f ? null : f)}
                >
                  {f}
                </button>
              ))}
            </div>
            {file && (
              <textarea
                className="mono"
                rows={10}
                value={draft.files?.[file] ?? ""}
                onChange={(e) =>
                  set({
                    files: { ...(draft.files ?? {}), [file]: e.target.value },
                  })
                }
              />
            )}
          </div>
        )}
      </fieldset>
    </Modal>
  );
}
