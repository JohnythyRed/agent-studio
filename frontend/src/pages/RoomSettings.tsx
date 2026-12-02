import {
  Archive,
  Braces,
  Download,
  Gauge,
  History,
  LayoutTemplate,
  Library,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Users,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, NavLink, useNavigate, useParams } from "react-router-dom";
import {
  BasicsFields,
  BehaviourFields,
  KbFields,
  LimitsFields,
  ReviewSection,
  RoomKeys,
  StrategyFields,
  roomInput,
} from "../components/RoomFields";
import { OutputSchemaSection, WebhooksSection } from "../components/RoomOutput";
import { RoomChannels } from "../components/RoomChannels";
import { RoomTabs } from "../components/RoomTabs";
import {
  TaskTemplatesSection,
  VariablesSection,
} from "../components/RoomVariables";
import { IdBadge, SimpleHint, useToast } from "../components/ui";
import {
  api,
  type Floor,
  type KnowledgeBase,
  type ReviewConfig,
  type Room,
  type RoomInput,
  type RoomTemplate,
  type RoomVariable,
  type TaskTemplate,
} from "../lib/api";
import { useData } from "../lib/data";
import { useAuth } from "../lib/auth";
import { SkillPicker } from "../components/SkillPicker";
import { VersionHistory } from "../components/AgentVersions";
import { Dropdown } from "../components/ui";
import { useSimple } from "../lib/uiprefs";
import { useI18n, type I18nKey } from "../lib/i18n";

const TABS = [
  { id: "general", icon: <SlidersHorizontal size={15} /> },
  { id: "team", icon: <Users size={15} /> },
  { id: "variables", icon: <Braces size={15} /> },
  { id: "knowledge", icon: <Library size={15} /> },
  { id: "quality", icon: <ShieldCheck size={15} /> },
  { id: "outputs", icon: <Send size={15} /> },
  { id: "limits", icon: <Gauge size={15} /> },
] as const;
type TabId = (typeof TABS)[number]["id"];
const SIMPLE_HIDDEN_TABS: TabId[] = ["variables", "quality", "outputs"];

