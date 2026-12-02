import {
  Archive,
  ArrowLeft,
  BarChart3,
  Bell,
  BookOpen,
  Building2,
  Cable,
  CheckCheck,
  CircleUser,
  Columns2,
  ExternalLink,
  History,
  KeyRound,
  LayoutDashboard,
  Library,
  ListTodo,
  LogOut,
  Menu,
  MessagesSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Plug,
  ScrollText,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  Sparkles,
  UserCog,
  Users,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { applyTheme } from "./lib/theme";
import { ThemePicker } from "./components/ThemePicker";
import {
  BrowserRouter,
  MemoryRouter,
  NavLink,
  Navigate,
  Route,
  Routes,
  UNSAFE_LocationContext,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  api,
  type AccountInfo,
  type BuildingInfo,
  type CurrentUser,
} from "./lib/api";
import { rememberBuilding } from "./lib/building";
import { AuthProvider, canAny } from "./lib/auth";
import { DataProvider } from "./lib/data";
import { NotificationsListener } from "./lib/notifications";
import { useUnread } from "./lib/inbox";
import { useI18n, type Lang } from "./lib/i18n";
import KeysPage from "./pages/Keys";
import CompanyProfilePage from "./pages/CompanyProfile";
import KnowledgePage from "./pages/Knowledge";
import McpPage from "./pages/Mcp";
import AccountPage from "./pages/Account";
import Login, { ForcePasswordChange } from "./pages/Login";
import RolesPage from "./pages/Roles";
import UsersPage from "./pages/Users";
import RoomEvals from "./pages/RoomEvals";
import WorkflowEditor from "./pages/WorkflowEditor";
import RoomTeam from "./pages/RoomTeam";
import RoomView from "./pages/RoomView";
import RoomsPage from "./pages/Rooms";
import ComparePage from "./pages/Compare";
import { CompareTray } from "./components/RunActions";
import SettingsPage from "./pages/Settings";
import ActivityPage from "./pages/Activity";
import TasksPage from "./pages/Tasks";
import QuickPage from "./pages/Quick";
import SearchPage from "./pages/Search";
import ApprovalsPage from "./pages/Approvals";
import CatalogPage from "./pages/Catalog";
import SkillsPage from "./pages/Skills";
import PromptsPage from "./pages/Prompts";
import DashboardPage from "./pages/Dashboard";
import NotificationsPage from "./pages/Notifications";
import StatsPage from "./pages/Stats";
import CustomToolsPage from "./pages/CustomTools";
import TrashPage from "./pages/Trash";
import RoomSettingsPage from "./pages/RoomSettings";
import ConnectorsPage from "./pages/Connectors";
import ChatPage from "./pages/Chat";
import { NavMenu, type NavItem } from "./components/NavMenu";
import { TrainingBar } from "./components/TrainingBar";
import { Shortcuts } from "./components/Shortcuts";
import { CommandPalette } from "./components/CommandPalette";
import { UiPrefsProvider, useUiPrefs } from "./lib/uiprefs";

type AuthState = "loading" | "setup" | "login" | "force" | "noaccess" | "ok";

export default function App({ slug }: { slug: string }) {
  const { t, setLang } = useI18n();
  const [auth, setAuth] = useState<AuthState>("loading");
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [account, setAccount] = useState<AccountInfo | null>(null);
  const [building, setBuilding] = useState<BuildingInfo | null>(null);
  const mobile = useMobile();
  const [quick, setQuickState] = useState(() => readQuick());
  const setQuick = (on: boolean) => {
    setQuickState(on);
    try {
      localStorage.setItem(QUICK_KEY, on ? "1" : "0");
    } catch {
      /* private mode */
    }
  };
  const waiting = usePendingCount(auth === "ok" && mobile && !quick);
  const unread = useUnread(auth === "ok");

  const check = useCallback(async () => {
    try {
      const s = await api.auth.status();
      setUser(s.user);
      setAccount(s.account);
      if (s.account?.theme) applyTheme(s.account.theme);
      setBuilding(s.building);
      const lang = s.user?.language ?? s.account?.language;
      if (lang) setLang(lang);
      const archived = s.building.status !== "active" && !s.account?.is_alpha;
      setAuth(
        s.setup_required
          ? "setup"
          : !s.account
            ? "login"
            : s.account.must_change_password
              ? "force"
              : !s.user || archived
                ? "noaccess"
                : "ok",
      );
      if (s.user && !archived) rememberBuilding(slug);
    } catch {
      setAuth("login");
    }
  }, [setLang, slug]);

  useEffect(() => {
    check();
    const onRequired = () => check();
    window.addEventListener("auth:required", onRequired);
    return () => window.removeEventListener("auth:required", onRequired);
  }, [check]);

  const changeLang = (l: Lang) => {
    setLang(l);
    // Your own preference, remembered on your account.
    api.auth.updateMe({ language: l }).catch(() => {});
  };

  if (auth === "loading") return null;
  if (auth === "force") return <ForcePasswordChange onDone={check} />;
  if (auth === "noaccess")
    return <NoAccess building={building} account={account} />;
  if (auth !== "ok" || !user)
    return <Login setup={auth === "setup"} onDone={check} />;

  const show = (area: Parameters<typeof canAny>[1]) =>
    canAny(user, area, "view");
  const nav = [
    {
      to: "/",
      icon: <LayoutDashboard size={18} />,
      label: t("nav.dashboard"),
      on: true,
    },
    {
      to: "/search",
      icon: <Search size={18} />,
      label: t("nav.search"),
      on: true,
    },
    {
      to: "/approvals",
      icon: <CheckCheck size={18} />,
      label: t("nav.approvals"),
      on: true,
    },
    {
      to: "/rooms",
      icon: <Users size={18} />,
      label: t("nav.rooms"),
      on: true,
    },
    {
      to: "/tasks",
      icon: <ListTodo size={18} />,
      label: t("nav.tasks"),
      on: true,
    },
    {
      to: "/knowledge",
      icon: <BookOpen size={18} />,
      label: t("nav.knowledge"),
      on: show("knowledge"),
    },
    {
      to: "/prompts",
      icon: <ScrollText size={18} />,
      label: t("nav.prompts"),
      on: show("prompts") || canAny(user, "rooms", "edit"),
    },
    {
      to: "/skills",
      icon: <Sparkles size={18} />,
      label: t("nav.skills"),
      on: show("skills") || canAny(user, "rooms", "edit"),
    },
    {
      to: "/mcp",
      icon: <Plug size={18} />,
      label: t("nav.mcp"),
      on: show("mcp"),
    },
    {
      to: "/connectors",
      icon: <Cable size={18} />,
      label: t("nav.connectors"),
      on: show("connectors"),
    },
    {
      to: "/compare",
      icon: <Columns2 size={18} />,
      label: t("nav.compare"),
      on: true,
    },
    {
      to: "/tools",
      icon: <Wrench size={18} />,
      label: t("nav.tools"),
      on: show("custom_tools"),
    },
    {
      to: "/stats",
      icon: <BarChart3 size={18} />,
      label: t("nav.stats"),
      on: true,
    },
    {
      to: "/keys",
      icon: <KeyRound size={18} />,
      label: t("nav.keys"),
      on: show("credentials"),
    },
    {
      to: "/users",
      icon: <UserCog size={18} />,
      label: t("nav.users"),
      on: show("users") || show("user_tokens"),
    },
    {
      to: "/roles",
      icon: <ShieldCheck size={18} />,
      label: t("nav.roles"),
      on: show("roles"),
    },
    {
      to: "/activity",
      icon: <History size={18} />,
      label: t("nav.activity"),
      on: true,
    },
    {
      to: "/trash",
      icon: <Archive size={18} />,
      label: t("nav.trash"),
      on: true,
    },
    {
      to: "/catalog",
      icon: <Library size={18} />,
      label: t("nav.catalog"),
      on:
        show("templates") ||
        show("prompts") ||
        show("custom_tools") ||
        canAny(user, "rooms", "edit"),
    },
    {
      to: "/company",
      icon: <Building2 size={18} />,
      label: t("nav.company"),
      on: true,
    },
    {
      to: "/settings",
      icon: <SettingsIcon size={18} />,
      label: t("nav.settings"),
      on: true,
    },
  ].filter((n) => n.on);

  return (
    <BrowserRouter basename={`/b/${slug}`}>
      <AuthProvider initial={user}>
        <UiPrefsProvider>
          <Routes>
            {/* The simple chat for people who only use agents (own layout, no designer menu). */}
            <Route
              path="/chat/*"
              element={
                <DataProvider lite>
                  <ChatPage
                    changeLang={changeLang}
                    account={account}
                    building={building}
                  />
                </DataProvider>
              }
            />
            <Route
              path="*"
              element={
                user.chat_only ? (
                  <Navigate to="/chat" replace />
                ) : (
                  <DataProvider>
                    <NotificationsListener />
                    <Shortcuts />
                    <CommandPalette
                      nav={nav}
                      buildings={account?.buildings ?? []}
                      currentSlug={slug}
                      isAlpha={!!account?.is_alpha}
                    />
                    <CompareTray />
                    {mobile && quick ? (
                      <div
                        className="quick-shell"
                        onClick={(e) =>
                          (e.target as HTMLElement).closest("a") && setQuick(false)
                        }
                      >
                        <QuickPage onExit={() => setQuick(false)} />
                      </div>
                    ) : (
                      <Shell
                        nav={nav}
                        building={building}
                        account={account}
                        user={user}
                        unread={unread}
                        waiting={waiting}
                        onQuick={() => setQuick(true)}
                        changeLang={changeLang}
                      />
                    )}
                  </DataProvider>
                )
              }
            />
          </Routes>
        </UiPrefsProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}

const QUICK_KEY = "agent-studio.quick";
const MOBILE_QUERY = "(max-width: 860px)";

function readQuick(): boolean {
  try {
    return localStorage.getItem(QUICK_KEY) === "1";
  } catch {
    return false;
  }
}

function useMobile(): boolean {
  const [mobile, setMobile] = useState(
    () => window.matchMedia(MOBILE_QUERY).matches,
  );
  useEffect(() => {
    const mq = window.matchMedia(MOBILE_QUERY);
    const onChange = () => setMobile(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return mobile;
}

/** How many things wait for you (shown on the phone's quick-mode button). */
function usePendingCount(active: boolean): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!active) return;
    let stop = false;
    const load = () =>
      api
        .pending()
        .then((d) => !stop && setCount(d.items.length + d.reviews.length))
        .catch(() => {});
    load();
    const timer = setInterval(load, 15000);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [active]);
  return count;
}

/** Shown inside a building you are not a member of (or that was archived). */
function NoAccess({
  building,
  account,
}: {
  building: BuildingInfo | null;
  account: AccountInfo | null;
}) {
  const { t } = useI18n();
  return (
    <div className="login-wrap">
      <div className="card login-card stack">
        <h1 style={{ margin: 0 }}>{building?.name ?? "—"}</h1>
        <p className="subtitle">
          {building?.status === "archived"
            ? t("buildings.archivedText")
            : t("buildings.noAccess")}
        </p>
        {account && (
          <a className="button-link" href="/?choose=1">
            <Building2 size={15} /> {t("buildings.others")}
          </a>
        )}
      </div>
    </div>
  );
}

/** The current building and a jump to the others (and the alpha area) – each building is its own page. */
function BuildingSwitcher({
  current,
  account,
}: {
  current: BuildingInfo | null;
  account: AccountInfo | null;
}) {
  const { t } = useI18n();
  const list = account?.buildings ?? [];
  if (!current) return null;
  if (list.length <= 1 && !account?.is_alpha)
    return (
      <div className="building-current" title={t("buildings.current")}>
        <Building2 size={15} /> <span>{current.name}</span>
      </div>
    );
  return (
    <label className="building-switch" title={t("buildings.current")}>
      <Building2 size={15} />
      <select
        value={current.slug}
        onChange={(e) => {
          const v = e.target.value;
          window.location.href =
            v === "__alpha"
              ? "/alpha/"
              : v === "__all"
                ? "/?choose=1"
                : `/b/${v}/`;
        }}
      >
        {list.map((b) => (
          <option key={b.id} value={b.slug}>
            {b.name}
          </option>
        ))}
        {!list.some((b) => b.slug === current.slug) && (
          <option value={current.slug}>{current.name}</option>
        )}
        <option value="__all">{t("buildings.all")}</option>
        {account?.is_alpha && (
          <option value="__alpha">{t("alpha.title")}</option>
        )}
      </select>
    </label>
  );
}

/** Every page of a building; rendered by the main pane and, in split view, by the second one. */
function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<DashboardPage />} />
      <Route path="/activity" element={<ActivityPage />} />
      <Route path="/tasks" element={<TasksPage />} />
      <Route path="/quick" element={<QuickPage />} />
      <Route path="/search" element={<SearchPage />} />
      <Route path="/approvals" element={<ApprovalsPage />} />
      <Route path="/catalog" element={<CatalogPage />} />
      <Route path="/skills" element={<SkillsPage />} />
      <Route path="/connectors" element={<ConnectorsPage />} />
      <Route path="/rooms" element={<RoomsPage />} />
      <Route path="/rooms/:roomId" element={<RoomView />} />
      <Route path="/rooms/:roomId/c/:convId" element={<RoomView />} />
      <Route path="/rooms/:roomId/evals" element={<RoomEvals />} />
      <Route path="/rooms/:roomId/workflow" element={<WorkflowEditor />} />
      <Route path="/rooms/:roomId/evals/:setId" element={<RoomEvals />} />
      <Route path="/rooms/:roomId/team" element={<RoomTeam />} />
      <Route path="/rooms/:roomId/team/:agentId" element={<RoomTeam />} />
      <Route path="/agents/*" element={<Navigate to="/rooms" replace />} />
      <Route path="/knowledge" element={<KnowledgePage />} />
      <Route path="/knowledge/:kbId" element={<KnowledgePage />} />
      <Route path="/mcp" element={<McpPage />} />
      <Route path="/prompts" element={<PromptsPage />} />
      <Route path="/keys" element={<KeysPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/company" element={<CompanyProfilePage />} />
      <Route path="/compare" element={<ComparePage />} />
      <Route path="/account" element={<AccountPage />} />
      <Route path="/notifications" element={<NotificationsPage />} />
      <Route path="/stats" element={<StatsPage />} />
      <Route path="/tools" element={<CustomToolsPage />} />
      <Route path="/trash" element={<TrashPage />} />
      <Route path="/rooms/:roomId/settings" element={<RoomSettingsPage />} />
      <Route
        path="/rooms/:roomId/settings/:tab"
        element={<RoomSettingsPage />}
      />
      <Route path="/users" element={<UsersPage />} />
      <Route path="/roles" element={<RolesPage />} />
      <Route path="*" element={<Navigate to="/rooms" replace />} />
    </Routes>
  );
}

