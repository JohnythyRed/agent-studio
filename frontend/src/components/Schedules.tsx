import {
  CalendarClock,
  Copy,
  Pencil,
  Play,
  Plus,
  Trash2,
  Webhook,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  api,
  type Schedule,
  type ScheduleInput,
  type ScheduleTrigger,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, Modal, Switch, useToast } from "./ui";

const DAYS = [0, 1, 2, 3, 4, 5, 6];

function describeTrigger(
  tr: ScheduleTrigger,
  t: ReturnType<typeof useI18n>["t"],
) {
  switch (tr.type) {
    case "interval":
      return t("schedules.everyMinutes", { n: tr.minutes });
    case "daily":
      return t("schedules.dailyAt", { time: tr.time });
    case "weekly":
      return t("schedules.weeklyAt", {
        days: tr.days.map((d) => t(`schedules.day.${d}` as I18nKey)).join(", "),
        time: tr.time,
      });
    case "monthly":
      return t("schedules.monthlyAt", { day: tr.day, time: tr.time });
    default:
      return t("schedules.manualOnly");
  }
}

function formatWhen(iso: string | null) {
  return iso
    ? new Date(
        iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`,
      ).toLocaleString()
    : "—";
}

/** Drawer with the room's schedules: timetable, manual runs and webhooks. */
export default function SchedulesDrawer({
  roomId,
  onClose,
}: {
  roomId: string;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const [list, setList] = useState<Schedule[] | null>(null);
  const [editing, setEditing] = useState<Schedule | "new" | null>(null);

  const load = useCallback(
    () => api.schedules.list(roomId).then(setList).catch(toast.error),
    [roomId, toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);

  const runNow = async (s: Schedule) => {
    try {
      const { run_id } = await api.schedules.run(s.id);
      const { run } = await api.runs.get(run_id);
      onClose();
      navigate(`/rooms/${roomId}/c/${run.conversation_id}`);
    } catch (e) {
      toast.error(e);
    }
  };

  const toggle = async (s: Schedule, enabled: boolean) => {
    try {
      await api.schedules.update(s.id, { ...s, enabled });
      load();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="drawer" style={{ width: "min(520px, 100%)" }}>
      <div className="modal-header">
        <h2 className="row">
          <CalendarClock size={18} /> {t("schedules.title")}
        </h2>
        <button className="ghost icon" onClick={onClose}>
          <X size={18} />
        </button>
      </div>
      <div className="modal-body stack">
        <p className="field-hint" style={{ margin: 0 }}>
          {t("schedules.hint")}
        </p>
        <div>
          <button className="primary" onClick={() => setEditing("new")}>
            <Plus size={15} /> {t("schedules.new")}
          </button>
        </div>
        {list?.length === 0 && (
          <div className="muted">{t("schedules.empty")}</div>
        )}
        {list?.map((s) => (
          <div key={s.id} className="card schedule-card">
            <div className="row">
              <strong>{s.name}</strong>
              {s.webhook && (
                <span className="badge" title={t("schedules.webhookOn")}>
                  <Webhook size={11} /> webhook
                </span>
              )}
              <div className="spacer" />
              <Switch
                checked={s.enabled}
                onChange={(v) => toggle(s, v)}
                label=""
              />
            </div>
            <div className="muted small-text">
              {describeTrigger(s.trigger, t)} ·{" "}
              {s.conversation_mode === "ongoing"
                ? t("schedules.modeOngoing")
                : t("schedules.modeNew")}
              {s.auto_approve && ` · ${t("schedules.autoApproveShort")}`}
            </div>
            <div className="small-text">
              {t("schedules.next")}:{" "}
              <strong>{s.enabled ? formatWhen(s.next_run_at) : "—"}</strong> ·{" "}
              {t("schedules.last")}: {formatWhen(s.last_run_at)}
              {s.last_status && s.last_status !== "started" && (
                <span className="error-text"> ({s.last_status})</span>
              )}
            </div>
            <div className="row" style={{ gap: 6 }}>
              <button className="small" onClick={() => runNow(s)}>
                <Play size={13} /> {t("schedules.runNow")}
              </button>
              <button className="small" onClick={() => setEditing(s)}>
                <Pencil size={13} /> {t("common.edit")}
              </button>
              <div className="spacer" />
              <button
                className="ghost icon"
                title={t("common.delete")}
                onClick={async () => {
                  if (!confirm(t("common.confirmDelete", { name: s.name })))
                    return;
                  await api.schedules.remove(s.id);
                  load();
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>
        ))}
      </div>
      {editing && (
        <ScheduleEditor
          roomId={roomId}
          schedule={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
          onChanged={load}
        />
      )}
    </div>
  );
}

function ScheduleEditor({
  roomId,
  schedule,
  onClose,
  onSaved,
  onChanged,
}: {
  roomId: string;
  schedule: Schedule | null;
  onClose: () => void;
  onSaved: () => void;
  onChanged: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<ScheduleInput>(() =>
    schedule
      ? {
          name: schedule.name,
          prompt: schedule.prompt,
          enabled: schedule.enabled,
          trigger: schedule.trigger,
          timezone: schedule.timezone,
          conversation_mode: schedule.conversation_mode,
          auto_approve: schedule.auto_approve,
        }
      : {
          name: "",
          prompt: "",
          enabled: true,
          trigger: { type: "daily", time: "08:00" },
          timezone:
            Intl.DateTimeFormat().resolvedOptions().timeZone || "Europe/Prague",
          conversation_mode: "new",
          auto_approve: false,
        },
  );
  const [webhook, setWebhook] = useState<{
    enabled: boolean;
    hint: string;
    url?: string;
  }>({
    enabled: !!schedule?.webhook,
    hint: schedule?.webhook_hint ?? "",
  });
  const set = (p: Partial<ScheduleInput>) => setDraft((d) => ({ ...d, ...p }));
  const tr = draft.trigger;
  const time =
    tr.type === "daily" || tr.type === "weekly" || tr.type === "monthly"
      ? tr.time
      : "08:00";
  const days = tr.type === "weekly" ? tr.days : [0, 1, 2, 3, 4];

  const setType = (type: ScheduleTrigger["type"]) => {
    if (type === "interval")
      set({
        trigger: { type, minutes: tr.type === "interval" ? tr.minutes : 60 },
      });
    else if (type === "daily") set({ trigger: { type, time } });
    else if (type === "weekly") set({ trigger: { type, time, days } });
    else if (type === "monthly") set({ trigger: { type, time, day: 1 } });
    else set({ trigger: { type } });
  };

  const save = async () => {
    try {
      if (schedule) await api.schedules.update(schedule.id, draft);
      else await api.schedules.create(roomId, draft);
      onSaved();
    } catch (e) {
      toast.error(e);
    }
  };

  const generateHook = async () => {
    if (!schedule) return;
    if (webhook.enabled && !confirm(t("schedules.webhookRegenerate"))) return;
    try {
      const res = await api.schedules.enableWebhook(schedule.id);
      setWebhook({
        enabled: true,
        hint: res.schedule.webhook_hint,
        url: `${window.location.origin}${res.path}`,
      });
      onChanged();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <Modal
      wide
      title={schedule ? schedule.name : t("schedules.new")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            onClick={save}
            disabled={!draft.name.trim()}
          >
            {schedule ? t("common.save") : t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        <Field label={t("common.name")}>
          <input
            autoFocus
            value={draft.name}
            onChange={(e) => set({ name: e.target.value })}
            placeholder={t("schedules.namePlaceholder")}
          />
        </Field>
        <Field label={t("schedules.prompt")} hint={t("schedules.promptHint")}>
          <textarea
            rows={4}
            value={draft.prompt}
            onChange={(e) => set({ prompt: e.target.value })}
          />
        </Field>

        <div className="grid-3">
          <Field label={t("schedules.when")}>
            <select
              value={tr.type}
              onChange={(e) =>
                setType(e.target.value as ScheduleTrigger["type"])
              }
            >
              <option value="daily">{t("schedules.type.daily")}</option>
              <option value="weekly">{t("schedules.type.weekly")}</option>
              <option value="monthly">{t("schedules.type.monthly")}</option>
              <option value="interval">{t("schedules.type.interval")}</option>
              <option value="manual">{t("schedules.type.manual")}</option>
            </select>
          </Field>
          {tr.type === "monthly" && (
            <Field label={t("schedules.dayOfMonth")}>
              <input
                type="number"
                min={1}
                max={28}
                value={tr.day}
                onChange={(e) =>
                  set({ trigger: { ...tr, day: Number(e.target.value) } })
                }
              />
            </Field>
          )}
          {(tr.type === "daily" ||
            tr.type === "weekly" ||
            tr.type === "monthly") && (
            <Field label={t("schedules.time")}>
              <input
                type="time"
                value={time}
                onChange={(e) =>
                  set({ trigger: { ...tr, time: e.target.value } })
                }
              />
            </Field>
          )}
          {tr.type === "interval" && (
            <Field label={t("schedules.minutes")}>
              <input
                type="number"
                min={5}
                step={5}
                value={tr.minutes}
                onChange={(e) =>
                  set({
                    trigger: {
                      type: "interval",
                      minutes: Number(e.target.value),
                    },
                  })
                }
              />
            </Field>
          )}
          {tr.type !== "manual" && (
            <Field label={t("schedules.timezone")}>
              <input
                value={draft.timezone}
                onChange={(e) => set({ timezone: e.target.value })}
              />
            </Field>
          )}
        </div>
        {tr.type === "weekly" && (
          <div className="row wrap" style={{ gap: 6 }}>
            {DAYS.map((d) => (
              <label key={d} className="check day-check">
                <input
                  type="checkbox"
                  checked={days.includes(d)}
                  onChange={(e) =>
                    set({
                      trigger: {
                        type: "weekly",
                        time,
                        days: e.target.checked
                          ? [...days, d].sort()
                          : days.filter((x) => x !== d),
                      },
                    })
                  }
                />
                {t(`schedules.day.${d}` as I18nKey)}
              </label>
            ))}
          </div>
        )}

        <Field label={t("schedules.conversation")}>
          <div className="stack" style={{ gap: 6 }}>
            {(["new", "ongoing"] as const).map((m) => (
              <label key={m} className="check">
                <input
                  type="radio"
                  checked={draft.conversation_mode === m}
                  onChange={() => set({ conversation_mode: m })}
                />
                <span>
                  <strong>
                    {m === "new"
                      ? t("schedules.modeNew")
                      : t("schedules.modeOngoing")}
                  </strong>
                  <span className="muted small-text">
                    {" "}
                    –{" "}
                    {t(
                      m === "new"
                        ? "schedules.modeNewHint"
                        : "schedules.modeOngoingHint",
                    )}
                  </span>
                </span>
              </label>
            ))}
          </div>
        </Field>

        <div>
          <Switch
            checked={draft.auto_approve}
            onChange={(v) => set({ auto_approve: v })}
            label={t("schedules.autoApprove")}
          />
          <div className="field-hint">{t("schedules.autoApproveHint")}</div>
        </div>
        <Switch
          checked={draft.enabled}
          onChange={(v) => set({ enabled: v })}
          label={t("schedules.enabled")}
        />

        <div>
          <h3 className="row" style={{ margin: 0 }}>
            <Webhook size={16} /> Webhook
          </h3>
          <p className="field-hint">{t("schedules.webhookHint")}</p>
          {!schedule ? (
            <div className="muted small-text">
              {t("schedules.webhookAfterCreate")}
            </div>
          ) : (
            <div className="stack" style={{ gap: 8 }}>
              {webhook.url ? (
                <>
                  <div className="notice">{t("schedules.webhookOnce")}</div>
                  <div className="row">
                    <input
                      readOnly
                      value={webhook.url}
                      onFocus={(e) => e.target.select()}
                      style={{ fontFamily: "monospace" }}
                    />
                    <button
                      onClick={() => {
                        navigator.clipboard?.writeText(webhook.url!);
                        toast.ok(t("schedules.copied"));
                      }}
                    >
                      <Copy size={14} />
                    </button>
                  </div>
                  <code
                    className="small-text muted"
                    style={{ whiteSpace: "pre-wrap" }}
                  >
                    {`curl -X POST ${webhook.url} -H "Content-Type: application/json" -d '{"text": "…"}'`}
                  </code>
                </>
              ) : (
                webhook.enabled && (
                  <div className="small-text">
                    {t("schedules.webhookActive", { hint: webhook.hint })}
                  </div>
                )
              )}
              <div className="row">
                <button onClick={generateHook}>
                  {webhook.enabled
                    ? t("schedules.webhookNew")
                    : t("schedules.webhookEnable")}
                </button>
                {webhook.enabled && (
                  <button
                    className="danger"
                    onClick={async () => {
                      await api.schedules.disableWebhook(schedule.id);
                      setWebhook({ enabled: false, hint: "" });
                      onChanged();
                    }}
                  >
                    {t("schedules.webhookDisable")}
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
