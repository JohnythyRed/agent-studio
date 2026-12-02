// Parts of a room's settings, shared by the "new room" dialog and the room's settings page.
import { Loader2, ShieldCheck, Sparkles } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { KeyList } from "../pages/Keys";
import {
  api,
  type Floor,
  type KnowledgeBase,
  type ReviewConfig,
  type Room,
  type RoomAgent,
  type RoomInput,
} from "../lib/api";
import { useData } from "../lib/data";
import { useSimple } from "../lib/uiprefs";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, NullableNumber, Switch, useToast } from "./ui";

export type DraftProps = {
  draft: RoomInput;
  set: (p: Partial<RoomInput>) => void;
};

export function roomInput(room: Room): RoomInput {
  const {
    name,
    description,
    strategy,
    config,
    limits,
    approvals_enabled,
    kb_ids,
    parent_room_id,
    floor_id,
  } = room;
  return {
    name,
    description,
    strategy,
    config,
    limits,
    approvals_enabled,
    kb_ids,
    parent_room_id,
    floor_id,
  };
}

/** "Parent / Child / Room" for pickers. */
export function roomPath(room: Room, rooms: Room[]): string {
  const names = [room.name];
  const seen = new Set([room.id]);
  let parent = rooms.find((r) => r.id === room.parent_room_id);
  while (parent && !seen.has(parent.id)) {
    names.unshift(parent.name);
    seen.add(parent.id);
    parent = rooms.find((r) => r.id === parent!.parent_room_id);
  }
  return names.join(" / ");
}

/** Name, description, floor and parent room. */
export function BasicsFields({
  draft,
  set,
  room,
  rooms,
  floors,
}: DraftProps & { room: Room | null; rooms: Room[]; floors: Floor[] }) {
  const { t } = useI18n();
  // A room cannot sit under itself or under one of its own sub-rooms.
  const blocked = new Set<string>(room ? [room.id] : []);
  for (let grew = true; grew; ) {
    grew = false;
    for (const r of rooms)
      if (
        r.parent_room_id &&
        blocked.has(r.parent_room_id) &&
        !blocked.has(r.id)
      ) {
        blocked.add(r.id);
        grew = true;
      }
  }
  return (
    <>
      <div className="grid-2">
        <Field label={t("common.name")}>
          <input
            autoFocus
            value={draft.name}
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
      {floors.length > 0 && (
        <Field label={t("floors.floor")} hint={t("floors.floorHint")}>
          <select
            value={draft.floor_id ?? ""}
            onChange={(e) => set({ floor_id: e.target.value || null })}
          >
            <option value="">{t("floors.none")}</option>
            {floors.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name}
              </option>
            ))}
          </select>
        </Field>
      )}
      <Field label={t("hierarchy.parent")} hint={t("hierarchy.parentHint")}>
        <select
          value={draft.parent_room_id ?? ""}
          onChange={(e) => set({ parent_room_id: e.target.value || null })}
        >
          <option value="">{t("hierarchy.none")}</option>
          {rooms
            .filter((r) => !blocked.has(r.id))
            .map((r) => (
              <option key={r.id} value={r.id}>
                {roomPath(r, rooms)}
              </option>
            ))}
        </select>
      </Field>
    </>
  );
}

