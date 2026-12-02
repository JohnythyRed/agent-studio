import {
  Check,
  ChevronLeft,
  ChevronRight,
  LayoutTemplate,
  Loader2,
  Users,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  api,
  type KnowledgeBase,
  type Room,
  type RoomInput,
  type RoomTemplate,
} from "../lib/api";
import { useData } from "../lib/data";
import { useI18n, type I18nKey } from "../lib/i18n";
import { TEMPLATES, templateToAgent } from "../lib/templates";
import { useSimple } from "../lib/uiprefs";
import { EMPTY_ROOM } from "./RoomEditor";
import { BehaviourFields, KbFields } from "./RoomFields";
import { Field, Modal, useToast } from "./ui";

const STEPS = ["start", "strategy", "team", "rules", "summary"] as const;
type Step = (typeof STEPS)[number];

/** A new room step by step (Account → Look and controls → "New room wizard"); the plain form stays the default. */
export default function RoomWizard({
  defaultFloor,
  onClose,
  onSaved,
}: {
  defaultFloor?: string | null;
  onClose: () => void;
  onSaved: (r: Room) => void;
}) {
  const { t, lang, pick } = useI18n();
  const toast = useToast();
  const { meta, reloadAgents } = useData();
  const simple = useSimple();
  const [step, setStep] = useState<Step>("start");
  const [draft, setDraft] = useState<RoomInput>(() => ({
    ...EMPTY_ROOM,
    floor_id: defaultFloor ?? null,
  }));
  const [from, setFrom] = useState<"custom" | string>("custom");
  const [templates, setTemplates] = useState<RoomTemplate[]>([]);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [members, setMembers] = useState<string[]>(["researcher"]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.templates
      .list(lang)
      .then(setTemplates)
      .catch(() => {});
    api.kb
      .list()
      .then(setKbs)
      .catch(() => {});
  }, [lang]);
  const set = (p: Partial<RoomInput>) => setDraft((d) => ({ ...d, ...p }));
  const template = templates.find((x) => x.id === from);
  // From a template the team and its way of working come with it: name it and create.
  const steps: Step[] = template ? ["start", "summary"] : [...STEPS];
  const index = steps.indexOf(step);
  const roles = TEMPLATES.filter((x) => x.id !== "manager");
  const strategies = (meta?.strategies ?? []).filter(
    (s) => !simple || s.id !== "workflow",
  );

  const create = async () => {
    setBusy(true);
    try {
      if (template) {
        const res = await api.templates.createRoom(template.id, {
          lang,
          name: draft.name.trim() || undefined,
        });
        await reloadAgents();
        onSaved(res.room);
        return;
      }
      const room = await api.rooms.create(draft);
      // New members get the manager's model and key.
      const lead = room.lead_agent_id
        ? await api.agents.get(room.lead_agent_id)
        : null;
      for (const id of members) {
        const role = TEMPLATES.find((x) => x.id === id);
        if (!role) continue;
        const body = templateToAgent(
          role,
          lang,
          lead ? { provider: lead.provider, model: lead.model } : undefined,
        );
        await api.rooms.createAgent(room.id, {
          ...body,
          credential_id: lead?.credential_id ?? null,
        });
      }
      await reloadAgents();
      onSaved(room);
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  const canNext = step !== "start" || !!draft.name.trim() || !!template;
  return (
    <Modal
      wide
      title={t("wizard.title")}
      onClose={onClose}
      footer={
        <>
          {index > 0 && (
            <button
              style={{ marginRight: "auto" }}
              onClick={() => setStep(steps[index - 1])}
            >
              <ChevronLeft size={15} /> {t("wizard.back")}
            </button>
          )}
          <button onClick={onClose}>{t("common.cancel")}</button>
          {step === "summary" ? (
            <button
              className="primary"
              disabled={busy || (!template && !draft.name.trim())}
              onClick={create}
            >
              {busy ? (
                <Loader2 size={15} className="spin" />
              ) : (
                <Check size={15} />
              )}{" "}
              {t("common.create")}
            </button>
          ) : (
            <button
              className="primary"
              disabled={!canNext}
              onClick={() => setStep(steps[index + 1])}
            >
              {t("wizard.next")} <ChevronRight size={15} />
            </button>
          )}
        </>
      }
    >
      <ol className="wizard-steps">
        {steps.map((s, i) => (
          <li
            key={s}
            className={i === index ? "active" : i < index ? "done" : ""}
          >
            <span>{i + 1}</span> {t(`wizard.step.${s}` as I18nKey)}
          </li>
        ))}
      </ol>

      {step === "start" && (
        <div className="stack">
          <div className="grid-2">
            <Field label={t("common.name")}>
              <input
                autoFocus
                value={draft.name}
                placeholder={
                  template ? template.name : t("wizard.namePlaceholder")
                }
                onChange={(e) => set({ name: e.target.value })}
              />
            </Field>
            <Field label={t("common.description")}>
              <input
                value={draft.description}
                onChange={(e) => set({ description: e.target.value })}
              />
            </Field>
          </div>
          <div className="field-label">{t("wizard.startFrom")}</div>
          <div className="wizard-choices">
            <button
              className={`wizard-choice${from === "custom" ? " active" : ""}`}
              onClick={() => setFrom("custom")}
            >
              <Users size={18} />
              <strong>{t("wizard.custom")}</strong>
              <span className="small-text muted">{t("wizard.customHint")}</span>
            </button>
            {templates.map((tpl) => (
              <button
                key={tpl.id}
                className={`wizard-choice${from === tpl.id ? " active" : ""}`}
                onClick={() => setFrom(tpl.id)}
              >
                <LayoutTemplate size={18} />
                <strong>{tpl.name}</strong>
                <span className="small-text muted">
                  {tpl.description || tpl.agents.map((a) => a.name).join(", ")}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      {step === "strategy" && (
        <div className="stack">
          <p className="field-hint" style={{ marginTop: 0 }}>
            {t("wizard.strategyHint")}
          </p>
          <div className="wizard-choices">
            {strategies.map((s) => (
              <button
                key={s.id}
                className={`wizard-choice${draft.strategy === s.id ? " active" : ""}`}
                onClick={() => set({ strategy: s.id })}
              >
                <strong>{pick(s.label)}</strong>
                <span className="small-text muted">{pick(s.description)}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {step === "team" && (
        <div className="stack">
          <p className="field-hint" style={{ marginTop: 0 }}>
            {t("wizard.teamHint")}
          </p>
          <div className="wizard-choices">
            {roles.map((r) => {
              const on = members.includes(r.id);
              return (
                <button
                  key={r.id}
                  className={`wizard-choice${on ? " active" : ""}`}
                  onClick={() =>
                    setMembers((m) =>
                      on ? m.filter((x) => x !== r.id) : [...m, r.id],
                    )
                  }
                >
                  <span className="row" style={{ gap: 6 }}>
                    <span
                      className="wizard-dot"
                      style={{ background: r.color }}
                    />
                    <strong>{r.name[lang]}</strong>
                    {on && <Check size={14} />}
                  </span>
                  <span className="small-text muted">
                    {r.description[lang]}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {step === "rules" && (
        <div className="stack">
          <KbFields draft={draft} set={set} kbs={kbs} />
          <BehaviourFields draft={draft} set={set} />
        </div>
      )}

      {step === "summary" && (
        <div className="stack wizard-summary">
          <div>
            <span className="muted">{t("common.name")}:</span>{" "}
            <strong>{draft.name.trim() || template?.name || "—"}</strong>
          </div>
          {template ? (
            <div>
              <span className="muted">{t("wizard.fromTemplate")}:</span>{" "}
              {template.name} ({template.agents.map((a) => a.name).join(", ")})
            </div>
          ) : (
            <>
              <div>
                <span className="muted">{t("roomEditor.strategy")}:</span>{" "}
                {pick(
                  meta?.strategies.find((s) => s.id === draft.strategy)?.label,
                )}
              </div>
              <div>
                <span className="muted">{t("wizard.step.team")}:</span>{" "}
                {[
                  t("wizard.manager"),
                  ...members.map(
                    (id) =>
                      TEMPLATES.find((x) => x.id === id)?.name[lang] ?? id,
                  ),
                ].join(", ")}
              </div>
              <div>
                <span className="muted">{t("roomEditor.kbs")}:</span>{" "}
                {kbs
                  .filter((k) => draft.kb_ids.includes(k.id))
                  .map((k) => k.name)
                  .join(", ") || "—"}
              </div>
              <div>
                <span className="muted">{t("room.approvals")}:</span>{" "}
                {draft.approvals_enabled ? t("wizard.on") : t("wizard.off")}
              </div>
            </>
          )}
          <p className="field-hint">{t("roomEditor.moreAfterCreate")}</p>
        </div>
      )}
    </Modal>
  );
}
