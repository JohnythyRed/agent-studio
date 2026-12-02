import {
  Building2,
  Columns2,
  CornerDownLeft,
  FlaskConical,
  ListPlus,
  ListTodo,
  MessageSquare,
  Plus,
  Search,
  Settings as SettingsIcon,
  Users,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, type Membership, type Room } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import { SIMPLE_HIDDEN_NAV, useUiPrefs } from "../lib/uiprefs";

export type PaletteNav = { to: string; icon: ReactNode; label: string };

type Command = {
  id: string;
  group: "actions" | "rooms" | "nav" | "buildings";
  icon: ReactNode;
  label: string;
  hint?: string;
  /** Extra words it is found by. */
  keywords?: string;
  /** Shown only when something is typed (keeps the empty list short). */
  onlyOnQuery?: boolean;
  run: () => void;
};

/** Lower case without accents: "Úkoly" matches "ukol". */
const fold = (s: string) =>
  s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

const GROUPS: Command["group"][] = ["actions", "rooms", "nav", "buildings"];

/** Ctrl+K: find an action, a room or a page by typing. */
export function CommandPalette({
  nav,
  buildings,
  currentSlug,
  isAlpha,
}: {
  nav: PaletteNav[];
  buildings: Membership[];
  currentSlug: string;
  isAlpha: boolean;
}) {
  const { t } = useI18n();
  const { can } = useAuth();
  const { prefs } = useUiPrefs();
  const simple = prefs.mode === "simple";
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [rooms, setRooms] = useState<Room[]>([]);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActive(0);
    api.rooms
      .list()
      .then(setRooms)
      .catch(() => {});
  }, [open]);

  const commands = useMemo(() => {
    const go = (path: string) => () => navigate(path);
    const out: Command[] = [];
    if (can("rooms", "edit"))
      out.push({
        id: "new-room",
        group: "actions",
        icon: <Plus size={16} />,
        label: t("palette.newRoom"),
        keywords: "create room pokoj",
        run: go("/rooms?new=1"),
      });
    out.push({
      id: "new-task",
      group: "actions",
      icon: <ListPlus size={16} />,
      label: t("palette.newTask"),
      keywords: "create task ukol",
      run: go("/tasks?new=1"),
    });
    out.push({
      id: "split",
      group: "actions",
      icon: <Columns2 size={16} />,
      label: t("palette.split"),
      hint: "Ctrl+\\",
      keywords: "split okno window rozdelit vedle pane",
      run: () => window.dispatchEvent(new Event("split:toggle")),
    });
    // Pinned and recent rooms first, then the rest.
    const rank = new Map<string, number>();
    prefs.pinned_rooms.forEach((r, i) => rank.set(r.id, i));
    prefs.recent
      .filter((r) => r.kind === "room")
      .forEach((r, i) => rank.has(r.id) || rank.set(r.id, 100 + i));
    const live = rooms.filter((r) => !r.archived_at);
    const sorted = [...live].sort(
      (a, b) => (rank.get(a.id) ?? 1e6) - (rank.get(b.id) ?? 1e6),
    );
    sorted.forEach((r, i) => {
      out.push({
        id: `room:${r.id}`,
        group: "rooms",
        icon: <MessageSquare size={16} />,
        label: r.name,
        hint: r.description,
        keywords: "room pokoj open otevrit",
        onlyOnQuery: i >= 6,
        run: go(`/rooms/${r.id}`),
      });
      const sub = (
        id: string,
        icon: ReactNode,
        label: string,
        path: string,
        keywords: string,
      ) =>
        out.push({
          id: `room:${r.id}:${id}`,
          group: "rooms",
          icon,
          label: `${r.name} › ${label}`,
          keywords,
          onlyOnQuery: true,
          run: go(path),
        });
      if (can("rooms", "use", r.id))
        sub(
          "task",
          <ListPlus size={16} />,
          t("palette.newTask"),
          `/tasks?new=1&room=${r.id}`,
          "task ukol new novy",
        );
      sub(
        "tasks",
        <ListTodo size={16} />,
        t("nav.tasks"),
        `/tasks?room=${r.id}`,
        "tasks ukoly",
      );
      sub(
        "team",
        <Users size={16} />,
        t("palette.team"),
        `/rooms/${r.id}/team`,
        "team tym agents agenti",
      );
      if (!simple)
        sub(
          "evals",
          <FlaskConical size={16} />,
          t("palette.runTests"),
          `/rooms/${r.id}/evals`,
          "tests testy evals run",
        );
      if (can("rooms", "edit", r.id))
        sub(
          "settings",
          <SettingsIcon size={16} />,
          t("nav.settings"),
          `/rooms/${r.id}/settings`,
          "settings nastaveni",
        );
    });
    for (const n of nav.filter(
      (n) => !simple || !SIMPLE_HIDDEN_NAV.includes(n.to),
    ))
      out.push({
        id: `nav:${n.to}`,
        group: "nav",
        icon: n.icon,
        label: n.label,
        keywords: n.to,
        run: go(n.to),
      });
    for (const b of buildings)
      if (b.slug !== currentSlug)
        out.push({
          id: `b:${b.slug}`,
          group: "buildings",
          icon: <Building2 size={16} />,
          label: t("palette.switchTo", { name: b.name }),
          keywords: "building budova switch prepnout",
          onlyOnQuery: buildings.length > 4,
          run: () => (window.location.href = `/b/${b.slug}/`),
        });
    if (buildings.length > 1 || isAlpha)
      out.push({
        id: "b:all",
        group: "buildings",
        icon: <Building2 size={16} />,
        label: t("buildings.all"),
        keywords: "building budova lobby",
        onlyOnQuery: true,
        run: () => (window.location.href = "/?choose=1"),
      });
    if (isAlpha)
      out.push({
        id: "b:alpha",
        group: "buildings",
        icon: <Building2 size={16} />,
        label: t("alpha.title"),
        keywords: "alpha admin",
        onlyOnQuery: true,
        run: () => (window.location.href = "/alpha/"),
      });
    return out;
  }, [
    t,
    can,
    prefs,
    simple,
    rooms,
    nav,
    buildings,
    currentSlug,
    isAlpha,
    navigate,
  ]);

  const shown = useMemo(() => {
    const words = fold(query).split(/\s+/).filter(Boolean);
    const hits = words.length
      ? commands.filter((c) => {
          const hay = fold(`${c.label} ${c.keywords ?? ""} ${c.hint ?? ""}`);
          return words.every((w) => hay.includes(w));
        })
      : commands.filter((c) => !c.onlyOnQuery);
    const ordered = GROUPS.flatMap((g) =>
      hits.filter((c) => c.group === g),
    ).slice(0, 40);
    if (words.length)
      ordered.push({
        id: "search",
        group: "nav",
        icon: <Search size={16} />,
        label: t("palette.searchFor", { q: query.trim() }),
        run: () => navigate(`/search?q=${encodeURIComponent(query.trim())}`),
      });
    return ordered;
  }, [commands, query, t, navigate]);

  useEffect(() => setActive(0), [query]);
  useEffect(() => {
    listRef.current
      ?.querySelector(".palette-item.active")
      ?.scrollIntoView({ block: "nearest" });
  }, [active]);

  if (!open) return null;
  const run = (c: Command | undefined) => {
    if (!c) return;
    setOpen(false);
    c.run();
  };
  let lastGroup: string | null = null;
  return (
    <div
      className="modal-backdrop palette-backdrop"
      onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}
    >
      <div className="palette" role="dialog" aria-label={t("palette.title")}>
        <div className="palette-input">
          <Search size={17} />
          <input
            autoFocus
            value={query}
            placeholder={t("palette.placeholder")}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActive((a) => Math.min(a + 1, shown.length - 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActive((a) => Math.max(a - 1, 0));
              } else if (e.key === "Enter") {
                e.preventDefault();
                run(shown[active]);
              } else if (e.key === "Escape") {
                e.preventDefault();
                setOpen(false);
              }
            }}
          />
          <kbd>Esc</kbd>
        </div>
        <div className="palette-list" ref={listRef}>
          {shown.length === 0 && (
            <div className="muted small-text palette-empty">
              {t("palette.nothing")}
            </div>
          )}
          {shown.map((c, i) => {
            const head = c.id !== "search" && c.group !== lastGroup;
            lastGroup = c.id === "search" ? lastGroup : c.group;
            return (
              <div key={c.id}>
                {head && (
                  <div className="palette-group">
                    {t(`palette.group.${c.group}`)}
                  </div>
                )}
                <button
                  className={`palette-item${i === active ? " active" : ""}`}
                  onMouseMove={() => i !== active && setActive(i)}
                  onClick={() => run(c)}
                >
                  {c.icon}
                  <span className="palette-label">{c.label}</span>
                  {c.hint && <span className="palette-hint">{c.hint}</span>}
                  {i === active && (
                    <CornerDownLeft size={14} className="muted" />
                  )}
                </button>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