/** How the team works together, and the strategy's options. */
export function StrategyFields({
  draft,
  set,
  room,
}: DraftProps & { room: Room | null }) {
  const { t, pick } = useI18n();
  const { meta } = useData();
  const simple = useSimple();
  const strategy = meta?.strategies.find((s) => s.id === draft.strategy);
  return (
    <>
      <Field
        label={t("roomEditor.strategy")}
        hint={pick(strategy?.description)}
      >
        <select
          value={draft.strategy}
          onChange={(e) => set({ strategy: e.target.value })}
        >
          {meta?.strategies
            .filter(
              (s) =>
                !simple || s.id !== "workflow" || draft.strategy === "workflow",
            )
            .map((s) => (
              <option key={s.id} value={s.id}>
                {pick(s.label)}
              </option>
            ))}
        </select>
      </Field>
      {draft.strategy === "workflow" && (
        <p className="field-hint">
          {room ? (
            <Link to={`/rooms/${room.id}/workflow`}>{t("workflow.open")}</Link>
          ) : (
            t("workflow.afterCreate")
          )}
        </p>
      )}
      {strategy && strategy.options.length > 0 && (
        <div className="grid-3">
          {strategy.options.map((o) => {
            const key = `roomEditor.option.${o.key}` as I18nKey;
            return (
              <Field key={o.key} label={t(key) === key ? o.key : t(key)}>
                <input
                  type="number"
                  min={o.min ?? undefined}
                  max={o.max ?? undefined}
                  value={String(draft.config[o.key] ?? o.default ?? "")}
                  onChange={(e) =>
                    set({
                      config: {
                        ...draft.config,
                        [o.key]: Number(e.target.value),
                      },
                    })
                  }
                />
              </Field>
            );
          })}
        </div>
      )}
    </>
  );
}

/** Approvals and taking tasks from the board by itself. */
export function BehaviourFields({ draft, set }: DraftProps) {
  const { t } = useI18n();
  return (
    <>
      <div>
        <Switch
          checked={draft.approvals_enabled}
          onChange={(v) => set({ approvals_enabled: v })}
          label={t("room.approvals")}
        />
        <div className="field-hint">{t("roomEditor.approvalsHint")}</div>
      </div>
      <div>
        <Switch
          checked={Boolean(
            (draft.config.tasks as { auto_start?: boolean } | undefined)
              ?.auto_start,
          )}
          onChange={(v) =>
            set({ config: { ...draft.config, tasks: { auto_start: v } } })
          }
          label={t("roomEditor.tasksAuto")}
        />
        <div className="field-hint">{t("roomEditor.tasksAutoHint")}</div>
      </div>
    </>
  );
}

/** Spending limits and the sandbox's internet access. */
export function LimitsFields({ draft, set }: DraftProps) {
  const { t } = useI18n();
  return (
    <>
      <div className="grid-2">
        <Field
          label={t("roomEditor.maxCost")}
          hint={t("roomEditor.limitsHint")}
        >
          <NullableNumber
            step={0.1}
            min={0}
            placeholder={t("common.inherit")}
            value={draft.limits.max_cost_usd}
            onChange={(v) =>
              set({ limits: { ...draft.limits, max_cost_usd: v } })
            }
          />
        </Field>
        <Field label={t("roomEditor.maxTokens")}>
          <NullableNumber
            step={1000}
            min={0}
            placeholder={t("common.inherit")}
            value={draft.limits.max_tokens}
            onChange={(v) =>
              set({ limits: { ...draft.limits, max_tokens: v } })
            }
          />
        </Field>
      </div>
      <div>
        <Switch
          checked={Boolean(
            (draft.config.sandbox as { network?: boolean } | undefined)
              ?.network,
          )}
          onChange={(v) =>
            set({ config: { ...draft.config, sandbox: { network: v } } })
          }
          label={t("roomEditor.sandboxNetwork")}
        />
        <div className="field-hint">{t("roomEditor.sandboxNetworkHint")}</div>
      </div>
    </>
  );
}

/** Knowledge bases the room's agents may search. */
export function KbFields({
  draft,
  set,
  kbs,
}: DraftProps & { kbs: KnowledgeBase[] }) {
  const { t } = useI18n();
  return (
    <div>
      <h3 style={{ margin: 0 }}>{t("roomEditor.kbs")}</h3>
      <p className="field-hint">{t("roomEditor.kbsHint")}</p>
      {kbs.length === 0 && (
        <div className="muted small-text">{t("roomEditor.noKbs")}</div>
      )}
      <div className="stack" style={{ gap: 6 }}>
        {kbs.map((kb) => (
          <label key={kb.id} className="check">
            <input
              type="checkbox"
              checked={draft.kb_ids.includes(kb.id)}
              onChange={(e) =>
                set({
                  kb_ids: e.target.checked
                    ? [...draft.kb_ids, kb.id]
                    : draft.kb_ids.filter((x) => x !== kb.id),
                })
              }
            />
            <span>
              {kb.name} <span className="badge">{t(`kb.kind.${kb.kind}`)}</span>
            </span>
          </label>
        ))}
      </div>
    </div>
  );
}

