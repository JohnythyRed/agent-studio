import {
  Braces,
  Copy,
  Plus,
  RefreshCw,
  Send,
  Trash2,
  Webhook,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api, type WebhookEvent, type WebhookRow } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, Switch, useToast } from "./ui";

const EVENTS: WebhookEvent[] = [
  "run_finished",
  "approval_required",
  "question_asked",
];

const EXAMPLE_SCHEMA = `{
  "type": "object",
  "properties": {
    "summary": { "type": "string" },
    "priority": { "type": "string", "enum": ["low", "medium", "high"] },
    "tags": { "type": "array", "items": { "type": "string" } }
  },
  "required": ["summary", "priority"]
}`;

/** Structured output (JSON schema) of a room. Edits room.config.output through `onChange`. */
export function OutputSchemaSection({
  schema,
  onChange,
}: {
  schema: Record<string, unknown> | null;
  onChange: (schema: Record<string, unknown> | null) => void;
}) {
  const { t } = useI18n();
  const [text, setText] = useState(() =>
    schema ? JSON.stringify(schema, null, 2) : EXAMPLE_SCHEMA,
  );
  const [error, setError] = useState("");
  const apply = (value: string) => {
    setText(value);
    try {
      const parsed = JSON.parse(value);
      if (
        typeof parsed !== "object" ||
        Array.isArray(parsed) ||
        parsed === null
      )
        throw new Error("object");
      setError("");
      onChange(parsed);
    } catch {
      setError(t("output.invalidJson"));
    }
  };
  return (
    <div>
      <h3 className="row" style={{ margin: 0 }}>
        <Braces size={17} /> {t("output.title")}
      </h3>
      <p className="field-hint">{t("output.hint")}</p>
      <Switch
        checked={!!schema}
        onChange={(v) => (v ? apply(text) : onChange(null))}
        label={t("output.enable")}
      />
      {schema && (
        <Field
          label={t("output.schema")}
          hint={error || t("output.schemaHint")}
        >
          <textarea
            rows={10}
            spellCheck={false}
            style={{ fontFamily: "monospace", fontSize: 12.5 }}
            value={text}
            onChange={(e) => apply(e.target.value)}
          />
        </Field>
      )}
    </div>
  );
}

