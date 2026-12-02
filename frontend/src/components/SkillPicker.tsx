import { Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type SkillInfo } from "../lib/api";
import { useI18n } from "../lib/i18n";

/** Choose skills (an agent's, or a whole room's): only names and descriptions reach the prompt, use_skill the rest. */
export function SkillPicker({
  value,
  onChange,
  inherited = [],
  hint,
}: {
  value: string[];
  onChange: (ids: string[]) => void;
  /** Skills the agent gets anyway (from its room): shown ticked and locked. */
  inherited?: string[];
  hint?: string;
}) {
  const { t } = useI18n();
  const [skills, setSkills] = useState<SkillInfo[] | null>(null);
  useEffect(() => {
    api.skills
      .list()
      .then(setSkills)
      .catch(() => setSkills([]));
  }, []);
  if (skills === null) return null;
  const usable = skills.filter((s) => s.enabled || value.includes(s.id));
  return (
    <div className="stack" style={{ gap: 6 }}>
      <h3 className="row" style={{ margin: 0 }}>
        <Sparkles size={16} /> {t("skills.pickerTitle")}
      </h3>
      <p className="field-hint" style={{ margin: 0 }}>
        {hint ?? t("skills.pickerHint")}
      </p>
      {usable.length === 0 && (
        <div className="small-text muted">
          {t("skills.pickerEmpty")}{" "}
          <Link to="/skills">{t("skills.openLibrary")}</Link>
        </div>
      )}
      {usable.map((s) => {
        const fromRoom = inherited.includes(s.id);
        return (
          <label key={s.id} className="check skill-pick">
            <input
              type="checkbox"
              checked={fromRoom || value.includes(s.id)}
              disabled={fromRoom}
              onChange={(e) =>
                onChange(
                  e.target.checked
                    ? [...value, s.id]
                    : value.filter((x) => x !== s.id),
                )
              }
            />
            <span>
              <code>{s.name}</code>
              {fromRoom && (
                <span className="badge">{t("skills.fromRoom")}</span>
              )}
              {s.user_invoked && (
                <span className="badge">{t("skills.userInvoked")}</span>
              )}
              <span className="small-text muted"> · {s.description}</span>
            </span>
          </label>
        );
      })}
    </div>
  );
}
