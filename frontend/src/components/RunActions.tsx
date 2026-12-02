import { Columns2, MessageSquareText, Repeat, Star } from "lucide-react";
import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { api, type Run } from "../lib/api";
import { useCompareTray } from "../lib/compare";
import { useI18n } from "../lib/i18n";
import { useToast } from "./ui";

export function Stars({
  value,
  onChange,
  size = 16,
}: {
  value: number | null;
  onChange?: (v: number | null) => void;
  size?: number;
}) {
  const { t } = useI18n();
  const [hover, setHover] = useState<number | null>(null);
  const shown = hover ?? value ?? 0;
  return (
    <span className="stars" onMouseLeave={() => setHover(null)}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          className="ghost icon"
          disabled={!onChange}
          title={t("rating.stars", { n })}
          aria-label={t("rating.stars", { n })}
          onMouseEnter={() => onChange && setHover(n)}
          onClick={() => onChange?.(value === n ? null : n)}
        >
          <Star
            size={size}
            fill={n <= shown ? "currentColor" : "none"}
            className={n <= shown ? "on" : ""}
          />
        </button>
      ))}
    </span>
  );
}

/** Rating, comment, "run again" and "add to comparison" for a finished run. */
export default function RunActions({
  run,
  onChanged,
}: {
  run: Run;
  onChanged?: (r: Run) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const tray = useCompareTray();
  const [rating, setRating] = useState<number | null>(run.rating ?? null);
  const [comment, setComment] = useState(run.rating_comment ?? "");
  const [editing, setEditing] = useState(false);
  const inTray = tray.has(run.id);

  const save = async (value: number | null, note = comment) => {
    setRating(value);
    try {
      // (not `onChanged?.(await …)`: optional call skips evaluating its arguments when onChanged is unset)
      const saved = await api.runs.rate(run.id, value, note);
      onChanged?.(saved);
    } catch (e) {
      toast.error(e);
    }
  };

  const again = async () => {
    try {
      const res = await api.runs.rerun(run.id);
      tray.add(run.id, res.run_id);
      toast.ok(t("rating.rerunStarted"));
      navigate(`/rooms/${run.room_id}/c/${res.conversation_id}`);
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="run-actions">
      <Stars value={rating} onChange={(v) => save(v)} />
      <button
        className={`ghost small${comment ? " active" : ""}`}
        onClick={() => setEditing((v) => !v)}
        title={t("rating.comment")}
      >
        <MessageSquareText size={14} />
      </button>
      <div className="spacer" />
      <button
        className="ghost small"
        onClick={again}
        title={t("rating.rerunHint")}
      >
        <Repeat size={14} /> {t("rating.rerun")}
      </button>
      <button
        className={`ghost small${inTray ? " active" : ""}`}
        disabled={!inTray && tray.full}
        onClick={() => tray.toggle(run.id)}
      >
        <Columns2 size={14} /> {inTray ? t("compare.inTray") : t("compare.add")}
      </button>
      {editing && (
        <div className="row" style={{ width: "100%" }}>
          <input
            autoFocus
            value={comment}
            placeholder={t("rating.commentPlaceholder")}
            onChange={(e) => setComment(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                save(rating, comment);
                setEditing(false);
              }
            }}
          />
          <button
            className="small"
            onClick={() => {
              save(rating, comment);
              setEditing(false);
            }}
          >
            {t("common.save")}
          </button>
        </div>
      )}
      {!editing && comment && (
        <div className="muted small-text run-comment">„{comment}“</div>
      )}
    </div>
  );
}

/** Floating bar while runs wait in the comparison tray. */
export function CompareTray() {
  const { t } = useI18n();
  const tray = useCompareTray();
  const navigate = useNavigate();
  const location = useLocation();
  if (!tray.ids.length || location.pathname.startsWith("/compare")) return null;
  return (
    <div className="compare-tray">
      <Columns2 size={16} />
      <span>{t("compare.tray", { n: tray.ids.length })}</span>
      <button
        className="small primary"
        disabled={tray.ids.length < 2}
        onClick={() => navigate("/compare")}
      >
        {t("compare.open")}
      </button>
      <button className="small ghost" onClick={tray.clear}>
        {t("compare.clear")}
      </button>
    </div>
  );
}
