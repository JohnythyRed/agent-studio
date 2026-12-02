/** The building of this page: addresses /b/<slug>/… (see backend buildings.py). */

export function buildingSlug(path = window.location.pathname): string | null {
  const m = /^\/b\/([a-z0-9-]+)(\/|$)/.exec(path);
  return m ? m[1] : null;
}

/** "/b/<slug>" inside a building, "" elsewhere (the alpha area, the lobby). */
export function buildingBase(): string {
  const slug = buildingSlug();
  return slug ? `/b/${slug}` : "";
}

/** API paths of the current building ("/api/rooms" → "/b/obchod/api/rooms"). */
export function withBase(path: string): string {
  return path.startsWith("/api/") ? buildingBase() + path : path;
}

const LAST = "agent-studio.building";

export function rememberBuilding(slug: string): void {
  try {
    localStorage.setItem(LAST, slug);
  } catch {
    /* private mode */
  }
}

export function lastBuilding(): string | null {
  try {
    return localStorage.getItem(LAST);
  } catch {
    return null;
  }
}
