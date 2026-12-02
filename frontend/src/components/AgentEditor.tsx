import { Copy, Pencil, Search, Trash2 } from "lucide-react";
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  api,
  type AgentInput,
  type AgentTool,
  type Connector,
  type McpServer,
  type ModelChoice,
  type ParamSpec,
  type ProviderInfo,
  type StrongChoice,
  type PromptLibrary,
  type PromptSnippet,
  type ToolInfo,
} from "../lib/api";
import { useData } from "../lib/data";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Avatar, Field, Modal, SimpleHint, Switch } from "./ui";
import { useSimple } from "../lib/uiprefs";
import { SkillPicker } from "./SkillPicker";

export default function AgentEditor({
  draft,
  setDraft,
  onSave,
  onDuplicate,
  onDelete,
  actions,
  badge,
  roomId,
  agentId,
}: {
  /** The saved agent (for the prompt preview). */
  agentId?: string;
  /** Room of the agent: its keys can be picked next to the global ones. */
  roomId: string;
  draft: AgentInput;
  setDraft: (d: AgentInput) => void;
  onSave: () => void;
  onDuplicate?: () => void;
  onDelete?: () => void;
  /** Extra buttons next to Save (e.g. "Copy to room…"). */
  actions?: ReactNode;
  /** Shown next to the name (e.g. the manager badge). */
  badge?: ReactNode;
}) {
  const { t } = useI18n();
  const { meta, credentials } = useData();
  const simple = useSimple();
  const provider = meta?.providers.find((p) => p.id === draft.provider);
  // The agent's own room keys and the global keys.
  const keys = credentials.filter(
    (c) =>
      c.provider === draft.provider &&
      (c.room_id === null || c.room_id === roomId),
  );
  const set = (patch: Partial<AgentInput>) => setDraft({ ...draft, ...patch });

  const changeProvider = (id: string) => {
    const p = meta?.providers.find((x) => x.id === id);
    set({
      provider: id,
      model: p?.models[0] ?? "",
      params: {},
      credential_id: null,
    });
  };

  return (
    <div className="card stack">
      {badge}
      <div className="grid-2">
        <Field label={t("common.name")}>
          <input
            value={draft.name}
            onChange={(e) => set({ name: e.target.value })}
          />
        </Field>
        <Field label={t("agent.color")}>
          <div className="row">
            <input
              type="color"
              value={draft.color || "#6d5efc"}
              onChange={(e) => set({ color: e.target.value })}
            />
            <Avatar name={draft.name || "?"} color={draft.color} />
          </div>
        </Field>
      </div>
      <Field label={t("agent.role")}>
        <input
          value={draft.description}
          placeholder={t("agent.rolePlaceholder")}
          onChange={(e) => set({ description: e.target.value })}
        />
      </Field>
      <Field label={t("agent.systemPrompt")}>
        <textarea
          rows={7}
          value={draft.system_prompt}
          onChange={(e) => set({ system_prompt: e.target.value })}
        />
      </Field>
      <PromptPreview agentId={agentId} />

      <div className="grid-3">
        <Field label={t("agent.provider")}>
          <select
            value={draft.provider}
            onChange={(e) => changeProvider(e.target.value)}
          >
            {meta?.providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t("agent.model")}>
          <input
            list="model-options"
            value={draft.model}
            onChange={(e) => set({ model: e.target.value })}
          />
          <datalist id="model-options">
            {provider?.models.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </Field>
        {(provider?.needs_api_key || provider?.needs_base_url) && (
          <Field label={t("agent.credential")}>
            <select
              value={draft.credential_id ?? ""}
              onChange={(e) => set({ credential_id: e.target.value || null })}
            >
              <option value="">{t("agent.credentialAuto")}</option>
              {keys.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label} ({c.hint}) ·{" "}
                  {c.room_id ? t("keys.scopeRoom") : t("keys.scopeGlobal")}
                </option>
              ))}
            </select>
          </Field>
        )}
      </div>

      {!simple && provider && provider.params.length > 0 && (
        <ParamsEditor provider={provider} draft={draft} set={set} />
      )}

      {!simple && <RoutingSection draft={draft} set={set} roomId={roomId} />}

      <ToolSection draft={draft} set={set} />

      <AgentSkills roomId={roomId} draft={draft} set={set} />

      {!simple && (
        <>
          <PromptSection draft={draft} set={set} />
          <McpSection draft={draft} set={set} />
          <ConnectorSection draft={draft} set={set} />
        </>
      )}
      {simple && <SimpleHint />}

      <div className="grid-3">
        <Field label={t("agent.maxSteps")}>
          <input
            type="number"
            min={1}
            max={200}
            value={draft.max_steps}
            onChange={(e) => set({ max_steps: Number(e.target.value) || 1 })}
          />
        </Field>
      </div>

      <div className="row">
        <button
          className="primary"
          onClick={onSave}
          disabled={!draft.name.trim() || !draft.model.trim()}
        >
          {t("common.save")}
        </button>
        {onDuplicate && (
          <button onClick={onDuplicate}>
            <Copy size={15} /> {t("common.duplicate")}
          </button>
        )}
        {actions}
        <div className="spacer" />
        {onDelete && (
          <button className="danger" onClick={onDelete}>
            <Trash2 size={15} /> {t("common.delete")}
          </button>
        )}
      </div>
    </div>
  );
}

