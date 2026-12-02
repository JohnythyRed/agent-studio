import {
  Archive,
  CheckSquare,
  CornerDownRight,
  Move,
  Star,
  FileUp,
  Layers,
  LayoutGrid,
  LayoutTemplate,
  Network,
  Pencil,
  Plus,
  Rows3,
  Sparkles,
  Trash2,
  Users,
  Wallet,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { GuideEmpty } from "../components/GuideEmpty";
import { BulkBar } from "./Trash";
import { SortSelect } from "../components/SortSelect";
import { sortItems, useUiPrefs } from "../lib/uiprefs";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import RoomEditor from "../components/RoomEditor";
import RoomWizard from "../components/RoomWizard";
import TemplateGallery from "../components/TemplateGallery";
import { Avatar, useToast } from "../components/ui";
import {
  api,
  type BulkAction,
  type CreatedRoom,
  type Floor,
  type Room,
} from "../lib/api";
import { useData } from "../lib/data";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import { TEMPLATES, templateToAgent } from "../lib/templates";

export default function RoomsPage() {
  const { t, lang } = useI18n();
  const { reloadAgents } = useData();
  const { can } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const [allRooms, setRooms] = useState<Room[] | null>(null);
  // Archived rooms leave the floors; they are listed under Archive.
  const rooms = allRooms ? allRooms.filter((r) => !r.archived_at) : null;
  const archivedCount = (allRooms ?? []).length - (rooms ?? []).length;
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const pickRoom = (id: string) =>
    setPicked((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const runBulk = async (action: BulkAction, floorId?: string | null) => {
    const ids = [...picked];
    if (
      action === "trash" &&
      !confirm(t("bulk.trashConfirm", { count: ids.length }))
    )
      return;
    try {
      const r = await api.bulk({
        kind: "rooms",
        ids,
        action,
        floor_id: floorId,
      });
      if (r.failed.length) toast.error(r.failed.map((f) => f.error).join("; "));
      else toast.ok(t("bulk.done", { count: r.done.length }));
    } catch (e) {
      toast.error(e);
    }
    setPicked(new Set());
    reload();
  };
  // false = closed, otherwise the floor of the new room (null = none)
  const [creating, setCreating] = useState<string | null | false>(false);
  const [params, setParams] = useSearchParams();
  useEffect(() => {
    if (params.get("new") !== "1") return;
    setCreating(null);
    setParams({}, { replace: true });
  }, [params, setParams]);
  const [gallery, setGallery] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const created = async ({ room, warnings }: CreatedRoom) => {
    await reloadAgents();
    if (warnings.length)
      toast.ok(`${t("templates.warnings")} ${warnings.join("; ")}`);
    navigate(`/rooms/${room.id}`);
  };

  const importFile = async (file: File | undefined) => {
    if (!file) return;
    try {
      const data = JSON.parse(await file.text());
      await created(await api.rooms.import(data));
    } catch (e) {
      toast.error(e instanceof SyntaxError ? t("templates.badFile") : e);
    }
  };

  useEffect(() => {
    api.rooms.list().then(setRooms).catch(toast.error);
  }, [toast.error]);
  const [floors, setFloors] = useState<Floor[]>([]);
  const [view, setView] = useState<"open" | "compact">(() => {
    try {
      return localStorage.getItem(VIEW_KEY) === "compact" ? "compact" : "open";
    } catch {
      return "open";
    }
  });
  const changeView = (v: "open" | "compact") => {
    setView(v);
    try {
      localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* private mode */
    }
  };
  const [dragId, setDragId] = useState<string | null>(null);
  const [overFloor, setOverFloor] = useState<string | null>(null);
  const loadFloors = useCallback(
    () =>
      api.floors
        .list()
        .then(setFloors)
        .catch(() => {}),
    [],
  );
  useEffect(() => {
    loadFloors();
  }, [loadFloors]);
  const reload = () => {
    api.rooms.list().then(setRooms).catch(toast.error);
    loadFloors();
  };
  // Floors in order, then rooms without a floor (also those whose floor you cannot see).
  const { prefs: ui, sortOf, update: updateUi, setSort } = useUiPrefs();
  const sortMode = sortOf("rooms");
  const [reorder, setReorder] = useState(false);
  const sorted = (list: Room[]) =>
    sortItems(
      list,
      sortMode,
      {
        id: (r) => r.id,
        name: (r) => r.name,
        created: (r) => r.created_at,
        updated: (r) => r.updated_at ?? "",
      },
      ui.room_order,
    );
  // Drag and drop in your own order (sorting "custom"): the dragged room goes before the one it is dropped on.
  const dropOnRoom = (targetId: string) => {
    if (!reorder || !dragId || dragId === targetId) return;
    const order = sorted(rooms ?? [])
      .map((r) => r.id)
      .filter((id) => id !== dragId);
    order.splice(order.indexOf(targetId), 0, dragId);
    updateUi({ room_order: order });
  };
  const known = new Set(floors.map((f) => f.id));
  const sections: { floor: Floor | null; items: Room[] }[] = [
    ...floors.map((f) => ({
      floor: f,
      items: sorted((rooms ?? []).filter((r) => r.floor_id === f.id)),
    })),
    {
      floor: null,
      items: sorted(
        (rooms ?? []).filter((r) => !r.floor_id || !known.has(r.floor_id)),
      ),
    },
  ].filter((x) => x.floor || x.items.length || !floors.length);

  const addFloor = async () => {
    const name = prompt(t("floors.namePrompt"))?.trim();
    if (!name) return;
    await api.floors.create(name).catch(toast.error);
    loadFloors();
  };
  const renameFloor = async (floor: Floor) => {
    const name = prompt(t("floors.namePrompt"), floor.name)?.trim();
    if (!name || name === floor.name) return;
    await api.floors.update(floor.id, name).catch(toast.error);
    loadFloors();
  };
  const setBudget = async (floor: Floor) => {
    const raw = prompt(
      t("floors.budgetPrompt"),
      floor.budget_usd == null ? "" : String(floor.budget_usd),
    );
    if (raw === null) return;
    const value = raw.trim() === "" ? null : Number(raw.replace(",", "."));
    if (value !== null && (Number.isNaN(value) || value < 0))
      return toast.error(t("floors.budgetInvalid"));
    await api.floors.update(floor.id, floor.name, value).catch(toast.error);
    loadFloors();
  };
  const deleteFloor = async (floor: Floor) => {
    if (!confirm(t("floors.deleteConfirm", { name: floor.name }))) return;
    await api.floors.remove(floor.id).catch(toast.error);
    reload();
  };
  const moveTo = async (floorId: string | null) => {
    const id = dragId;
    setDragId(null);
    setOverFloor(null);
    if (!id) return;
    setRooms((all) =>
      (all ?? []).map((r) => (r.id === id ? { ...r, floor_id: floorId } : r)),
    );
    try {
      await api.rooms.setFloor(id, floorId);
    } catch (e) {
      toast.error(e);
    }
    reload();
  };

  const createDemo = async () => {
    try {
      // The room brings its manager; the demo adds a researcher and a developer.
      // A second demo gets a number: room names are unique.
      const base = lang === "cs" ? "Demo tým" : "Demo team";
      const names = new Set(
        (rooms ?? []).map((r) => r.name.trim().toLowerCase()),
      );
      let name = base;
      for (let n = 2; names.has(name.toLowerCase()); n++) name = `${base} ${n}`;
      const room = await api.rooms.create({
        name,
        description:
          lang === "cs"
            ? "Manažer + výzkumník + programátor (bez API klíče)"
            : "Manager + researcher + developer (no API key)",
        strategy: "manager",
        config: {},
        limits: {},
        approvals_enabled: true,
        kb_ids: [],
      });
      const demo = { provider: "mock", model: "demo" };
      const lead = await api.agents.get(room.lead_agent_id!);
      await api.agents.update(lead.id, { ...lead, ...demo });
      for (const id of ["researcher", "coder"]) {
        await api.rooms.createAgent(
          room.id,
          templateToAgent(TEMPLATES.find((x) => x.id === id)!, lang, demo),
        );
      }
      await reloadAgents();
      navigate(`/rooms/${room.id}`);
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className={`page${can("rooms", "edit") ? "" : " no-create"}`}>
      <div className="page-header">
        <div>
          <h1>{t("rooms.title")}</h1>
          <p className="subtitle">{t("rooms.subtitle")}</p>
        </div>
        <div className="row wrap create-only">
          <button onClick={createDemo}>
            <Sparkles size={16} /> {t("rooms.demo")}
          </button>
          <button onClick={() => fileRef.current?.click()}>
            <FileUp size={16} /> {t("templates.import")}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".json,application/json"
            hidden
            onChange={(e) => {
              importFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          <button onClick={() => setGallery(true)}>
            <LayoutTemplate size={16} /> {t("templates.fromTemplate")}
          </button>
          <button className="primary" onClick={() => setCreating(null)}>
            <Plus size={16} /> {t("rooms.new")}
          </button>
        </div>
      </div>

      {rooms && rooms.length === 0 && <GuideEmpty topic="rooms" />}
      {rooms && rooms.length === 0 && (
        <div className="empty">
          <Users size={28} />
          <p>{t("rooms.empty")}</p>
          <p className="small-text">{t("rooms.demoHint")}</p>
          <div className="row create-only">
            <button className="primary" onClick={createDemo}>
              <Sparkles size={16} /> {t("rooms.demo")}
            </button>
          </div>
        </div>
      )}

      {rooms && rooms.length > 0 && (
        <div className="row floors-toolbar">
          <div className="segmented" role="group" aria-label={t("floors.view")}>
            <button
              className={view === "open" ? "active" : ""}
              onClick={() => changeView("open")}
            >
              <LayoutGrid size={14} /> {t("floors.expanded")}
            </button>
            <button
              className={view === "compact" ? "active" : ""}
              onClick={() => changeView("compact")}
            >
              <Rows3 size={14} /> {t("floors.collapsed")}
            </button>
          </div>
          <SortSelect list="rooms" />
          <button
            className={reorder ? "active" : ""}
            title={t("sort.reorderHint")}
            onClick={() => {
              if (!reorder && sortMode !== "custom") setSort("rooms", "custom");
              setReorder(!reorder);
            }}
          >
            <Move size={15} />{" "}
            {reorder ? t("sort.reorderDone") : t("sort.reorder")}
          </button>
          <div className="spacer" />
          {archivedCount > 0 && (
            <Link to="/trash?tab=archive" className="small-text muted">
              <Archive size={13} />{" "}
              {t("trash.archivedRooms", { count: archivedCount })}
            </Link>
          )}
          {rooms.some((r) => r.my_level === "edit") && (
            <button
              className={selecting ? "active" : ""}
              onClick={() => {
                setSelecting(!selecting);
                setPicked(new Set());
              }}
            >
              <CheckSquare size={15} />{" "}
              {selecting ? t("bulk.stop") : t("bulk.select")}
            </button>
          )}
          {can("rooms", "edit") && (
            <button onClick={addFloor}>
              <Layers size={15} /> {t("floors.new")}
            </button>
          )}
        </div>
      )}

      {selecting && (
        <BulkBar count={picked.size} onClear={() => setPicked(new Set())}>
          {floors.length > 0 && (
            <select
              style={{ width: "auto" }}
              value=""
              onChange={(e) =>
                e.target.value &&
                runBulk(
                  "floor",
                  e.target.value === "none" ? null : e.target.value,
                )
              }
            >
              <option value="">{t("bulk.toFloor")}</option>
              {floors.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
              <option value="none">{t("floors.none")}</option>
            </select>
          )}
          <button onClick={() => runBulk("archive")}>
            <Archive size={14} /> {t("bulk.archive")}
          </button>
          <button className="danger" onClick={() => runBulk("trash")}>
            <Trash2 size={14} /> {t("bulk.trash")}
          </button>
        </BulkBar>
      )}

      {sections.map(({ floor, items }) => {
        const own = floor?.id ?? null;
        const droppable =
          dragId !== null &&
          rooms?.find((r) => r.id === dragId)?.floor_id !== own;
        const body =
          view === "open" ? (
            <div className="card-grid room-grid">
              {items.map((room) => (
                <RoomCard
                  key={room.id}
                  room={room}
                  rooms={allRooms ?? []}
                  onDrag={setDragId}
                  picked={
                    selecting && room.my_level === "edit"
                      ? picked.has(room.id)
                      : undefined
                  }
                  onPick={() => pickRoom(room.id)}
                  reorder={reorder}
                  onDropOn={() => dropOnRoom(room.id)}
                />
              ))}
            </div>
          ) : (
            <div className="room-chips">
              {items.map((room) => (
                <RoomChip
                  key={room.id}
                  room={room}
                  onDrag={setDragId}
                  picked={
                    selecting && room.my_level === "edit"
                      ? picked.has(room.id)
                      : undefined
                  }
                  onPick={() => pickRoom(room.id)}
                  reorder={reorder}
                  onDropOn={() => dropOnRoom(room.id)}
                />
              ))}
            </div>
          );
        if (!floors.length) return <div key="all">{body}</div>;
        return (
          <section
            key={own ?? "none"}
            className={`floor${floor ? "" : " floor-none"}${droppable && overFloor === (own ?? "none") ? " drop-target" : ""}`}
            onDragOver={(e) => {
              if (!droppable) return;
              e.preventDefault();
              setOverFloor(own ?? "none");
            }}
            onDragLeave={() => setOverFloor(null)}
            onDrop={(e) => {
              e.preventDefault();
              moveTo(own);
            }}
          >
            <div className="floor-head row">
              <Layers size={15} className="muted" />
              <strong>{floor ? floor.name : t("floors.none")}</strong>
              <span className="badge">
                {t("floors.roomCount", { count: items.length })}
              </span>
              {floor?.budget_usd != null && (
                <span
                  className={`badge ${(floor.spent_month_usd ?? 0) >= floor.budget_usd ? "danger" : ""}`}
                  title={t("floors.budgetHint")}
                >
                  ${(floor.spent_month_usd ?? 0).toFixed(2)} / $
                  {floor.budget_usd.toFixed(2)}
                </span>
              )}
              <div className="spacer" />
              {floor && can("rooms", "edit") && (
                <>
                  <button
                    className="ghost icon"
                    title={t("floors.addRoom")}
                    aria-label={t("floors.addRoom")}
                    onClick={() => setCreating(floor.id)}
                  >
                    <Plus size={15} />
                  </button>
                  <button
                    className="ghost icon"
                    title={t("floors.rename")}
                    aria-label={t("floors.rename")}
                    onClick={() => renameFloor(floor)}
                  >
                    <Pencil size={14} />
                  </button>
                  <button
                    className="ghost icon"
                    title={t("floors.budget")}
                    aria-label={t("floors.budget")}
                    onClick={() => setBudget(floor)}
                  >
                    <Wallet size={14} />
                  </button>
                  <button
                    className="ghost icon"
                    title={t("floors.delete")}
                    aria-label={t("floors.delete")}
                    onClick={() => deleteFloor(floor)}
                  >
                    <Trash2 size={14} />
                  </button>
                </>
              )}
            </div>
            {items.length ? (
              body
            ) : (
              <div className="muted small-text floor-empty">
                {t("floors.empty")}
              </div>
            )}
          </section>
        );
      })}

      {rooms && rooms.some((r) => r.parent_room_id) && (
        <div className="card" style={{ marginTop: 20 }}>
          <h3 className="row" style={{ marginTop: 0 }}>
            <Network size={17} /> {t("hierarchy.tree")}
          </h3>
          <RoomTree rooms={rooms} parentId={null} />
        </div>
      )}

      {gallery && (
        <TemplateGallery
          onClose={() => setGallery(false)}
          onCreated={created}
        />
      )}

      {creating !== false &&
        (ui.room_wizard ? (
          <RoomWizard
            defaultFloor={creating}
            onClose={() => setCreating(false)}
            onSaved={(r) => navigate(`/rooms/${r.id}/team`)}
          />
        ) : (
          <RoomEditor
            defaultFloor={creating}
            onClose={() => setCreating(false)}
            onSaved={(r) => navigate(`/rooms/${r.id}/team`)}
          />
        ))}
    </div>
  );
}

function RoomTree({
  rooms,
  parentId,
  depth = 0,
}: {
  rooms: Room[];
  parentId: string | null;
  depth?: number;
}) {
  const known = new Set(rooms.map((r) => r.id));
  // Roots: no parent, or a parent that no longer exists.
  const level = rooms.filter((r) =>
    parentId === null
      ? !r.parent_room_id || !known.has(r.parent_room_id)
      : r.parent_room_id === parentId,
  );
  if (!level.length || depth > 20) return null;
  return (
    <ul className="room-tree">
      {level.map((r) => (
        <li key={r.id}>
          <Link to={`/rooms/${r.id}`}>{r.name}</Link>
          <span className="muted small-text"> · {r.agents.length}</span>
          <RoomTree rooms={rooms} parentId={r.id} depth={depth + 1} />
        </li>
      ))}
    </ul>
  );
}

const VIEW_KEY = "agent-studio.floorsView";

function RoomCard({
  room,
  rooms,
  onDrag,
  picked,
  onPick,
  reorder,
  onDropOn,
}: {
  room: Room;
  rooms: Room[];
  onDrag: (id: string | null) => void;
  /** Selection mode: whether it is picked (undefined = not selecting or not yours to change). */
  picked?: boolean;
  onPick?: () => void;
  /** Your own order: drag rooms onto each other. */
  reorder?: boolean;
  onDropOn?: () => void;
}) {
  const { t, pick } = useI18n();
  const { isPinned, togglePin } = useUiPrefs();
  const { meta } = useData();
  const navigate = useNavigate();
  const strategy = meta?.strategies.find((s) => s.id === room.strategy);
  const children = rooms.filter((r) => r.parent_room_id === room.id).length;
  const edit = room.my_level === "edit";
  return (
    <Link
      to={`/rooms/${room.id}`}
      className={`card room-card${picked ? " picked" : ""}${reorder ? " reorder" : ""}`}
      draggable={(edit || reorder) && picked === undefined}
      onDragOver={(e) => reorder && e.preventDefault()}
      onDrop={() => onDropOn?.()}
      onClick={(e) => {
        if (picked === undefined) return;
        e.preventDefault();
        onPick?.();
      }}
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "move";
        onDrag(room.id);
      }}
      onDragEnd={() => onDrag(null)}
    >
      <div className="row">
        {picked !== undefined && (
          <input type="checkbox" checked={picked} readOnly />
        )}
        <strong className="room-card-name">{room.name}</strong>
        <div className="spacer" />
        <span className="badge accent">
          {pick(strategy?.label) || room.strategy}
        </span>
        <button
          className={`ghost icon pin-btn${isPinned(room.id) ? " on" : ""}`}
          title={isPinned(room.id) ? t("pin.remove") : t("pin.add")}
          aria-label={isPinned(room.id) ? t("pin.remove") : t("pin.add")}
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            togglePin(room.id);
          }}
        >
          <Star size={15} />
        </button>
        {edit && (
          <button
            className="ghost icon room-card-edit"
            title={t("rooms.editTeam")}
            aria-label={t("rooms.editTeam")}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              navigate(`/rooms/${room.id}/team`);
            }}
          >
            <Pencil size={15} />
          </button>
        )}
      </div>
      {room.parent_room_id && (
        <div className="muted small-text row" style={{ gap: 4 }}>
          <CornerDownRight size={12} />
          {t("hierarchy.under", {
            room: rooms.find((r) => r.id === room.parent_room_id)?.name ?? "?",
          })}
        </div>
      )}
      <div className="muted small-text room-card-desc">{room.description}</div>
      <div className="row" style={{ marginTop: "auto" }}>
        <div className="avatars">
          {room.agents.map((a) => (
            <Avatar key={a.id} name={a.name} color={a.color} />
          ))}
        </div>
        <span className="muted small-text">
          {t("rooms.agents", { count: room.agents.length })}
        </span>
        {children > 0 && (
          <span className="badge">
            {t("hierarchy.children", { count: children })}
          </span>
        )}
      </div>
    </Link>
  );
}

/** The collapsed view: one small chip per room. */
function RoomChip({
  room,
  onDrag,
  picked,
  onPick,
  reorder,
  onDropOn,
}: {
  room: Room;
  onDrag: (id: string | null) => void;
  picked?: boolean;
  onPick?: () => void;
  reorder?: boolean;
  onDropOn?: () => void;
}) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const edit = room.my_level === "edit";
  return (
    <Link
      to={`/rooms/${room.id}`}
      className={`room-chip${picked ? " picked" : ""}`}
      draggable={(edit || reorder) && picked === undefined}
      onDragOver={(e) => reorder && e.preventDefault()}
      onDrop={() => onDropOn?.()}
      onClick={(e) => {
        if (picked === undefined) return;
        e.preventDefault();
        onPick?.();
      }}
      onDragStart={(e) => {
        e.dataTransfer.effectAllowed = "move";
        onDrag(room.id);
      }}
      onDragEnd={() => onDrag(null)}
      title={room.description || room.name}
    >
      {picked !== undefined ? (
        <input type="checkbox" checked={picked} readOnly />
      ) : (
        <Users size={13} className="muted" />
      )}
      <span className="room-chip-name">{room.name}</span>
      <span className="muted small-text">{room.agents.length}</span>
      {edit && (
        <button
          className="ghost icon"
          title={t("rooms.editTeam")}
          aria-label={t("rooms.editTeam")}
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            navigate(`/rooms/${room.id}/team`);
          }}
        >
          <Pencil size={12} />
        </button>
      )}
    </Link>
  );
}
