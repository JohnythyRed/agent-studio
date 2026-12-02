// The simple chat for people who only use agents (/chat): rooms they may use on the left, the conversation on the
// right. The "Developer" switch (a personal UI preference) shows every step of a run; otherwise only the answers,
// with agents' approvals and questions inline.
import {
  ArrowLeft,
  Building2,
  Code2,
  FileText,
  Loader2,
  LogOut,
  MessageCircleQuestion,
  MessageSquarePlus,
  Menu,
  Paperclip,
  Send,
  Square,
  Wrench,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { RunCosts } from "../components/Costs";
import { RunFiles } from "../components/FilePreview";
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
  type AccountInfo,
  type AttachmentRef,
  type BuildingInfo,
  type ChatMessage,
  type Conversation,
  type Room,
  type Run,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useData } from "../lib/data";
import { useI18n, type Lang } from "../lib/i18n";
import { useRunTimeline, type Timeline, type ToolItem } from "../lib/timeline";
import { useUiPrefs } from "../lib/uiprefs";
import {
  Activity,
  ConversationHref,
  QuestionView,
  noticeText,
} from "./RoomView";

type ConvData = { messages: ChatMessage[]; runs: Run[] };

const chatHref = (roomId: string, convId: string) =>
  `/chat/${roomId}/${convId}`;

