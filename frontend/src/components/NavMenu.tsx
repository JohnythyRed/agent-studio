import {
  BarChart3,
  Blocks,
  Briefcase,
  ChevronDown,
  ChevronRight,
  Clock,
  GripVertical,
  MessageSquare,
  Pin,
  Settings2,
  ShieldCheck,
  Users,
} from "lucide-react";
import {
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type ReactNode,
} from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useI18n, type I18nKey } from "../lib/i18n";
import { SIMPLE_HIDDEN_NAV, useUiPrefs } from "../lib/uiprefs";
import { Modal } from "./ui";

export type NavItem = { to: string; icon: ReactNode; label: string };

const BLOCKS = ["pinned", "recent"] as const;
const RECENT_SHOWN = 5;

/** Menu groups and which paths belong to them (anything unknown goes to "work"). */
export const GROUPS: { id: string; icon: ReactNode; paths: string[] }[] = [
  {
    id: "work",
    icon: <Briefcase size={15} />,
    paths: ["/", "/search", "/approvals", "/rooms", "/tasks"],
  },
  {
    id: "build",
    icon: <Blocks size={15} />,
    paths: ["/knowledge", "/prompts", "/skills", "/tools", "/mcp", "/connectors"],
  },
  {
    id: "insights",
    icon: <BarChart3 size={15} />,
    paths: ["/stats", "/compare", "/activity", "/trash"],
  },
  {
    id: "admin",
    icon: <ShieldCheck size={15} />,
    paths: ["/keys", "/users", "/roles", "/catalog", "/settings"],
  },
];

export function groupOf(path: string): string {
  return GROUPS.find((g) => g.paths.includes(path))?.id ?? "work";
}

function isActive(path: string, location: string): boolean {
  return path === "/"
    ? location === "/"
    : location === path || location.startsWith(`${path}/`);
}

/** Menu items in your order (hidden ones left out). */
export function orderedNav(
  nav: NavItem[],
  order: string[],
  hidden: string[] = [],
): NavItem[] {
  const rank = new Map(order.map((p, i) => [p, i]));
  return [...nav]
    .map((n, i) => ({ n, i }))
    .sort(
      (a, b) =>
        (rank.get(a.n.to) ?? 1000 + a.i) - (rank.get(b.n.to) ?? 1000 + b.i),
    )
    .map(({ n }) => n)
    .filter((n) => !hidden.includes(n.to));
}