/** Outgoing webhooks of a room (saved immediately, independent of the room form). */
export function WebhooksSection({ roomId }: { roomId: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const [hooks, setHooks] = useState<WebhookRow[]>([]);
  const [secret, setSecret] = useState<{ id: string; value: string } | null>(
    null,
  );
  const [draft, setDraft] = useState({
    name: "",
    url: "",
    events: ["run_finished"] as WebhookEvent[],
  });

  const load = () =>
    api.webhooks
      .list(roomId)
      .then(setHooks)
      .catch(() => {});
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roomId]);

  const create = async () => {
    try {
      const hook = await api.webhooks.create(roomId, {
        ...draft,
        enabled: true,
      });
      setSecret({ id: hook.id, value: hook.secret ?? "" });
      setDraft({ name: "", url: "", events: ["run_finished"] });
      load();
    } catch (e) {
      toast.error(e);
    }
  };

  const update = async (h: WebhookRow, patch: Partial<WebhookRow>) => {
    try {
      const next = { ...h, ...patch };
      await api.webhooks.update(h.id, {
        name: next.name,
        url: next.url,
        events: next.events,
        enabled: next.enabled,
      });
      load();
    } catch (e) {
      toast.error(e);
    }
  };

  const toggleEvent = (
    events: WebhookEvent[],
    ev: WebhookEvent,
    on: boolean,
  ) => (on ? [...events, ev] : events.filter((x) => x !== ev));

  return (
    <div>
      <h3 className="row" style={{ margin: 0 }}>
        <Webhook size={17} /> {t("webhooks.title")}
      </h3>
      <p className="field-hint">{t("webhooks.hint")}</p>
      <div className="stack" style={{ gap: 8 }}>
        {hooks.map((h) => (
          <div
            key={h.id}
            className="card stack"
            style={{ gap: 6, padding: 10 }}
          >
            <div className="row">
              <strong>{h.name || h.url}</strong>
              <div className="spacer" />
              <Switch
                checked={h.enabled}
                onChange={(v) => update(h, { enabled: v })}
                label=""
              />
              <button
                className="small"
                type="button"
                onClick={async () => {
                  const res = await api.webhooks.test(h.id);
                  if (res.ok)
                    toast.ok(t("webhooks.testOk", { status: res.status }));
                  else toast.error(new Error(res.status));
                  load();
                }}
              >
                <Send size={13} /> {t("common.test")}
              </button>
              <button
                className="ghost icon"
                type="button"
                title={t("webhooks.regenerate")}
                onClick={async () => {
                  if (!confirm(t("webhooks.regenerateConfirm"))) return;
                  const res = await api.webhooks.regenerate(h.id);
                  setSecret({ id: h.id, value: res.secret ?? "" });
                  load();
                }}
              >
                <RefreshCw size={14} />
              </button>
              <button
                className="ghost icon"
                type="button"
                onClick={async () => {
                  if (
                    !confirm(
                      t("common.confirmDelete", { name: h.name || h.url }),
                    )
                  )
                    return;
                  await api.webhooks.remove(h.id);
                  load();
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
            <code
              className="small-text muted"
              style={{ wordBreak: "break-all" }}
            >
              {h.url}
            </code>
            <div className="row wrap" style={{ gap: 14 }}>
              {EVENTS.map((ev) => (
                <label key={ev} className="check small-text">
                  <input
                    type="checkbox"
                    checked={h.events.includes(ev)}
                    onChange={(e) =>
                      update(h, {
                        events: toggleEvent(h.events, ev, e.target.checked),
                      })
                    }
                  />
                  {t(`webhooks.event.${ev}` as I18nKey)}
                </label>
              ))}
            </div>
            <div className="small-text muted">
              {t("webhooks.secret")}: <code>{h.secret_hint}</code>
              {h.last_status && (
                <>
                  {" · "}
                  {t("webhooks.last")}:{" "}
                  <span
                    className={
                      h.last_status.startsWith("2") ? "ok-text" : "error-text"
                    }
                  >
                    {h.last_status}
                  </span>
                </>
              )}
            </div>
            {secret?.id === h.id && (
              <div className="notice stack" style={{ gap: 6 }}>
                <strong>{t("webhooks.secretOnce")}</strong>
                <div className="row">
                  <input
                    readOnly
                    value={secret.value}
                    onFocus={(e) => e.target.select()}
                    style={{ fontFamily: "monospace" }}
                  />
                  <button
                    type="button"
                    onClick={() => {
                      navigator.clipboard?.writeText(secret.value);
                      toast.ok(t("schedules.copied"));
                    }}
                  >
                    <Copy size={14} />
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
        <div className="grid-2">
          <Field label={t("common.name")}>
            <input
              value={draft.name}
              placeholder="CRM"
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            />
          </Field>
          <Field label="URL">
            <input
              value={draft.url}
              placeholder="https://example.com/agent-studio"
              onChange={(e) => setDraft({ ...draft, url: e.target.value })}
            />
          </Field>
        </div>
        <div className="row wrap" style={{ gap: 14 }}>
          {EVENTS.map((ev) => (
            <label key={ev} className="check small-text">
              <input
                type="checkbox"
                checked={draft.events.includes(ev)}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    events: toggleEvent(draft.events, ev, e.target.checked),
                  })
                }
              />
              {t(`webhooks.event.${ev}` as I18nKey)}
            </label>
          ))}
          <div className="spacer" />
          <button
            type="button"
            onClick={create}
            disabled={
              !/^https?:\/\/./.test(draft.url) || draft.events.length === 0
            }
          >
            <Plus size={14} /> {t("webhooks.add")}
          </button>
        </div>
      </div>
    </div>
  );
}