/** A room's settings on its own page: one tab per topic, each saved on its own. */
export default function RoomSettingsPage() {
  const { roomId, tab: tabParam } = useParams();
  const { t } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const { reloadAgents, reloadCredentials } = useData();
  const { can } = useAuth();
  const simple = useSimple();
  const tabs = TABS.filter(
    (x) => !simple || !SIMPLE_HIDDEN_TABS.includes(x.id),
  );
  const tab: TabId = (tabs.find((x) => x.id === tabParam)?.id ??
    "general") as TabId;
  const [room, setRoom] = useState<Room | null>(null);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [floors, setFloors] = useState<Floor[]>([]);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [draft, setDraft] = useState<RoomInput | null>(null);
  const [history, setHistory] = useState(false);
  const [templates, setTemplates] = useState<RoomTemplate[]>([]);
  const load = useCallback(async () => {
    if (!roomId) return;
    try {
      const r = await api.rooms.get(roomId);
      setRoom(r);
      setDraft(roomInput(r));
    } catch (e) {
      toast.error(e);
    }
  }, [roomId, toast]);
  useEffect(() => {
    load();
    api.rooms
      .list()
      .then(setRooms)
      .catch(() => {});
    api.floors
      .list()
      .then(setFloors)
      .catch(() => {});
    api.kb
      .list()
      .then(setKbs)
      .catch(() => {});
    if (can("templates", "edit"))
      api.templates
        .list("cs")
        .then((l) => setTemplates(l.filter((x) => !x.builtin)))
        .catch(() => {});
  }, [load, can]);
  // Each tab starts from the saved room: switching tabs drops what was not saved (after asking).
  const dirty = useMemo(
    () =>
      !!room &&
      !!draft &&
      JSON.stringify(roomInput(room)) !== JSON.stringify(draft),
    [room, draft],
  );
  useEffect(() => {
    if (room) setDraft(roomInput(room));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!room || !draft) return null;
  const set = (p: Partial<RoomInput>) =>
    setDraft((d) => (d ? { ...d, ...p } : d));
  const save = async () => {
    try {
      const saved = await api.rooms.update(room.id, draft);
      setRoom(saved);
      setDraft(roomInput(saved));
      toast.ok(t("common.saved"));
    } catch (e) {
      toast.error(e);
    }
  };
  const parent = rooms.find((r) => r.id === room.parent_room_id) ?? null;

  return (
    <div className="page wide-page">
      <RoomTabs room={room} parent={parent} />
      <div className="settings-layout">
        <nav className="card settings-nav">
          {tabs.map((x) => (
            <NavLink
              key={x.id}
              to={`/rooms/${room.id}/settings/${x.id}`}
              className={() => (x.id === tab ? "active" : "")}
              onClick={(e) => {
                if (
                  dirty &&
                  x.id !== tab &&
                  !confirm(t("roomSettings.discard"))
                )
                  e.preventDefault();
              }}
            >
              {x.icon} {t(`roomSettings.tab.${x.id}` as I18nKey)}
            </NavLink>
          ))}
          {simple && <SimpleHint />}
        </nav>
        <div className="stack">
          <div className="card stack">
            <h2 style={{ margin: 0 }}>
              {t(`roomSettings.tab.${tab}` as I18nKey)}
            </h2>
            <p className="field-hint" style={{ marginTop: 0 }}>
              {t(`roomSettings.hint.${tab}` as I18nKey)}
            </p>
            {tab === "general" && (
              <>
                <IdBadge id={room.id} />
                <BasicsFields
                  draft={draft}
                  set={set}
                  room={room}
                  rooms={rooms}
                  floors={floors}
                />
                <BehaviourFields draft={draft} set={set} />
              </>
            )}
            {tab === "team" && (
              <>
                <StrategyFields draft={draft} set={set} room={room} />
                <SkillPicker
                  value={(
                    (draft.config.skills as string[] | undefined) ?? []
                  ).map(String)}
                  onChange={(skills) =>
                    set({ config: { ...draft.config, skills } })
                  }
                  hint={t("skills.roomHint")}
                />
                <p className="field-hint">
                  <Link to={`/rooms/${room.id}/team`}>
                    {t("roomSettings.toTeam")}
                  </Link>
                </p>
              </>
            )}
            {tab === "variables" && (
              <>
                <VariablesSection
                  roomId={room.id}
                  variables={(draft.config.variables ?? []) as RoomVariable[]}
                  onChange={(variables) =>
                    set({ config: { ...draft.config, variables } })
                  }
                />
                <TaskTemplatesSection
                  templates={
                    (draft.config.task_templates ?? []) as TaskTemplate[]
                  }
                  onChange={(task_templates) =>
                    set({ config: { ...draft.config, task_templates } })
                  }
                />
              </>
            )}
            {tab === "knowledge" && (
              <KbFields draft={draft} set={set} kbs={kbs} />
            )}
            {tab === "quality" && (
              <>
                <ReviewSection
                  room={room}
                  review={(draft.config.review ?? {}) as ReviewConfig}
                  onChange={(review) =>
                    set({ config: { ...draft.config, review } })
                  }
                  onRoom={(r) => {
                    setRoom(r);
                    setDraft(roomInput(r));
                  }}
                />
                <p className="field-hint">
                  <Link to={`/rooms/${room.id}/evals`}>
                    {t("roomSettings.toEvals")}
                  </Link>
                </p>
              </>
            )}
            {tab === "outputs" && (
              <OutputSchemaSection
                schema={
                  (
                    draft.config.output as
                      | { schema?: Record<string, unknown> }
                      | undefined
                  )?.schema ?? null
                }
                onChange={(schema) =>
                  set({
                    config: {
                      ...draft.config,
                      output: schema ? { schema } : undefined,
                    },
                  })
                }
              />
            )}
            {tab === "limits" && <LimitsFields draft={draft} set={set} />}
            <div className="settings-save">
              <button
                className="primary"
                onClick={save}
                disabled={!dirty || !draft.name.trim()}
              >
                {t("common.save")}
              </button>
              {dirty && (
                <span className="small-text muted">
                  {t("roomSettings.unsaved")}
                </span>
              )}
            </div>
          </div>

          {/* Parts that save on their own. */}
          {tab === "knowledge" && (
            <div className="card">
              <RoomKeys room={room} />
            </div>
          )}
          {tab === "outputs" && (
            <>
              <div className="card">
                <WebhooksSection roomId={room.id} />
              </div>
              <div className="card">
                <RoomChannels roomId={room.id} />
              </div>
            </>
          )}
          {tab === "general" && (
            <div className="card stack">
              <h3 style={{ margin: 0 }}>{t("roomSettings.more")}</h3>
              {history && (
                <VersionHistory
                  kind="room"
                  title={t("versions.roomTitle")}
                  firstNote={t("versions.firstRoomVersion")}
                  source={api.history.room(room.id)}
                  canRestore
                  onClose={() => setHistory(false)}
                  onRestored={() => {
                    setHistory(false);
                    load();
                  }}
                />
              )}
              <div className="row wrap">
                <a
                  className="btn"
                  style={{ textDecoration: "none" }}
                  href={api.rooms.exportUrl(room.id)}
                  download={`${room.name}.room.json`}
                >
                  <Download size={15} /> {t("templates.export")}
                </a>
                <button
                  onClick={async () => {
                    const name = prompt(t("templates.saveName"), room.name);
                    if (!name?.trim()) return;
                    try {
                      await api.templates.save(
                        room.id,
                        name.trim(),
                        room.description,
                      );
                      toast.ok(t("templates.savedOk", { name: name.trim() }));
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  <LayoutTemplate size={15} /> {t("templates.saveAs")}
                </button>
                {templates.length > 0 && (
                  <Dropdown
                    className="dropdown-actions"
                    label={
                      <>
                        <LayoutTemplate size={15} /> {t("templates.updateFrom")}
                      </>
                    }
                  >
                    {templates.map((tpl) => (
                      <button
                        key={tpl.id}
                        onClick={async () => {
                          if (
                            !confirm(
                              t("templates.updateConfirm", { name: tpl.name }),
                            )
                          )
                            return;
                          try {
                            const out = await api.templates.update(tpl.id, {
                              name: tpl.name,
                              description: tpl.description,
                              room_id: room.id,
                            });
                            toast.ok(
                              t("templates.updated", {
                                name: tpl.name,
                                v: out.version ?? 1,
                              }),
                            );
                          } catch (e) {
                            toast.error(e);
                          }
                        }}
                      >
                        {tpl.name} {tpl.version ? `(v${tpl.version})` : ""}
                      </button>
                    ))}
                  </Dropdown>
                )}
                <button onClick={() => setHistory(true)}>
                  <History size={15} /> {t("versions.roomButton")}
                </button>
                <button
                  onClick={async () => {
                    try {
                      await api.bulk({
                        kind: "rooms",
                        ids: [room.id],
                        action: room.archived_at ? "unarchive" : "archive",
                      });
                      load();
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  <Archive size={15} />{" "}
                  {room.archived_at ? t("trash.unarchive") : t("bulk.archive")}
                </button>
                <button
                  className="danger"
                  onClick={async () => {
                    if (!confirm(t("trash.confirm", { name: room.name })))
                      return;
                    try {
                      await api.rooms.remove(room.id);
                      reloadCredentials();
                      reloadAgents();
                      navigate("/rooms");
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  <Trash2 size={15} /> {t("bulk.trash")}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
