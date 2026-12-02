import {
  Copy,
  Loader2,
  MessageCircle,
  Pencil,
  Plus,
  Send,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  type ChannelGuard,
  type ChannelKind,
  type ChatChannel,
  type ChatChannelInput,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, Modal, Switch, useToast } from "./ui";

const KINDS: ChannelKind[] = ["slack", "teams", "discord"];

// Fields per platform: [key, secret?]
const FIELDS: Record<ChannelKind, [string, boolean][]> = {
  slack: [
    ["bot_token", true],
    ["signing_secret", true],
    ["post_to", false],
  ],
  teams: [
    ["app_id", false],
    ["app_password", true],
    ["tenant_id", false],
  ],
  discord: [
    ["channel_ids", false],
    ["application_id", false],
    ["public_key", false],
    ["bot_token", true],
    ["guild_id", false],
    ["post_to", false],
  ],
};

const DEFAULT_GUARD: ChannelGuard = {
  max_message_chars: 4000,
  per_user_per_hour: 20,
  per_channel_per_hour: 120,
  daily_budget_usd: 5,
  max_cost_per_run_usd: 0.5,
  tools: "safe",
  injection: "block",
  allowed_user_ids: [],
  approvals: "owner",
};

export function useWebhookBase() {
  const [base, setBase] = useState(window.location.origin);
  useEffect(() => {
    api.settings
      .get()
      .then((s) => s.public_base_url && setBase(s.public_base_url))
      .catch(() => {});
  }, []);
  return base;
}