/** The room's own API keys (saved at once). */
export function RoomKeys({ room }: { room: Room | null }) {
  const { t } = useI18n();
  return (
    <div>
      <h3 style={{ margin: 0 }}>{t("roomEditor.keys")}</h3>
      <p className="field-hint">{t("roomEditor.keysHint")}</p>
      {room ? (
        <KeyList roomId={room.id} />
      ) : (
        <div className="muted small-text">
          {t("roomEditor.keysAfterCreate")}
        </div>
      )}
    </div>
  );
}

/** Quality loop: a critic of the team reviews every answer, the team revises it. */
export function ReviewSection({
  room,
  review,
  onChange,
  onRoom,
}: {
  room: Room;
  review: ReviewConfig;
  onChange: (r: ReviewConfig) => void;
  /** The room after the server generated a critic (saved there already). */
  onRoom?: (r: Room) => void;
}) {
  const { t } = useI18n();
  const { reloadAgents } = useData();
  const toast = useToast();
  const [agents, setAgents] = useState<RoomAgent[]>(room.agents);
  const [brief, setBrief] = useState("");
  const [busy, setBusy] = useState(false);
  const candidates = agents.filter((a) => !a.is_lead);
  const min = review.min_rounds ?? 1;
  const max = review.max_rounds ?? 3;

  const generate = async () => {
    setBusy(true);
    try {
      const res = await api.rooms.generateCritic(room.id, {
        brief,
        min_rounds: min,
        max_rounds: max,
      });
      setAgents(res.room.agents);
      onChange((res.room.config.review ?? {}) as ReviewConfig);
      onRoom?.(res.room);
      reloadAgents();
      setBrief("");
      toast.ok(
        t("review.generated", {
          name: res.room.agents.find((a) => a.id === res.agent_id)?.name ?? "",
        }),
      );
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <h3 className="row" style={{ margin: 0 }}>
        <ShieldCheck size={17} /> {t("review.title")}
      </h3>
      <p className="field-hint">{t("review.hint")}</p>
      <Switch
        checked={!!review.enabled}
        onChange={(v) => onChange({ ...review, enabled: v })}
        label={t("review.enable")}
      />
      {review.enabled && (
        <div className="stack" style={{ marginTop: 10 }}>
          <div className="grid-3">
            <Field label={t("review.critic")}>
              <select
                value={review.critic_agent_id ?? ""}
                onChange={(e) =>
                  onChange({
                    ...review,
                    critic_agent_id: e.target.value || null,
                  })
                }
              >
                <option value="">{t("review.noCritic")}</option>
                {candidates.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t("review.minRounds")}>
              <input
                type="number"
                min={1}
                max={10}
                value={min}
                onChange={(e) => {
                  const v = Math.max(
                    1,
                    Math.min(10, Number(e.target.value) || 1),
                  );
                  onChange({
                    ...review,
                    min_rounds: v,
                    max_rounds: Math.max(v, max),
                  });
                }}
              />
            </Field>
            <Field label={t("review.maxRounds")}>
              <input
                type="number"
                min={1}
                max={10}
                value={max}
                onChange={(e) => {
                  const v = Math.max(
                    1,
                    Math.min(10, Number(e.target.value) || 1),
                  );
                  onChange({
                    ...review,
                    max_rounds: v,
                    min_rounds: Math.min(v, min),
                  });
                }}
              />
            </Field>
          </div>
          {!review.critic_agent_id && (
            <div className="notice">{t("review.pickOrGenerate")}</div>
          )}
          <Field label={t("review.brief")} hint={t("review.briefHint")}>
            <textarea
              rows={3}
              value={brief}
              onChange={(e) => setBrief(e.target.value)}
              placeholder={t("review.briefPlaceholder")}
            />
          </Field>
          <div>
            <button
              onClick={generate}
              disabled={busy || brief.trim().length < 3}
            >
              {busy ? (
                <Loader2 size={15} className="spin" />
              ) : (
                <Sparkles size={15} />
              )}{" "}
              {t("review.generate")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