export default function ChatPage({
  changeLang,
  account,
  building,
}: {
  changeLang: (l: Lang) => void;
  account: AccountInfo | null;
  building: BuildingInfo | null;
}) {
  // /chat/<room>/<conversation> (one route, so switching conversations keeps the page mounted)
  const [roomId, convId] = (useParams()["*"] ?? "").split("/").filter(Boolean);
  const navigate = useNavigate();
  const { t, lang } = useI18n();
  const { user } = useAuth();
  const { prefs, update, track } = useUiPrefs();
  const toast = useToast();
  const developer = prefs.chat_developer;
  const [rooms, setRooms] = useState<Room[] | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [data, setData] = useState<ConvData | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  // Rooms you may chat with (not archived).
  useEffect(() => {
    api.rooms
      .list()
      .then((list) =>
        setRooms(
          list.filter(
            (r) =>
              (r.my_level === "use" || r.my_level === "edit") &&
              !r.archived_at,
          ),
        ),
      )
      .catch((e) => {
        toast.error(e);
        setRooms([]);
      });
  }, [toast]);

  const room = rooms?.find((r) => r.id === roomId) ?? null;

  // No room picked: the last one you used, else the first.
  useEffect(() => {
    if (!rooms || !rooms.length) return;
    if (roomId && rooms.some((r) => r.id === roomId)) return;
    const recent = prefs.recent.find(
      (r) => r.kind === "room" && rooms.some((x) => x.id === r.id),
    );
    navigate(`/chat/${recent?.id ?? rooms[0].id}`, { replace: true });
  }, [rooms, roomId, prefs.recent, navigate]);

  useEffect(() => {
    if (room) track("room", room.id);
  }, [room, track]);

  const loadConversations = useCallback(async () => {
    if (!roomId) return [];
    const list = await api.rooms.conversations(roomId);
    setConversations(list);
    return list;
  }, [roomId]);

  useEffect(() => {
    if (!room) return;
    loadConversations().catch(toast.error);
  }, [room, loadConversations, toast.error]);

  const loadConversation = useCallback(async () => {
    if (!convId) return setData(null);
    const res = await api.conversations.get(convId);
    setData({ messages: res.messages, runs: res.runs });
  }, [convId]);

  useEffect(() => {
    loadConversation().catch(() => {
      setData(null);
      if (roomId) navigate(`/chat/${roomId}`, { replace: true });
    });
  }, [loadConversation, navigate, roomId]);

  const onRunFinished = useCallback(() => {
    loadConversation().catch(() => {});
    loadConversations().catch(() => {});
  }, [loadConversation, loadConversations]);

  const open = (path: string) => {
    setMenuOpen(false);
    navigate(path);
  };

  return (
    <div className={`chat-app${menuOpen ? " menu-open" : ""}`}>
      <header className="chat-app-bar">
        <button
          className="ghost icon mobile-only"
          aria-label={t("room.conversations")}
          onClick={() => setMenuOpen((o) => !o)}
        >
          <Menu size={20} />
        </button>
        <img src="/favicon.svg" alt="" className="chat-app-logo" />
        <strong className="truncate desktop-only">{t("chat.title")}</strong>
        <BuildingPicker account={account} building={building} />
        <div className="spacer" />
        <span
          className="chat-dev-toggle"
          title={t("chat.developerHint")}
        >
          <Switch
            checked={developer}
            label={
              <>
                <Code2 size={14} />{" "}
                <span className="desktop-only">{t("chat.developer")}</span>
              </>
            }
            onChange={(v) => update({ chat_developer: v })}
          />
        </span>
        {!user.chat_only && (
          <Link
            className="btn ghost small"
            to="/rooms"
            title={t("chat.backToDesigner")}
          >
            <ArrowLeft size={14} />{" "}
            <span className="desktop-only">{t("chat.backToDesigner")}</span>
          </Link>
        )}
        <select
          className="chat-lang"
          value={lang}
          onChange={(e) => changeLang(e.target.value as Lang)}
          aria-label="language"
        >
          <option value="cs">CS</option>
          <option value="en">EN</option>
        </select>
        <span className="muted small-text desktop-only truncate">
          {user.display_name || user.username}
        </span>
        <button
          className="ghost icon"
          title={t("nav.logout")}
          aria-label={t("nav.logout")}
          onClick={async () => {
            await api.auth.logout();
            window.location.href = "/";
          }}
        >
          <LogOut size={16} />
        </button>
      </header>

      <div className="chat-app-body">
        <div className="chat-app-backdrop" onClick={() => setMenuOpen(false)} />
        <aside className="chat-rooms">
          {rooms === null && <Loader2 size={16} className="spin" />}
          {rooms?.length === 0 && (
            <div className="muted small-text" style={{ padding: 12 }}>
              {t("chat.noRooms")}
            </div>
          )}
          {/* Only the room you work in; another one is picked here. */}
          {rooms && rooms.length > 0 && (
            <label className="chat-room-pick">
              <span className="chat-rooms-label muted small-text">
                {t("chat.room")}
              </span>
              {rooms.length > 1 ? (
                <select
                  value={roomId ?? ""}
                  onChange={(e) => open(`/chat/${e.target.value}`)}
                >
                  {rooms.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
              ) : (
                <strong>{rooms[0].name}</strong>
              )}
            </label>
          )}
          {room && (
            <div className="chat-convs">
              <button
                className="ghost small"
                onClick={() => open(`/chat/${room.id}`)}
              >
                <MessageSquarePlus size={14} /> {t("room.newConversation")}
              </button>
              <div className="chat-rooms-label muted small-text">
                {t("room.conversations")}
              </div>
              {conversations.length === 0 && (
                <div className="muted small-text" style={{ padding: "0 8px" }}>
                  {t("room.noConversations")}
                </div>
              )}
              {conversations.map((c) => (
                <button
                  key={c.id}
                  className={`list-item small${c.id === convId ? " active" : ""}`}
                  onClick={() => open(chatHref(room.id, c.id))}
                >
                  <div style={{ minWidth: 0 }}>
                    <div className="title">{c.title || "…"}</div>
                    <div className="meta">
                      {new Date(c.updated_at).toLocaleString()}
                    </div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </aside>

        <section className="chat">
          {room ? (
            <ConversationHref.Provider value={chatHref}>
              <ChatConversation
                key={room.id}
                room={room}
                convId={convId}
                data={data}
                setData={setData}
                developer={developer}
                onRunFinished={onRunFinished}
                onNewConversation={(id) => {
                  navigate(chatHref(room.id, id), { replace: true });
                  loadConversations().catch(() => {});
                }}
                reloadConversations={() => loadConversations().catch(() => {})}
              />
            </ConversationHref.Provider>
          ) : (
            <div className="empty" style={{ margin: "auto" }}>
              {rooms?.length === 0 ? t("chat.noRooms") : ""}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

/** The organisation (building) you are in, and a jump to your others – each opens its own chat. */
function BuildingPicker({
  account,
  building,
}: {
  account: AccountInfo | null;
  building: BuildingInfo | null;
}) {
  const { t } = useI18n();
  if (!building) return null;
  const list = (account?.buildings ?? []).filter(
    (b) => b.status === "active" || b.slug === building.slug,
  );
  if (list.length <= 1)
    return (
      <span className="chat-building muted small-text truncate">
        <Building2 size={14} /> {building.name}
      </span>
    );
  return (
    <label className="chat-building" title={t("buildings.current")}>
      <Building2 size={14} />
      <select
        value={building.slug}
        aria-label={t("buildings.current")}
        onChange={(e) => {
          window.location.href = `/b/${e.target.value}/chat`;
        }}
      >
        {list.map((b) => (
          <option key={b.id} value={b.slug}>
            {b.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function ChatConversation({
  room,
  convId,
  data,
  setData,
  developer,
  onRunFinished,
  onNewConversation,
  reloadConversations,
}: {
  room: Room;
  convId?: string;
  data: ConvData | null;
  setData: React.Dispatch<React.SetStateAction<ConvData | null>>;
  developer: boolean;
  onRunFinished: () => void;
  onNewConversation: (id: string) => void;
  reloadConversations: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [pending, setPending] = useState<AttachmentRef[]>([]);
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const activeRun = data?.runs.find(
    (r) => r.status === "running" && r.active !== false,
  );

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [data?.runs.length, convId]);

  const addFiles = async (files: File[]) => {
    if (!files.length) return;
    setUploading(true);
    try {
      const stored = await api.rooms.upload(room.id, files);
      setPending((p) => [...p, ...stored]);
    } catch (e) {
      toast.error(e);
    } finally {
      setUploading(false);
    }
  };

  const send = async () => {
    const body = text.trim();
    if (!body || sending) return;
    setSending(true);
    try {
      let id = convId;
      if (!id) id = (await api.rooms.createConversation(room.id)).id;
      const attachments = pending;
      const { run_id } = await api.conversations.send(id, body, attachments);
      setText("");
      setPending([]);
      if (id !== convId) {
        onNewConversation(id); // loads the conversation with the message and the run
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
            room_id: room.id,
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
      reloadConversations();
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

  const runs = convId ? (data?.runs ?? []) : [];
  return (
    <>
      <header className="chat-header">
        <div style={{ minWidth: 0 }}>
          <h1>{room.name}</h1>
          {room.description && (
            <div className="muted small-text truncate">{room.description}</div>
          )}
        </div>
        <div className="spacer" />
        <div className="avatars desktop-only">
          {room.agents.map((a) => (
            <span key={a.id} title={a.name}>
              <Avatar name={a.name} color={a.color} size={24} />
            </span>
          ))}
        </div>
      </header>

      <div className="chat-scroll" ref={scrollRef}>
        <div className="chat-inner">
          {runs.length === 0 && (
            <div className="empty">{t("chat.empty")}</div>
          )}
          {runs.map((run) => (
            <ChatRun
              key={run.id}
              run={run}
              room={room}
              developer={developer}
              userMessage={data?.messages.find(
                (m) => m.run_id === run.id && m.role === "user",
              )}
              answer={data?.messages.find(
                (m) => m.run_id === run.id && m.role === "assistant",
              )}
              onFinished={onRunFinished}
              scrollRef={scrollRef}
            />
          ))}
        </div>
      </div>

      <div className="composer">
        <div className="composer-inner">
          {(pending.length > 0 || uploading) && (
            <div className="row wrap">
              {pending.map((a) => (
                <span key={a.path} className="attachment-chip">
                  <FileText size={14} />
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
            placeholder={t("chat.placeholder")}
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
    </>
  );
}

/** Seconds as "12 s" / "3 min 4 s". */
function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

/** Re-renders every second while `on` (the elapsed time of a live run). */
function useTicker(on: boolean) {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!on) return;
    const timer = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [on]);
}

/** Tool calls of a run waiting for you: approvals and agents' questions. */
function waitingItems(tl: Timeline): ToolItem[] {
  const out: ToolItem[] = [];
  for (const id of tl.order) {
    for (const item of tl.spans[id].items) {
      if (item.kind !== "tool") continue;
      if (item.approval?.state === "pending") out.push(item);
      else if (
        item.question &&
        item.question.answer === undefined &&
        item.result === undefined
      )
        out.push(item);
    }
  }
  return out;
}

function ChatRun({
  run,
  room,
  developer,
  userMessage,
  answer,
  onFinished,
  scrollRef,
}: {
  run: Run;
  room: Room;
  developer: boolean;
  userMessage?: ChatMessage;
  answer?: ChatMessage;
  onFinished: () => void;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { t } = useI18n();
  const live = run.status === "running" && run.active !== false;
  // Finished runs load their steps only for the developer view.
  const tl = useRunTimeline(run.id, live, live || developer, onFinished);
  const [showCosts, setShowCosts] = useState(false);
  useTicker(live && developer);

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
  const end = run.finished_at ? new Date(run.finished_at).getTime() : Date.now();
  const seconds = (end - new Date(run.started_at).getTime()) / 1000;
  const author = answer?.agent_id
    ? room.agents.find((a) => a.id === answer.agent_id)
    : undefined;
  const waiting = waitingItems(tl);
  // Who is working right now (the newest unfinished step).
  const working = [...tl.order]
    .reverse()
    .map((id) => tl.spans[id])
    .find((s) => !s.done);

  return (
    <>
      {userMessage && (
        <div className="bubble-user">
          {userMessage.attachments?.length > 0 && (
            <div className="bubble-attachments">
              {userMessage.attachments.map((a) => (
                <a
                  key={a.path}
                  className="attachment-chip"
                  href={api.rooms.fileUrl(run.room_id, a.path)}
                >
                  <FileText size={14} /> {a.name}
                </a>
              ))}
            </div>
          )}
          {userMessage.content}
        </div>
      )}

      {developer && (
        <>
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
            <span>
              {t("chat.time")}: {formatDuration(seconds)}
            </span>
          </div>
          {(live || tl.order.length > 0) && (
            <Activity tl={tl} runId={run.id} />
          )}
          {showCosts && <RunCosts runId={run.id} />}
        </>
      )}

      {!developer && live && (
        <div className="chat-progress muted small-text">
          <Loader2 size={14} className="spin" />
          {working
            ? t("chat.working", { agent: working.agent_name })
            : t("room.running")}
        </div>
      )}
      {!developer &&
        waiting.map((item) =>
          item.question ? (
            <QuestionView key={item.call_id} item={item} runId={run.id} />
          ) : (
            <ApprovalCard
              key={item.call_id}
              item={item}
              runId={run.id}
              agent={
                tl.order
                  .map((id) => tl.spans[id])
                  .find((s) => s.items.includes(item))?.agent_name ?? ""
              }
            />
          ),
        )}

      {tl.notices.map((n, i) =>
        developer || n.kind === "limit_warning" ? (
          <div
            key={i}
            className={`notice${n.level === "error" ? " error" : ""}`}
          >
            {noticeText(n, t)}
          </div>
        ) : null,
      )}
      {error && status !== "completed" && (
        <div className="notice error">
          {developer ? error : t("chat.failed")}
        </div>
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
        </div>
      )}
      {!answer && <RunFiles roomId={run.room_id} files={files} />}
    </>
  );
}

/** An agent wants to use a tool that needs your OK (shown in both modes). */
function ApprovalCard({
  item,
  runId,
  agent,
}: {
  item: ToolItem;
  runId: string;
  agent: string;
}) {
  const { t, pick } = useI18n();
  const { meta } = useData();
  const toast = useToast();
  const info = meta?.tools.find((x) => x.name === item.tool);
  const decide = async (approved: boolean) => {
    try {
      await api.runs.decide(runId, item.approval!.id, approved);
    } catch (e) {
      toast.error(e);
    }
  };
  return (
    <div className="question open">
      <div className="row">
        <Wrench size={16} />
        <strong>
          {t("chat.approvalAsk", {
            agent: agent || "?",
            tool: info ? pick(info.label) : item.tool,
          })}
        </strong>
      </div>
      <details>
        <summary className="muted small-text" style={{ cursor: "pointer" }}>
          <MessageCircleQuestion size={12} /> {t("chat.approvalDetails")}
        </summary>
        <pre>{JSON.stringify(item.args, null, 2)}</pre>
      </details>
      <div className="row">
        <div className="spacer" />
        <button className="small" onClick={() => decide(false)}>
          {t("room.decline")}
        </button>
        <button className="small primary" onClick={() => decide(true)}>
          {t("room.approve")}
        </button>
      </div>
    </div>
  );
}
