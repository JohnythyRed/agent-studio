import {
  Code2,
  Globe,
  History,
  Play,
  Plus,
  Trash2,
  Wrench,
} from "lucide-react";
import { useEffect, useState } from "react";
import { GuideEmpty } from "../components/GuideEmpty";
import { PublishButton } from "../components/PublishButton";
import { Link } from "react-router-dom";
import { Field, IdBadge, Modal, Switch, useToast } from "../components/ui";
import { VersionHistory } from "../components/AgentVersions";
import {
  api,
  type CustomParamType,
  type CustomToolInfo,
  type CustomToolInput,
  type CustomToolParam,
  type NameValue,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";
import { SortSelect } from "../components/SortSelect";
import { sortItems, useUiPrefs } from "../lib/uiprefs";

const TYPES: CustomParamType[] = [
  "string",
  "number",
  "integer",
  "boolean",
  "array",
];
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"] as const;
const PY_TEMPLATE = `def run(args):
    # args = the inputs the agent sent, e.g. args["text"]
    # Return anything JSON-friendly; print() goes to the log.
    text = args.get("text", "")
    return {"words": len(text.split())}
`;

function blank(kind: "http" | "python"): CustomToolInput {
  return kind === "http"
    ? {
        name: "",
        label: "",
        description: "",
        kind,
        params: [
          { name: "query", type: "string", required: true, description: "" },
        ],
        config: {
          method: "GET",
          url: "https://",
          query: [],
          headers: [],
          body_type: "none",
          body: "",
          form: [],
        },
        requires_approval: false,
        allow_private: false,
        enabled: true,
      }
    : {
        name: "",
        label: "",
        description: "",
        kind,
        params: [
          { name: "text", type: "string", required: true, description: "" },
        ],
        config: { code: PY_TEMPLATE, timeout: 30 },
        requires_approval: false,
        allow_private: false,
        enabled: true,
      };
}

/** Tools without code: HTTP request templates and Python functions in the sandbox, shared by agents. */
export default function CustomToolsPage() {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const [tools, setTools] = useState<CustomToolInfo[]>([]);
  const [editing, setEditing] = useState<
    CustomToolInfo | CustomToolInput | null
  >(null);
  const load = () => api.customTools.list().then(setTools).catch(toast.error);
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const mayCreate = can("custom_tools", "edit");
  const { sortOf } = useUiPrefs();
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="row">
            <Wrench size={22} /> {t("ctool.title")}
          </h1>
          <p className="subtitle">{t("ctool.subtitle")}</p>
        </div>
        {mayCreate && (
          <div className="row" style={{ gap: 8 }}>
            <button onClick={() => setEditing(blank("python"))}>
              <Code2 size={15} /> {t("ctool.newPython")}
            </button>
            <button
              className="primary"
              onClick={() => setEditing(blank("http"))}
            >
              <Globe size={15} /> {t("ctool.newHttp")}
            </button>
          </div>
        )}
      </div>
      {tools.length === 0 && (
        <GuideEmpty topic="tools">
          <div className="card muted">{t("ctool.empty")}</div>
        </GuideEmpty>
      )}
      {tools.length > 1 && (
        <div className="row" style={{ marginBottom: 10 }}>
          <SortSelect
            list="tools"
            modes={["az", "za", "updated"]}
            fallback="az"
          />
        </div>
      )}
      <div className="card-grid">
        {sortItems(tools, sortOf("tools", "az"), {
          id: (x) => x.id,
          name: (x) => x.label || x.name,
          updated: (x) => x.updated_at,
        }).map((tool) => (
          <button
            key={tool.id}
            className="card prompt-card"
            onClick={() =>
              api.customTools.get(tool.id).then(setEditing).catch(toast.error)
            }
          >
            <div className="row" style={{ gap: 6 }}>
              {tool.kind === "http" ? <Globe size={15} /> : <Code2 size={15} />}
              <strong className="truncate">{tool.label || tool.name}</strong>
              <div className="spacer" />
              {!tool.enabled && (
                <span className="badge">{t("ctool.disabled")}</span>
              )}
              <span className="badge">
                {tool.kind === "http" ? "HTTP" : "Python"}
              </span>
            </div>
            <code className="muted small-text">{tool.name}</code>
            <div className="muted small-text prompt-preview">
              {tool.description}
            </div>
          </button>
        ))}
      </div>
      {editing && (
        <ToolEditor
          initial={editing}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            setEditing(saved);
            load();
          }}
          onDeleted={() => {
            setEditing(null);
            load();
          }}
        />
      )}
    </div>
  );
}

