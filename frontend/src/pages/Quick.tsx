import {
  Check,
  Inbox,
  LayoutDashboard,
  MessageCircleQuestion,
  RotateCcw,
  ShieldAlert,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Markdown, useToast } from "../components/ui";
import { api, type PendingItem, type PendingReview } from "../lib/api";
import { useI18n } from "../lib/i18n";

const POLL_MS = 3000;

/** Simplified mode for the phone: only what waits for you – approvals, agents' questions, tasks to review. */
export default function QuickPage({ onExit }: { onExit?: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<PendingItem[] | null>(null);
  const [reviews, setReviews] = useState<PendingReview[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.pending();
      setItems(data.items);
      setReviews(data.reviews);
    } catch {
      /* offline for a moment: keep what we have */
    }
  }, []);
  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  const act = async (key: string, fn: () => Promise<unknown>) => {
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

  const empty = items !== null && items.length === 0 && reviews.length === 0;
  return (
    <div className="quick-page">
      <div className="quick-head">
        <div>
          <h1>{t("quick.title")}</h1>
          <p className="subtitle">{t("quick.subtitle")}</p>
        </div>
        {onExit && (
          <button onClick={onExit}>
            <LayoutDashboard size={15} /> {t("quick.full")}
          </button>
        )}
      </div>
      {empty && (
        <div className="quick-empty">
          <Inbox size={34} />
          <div>{t("quick.empty")}</div>
        </div>
      )}
      {items?.map((item) =>
        item.kind === "approval" ? (
          <ApprovalCard
            key={item.id}
            item={item}
            busy={busy === item.id}
            act={act}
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
      {reviews.map((r) => (
        <ReviewCard key={r.id} review={r} busy={busy === r.id} act={act} />
      ))}
    </div>
  );
}

export type Act = (key: string, fn: () => Promise<unknown>) => Promise<void>;

export function Where({
  room,
  roomId,
  conversation,
  convId,
}: {
  room: string;
  roomId: string;
  conversation?: string;
  convId?: string | null;
}) {
  return (
    <div className="quick-where small-text muted">
      <Link to={convId ? `/rooms/${roomId}/c/${convId}` : `/rooms/${roomId}`}>
        {room}
      </Link>
      {conversation ? ` · ${conversation}` : ""}
    </div>
  );
}

function ApprovalCard({
  item,
  busy,
  act,
}: {
  item: PendingItem;
  busy: boolean;
  act: Act;
}) {
  const { t } = useI18n();
  return (
    <div className="card quick-card kind-approval">
      <div className="quick-kind">
        <ShieldAlert size={15} /> {t("quick.approval")}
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
      <pre className="quick-args">
        {JSON.stringify(item.arguments ?? {}, null, 2)}
      </pre>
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
      </div>
    </div>
  );
}

export function QuestionCard({
  item,
  busy,
  act,
}: {
  item: PendingItem;
  busy: boolean;
  act: Act;
}) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const answer = (value: string) =>
    act(item.id, () => api.runs.answer(item.run_id, item.id, value));
  return (
    <div className="card quick-card kind-question">
      <div className="quick-kind">
        <MessageCircleQuestion size={15} />{" "}
        {t("quick.question", { agent: item.agent })}
      </div>
      <Where
        room={item.room_name}
        roomId={item.room_id}
        conversation={item.conversation_title}
        convId={item.conversation_id}
      />
      <div className="quick-question">{item.question}</div>
      {(item.options?.length ?? 0) > 0 && (
        <div className="quick-actions">
          {item.options!.map((o) => (
            <button key={o} disabled={busy} onClick={() => answer(o)}>
              {o}
            </button>
          ))}
        </div>
      )}
      <div className="quick-answer">
        <textarea
          rows={2}
          value={text}
          placeholder={t("quick.answerPlaceholder")}
          onChange={(e) => setText(e.target.value)}
        />
        <button
          className="primary"
          disabled={busy || !text.trim()}
          onClick={() => answer(text)}
        >
          {t("quick.send")}
        </button>
      </div>
    </div>
  );
}

export function ReviewCard({
  review,
  busy,
  act,
}: {
  review: PendingReview;
  busy: boolean;
  act: Act;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [feedback, setFeedback] = useState("");
  return (
    <div className="card quick-card kind-review">
      <div className="quick-kind">
        <Check size={15} /> {t("quick.review")}
      </div>
      <Where
        room={review.room_name}
        roomId={review.room_id}
        convId={review.conversation_id}
      />
      <strong>{review.title}</strong>
      <div
        className={`quick-result${open ? " open" : ""}`}
        onClick={() => setOpen(true)}
      >
        <Markdown text={review.result || "—"} />
      </div>
      {!open && (
        <button className="ghost small" onClick={() => setOpen(true)}>
          {t("quick.showAll")}
        </button>
      )}
      <textarea
        rows={2}
        value={feedback}
        placeholder={t("tasks.feedbackPlaceholder")}
        onChange={(e) => setFeedback(e.target.value)}
      />
      <div className="quick-actions">
        <button
          className="primary"
          disabled={busy}
          onClick={() =>
            act(review.id, () => api.tasks.review(review.id, true, feedback))
          }
        >
          <Check size={16} /> {t("tasks.approve")}
        </button>
        <button
          disabled={busy || !feedback.trim()}
          onClick={() =>
            act(review.id, () => api.tasks.review(review.id, false, feedback))
          }
        >
          <RotateCcw size={16} /> {t("tasks.return")}
        </button>
      </div>
    </div>
  );
}
