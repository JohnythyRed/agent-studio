import {
  Archive,
  CheckSquare,
  CalendarClock,
  CalendarDays,
  Check,
  ClipboardList,
  ListChecks,
  Loader2,
  Lock,
  MessageSquare,
  Play,
  Plus,
  Repeat,
  RotateCcw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type DragEvent,
} from "react";
import { GuideEmpty } from "../components/GuideEmpty";
import { Link, useSearchParams } from "react-router-dom";
import {
  Dropdown,
  Field,
  IdBadge,
  Markdown,
  Modal,
  Switch,
  useToast,
} from "../components/ui";
import {
  api,
  type BoardTask,
  type BulkAction,
  type DueChange,
  type Room,
  type TaskDetail,
  type TaskFilters,
  type TaskInput,
  type TaskPriority,
  type TaskStatus,
} from "../lib/api";
import { roomTemplates, TemplateTaskDialog } from "../components/RoomVariables";
import { BulkBar } from "./Trash";
import {
  ChecklistEditor,
  ChecklistView,
  DependencyPicker,
  RecurrenceEditor,
  recurrenceText,
  TaskRefs,
} from "../components/TaskExtras";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";

const COLUMNS: TaskStatus[] = ["backlog", "in_progress", "review", "done"];
const PRIORITIES: TaskPriority[] = ["urgent", "high", "normal", "low"];

