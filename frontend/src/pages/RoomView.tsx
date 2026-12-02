import {
  Archive,
  ArrowRight,
  Brain,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  ExternalLink,
  FileText,
  Loader2,
  MessageCircleQuestion,
  MessageSquarePlus,
  MessagesSquare,
  Network,
  Paperclip,
  Pencil,
  RotateCcw,
  Send,
  Square,
  Trash2,
  TrendingDown,
  TrendingUp,
  Webhook,
  Wrench,
  X,
} from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { RunCosts } from "../components/Costs";
import RunActions from "../components/RunActions";
import {
  FilePreviewModal,
  RunFiles,
  fileIcon,
  formatSize,
} from "../components/FilePreview";
import { RoomTabs } from "../components/RoomTabs";
import RecordsDrawer from "../components/Records";
import SchedulesDrawer from "../components/Schedules";
import {
  Avatar,
  Markdown,
  StatusBadge,
  Switch,
  formatCost,
  formatTokens,
  useToast,
} from "../components/ui";
import {
  api,
  type AttachmentRef,
  type ChatMessage,
  type Conversation,
  type Room,
  type Run,
} from "../lib/api";
import { useData } from "../lib/data";
import { useUiPrefs } from "../lib/uiprefs";
import { useI18n, type I18nKey } from "../lib/i18n";
import {
  useRunTimeline,
  type Notice,
  type ReviewItem,
  type Span,
  type Timeline,
  type ToolItem,
} from "../lib/timeline";

type ConvData = { messages: ChatMessage[]; runs: Run[] };

/** Where a conversation opens (the designer's room view, or the simple chat at /chat). */
export const ConversationHref = createContext(
  (roomId: string, convId: string) => `/rooms/${roomId}/c/${convId}`,
);