const SPLIT_KEY = "agent-studio.split";

function readSplit(): string | null {
  try {
    return localStorage.getItem(SPLIT_KEY);
  } catch {
    return null;
  }
}

/** Ctrl+\ (or the command palette / the button) opens the current page in a second pane on the right, and closes it. */
function useSplit() {
  const location = useLocation();
  const [path, setPathState] = useState<string | null>(() => readSplit());
  const setPath = useCallback((p: string | null) => {
    setPathState(p);
    try {
      if (p) localStorage.setItem(SPLIT_KEY, p);
      else localStorage.removeItem(SPLIT_KEY);
    } catch {
      /* private mode */
    }
  }, []);
  const here = location.pathname + location.search;
  const toggle = useCallback(
    () => setPath(readSplit() ? null : here),
    [here, setPath],
  );
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "\\") {
        e.preventDefault();
        toggle();
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("split:toggle", toggle);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("split:toggle", toggle);
    };
  }, [toggle]);
  return { path, setPath, toggle };
}

function Shell({
  nav,
  building,
  account,
  user,
  unread,
  waiting,
  onQuick,
  changeLang,
}: {
  nav: NavItem[];
  building: BuildingInfo | null;
  account: AccountInfo | null;
  user: CurrentUser;
  unread: number;
  waiting: number;
  onQuick: () => void;
  changeLang: (l: Lang) => void;
}) {
  const { t, lang } = useI18n();
  const { prefs, update } = useUiPrefs();
  const mobile = useMobile();
  const location = useLocation();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const split = useSplit();
  useEffect(() => setMenuOpen(false), [location.pathname]);
  const position = prefs.nav_position || "left";
  const horizontal = !mobile && (position === "top" || position === "bottom");
  const rail = !mobile && prefs.nav_rail;
  const showSplit = !!split.path && !mobile;

  const menuButton = (
    <button
      className="ghost icon menu-button"
      aria-label={t("nav.menu")}
      aria-expanded={menuOpen}
      onClick={() => setMenuOpen((o) => !o)}
    >
      <Menu size={22} />
    </button>
  );
  return (
    <div
      className={`shell nav-${position}${rail ? " nav-rail" : ""}${horizontal ? " nav-horizontal" : ""}${menuOpen ? " menu-open" : ""}`}
    >
      <div className="mobile-bar">
        {position === "left" && menuButton}
        <img src="/favicon.svg" alt="" className="mobile-logo" />
        <NavLink to="/rooms" className="nav-link" aria-label={t("nav.rooms")}>
          <Users size={20} />
        </NavLink>
        <NavLink to="/tasks" className="nav-link" aria-label={t("nav.tasks")}>
          <ListTodo size={20} />
        </NavLink>
        <NavLink to="/search" className="nav-link" aria-label={t("nav.search")}>
          <Search size={20} />
        </NavLink>
        <div className="spacer" />
        <NavLink
          to="/notifications"
          className="nav-link bell-link"
          aria-label={t("nav.notifications")}
        >
          <Bell size={20} />
          {unread > 0 && (
            <span className="count">{unread > 99 ? "99+" : unread}</span>
          )}
        </NavLink>
        <button className="quick-toggle" onClick={onQuick}>
          <Zap size={16} /> {t("quick.short")}
          {waiting > 0 && <span className="count">{waiting}</span>}
        </button>
        {position !== "left" && menuButton}
      </div>
      <div className="drawer-backdrop" onClick={() => setMenuOpen(false)} />
      <aside
        className="sidebar"
        onClick={(e) => {
          if ((e.target as HTMLElement).closest("a")) setMenuOpen(false);
        }}
      >
        <div className="brand">
          <img src="/favicon.svg" alt="" />
          <span>{t("app.name")}</span>
          {!mobile && (
            <button
              className="ghost icon rail-toggle"
              title={prefs.nav_rail ? t("nav.expand") : t("nav.fold")}
              aria-label={prefs.nav_rail ? t("nav.expand") : t("nav.fold")}
              onClick={() => update({ nav_rail: !prefs.nav_rail })}
            >
              {prefs.nav_rail ? (
                <PanelLeftOpen size={16} />
              ) : (
                <PanelLeftClose size={16} />
              )}
            </button>
          )}
        </div>
        <BuildingSwitcher current={building} account={account} />
        <NavMenu nav={nav} horizontal={horizontal} />
        <div className="sidebar-bottom">
          {!mobile && (
            <button
              className={`ghost nav-link split-toggle${split.path ? " active" : ""}`}
              title={`${t("split.toggle")} (Ctrl+\\)`}
              onClick={split.toggle}
            >
              <Columns2 size={18} />
              <span>{split.path ? t("split.close") : t("split.open")}</span>
            </button>
          )}
          <NavLink to="/chat" className="nav-link" title={t("chat.open")}>
            <MessagesSquare size={18} />
            <span>{t("chat.open")}</span>
          </NavLink>
          <NavLink
            to="/notifications"
            className="nav-link"
            title={t("nav.notifications")}
          >
            <Bell size={18} />
            <span>{t("nav.notifications")}</span>
            {unread > 0 && (
              <span className="count nav-count">
                {unread > 99 ? "99+" : unread}
              </span>
            )}
          </NavLink>
          <NavLink
            to="/account"
            className="nav-link"
            title={user.display_name || user.username}
          >
            <CircleUser size={18} />
            <span>{user.display_name || user.username}</span>
          </NavLink>
          <select
            className="sidebar-select"
            value={lang}
            onChange={(e) => changeLang(e.target.value as Lang)}
            aria-label="language"
          >
            <option value="cs">Čeština</option>
            <option value="en">English</option>
          </select>
          <span className="sidebar-select">
            <ThemePicker compact />
          </span>
          <button
            className="ghost logout"
            title={t("nav.logout")}
            onClick={async () => {
              await api.auth.logout();
              window.location.href = "/";
            }}
          >
            <LogOut size={16} />
            <span>{t("nav.logout")}</span>
          </button>
        </div>
      </aside>
      <main className={`main${showSplit ? " has-split" : ""}`}>
        <div className="pane pane-main">
          {building?.kind === "training" && <TrainingBar />}
          <div className="page-enter" key={location.pathname}>
            <AppRoutes />
          </div>
        </div>
        {showSplit && (
          <SplitPane
            path={split.path!}
            onPath={split.setPath}
            onClose={() => split.setPath(null)}
            openLeft={(p) => navigate(p)}
          />
        )}
      </main>
    </div>
  );
}

