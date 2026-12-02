// The look of the app: kept on the account (api/ui_prefs.py), cached on this device so it applies before login.
export const THEMES = [
  "auto",
  "light",
  "dark",
  "modern",
  "cool",
  "vip",
  "barbie",
] as const;
export type Theme = (typeof THEMES)[number];

/** Colours shown in the picker (background, surface, accent). */
export const SWATCH: Record<Theme, [string, string, string]> = {
  auto: ["#f6f6f9", "#1a1a24", "#6d5efc"],
  light: ["#f6f6f9", "#ffffff", "#6d5efc"],
  dark: ["#111118", "#1a1a24", "#8b7fff"],
  modern: ["#000000", "#3b0a8c", "#c084fc"],
  cool: ["#06123d", "#1658e0", "#5cc8ff"],
  vip: ["#08070a", "#1b1815", "#d4af37"],
  barbie: ["#e0007a", "#ff4fb5", "#ffffff"],
};

const KEY = "agent-studio.theme";

export function applyTheme(theme: string | null | undefined): void {
  const value = THEMES.includes(theme as Theme) ? (theme as Theme) : "auto";
  if (value === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = value;
  try {
    localStorage.setItem(KEY, value);
  } catch {
    /* private mode */
  }
}

export function cachedTheme(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}
