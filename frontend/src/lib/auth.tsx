// The signed-in user and their permissions (mirrors backend/app/access.py, only to hide what would fail).
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { api, type Area, type CurrentUser, type Level } from "./api";

const LEVELS: Record<Level, number> = { view: 1, use: 2, edit: 3 };

type Auth = {
  user: CurrentUser;
  /** With no id: the whole area (needed to create new items). */
  can: (area: Area, level: Level, id?: string) => boolean;
  reload: () => Promise<void>;
};

const Ctx = createContext<Auth | null>(null);

export function levelOf(user: CurrentUser, area: Area, id?: string): number {
  if (user.is_admin) return LEVELS.edit;
  let best = 0;
  for (const r of user.rules) {
    if (r.area !== area) continue;
    if (r.scope === "all" || (id !== undefined && r.ids.includes(id))) best = Math.max(best, LEVELS[r.level]);
  }
  return best;
}

/** Whether the user can reach at least some items of the area at `level`. */
export function canAny(user: CurrentUser, area: Area, level: Level): boolean {
  return user.is_admin || user.rules.some((r) => r.area === area && LEVELS[r.level] >= LEVELS[level]);
}

export function AuthProvider({ initial, children }: { initial: CurrentUser; children: ReactNode }) {
  const [user, setUser] = useState(initial);
  const can = useCallback((area: Area, level: Level, id?: string) => levelOf(user, area, id) >= LEVELS[level], [user]);
  const reload = useCallback(async () => setUser(await api.auth.me()), []);
  return <Ctx.Provider value={{ user, can, reload }}>{children}</Ctx.Provider>;
}

export function useAuth(): Auth {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
