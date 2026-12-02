import { FileText, Loader2, Play, Plug, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Field, Modal, NullableNumber, Switch, useToast } from "../components/ui";
import { api, type McpOverride, type McpPreset, type McpServer, type McpServerInput, type McpToolInfo } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";

const EMPTY: McpServerInput = {
  name: "",
  description: "",
  transport: "stdio",
  command: "",
  args: [],
  url: "",
  env: {},
  headers: {},
  enabled: true,
  approval_default: true,
  tool_overrides: {},
  timeout_s: 120,
};

function toInput(s: McpServer): McpServerInput {
  return {
    name: s.name,
    description: s.description,
    transport: s.transport,
    command: s.command,
    args: s.args,
    url: s.url,
    env: Object.fromEntries(s.env_keys.map((k) => [k, null])),
    headers: Object.fromEntries(s.header_keys.map((k) => [k, null])),
    enabled: s.enabled,
    approval_default: s.approval_default,
    tool_overrides: s.tool_overrides,
    timeout_s: s.timeout_s,
  };
}

export default function McpPage() {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [editing, setEditing] = useState<McpServer | "new" | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => setServers(await api.mcp.list()), []);
  useEffect(() => {
    load().catch(toast.error);
  }, [load, toast.error]);

  const refresh = async (id: string) => {
    setBusy(id);
    try {
      await api.mcp.refresh(id);
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
      load();
    }
  };

  const save = async (server: McpServer | null, body: McpServerInput) => {
    try {
      const saved = server ? await api.mcp.update(server.id, body) : await api.mcp.create(body);
      setEditing(null);
      await load();
      // Load the tool list right away for new servers or when the connection changed.
      if (!server || saved.tools.length === 0) await refresh(saved.id);
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className={`page${can("mcp", "edit") ? "" : " no-create"}`}>
      <div className="page-header">
        <div>
          <h1>{t("mcp.title")}</h1>
          <p className="subtitle">{t("mcp.subtitle")}</p>
        </div>
        <button className="primary create-only" onClick={() => setEditing("new")}>
          <Plus size={16} /> {t("mcp.add")}
        </button>
      </div>

      {servers?.length === 0 && (
        <div className="empty">
          <Plug size={28} />
          <p>{t("mcp.empty")}</p>
        </div>
      )}
      <div className="stack">
        {servers?.map((s) => (
          <ServerCard
            key={s.id}
            server={s}
            busy={busy === s.id}
            onRefresh={() => refresh(s.id)}
            onEdit={() => setEditing(s)}
            onChanged={load}
          />
        ))}
      </div>

      {editing && (
        <ServerDialog
          server={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSave={(body) => save(editing === "new" ? null : editing, body)}
        />
      )}
    </div>
  );
}

function ServerCard({
  server,
  busy,
  onRefresh,
  onEdit,
  onChanged,
}: {
  server: McpServer;
  busy: boolean;
  onRefresh: () => void;
  onEdit: () => void;
  onChanged: () => void;
}) {
  const { t } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const [showLogs, setShowLogs] = useState(false);
  const [testing, setTesting] = useState<McpToolInfo | null>(null);

  const update = async (patch: Partial<McpServerInput>) => {
    try {
      await api.mcp.update(server.id, { ...toInput(server), ...patch });
      onChanged();
    } catch (e) {
      toast.error(e);
    }
  };
  const setOverride = (tool: string, patch: Partial<McpOverride>) => {
    const current = server.tool_overrides[tool] ?? { enabled: true, require_approval: null };
    update({ tool_overrides: { ...server.tool_overrides, [tool]: { ...current, ...patch } } });
  };

  return (
    <div className={`card stack${can("mcp", "edit", server.id) ? "" : " readonly"}`}>
      <div className="row wrap">
        <Plug size={18} />
        <strong style={{ fontSize: 15 }}>{server.name}</strong>
        <span className="badge">{server.transport === "stdio" ? "stdio" : "HTTP"}</span>
        <span className={`badge ${server.connected ? "ok" : ""}`}>
          {server.connected ? t("mcp.connected") : t("mcp.disconnected")}
        </span>
        <span className="muted small-text">
          {t("mcp.toolCount", { count: server.tools.length })} · {t("mcp.usedBy", { count: server.agent_ids.length })}
        </span>
        <div className="spacer" />
        <div className="edit-only">
          <Switch checked={server.enabled} onChange={(v) => update({ enabled: v })} label={t("mcp.enabled")} />
        </div>
        <button className="small edit-only" onClick={onRefresh} disabled={busy}>
          {busy ? <Loader2 size={14} className="spin" /> : <RefreshCw size={14} />}{" "}
          {busy ? t("mcp.refreshing") : t("mcp.refresh")}
        </button>
        <button className="small" onClick={() => setShowLogs(true)} title={t("mcp.logs")}>
          <FileText size={14} />
        </button>
        <button className="small edit-only" onClick={onEdit}>
          {t("common.edit")}
        </button>
        <button
          className="small danger edit-only"
          onClick={async () => {
            if (!confirm(t("common.confirmDelete", { name: server.name }))) return;
            await api.mcp.remove(server.id);
            onChanged();
          }}
        >
          <Trash2 size={14} />
        </button>
      </div>
      {server.description && <div className="muted small-text">{server.description}</div>}
      <code className="muted small-text" style={{ wordBreak: "break-all" }}>
        {server.transport === "stdio" ? [server.command, ...server.args].join(" ") : server.url}
      </code>
      {server.last_error && <div className="notice error">{server.last_error}</div>}

      {server.tools.length === 0 ? (
        <div className="muted small-text">{t("mcp.noTools")}</div>
      ) : (
        <details>
          <summary style={{ cursor: "pointer" }}>
            <strong>{t("mcp.tools")}</strong> ({server.tools.length})
          </summary>
          <div className="stack" style={{ gap: 6, marginTop: 10 }}>
            {server.tools.map((tool) => {
              const o = server.tool_overrides[tool.name] ?? { enabled: true, require_approval: null };
              const approval = o.require_approval == null ? "default" : o.require_approval ? "always" : "never";
              return (
                <div key={tool.name} className="tool-row" style={{ gridTemplateColumns: "1fr 190px auto" }}>
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={o.enabled}
                      onChange={(e) => setOverride(tool.name, { enabled: e.target.checked })}
                    />
                    <span>
                      <strong>{tool.title || tool.name}</strong> <code className="muted">{tool.model_name}</code>
                      <div className="muted small-text">{tool.description}</div>
                    </span>
                  </label>
                  <select
                    value={approval}
                    disabled={!o.enabled}
                    onChange={(e) =>
                      setOverride(tool.name, {
                        require_approval: e.target.value === "default" ? null : e.target.value === "always",
                      })
                    }
                  >
                    <option value="default">
                      {t("agent.approval.default")} ({server.approval_default ? t("common.on") : t("common.off")})
                    </option>
                    <option value="always">{t("agent.approval.always")}</option>
                    <option value="never">{t("agent.approval.never")}</option>
                  </select>
                  <button className="small edit-only" onClick={() => setTesting(tool)} title={t("mcp.test")}>
                    <Play size={13} />
                  </button>
                </div>
              );
            })}
          </div>
        </details>
      )}

      {showLogs && <LogsDialog server={server} onClose={() => setShowLogs(false)} />}
      {testing && <TestDialog server={server} tool={testing} onClose={() => setTesting(null)} />}
    </div>
  );
}

type KvRow = { key: string; value: string; stored: boolean };

/** Secret key/value rows. A stored row left empty keeps its (hidden) value. */
function KeyValueEditor({
  label,
  values,
  onChange,
}: {
  label: string;
  values: Record<string, string | null>;
  onChange: (v: Record<string, string | null>) => void;
}) {
  const { t } = useI18n();
  const [rows, setRows] = useState<KvRow[]>(() =>
    Object.entries(values).map(([key, value]) => ({ key, value: value ?? "", stored: value === null })),
  );
  const emit = (next: KvRow[]) => {
    setRows(next);
    onChange(
      Object.fromEntries(
        next.filter((r) => r.key.trim()).map((r) => [r.key.trim(), r.stored && r.value === "" ? null : r.value]),
      ),
    );
  };
  const setRow = (i: number, patch: Partial<KvRow>) => emit(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div>
      <div className="row">
        <h3 style={{ margin: 0 }}>{label}</h3>
        <div className="spacer" />
        <button className="small" onClick={() => emit([...rows, { key: "", value: "", stored: false }])}>
          <Plus size={13} /> {t("mcp.addRow")}
        </button>
      </div>
      <div className="stack" style={{ gap: 6, marginTop: 8 }}>
        {rows.map((row, i) => (
          <div key={i} className="row">
            <input placeholder={t("mcp.key")} value={row.key} onChange={(e) => setRow(i, { key: e.target.value })} />
            <input
              type="password"
              autoComplete="off"
              placeholder={row.stored ? `•••• (${t("mcp.stored")})` : t("mcp.value")}
              value={row.value}
              onChange={(e) => setRow(i, { value: e.target.value })}
            />
            <button className="ghost icon danger" onClick={() => emit(rows.filter((_, j) => j !== i))}>
              <Trash2 size={14} />
            </button>
          </div>
        ))}
      </div>
      <p className="field-hint">{t("mcp.secretHint")}</p>
    </div>
  );
}

function ServerDialog({
  server,
  onClose,
  onSave,
}: {
  server: McpServer | null;
  onClose: () => void;
  onSave: (body: McpServerInput) => void;
}) {
  const { t, pick } = useI18n();
  const [draft, setDraft] = useState<McpServerInput>(server ? toInput(server) : EMPTY);
  const [argsText, setArgsText] = useState((server?.args ?? []).join("\n"));
  const [presets, setPresets] = useState<McpPreset[]>([]);
  const [preset, setPreset] = useState<string>(server ? "" : "custom");
  const set = (p: Partial<McpServerInput>) => setDraft((d) => ({ ...d, ...p }));

  useEffect(() => {
    if (!server) api.mcp.presets().then(setPresets).catch(() => {});
  }, [server]);

  const applyPreset = (p: McpPreset | null) => {
    setPreset(p?.id ?? "custom");
    if (!p) {
      setDraft(EMPTY);
      setArgsText("");
      return;
    }
    setDraft({
      ...EMPTY,
      name: p.name,
      description: pick(p.description),
      transport: p.transport,
      command: p.command ?? "",
      args: p.args ?? [],
      url: p.url ?? "",
      headers: p.headers ?? {},
    });
    setArgsText((p.args ?? []).join("\n"));
  };

  const submit = () =>
    onSave({
      ...draft,
      args: argsText.split("\n").map((a) => a.trim()).filter(Boolean),
      env: Object.fromEntries(Object.entries(draft.env).filter(([k]) => k.trim())),
      headers: Object.fromEntries(Object.entries(draft.headers).filter(([k]) => k.trim())),
    });

  return (
    <Modal
      wide
      title={server ? server.name : t("mcp.add")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" onClick={submit} disabled={!draft.name.trim()}>
            {server ? t("common.save") : t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        {!server && presets.length > 0 && (
          <div>
            <h3>{t("mcp.presets")}</h3>
            <div className="row wrap">
              <button className={`small${preset === "custom" ? " primary" : ""}`} onClick={() => applyPreset(null)}>
                {t("mcp.custom")}
              </button>
              {presets.map((p) => (
                <button
                  key={p.id}
                  className={`small${preset === p.id ? " primary" : ""}`}
                  title={pick(p.description)}
                  onClick={() => applyPreset(p)}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="grid-2">
          <Field label={t("common.name")} hint={`→ mcp_${draft.name.toLowerCase().replace(/[^a-z0-9]+/g, "_")}_…`}>
            <input value={draft.name} onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <Field label={t("mcp.transport")}>
            <select value={draft.transport} onChange={(e) => set({ transport: e.target.value as McpServerInput["transport"] })}>
              <option value="stdio">{t("mcp.stdio")}</option>
              <option value="http">{t("mcp.http")}</option>
            </select>
          </Field>
        </div>
        <Field label={t("common.description")}>
          <input value={draft.description} onChange={(e) => set({ description: e.target.value })} />
        </Field>

        {draft.transport === "stdio" ? (
          <>
            <Field label={t("mcp.command")} hint={t("mcp.dockerHint")}>
              <input value={draft.command} placeholder="npx" onChange={(e) => set({ command: e.target.value })} />
            </Field>
            <Field label={t("mcp.args")}>
              <textarea rows={3} value={argsText} onChange={(e) => setArgsText(e.target.value)} style={{ fontFamily: "var(--mono)" }} />
            </Field>
            <KeyValueEditor key={`env-${preset}`} label={t("mcp.env")} values={draft.env} onChange={(env) => set({ env })} />
          </>
        ) : (
          <>
            <Field label={t("mcp.url")}>
              <input value={draft.url} placeholder="https://…/mcp" onChange={(e) => set({ url: e.target.value })} />
            </Field>
            <KeyValueEditor
              key={`headers-${preset}`}
              label={t("mcp.headers")}
              values={draft.headers}
              onChange={(headers) => set({ headers })}
            />
          </>
        )}

        <div className="grid-2">
          <div>
            <Switch
              checked={draft.approval_default}
              onChange={(v) => set({ approval_default: v })}
              label={t("mcp.approvalDefault")}
            />
            <div className="field-hint">{t("mcp.approvalHint")}</div>
          </div>
          <Field label={t("mcp.timeout")}>
            <NullableNumber min={5} step={5} value={draft.timeout_s} onChange={(v) => set({ timeout_s: v ?? 120 })} />
          </Field>
        </div>
      </div>
    </Modal>
  );
}

function LogsDialog({ server, onClose }: { server: McpServer; onClose: () => void }) {
  const { t } = useI18n();
  const [log, setLog] = useState<string | null>(null);
  useEffect(() => {
    api.mcp.logs(server.id).then((r) => setLog(r.log));
  }, [server.id]);
  return (
    <Modal wide title={`${t("mcp.logs")} – ${server.name}`} onClose={onClose}>
      {log === null ? <Loader2 className="spin" /> : log ? <pre className="log">{log}</pre> : <div className="muted">{t("mcp.noLogs")}</div>}
    </Modal>
  );
}

function exampleArgs(tool: McpToolInfo): string {
  const props: Record<string, { type?: string }> = tool.input_schema?.properties ?? {};
  const required: string[] = tool.input_schema?.required ?? [];
  const sample: Record<string, unknown> = {};
  for (const key of required) {
    const type = props[key]?.type;
    sample[key] = type === "integer" || type === "number" ? 1 : type === "boolean" ? true : type === "array" ? [] : "";
  }
  return JSON.stringify(sample, null, 2);
}

function TestDialog({ server, tool, onClose }: { server: McpServer; tool: McpToolInfo; onClose: () => void }) {
  const { t } = useI18n();
  const [args, setArgs] = useState(() => exampleArgs(tool));
  const [result, setResult] = useState<{ ok: boolean; content: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(args || "{}");
    } catch {
      setResult({ ok: false, content: t("mcp.invalidJson") });
      return;
    }
    setBusy(true);
    try {
      setResult(await api.mcp.call(server.id, tool.name, parsed));
    } catch (e) {
      setResult({ ok: false, content: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      wide
      title={`${t("mcp.test")}: ${tool.title || tool.name}`}
      onClose={onClose}
      footer={
        <button className="primary" onClick={run} disabled={busy}>
          {busy ? <Loader2 size={15} className="spin" /> : <Play size={15} />} {t("mcp.run")}
        </button>
      }
    >
      <div className="stack">
        <div className="muted small-text">{tool.description}</div>
        <Field label={t("mcp.testArgs")}>
          <textarea rows={6} value={args} onChange={(e) => setArgs(e.target.value)} style={{ fontFamily: "var(--mono)" }} />
        </Field>
        {result && <pre className={`log${result.ok ? "" : " error-text"}`}>{result.content}</pre>}
      </div>
    </Modal>
  );
}