/** The sidebar menu: pinned rooms, your menu items, recently opened; with an editor for order and visibility. */
export function NavMenu({
  nav,
  horizontal = false,
}: {
  nav: NavItem[];
  /** Top or bottom bar instead of the side column. */
  horizontal?: boolean;
}) {
  const { t } = useI18n();
  const { prefs, update } = useUiPrefs();
  const location = useLocation();
  const [editing, setEditing] = useState(false);
  const hidden =
    prefs.mode === "simple"
      ? [...prefs.nav_hidden, ...SIMPLE_HIDDEN_NAV]
      : prefs.nav_hidden;
  const items = orderedNav(nav, prefs.nav_order, hidden);
  const collapsed = prefs.nav_style === "collapsed";
  const open = new Set(prefs.nav_open);
  // The group of the current page opens by itself; closing it is remembered until you move to another group.
  const [closedHere, setClosedHere] = useState<string | null>(null);
  const hereGroup = groupOf(
    items.find((n) => isActive(n.to, location.pathname))?.to ?? "",
  );
  useEffect(() => setClosedHere(null), [hereGroup]);
  const toggleGroup = (id: string, shown: boolean, here: boolean) => {
    if (here) {
      if (shown) {
        setClosedHere(id);
        if (open.has(id))
          update({ nav_open: prefs.nav_open.filter((g) => g !== id) });
      } else {
        setClosedHere(null);
        if (!open.has(id)) update({ nav_open: [...prefs.nav_open, id] });
      }
      return;
    }
    const next = open.has(id)
      ? prefs.nav_open.filter((g) => g !== id)
      : [...prefs.nav_open, id];
    update({ nav_open: next });
  };
  const pinned = !hidden.includes("pinned") ? prefs.pinned_rooms : [];
  const recent = !hidden.includes("recent")
    ? prefs.recent.slice(0, RECENT_SHOWN)
    : [];
  const groups = GROUPS.filter((g) => !hidden.includes(`group:${g.id}`))
    .map((g) => ({ g, members: items.filter((n) => groupOf(n.to) === g.id) }))
    .filter((x) => x.members.length > 0);
  const recentLink = (r: (typeof prefs.recent)[number]) => (
    <NavLink
      key={`${r.kind}:${r.id}`}
      to={
        r.kind === "room" ? `/rooms/${r.id}` : `/rooms/${r.room_id}/c/${r.id}`
      }
      end
      className="nav-link nav-sub"
      title={r.kind === "conversation" ? `${r.room_name} · ${r.name}` : r.name}
    >
      {r.kind === "room" ? <Users size={15} /> : <MessageSquare size={15} />}
      <span className="truncate">{r.name}</span>
    </NavLink>
  );
  const pinnedLinks = pinned.map((r) => (
    <NavLink
      key={r.id}
      to={`/rooms/${r.id}`}
      className="nav-link nav-sub"
      title={r.name}
    >
      <Users size={15} />
      <span className="truncate">{r.name}</span>
    </NavLink>
  ));
  const itemLinks = (members: NavItem[], sub: boolean) =>
    members.map((n) => (
      <NavLink
        key={n.to}
        to={n.to}
        end={n.to === "/"}
        className={`nav-link${sub ? " nav-sub" : ""}`}
        title={n.label}
      >
        {n.icon}
        <span>{n.label}</span>
      </NavLink>
    ));

  // Top or bottom bar: every group is a button that drops its items down (or up).
  if (horizontal)
    return (
      <nav className="nav-bar" aria-label={t("nav.menu")}>
        {pinned.length > 0 && (
          <NavPopover icon={<Pin size={15} />} label={t("nav.pinned")}>
            {pinnedLinks}
          </NavPopover>
        )}
        {groups.map(({ g, members }) => (
          <NavPopover
            key={g.id}
            icon={g.icon}
            label={t(`nav.group.${g.id}` as I18nKey)}
            here={members.some((n) => isActive(n.to, location.pathname))}
          >
            {itemLinks(members, false)}
          </NavPopover>
        ))}
        {recent.length > 0 && (
          <NavPopover icon={<Clock size={15} />} label={t("nav.recent")}>
            {recent.map(recentLink)}
          </NavPopover>
        )}
        <button
          className="ghost icon nav-edit"
          title={t("nav.customize")}
          onClick={() => setEditing(true)}
        >
          <Settings2 size={15} />
        </button>
        {editing && <MenuEditor nav={nav} onClose={() => setEditing(false)} />}
      </nav>
    );

  return (
    <>
      {pinned.length > 0 && (
        <div className="nav-block">
          <div className="nav-block-title">
            <Pin size={12} /> <span>{t("nav.pinned")}</span>
          </div>
          {pinnedLinks}
        </div>
      )}
      {groups.map(({ g, members }) => {
        // In the collapsed style a group shows its items when opened, or while you are on one of its pages.
        const here = members.some((n) => isActive(n.to, location.pathname));
        const shown =
          !collapsed || (here ? closedHere !== g.id : open.has(g.id));
        return (
          <div
            key={g.id}
            className={`nav-group${collapsed ? " collapsible" : ""}`}
          >
            {collapsed ? (
              <button
                className={`nav-group-head${here ? " here" : ""}${shown ? " open" : ""}`}
                onClick={() => toggleGroup(g.id, shown, here)}
                aria-expanded={shown}
                title={t(`nav.group.${g.id}` as I18nKey)}
              >
                {g.icon}
                <span>{t(`nav.group.${g.id}` as I18nKey)}</span>
                <span className="spacer" />
                <ChevronRight size={14} className="nav-chevron" />
              </button>
            ) : (
              <div className="nav-block-title">
                <span>{t(`nav.group.${g.id}` as I18nKey)}</span>
              </div>
            )}
            <div className={`nav-group-items${shown ? " open" : ""}`}>
              <div inert={!shown}>{itemLinks(members, collapsed)}</div>
            </div>
          </div>
        );
      })}
      {recent.length > 0 && (
        <div className="nav-block">
          <div className="nav-block-title">
            <Clock size={12} /> <span>{t("nav.recent")}</span>
          </div>
          {recent.map(recentLink)}
        </div>
      )}
      <button
        className="ghost nav-edit"
        title={t("nav.customize")}
        onClick={() => setEditing(true)}
      >
        <Settings2 size={14} /> <span>{t("nav.customize")}</span>
      </button>
      {editing && <MenuEditor nav={nav} onClose={() => setEditing(false)} />}
    </>
  );
}

/** A group of the top/bottom bar: its items open in a small panel; a click elsewhere or on a link closes it. */
function NavPopover({
  icon,
  label,
  here = false,
  children,
}: {
  icon: ReactNode;
  label: string;
  here?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const location = useLocation();
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) =>
      ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <div className={`nav-pop${open ? " open" : ""}`} ref={ref}>
      <button
        className={`nav-group-head${here ? " here" : ""}`}
        aria-expanded={open}
        title={label}
        onClick={() => setOpen((o) => !o)}
      >
        {icon}
        <span>{label}</span>
        <ChevronDown size={13} className="nav-chevron" />
      </button>
      <div className="nav-pop-menu card" onClick={() => setOpen(false)}>
        {children}
      </div>
    </div>
  );
}