/** Chat channels of a room (Slack, Teams, Discord): only the manager speaks there. */
export function RoomChannels({ roomId }: { roomId: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<ChatChannel[]>([]);
  const [editing, setEditing] = useState<ChatChannel | ChannelKind | null>(
    null,
  );
  const [log, setLog] = useState<ChatChannel | null>(null);
  const load = useCallback(
    () => api.channels.list(roomId).then(setItems).catch(toast.error),
    [roomId, toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="stack">
      <h3 style={{ margin: 0 }}>{t("channels.title")}</h3>
      <p className="field-hint" style={{ margin: 0 }}>
        {t("channels.hint")}
      </p>
      {items.map((c) => (
        <div
          key={c.id}
          className="tool-row"
          style={{ gridTemplateColumns: "1fr" }}
        >
          <div className="row wrap">
            <MessageCircle size={15} />
            <strong>{t(`channels.kind.${c.kind}` as I18nKey)}</strong>
            <span className="muted small-text">{c.name}</span>
            {!c.enabled && (
              <span className="badge warn">{t("common.off")}</span>
            )}
            <div className="spacer" />
            <button className="small" onClick={() => setLog(c)}>
              {t("channels.log")}
            </button>
            <button className="small" onClick={() => setEditing(c)}>
              <Pencil size={13} />
            </button>
            <button
              className="small danger"
              onClick={async () => {
                if (
                  !confirm(
                    t("common.confirmDelete", { name: c.name || c.kind }),
                  )
                )
                  return;
                await api.channels.remove(c.id);
                load();
              }}
            >
              <Trash2 size={13} />
            </button>
          </div>
          <div className="muted small-text">
            {c.last_message_at
              ? t("channels.lastMessage", {
                  at: new Date(c.last_message_at).toLocaleString(),
                })
              : t("channels.noMessages")}
          </div>
          {c.last_error && (
            <div className="error-text small-text">{c.last_error}</div>
          )}
        </div>
      ))}
      <div className="row wrap">
        {KINDS.map((k) => (
          <button key={k} className="small" onClick={() => setEditing(k)}>
            <Plus size={13} /> {t(`channels.kind.${k}` as I18nKey)}
          </button>
        ))}
      </div>
      {editing && (
        <ChannelDialog
          roomId={roomId}
          channel={typeof editing === "string" ? null : editing}
          kind={typeof editing === "string" ? editing : editing.kind}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
      {log && <ChannelLog channel={log} onClose={() => setLog(null)} />}
    </div>
  );
}

function ChannelDialog({
  roomId,
  channel,
  kind,
  onClose,
  onSaved,
}: {
  roomId: string;
  channel: ChatChannel | null;
  kind: ChannelKind;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const base = useWebhookBase();
  const [name, setName] = useState(channel?.name ?? "");
  const [enabled, setEnabled] = useState(channel?.enabled ?? true);
  const [config, setConfig] = useState<Record<string, string>>(
    channel?.config ?? {},
  );
  const [secret, setSecret] = useState<Record<string, string>>({});
  const [guard, setGuard] = useState<ChannelGuard>({
    ...DEFAULT_GUARD,
    ...(channel?.guard ?? {}),
  });
  const [summary, setSummary] = useState(
    channel?.summary ?? {
      enabled: false,
      time: "08:30",
      timezone: "Europe/Prague",
    },
  );
  const [saved, setSaved] = useState<ChatChannel | null>(channel);
  const [busy, setBusy] = useState(false);
  const g = (patch: Partial<ChannelGuard>) =>
    setGuard((x) => ({ ...x, ...patch }));
  const endpoint = saved ? `${base}${saved.endpoint}` : "";

  const save = async () => {
    setBusy(true);
    const body: ChatChannelInput = {
      kind,
      name,
      config,
      secret: Object.keys(secret).length ? secret : null,
      guard,
      enabled,
      summary,
    };
    try {
      const out = saved
        ? await api.channels.update(saved.id, body)
        : await api.channels.create(roomId, body);
      setSaved(out);
      setSecret({});
      toast.ok(t("common.saved"));
      if (channel) onSaved();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      wide
      title={t(`channels.kind.${kind}` as I18nKey)}
      onClose={saved && !channel ? onSaved : onClose}
      footer={
        <>
          <button onClick={saved && !channel ? onSaved : onClose}>
            {t("common.close")}
          </button>
          <button className="primary" disabled={busy} onClick={save}>
            {busy && <Loader2 size={14} className="spin" />} {t("common.save")}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="notice small-text channel-guide">
          <strong>{t("channels.guideTitle")}</strong>
          <ol>
            {[1, 2, 3, 4, 5].map((n) => {
              const key = `channels.guide.${kind}.${n}` as I18nKey;
              const text = t(key);
              return text === key ? null : <li key={n}>{text}</li>;
            })}
          </ol>
          <div>
            {t("channels.endpoint")}{" "}
            {endpoint ? (
              <code
                className="copyable"
                onClick={() => navigator.clipboard?.writeText(endpoint)}
              >
                {endpoint} <Copy size={11} />
              </code>
            ) : (
              <em>{t("channels.endpointAfterSave")}</em>
            )}
          </div>
          {base.startsWith("http://localhost") ||
          base.startsWith("http://127.") ? (
            <div className="error-text">{t("channels.needPublic")}</div>
          ) : null}
        </div>

        <div className="grid-2">
          <Field label={t("channels.name")}>
            <input
              value={name}
              placeholder={kind === "slack" ? "#obchod" : ""}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          {kind === "discord" && (
            <label className="check" style={{ gridColumn: "1 / -1" }}>
              <input
                type="checkbox"
                checked={config.gateway === "true"}
                onChange={(e) =>
                  setConfig((c) => ({
                    ...c,
                    gateway: e.target.checked ? "true" : "",
                  }))
                }
              />
              <span>
                <strong>{t("channels.discordGateway")}</strong>{" "}
                <span className="muted small-text">
                  {t("channels.discordGatewayHint")}
                </span>
              </span>
            </label>
          )}
          {FIELDS[kind].map(([key, isSecret]) => (
            <Field
              key={key}
              label={t(`channels.field.${key}` as I18nKey)}
              hint={
                isSecret && saved?.secrets_set[key]
                  ? t("channels.secretKept")
                  : undefined
              }
            >
              {isSecret ? (
                <input
                  type="password"
                  autoComplete="off"
                  value={secret[key] ?? ""}
                  placeholder={saved?.secrets_set[key] ? "••••••••" : ""}
                  onChange={(e) =>
                    setSecret((s) => ({ ...s, [key]: e.target.value }))
                  }
                />
              ) : (
                <input
                  value={config[key] ?? ""}
                  onChange={(e) =>
                    setConfig((c) => ({ ...c, [key]: e.target.value }))
                  }
                />
              )}
            </Field>
          ))}
        </div>

        <h3 style={{ margin: "8px 0 0" }}>{t("channels.guard")}</h3>
        <p className="field-hint" style={{ margin: 0 }}>
          {t("channels.guardHint")}
        </p>
        <div className="grid-2">
          <Field label={t("channels.guard.tools")}>
            <select
              value={guard.tools}
              onChange={(e) =>
                g({ tools: e.target.value as ChannelGuard["tools"] })
              }
            >
              {(["safe", "all", "none"] as const).map((v) => (
                <option key={v} value={v}>
                  {t(`channels.guard.tools.${v}` as I18nKey)}
                </option>
              ))}
            </select>
          </Field>
          <Field label={t("channels.guard.injection")}>
            <select
              value={guard.injection}
              onChange={(e) =>
                g({ injection: e.target.value as ChannelGuard["injection"] })
              }
            >
              {(["block", "flag", "off"] as const).map((v) => (
                <option key={v} value={v}>
                  {t(`channels.guard.injection.${v}` as I18nKey)}
                </option>
              ))}
            </select>
          </Field>
          <Field label={t("channels.guard.approvals")}>
            <select
              value={guard.approvals}
              onChange={(e) =>
                g({ approvals: e.target.value as ChannelGuard["approvals"] })
              }
            >
              <option value="owner">
                {t("channels.guard.approvals.owner")}
              </option>
              <option value="editors">
                {t("channels.guard.approvals.editors")}
              </option>
            </select>
          </Field>
          <Field label={t("channels.guard.perUser")}>
            <input
              type="number"
              min={1}
              value={guard.per_user_per_hour}
              onChange={(e) => g({ per_user_per_hour: Number(e.target.value) })}
            />
          </Field>
          <Field label={t("channels.guard.perChannel")}>
            <input
              type="number"
              min={1}
              value={guard.per_channel_per_hour}
              onChange={(e) =>
                g({ per_channel_per_hour: Number(e.target.value) })
              }
            />
          </Field>
          <Field label={t("channels.guard.maxChars")}>
            <input
              type="number"
              min={1}
              value={guard.max_message_chars}
              onChange={(e) => g({ max_message_chars: Number(e.target.value) })}
            />
          </Field>
          <Field label={t("channels.guard.daily")}>
            <input
              type="number"
              min={0}
              step={0.5}
              value={guard.daily_budget_usd ?? ""}
              onChange={(e) =>
                g({
                  daily_budget_usd:
                    e.target.value === "" ? null : Number(e.target.value),
                })
              }
            />
          </Field>
          <Field label={t("channels.guard.perRun")}>
            <input
              type="number"
              min={0}
              step={0.1}
              value={guard.max_cost_per_run_usd ?? ""}
              onChange={(e) =>
                g({
                  max_cost_per_run_usd:
                    e.target.value === "" ? null : Number(e.target.value),
                })
              }
            />
          </Field>
        </div>

        <h3 style={{ margin: "8px 0 0" }}>{t("channels.summary")}</h3>
        <div className="row wrap">
          <Switch
            checked={summary.enabled}
            onChange={(v) => setSummary((s) => ({ ...s, enabled: v }))}
            label={t("channels.summaryDaily")}
          />
          <input
            type="time"
            style={{ width: "auto" }}
            value={summary.time}
            onChange={(e) =>
              setSummary((s) => ({ ...s, time: e.target.value }))
            }
          />
          <Switch
            checked={!!summary.weekdays_only}
            onChange={(v) => setSummary((s) => ({ ...s, weekdays_only: v }))}
            label={t("channels.weekdays")}
          />
          {saved && (
            <button
              className="small"
              onClick={() =>
                api.channels
                  .summaryNow(saved.id)
                  .then(() => toast.ok(t("channels.summarySent")))
                  .catch(toast.error)
              }
            >
              <Send size={13} /> {t("channels.summaryNow")}
            </button>
          )}
        </div>
        <p className="field-hint" style={{ margin: 0 }}>
          {t(`channels.summaryHint.${kind}` as I18nKey)}
        </p>
        {kind === "discord" && saved && (
          <button
            className="small"
            onClick={() =>
              api.channels
                .registerDiscord(saved.id)
                .then((r) =>
                  toast.ok(t("channels.registered", { count: r.commands })),
                )
                .catch(toast.error)
            }
          >
            {t("channels.registerCommands")}
          </button>
        )}
        <Switch
          checked={enabled}
          onChange={setEnabled}
          label={t("channels.enabled")}
        />
      </div>
    </Modal>
  );
}

function ChannelLog({
  channel,
  onClose,
}: {
  channel: ChatChannel;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [rows, setRows] = useState<
    Awaited<ReturnType<typeof api.channels.messages>>
  >([]);
  useEffect(() => {
    api.channels
      .messages(channel.id)
      .then(setRows)
      .catch(() => {});
  }, [channel.id]);
  return (
    <Modal wide title={t("channels.log")} onClose={onClose}>
      {rows.length === 0 ? (
        <div className="muted">{t("channels.noMessages")}</div>
      ) : (
        <div className="scroll-table">
          <table>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td className="small-text muted">
                    {new Date(r.at).toLocaleString()}
                  </td>
                  <td>
                    <span className={`badge outcome-${r.outcome}`}>
                      {t(`channels.outcome.${r.outcome}` as I18nKey)}
                    </span>
                  </td>
                  <td className="small-text">
                    {r.preview}
                    {r.reason && <div className="error-text">{r.reason}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Modal>
  );
}

/** Your linked chat accounts (Account page). */
export function ChatAccountsCard() {
  const { t } = useI18n();
  const toast = useToast();
  const [rows, setRows] = useState<
    Awaited<ReturnType<typeof api.channels.accounts>>
  >([]);
  const [code, setCode] = useState<{ code: string; minutes: number } | null>(
    null,
  );
  const load = useCallback(
    () =>
      api.channels
        .accounts()
        .then(setRows)
        .catch(() => {}),
    [],
  );
  useEffect(() => {
    load();
  }, [load]);
  return (
    <div className="card stack">
      <div className="row">
        <h2 className="row" style={{ margin: 0 }}>
          <MessageCircle size={18} /> {t("chatAccounts.title")}
        </h2>
        <div className="spacer" />
        <button
          className="primary"
          onClick={() =>
            api.channels.linkCode().then(setCode).catch(toast.error)
          }
        >
          <Plus size={15} /> {t("chatAccounts.link")}
        </button>
      </div>
      <p className="field-hint" style={{ margin: 0 }}>
        {t("chatAccounts.hint")}
      </p>
      {code && (
        <div className="notice stack" style={{ gap: 6 }}>
          <div>{t("chatAccounts.codeIntro", { minutes: code.minutes })}</div>
          <code
            className="link-code copyable"
            onClick={() => navigator.clipboard?.writeText(`link ${code.code}`)}
          >
            link {code.code} <Copy size={12} />
          </code>
          <div className="small-text muted">
            {t("chatAccounts.codeDiscord", { code: code.code })}
          </div>
        </div>
      )}
      {rows.length === 0 && (
        <div className="muted small-text">{t("chatAccounts.none")}</div>
      )}
      {rows.map((r) => (
        <div key={r.id} className="row">
          <span className="badge">
            {t(`channels.kind.${r.kind}` as I18nKey)}
          </span>
          <span>{r.display_name}</span>
          <span className="muted small-text">
            {new Date(r.created_at).toLocaleDateString()}
          </span>
          <div className="spacer" />
          <button
            className="small danger"
            onClick={async () => {
              await api.channels.unlink(r.id);
              load();
            }}
          >
            <Trash2 size={13} />
          </button>
        </div>
      ))}
    </div>
  );
}
