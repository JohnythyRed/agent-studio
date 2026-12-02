import { Check, CheckCheck, Inbox, ShieldAlert, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { GuideEmpty } from "../components/GuideEmpty";
import ProposalsQueue from "../components/Proposals";
import { Link, useSearchParams } from "react-router-dom";
import { Dropdown, useToast } from "../components/ui";
import {
  api,
  type PendingItem,
  type PendingReview,
  type RoomApprovalRules,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import { QuestionCard, ReviewCard, Where, type Act } from "./Quick";

const POLL_MS = 3000;

/** Everything that waits for you across rooms, decided one by one or many at once, plus "always approve" rules. */
export default function ApprovalsPage() {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const raw = params.get("tab");
  const tab = raw === "rules" || raw === "outgoing" ? raw : "waiting";
  const [count, setCount] = useState(0);
  const [outgoing, setOutgoing] = useState(0);
  return (
    <div className="page wide-page">
      <h1>{t("approvals.title")}</h1>
      <p className="subtitle">{t("approvals.subtitle")}</p>
      <div className="segmented" role="tablist" style={{ marginBottom: 16 }}>
        <button
          className={tab === "waiting" ? "active" : ""}
          onClick={() => setParams({}, { replace: true })}
        >
          {t("approvals.waiting")}
          {count > 0 && <span className="count">{count}</span>}
        </button>
        <button
          className={tab === "outgoing" ? "active" : ""}
          onClick={() => setParams({ tab: "outgoing" }, { replace: true })}
        >
          {t("proposals.tab")}
          {outgoing > 0 && <span className="count">{outgoing}</span>}
        </button>
        <button
          className={tab === "rules" ? "active" : ""}
          onClick={() => setParams({ tab: "rules" }, { replace: true })}
        >
          {t("approvals.rules")}
        </button>
      </div>
      {tab === "waiting" ? (
        <Waiting onCount={setCount} />
      ) : tab === "outgoing" ? (
        <ProposalsQueue onCount={setOutgoing} />
      ) : (
        <Rules />
      )}
    </div>
  );
}

function Waiting({ onCount }: { onCount: (n: number) => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const [items, setItems] = useState<PendingItem[] | null>(null);
  const [reviews, setReviews] = useState<PendingReview[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [room, setRoom] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    try {
      const data = await api.pending();
      setItems(data.items);
      setReviews(data.reviews);
      onCount(data.items.length + data.reviews.length);
      // What was decided elsewhere drops out of the selection.
      setPicked(
        (s) =>
          new Set([...s].filter((id) => data.items.some((i) => i.id === id))),
      );
    } catch {
      /* offline for a moment: keep what we have */
    }
  }, [onCount]);
  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  const act: Act = async (key, fn) => {
    setBusy(key);
    try {
      await fn();
      await load();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(null);
    }
  };

  const rooms = useMemo(() => {
    const m = new Map<string, string>();
    for (const x of [...(items ?? []), ...reviews])
      m.set(x.room_id, x.room_name);
    return [...m.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [items, reviews]);
  const shownItems = (items ?? []).filter((i) => !room || i.room_id === room);
  const shownReviews = reviews.filter((r) => !room || r.room_id === room);
  const approvalsShown = shownItems.filter((i) => i.kind === "approval");
  const pickedItems = approvalsShown.filter((i) => picked.has(i.id));
  const allPicked =
    approvalsShown.length > 0 && pickedItems.length === approvalsShown.length;

  const bulk = (approved: boolean) =>
    act("bulk", async () => {
      const r = await api.approvals.bulk(
        pickedItems.map((i) => ({ run_id: i.run_id, id: i.id })),
        approved,
      );
      if (r.failed.length)
        toast.error(t("approvals.someFailed", { count: r.failed.length }));
      else toast.ok(t("bulk.done", { count: r.done.length }));
      setPicked(new Set());
    });

  if (items === null) return null;
  if (items.length === 0 && reviews.length === 0)
    return (
      <GuideEmpty topic="approvals">
        <div className="quick-empty">
          <Inbox size={34} />
          <div>{t("quick.empty")}</div>
        </div>
      </GuideEmpty>
    );
  return (
    <div className="stack">
      <div className="row wrap approvals-bar">
        {rooms.length > 1 && (
          <select
            value={room}
            onChange={(e) => setRoom(e.target.value)}
            style={{ width: "auto" }}
          >
            <option value="">{t("approvals.allRooms")}</option>
            {rooms.map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        )}
        {approvalsShown.length > 0 && (
          <label className="check">
            <input
              type="checkbox"
              checked={allPicked}
              onChange={(e) =>
                setPicked(
                  e.target.checked
                    ? new Set(approvalsShown.map((i) => i.id))
                    : new Set(),
                )
              }
            />
            <span>{t("approvals.pickAll")}</span>
          </label>
        )}
        <div className="spacer" />
        {pickedItems.length > 0 && (
          <>
            <button
              className="primary"
              disabled={busy === "bulk"}
              onClick={() => bulk(true)}
            >
              <CheckCheck size={15} />{" "}
              {t("approvals.approveN", { count: pickedItems.length })}
            </button>
            <button
              className="danger"
              disabled={busy === "bulk"}
              onClick={() => bulk(false)}
            >
              <X size={15} />{" "}
              {t("approvals.rejectN", { count: pickedItems.length })}
            </button>
          </>
        )}
      </div>
      <div className="approvals-grid">
        {shownItems.map((item) =>
          item.kind === "approval" ? (
            <ApprovalRow
              key={item.id}
              item={item}
              busy={busy === item.id}
              act={act}
              picked={picked.has(item.id)}
              onPick={(v) =>
                setPicked((s) => {
                  const next = new Set(s);
                  if (v) next.add(item.id);
                  else next.delete(item.id);
                  return next;
                })
              }
              canRule={can("rooms", "edit", item.room_id)}
            />
          ) : (
            <QuestionCard
              key={item.id}
              item={item}
              busy={busy === item.id}
              act={act}
            />
          ),
        )}
        {shownReviews.map((r) => (
          <ReviewCard key={r.id} review={r} busy={busy === r.id} act={act} />
        ))}
      </div>
    </div>
  );
}

function ApprovalRow({
  item,
  busy,
  act,
  picked,
  onPick,
  canRule,
}: {
  item: PendingItem;
  busy: boolean;
  act: Act;
  picked: boolean;
  onPick: (v: boolean) => void;
  canRule: boolean;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const always = (agentId: string | null) =>
    act(item.id, async () => {
      await api.approvals.addRule(item.room_id, {
        tool: item.tool!,
        agent_id: agentId,
        approve_pending: true,
      });
      toast.ok(t("approvals.ruleAdded"));
    });
  return (
    <div className={`card quick-card kind-approval${picked ? " picked" : ""}`}>
      <div className="row">
        <label className="check">
          <input
            type="checkbox"
            checked={picked}
            onChange={(e) => onPick(e.target.checked)}
          />
          <span className="quick-kind">
            <ShieldAlert size={15} /> {t("quick.approval")}
          </span>
        </label>
      </div>
      <Where
        room={item.room_name}
        roomId={item.room_id}
        conversation={item.conversation_title}
        convId={item.conversation_id}
      />
      <div>
        {t("quick.wantsTo", { agent: item.agent })} <code>{item.tool}</code>
      </div>
      <details>
        <summary className="small-text muted">
          {t("approvals.arguments")}
        </summary>
        <pre className="quick-args">
          {JSON.stringify(item.arguments ?? {}, null, 2)}
        </pre>
      </details>
      <div className="quick-actions">
        <button
          className="primary"
          disabled={busy}
          onClick={() =>
            act(item.id, () => api.runs.decide(item.run_id, item.id, true))
          }
        >
          <Check size={16} /> {t("quick.approve")}
        </button>
        <button
          className="danger"
          disabled={busy}
          onClick={() =>
            act(item.id, () => api.runs.decide(item.run_id, item.id, false))
          }
        >
          <X size={16} /> {t("quick.reject")}
        </button>
        {canRule && item.tool && (
          <Dropdown
            className="dropdown-actions"
            label={<>{t("approvals.always")}</>}
          >
            <button onClick={() => always(null)}>
              {t("approvals.alwaysRoom", { tool: item.tool })}
            </button>
            {item.agent_id && (
              <button onClick={() => always(item.agent_id!)}>
                {t("approvals.alwaysAgent", {
                  tool: item.tool,
                  agent: item.agent,
                })}
              </button>
            )}
          </Dropdown>
        )}
      </div>
    </div>
  );
}

function Rules() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const [list, setList] = useState<RoomApprovalRules[] | null>(null);
  const load = useCallback(
    () => api.approvals.rules().then(setList).catch(toast.error),
    [toast],
  );
  useEffect(() => {
    load();
  }, [load]);
  if (list === null) return null;
  return (
    <div className="stack">
      <p className="field-hint" style={{ marginTop: 0 }}>
        {t("approvals.rulesHint")}
      </p>
      {list.length === 0 && (
        <div className="muted">{t("approvals.noRules")}</div>
      )}
      {list.map((room) => (
        <div key={room.room_id} className="card stack">
          <h3 style={{ margin: 0 }}>
            <Link to={`/rooms/${room.room_id}`}>{room.room_name}</Link>
          </h3>
          <table className="stats-table">
            <thead>
              <tr>
                <th>{t("approvals.tool")}</th>
                <th>{t("approvals.agent")}</th>
                <th>{t("approvals.createdBy")}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {room.rules.map((r) => (
                <tr key={r.id}>
                  <td>
                    <code>{r.tool}</code>
                  </td>
                  <td>
                    {r.agent_id
                      ? (r.agent_name ?? "?")
                      : t("approvals.anyAgent")}
                  </td>
                  <td className="small-text muted">
                    {r.created_by_name ?? "—"} ·{" "}
                    {new Date(r.created_at).toLocaleDateString(lang)}
                  </td>
                  <td style={{ textAlign: "right" }}>
                    {room.can_edit && (
                      <button
                        className="ghost icon"
                        aria-label={t("common.delete")}
                        onClick={async () => {
                          try {
                            await api.approvals.removeRule(room.room_id, r.id);
                            load();
                          } catch (e) {
                            toast.error(e);
                          }
                        }}
                      >
                        <Trash2 size={15} />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}