/** The second pane: the same app with its own history; the menu keeps driving the left pane. */
function SplitPane({
  path,
  onPath,
  onClose,
  openLeft,
}: {
  path: string;
  onPath: (p: string) => void;
  onClose: () => void;
  openLeft: (p: string) => void;
}) {
  return (
    <section className="pane pane-split">
      {/* A router of its own inside the app's router (React Router allows that only outside its context). */}
      <UNSAFE_LocationContext.Provider value={null as never}>
        <MemoryRouter initialEntries={[path]}>
          <SplitBar onPath={onPath} onClose={onClose} openLeft={openLeft} />
          <div className="pane-body">
            <SplitRoutes />
          </div>
        </MemoryRouter>
      </UNSAFE_LocationContext.Provider>
    </section>
  );
}

function SplitRoutes() {
  const location = useLocation();
  return (
    <div className="page-enter" key={location.pathname}>
      <AppRoutes />
    </div>
  );
}

function SplitBar({
  onPath,
  onClose,
  openLeft,
}: {
  onPath: (p: string) => void;
  onClose: () => void;
  openLeft: (p: string) => void;
}) {
  const { t } = useI18n();
  const location = useLocation();
  const navigate = useNavigate();
  const here = location.pathname + location.search;
  useEffect(() => onPath(here), [here, onPath]);
  return (
    <div className="split-bar">
      <button
        className="ghost icon"
        title={t("split.back")}
        onClick={() => navigate(-1)}
      >
        <ArrowLeft size={15} />
      </button>
      <Columns2 size={14} className="muted" />
      <span className="small-text muted truncate">{t("split.title")}</span>
      <div className="spacer" />
      <button
        className="ghost small"
        title={t("split.openLeft")}
        onClick={() => openLeft(here)}
      >
        <ExternalLink size={13} /> {t("split.openLeft")}
      </button>
      <button
        className="ghost icon"
        title={`${t("split.close")} (Ctrl+\\)`}
        onClick={onClose}
      >
        <X size={15} />
      </button>
    </div>
  );
}
