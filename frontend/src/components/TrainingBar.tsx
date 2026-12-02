import {
  CheckCircle2,
  Circle,
  Compass,
  Eye,
  GraduationCap,
  RotateCcw,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type TrainingHere, type TrainingStep } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { useToast } from "./ui";

const LINKS: Record<TrainingStep, string> = {
  message: "/rooms",
  approval: "/rooms",
  task: "/tasks",
  template: "/tasks",
  knowledge: "/knowledge",
  pin: "/rooms",
  view_as: "",
};

/** The strip on top of a practice building: until when, "view as a role", the guide, starting over. */
export function TrainingBar() {
  const { t } = useI18n();
  const toast = useToast();
  const [here, setHere] = useState<TrainingHere | null>(null);
  const [guide, setGuide] = useState(() => {
    try {
      return localStorage.getItem("agent-studio.training-guide") !== "closed";
    } catch {
      return true;
    }
  });
  const load = useCallback(
    () =>
      api.training
        .here()
        .then(setHere)
        .catch(() => {}),
    [],
  );
  useEffect(() => {
    load();
    const timer = setInterval(load, 20_000);
    return () => clearInterval(timer);
  }, [load]);
  const showGuide = (on: boolean) => {
    setGuide(on);
    try {
      localStorage.setItem(
        "agent-studio.training-guide",
        on ? "open" : "closed",
      );
    } catch {
      /* private mode */
    }
  };
  if (!here?.training) return null;
  const steps = here.steps ?? [];
  const done = steps.filter((s) => s.done).length;
  return (
    <>
      <div className="training-bar row wrap">
        <GraduationCap size={16} />
        <strong>{t("training.bar")}</strong>
        {here.expires_at && (
          <span className="small-text">
            {t("training.until", {
              date: new Date(here.expires_at).toLocaleDateString(),
            })}
          </span>
        )}
        <div className="spacer" />
        {here.owner && (
          <label className="row small-text" style={{ gap: 6 }}>
            <Eye size={14} /> {t("training.viewAs")}
            <select
              value={here.role_id}
              onChange={async (e) => {
                try {
                  await api.training.viewAs(e.target.value);
                  window.location.reload(); // the whole app follows the new role
                } catch (err) {
                  toast.error(err);
                }
              }}
            >
              {(here.roles ?? []).map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <button className="small" onClick={() => showGuide(!guide)}>
          <Compass size={14} /> {t("training.guide")} ({done}/{steps.length})
        </button>
        {here.owner && (
          <button
            className="small"
            onClick={async () => {
              if (!confirm(t("training.resetConfirm"))) return;
              try {
                const r = await api.training.reset();
                window.location.href = `${r.prefix}/`;
              } catch (err) {
                toast.error(err);
              }
            }}
          >
            <RotateCcw size={14} /> {t("training.reset")}
          </button>
        )}
      </div>
      {guide && (
        <aside className="training-guide card">
          <div className="row">
            <strong>{t("training.guideTitle")}</strong>
            <div className="spacer" />
            <button
              className="icon-btn"
              aria-label={t("common.close")}
              onClick={() => showGuide(false)}
            >
              <X size={14} />
            </button>
          </div>
          <p className="small-text muted">{t("training.guideIntro")}</p>
          <ol className="training-steps">
            {steps.map((s) => (
              <li key={s.id} className={s.done ? "done" : ""}>
                {s.done ? <CheckCircle2 size={15} /> : <Circle size={15} />}
                <span>
                  <strong>{t(`training.step.${s.id}` as I18nKey)}</strong>
                  <span className="small-text muted">
                    {" "}
                    – {t(`training.stepHint.${s.id}` as I18nKey)}
                  </span>
                  {LINKS[s.id] && (
                    <>
                      {" "}
                      <Link to={LINKS[s.id]} className="small-text">
                        {t("training.go")}
                      </Link>
                    </>
                  )}
                </span>
              </li>
            ))}
          </ol>
          {done === steps.length && (
            <div className="notice small-text">{t("training.allDone")}</div>
          )}
        </aside>
      )}
    </>
  );
}