function ParamsEditor({
  provider,
  draft,
  set,
}: {
  provider: ProviderInfo;
  draft: AgentInput;
  set: (p: Partial<AgentInput>) => void;
}) {
  const { t } = useI18n();
  const value = (p: ParamSpec) =>
    p.key in draft.params ? draft.params[p.key] : p.default;
  const update = (key: string, v: unknown) =>
    set({ params: { ...draft.params, [key]: v } });
  const label = (key: string) => {
    const k = `agent.param.${key}` as I18nKey;
    const txt = t(k);
    return txt === k ? key : txt;
  };
  const items = useMemo(() => provider.params, [provider]);

  return (
    <div>
      <h3>{t("agent.params")}</h3>
      <div className="grid-3">
        {items.map((p) => {
          if (p.type === "boolean")
            return (
              <div key={p.key} style={{ alignSelf: "end", paddingBottom: 6 }}>
                <Switch
                  checked={!!value(p)}
                  onChange={(v) => update(p.key, v)}
                  label={label(p.key)}
                />
              </div>
            );
          if (p.type === "select")
            return (
              <Field key={p.key} label={label(p.key)}>
                <select
                  value={String(value(p) ?? "")}
                  onChange={(e) => update(p.key, e.target.value)}
                >
                  {p.options?.map((o) => (
                    <option key={o} value={o}>
                      {o || t("agent.param.modelDefault")}
                    </option>
                  ))}
                </select>
              </Field>
            );
          return (
            <Field key={p.key} label={label(p.key)}>
              <input
                type="number"
                min={p.min ?? undefined}
                max={p.max ?? undefined}
                step={p.max !== null && p.max <= 2 ? 0.1 : 1}
                placeholder={t("agent.param.modelDefault")}
                value={
                  value(p) === null || value(p) === undefined
                    ? ""
                    : String(value(p))
                }
                onChange={(e) =>
                  update(
                    p.key,
                    e.target.value === "" ? null : Number(e.target.value),
                  )
                }
              />
            </Field>
          );
        })}
      </div>
    </div>
  );
}