/** One board over the whole app: tasks belong to rooms, you see those of rooms you can view. */
export default function TasksPage() {
  const { t } = useI18n();
  const toast = useToast();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [tasks, setTasks] = useState<BoardTask[]>([]);
  const [rooms, setRooms] = useState<Room[]>([]);
  const [roomsReady, setRoomsReady] = useState(false);
  const [editing, setEditing] = useState<BoardTask | "new" | null>(null);
  const [fromTemplate, setFromTemplate] = useState(false);
  // Selecting cards for a bulk action (move, archive, trash).
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const pick = (id: string) =>
    setPicked((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const runBulk = async (action: BulkAction, status?: TaskStatus) => {
    const ids = [...picked];
    if (
      action === "trash" &&
      !confirm(t("bulk.trashConfirm", { count: ids.length }))
    )
      return;
    try {
      const r = await api.bulk({ kind: "tasks", ids, action, status });
      if (r.failed.length) toast.error(r.failed.map((f) => f.error).join("; "));
      else toast.ok(t("bulk.done", { count: r.done.length }));
    } catch (e) {
      toast.error(e);
    }
    setPicked(new Set());
    load();
  };
  const [openId, setOpenId] = useState<string | null>(params.get("task"));
  // "?new=1" (e.g. from the command palette) opens the new-task dialog.
  useEffect(() => {
    if (params.get("new") !== "1" || !roomsReady) return; // the dialog picks its room from the list
    setEditing("new");
    const next = new URLSearchParams(params);
    next.delete("new");
    setParams(next, { replace: true });
  }, [params, setParams, roomsReady]);
  const [dragging, setDragging] = useState<string | null>(null);

  const filters: TaskFilters = useMemo(
    () => ({
      room_id: params.get("room") ?? "",
      created_by: params.get("by") ?? "",
      priority: params.get("priority") ?? "",
      label: params.get("label") ?? "",
      q: params.get("q") ?? "",
      include_done: params.get("done") !== "0",
    }),
    [params],
  );
  const setMulti = (
    key: string,
    flag: string,
    ids: string[],
    multi: boolean,
  ) => {
    const next = new URLSearchParams(params);
    if (ids.length) next.set(key, ids.join(","));
    else next.delete(key);
    if (multi) next.set(flag, "1");
    else next.delete(flag);
    setParams(next, { replace: true });
  };
  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const load = useCallback(
    () => api.tasks.list(filters).then(setTasks).catch(toast.error),
    [filters, toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    api.rooms
      .list()
      .then(setRooms)
      .catch(() => {})
      .finally(() => setRoomsReady(true));
  }, []);
  // While the team works, refresh the board.
  const working = tasks.some((x) => x.status === "in_progress");
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [working, load]);

  const usable = rooms.filter((r) => can("rooms", "use", r.id));
  // Authors seen on the board so far – kept when a filter hides their tasks, so they stay pickable.
  const [authorMap, setAuthorMap] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    setAuthorMap((prev) => {
      const next = new Map(prev);
      for (const x of tasks)
        if (x.created_by) next.set(x.created_by, x.created_by_name);
      return next.size === prev.size ? prev : next;
    });
  }, [tasks]);
  const authors = [...authorMap.entries()].sort((a, b) =>
    a[1].localeCompare(b[1]),
  );
  const labels = [...new Set(tasks.flatMap((x) => x.labels))].sort();

  const drop = async (e: DragEvent, status: TaskStatus) => {
    e.preventDefault();
    const id = dragging;
    setDragging(null);
    if (!id) return;
    const column = tasks.filter((x) => x.status === status && x.id !== id);
    // Dropped above the card under the pointer, or at the end of the column.
    const target = (e.target as HTMLElement).closest<HTMLElement>("[data-task]")
      ?.dataset.task;
    const index = target
      ? column.findIndex((x) => x.id === target)
      : column.length;
    const order = column.map((x) => x.id);
    order.splice(index < 0 ? order.length : index, 0, id);
    setTasks((all) =>
      all
        .map((x) => (x.id === id ? { ...x, status } : x))
        .map((x) =>
          order.includes(x.id) ? { ...x, position: order.indexOf(x.id) } : x,
        ),
    );
    try {
      await api.tasks.move(id, status, order);
    } catch (err) {
      toast.error(err);
    }
    load();
  };

  return (
    <div className="page wide-page">
      <div className="page-header">
        <div>
          <h1>{t("tasks.title")}</h1>
          <p className="subtitle">{t("tasks.subtitle")}</p>
        </div>
        {usable.length > 0 && (
          <div className="row" style={{ gap: 8 }}>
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
            {usable.some((r) => roomTemplates(r).length > 0) && (
              <button onClick={() => setFromTemplate(true)}>
                <ClipboardList size={15} /> {t("ttpl.fromTemplate")}
              </button>
            )}
            <button className="primary" onClick={() => setEditing("new")}>
              <Plus size={15} /> {t("tasks.new")}
            </button>
          </div>
        )}
      </div>

      <div className="card task-filters">
        <div className="search-input">
          <Search size={14} />
          <input
            placeholder={t("tasks.search")}
            defaultValue={filters.q}
            onKeyDown={(e) =>
              e.key === "Enter" &&
              setFilter("q", (e.target as HTMLInputElement).value)
            }
            onBlur={(e) =>
              e.target.value !== filters.q && setFilter("q", e.target.value)
            }
          />
        </div>
        <MultiFilter
          items={rooms.map((r) => ({ id: r.id, name: r.name }))}
          value={(filters.room_id ?? "").split(",").filter(Boolean)}
          multi={params.get("multi") === "1"}
          allLabel={t("activity.allRooms")}
          pickLabel={t("tasks.pickRooms")}
          selectedLabel={(count) => t("tasks.roomsSelected", { count })}
          onChange={(ids, multi) => setMulti("room", "multi", ids, multi)}
        />
        <MultiFilter
          items={authors.map(([id, name]) => ({ id, name }))}
          value={(filters.created_by ?? "").split(",").filter(Boolean)}
          multi={params.get("bymulti") === "1"}
          allLabel={t("tasks.anyAuthor")}
          pickLabel={t("tasks.pickAuthors")}
          selectedLabel={(count) => t("tasks.authorsSelected", { count })}
          onChange={(ids, multi) => setMulti("by", "bymulti", ids, multi)}
        />
        <select
          value={filters.priority}
          onChange={(e) => setFilter("priority", e.target.value)}
        >
          <option value="">{t("tasks.anyPriority")}</option>
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {t(`tasks.priority.${p}` as I18nKey)}
            </option>
          ))}
        </select>
        {labels.length > 0 && (
          <select
            value={filters.label}
            onChange={(e) => setFilter("label", e.target.value)}
          >
            <option value="">{t("tasks.anyLabel")}</option>
            {labels.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        )}
        <Switch
          checked={filters.include_done !== false}
          onChange={(v) => setFilter("done", v ? "" : "0")}
          label={t("tasks.showDone")}
        />
      </div>

      {selecting && (
        <BulkBar count={picked.size} onClear={() => setPicked(new Set())}>
          <select
            style={{ width: "auto" }}
            value=""
            onChange={(e) =>
              e.target.value && runBulk("move", e.target.value as TaskStatus)
            }
          >
            <option value="">{t("bulk.moveTo")}</option>
            {COLUMNS.map((c) => (
              <option key={c} value={c}>
                {t(`tasks.status.${c}` as I18nKey)}
              </option>
            ))}
          </select>
          <button onClick={() => runBulk("archive")}>
            <Archive size={14} /> {t("bulk.archive")}
          </button>
          <button className="danger" onClick={() => runBulk("trash")}>
            <Trash2 size={14} /> {t("bulk.trash")}
          </button>
        </BulkBar>
      )}

      {tasks.length === 0 && <GuideEmpty topic="tasks" />}
      <div className="board">
        {COLUMNS.filter(
          (c) => c !== "done" || filters.include_done !== false,
        ).map((status) => {
          const items = tasks
            .filter((x) => x.status === status)
            .sort((a, b) => a.position - b.position);
          return (
            <div
              key={status}
              className={`board-column col-${status}`}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => drop(e, status)}
            >
              <div className="board-column-head">
                <strong>{t(`tasks.status.${status}` as I18nKey)}</strong>
                <span className="badge">{items.length}</span>
              </div>
              {items.map((task) => (
                <TaskCard
                  key={task.id}
                  task={task}
                  picked={selecting ? picked.has(task.id) : undefined}
                  onOpen={() =>
                    selecting ? pick(task.id) : setOpenId(task.id)
                  }
                  onDragStart={() => setDragging(task.id)}
                />
              ))}
              {items.length === 0 && (
                <div className="muted small-text board-empty">
                  {t("tasks.emptyColumn")}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {editing && (
        <TaskDialog
          task={editing === "new" ? null : editing}
          canRemoveHistory={
            editing !== "new" &&
            "can_remove_due_history" in editing &&
            !!editing.can_remove_due_history
          }
          rooms={usable}
          defaultRoom={
            (filters.room_id ?? "")
              .split(",")
              .find((id) => usable.some((r) => r.id === id)) || usable[0]?.id
          }
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
      {fromTemplate && (
        <TemplateTaskDialog
          rooms={usable}
          defaultRoom={(filters.room_id ?? "").split(",")[0]}
          onClose={() => setFromTemplate(false)}
          onSaved={() => {
            setFromTemplate(false);
            load();
          }}
        />
      )}
      {openId && (
        <TaskPanel
          id={openId}
          onClose={() => setOpenId(null)}
          onEdit={(task) => {
            setOpenId(null);
            setEditing(task);
          }}
          onChange={load}
          onOpen={setOpenId}
        />
      )}
    </div>
  );
}

function TaskCard({
  task,
  picked,
  onOpen,
  onDragStart,
}: {
  task: BoardTask;
  /** Selection mode: whether this card is picked (undefined = not selecting). */
  picked?: boolean;
  onOpen: () => void;
  onDragStart: () => void;
}) {
  const { t } = useI18n();
  const late = overdue(task);
  return (
    <div
      className={`task-card${picked ? " picked" : ""}`}
      data-task={task.id}
      draggable={picked === undefined}
      onDragStart={onDragStart}
      onClick={onOpen}
    >
      <div className="task-card-title">
        {picked !== undefined && (
          <input
            type="checkbox"
            checked={picked}
            readOnly
            className="task-pick"
          />
        )}
        {task.status === "in_progress" && (
          <Loader2 size={13} className="spin" />
        )}{" "}
        {task.blocked && (
          <span title={t("deps.blocked")}>
            <Lock size={12} className="muted" />{" "}
          </span>
        )}
        {task.title}
      </div>
      <div className="task-card-meta">
        <span className="badge">{task.room_name}</span>
        {task.priority !== "normal" && (
          <span className={`badge prio-${task.priority}`}>
            {t(`tasks.priority.${task.priority}` as I18nKey)}
          </span>
        )}
        {task.labels.map((l) => (
          <span key={l} className="badge accent">
            {l}
          </span>
        ))}
        {task.checklist.length > 0 && (
          <span className="small-text muted" title={t("checklist.title")}>
            <ListChecks size={11} />{" "}
            {task.checklist.filter((i) => i.done).length}/
            {task.checklist.length}
          </span>
        )}
        {task.recurrence && (
          <span
            className="small-text muted"
            title={recurrenceText(t, task.recurrence)}
          >
            <Repeat size={11} />
          </span>
        )}
        {task.due_date && (
          <span className={`small-text ${late ? "error-text" : "muted"}`}>
            <CalendarDays size={11} />{" "}
            {new Date(task.due_date).toLocaleDateString()}
            {task.due_history.length > 0 && (
              <span
                title={t("tasks.postponedTimes", {
                  count: task.due_history.length,
                })}
              >
                {" "}
                ↻{task.due_history.length}
              </span>
            )}
          </span>
        )}
      </div>
    </div>
  );
}

function TaskDialog({
  task,
  rooms,
  defaultRoom,
  canRemoveHistory = false,
  onClose,
  onSaved,
}: {
  task: BoardTask | null;
  rooms: Room[];
  defaultRoom?: string;
  /** Administrators may remove earlier due dates while editing. */
  canRemoveHistory?: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<TaskInput>(
    task ?? {
      room_id: defaultRoom ?? "",
      title: "",
      description: "",
      status: "backlog",
      priority: "normal",
      labels: [],
      due_date: null,
      needs_review: true,
    },
  );
  const [labelText, setLabelText] = useState(draft.labels.join(", "));
  // New tasks: one room, every room you can use ("*"), or several (multi on – then "all" is not offered).
  const [multi, setMulti] = useState(false);
  const [many, setMany] = useState<string[]>(defaultRoom ? [defaultRoom] : []);
  const set = (p: Partial<TaskInput>) => setDraft((d) => ({ ...d, ...p }));
  const original = task?.due_history ?? [];
  const historyChanged =
    (draft.due_history ?? original).length !== original.length;
  const save = async () => {
    const { due_history, ...rest } = draft;
    const body: TaskInput = {
      ...rest,
      labels: labelText
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
      // Only administrators remove earlier due dates; otherwise the server keeps them as they are.
      ...(historyChanged ? { due_history } : {}),
    };
    try {
      if (task) await api.tasks.update(task.id, body);
      else if (multi)
        await api.tasks.createMany({ ...body, room_id: "", room_ids: many });
      else if (draft.room_id === "*")
        await api.tasks.createMany({ ...body, room_id: "", all_rooms: true });
      else await api.tasks.create(body);
      onSaved();
    } catch (e) {
      toast.error(e);
    }
  };
  const roomOk = task || multi ? !multi || many.length > 0 : !!draft.room_id;
  return (
    <Modal
      title={task ? t("tasks.edit") : t("tasks.new")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            disabled={!draft.title.trim() || !roomOk}
            onClick={save}
          >
            {t("common.save")}
          </button>
        </>
      }
    >
      <div className="stack">
        <Field label={t("tasks.field.title")}>
          <input
            autoFocus
            value={draft.title}
            onChange={(e) => set({ title: e.target.value })}
          />
        </Field>
        <Field
          label={t("tasks.field.description")}
          hint={t("tasks.field.descriptionHint")}
        >
          <textarea
            rows={6}
            value={draft.description}
            onChange={(e) => set({ description: e.target.value })}
          />
        </Field>
        <div className="grid-2">
          <div className="field">
            <span className="row" style={{ gap: 8 }}>
              {multi ? t("tasks.field.rooms") : t("tasks.field.room")}
              {!task && rooms.length > 1 && (
                <>
                  <span className="spacer" />
                  <Switch
                    checked={multi}
                    onChange={(v) => {
                      setMulti(v);
                      if (v && draft.room_id && draft.room_id !== "*")
                        setMany([draft.room_id]);
                      if (!v) set({ room_id: many[0] ?? rooms[0]?.id ?? "" });
                    }}
                    label={t("tasks.multiRoom")}
                  />
                </>
              )}
            </span>
            {multi ? (
              <Dropdown
                className="dropdown-wide"
                label={
                  many.length
                    ? t("tasks.roomsSelected", { count: many.length })
                    : t("tasks.pickRooms")
                }
              >
                <ItemChecks
                  items={rooms.map((r) => ({ id: r.id, name: r.name }))}
                  value={many}
                  onChange={setMany}
                />
              </Dropdown>
            ) : (
              <select
                value={draft.room_id}
                onChange={(e) => set({ room_id: e.target.value })}
              >
                {!draft.room_id && <option value="">—</option>}
                {!task && rooms.length > 1 && (
                  <option value="*">
                    {t("tasks.allRooms", { count: rooms.length })}
                  </option>
                )}
                {rooms.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            )}
            {(multi || draft.room_id === "*") && (
              <span className="field-hint">
                {multi
                  ? t("tasks.multiHint", { count: many.length })
                  : t("tasks.allHint", { count: rooms.length })}
              </span>
            )}
          </div>
          <Field label={t("tasks.field.priority")}>
            <select
              value={draft.priority}
              onChange={(e) =>
                set({ priority: e.target.value as TaskPriority })
              }
            >
              {PRIORITIES.map((p) => (
                <option key={p} value={p}>
                  {t(`tasks.priority.${p}` as I18nKey)}
                </option>
              ))}
            </select>
          </Field>
          <Field
            label={t("tasks.field.due")}
            hint={
              task?.due_date && draft.due_date !== task.due_date
                ? t("tasks.dueKept")
                : undefined
            }
          >
            <input
              type="date"
              value={draft.due_date ?? ""}
              onChange={(e) => set({ due_date: e.target.value || null })}
            />
          </Field>
          <Field label={t("tasks.field.labels")}>
            <input
              value={labelText}
              placeholder="obchod, web"
              onChange={(e) => setLabelText(e.target.value)}
            />
          </Field>
        </div>
        <ChecklistEditor
          items={draft.checklist ?? []}
          onChange={(checklist) => set({ checklist })}
        />
        <RecurrenceEditor
          value={draft.recurrence}
          onChange={(recurrence) => set({ recurrence })}
        />
        <DependencyPicker
          taskId={task?.id}
          value={draft.depends_on ?? []}
          onChange={(depends_on) => set({ depends_on })}
        />
        {task && original.length > 0 && (
          <div className="field">
            {t("tasks.dueHistory")}
            <DueHistory
              items={draft.due_history ?? original}
              onRemove={
                canRemoveHistory
                  ? (i) =>
                      set({
                        due_history: (draft.due_history ?? original).filter(
                          (_, j) => j !== i,
                        ),
                      })
                  : undefined
              }
            />
            {!canRemoveHistory && (
              <span className="field-hint">
                {t("tasks.dueHistoryAdminOnly")}
              </span>
            )}
          </div>
        )}
        <Switch
          checked={draft.needs_review}
          onChange={(v) => set({ needs_review: v })}
          label={t("tasks.field.needsReview")}
        />
      </div>
    </Modal>
  );
}

function TaskPanel({
  id,
  onClose,
  onEdit,
  onChange,
  onOpen,
}: {
  id: string;
  onClose: () => void;
  onEdit: (t: BoardTask) => void;
  onChange: () => void;
  /** Opens another task (a dependency). */
  onOpen: (id: string) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [feedback, setFeedback] = useState("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [postponing, setPostponing] = useState(false);
  const [newDue, setNewDue] = useState("");
  const [reason, setReason] = useState("");

  const load = useCallback(
    () => api.tasks.get(id).then(setTask).catch(toast.error),
    [id, toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (task?.status !== "in_progress") return;
    const timer = setInterval(load, 2500);
    return () => clearInterval(timer);
  }, [task?.status, load]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await load();
      onChange();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  if (!task) return null;
  return (
    <Modal wide title={task.title} onClose={onClose}>
      <div className="stack task-panel">
        <div className="row wrap">
          <span className={`badge status-${task.status}`}>
            {task.status === "in_progress" && (
              <Loader2 size={11} className="spin" />
            )}{" "}
            {t(`tasks.status.${task.status}` as I18nKey)}
          </span>
          <Link to={`/rooms/${task.room_id}`} className="badge">
            {task.room_name}
          </Link>
          <span className="badge">
            {t(`tasks.priority.${task.priority}` as I18nKey)}
          </span>
          <span className="muted small-text">
            {t("tasks.createdBy", { name: task.created_by_name || "—" })} ·{" "}
            {new Date(task.created_at).toLocaleString()}
          </span>
          <div className="spacer" />
          {task.can_change && (
            <>
              <button className="small" onClick={() => onEdit(task)}>
                {t("common.edit")}
              </button>
              <button
                className="small danger"
                onClick={() =>
                  confirm(t("trash.confirm", { name: task.title })) &&
                  act(async () => {
                    await api.tasks.remove(task.id);
                    onClose();
                  })
                }
              >
                <Trash2 size={13} />
              </button>
            </>
          )}
        </div>

        <IdBadge id={task.id} />
        {task.template && (
          <div className="muted small-text row" style={{ gap: 6 }}>
            <ClipboardList size={14} />{" "}
            {t("ttpl.createdFrom", { name: task.template.name })}
          </div>
        )}
        {(task.due_date || task.due_history.length > 0) && (
          <div className="due-box">
            <div className="row wrap" style={{ gap: 8 }}>
              <CalendarDays size={14} />
              <strong>{t("tasks.field.due")}:</strong>
              <span className={overdue(task) ? "error-text" : ""}>
                {task.due_date
                  ? new Date(task.due_date).toLocaleDateString()
                  : "—"}
              </span>
              {task.due_history.length > 0 && (
                <span className="badge">
                  {t("tasks.postponedTimes", {
                    count: task.due_history.length,
                  })}
                </span>
              )}
              <div className="spacer" />
              {task.can_change && task.due_date && !postponing && (
                <button className="small" onClick={() => setPostponing(true)}>
                  <CalendarClock size={13} /> {t("tasks.postpone")}
                </button>
              )}
            </div>
            {task.due_history.length > 0 && (
              <DueHistory items={task.due_history} />
            )}
            {postponing && (
              <div className="row wrap postpone-form">
                <input
                  type="date"
                  autoFocus
                  value={newDue}
                  min={task.due_date ?? undefined}
                  onChange={(e) => setNewDue(e.target.value)}
                  style={{ width: "auto" }}
                />
                <input
                  style={{ flex: 1, minWidth: 160 }}
                  value={reason}
                  placeholder={t("tasks.postponeReason")}
                  onChange={(e) => setReason(e.target.value)}
                />
                <button
                  className="primary small"
                  disabled={busy || !newDue || newDue === task.due_date}
                  onClick={() =>
                    act(async () => {
                      await api.tasks.postpone(task.id, newDue, reason);
                      setPostponing(false);
                      setNewDue("");
                      setReason("");
                    })
                  }
                >
                  {t("tasks.postponeSave")}
                </button>
                <button className="small" onClick={() => setPostponing(false)}>
                  {t("common.cancel")}
                </button>
              </div>
            )}
          </div>
        )}

        {task.description && <Markdown text={task.description} />}
        {/\{\{\s*\w+\s*\}\}/.test(task.title + task.description) && (
          <div className="field-hint">{t("vars.taskHint")}</div>
        )}

        {task.recurrence && (
          <div className="muted small-text row" style={{ gap: 6 }}>
            <Repeat size={14} /> {recurrenceText(t, task.recurrence)}
            {task.recurrence.next_id && (
              <button
                className="link-btn"
                onClick={() => onOpen(task.recurrence!.next_id!)}
              >
                {t("recur.openNext")}
              </button>
            )}
          </div>
        )}
        <ChecklistView
          items={task.checklist}
          canCheck={task.can_run}
          onCheck={(itemId, done) =>
            act(() => api.tasks.check(task.id, itemId, done))
          }
        />
        {task.blocked && task.status !== "done" && (
          <div className="notice row" style={{ gap: 6 }}>
            <Lock size={14} /> {t("deps.blockedHint")}
          </div>
        )}
        <TaskRefs
          title="deps.waitsFor"
          items={task.dependencies ?? []}
          onOpen={onOpen}
        />
        <TaskRefs title="deps.blocks" items={task.dependents} onOpen={onOpen} />

        {task.can_change && (
          <Field label={t("tasks.moveTo")}>
            <select
              value={task.status}
              disabled={task.status === "in_progress"}
              onChange={(e) =>
                act(() =>
                  api.tasks.move(task.id, e.target.value as TaskStatus, []),
                )
              }
            >
              {COLUMNS.map((c) => (
                <option key={c} value={c}>
                  {t(`tasks.status.${c}` as I18nKey)}
                </option>
              ))}
            </select>
          </Field>
        )}

        {task.can_run && task.status === "backlog" && (
          <button
            className="primary"
            disabled={busy || task.blocked}
            onClick={() => act(() => api.tasks.start(task.id))}
          >
            <Play size={14} /> {t("tasks.start")}
          </button>
        )}

        {task.result && (
          <div className="task-result">
            <div className="row">
              <strong>{t("tasks.result")}</strong>
              <div className="spacer" />
              {task.conversation_id && (
                <Link
                  className="small-text"
                  to={`/rooms/${task.room_id}/c/${task.conversation_id}`}
                >
                  <MessageSquare size={12} /> {t("tasks.openConversation")}
                </Link>
              )}
            </div>
            <Markdown text={task.result} />
          </div>
        )}

        {task.status === "review" && task.can_run && (
          <div className="card stack review-box">
            <strong>{t("tasks.reviewTitle")}</strong>
            <textarea
              rows={3}
              placeholder={t("tasks.feedbackPlaceholder")}
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
            />
            <div className="row wrap">
              <button
                className="primary"
                disabled={busy}
                onClick={() =>
                  act(() => api.tasks.review(task.id, true, feedback))
                }
              >
                <Check size={14} /> {t("tasks.approve")}
              </button>
              <button
                disabled={busy || !feedback.trim()}
                onClick={() =>
                  act(async () => {
                    await api.tasks.review(task.id, false, feedback);
                    setFeedback("");
                  })
                }
              >
                <RotateCcw size={14} /> {t("tasks.return")}
              </button>
            </div>
          </div>
        )}

        <div className="stack">
          <strong>{t("tasks.comments")}</strong>
          {task.comments.length === 0 && (
            <div className="muted small-text">{t("tasks.noComments")}</div>
          )}
          {task.comments.map((c) => (
            <div key={c.id} className={`task-comment kind-${c.kind}`}>
              <div className="muted small-text">
                {c.kind === "system" ? t("tasks.system") : c.author} ·{" "}
                {new Date(c.created_at).toLocaleString()}
              </div>
              <div>{c.text}</div>
            </div>
          ))}
          {task.can_run && (
            <div className="row">
              <input
                style={{ flex: 1 }}
                value={comment}
                placeholder={t("tasks.addComment")}
                onChange={(e) => setComment(e.target.value)}
                onKeyDown={(e) =>
                  e.key === "Enter" &&
                  comment.trim() &&
                  act(async () => {
                    await api.tasks.comment(task.id, comment);
                    setComment("");
                  })
                }
              />
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

const overdue = (task: BoardTask) =>
  !!task.due_date &&
  task.status !== "done" &&
  task.due_date < new Date().toISOString().slice(0, 10);

/** Earlier due dates, struck through, with who postponed and why. */
function DueHistory({
  items,
  onRemove,
}: {
  items: DueChange[];
  onRemove?: (index: number) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="due-history">
      {items.map((h, i) => (
        <div
          key={`${h.due_date}-${h.at}`}
          className="due-history-row small-text"
        >
          <s>{new Date(h.due_date).toLocaleDateString()}</s>
          <span className="muted">
            {i === 0 ? t("tasks.dueOriginal") : t("tasks.dueEarlier")} ·{" "}
            {t("tasks.postponedBy", {
              name: h.by_name || "—",
              at: new Date(h.at).toLocaleString(),
            })}
            {h.reason && ` · ${h.reason}`}
          </span>
          {onRemove && (
            <button
              type="button"
              className="ghost icon"
              title={t("tasks.dueRemove")}
              aria-label={t("tasks.dueRemove")}
              onClick={() => onRemove(i)}
            >
              <X size={13} />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

type Item = { id: string; name: string };

/** Checkbox list (the multi-select). */
function ItemChecks({
  items,
  value,
  onChange,
}: {
  items: Item[];
  value: string[];
  onChange: (ids: string[]) => void;
}) {
  return (
    <div className="room-checks">
      {items.map((r) => (
        <label key={r.id} className="check small-text">
          <input
            type="checkbox"
            checked={value.includes(r.id)}
            onChange={(e) =>
              onChange(
                e.target.checked
                  ? [...value, r.id]
                  : value.filter((x) => x !== r.id),
              )
            }
          />
          {r.name}
        </label>
      ))}
    </div>
  );
}

/** A board filter: one item or all – or, with "several" on, a set of items (no "all" then). */
function MultiFilter({
  items,
  value,
  multi,
  allLabel,
  pickLabel,
  selectedLabel,
  onChange,
}: {
  items: Item[];
  value: string[];
  multi: boolean;
  allLabel: string;
  pickLabel: string;
  selectedLabel: (count: number) => string;
  onChange: (ids: string[], multi: boolean) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="room-filter">
      {multi ? (
        <Dropdown
          label={value.length ? selectedLabel(value.length) : pickLabel}
        >
          <ItemChecks
            items={items}
            value={value}
            onChange={(ids) => onChange(ids, true)}
          />
        </Dropdown>
      ) : (
        <select
          value={value[0] ?? ""}
          onChange={(e) =>
            onChange(e.target.value ? [e.target.value] : [], false)
          }
        >
          <option value="">{allLabel}</option>
          {items.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      )}
      <Switch
        checked={multi}
        onChange={(v) => onChange(v ? value : value.slice(0, 1), v)}
        label={t("tasks.multi")}
      />
    </div>
  );
}
