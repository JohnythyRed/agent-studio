import { SlidersHorizontal } from "lucide-react";
import { useI18n } from "../lib/i18n";
import { useUiPrefs } from "../lib/uiprefs";
import { MenuStyle } from "./NavMenu";
import { Switch } from "./ui";
import { ThemePicker } from "./ThemePicker";

/** Your own view of the app (only for you, in this building). */
export function PersonalCard() {
  const { t } = useI18n();
  const { prefs, update } = useUiPrefs();
  return (
    <div className="card stack">
      <h2 className="row">
        <SlidersHorizontal size={18} /> {t("personal.title")}
      </h2>
      <div className="field">
        <span>{t("personal.mode")}</span>
        <div className="segmented" role="group">
          {(["simple", "advanced"] as const).map((m) => (
            <button
              key={m}
              type="button"
              className={prefs.mode === m ? "active" : ""}
              onClick={() => update({ mode: m })}
            >
              {t(
                m === "simple"
                  ? "personal.modeSimple"
                  : "personal.modeAdvanced",
              )}
            </button>
          ))}
        </div>
        <span className="field-hint">{t("personal.modeHint")}</span>
      </div>
      <ThemePicker />
      <div className="field">
        <span>{t("personal.navPosition")}</span>
        <div className="segmented" role="group">
          {(["left", "right", "top", "bottom"] as const).map((x) => (
            <button
              key={x}
              type="button"
              className={prefs.nav_position === x ? "active" : ""}
              onClick={() => update({ nav_position: x })}
            >
              {t(`personal.pos.${x}`)}
            </button>
          ))}
        </div>
        <span className="field-hint">{t("personal.navPositionHint")}</span>
      </div>
      <div className="field">
        <span>{t("personal.align")}</span>
        <div className="segmented" role="group">
          {(["center", "left"] as const).map((x) => (
            <button
              key={x}
              type="button"
              className={prefs.page_align === x ? "active" : ""}
              onClick={() => update({ page_align: x })}
            >
              {t(`personal.align.${x}`)}
            </button>
          ))}
        </div>
        <span className="field-hint">{t("personal.alignHint")}</span>
      </div>
      <div className="field">
        <span>{t("personal.motion")}</span>
        <div className="segmented" role="group">
          {(["full", "reduced", "off"] as const).map((x) => (
            <button
              key={x}
              type="button"
              className={prefs.motion === x ? "active" : ""}
              onClick={() => update({ motion: x })}
            >
              {t(`personal.motion.${x}`)}
            </button>
          ))}
        </div>
        <span className="field-hint">{t("personal.motionHint")}</span>
      </div>
      <MenuStyle
        value={prefs.nav_style}
        onChange={(nav_style) => update({ nav_style })}
      />
      <div>
        <Switch
          checked={prefs.room_wizard}
          onChange={(room_wizard) => update({ room_wizard })}
          label={t("personal.roomWizard")}
        />
        <div className="field-hint">{t("personal.roomWizardHint")}</div>
      </div>
    </div>
  );
}
