// Personal UI preferences (pinned rooms, recently opened, menu, sorting), kept on the server per user and building.
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api, type UiPrefs, type SortMode } from "./api";
import { applyTheme, cachedTheme } from "./theme";

type Ctx = {
  prefs: UiPrefs;
  update: (
    patch: Partial<Omit<UiPrefs, "pinned_rooms" | "recent">> & {
      pinned_rooms?: string[];
    },
  ) => Promise<void>;
  isPinned: (roomId: string) => boolean;
  togglePin: (roomId: string) => Promise<void>;
  track: (kind: "room" | "conversation", id: string) => void;
  sortOf: (list: string, fallback?: SortMode) => SortMode;
  setSort: (list: string, mode: SortMode) => void;
};

const EMPTY: UiPrefs = {
  pinned_rooms: [],
  recent: [],
  nav_order: [],
  nav_hidden: [],
  sort: {},
  room_order: [],
  nav_style: "open",
  nav_open: [],
  mode: "advanced",
  room_wizard: false,
  nav_position: "left",
  nav_rail: false,
  motion: "full",
  page_align: "center",
  chat_developer: false,
  theme: cachedTheme() ?? "auto",
};
const UiCtx = createContext<Ctx | null>(null);

export function UiPrefsProvider({ children }: { children: ReactNode }) {
  const [prefs, setPrefs] = useState<UiPrefs>(EMPTY);
  useEffect(() => {
    api.ui
      .get()
      .then(setPrefs)
      .catch(() => {});
  }, []);
  useEffect(() => applyTheme(prefs.theme), [prefs.theme]);
  useEffect(() => {
    document.documentElement.dataset.motion = prefs.motion;
  }, [prefs.motion]);
  useEffect(() => {
    document.documentElement.dataset.align = prefs.page_align;
  }, [prefs.page_align]);
  const update: Ctx["update"] = useCallback(async (patch) => {
    try {
      setPrefs(await api.ui.set(patch));
    } catch {
      /* keep the old state */
    }
  }, []);
  const isPinned = useCallback(
    (id: string) => prefs.pinned_rooms.some((r) => r.id === id),
    [prefs.pinned_rooms],
  );
  const togglePin = useCallback(
    (id: string) => {
      const ids = prefs.pinned_rooms.map((r) => r.id);
      return update({
        pinned_rooms: ids.includes(id)
          ? ids.filter((x) => x !== id)
          : [...ids, id],
      });
    },
    [prefs.pinned_rooms, update],
  );
  const track = useCallback((kind: "room" | "conversation", id: string) => {
    api.ui
      .recent(kind, id)
      .then(() => api.ui.get())
      .then(setPrefs)
      .catch(() => {});
  }, []);
  const sortOf = useCallback(
    (list: string, fallback: SortMode = "custom") =>
      (prefs.sort[list] as SortMode) || fallback,
    [prefs.sort],
  );
  const setSort = useCallback(
    (list: string, mode: SortMode) => {
      setPrefs((p) => ({ ...p, sort: { ...p.sort, [list]: mode } }));
      update({ sort: { [list]: mode } });
    },
    [update],
  );
  const value = useMemo(
    () => ({ prefs, update, isPinned, togglePin, track, sortOf, setSort }),
    [prefs, update, isPinned, togglePin, track, sortOf, setSort],
  );
  return <UiCtx.Provider value={value}>{children}</UiCtx.Provider>;
}

/** Simple mode: advanced parts of the UI are hidden (they keep working as set). */
export function useSimple(): boolean {
  return useUiPrefs().prefs.mode === "simple";
}

/** Menu pages left out in simple mode. */
export const SIMPLE_HIDDEN_NAV = ["/mcp", "/connectors", "/tools", "/compare"];

export function useUiPrefs(): Ctx {
  const ctx = useContext(UiCtx);
  if (!ctx) throw new Error("useUiPrefs outside UiPrefsProvider");
  return ctx;
}

/** Sorts a list by the chosen mode; "custom" keeps `customOrder` (ids), then the rest as they came. */
export function sortItems<T>(
  items: T[],
  mode: SortMode,
  get: {
    id: (x: T) => string;
    name: (x: T) => string;
    created?: (x: T) => string;
    updated?: (x: T) => string;
  },
  customOrder: string[] = [],
): T[] {
  const out = [...items];
  const collator = new Intl.Collator(undefined, {
    sensitivity: "base",
    numeric: true,
  });
  if (mode === "az")
    out.sort((a, b) => collator.compare(get.name(a), get.name(b)));
  else if (mode === "za")
    out.sort((a, b) => collator.compare(get.name(b), get.name(a)));
  else if (mode === "newest" && get.created)
    out.sort((a, b) => get.created!(b).localeCompare(get.created!(a)));
  else if (mode === "oldest" && get.created)
    out.sort((a, b) => get.created!(a).localeCompare(get.created!(b)));
  else if (mode === "updated" && get.updated)
    out.sort((a, b) => get.updated!(b).localeCompare(get.updated!(a)));
  else if (mode === "custom" && customOrder.length) {
    const rank = new Map(customOrder.map((id, i) => [id, i]));
    out.sort(
      (a, b) => (rank.get(get.id(a)) ?? 1e9) - (rank.get(get.id(b)) ?? 1e9),
    );
  }
  return out;
}
