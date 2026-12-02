import {
  Cable,
  Database,
  Loader2,
  Mail,
  Pencil,
  Play,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Field, Modal, Switch, useToast } from "../components/ui";
import { api, type Connector, type ConnectorInput } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";

const AUTH_TYPES = ["none", "bearer", "header", "query", "basic"];
const DIALECTS = ["postgresql", "mysql", "sqlite"];
const SECURITY = ["ssl", "starttls", "none"];
type Kind = "openapi" | "database" | "email";

function KindIcon({ kind }: { kind: string }) {
  if (kind === "openapi") return <Cable size={16} />;
  if (kind === "email") return <Mail size={16} />;
  return <Database size={16} />;
}

/** External systems for agents: HTTP APIs (OpenAPI), databases (read-only SQL) and e-mail (SMTP). */
export default function ConnectorsPage() {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const [items, setItems] = useState<Connector[] | null>(null);
  const [editing, setEditing] = useState<Connector | Kind | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(
    () => api.connectors.list().then(setItems).catch(toast.error),
    [toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);
  const mayCreate = can("connectors", "edit");

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>{t("connectors.title")}</h1>
          <p className="subtitle">{t("connectors.subtitle")}</p>
        </div>
        {mayCreate && (
          <div className="row wrap">
            <button className="primary" onClick={() => setEditing("openapi")}>
              <Cable size={15} /> {t("connectors.addApi")}
            </button>
            <button className="primary" onClick={() => setEditing("database")}>
              <Database size={15} /> {t("connectors.addDb")}
            </button>
            <button className="primary" onClick={() => setEditing("email")}>
              <Mail size={15} /> {t("connectors.addEmail")}
            </button>
          </div>
        )}
      </div>
      {items?.length === 0 && (
        <div className="empty-state">{t("connectors.none")}</div>
      )}
      <div className="stack">
        {items?.map((c) => (
          <div
            key={c.id}
            className="card connector-card"
            onClick={() => setOpenId(c.id)}
          >
            <div className="row wrap">
              <KindIcon kind={c.kind} />
              <strong>{c.name}</strong>
              <span className="badge">
                {t(`connectors.kind.${c.kind}` as I18nKey)}
              </span>
              {c.title && <span className="muted small-text">{c.title}</span>}
              <div className="spacer" />
              {!c.enabled && (
                <span className="badge warn">{t("common.off")}</span>
              )}
              {c.allow_private && (
                <span className="badge">{t("connectors.local")}</span>
              )}
            </div>
            <div className="muted small-text" style={{ marginTop: 4 }}>
              {c.kind === "openapi"
                ? `${String(c.config.base_url ?? "")} · ${t("connectors.operationCount", { count: c.operation_count ?? 0 })}`
                : c.kind === "email"
                  ? `${String(c.config.from_address ?? "")} · ${String(c.config.host ?? "")}`
                  : `${String(c.config.dialect)} · ${String(c.config.host ?? c.config.path ?? "")}${c.config.database ? `/${String(c.config.database)}` : ""}`}
              {c.used_by.length > 0 &&
                ` · ${t("connectors.usedBy", { names: c.used_by.map((u) => u.agent).join(", ") })}`}
            </div>
            {c.description && <div className="small-text">{c.description}</div>}
            {c.last_error && (
              <div className="error-text small-text">
                {c.last_error.slice(0, 300)}
              </div>
            )}
          </div>
        ))}
      </div>

      {editing && (
        <ConnectorDialog
          connector={typeof editing === "string" ? null : editing}
          kind={typeof editing === "string" ? editing : (editing.kind as Kind)}
          onClose={() => setEditing(null)}
          onSaved={(c) => {
            setEditing(null);
            load();
            setOpenId(c.id);
          }}
        />
      )}
      {openId && (
        <ConnectorPanel
          id={openId}
          onClose={() => setOpenId(null)}
          onEdit={(c) => {
            setOpenId(null);
            setEditing(c);
          }}
          onChange={load}
        />
      )}
    </div>
  );
}