function MenuEditor({ nav, onClose }: { nav: NavItem[]; onClose: () => void }) {
  const { t } = useI18n();
  const { prefs, update } = useUiPrefs();
  const [style, setStyle] = useState(prefs.nav_style);
  const [order, setOrder] = useState(() =>
    orderedNav(nav, prefs.nav_order).map((n) => n.to),
  );
  const [hidden, setHidden] = useState<string[]>(prefs.nav_hidden);
  const [drag, setDrag] = useState<string | null>(null);
  const byPath = new Map(nav.map((n) => [n.to, n]));
  const toggle = (path: string, visible: boolean) =>
    setHidden((h) => (visible ? h.filter((x) => x !== path) : [...h, path]));
  const drop = (e: DragEvent, target: string) => {
    e.preventDefault();
    if (!drag || drag === target) return;
    const next = order.filter((p) => p !== drag);
    next.splice(next.indexOf(target), 0, drag);
    setOrder(next);
    setDrag(null);
  };
  const move = (path: string, delta: number) => {
    const i = order.indexOf(path);
    const j = i + delta;
    if (j < 0 || j >= order.length) return;
    const next = [...order];
    [next[i], next[j]] = [next[j], next[i]];
    setOrder(next);
  };
  return (
    <Modal
      title={t("nav.customize")}
      onClose={onClose}
      footer={
        <>
          <button
            style={{ marginRight: "auto" }}
            onClick={async () => {
              await update({
                nav_order: [],
                nav_hidden: [],
                nav_style: "open",
              });
              onClose();
            }}
          >
            {t("nav.reset")}
          </button>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            onClick={async () => {
              await update({
                nav_order: order,
                nav_hidden: hidden,
                nav_style: style,
              });
              onClose();
            }}
          >
            {t("common.save")}
          </button>
        </>
      }
    >
      <MenuStyle value={style} onChange={setStyle} />
      <p className="field-hint">{t("nav.customizeHint")}</p>
      <div className="stack" style={{ gap: 4 }}>
        {BLOCKS.map((b) => (
          <label key={b} className="check menu-row">
            <input
              type="checkbox"
              checked={!hidden.includes(b)}
              onChange={(e) => toggle(b, e.target.checked)}
            />
            <span>
              {t(b === "pinned" ? "nav.showPinned" : "nav.showRecent")}
            </span>
          </label>
        ))}
        <hr />
        {GROUPS.map((g) => (
          <div key={g.id} className="stack" style={{ gap: 4 }}>
            <label className="check menu-group-row">
              <input
                type="checkbox"
                checked={!hidden.includes(`group:${g.id}`)}
                onChange={(e) => toggle(`group:${g.id}`, e.target.checked)}
              />
              {g.icon}
              <strong>{t(`nav.group.${g.id}` as I18nKey)}</strong>
            </label>
            {order
              .filter((path) => groupOf(path) === g.id)
              .map((path) => {
                const item = byPath.get(path);
                if (!item) return null;
                return (
                  <div
                    key={path}
                    className={`menu-row row${drag === path ? " dragging" : ""}`}
                    draggable
                    onDragStart={() => setDrag(path)}
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => drop(e, path)}
                    onDragEnd={() => setDrag(null)}
                  >
                    <GripVertical size={15} className="muted grip" />
                    <input
                      type="checkbox"
                      checked={!hidden.includes(path)}
                      onChange={(e) => toggle(path, e.target.checked)}
                      aria-label={item.label}
                    />
                    {item.icon}
                    <span style={{ flex: 1 }}>{item.label}</span>
                    <button
                      className="icon-btn"
                      aria-label={t("nav.up")}
                      onClick={() => move(path, -1)}
                    >
                      ↑
                    </button>
                    <button
                      className="icon-btn"
                      aria-label={t("nav.down")}
                      onClick={() => move(path, 1)}
                    >
                      ↓
                    </button>
                  </div>
                );
              })}
          </div>
        ))}
      </div>
    </Modal>
  );
}

/** Groups only (open them by a click) or groups with their items listed underneath. */
export function MenuStyle({
  value,
  onChange,
}: {
  value: "open" | "collapsed";
  onChange: (v: "open" | "collapsed") => void;
}) {
  const { t } = useI18n();
  return (
    <div className="field">
      <span>{t("nav.style")}</span>
      <div className="segmented" role="group">
        <button
          type="button"
          className={value === "open" ? "active" : ""}
          onClick={() => onChange("open")}
        >
          {t("nav.styleOpen")}
        </button>
        <button
          type="button"
          className={value === "collapsed" ? "active" : ""}
          onClick={() => onChange("collapsed")}
        >
          {t("nav.styleCollapsed")}
        </button>
      </div>
      <span className="field-hint">{t("nav.styleHint")}</span>
    </div>
  );
}
