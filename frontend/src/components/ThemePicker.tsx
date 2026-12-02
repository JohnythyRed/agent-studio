import { useI18n, type I18nKey } from "../lib/i18n";
import { SWATCH, THEMES, type Theme } from "../lib/theme";
import { useUiPrefs } from "../lib/uiprefs";

/** The look of the app, as swatches (Account) or a compact select (menu). */
export function ThemePicker({ compact = false }: { compact?: boolean }) {
  const { t } = useI18n();
  const { prefs, update } = useUiPrefs();
  const current = (
    THEMES.includes(prefs.theme as Theme) ? prefs.theme : "auto"
  ) as Theme;
  const label = (x: Theme) => t(`theme.${x}` as I18nKey);
  if (compact)
    return (
      <select
        value={current}
        onChange={(e) => update({ theme: e.target.value })}
        aria-label={t("theme.title")}
      >
        {THEMES.map((x) => (
          <option key={x} value={x}>
            {t("theme.short")}: {label(x)}
          </option>
        ))}
      </select>
    );
  return (
    <div className="field">
      <span>{t("theme.title")}</span>
      <div className="theme-picker" role="radiogroup">
        {THEMES.map((x) => (
          <button
            key={x}
            type="button"
            role="radio"
            aria-checked={current === x}
            className={`theme-swatch${current === x ? " active" : ""}`}
            onClick={() => update({ theme: x })}
          >
            <span className="preview">
              {SWATCH[x].map((c, i) => (
                <span key={i} style={{ background: c }} />
              ))}
            </span>
            <span className="small-text">{label(x)}</span>
          </button>
        ))}
      </div>
      <span className="field-hint">{t("theme.hint")}</span>
    </div>
  );
}