function ConnectorDialog({
  connector,
  kind,
  onClose,
  onSaved,
}: {
  connector: Connector | null;
  kind: Kind;
  onClose: () => void;
  onSaved: (c: Connector) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [name, setName] = useState(connector?.name ?? "");
  const [description, setDescription] = useState(connector?.description ?? "");
  const [enabled, setEnabled] = useState(connector?.enabled ?? true);
  const [config, setConfig] = useState<Record<string, unknown>>(
    connector?.config ??
      (kind === "openapi"
        ? { spec_url: "", base_url: "", auth: { type: "none", name: "" } }
        : kind === "email"
          ? {
              host: "smtp.gmail.com",
              port: 465,
              security: "ssl",
              username: "",
              from_address: "",
              from_name: "",
              signature: "",
              bcc_self: false,
              allowed_domains: [],
              max_attachment_mb: 15,
              approval: true,
            }
          : {
              dialect: "postgresql",
              host: "",
              port: "",
              database: "",
              user: "",
              path: "",
              max_rows: 200,
              timeout: 30,
            }),
  );
  const [specText, setSpecText] = useState("");
  const [secret, setSecret] = useState("");
  const [username, setUsername] = useState(connector?.secret_username ?? "");
  const [saving, setSaving] = useState(false);
  const set = (patch: Record<string, unknown>) =>
    setConfig((c) => ({ ...c, ...patch }));
  const str = (k: string) => String(config[k] ?? "");
  const auth = (config.auth as { type: string; name: string } | undefined) ?? {
    type: "none",
    name: "",
  };

  const save = async () => {
    setSaving(true);
    const secretBody: Record<string, string> | null =
      kind === "openapi"
        ? secret || username !== (connector?.secret_username ?? "")
          ? { ...(secret ? { value: secret } : {}), username }
          : null
        : secret
          ? { password: secret }
          : null;
    const body: ConnectorInput = {
      name,
      description,
      kind,
      config,
      enabled,
      spec_text: specText || null,
      secret: secretBody,
    };
    try {
      onSaved(
        connector
          ? await api.connectors.update(connector.id, body)
          : await api.connectors.create(body),
      );
    } catch (e) {
      toast.error(e);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      wide
      title={
        connector
          ? `${t("common.edit")}: ${connector.name}`
          : kind === "openapi"
            ? t("connectors.addApi")
            : kind === "email"
              ? t("connectors.addEmail")
              : t("connectors.addDb")
      }
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" disabled={saving || !name} onClick={save}>
            {saving && <Loader2 size={14} className="spin" />}{" "}
            {t("common.save")}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="grid-2">
          <Field label={t("connectors.name")} hint={t("connectors.nameHint")}>
            <input
              value={name}
              placeholder={
                kind === "openapi"
                  ? "crm"
                  : kind === "email"
                    ? "email"
                    : "sklad"
              }
              onChange={(e) => setName(e.target.value.toLowerCase())}
            />
          </Field>
          <Field
            label={t("connectors.description")}
            hint={t("connectors.descriptionHint")}
          >
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </Field>
        </div>

        {kind === "email" ? (
          <>
            <p className="field-hint" style={{ margin: 0 }}>
              {t("connectors.emailHint")}
            </p>
            <div className="grid-2">
              <Field label={t("connectors.smtpHost")}>
                <input
                  value={str("host")}
                  placeholder="smtp.gmail.com"
                  onChange={(e) => set({ host: e.target.value })}
                />
              </Field>
              <div className="grid-2">
                <Field label={t("connectors.security")}>
                  <select
                    value={str("security") || "ssl"}
                    onChange={(e) =>
                      set({
                        security: e.target.value,
                        port: e.target.value === "ssl" ? 465 : 587,
                      })
                    }
                  >
                    {SECURITY.map((x) => (
                      <option key={x} value={x}>
                        {t(`connectors.security.${x}` as I18nKey)}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label={t("connectors.port")}>
                  <input
                    value={str("port")}
                    onChange={(e) => set({ port: e.target.value })}
                  />
                </Field>
              </div>
              <Field label={t("connectors.username")}>
                <input
                  value={str("username")}
                  autoComplete="off"
                  placeholder="jan.novak@example.com"
                  onChange={(e) => set({ username: e.target.value })}
                />
              </Field>
              <Field
                label={t("connectors.password")}
                hint={
                  connector?.has_secret
                    ? t("connectors.secretKept")
                    : t("connectors.appPasswordHint")
                }
              >
                <input
                  type="password"
                  autoComplete="new-password"
                  value={secret}
                  placeholder={connector?.has_secret ? "••••••••" : ""}
                  onChange={(e) => setSecret(e.target.value)}
                />
              </Field>
              <Field
                label={t("connectors.fromAddress")}
                hint={t("connectors.fromAddressHint")}
              >
                <input
                  value={str("from_address")}
                  onChange={(e) => set({ from_address: e.target.value })}
                />
              </Field>
              <Field label={t("connectors.fromName")}>
                <input
                  value={str("from_name")}
                  placeholder="Jan Novák"
                  onChange={(e) => set({ from_name: e.target.value })}
                />
              </Field>
            </div>
            <Field label={t("connectors.signature")}>
              <textarea
                rows={3}
                value={str("signature")}
                onChange={(e) => set({ signature: e.target.value })}
              />
            </Field>
            <div className="grid-2">
              <Field
                label={t("connectors.allowedDomains")}
                hint={t("connectors.allowedDomainsHint")}
              >
                <input
                  value={
                    Array.isArray(config.allowed_domains)
                      ? (config.allowed_domains as string[]).join(", ")
                      : str("allowed_domains")
                  }
                  onChange={(e) => set({ allowed_domains: e.target.value })}
                />
              </Field>
              <Field label={t("connectors.maxAttachment")}>
                <input
                  type="number"
                  min={1}
                  max={25}
                  value={Number(config.max_attachment_mb ?? 15)}
                  onChange={(e) =>
                    set({ max_attachment_mb: Number(e.target.value) })
                  }
                />
              </Field>
            </div>
            <div className="grid-2">
              <Field
                label={t("connectors.imapHost")}
                hint={t("connectors.imapHint")}
              >
                <input
                  value={str("imap_host")}
                  placeholder="imap.gmail.com"
                  onChange={(e) => set({ imap_host: e.target.value })}
                />
              </Field>
              <Field label={t("connectors.imapFolder")}>
                <input
                  value={str("imap_folder") || "INBOX"}
                  onChange={(e) => set({ imap_folder: e.target.value })}
                />
              </Field>
            </div>
            <Switch
              checked={config.approval !== false}
              onChange={(v) => set({ approval: v })}
              label={t("connectors.emailApproval")}
            />
            <Switch
              checked={!!config.bcc_self}
              onChange={(v) => set({ bcc_self: v })}
              label={t("connectors.bccSelf")}
            />
          </>
        ) : kind === "openapi" ? (
          <>
            <Field
              label={t("connectors.specUrl")}
              hint={t("connectors.specUrlHint")}
            >
              <input
                value={str("spec_url")}
                placeholder="https://api.example.com/openapi.json"
                onChange={(e) => set({ spec_url: e.target.value })}
              />
            </Field>
            <Field label={t("connectors.specFile")}>
              <input
                type="file"
                accept=".json,.yaml,.yml"
                onChange={async (e) => {
                  const f = e.target.files?.[0];
                  if (f) setSpecText(await f.text());
                }}
              />
            </Field>
            <Field
              label={t("connectors.baseUrl")}
              hint={t("connectors.baseUrlHint")}
            >
              <input
                value={str("base_url")}
                placeholder="https://api.example.com/v1"
                onChange={(e) => set({ base_url: e.target.value })}
              />
            </Field>
            <div className="grid-2">
              <Field label={t("connectors.auth")}>
                <select
                  value={auth.type}
                  onChange={(e) =>
                    set({ auth: { ...auth, type: e.target.value } })
                  }
                >
                  {AUTH_TYPES.map((a) => (
                    <option key={a} value={a}>
                      {t(`connectors.auth.${a}` as I18nKey)}
                    </option>
                  ))}
                </select>
              </Field>
              {(auth.type === "header" || auth.type === "query") && (
                <Field label={t("connectors.authName")}>
                  <input
                    value={auth.name}
                    placeholder={
                      auth.type === "header" ? "X-API-Key" : "api_key"
                    }
                    onChange={(e) =>
                      set({ auth: { ...auth, name: e.target.value } })
                    }
                  />
                </Field>
              )}
              {auth.type === "basic" && (
                <Field label={t("connectors.username")}>
                  <input
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                  />
                </Field>
              )}
              {auth.type !== "none" && (
                <Field
                  label={t("connectors.secret")}
                  hint={
                    connector?.has_secret
                      ? t("connectors.secretKept")
                      : undefined
                  }
                >
                  <input
                    type="password"
                    autoComplete="off"
                    value={secret}
                    placeholder={connector?.has_secret ? "••••••••" : ""}
                    onChange={(e) => setSecret(e.target.value)}
                  />
                </Field>
              )}
            </div>
          </>
        ) : (
          <>
            <Field label={t("connectors.dialect")}>
              <select
                value={str("dialect")}
                onChange={(e) => set({ dialect: e.target.value })}
              >
                {DIALECTS.map((d) => (
                  <option key={d} value={d}>
                    {t(`connectors.dialect.${d}` as I18nKey)}
                  </option>
                ))}
              </select>
            </Field>
            {config.dialect === "sqlite" ? (
              <Field
                label={t("connectors.path")}
                hint={t("connectors.pathHint")}
              >
                <input
                  value={str("path")}
                  placeholder="data.db"
                  onChange={(e) => set({ path: e.target.value })}
                />
              </Field>
            ) : (
              <div className="grid-2">
                <Field label={t("connectors.host")}>
                  <input
                    value={str("host")}
                    placeholder="db.example.com"
                    onChange={(e) => set({ host: e.target.value })}
                  />
                </Field>
                <Field label={t("connectors.port")}>
                  <input
                    value={str("port")}
                    placeholder={config.dialect === "mysql" ? "3306" : "5432"}
                    onChange={(e) => set({ port: e.target.value })}
                  />
                </Field>
                <Field label={t("connectors.database")}>
                  <input
                    value={str("database")}
                    onChange={(e) => set({ database: e.target.value })}
                  />
                </Field>
                <Field
                  label={t("connectors.user")}
                  hint={t("connectors.userHint")}
                >
                  <input
                    value={str("user")}
                    onChange={(e) => set({ user: e.target.value })}
                  />
                </Field>
                <Field
                  label={t("connectors.password")}
                  hint={
                    connector?.has_secret
                      ? t("connectors.secretKept")
                      : undefined
                  }
                >
                  <input
                    type="password"
                    autoComplete="off"
                    value={secret}
                    placeholder={connector?.has_secret ? "••••••••" : ""}
                    onChange={(e) => setSecret(e.target.value)}
                  />
                </Field>
              </div>
            )}
            <div className="grid-2">
              <Field label={t("connectors.maxRows")}>
                <input
                  type="number"
                  min={1}
                  max={1000}
                  value={Number(config.max_rows ?? 200)}
                  onChange={(e) => set({ max_rows: Number(e.target.value) })}
                />
              </Field>
              <Field label={t("connectors.timeout")}>
                <input
                  type="number"
                  min={1}
                  max={300}
                  value={Number(config.timeout ?? 30)}
                  onChange={(e) => set({ timeout: Number(e.target.value) })}
                />
              </Field>
            </div>
            <p className="field-hint">{t("connectors.readOnlyHint")}</p>
          </>
        )}
        <Switch
          checked={enabled}
          onChange={setEnabled}
          label={t("connectors.enabled")}
        />
      </div>
    </Modal>
  );
}

function ConnectorPanel({
  id,
  onClose,
  onEdit,
  onChange,
}: {
  id: string;
  onClose: () => void;
  onEdit: (c: Connector) => void;
  onChange: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const [c, setC] = useState<Connector | null>(null);
  const [op, setOp] = useState("");
  const [args, setArgs] = useState("{}");
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<{ ok: boolean; result: string } | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.connectors.get(id).then(setC).catch(toast.error);
  }, [id, toast.error]);
  if (!c) return null;
  const mayEdit = can("connectors", "edit", c.id);

  const run = async (body: Parameters<typeof api.connectors.test>[1]) => {
    setBusy(true);
    try {
      setResult(await api.connectors.test(c.id, body));
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };
  const setOperation = async (
    opId: string,
    patch: { enabled?: boolean; approval?: boolean },
  ) => {
    try {
      setC(await api.connectors.operations(c.id, { [opId]: patch }));
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <Modal wide title={c.name} onClose={onClose}>
      <div className="stack">
        <div className="row wrap">
          <span className="badge">
            {t(`connectors.kind.${c.kind}` as I18nKey)}
          </span>
          <span className="muted small-text">
            {String(c.config.base_url ?? c.config.host ?? c.config.path ?? "")}
          </span>
          <div className="spacer" />
          {mayEdit && (
            <>
              <button className="small" onClick={() => onEdit(c)}>
                <Pencil size={13} /> {t("common.edit")}
              </button>
              <button
                className="small danger"
                onClick={async () => {
                  if (!confirm(t("common.confirmDelete", { name: c.name })))
                    return;
                  await api.connectors.remove(c.id);
                  onChange();
                  onClose();
                }}
              >
                <Trash2 size={13} />
              </button>
            </>
          )}
        </div>

        {c.kind === "openapi" && (
          <>
            <h3 style={{ margin: 0 }}>{t("connectors.operations")}</h3>
            <p className="field-hint" style={{ margin: 0 }}>
              {t("connectors.operationsHint")}
            </p>
            <div className="scroll-table">
              <table>
                <tbody>
                  {c.operations?.map((o) => (
                    <tr key={o.id}>
                      <td>
                        <span
                          className={`badge method-${o.method.toLowerCase()}`}
                        >
                          {o.method}
                        </span>
                      </td>
                      <td>
                        <code>{o.path}</code>
                        <div className="muted small-text">{o.summary}</div>
                      </td>
                      <td>
                        <Switch
                          checked={o.enabled}
                          disabled={!mayEdit}
                          onChange={(v) => setOperation(o.id, { enabled: v })}
                          label={t("connectors.allowed")}
                        />
                      </td>
                      <td>
                        <Switch
                          checked={o.approval}
                          disabled={!mayEdit}
                          onChange={(v) => setOperation(o.id, { approval: v })}
                          label={t("connectors.approval")}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {mayEdit && (
              <div className="card stack">
                <strong>{t("connectors.try")}</strong>
                <select value={op} onChange={(e) => setOp(e.target.value)}>
                  <option value="">—</option>
                  {c.operations?.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.method} {o.path} {o.summary ? `– ${o.summary}` : ""}
                    </option>
                  ))}
                </select>
                {op && (
                  <Field
                    label={t("connectors.arguments")}
                    hint={Object.keys(
                      c.operations?.find((o) => o.id === op)?.parameters
                        .properties ?? {},
                    ).join(", ")}
                  >
                    <textarea
                      rows={4}
                      className="mono"
                      value={args}
                      onChange={(e) => setArgs(e.target.value)}
                    />
                  </Field>
                )}
                <button
                  disabled={!op || busy}
                  onClick={() => {
                    let parsed: Record<string, unknown>;
                    try {
                      parsed = JSON.parse(args || "{}");
                    } catch {
                      return toast.error(new Error(t("connectors.badJson")));
                    }
                    run({ operation: op, arguments: parsed });
                  }}
                >
                  {busy ? (
                    <Loader2 size={14} className="spin" />
                  ) : (
                    <Play size={14} />
                  )}{" "}
                  {t("connectors.call")}
                </button>
              </div>
            )}
          </>
        )}

        {c.kind === "email" && (
          <div className="card stack">
            <div className="muted small-text">
              {t("connectors.emailTool", { tool: `mail_${c.name}_send` })}
              {" · "}
              {c.config.approval !== false
                ? t("connectors.emailApproval")
                : t("connectors.emailNoApproval")}
            </div>
            {mayEdit && (
              <div className="row wrap">
                <button disabled={busy} onClick={() => run({})}>
                  {busy ? (
                    <Loader2 size={14} className="spin" />
                  ) : (
                    <Mail size={14} />
                  )}{" "}
                  {t("connectors.checkLogin")}
                </button>
              </div>
            )}
          </div>
        )}

        {c.kind === "database" && mayEdit && (
          <div className="card stack">
            <div className="row wrap">
              <button disabled={busy} onClick={() => run({})}>
                {busy ? (
                  <Loader2 size={14} className="spin" />
                ) : (
                  <Database size={14} />
                )}{" "}
                {t("connectors.showSchema")}
              </button>
            </div>
            <Field label={t("connectors.query")}>
              <textarea
                rows={3}
                className="mono"
                value={sql}
                placeholder="SELECT * FROM … LIMIT 10"
                onChange={(e) => setSql(e.target.value)}
              />
            </Field>
            <button disabled={!sql.trim() || busy} onClick={() => run({ sql })}>
              <Play size={14} /> {t("connectors.runQuery")}
            </button>
          </div>
        )}
        {result && (
          <pre className={`connector-result${result.ok ? "" : " error"}`}>
            {result.result}
          </pre>
        )}
        {c.used_by.length > 0 && (
          <div className="muted small-text">
            {t("connectors.usedBy", {
              names: c.used_by.map((u) => u.agent).join(", "),
            })}
          </div>
        )}
      </div>
    </Modal>
  );
}