function ToolEditor({
  initial,
  onClose,
  onSaved,
  onDeleted,
}: {
  initial: CustomToolInfo | CustomToolInput;
  onClose: () => void;
  onSaved: (t: CustomToolInfo) => void;
  onDeleted: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const saved = "id" in initial ? initial : null;
  const readOnly = !!saved && !saved.can_edit;
  const [draft, setDraft] = useState<CustomToolInput>(() => {
    const {
      name,
      label,
      description,
      kind,
      params,
      config,
      requires_approval,
      allow_private,
      enabled,
    } = initial;
    return {
      name,
      label,
      description,
      kind,
      params,
      config,
      requires_approval,
      allow_private,
      enabled,
    };
  });
  const [secretNames, setSecretNames] = useState<string[]>(
    saved?.secret_names ?? [],
  );
  const [history, setHistory] = useState(false);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [newSecret, setNewSecret] = useState("");
  // Names added in this dialog (their value is typed next) and saved ones marked for removal.
  const [added, setAdded] = useState<string[]>([]);
  const removed = secretNames.filter((n) => secrets[n] === "");
  const secretRows = [...new Set([...secretNames, ...added])].filter(
    (n) => !removed.includes(n),
  );
  const set = (p: Partial<CustomToolInput>) =>
    setDraft((d) => ({ ...d, ...p }));
  const cfg = draft.config;
  const setCfg = (p: Partial<CustomToolInput["config"]>) =>
    set({ config: { ...cfg, ...p } });

  const save = async () => {
    try {
      // Only typed values go out; "" removes a saved secret.
      const send = Object.fromEntries(
        Object.entries(secrets).filter(
          ([n, v]) => v !== "" || secretNames.includes(n),
        ),
      );
      const body = {
        ...draft,
        ...(Object.keys(send).length ? { secrets: send } : {}),
      };
      const out = saved
        ? await api.customTools.update(saved.id, body)
        : await api.customTools.create(body);
      setSecrets({});
      setAdded([]);
      setSecretNames(out.secret_names);
      toast.ok(t("common.saved"));
      onSaved(out);
    } catch (e) {
      toast.error(e);
    }
  };
  const placeholders = [
    ...draft.params.filter((p) => p.name).map((p) => `{{${p.name}}}`),
    ...secretRows.map((n) => `{{secret.${n}}}`),
  ];

  return (
    <Modal
      wide
      title={
        saved
          ? draft.label || draft.name
          : draft.kind === "http"
            ? t("ctool.newHttp")
            : t("ctool.newPython")
      }
      onClose={onClose}
      footer={
        <>
          {saved?.can_edit && (
            <button
              className="danger"
              style={{ marginRight: "auto" }}
              onClick={async () => {
                if (!confirm(t("common.confirmDelete", { name: draft.name })))
                  return;
                await api.customTools.remove(saved.id).catch(toast.error);
                onDeleted();
              }}
            >
              <Trash2 size={15} /> {t("common.delete")}
            </button>
          )}
          {saved && <PublishButton kind="custom_tool" sourceId={saved.id} />}
          <button onClick={onClose}>{t("common.cancel")}</button>
          {!readOnly && (
            <button
              className="primary"
              onClick={save}
              disabled={!draft.name.trim()}
            >
              {saved ? t("common.save") : t("common.create")}
            </button>
          )}
        </>
      }
    >
      <fieldset disabled={readOnly} className="plain-fieldset stack">
        {saved && (
          <div className="row wrap" style={{ gap: 8 }}>
            <IdBadge id={saved.id} />
            <button
              type="button"
              className="badge version-badge"
              onClick={() => setHistory(true)}
            >
              <History size={11} /> v{saved.version}
            </button>
          </div>
        )}
        {history && saved && (
          <VersionHistory
            kind="custom_tool"
            title={t("versions.toolTitle")}
            firstNote={t("versions.firstToolVersion")}
            source={api.history.customTool(saved.id)}
            canRestore={!!saved.can_edit}
            onClose={() => setHistory(false)}
            onRestored={async () => {
              setHistory(false);
              onSaved(await api.customTools.get(saved.id));
            }}
          />
        )}
        <div className="grid-2">
          <Field label={t("ctool.name")} hint={t("ctool.nameHint")}>
            <input
              className="mono"
              value={draft.name}
              placeholder="find_customer"
              onChange={(e) =>
                set({
                  name: e.target.value
                    .toLowerCase()
                    .replace(/[^a-z0-9_]/g, "_"),
                })
              }
            />
          </Field>
          <Field label={t("ctool.label")}>
            <input
              value={draft.label}
              onChange={(e) => set({ label: e.target.value })}
            />
          </Field>
        </div>
        <Field label={t("ctool.description")} hint={t("ctool.descriptionHint")}>
          <textarea
            rows={3}
            value={draft.description}
            onChange={(e) => set({ description: e.target.value })}
          />
        </Field>

        <ParamsEditor
          params={draft.params}
          onChange={(params) => set({ params })}
        />

        {draft.kind === "http" ? (
          <div className="stack ctool-section">
            <h3 className="row">
              <Globe size={16} /> {t("ctool.request")}
            </h3>
            <div className="row" style={{ gap: 8 }}>
              <select
                style={{ width: "auto" }}
                value={cfg.method ?? "GET"}
                onChange={(e) =>
                  setCfg({ method: e.target.value as (typeof METHODS)[number] })
                }
              >
                {METHODS.map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </select>
              <input
                className="mono"
                style={{ flex: 1 }}
                value={cfg.url ?? ""}
                placeholder="https://api.example.com/customers/{{id}}"
                onChange={(e) => setCfg({ url: e.target.value })}
              />
            </div>
            <p className="field-hint">{t("ctool.urlHint")}</p>
            <Rows
              label={t("ctool.query")}
              rows={cfg.query ?? []}
              onChange={(query) => setCfg({ query })}
            />
            <Rows
              label={t("ctool.headers")}
              rows={cfg.headers ?? []}
              onChange={(headers) => setCfg({ headers })}
            />
            {cfg.method !== "GET" && (
              <>
                <Field label={t("ctool.bodyType")}>
                  <select
                    value={cfg.body_type ?? "none"}
                    onChange={(e) =>
                      setCfg({
                        body_type: e.target.value as
                          | "none"
                          | "json"
                          | "form"
                          | "text",
                      })
                    }
                  >
                    {(["none", "json", "form", "text"] as const).map((b) => (
                      <option key={b} value={b}>
                        {t(`ctool.body.${b}` as I18nKey)}
                      </option>
                    ))}
                  </select>
                </Field>
                {cfg.body_type === "form" ? (
                  <Rows
                    label={t("ctool.form")}
                    rows={cfg.form ?? []}
                    onChange={(form) => setCfg({ form })}
                  />
                ) : (
                  cfg.body_type &&
                  cfg.body_type !== "none" && (
                    <Field
                      label={t("ctool.body")}
                      hint={
                        cfg.body_type === "json"
                          ? t("ctool.bodyJsonHint")
                          : undefined
                      }
                    >
                      <textarea
                        className="mono"
                        rows={6}
                        value={cfg.body ?? ""}
                        placeholder={
                          cfg.body_type === "json"
                            ? '{"name": "{{name}}", "count": "{{count}}"}'
                            : ""
                        }
                        onChange={(e) => setCfg({ body: e.target.value })}
                      />
                    </Field>
                  )
                )}
              </>
            )}
            <div className="grid-3">
              <Field
                label={t("ctool.resultPath")}
                hint={t("ctool.resultPathHint")}
              >
                <input
                  className="mono"
                  value={cfg.result_path ?? ""}
                  placeholder="data.items"
                  onChange={(e) => setCfg({ result_path: e.target.value })}
                />
              </Field>
              <Field label={t("ctool.timeout")}>
                <input
                  type="number"
                  min={1}
                  max={60}
                  value={cfg.timeout ?? 20}
                  onChange={(e) => setCfg({ timeout: Number(e.target.value) })}
                />
              </Field>
              <Field label={t("ctool.maxChars")}>
                <input
                  type="number"
                  min={500}
                  max={100000}
                  value={cfg.max_chars ?? 20000}
                  onChange={(e) =>
                    setCfg({ max_chars: Number(e.target.value) })
                  }
                />
              </Field>
            </div>

            <div className="stack" style={{ gap: 6 }}>
              <strong className="small-text">{t("ctool.secrets")}</strong>
              <p className="field-hint">{t("ctool.secretsHint")}</p>
              {secretRows.map((name) => (
                <div key={name} className="row" style={{ gap: 6 }}>
                  <code style={{ minWidth: 140 }}>{`{{secret.${name}}}`}</code>
                  <input
                    type="password"
                    autoComplete="new-password"
                    style={{ flex: 1 }}
                    placeholder={
                      secretNames.includes(name)
                        ? t("ctool.secretKept")
                        : t("ctool.secretValue")
                    }
                    value={secrets[name] ?? ""}
                    onChange={(e) =>
                      setSecrets((s) => ({ ...s, [name]: e.target.value }))
                    }
                  />
                  <button
                    type="button"
                    className="icon-btn"
                    title={t("common.delete")}
                    onClick={() => {
                      setAdded((a) => a.filter((n) => n !== name));
                      setSecrets((s) => {
                        const { [name]: _drop, ...rest } = s;
                        return secretNames.includes(name)
                          ? { ...rest, [name]: "" }
                          : rest;
                      });
                    }}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ))}
              <div className="row" style={{ gap: 6 }}>
                <input
                  className="mono"
                  style={{ maxWidth: 240 }}
                  placeholder={t("ctool.secretName")}
                  value={newSecret}
                  onChange={(e) =>
                    setNewSecret(e.target.value.replace(/[^A-Za-z0-9_]/g, "_"))
                  }
                />
                <button
                  type="button"
                  disabled={!newSecret}
                  onClick={() => {
                    setAdded((a) => [...a, newSecret]);
                    setSecrets((s) => {
                      const { [newSecret]: _drop, ...rest } = s;
                      return rest;
                    });
                    setNewSecret("");
                  }}
                >
                  <Plus size={15} /> {t("ctool.addSecret")}
                </button>
              </div>
            </div>
            <div>
              <Switch
                checked={draft.allow_private}
                onChange={(v) => set({ allow_private: v })}
                label={t("ctool.allowPrivate")}
              />
              <div className="field-hint">{t("ctool.allowPrivateHint")}</div>
            </div>
          </div>
        ) : (
          <div className="stack ctool-section">
            <h3 className="row">
              <Code2 size={16} /> {t("ctool.code")}
            </h3>
            <p className="field-hint">{t("ctool.codeHint")}</p>
            <textarea
              className="mono code-input"
              rows={14}
              spellCheck={false}
              value={cfg.code ?? ""}
              onChange={(e) => setCfg({ code: e.target.value })}
            />
            <Field label={t("ctool.timeout")}>
              <input
                type="number"
                min={1}
                max={120}
                value={cfg.timeout ?? 30}
                onChange={(e) => setCfg({ timeout: Number(e.target.value) })}
                style={{ maxWidth: 140 }}
              />
            </Field>
          </div>
        )}

        {placeholders.length > 0 && draft.kind === "http" && (
          <p className="field-hint">
            {t("ctool.available")}{" "}
            {placeholders.map((p) => (
              <code key={p} style={{ marginRight: 6 }}>
                {p}
              </code>
            ))}
          </p>
        )}

        <Switch
          checked={draft.requires_approval}
          onChange={(v) => set({ requires_approval: v })}
          label={t("ctool.approval")}
        />
        <Switch
          checked={draft.enabled}
          onChange={(v) => set({ enabled: v })}
          label={t("ctool.enabled")}
        />
      </fieldset>

      {saved && !readOnly && <TestPanel tool={saved} />}
      {saved?.used_by && (
        <div className="stack" style={{ gap: 4, marginTop: 12 }}>
          <strong className="small-text">{t("ctool.usedBy")}</strong>
          {saved.used_by.length === 0 && (
            <span className="muted small-text">{t("ctool.unused")}</span>
          )}
          {saved.used_by.map((u) => (
            <Link
              key={u.agent_id}
              to={`/rooms/${u.room_id}/team`}
              className="small-text"
            >
              {u.agent_name} · {u.room_name}
            </Link>
          ))}
        </div>
      )}
    </Modal>
  );
}

function ParamsEditor({
  params,
  onChange,
}: {
  params: CustomToolParam[];
  onChange: (p: CustomToolParam[]) => void;
}) {
  const { t } = useI18n();
  const upd = (i: number, p: Partial<CustomToolParam>) =>
    onChange(params.map((x, j) => (j === i ? { ...x, ...p } : x)));
  return (
    <div className="stack ctool-section" style={{ gap: 6 }}>
      <h3 style={{ margin: 0 }}>{t("ctool.inputs")}</h3>
      <p className="field-hint">{t("ctool.inputsHint")}</p>
      {params.map((p, i) => (
        <div key={i} className="ctool-param">
          <input
            className="mono"
            placeholder={t("ctool.inputName")}
            value={p.name}
            onChange={(e) =>
              upd(i, { name: e.target.value.replace(/[^A-Za-z0-9_]/g, "_") })
            }
          />
          <select
            value={p.type}
            onChange={(e) =>
              upd(i, { type: e.target.value as CustomParamType })
            }
          >
            {TYPES.map((x) => (
              <option key={x} value={x}>
                {t(`ctool.type.${x}` as I18nKey)}
              </option>
            ))}
          </select>
          <input
            placeholder={t("ctool.inputDescription")}
            value={p.description ?? ""}
            onChange={(e) => upd(i, { description: e.target.value })}
          />
          {p.type === "string" ? (
            <input
              placeholder={t("ctool.choices")}
              value={(p.enum ?? []).join(", ")}
              onChange={(e) =>
                upd(i, {
                  enum: e.target.value.split(",").map((x) => x.trimStart()),
                })
              }
            />
          ) : (
            <span />
          )}
          <label className="check small-text">
            <input
              type="checkbox"
              checked={!!p.required}
              onChange={(e) => upd(i, { required: e.target.checked })}
            />
            {t("ttpl.required")}
          </label>
          <button
            type="button"
            className="icon-btn"
            onClick={() => onChange(params.filter((_, j) => j !== i))}
          >
            <Trash2 size={14} />
          </button>
        </div>
      ))}
      <div>
        <button
          type="button"
          onClick={() =>
            onChange([...params, { name: "", type: "string", description: "" }])
          }
        >
          <Plus size={15} /> {t("ctool.addInput")}
        </button>
      </div>
    </div>
  );
}

function Rows({
  label,
  rows,
  onChange,
}: {
  label: string;
  rows: NameValue[];
  onChange: (r: NameValue[]) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="stack" style={{ gap: 4 }}>
      <strong className="small-text">{label}</strong>
      {rows.map((r, i) => (
        <div key={i} className="row" style={{ gap: 6 }}>
          <input
            className="mono"
            style={{ maxWidth: 200 }}
            placeholder={t("ctool.rowName")}
            value={r.name}
            onChange={(e) =>
              onChange(
                rows.map((x, j) =>
                  j === i ? { ...x, name: e.target.value } : x,
                ),
              )
            }
          />
          <input
            className="mono"
            style={{ flex: 1 }}
            placeholder={t("ctool.rowValue")}
            value={r.value}
            onChange={(e) =>
              onChange(
                rows.map((x, j) =>
                  j === i ? { ...x, value: e.target.value } : x,
                ),
              )
            }
          />
          <button
            type="button"
            className="icon-btn"
            onClick={() => onChange(rows.filter((_, j) => j !== i))}
          >
            <Trash2 size={14} />
          </button>
        </div>
      ))}
      <div>
        <button
          type="button"
          className="small"
          onClick={() => onChange([...rows, { name: "", value: "" }])}
        >
          <Plus size={13} /> {t("ctool.addRow")}
        </button>
      </div>
    </div>
  );
}

/** Runs the saved version once with sample inputs. */
function TestPanel({ tool }: { tool: CustomToolInfo }) {
  const { t } = useI18n();
  const toast = useToast();
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [result, setResult] = useState<{ ok: boolean; result: string } | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const run = async () => {
    const args: Record<string, unknown> = {};
    for (const p of tool.params) {
      const v = values[p.name];
      if (v === undefined || v === "") continue;
      if (p.type === "number" || p.type === "integer") args[p.name] = Number(v);
      else if (p.type === "boolean") args[p.name] = !!v;
      else if (p.type === "array")
        args[p.name] = String(v)
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean);
      else args[p.name] = v;
    }
    setBusy(true);
    try {
      setResult(await api.customTools.test(tool.id, args));
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="card stack ctool-test" style={{ marginTop: 14 }}>
      <h3 className="row" style={{ margin: 0 }}>
        <Play size={16} /> {t("ctool.test")}
      </h3>
      <p className="field-hint">{t("ctool.testHint")}</p>
      <div className="grid-2">
        {tool.params.map((p) =>
          p.type === "boolean" ? (
            <Switch
              key={p.name}
              checked={!!values[p.name]}
              onChange={(v) => setValues((x) => ({ ...x, [p.name]: v }))}
              label={p.name}
            />
          ) : (
            <Field
              key={p.name}
              label={`${p.name}${p.required ? " *" : ""}`}
              hint={p.description || undefined}
            >
              {p.enum?.length ? (
                <select
                  value={String(values[p.name] ?? "")}
                  onChange={(e) =>
                    setValues((x) => ({ ...x, [p.name]: e.target.value }))
                  }
                >
                  <option value="">–</option>
                  {p.enum.map((o) => (
                    <option key={o}>{o}</option>
                  ))}
                </select>
              ) : (
                <input
                  type={
                    p.type === "number" || p.type === "integer"
                      ? "number"
                      : "text"
                  }
                  value={String(values[p.name] ?? "")}
                  onChange={(e) =>
                    setValues((x) => ({ ...x, [p.name]: e.target.value }))
                  }
                />
              )}
            </Field>
          ),
        )}
      </div>
      <div>
        <button className="primary" onClick={run} disabled={busy}>
          <Play size={14} /> {t("ctool.runTest")}
        </button>
      </div>
      {result && (
        <div className={result.ok ? "" : "error-box"}>
          <div className="small-text muted">
            {result.ok ? t("ctool.testOk") : t("ctool.testFailed")}
          </div>
          <pre className="system-preview">{result.result}</pre>
        </div>
      )}
    </div>
  );
}
