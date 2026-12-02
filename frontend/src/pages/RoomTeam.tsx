import {
  ArrowDown,
  ArrowUp,
  GripVertical,
  Copy,
  Crown,
  Download,
  History,
  Plus,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import AgentEditor from "../components/AgentEditor";
import AgentVersions from "../components/AgentVersions";
import { Avatar, IdBadge, Modal, useToast } from "../components/ui";
import {
  api,
  type Agent,
  type AgentInput,
  type ReviewConfig,
  type Room,
} from "../lib/api";
import { useData } from "../lib/data";
import { useI18n } from "../lib/i18n";
import { TEMPLATES, templateToAgent } from "../lib/templates";
import { RoomTabs } from "../components/RoomTabs";

function toInput(a: Agent): AgentInput {
  const {
    name,
    description,
    system_prompt,
    provider,
    model,
    credential_id,
    params,
    tools,
    mcp,
    connectors,
    routing,
    max_steps,
    color,
  } = a;
  return {
    name,
    description,
    system_prompt,
    provider,
    model,
    credential_id,
    params,
    tools,
    mcp,
    connectors: connectors ?? [],
    routing,
    max_steps,
    color,
  };
}

export default function RoomTeam() {
  const { roomId, agentId } = useParams();
  const navigate = useNavigate();
  const { t, lang } = useI18n();
  const { meta, reloadAgents } = useData();
  const toast = useToast();
  const [room, setRoom] = useState<Room | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [draft, setDraft] = useState<AgentInput | null>(null);
  const [showTemplates, setShowTemplates] = useState(false);
  const [dialog, setDialog] = useState<"import" | "copy" | null>(null);
  const [showVersions, setShowVersions] = useState(false);

  const load = useCallback(async () => {
    if (!roomId) return [];
    const [r, list] = await Promise.all([
      api.rooms.get(roomId),
      api.rooms.agents(roomId),
    ]);
    setRoom(r);
    setAgents(list);
    return list;
  }, [roomId]);

  useEffect(() => {
    load()
      .then((list) => {
        if (!agentId && list.length)
          navigate(`/rooms/${roomId}/team/${list[0].id}`, { replace: true });
      })
      .catch(() => navigate("/rooms"));
  }, [load, agentId, roomId, navigate]);

  const current = agents.find((a) => a.id === agentId);
  useEffect(() => {
    setDraft(current ? toInput(current) : null);
  }, [current]);

  const changed = async (selectId?: string) => {
    await load();
    reloadAgents();
    if (selectId) navigate(`/rooms/${roomId}/team/${selectId}`);
  };

  const create = async (body: AgentInput) => {
    if (!roomId) return;
    try {
      const agent = await api.rooms.createAgent(roomId, body);
      setShowTemplates(false);
      await changed(agent.id);
    } catch (e) {
      toast.error(e);
    }
  };

  const defaultModel = room?.default_model ??
    meta?.default_model ?? { provider: "mock", model: "demo" };
  const blank: AgentInput = {
    name: t("team.newName"),
    description: "",
    system_prompt: "",
    provider: defaultModel.provider,
    model: defaultModel.model,
    credential_id: null,
    params: {},
    tools: [],
    mcp: [],
    connectors: [],
    max_steps: 20,
    color: "",
  };

  const move = async (id: string, dir: -1 | 1) => {
    if (!roomId) return;
    const ids = agents.map((a) => a.id);
    const i = ids.indexOf(id);
    const j = i + dir;
    // Index 0 is the manager, which always stays first.
    if (j < 1 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    setAgents(await api.rooms.reorder(roomId, ids));
  };
  // Drag and drop: the dragged agent lands before the one it is dropped on (or last).
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const dropOn = async (targetId: string | null) => {
    const id = dragId;
    setDragId(null);
    setOverId(null);
    if (!roomId || !id || id === targetId) return;
    const ids = agents.map((a) => a.id).filter((x) => x !== id);
    const at = targetId ? ids.indexOf(targetId) : ids.length;
    ids.splice(Math.max(1, at), 0, id); // never above the manager
    const before = agents.map((a) => a.id).join();
    if (ids.join() === before) return;
    setAgents(agents.slice().sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id)));
    setAgents(await api.rooms.reorder(roomId, ids));
  };

  const save = async () => {
    if (!current || !draft) return;
    try {
      await api.agents.update(current.id, draft);
      await changed();
      toast.ok(t("common.saved"));
    } catch (e) {
      toast.error(e);
    }
  };

  if (!room) return null;
  const canEdit = room.my_level === "edit";
  const review = (room.config.review ?? {}) as ReviewConfig;
  const criticId = review.enabled ? review.critic_agent_id : null;

  return (
    <div className="page">
      <RoomTabs room={room} />
      <div className="page-header">
        <div>
          <h1>
            {t("team.title")}
          </h1>
          <p className="subtitle">{t("team.subtitle")}</p>
        </div>
        {canEdit && (
          <div className="row wrap">
            <button onClick={() => setDialog("import")}>
              <Download size={16} /> {t("team.import")}
            </button>
            <button onClick={() => setShowTemplates((s) => !s)}>
              <Sparkles size={16} /> {t("team.fromTemplate")}
            </button>
            <button className="primary" onClick={() => create(blank)}>
              <Plus size={16} /> {t("team.new")}
            </button>
          </div>
        )}
      </div>
      {!canEdit && (
        <div className="notice" style={{ marginBottom: 16 }}>
          {t("team.readOnly")}
        </div>
      )}

      {showTemplates && (
        <div className="card-grid" style={{ marginBottom: 20 }}>
          {TEMPLATES.filter((tpl) => tpl.id !== "manager").map((tpl) => (
            <button
              key={tpl.id}
              className="card room-card"
              style={{ alignItems: "flex-start" }}
              onClick={() => create(templateToAgent(tpl, lang, defaultModel))}
            >
              <div className="row">
                <Avatar name={tpl.name[lang]} color={tpl.color} />
                <strong>{tpl.name[lang]}</strong>
              </div>
              <span
                className="muted small-text"
                style={{ whiteSpace: "normal", textAlign: "left" }}
              >
                {tpl.description[lang]}
              </span>
            </button>
          ))}
        </div>
      )}

      <div className="split">
        <div className="card" style={{ padding: 8 }}>
          <div className="list">
            {agents.map((a, i) => {
              const draggable = canEdit && !a.is_lead && agents.length > 2;
              return (
              <div
                key={a.id}
                className={`row team-row${dragId === a.id ? " dragging" : ""}${overId === a.id && dragId !== a.id ? " drop-before" : ""}`}
                style={{ gap: 2 }}
                draggable={draggable}
                onDragStart={(e) => {
                  e.dataTransfer.effectAllowed = "move";
                  setDragId(a.id);
                }}
                onDragEnd={() => {
                  setDragId(null);
                  setOverId(null);
                }}
                onDragOver={(e) => {
                  if (!dragId || a.is_lead) return;
                  e.preventDefault();
                  setOverId(a.id);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  if (!a.is_lead) dropOn(a.id);
                }}
              >
                {draggable && (
                  <span className="drag-handle desktop-only" title={t("team.drag")}>
                    <GripVertical size={14} />
                  </span>
                )}
                <button
                  className={`list-item${a.id === agentId ? " active" : ""}`}
                  onClick={() => navigate(`/rooms/${room.id}/team/${a.id}`)}
                >
                  <Avatar name={a.name} color={a.color} />
                  <div style={{ minWidth: 0 }}>
                    <div className="title">
                      {a.is_lead && (
                        <Crown
                          size={12}
                          style={{ marginRight: 4, color: "var(--warn)" }}
                        />
                      )}
                      {a.id === criticId && (
                        <ShieldCheck
                          size={12}
                          style={{ marginRight: 4, color: "var(--danger)" }}
                        />
                      )}
                      {a.name}
                    </div>
                    <div className="meta">
                      {a.provider} · {a.model}
                    </div>
                  </div>
                </button>
                {draggable && (
                  <div className="mobile-only" style={{ flexDirection: "column" }}>
                    <button
                      className="ghost icon"
                      disabled={i <= 1}
                      onClick={() => move(a.id, -1)}
                      title={t("team.moveUp")}
                    >
                      <ArrowUp size={13} />
                    </button>
                    <button
                      className="ghost icon"
                      disabled={i === agents.length - 1}
                      onClick={() => move(a.id, 1)}
                      title={t("team.moveDown")}
                    >
                      <ArrowDown size={13} />
                    </button>
                  </div>
                )}
              </div>
              );
            })}
            {dragId && (
              <div
                className={`team-drop-end${overId === "end" ? " drop-before" : ""}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setOverId("end");
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  dropOn(null);
                }}
              />
            )}
          </div>
        </div>

        {current && draft ? (
          <fieldset disabled={!canEdit} className="plain-fieldset">
            <AgentEditor
              key={current.id}
              roomId={room.id}
              agentId={current.id}
              draft={draft}
              setDraft={setDraft}
              onSave={save}
              badge={
                <>
                <IdBadge id={current.id} />
                {current.is_lead ? (
                  <div className="notice row">
                    <Crown size={14} /> <strong>{t("team.manager")}</strong> –{" "}
                    {t("team.managerHint")}
                  </div>
                ) : current.id === criticId ? (
                  <div className="notice row">
                    <ShieldCheck size={14} />{" "}
                    <strong>{t("review.critic")}</strong> –{" "}
                    {t("review.criticHint")}
                  </div>
                ) : null}
                </>
              }
              onDuplicate={async () => {
                const copy = await api.agents.duplicate(current.id);
                await changed(copy.id);
              }}
              actions={
                <>
                  <button
                    type="button"
                    onClick={() => setShowVersions(true)}
                    disabled={false}
                  >
                    <History size={15} />{" "}
                    {t("versions.button", { v: current.version ?? 1 })}
                  </button>
                  <button onClick={() => setDialog("copy")}>
                    <Copy size={15} /> {t("team.copyTo")}
                  </button>
                </>
              }
              onDelete={
                current.is_lead
                  ? undefined
                  : async () => {
                      if (
                        !confirm(
                          t("common.confirmDelete", { name: current.name }),
                        )
                      )
                        return;
                      await api.agents.remove(current.id);
                      await changed();
                      navigate(`/rooms/${room.id}/team`);
                    }
              }
            />
          </fieldset>
        ) : (
          <div className="empty">{t("team.select")}</div>
        )}
      </div>

      {showVersions && current && (
        <AgentVersions
          agentId={current.id}
          canRestore={canEdit}
          onClose={() => setShowVersions(false)}
          onRestored={async () => {
            setShowVersions(false);
            await changed();
          }}
        />
      )}
      {dialog === "copy" && current && (
        <RoomPicker
          title={`${t("team.copyTo")} ${current.name}`}
          hint={t("team.copyToHint")}
          excludeRoomId={room.id}
          onClose={() => setDialog(null)}
          onPickRoom={async (target) => {
            try {
              await api.agents.copy(current.id, target.id);
              reloadAgents();
              setDialog(null);
              toast.ok(t("team.copied", { room: target.name }));
            } catch (e) {
              toast.error(e);
            }
          }}
        />
      )}
      {dialog === "import" && (
        <RoomPicker
          title={t("team.import")}
          hint={t("team.importHint")}
          excludeRoomId={room.id}
          pickAgents
          onClose={() => setDialog(null)}
          onPickAgent={async (agentIdToCopy) => {
            try {
              const copy = await api.agents.copy(agentIdToCopy, room.id);
              setDialog(null);
              await changed(copy.id);
            } catch (e) {
              toast.error(e);
            }
          }}
        />
      )}
    </div>
  );
}

/** Lists the other rooms: pick a room (copy target) or one of their agents (import). */
function RoomPicker({
  title,
  hint,
  excludeRoomId,
  pickAgents,
  onClose,
  onPickRoom,
  onPickAgent,
}: {
  title: string;
  hint: string;
  excludeRoomId: string;
  pickAgents?: boolean;
  onClose: () => void;
  onPickRoom?: (room: Room) => void;
  onPickAgent?: (agentId: string) => void;
}) {
  const { t } = useI18n();
  const [rooms, setRooms] = useState<Room[] | null>(null);
  useEffect(() => {
    api.rooms
      .list()
      .then((list) => setRooms(list.filter((r) => r.id !== excludeRoomId)));
  }, [excludeRoomId]);
  return (
    <Modal title={title} onClose={onClose}>
      <p className="field-hint" style={{ marginTop: 0 }}>
        {hint}
      </p>
      {rooms?.length === 0 && (
        <div className="muted">{t("team.noOtherRooms")}</div>
      )}
      <div className="stack" style={{ gap: 8 }}>
        {rooms?.map((r) =>
          pickAgents ? (
            <div key={r.id}>
              <div className="muted small-text" style={{ marginBottom: 4 }}>
                {r.name}
              </div>
              <div className="list">
                {r.agents.map((a) => (
                  <button
                    key={a.id}
                    className="list-item"
                    onClick={() => onPickAgent?.(a.id)}
                  >
                    <Avatar name={a.name} color={a.color} />
                    <div style={{ minWidth: 0 }}>
                      <div className="title">
                        {a.is_lead && (
                          <Crown
                            size={12}
                            style={{ marginRight: 4, color: "var(--warn)" }}
                          />
                        )}
                        {a.name}
                      </div>
                      <div className="meta">
                        {a.description || `${a.provider} · ${a.model}`}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <button
              key={r.id}
              className="list-item"
              onClick={() => onPickRoom?.(r)}
            >
              <div className="avatars">
                {r.agents.slice(0, 4).map((a) => (
                  <Avatar key={a.id} name={a.name} color={a.color} size={22} />
                ))}
              </div>
              <div className="title">{r.name}</div>
            </button>
          ),
        )}
      </div>
    </Modal>
  );
}
