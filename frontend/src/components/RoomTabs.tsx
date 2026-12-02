import {
  CalendarClock,
  FlaskConical,
  FolderOpen,
  ListTodo,
  MessagesSquare,
  Settings as SettingsIcon,
  Star,
  Table2,
  Users,
  Workflow,
} from "lucide-react";
import type { ReactNode } from "react";
import { Link, NavLink } from "react-router-dom";
import type { Room } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import { useSimple, useUiPrefs } from "../lib/uiprefs";

/** One bar for every page of a room: conversations, team, workflow, tests, schedules, files, records, tasks,
 * settings. */
export function RoomTabs({
  room,
  parent,
  actions,
}: {
  room: Room;
  parent?: Room | null;
  /** Extra controls on the title row (e.g. the approvals switch in the chat). */
  actions?: ReactNode;
}) {
  const { t } = useI18n();
  const { can } = useAuth();
  const { isPinned, togglePin } = useUiPrefs();
  const simple = useSimple();
  const use = can("rooms", "use", room.id);
  const edit = can("rooms", "edit", room.id);
  const base = `/rooms/${room.id}`;
  const tabs = [
    {
      to: base,
      icon: <MessagesSquare size={15} />,
      label: t("roomTabs.chat"),
      on: true,
      end: true,
    },
    {
      to: `${base}/team`,
      icon: <Users size={15} />,
      label: t("team.title"),
      on: true,
    },
    {
      to: `${base}/workflow`,
      icon: <Workflow size={15} />,
      label: t("workflow.short"),
      on: use && (!simple || room.strategy === "workflow"),
    },
    {
      to: `${base}/evals`,
      icon: <FlaskConical size={15} />,
      label: t("evals.short"),
      on: use && !simple,
    },
    {
      to: `${base}?panel=schedules`,
      icon: <CalendarClock size={15} />,
      label: t("schedules.title"),
      on: use,
    },
    {
      to: `${base}?panel=files`,
      icon: <FolderOpen size={15} />,
      label: t("room.files"),
      on: use,
    },
    {
      to: `${base}?panel=records`,
      icon: <Table2 size={15} />,
      label: t("records.title"),
      on: use,
    },
    {
      to: `/tasks?room=${room.id}`,
      icon: <ListTodo size={15} />,
      label: t("nav.tasks"),
      on: use,
    },
    {
      to: `${base}/settings`,
      icon: <SettingsIcon size={15} />,
      label: t("room.settings"),
      on: edit,
    },
  ].filter((x) => x.on);
  return (
    <div className="room-tabs-wrap">
      <div className="room-title row">
        {parent && (
          <Link
            to={`/rooms/${parent.id}`}
            className="muted small-text"
            style={{ textDecoration: "none" }}
          >
            {parent.name} /
          </Link>
        )}
        <Link to={base} className="room-title-name">
          {room.name}
        </Link>
        <button
          className={`ghost icon pin-btn${isPinned(room.id) ? " on" : ""}`}
          title={isPinned(room.id) ? t("pin.remove") : t("pin.add")}
          aria-label={isPinned(room.id) ? t("pin.remove") : t("pin.add")}
          onClick={() => togglePin(room.id)}
        >
          <Star size={16} />
        </button>
        {room.archived_at && (
          <span className="badge">{t("trash.tabArchive")}</span>
        )}
        {actions && (
          <>
            <div className="spacer" />
            <div className="room-actions">{actions}</div>
          </>
        )}
      </div>
      <nav className="room-tabs" aria-label={room.name}>
        {tabs.map((tab) => (
          <NavLink
            key={tab.to}
            to={tab.to}
            end={tab.end}
            className={({ isActive }) =>
              `room-tab${isActive && !tab.to.includes("?") && !tab.to.startsWith("/tasks") ? " active" : ""}`
            }
          >
            {tab.icon}
            <span>{tab.label}</span>
          </NavLink>
        ))}
      </nav>
    </div>
  );
}