function McpSection({
  draft,
  set,
}: {
  draft: AgentInput;
  set: (p: Partial<AgentInput>) => void;
}) {
  const { t } = useI18n();
  const [servers, setServers] = useState<McpServer[]>([]);
  useEffect(() => {
    api.mcp
      .list()
      .then(setServers)
      .catch(() => {});
  }, []);
  const entry = (id: string) => draft.mcp.find((m) => m.server_id === id);
  const update = (id: string, tools: string[] | null | undefined) =>
    set({
      mcp:
        tools === undefined
          ? draft.mcp.filter((m) => m.server_id !== id)
          : entry(id)
            ? draft.mcp.map((m) => (m.server_id === id ? { ...m, tools } : m))
            : [...draft.mcp, { server_id: id, tools }],
    });

  return (
    <div>
      <h3>{t("agent.mcp")}</h3>
      {servers.length === 0 ? (
        <div className="muted small-text">
          <Link to="/mcp">{t("agent.mcpNone")}</Link>
        </div>
      ) : (
        <div className="stack" style={{ gap: 6 }}>
          {servers.map((s) => {
            const e = entry(s.id);
            return (
              <div
                key={s.id}
                className="tool-row"
                style={{ gridTemplateColumns: "1fr" }}
              >
                <div className="row wrap">
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={!!e}
                      onChange={(ev) =>
                        update(s.id, ev.target.checked ? null : undefined)
                      }
                    />
                    <strong>{s.name}</strong>
                  </label>
                  <span className="muted small-text">
                    {t("mcp.toolCount", { count: s.tools.length })}
                  </span>
                  {!s.enabled && (
                    <span className="badge warn">{t("common.off")}</span>
                  )}
                  <div className="spacer" />
                  {e && (
                    <select
                      style={{ width: "auto" }}
                      value={e.tools === null ? "all" : "some"}
                      onChange={(ev) =>
                        update(
                          s.id,
                          ev.target.value === "all"
                            ? null
                            : s.tools.map((x) => x.name),
                        )
                      }
                    >
                      <option value="all">{t("agent.mcpAll")}</option>
                      <option value="some">{t("agent.mcpSome")}</option>
                    </select>
                  )}
                </div>
                {e && e.tools !== null && (
                  <div className="row wrap" style={{ paddingLeft: 24 }}>
                    {s.tools.map((tool) => (
                      <label key={tool.name} className="check small-text">
                        <input
                          type="checkbox"
                          checked={e.tools!.includes(tool.name)}
                          onChange={(ev) =>
                            update(
                              s.id,
                              ev.target.checked
                                ? [...e.tools!, tool.name]
                                : e.tools!.filter((x) => x !== tool.name),
                            )
                          }
                        />
                        {tool.title || tool.name}
                      </label>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
          <p className="field-hint">{t("agent.mcpHint")}</p>
        </div>
      )}
    </div>
  );
}

function ConnectorSection({
  draft,
  set,
}: {
  draft: AgentInput;
  set: (p: Partial<AgentInput>) => void;
}) {
  const { t } = useI18n();
  const [items, setItems] = useState<Connector[]>([]);
  useEffect(() => {
    api.connectors
      .list()
      .then(setItems)
      .catch(() => {});
  }, []);
  const list = draft.connectors ?? [];
  const on = (id: string) => list.some((c) => c.connector_id === id);
  const toggle = (id: string, checked: boolean) =>
    set({
      connectors: checked
        ? [...list, { connector_id: id, tools: null }]
        : list.filter((c) => c.connector_id !== id),
    });
  return (
    <div>
      <h3>{t("agent.connectors")}</h3>
      {items.length === 0 ? (
        <div className="muted small-text">
          <Link to="/connectors">{t("agent.connectorsNone")}</Link>
        </div>
      ) : (
        <div className="stack" style={{ gap: 6 }}>
          {items.map((c) => (
            <div
              key={c.id}
              className="tool-row"
              style={{ gridTemplateColumns: "1fr" }}
            >
              <div className="row wrap">
                <label className="check">
                  <input
                    type="checkbox"
                    checked={on(c.id)}
                    onChange={(e) => toggle(c.id, e.target.checked)}
                  />
                  <strong>{c.name}</strong>
                </label>
                <span className="badge">
                  {t(`connectors.kind.${c.kind}` as I18nKey)}
                </span>
                <span className="muted small-text">
                  {c.kind === "openapi"
                    ? t("connectors.operationCount", {
                        count: c.operation_count ?? 0,
                      })
                    : c.kind === "email"
                      ? String(c.config.from_address ?? "")
                      : String(c.config.dialect)}
                </span>
                {!c.enabled && (
                  <span className="badge warn">{t("common.off")}</span>
                )}
              </div>
            </div>
          ))}
          <p className="field-hint">{t("agent.connectorsHint")}</p>
        </div>
      )}
    </div>
  );
}

// Starting suggestions when switching an extra model on (any model id can be typed).
const SUGGESTED: Record<"cheap" | "strong", Record<string, string>> = {
  cheap: {
    anthropic: "claude-haiku-5-5",
    openai: "gpt-6-luna",
    gemini: "gemini-2.5-flash",
    mock: "demo",
  },
  strong: {
    anthropic: "claude-opus-5-5",
    openai: "gpt-6-astra",
    gemini: "gemini-2.5-pro",
    mock: "demo",
  },
};

/** Optional cheaper model for simple steps and stronger fallback model. */
function RoutingSection({
  draft,
  set,
  roomId,
}: {
  draft: AgentInput;
  set: (p: Partial<AgentInput>) => void;
  roomId: string;
}) {
  const { t } = useI18n();
  const routing = draft.routing ?? {};
  const cheap = routing.cheap ?? null;
  const strong = routing.strong ?? null;
  const update = (patch: Partial<NonNullable<AgentInput["routing"]>>) =>
    set({ routing: { ...routing, ...patch } });
  const defaultChoice = (kind: "cheap" | "strong"): ModelChoice => ({
    provider: draft.provider,
    model: SUGGESTED[kind][draft.provider] ?? "",
    credential_id: null,
  });

  return (
    <div>
      <h3 style={{ marginBottom: 4 }}>{t("routing.title")}</h3>
      <p className="field-hint" style={{ marginTop: 0 }}>
        {t("routing.hint")}
      </p>
      <div className="stack">
        <div>
          <Switch
            checked={!!cheap}
            onChange={(v) =>
              update({ cheap: v ? defaultChoice("cheap") : null })
            }
            label={<strong>{t("routing.cheap")}</strong>}
          />
          <div className="field-hint">{t("routing.cheapHint")}</div>
          {cheap && (
            <ModelChoiceEditor
              value={cheap}
              onChange={(c) => update({ cheap: c })}
              roomId={roomId}
            />
          )}
        </div>
        <div>
          <Switch
            checked={!!strong}
            onChange={(v) =>
              update({
                strong: v
                  ? {
                      ...defaultChoice("strong"),
                      tool_errors: 2,
                      steps_ratio: 0.5,
                      on_review: true,
                    }
                  : null,
              })
            }
            label={<strong>{t("routing.strong")}</strong>}
          />
          <div className="field-hint">{t("routing.strongHint")}</div>
          {strong && (
            <>
              <ModelChoiceEditor
                value={strong}
                onChange={(c) =>
                  update({ strong: { ...strong, ...c } as StrongChoice })
                }
                roomId={roomId}
              />
              <div className="grid-3" style={{ marginTop: 8 }}>
                <Field
                  label={t("routing.afterErrors")}
                  hint={t("routing.offWhenZero")}
                >
                  <input
                    type="number"
                    min={0}
                    max={20}
                    value={strong.tool_errors}
                    onChange={(e) =>
                      update({
                        strong: {
                          ...strong,
                          tool_errors: Number(e.target.value),
                        },
                      })
                    }
                  />
                </Field>
                <Field
                  label={t("routing.afterSteps")}
                  hint={t("routing.offWhenZero")}
                >
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={10}
                    value={Math.round(strong.steps_ratio * 100)}
                    onChange={(e) =>
                      update({
                        strong: {
                          ...strong,
                          steps_ratio: Number(e.target.value) / 100,
                        },
                      })
                    }
                  />
                </Field>
                <div style={{ alignSelf: "center" }}>
                  <Switch
                    checked={strong.on_review}
                    onChange={(v) =>
                      update({ strong: { ...strong, on_review: v } })
                    }
                    label={t("routing.onReview")}
                  />
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function ModelChoiceEditor({
  value,
  onChange,
  roomId,
}: {
  value: ModelChoice;
  onChange: (v: ModelChoice) => void;
  roomId: string;
}) {
  const { t } = useI18n();
  const { meta, credentials } = useData();
  const provider = meta?.providers.find((p) => p.id === value.provider);
  const keys = credentials.filter(
    (c) =>
      c.provider === value.provider &&
      (c.room_id === null || c.room_id === roomId),
  );
  const listId = `models-routing-${useId()}`;
  return (
    <div className="grid-3" style={{ marginTop: 8 }}>
      <Field label={t("agent.provider")}>
        <select
          value={value.provider}
          onChange={(e) =>
            onChange({
              provider: e.target.value,
              model: "",
              credential_id: null,
            })
          }
        >
          {meta?.providers.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
      </Field>
      <Field label={t("agent.model")}>
        <input
          list={listId}
          value={value.model}
          placeholder={provider?.models[0]}
          onChange={(e) => onChange({ ...value, model: e.target.value })}
        />
        <datalist id={listId}>
          {provider?.models.map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
      </Field>
      {(provider?.needs_api_key || provider?.needs_base_url) && (
        <Field label={t("agent.credential")}>
          <select
            value={value.credential_id ?? ""}
            onChange={(e) =>
              onChange({ ...value, credential_id: e.target.value || null })
            }
          >
            <option value="">{t("agent.credentialAuto")}</option>
            {keys.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label} ({c.hint})
              </option>
            ))}
          </select>
        </Field>
      )}
    </div>
  );
}

type Approval = "default" | "always" | "never";
const approvalOf = (entry?: AgentTool): Approval =>
  entry?.require_approval == null
    ? "default"
    : entry.require_approval
      ? "always"
      : "never";
const approvalValue = (v: Approval) =>
  v === "default" ? null : v === "always";
const foldText = (s: string) =>
  s
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();

/** The agent's built-in tools: search, assigned ones first, approval for all at once, detail and wording. */
function ToolSection({
  draft,
  set,
}: {
  draft: AgentInput;
  set: (patch: Partial<AgentInput>) => void;
}) {
  const { t, pick } = useI18n();
  const { meta } = useData();
  const [query, setQuery] = useState("");
  const [detail, setDetail] = useState<ToolInfo | null>(null);
  const entry = (name: string) => draft.tools.find((x) => x.name === name);
  const toggle = (name: string, on: boolean) =>
    set({
      tools: on
        ? [...draft.tools, { name, require_approval: null }]
        : draft.tools.filter((x) => x.name !== name),
    });
  const patchTool = (name: string, patch: Partial<AgentTool>) =>
    set({
      tools: draft.tools.map((x) => (x.name === name ? { ...x, ...patch } : x)),
    });
  const setAll = (v: Approval) =>
    set({
      tools: draft.tools.map((x) => ({
        ...x,
        require_approval: approvalValue(v),
      })),
    });

  const [custom, setCustom] = useState<ToolInfo[]>([]);
  useEffect(() => {
    api.customTools
      .list()
      .then((rows) =>
        setCustom(
          rows
            .filter((r) => r.enabled)
            .map((r) => ({
              name: `custom:${r.id}`,
              description: r.description,
              parameters: r.schema,
              requires_approval_default: r.requires_approval,
              label: { cs: r.label || r.name, en: r.label || r.name },
              custom: true,
            })),
        ),
      )
      .catch(() => {});
  }, []);
  const all = [...(meta?.tools ?? []), ...custom];
  const q = foldText(query.trim());
  const shown = all.filter(
    (tool) =>
      !q ||
      [pick(tool.label), tool.name, tool.description].some((x) =>
        foldText(x).includes(q),
      ),
  );
  const assigned = shown.filter((tool) => entry(tool.name));
  const others = shown.filter((tool) => !entry(tool.name));
  const active = draft.tools.filter((x) =>
    all.some((tool) => tool.name === x.name),
  );
  const common = active.length
    ? active.every((x) => approvalOf(x) === approvalOf(active[0]))
      ? approvalOf(active[0])
      : "mixed"
    : "mixed";

  const row = (tool: ToolInfo) => {
    const e = entry(tool.name);
    const edited = !!(
      e?.description ||
      (e?.param_descriptions && Object.keys(e.param_descriptions).length)
    );
    return (
      <div key={tool.name} className="tool-row tool-row-edit">
        <label className="check">
          <input
            type="checkbox"
            checked={!!e}
            onChange={(ev) => toggle(tool.name, ev.target.checked)}
          />
          <span>
            <strong>{pick(tool.label)}</strong>{" "}
            {tool.custom ? (
              <span className="badge accent">{t("ctool.badge")}</span>
            ) : (
              <code className="muted">{tool.name}</code>
            )}
            {edited && (
              <span className="badge" style={{ marginLeft: 6 }}>
                {t("tool.edited")}
              </span>
            )}
            <div className="muted small-text">
              {e?.description || tool.description}
            </div>
          </span>
        </label>
        <label className="field" style={{ fontWeight: 400 }}>
          <span className="field-hint">{t("agent.approval")}</span>
          <select
            disabled={!e}
            value={approvalOf(e)}
            onChange={(ev) =>
              patchTool(tool.name, {
                require_approval: approvalValue(ev.target.value as Approval),
              })
            }
          >
            <option value="default">
              {t("agent.approval.default")} (
              {tool.requires_approval_default
                ? t("common.on")
                : t("common.off")}
              )
            </option>
            <option value="always">{t("agent.approval.always")}</option>
            <option value="never">{t("agent.approval.never")}</option>
          </select>
        </label>
        <button
          type="button"
          className="ghost icon"
          title={t("tool.detail")}
          aria-label={t("tool.detail")}
          onClick={() => setDetail(tool)}
        >
          <Pencil size={15} />
        </button>
      </div>
    );
  };

  return (
    <div>
      <div className="row tools-head">
        <h3 style={{ margin: 0 }}>{t("agent.tools")}</h3>
        <div className="spacer" />
        {active.length >= 2 && (
          <label className="inline-field">
            {t("tool.approvalAll", { count: active.length })}
            <select
              value={common}
              onChange={(ev) =>
                ev.target.value !== "mixed" &&
                setAll(ev.target.value as Approval)
              }
              style={{ width: "auto" }}
            >
              {common === "mixed" && (
                <option value="mixed">{t("tool.mixed")}</option>
              )}
              <option value="default">{t("agent.approval.default")}</option>
              <option value="always">{t("agent.approval.always")}</option>
              <option value="never">{t("agent.approval.never")}</option>
            </select>
          </label>
        )}
      </div>
      <div className="search-input" style={{ margin: "8px 0" }}>
        <Search size={15} />
        <input
          value={query}
          placeholder={t("tool.search")}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div className="stack" style={{ gap: 6 }}>
        {assigned.length > 0 && (
          <div className="muted small-text">
            {t("tool.assigned", { count: active.length })}
          </div>
        )}
        {assigned.map(row)}
        {others.length > 0 && assigned.length > 0 && (
          <div className="muted small-text" style={{ marginTop: 8 }}>
            {t("tool.others")}
          </div>
        )}
        {others.map(row)}
        {!shown.length && (
          <div className="muted small-text">{t("tool.noMatch")}</div>
        )}
      </div>
      {detail && (
        <ToolDetail
          tool={detail}
          entry={entry(detail.name)}
          onAssign={() => toggle(detail.name, true)}
          onChange={(patch) => patchTool(detail.name, patch)}
          onClose={() => setDetail(null)}
        />
      )}
    </div>
  );
}

/** How a tool is designed (what the model sees) and this agent's own wording of it. */
function ToolDetail({
  tool,
  entry,
  onAssign,
  onChange,
  onClose,
}: {
  tool: ToolInfo;
  entry?: AgentTool;
  onAssign: () => void;
  onChange: (patch: Partial<AgentTool>) => void;
  onClose: () => void;
}) {
  const { t, pick } = useI18n();
  const props = Object.entries(tool.parameters?.properties ?? {});
  const required = new Set(tool.parameters?.required ?? []);
  const params = entry?.param_descriptions ?? {};
  // What the model receives: the tool's definition with this agent's texts applied (JSON Schema for the input).
  const effective = useMemo(() => {
    const schema = JSON.parse(JSON.stringify(tool.parameters ?? {}));
    for (const [key, text] of Object.entries(params))
      if (schema.properties?.[key]) schema.properties[key].description = text;
    return {
      name: tool.name,
      description: entry?.description || tool.description,
      input_schema: schema,
      requires_approval_default: tool.requires_approval_default,
    };
  }, [tool, entry, params]);
  const setParam = (key: string, text: string) => {
    const next = { ...params, [key]: text };
    if (!text.trim()) delete next[key];
    onChange({ param_descriptions: Object.keys(next).length ? next : null });
  };
  return (
    <Modal
      title={pick(tool.label)}
      onClose={onClose}
      wide
      footer={
        <>
          {entry && (entry.description || Object.keys(params).length > 0) && (
            <button
              className="ghost"
              onClick={() =>
                onChange({ description: null, param_descriptions: null })
              }
            >
              {t("tool.reset")}
            </button>
          )}
          <div className="spacer" />
          <button className="primary" onClick={onClose}>
            {t("common.close")}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
          <code>{tool.name}</code>
          <span className="badge">
            {t("tool.defaultApproval")}:{" "}
            {tool.requires_approval_default ? t("common.on") : t("common.off")}
          </span>
        </div>
        <p className="field-hint" style={{ margin: 0 }}>
          {t("tool.editHint")}
        </p>
        {!entry && (
          <div className="notice">
            {t("tool.notAssigned")}{" "}
            <button className="small" onClick={onAssign}>
              {t("tool.assign")}
            </button>
          </div>
        )}
        <Field label={t("tool.description")} hint={t("tool.descriptionHint")}>
          <textarea
            rows={4}
            disabled={!entry}
            value={entry?.description ?? ""}
            placeholder={tool.description}
            onChange={(e) => onChange({ description: e.target.value || null })}
          />
        </Field>
        <div className="muted small-text">
          <b>{t("tool.original")}:</b> {tool.description}
        </div>
        <h3 style={{ marginBottom: 0 }}>{t("tool.parameters")}</h3>
        {!props.length && (
          <div className="muted small-text">{t("tool.noParameters")}</div>
        )}
        {props.map(([key, spec]) => (
          <div key={key} className="tool-param">
            <div>
              <code>{key}</code>{" "}
              <span className="muted small-text">{spec.type ?? ""}</span>
              {required.has(key) && (
                <span className="badge" style={{ marginLeft: 6 }}>
                  {t("tool.required")}
                </span>
              )}
              {spec.enum && (
                <div className="muted small-text">
                  {spec.enum.map(String).join(" · ")}
                </div>
              )}
            </div>
            <textarea
              rows={2}
              disabled={!entry}
              value={params[key] ?? ""}
              placeholder={spec.description ?? ""}
              onChange={(e) => setParam(key, e.target.value)}
            />
          </div>
        ))}
        <details className="tool-schema">
          <summary>
            <strong>{t("tool.schema")}</strong>{" "}
            <span className="muted small-text">{t("tool.schemaHint")}</span>
          </summary>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button
              type="button"
              className="small"
              onClick={() =>
                navigator.clipboard?.writeText(
                  JSON.stringify(effective, null, 2),
                )
              }
            >
              {t("tool.copySchema")}
            </button>
          </div>
          <pre className="code-block">{JSON.stringify(effective, null, 2)}</pre>
        </details>
      </div>
    </Modal>
  );
}

/** Prompts from the library: pick the agent's kinds, then the prompts of those kinds (and the universal ones). */
/** The agent's skills; the room's skills are shown as given. */
function AgentSkills({
  roomId,
  draft,
  set,
}: {
  roomId: string;
  draft: AgentInput;
  set: (patch: Partial<AgentInput>) => void;
}) {
  const [roomSkills, setRoomSkills] = useState<string[]>([]);
  useEffect(() => {
    api.rooms
      .get(roomId)
      .then((r) =>
        setRoomSkills(
          ((r.config.skills as string[] | undefined) ?? []).map(String),
        ),
      )
      .catch(() => {});
  }, [roomId]);
  return (
    <SkillPicker
      value={draft.skills ?? []}
      inherited={roomSkills}
      onChange={(skills) => set({ skills })}
    />
  );
}

function PromptSection({
  draft,
  set,
}: {
  draft: AgentInput;
  set: (patch: Partial<AgentInput>) => void;
}) {
  const { t } = useI18n();
  const [lib, setLib] = useState<PromptLibrary | null>(null);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    api.prompts
      .library()
      .then(setLib)
      .catch(() => setLib(null));
  }, []);
  if (!lib) return null;
  const kinds = draft.prompt_categories ?? [];
  const chosen = draft.prompts ?? [];
  const universal = new Set(
    lib.categories.filter((c) => c.universal).map((c) => c.id),
  );
  const fits = (p: PromptSnippet) =>
    universal.has(p.category_id) || kinds.includes(p.category_id);
  const toggleKind = (id: string) => {
    const next = kinds.includes(id)
      ? kinds.filter((k) => k !== id)
      : [...kinds, id];
    // Prompts of a kind the agent no longer has go away.
    const stillFits = (sid: string) => {
      const p = lib.prompts.find((x) => x.id === sid);
      return (
        !!p && (universal.has(p.category_id) || next.includes(p.category_id))
      );
    };
    set({ prompt_categories: next, prompts: chosen.filter(stillFits) });
  };
  const toggle = (id: string, on: boolean) =>
    set({ prompts: on ? [...chosen, id] : chosen.filter((x) => x !== id) });
  const q = foldText(query.trim());
  const available = lib.prompts.filter(
    (p) =>
      fits(p) &&
      (!q ||
        [p.name, p.description, p.content].some((x) =>
          foldText(x).includes(q),
        )),
  );
  const assigned = available.filter((p) => chosen.includes(p.id));
  const others = available.filter((p) => !chosen.includes(p.id));
  const catName = (id: string) =>
    lib.categories.find((c) => c.id === id)?.name ?? "?";
  const row = (p: PromptSnippet) => (
    <div key={p.id} className="tool-row prompt-row">
      <label className="check">
        <input
          type="checkbox"
          checked={chosen.includes(p.id)}
          onChange={(e) => toggle(p.id, e.target.checked)}
        />
        <span>
          <strong>{p.name}</strong>{" "}
          <span className="badge">{catName(p.category_id)}</span>
          {p.description && (
            <div className="muted small-text">{p.description}</div>
          )}
        </span>
      </label>
      <button
        type="button"
        className="ghost small"
        onClick={() => setOpen(open === p.id ? null : p.id)}
      >
        {open === p.id ? t("prompts.hide") : t("prompts.show")}
      </button>
      {open === p.id && (
        <pre className="code-block prompt-row-content">{p.content}</pre>
      )}
    </div>
  );
  return (
    <div>
      <div className="row tools-head">
        <h3 style={{ margin: 0 }}>{t("prompts.agentTitle")}</h3>
        <div className="spacer" />
        <Link className="small-text" to="/prompts">
          {t("prompts.openLibrary")}
        </Link>
      </div>
      <p className="field-hint" style={{ margin: "4px 0 8px" }}>
        {t("prompts.agentHint")}
      </p>
      <div className="field">
        <span className="small-text">{t("prompts.kinds")}</span>
        <div className="kind-chips">
          {lib.categories
            .filter((c) => !c.universal)
            .map((c) => (
              <button
                type="button"
                key={c.id}
                className={`chip${kinds.includes(c.id) ? " active" : ""}`}
                onClick={() => toggleKind(c.id)}
              >
                {c.name}
              </button>
            ))}
        </div>
      </div>
      <div className="search-input" style={{ margin: "8px 0" }}>
        <Search size={15} />
        <input
          value={query}
          placeholder={t("prompts.search")}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div className="stack" style={{ gap: 6 }}>
        {assigned.length > 0 && (
          <div className="muted small-text">
            {t("tool.assigned", { count: chosen.length })}
          </div>
        )}
        {assigned.map(row)}
        {others.length > 0 && assigned.length > 0 && (
          <div className="muted small-text">{t("prompts.available")}</div>
        )}
        {others.map(row)}
        {!available.length && (
          <div className="muted small-text">{t("prompts.noneForKinds")}</div>
        )}
      </div>
    </div>
  );
}

/** The final system prompt (library prompts added, {{variables}} filled in) as the next run gets it. */
function PromptPreview({ agentId }: { agentId?: string }) {
  const { t } = useI18n();
  const [preview, setPreview] = useState<{
    text: string;
    unknown: string[];
  } | null>(null);
  return (
    <div className="field-hint">
      {t("vars.promptHint")}{" "}
      {agentId && (
        <button
          type="button"
          className="link-btn"
          onClick={() =>
            api.agents
              .promptPreview(agentId)
              .then(setPreview)
              .catch(() => setPreview(null))
          }
        >
          {t("vars.preview")}
        </button>
      )}
      {preview && (
        <Modal
          title={t("vars.previewTitle")}
          wide
          onClose={() => setPreview(null)}
        >
          <p className="field-hint">{t("vars.previewHint")}</p>
          {preview.unknown.length > 0 && (
            <div className="notice">
              {t("vars.unknown")}{" "}
              {preview.unknown.map((n) => `{{${n}}}`).join(", ")}
            </div>
          )}
          <pre className="system-preview">{preview.text}</pre>
        </Modal>
      )}
    </div>
  );
}
