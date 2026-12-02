import { History, Layers, Pencil, Plus, Search, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { PublishButton } from "../components/PublishButton";
import { Link } from "react-router-dom";
import { Field, IdBadge, Modal, Switch, useToast } from "../components/ui";
import {
  api,
  type PromptCategory,
  type PromptLibrary,
  type PromptSnippet,
  type PromptSnippetInput,
} from "../lib/api";
import { useI18n } from "../lib/i18n";
import { SortSelect } from "../components/SortSelect";
import { sortItems, useUiPrefs } from "../lib/uiprefs";

const fold = (s: string) =>
  s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();

/** The prompt library: pieces of system prompts by kind of agent; agents get them in the agent editor. */
export default function PromptsPage() {
  const { sortOf } = useUiPrefs();
  const { t } = useI18n();
  const toast = useToast();
  const [lib, setLib] = useState<PromptLibrary | null>(null);
  const [cat, setCat] = useState<string>("");
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<PromptSnippet | "new" | null>(null);
  const [category, setCategory] = useState<PromptCategory | "new" | null>(null);
  const load = useCallback(
    () => api.prompts.library().then(setLib).catch(toast.error),
    [toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);
  if (!lib) return null;
  const needle = fold(q.trim());
  const shown = sortItems(
    lib.prompts.filter(
      (p) =>
        (!cat || p.category_id === cat) &&
        (!needle ||
          [p.name, p.description, p.content].some((x) =>
            fold(x).includes(needle),
          )),
    ),
    sortOf("prompts", "az"),
    { id: (p) => p.id, name: (p) => p.name, updated: (p) => p.updated_at },
  );
  const catName = (id: string) =>
    lib.categories.find((c) => c.id === id)?.name ?? "?";
  return (
    <div className="page wide-page">
      <div className="page-header">
        <div>
          <h1>{t("prompts.title")}</h1>
          <p className="subtitle">{t("prompts.subtitle")}</p>
        </div>
        {lib.can_edit && (
          <div className="row wrap">
            <button onClick={() => setCategory("new")}>
              <Layers size={15} /> {t("prompts.newCategory")}
            </button>
            <button className="primary" onClick={() => setEditing("new")}>
              <Plus size={15} /> {t("prompts.new")}
            </button>
          </div>
        )}
      </div>
      <div className="prompts-layout">
        <div className="card prompts-cats">
          <button
            className={`list-item${cat === "" ? " active" : ""}`}
            onClick={() => setCat("")}
          >
            <span className="title">{t("prompts.all")}</span>
            <span className="badge">{lib.prompts.length}</span>
          </button>
          {lib.categories.map((c) => (
            <div key={c.id} className="row" style={{ gap: 2 }}>
              <button
                className={`list-item${cat === c.id ? " active" : ""}`}
                onClick={() => setCat(c.id)}
              >
                <span className="title">{c.name}</span>
                {c.universal && (
                  <span className="badge accent">{t("prompts.forAll")}</span>
                )}
                <span className="badge">{c.prompts}</span>
              </button>
              {lib.can_edit && (
                <button
                  className="ghost icon"
                  title={t("common.edit")}
                  onClick={() => setCategory(c)}
                >
                  <Pencil size={13} />
                </button>
              )}
            </div>
          ))}
        </div>
        <div className="stack">
          <div className="row" style={{ gap: 8 }}>
            <div className="search-input" style={{ flex: 1 }}>
              <Search size={15} />
              <input
                value={q}
                placeholder={t("prompts.search")}
                onChange={(e) => setQ(e.target.value)}
              />
            </div>
            <SortSelect
              list="prompts"
              modes={["az", "za", "updated"]}
              fallback="az"
            />
          </div>
          {shown.length === 0 && (
            <div className="muted">{t("prompts.none")}</div>
          )}
          <div className="card-grid">
            {shown.map((p) => (
              <button
                key={p.id}
                className="card prompt-card"
                onClick={() => setEditing(p)}
              >
                <div className="row">
                  <strong>{p.name}</strong>
                  <div className="spacer" />
                  <span className="badge">{catName(p.category_id)}</span>
                </div>
                {p.description && (
                  <div className="muted small-text">{p.description}</div>
                )}
                <div className="prompt-preview small-text">{p.content}</div>
                <div className="muted small-text">
                  v{p.version} · {t("prompts.usedBy", { n: p.used_by.length })}
                </div>
              </button>
            ))}
          </div>
        </div>
      </div>
      {editing && (
        <PromptDialog
          prompt={editing === "new" ? null : editing}
          lib={lib}
          defaultCategory={cat || lib.categories[0]?.id}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
      {category && (
        <CategoryDialog
          category={category === "new" ? null : category}
          onClose={() => setCategory(null)}
          onSaved={() => {
            setCategory(null);
            load();
          }}
        />
      )}
    </div>
  );
}

function PromptDialog({
  prompt,
  lib,
  defaultCategory,
  onClose,
  onSaved,
}: {
  prompt: PromptSnippet | null;
  lib: PromptLibrary;
  defaultCategory?: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<PromptSnippetInput>(
    prompt
      ? {
          category_id: prompt.category_id,
          name: prompt.name,
          description: prompt.description,
          content: prompt.content,
        }
      : {
          category_id: defaultCategory ?? "",
          name: "",
          description: "",
          content: "",
        },
  );
  const [versions, setVersions] = useState<Awaited<
    ReturnType<typeof api.prompts.versions>
  > | null>(null);
  const set = (p: Partial<PromptSnippetInput>) =>
    setDraft((d) => ({ ...d, ...p }));
  const save = async () => {
    try {
      if (prompt) await api.prompts.update(prompt.id, draft);
      else await api.prompts.create(draft);
      onSaved();
    } catch (e) {
      toast.error(e);
    }
  };
  const ro = !lib.can_edit;
  return (
    <Modal
      wide
      title={prompt ? prompt.name : t("prompts.new")}
      onClose={onClose}
      footer={
        <>
          {prompt && lib.can_edit && (
            <button
              className="danger"
              style={{ marginRight: "auto" }}
              onClick={async () => {
                if (
                  !confirm(
                    t("prompts.deleteConfirm", {
                      name: prompt.name,
                      n: prompt.used_by.length,
                    }),
                  )
                )
                  return;
                await api.prompts.remove(prompt.id).catch(toast.error);
                onSaved();
              }}
            >
              <Trash2 size={14} /> {t("common.delete")}
            </button>
          )}
          {prompt && <PublishButton kind="prompt" sourceId={prompt.id} />}
          <button onClick={onClose}>
            {ro ? t("common.close") : t("common.cancel")}
          </button>
          {!ro && (
            <button
              className="primary"
              disabled={!draft.name.trim() || !draft.category_id}
              onClick={save}
            >
              {prompt ? t("common.save") : t("common.create")}
            </button>
          )}
        </>
      }
    >
      <fieldset className="plain-fieldset stack" disabled={ro}>
        {prompt && <IdBadge id={prompt.id} />}
        <div className="grid-2">
          <Field label={t("common.name")}>
            <input
              autoFocus
              value={draft.name}
              onChange={(e) => set({ name: e.target.value })}
            />
          </Field>
          <Field label={t("prompts.category")} hint={t("prompts.categoryHint")}>
            <select
              value={draft.category_id}
              onChange={(e) => set({ category_id: e.target.value })}
            >
              {lib.categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                  {c.universal ? ` (${t("prompts.forAll")})` : ""}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <Field label={t("common.description")}>
          <input
            value={draft.description}
            onChange={(e) => set({ description: e.target.value })}
          />
        </Field>
        <Field label={t("prompts.content")} hint={t("prompts.contentHint")}>
          <textarea
            rows={12}
            value={draft.content}
            onChange={(e) => set({ content: e.target.value })}
          />
        </Field>
      </fieldset>
      {prompt && (
        <div className="stack" style={{ marginTop: 12 }}>
          <strong>
            {t("prompts.usedByTitle", { n: prompt.used_by.length })}
          </strong>
          {prompt.used_by.length === 0 && (
            <div className="muted small-text">{t("prompts.unused")}</div>
          )}
          <div className="row wrap" style={{ gap: 6 }}>
            {prompt.used_by.map((u) => (
              <Link
                key={u.agent_id}
                className="badge"
                to={`/rooms/${u.room_id}/team/${u.agent_id}`}
              >
                {u.agent} · {u.room}
              </Link>
            ))}
          </div>
          <details
            onToggle={(e) =>
              (e.target as HTMLDetailsElement).open &&
              !versions &&
              api.prompts.versions(prompt.id).then(setVersions)
            }
          >
            <summary>
              <History size={13} />{" "}
              {t("prompts.versions", { n: prompt.version })}
            </summary>
            {(versions ?? []).map((v) => (
              <div key={v.version} className="prompt-version">
                <div className="row small-text">
                  <strong>v{v.version}</strong>
                  <span className="muted">
                    {v.author || "—"} ·{" "}
                    {new Date(v.created_at).toLocaleString()}
                  </span>
                  <div className="spacer" />
                  {lib.can_edit && v.version !== prompt.version && (
                    <button
                      className="small"
                      onClick={() => set({ content: v.content, name: v.name })}
                    >
                      {t("prompts.useVersion")}
                    </button>
                  )}
                </div>
                <pre className="code-block">{v.content}</pre>
              </div>
            ))}
          </details>
        </div>
      )}
    </Modal>
  );
}

function CategoryDialog({
  category,
  onClose,
  onSaved,
}: {
  category: PromptCategory | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState({
    name: category?.name ?? "",
    description: category?.description ?? "",
    universal: category?.universal ?? false,
  });
  return (
    <Modal
      title={category ? category.name : t("prompts.newCategory")}
      onClose={onClose}
      footer={
        <>
          {category && (
            <button
              className="danger"
              style={{ marginRight: "auto" }}
              onClick={async () => {
                try {
                  await api.prompts.deleteCategory(category.id);
                  onSaved();
                } catch (e) {
                  toast.error(e);
                }
              }}
            >
              <Trash2 size={14} /> {t("common.delete")}
            </button>
          )}
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            disabled={!draft.name.trim()}
            onClick={async () => {
              try {
                if (category)
                  await api.prompts.updateCategory(category.id, draft);
                else await api.prompts.createCategory(draft);
                onSaved();
              } catch (e) {
                toast.error(e);
              }
            }}
          >
            {category ? t("common.save") : t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        <Field label={t("common.name")} hint={t("prompts.categoryNameHint")}>
          <input
            autoFocus
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
        </Field>
        <Field label={t("common.description")}>
          <input
            value={draft.description}
            onChange={(e) =>
              setDraft({ ...draft, description: e.target.value })
            }
          />
        </Field>
        <Switch
          checked={draft.universal}
          onChange={(v) => setDraft({ ...draft, universal: v })}
          label={t("prompts.universalSwitch")}
        />
      </div>
    </Modal>
  );
}