export default function RoomView() {
  const { roomId, convId } = useParams();
  const navigate = useNavigate();
  const { t, pick } = useI18n();
  const { meta } = useData();
  const toast = useToast();
  const [room, setRoom] = useState<Room | null>(null);
  const { track } = useUiPrefs();
  // Recently opened: the room, then the conversation you look at.
  useEffect(() => {
    if (roomId && !convId) track("room", roomId);
  }, [roomId, convId, track]);
  useEffect(() => {
    if (convId) track("conversation", convId);
  }, [convId, track]);
  const [convOpen, setConvOpen] = useState(false);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [data, setData] = useState<ConvData | null>(null);
  // Drawers opened from the room's tab bar: ?panel=schedules | files | records
  const [params, setParams] = useSearchParams();
  const panel = params.get("panel");
  const closePanel = () => {
    const next = new URLSearchParams(params);
    next.delete("panel");
    setParams(next, { replace: true });
  };
  const showFiles = panel === "files";
  const showSchedules = panel === "schedules";
  const showRecords = panel === "records";
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [pending, setPending] = useState<AttachmentRef[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const addFiles = async (files: File[]) => {
    if (!files.length || !roomId) return;
    setUploading(true);
    try {
      const stored = await api.rooms.upload(roomId, files);
      setPending((p) => [...p, ...stored]);
    } catch (e) {
      toast.error(e);
    } finally {
      setUploading(false);
    }
  };
  const scrollRef = useRef<HTMLDivElement>(null);

  const loadConversations = useCallback(async () => {
    if (!roomId) return [];
    const list = await api.rooms.conversations(roomId);
    setConversations(list);
    return list;
  }, [roomId]);

  const loadConversation = useCallback(async () => {
    if (!convId) return setData(null);
    const res = await api.conversations.get(convId);
    setData({ messages: res.messages, runs: res.runs });
  }, [convId]);

  useEffect(() => {
    if (!roomId) return;
    api.rooms
      .get(roomId)
      .then(setRoom)
      .catch(() => navigate("/rooms"));
    loadConversations().then((list) => {
      if (!convId && list.length)
        navigate(`/rooms/${roomId}/c/${list[0].id}`, { replace: true });
    });
  }, [roomId, convId, loadConversations, navigate]);

  useEffect(() => {
    loadConversation().catch(toast.error);
  }, [loadConversation, toast.error]);

  const [parent, setParent] = useState<Room | null>(null);
  useEffect(() => {
    const parentId = room?.parent_room_id;
    if (!parentId) return setParent(null);
    api.rooms
      .get(parentId)
      .then(setParent)
      .catch(() => setParent(null));
  }, [room?.parent_room_id]);

  const activeRun = data?.runs.find(
    (r) => r.status === "running" && r.active !== false,
  );

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [data?.runs.length]);

  const newConversation = async () => {
    if (!roomId) return;
    const conv = await api.rooms.createConversation(roomId);
    await loadConversations();
    navigate(`/rooms/${roomId}/c/${conv.id}`);
  };

  const send = async () => {
    const body = text.trim();
    if (!body || !roomId || sending) return;
    setSending(true);
    try {
      let id = convId;
      if (!id) {
        const conv = await api.rooms.createConversation(roomId);
        id = conv.id;
      }
      const attachments = pending;
      const { run_id } = await api.conversations.send(id, body, attachments);
      setText("");
      setPending([]);
      if (id !== convId) {
        // A new conversation: navigating loads it from the server, which already has the message and run.
        // (Navigating before sending let that load race the optimistic update below and wipe it.)
        navigate(`/rooms/${roomId}/c/${id}`, { replace: true });
        loadConversations();
        return;
      }
      const now = new Date().toISOString();
      setData((d) => ({
        messages: [
          ...(d?.messages ?? []),
          {
            id: `tmp-${run_id}`,
            run_id,
            role: "user",
            content: body,
            agent_id: null,
            attachments,
            created_at: now,
          },
        ],
        runs: [
          ...(d?.runs ?? []),
          {
            id: run_id,
            conversation_id: id!,
            room_id: roomId,
            status: "running",
            input_tokens: 0,
            output_tokens: 0,
            cost_usd: 0,
            error: null,
            files: [],
            started_at: now,
            finished_at: null,
            active: true,
          },
        ],
      }));
      loadConversations();
    } catch (e) {
      toast.error(e);
    } finally {
      setSending(false);
    }
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const onRunFinished = useCallback(() => {
    loadConversation();
    loadConversations();
  }, [loadConversation, loadConversations]);

  if (!room) return null;
  const canUse = room.my_level === "use" || room.my_level === "edit";
  const canEdit = room.my_level === "edit";
  const strategy = meta?.strategies.find((s) => s.id === room.strategy);
  const people = room.agents;

  return (
    <div className="room-layout">
      <aside className={`conv-panel${convOpen ? " open" : ""}`}>
        <div className="conv-panel-header">
          <button
            className="primary"
            onClick={newConversation}
            disabled={!canUse}
          >
            <MessageSquarePlus size={16} /> {t("room.newConversation")}
          </button>
          <span className="muted small-text">{t("room.conversations")}</span>
        </div>
        <div className="conv-list">
          {conversations.length === 0 && (
            <div className="muted small-text" style={{ padding: 8 }}>
              {t("room.noConversations")}
            </div>
          )}
          {conversations.map((c) => (
            <div key={c.id} className="conv-item">
              <button
                className={`list-item${c.id === convId ? " active" : ""}`}
                onClick={() => {
                  setConvOpen(false);
                  navigate(`/rooms/${roomId}/c/${c.id}`);
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div className="title" style={{ fontWeight: 500 }}>
                    {c.title || "…"}
                  </div>
                  <div className="meta">
                    {new Date(c.updated_at).toLocaleString()}
                  </div>
                </div>
              </button>
              {c.id === convId && (
                <>
                  <button
                    className="ghost icon"
                    title={t("room.renameConversation")}
                    onClick={async () => {
                      const title = prompt(
                        t("room.renameConversation"),
                        c.title,
                      );
                      if (title === null) return;
                      await api.conversations.rename(c.id, title);
                      loadConversations();
                    }}
                  >
                    <Pencil size={14} />
                  </button>
                  <button
                    className="ghost icon"
                    title={t("bulk.archive")}
                    onClick={async () => {
                      try {
                        await api.bulk({
                          kind: "conversations",
                          ids: [c.id],
                          action: "archive",
                        });
                        await loadConversations();
                        navigate(`/rooms/${roomId}`);
                        toast.ok(t("trash.archivedOk"));
                      } catch (e) {
                        toast.error(e);
                      }
                    }}
                  >
                    <Archive size={14} />
                  </button>
                  <button
                    className="ghost icon"
                    title={t("room.deleteConversation")}
                    onClick={async () => {
                      if (
                        !confirm(t("trash.confirm", { name: c.title || "…" }))
                      )
                        return;
                      try {
                        await api.conversations.remove(c.id);
                        await loadConversations();
                        navigate(`/rooms/${roomId}`);
                      } catch (e) {
                        toast.error(e);
                      }
                    }}
                  >
                    <Trash2 size={14} />
                  </button>
                </>
              )}
            </div>
          ))}
        </div>
      </aside>

      <section className="chat">
        <header className="chat-header">
          <button
            className="mobile-only"
            onClick={() => setConvOpen((v) => !v)}
          >
            <MessagesSquare size={15} /> {t("room.conversations")} (
            {conversations.length})
          </button>
          <div className="chat-header-tabs">
            <RoomTabs
              room={room}
              parent={parent}
              actions={
                <>
                  <span className="badge accent">
                    {pick(strategy?.label) || room.strategy}
                  </span>
                  <button
                    className="ghost"
                    onClick={() => navigate(`/rooms/${room.id}/team`)}
                    title={t("team.title")}
                  >
                    <div className="avatars">
                      {people.map((a) => (
                        <Avatar
                          key={a.id}
                          name={a.name}
                          color={a.color}
                          size={24}
                        />
                      ))}
                    </div>
                  </button>
                  {canEdit && (
                    <Switch
                      checked={room.approvals_enabled}
                      label={t("room.approvals")}
                      onChange={async (v) => {
                        try {
                          setRoom(
                            await api.rooms.update(room.id, {
                              ...room,
                              approvals_enabled: v,
                            }),
                          );
                        } catch (e) {
                          toast.error(e);
                        }
                      }}
                    />
                  )}
                </>
              }
            />
          </div>
        </header>

        <div className="chat-scroll" ref={scrollRef}>
          <div className="chat-inner">
            {(!data || data.runs.length === 0) && (
              <div className="empty">{t("room.emptyChat")}</div>
            )}
            {data?.runs.map((run) => (
              <RunBlock
                key={run.id}
                run={run}
                userMessage={data.messages.find(
                  (m) => m.run_id === run.id && m.role === "user",
                )}
                answer={data.messages.find(
                  (m) => m.run_id === run.id && m.role === "assistant",
                )}
                onFinished={onRunFinished}
                scrollRef={scrollRef}
              />
            ))}
          </div>
        </div>

        {!canUse ? (
          <div className="notice" style={{ margin: 16 }}>
            {t("room.viewOnly")}
          </div>
        ) : (
          <div
            className={`composer${dragging ? " dragging" : ""}`}
            onDragOver={(e) => {
              if (e.dataTransfer.types.includes("Files")) {
                e.preventDefault();
                setDragging(true);
              }
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              addFiles(Array.from(e.dataTransfer.files));
            }}
          >
            <div className="composer-inner">
              {(pending.length > 0 || uploading) && (
                <div className="row wrap">
                  {pending.map((a) => (
                    <span key={a.path} className="attachment-chip">
                      {a.mime.startsWith("image/") ? (
                        <img
                          src={api.rooms.fileUrl(roomId!, a.path, true)}
                          alt=""
                        />
                      ) : (
                        <FileText size={14} />
                      )}
                      {a.name}
                      <button
                        className="ghost icon"
                        onClick={() =>
                          setPending((p) => p.filter((x) => x.path !== a.path))
                        }
                      >
                        <X size={12} />
                      </button>
                    </span>
                  ))}
                  {uploading && <Loader2 size={16} className="spin" />}
                </div>
              )}
              <textarea
                value={text}
                placeholder={t("room.placeholder")}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onKey}
                onPaste={(e) => {
                  const files = Array.from(e.clipboardData.files);
                  if (files.length) {
                    e.preventDefault();
                    addFiles(files);
                  }
                }}
                disabled={!!activeRun}
              />
              <div className="row">
                <button
                  className="ghost icon"
                  title={t("room.attach")}
                  onClick={() => fileInput.current?.click()}
                  disabled={!!activeRun || uploading}
                >
                  <Paperclip size={17} />
                </button>
                <input
                  ref={fileInput}
                  type="file"
                  multiple
                  hidden
                  onChange={(e) => {
                    addFiles(Array.from(e.target.files ?? []));
                    e.target.value = "";
                  }}
                />
                {activeRun ? (
                  <>
                    <Loader2 size={16} className="spin" />
                    <span className="muted">{t("room.running")}</span>
                    <div className="spacer" />
                    <button
                      className="danger"
                      onClick={() => api.runs.cancel(activeRun.id)}
                    >
                      <Square size={14} /> {t("room.stop")}
                    </button>
                  </>
                ) : (
                  <>
                    <div className="spacer" />
                    <button
                      className="primary"
                      onClick={send}
                      disabled={!text.trim() || sending}
                    >
                      <Send size={15} /> {t("room.send")}
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        )}
      </section>

      {showSchedules && (
        <SchedulesDrawer roomId={room.id} onClose={closePanel} />
      )}
      {showFiles && <FilesDrawer roomId={room.id} onClose={closePanel} />}
      {showRecords && <RecordsDrawer roomId={room.id} onClose={closePanel} />}
    </div>
  );
}

export function noticeText(n: Notice, t: ReturnType<typeof useI18n>["t"]) {
  if (n.kind !== "limit_warning" || n.used === undefined || !n.limit)
    return n.text;
  const fmt = (v: number) =>
    n.metric === "cost" ? formatCost(v) : formatTokens(v);
  return t(
    n.scope === "month"
      ? "costs.warnMonth"
      : n.scope === "user"
        ? "costs.warnUser"
        : "costs.warnRun",
    {
      pct: Math.round((n.used / n.limit) * 100),
      used: fmt(n.used),
      limit: fmt(n.limit),
      metric: t(
        n.metric === "cost" ? "costs.metric.cost" : "costs.metric.tokens",
      ),
    },
  );
}

function last<T>(arr: T[]): T | undefined {
  return arr[arr.length - 1];
}

function RunBlock({
  run,
  userMessage,
  answer,
  onFinished,
  scrollRef,
}: {
  run: Run;
  userMessage?: ChatMessage;
  answer?: ChatMessage;
  onFinished: () => void;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { t } = useI18n();
  const { agents } = useData();
  const live = run.status === "running" && run.active !== false;
  const [open, setOpen] = useState(live);
  const tl = useRunTimeline(run.id, live, open || live, onFinished);
  const [approvalsOverride, setApprovalsOverride] = useState<boolean | null>(
    null,
  );
  const [showCosts, setShowCosts] = useState(false);

  // Keep the newest output in view while streaming (unless the user scrolled up).
  useEffect(() => {
    const el = scrollRef.current;
    if (!live || !el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 160)
      el.scrollTop = el.scrollHeight;
  });

  const status = live ? tl.status : run.status;
  const cost = live ? tl.cost : run.cost_usd;
  const tokens = live ? tl.tokens : run.input_tokens + run.output_tokens;
  const error = live ? tl.error : run.error;
  const files = (live ? tl.files : run.files) ?? [];
  const author = answer?.agent_id
    ? agents.find((a) => a.id === answer.agent_id)
    : undefined;

  return (
    <>
      {run.trigger && (
        <div className="run-trigger">
          {run.trigger.kind === "subroom" ? (
            <Network size={12} />
          ) : run.trigger.kind === "webhook" ? (
            <Webhook size={12} />
          ) : (
            <CalendarClock size={12} />
          )}
          {t(`trigger.${run.trigger.kind}`, { name: run.trigger.name })}
        </div>
      )}
      {userMessage && (
        <div className="bubble-user">
          {userMessage.attachments?.length > 0 && (
            <div className="bubble-attachments">
              {userMessage.attachments.map((a) =>
                a.mime.startsWith("image/") ? (
                  <a
                    key={a.path}
                    href={api.rooms.fileUrl(run.room_id, a.path, true)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <img
                      src={api.rooms.fileUrl(run.room_id, a.path, true)}
                      alt={a.name}
                    />
                  </a>
                ) : (
                  <a
                    key={a.path}
                    className="attachment-chip"
                    href={api.rooms.fileUrl(run.room_id, a.path)}
                  >
                    <FileText size={14} /> {a.name}
                  </a>
                ),
              )}
            </div>
          )}
          {userMessage.content}
        </div>
      )}
      <div className="run-meta">
        <StatusBadge status={status} />
        <button
          className="ghost small"
          onClick={() => setShowCosts((v) => !v)}
          title={t("costs.breakdown")}
        >
          {t("run.cost")}: {formatCost(cost)}
        </button>
        <span>
          {t("run.tokens")}: {formatTokens(tokens)}
        </span>
        {tl.reviews.length > 0 && (
          <span
            className={`badge ${last(tl.reviews)!.accepted ? "ok" : "warn"}`}
          >
            {t("review.summary", { n: tl.reviews.length })}
          </span>
        )}
        <button className="ghost small" onClick={() => setOpen((o) => !o)}>
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          {open ? t("room.hideActivity") : t("room.showActivity")}
        </button>
        {live && (
          <Switch
            checked={approvalsOverride ?? tl.approvalsEnabled}
            label={t("room.liveApprovals")}
            onChange={async (v) => {
              await api.runs.setApprovals(run.id, v);
              setApprovalsOverride(v);
            }}
          />
        )}
      </div>
      {open && <Activity tl={tl} runId={run.id} />}
      {tl.notices.map((n, i) =>
        open || n.kind === "limit_warning" ? (
          <div
            key={i}
            className={`notice${n.level === "error" ? " error" : ""}`}
          >
            {noticeText(n, t)}
          </div>
        ) : null,
      )}
      {showCosts && <RunCosts runId={run.id} />}
      {error && status !== "completed" && (
        <div className="notice error">{error}</div>
      )}
      {answer && (
        <div className="answer">
          {author && (
            <div className="answer-head">
              <Avatar name={author.name} color={author.color} size={22} />
              {author.name}
            </div>
          )}
          <Markdown
            text={
              run.output != null
                ? "```json\n" + answer.content + "\n```"
                : answer.content
            }
          />
          <RunFiles roomId={run.room_id} files={files} />
          {status !== "running" && <RunActions run={run} />}
        </div>
      )}
      {!answer && status !== "running" && status !== "cancelled" && (
        <RunActions run={run} />
      )}
      {!answer && <RunFiles roomId={run.room_id} files={files} />}
    </>
  );
}

export function Activity({ tl, runId }: { tl: Timeline; runId: string }) {
  const roots = tl.order.filter((id) => !tl.spans[id].parent);
  if (roots.length === 0) {
    return (
      <div className="activity">
        <Loader2 size={16} className="spin" />
      </div>
    );
  }
  return (
    <div className="activity">
      {roots.map((id) => (
        <SpanCard key={id} span={tl.spans[id]} tl={tl} runId={runId} root />
      ))}
    </div>
  );
}

export function SpanCard({
  span,
  tl,
  runId,
  root,
}: {
  span: Span;
  tl: Timeline;
  runId: string;
  root?: boolean;
}) {
  const { t } = useI18n();
  const children = tl.order
    .map((id) => tl.spans[id])
    .filter((s) => s.parent === span.span);
  // Show each delegated agent right under the delegate call that started it.
  const assigned = new Map<string, Span>();
  const free = [...children];
  for (const item of span.items) {
    if (item.kind === "tool" && item.tool === "delegate") {
      const idx = free.findIndex((c) => c.agent_name === item.args.agent);
      if (idx >= 0) assigned.set(item.call_id, free.splice(idx, 1)[0]);
    }
  }

  return (
    <div className="span-card">
      <div className="span-head">
        <Avatar name={span.agent_name} color={span.color} size={22} />
        <span className="name">{span.agent_name}</span>
        {span.label && (
          <span className="badge">
            {/^review \d+$/.test(span.label)
              ? t("review.round", { n: span.label.split(" ")[1] })
              : span.label}
          </span>
        )}
        <span className="muted small-text">{span.model}</span>
        {span.extra.map((tag) => {
          const [role, ...model] = tag.split(":");
          return (
            <span
              key={tag}
              className={`badge ${role === "strong" ? "warn" : ""}`}
              title={t(`costs.role.${role}` as I18nKey)}
            >
              {role === "strong" ? (
                <TrendingUp size={11} />
              ) : (
                <TrendingDown size={11} />
              )}{" "}
              {model.join(":")}
            </span>
          );
        })}
        <div className="spacer" />
        <span className="muted small-text">
          {formatTokens(span.tokens)} · {formatCost(span.cost)}
        </span>
        {!span.done && <Loader2 size={14} className="spin" />}
      </div>
      <div className="span-body">
        {!root && span.task && (
          <details className="tool-item">
            <summary>
              <ArrowRight size={13} />{" "}
              <span className="muted">{span.task.slice(0, 140)}</span>
            </summary>
            <pre>{span.task}</pre>
          </details>
        )}
        {span.items.map((item, i) => {
          switch (item.kind) {
            case "text":
              return item.text ? (
                <Markdown key={i} text={item.text} streaming={item.streaming} />
              ) : null;
            case "thinking":
              return (
                <details key={i}>
                  <summary
                    className="muted small-text"
                    style={{ cursor: "pointer" }}
                  >
                    <Brain size={12} /> {t("room.thinking")}
                  </summary>
                  <div className="thinking">{item.text}</div>
                </details>
              );
            case "review":
              return <ReviewCard key={i} item={item} />;
            case "switch":
              return (
                <div key={i} className="notice row" style={{ gap: 6 }}>
                  <TrendingUp size={14} />
                  <span>
                    {t("routing.switched", { model: item.model })}{" "}
                    <span className="muted">
                      (
                      {item.code === "tool_errors"
                        ? t("routing.reason.tool_errors", { n: item.value })
                        : item.code === "steps"
                          ? t("routing.reason.steps", {
                              pct: Math.round(item.value * 100),
                            })
                          : item.code === "review"
                            ? t("routing.reason.review")
                            : item.reason}
                      )
                    </span>
                  </span>
                </div>
              );
            case "notice":
              return (
                <div
                  key={i}
                  className={`notice${item.level === "error" ? " error" : ""}`}
                >
                  {item.text}
                </div>
              );
            case "tool": {
              const child = assigned.get(item.call_id);
              if (item.tool === "delegate" && child) {
                return (
                  <div key={i} className="span-children">
                    <ToolView item={item} runId={runId} compact />
                    <SpanCard span={child} tl={tl} runId={runId} />
                  </div>
                );
              }
              return <ToolView key={i} item={item} runId={runId} />;
            }
          }
        })}
        {free.length > 0 && (
          <div className="span-children">
            {free.map((c) => (
              <SpanCard key={c.span} span={c} tl={tl} runId={runId} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ReviewCard({ item }: { item: ReviewItem }) {
  const { t } = useI18n();
  const state = item.accepted ? "ok" : item.passed ? "accent" : "warn";
  return (
    <div className={`review-card ${state}`}>
      <div className="row">
        {item.accepted ? <CheckCircle2 size={16} /> : <RotateCcw size={16} />}
        <strong>
          {item.accepted
            ? t("review.accepted")
            : item.final
              ? t("review.gaveUp")
              : item.passed
                ? t("review.belowMin", { min: item.min_rounds })
                : t("review.rejected")}
        </strong>
        <div className="spacer" />
        {item.score !== null && (
          <span className="badge">
            {t("review.score", { score: item.score })}
          </span>
        )}
        <span className="muted small-text">
          {t("review.roundOf", { n: item.round, max: item.max_rounds })}
        </span>
      </div>
      {item.feedback && <Markdown text={item.feedback} />}
    </div>
  );
}

export function ToolView({
  item,
  runId,
  compact,
}: {
  item: ToolItem;
  runId: string;
  compact?: boolean;
}) {
  const { t, pick } = useI18n();
  const { meta } = useData();
  const toast = useToast();
  const href = useContext(ConversationHref);
  const info = meta?.tools.find((x) => x.name === item.tool);
  const pending = item.approval?.state === "pending";
  const decide = async (approved: boolean) => {
    try {
      await api.runs.decide(runId, item.approval!.id, approved);
    } catch (e) {
      toast.error(e);
    }
  };

  if (item.question) return <QuestionView item={item} runId={runId} />;
  const subrun = item.subrun && (
    <Link
      className="subrun-link"
      to={href(item.subrun.room_id, item.subrun.conversation_id)}
    >
      <Network size={14} />{" "}
      {t("hierarchy.subrun", { room: item.subrun.room_name })}
      <div className="spacer" />
      {item.subrun.status ? (
        <>
          <StatusBadge status={item.subrun.status} />
          <span className="muted small-text">
            {formatCost(item.subrun.cost ?? 0)}
          </span>
        </>
      ) : (
        <Loader2 size={13} className="spin" />
      )}
      <ExternalLink size={13} />
    </Link>
  );

  if (compact) {
    return (
      <div className="muted small-text row">
        <ArrowRight size={13} /> {t("room.delegatedTo")}{" "}
        <strong>{String(item.args.agent)}</strong>
      </div>
    );
  }

  return (
    <>
      <details className="tool-item" open={pending}>
        <summary>
          <Wrench size={13} />
          <strong>{info ? pick(info.label) : item.tool}</strong>
          <code
            className="muted"
            style={{
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {JSON.stringify(item.args).slice(0, 90)}
          </code>
          <div className="spacer" />
          {item.approval?.state === "approved" && (
            <span className="badge ok">{t("room.approved")}</span>
          )}
          {item.approval?.state === "auto" && (
            <span className="badge ok" title={t("approvals.rulesHint")}>
              {t("approvals.auto")}
            </span>
          )}
          {item.approval?.state === "declined" && (
            <span className="badge danger">{t("room.declined")}</span>
          )}
          {item.result === undefined ? (
            !pending && <Loader2 size={13} className="spin" />
          ) : item.is_error ? (
            <X size={14} className="error-text" />
          ) : null}
        </summary>
        <pre>{JSON.stringify(item.args, null, 2)}</pre>
        {item.result !== undefined && (
          <pre className={item.is_error ? "error-text" : undefined}>
            {item.result}
          </pre>
        )}
        {pending && (
          <div className="approval">
            {t("room.approvalNeeded")}
            <div className="spacer" />
            <button className="small" onClick={() => decide(false)}>
              {t("room.decline")}
            </button>
            <button className="small primary" onClick={() => decide(true)}>
              {t("room.approve")}
            </button>
          </div>
        )}
      </details>
      {subrun}
    </>
  );
}

export function QuestionView({ item, runId }: { item: ToolItem; runId: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const [text, setText] = useState("");
  const q = item.question!;
  const open = q.answer === undefined && item.result === undefined;
  const send = async (answer: string) => {
    if (!answer.trim()) return;
    try {
      await api.runs.answer(runId, q.id, answer);
    } catch (e) {
      toast.error(e);
    }
  };
  return (
    <div className={`question${open ? " open" : ""}`}>
      <div className="row">
        <MessageCircleQuestion size={16} />
        <strong>{q.text}</strong>
      </div>
      {open ? (
        <>
          {q.options.length > 0 && (
            <div className="row wrap">
              {q.options.map((o) => (
                <button key={o} className="small" onClick={() => send(o)}>
                  {o}
                </button>
              ))}
            </div>
          )}
          <div className="row">
            <input
              value={text}
              autoFocus
              placeholder={t("room.answerPlaceholder")}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && send(text)}
            />
            <button
              className="primary small"
              onClick={() => send(text)}
              disabled={!text.trim()}
            >
              <Send size={14} /> {t("room.answer")}
            </button>
          </div>
        </>
      ) : (
        <div className="muted small-text">
          {t("room.yourAnswer")}: <strong>{q.answer ?? "—"}</strong>
        </div>
      )}
    </div>
  );
}

function FilesDrawer({
  roomId,
  onClose,
}: {
  roomId: string;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [files, setFiles] = useState<
    { path: string; size: number; modified: number }[] | null
  >(null);
  const [preview, setPreview] = useState<string | null>(null);
  useEffect(() => {
    api.rooms
      .files(roomId)
      .then(setFiles)
      .catch(() => setFiles([]));
  }, [roomId]);
  return (
    <div className="drawer">
      <div className="modal-header">
        <h2>{t("room.files")}</h2>
        <button className="ghost icon" onClick={onClose}>
          <X size={18} />
        </button>
      </div>
      <div className="modal-body">
        {files?.length === 0 && (
          <div className="muted">{t("room.noFiles")}</div>
        )}
        <div className="list">
          {files?.map((f) => (
            <div key={f.path} className="row" style={{ gap: 2 }}>
              <button
                className="list-item"
                onClick={() => setPreview(f.path)}
                title={t("files.preview")}
              >
                {fileIcon(f.path, 15)}
                <div style={{ minWidth: 0 }}>
                  <div className="title">{f.path}</div>
                  <div className="meta">
                    {formatSize(f.size)} ·{" "}
                    {new Date(f.modified * 1000).toLocaleString()}
                  </div>
                </div>
              </button>
              <a
                className="btn ghost icon"
                href={api.rooms.fileUrl(roomId, f.path)}
                title={t("files.download")}
              >
                <Download size={15} />
              </a>
            </div>
          ))}
        </div>
      </div>
      {preview && (
        <FilePreviewModal
          roomId={roomId}
          path={preview}
          onClose={() => setPreview(null)}
        />
      )}
    </div>
  );
}
