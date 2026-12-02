import {
  Bell,
  Check,
  CheckCheck,
  Mail,
  MessageSquare,
  Monitor,
  Send,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { GuideEmpty } from "../components/GuideEmpty";
import { Link } from "react-router-dom";
import { useToast } from "../components/ui";
import {
  api,
  type InboxItem,
  type NotifyChannel,
  type NotifyPrefsInfo,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { inboxChanged } from "../lib/inbox";

const CHANNELS: { id: NotifyChannel; icon: React.ReactNode }[] = [
  { id: "inapp", icon: <Monitor size={14} /> },
  { id: "chat", icon: <MessageSquare size={14} /> },
  { id: "email", icon: <Mail size={14} /> },
];

/** Your notifications and how you want to get them. */
export default function NotificationsPage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<"inbox" | "prefs">("inbox");
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="row">
            <Bell size={22} /> {t("inbox.title")}
          </h1>
          <p className="subtitle">{t("inbox.subtitle")}</p>
        </div>
      </div>
      <div className="tabs">
        <button
          className={tab === "inbox" ? "active" : ""}
          onClick={() => setTab("inbox")}
        >
          {t("inbox.tabInbox")}
        </button>
        <button
          className={tab === "prefs" ? "active" : ""}
          onClick={() => setTab("prefs")}
        >
          {t("inbox.tabPrefs")}
        </button>
      </div>
      {tab === "inbox" ? <Inbox /> : <Prefs />}
    </div>
  );
}

function Inbox() {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<InboxItem[]>([]);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [more, setMore] = useState(false);
  const load = useCallback(
    (before?: string) =>
      api.notifications
        .list({ unread: unreadOnly, before, limit: 50 })
        .then((r) => {
          setItems((old) => (before ? [...old, ...r.items] : r.items));
          setMore(r.items.length === 50);
        })
        .catch(toast.error),
    [unreadOnly, toast.error],
  );
  useEffect(() => {
    load();
  }, [load]);
  const mark = async (ids: string[] | "all", read = true) => {
    await api.notifications.read(
      ids === "all" ? { all: true, read } : { ids, read },
    );
    setItems((old) =>
      old.map((n) =>
        ids === "all" || ids.includes(n.id) ? { ...n, read } : n,
      ),
    );
    inboxChanged();
  };
  return (
    <div className="stack">
      <div className="row wrap">
        <label className="check">
          <input
            type="checkbox"
            checked={unreadOnly}
            onChange={(e) => setUnreadOnly(e.target.checked)}
          />
          {t("inbox.unreadOnly")}
        </label>
        <div className="spacer" />
        <button
          onClick={() => mark("all")}
          disabled={!items.some((n) => !n.read)}
        >
          <CheckCheck size={15} /> {t("inbox.markAll")}
        </button>
      </div>
      {items.length === 0 && (
        <GuideEmpty topic="notifications">
          <div className="card muted">{t("inbox.empty")}</div>
        </GuideEmpty>
      )}
      <div className="inbox-list">
        {items.map((n) => (
          <div
            key={n.id}
            className={`inbox-item card${n.read ? "" : " unread"}`}
          >
            <div className="inbox-main">
              <div className="row" style={{ gap: 8 }}>
                {!n.read && <span className="inbox-dot" />}
                {n.link ? (
                  <Link to={n.link} onClick={() => !n.read && mark([n.id])}>
                    <strong>{n.title}</strong>
                  </Link>
                ) : (
                  <strong>{n.title}</strong>
                )}
              </div>
              {n.body && <div className="small-text inbox-body">{n.body}</div>}
              <div className="muted small-text">
                {new Date(n.created_at).toLocaleString()}
              </div>
            </div>
            <div className="row" style={{ gap: 4 }}>
              <button
                className="icon-btn"
                title={n.read ? t("inbox.markUnread") : t("inbox.markRead")}
                onClick={() => mark([n.id], !n.read)}
              >
                <Check size={14} />
              </button>
              <button
                className="icon-btn"
                title={t("common.delete")}
                onClick={async () => {
                  await api.notifications.remove(n.id);
                  setItems((old) => old.filter((x) => x.id !== n.id));
                  inboxChanged();
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
          </div>
        ))}
      </div>
      {more && (
        <div>
          <button onClick={() => load(items[items.length - 1]?.created_at)}>
            {t("inbox.more")}
          </button>
        </div>
      )}
    </div>
  );
}

function Prefs() {
  const { t, pick } = useI18n();
  const toast = useToast();
  const [info, setInfo] = useState<NotifyPrefsInfo | null>(null);
  const [email, setEmail] = useState("");
  useEffect(() => {
    api.notifications
      .prefs()
      .then((p) => {
        setInfo(p);
        setEmail(p.email);
      })
      .catch(toast.error);
  }, [toast.error]);
  if (!info) return null;
  const toggle = async (kind: string, channel: NotifyChannel, on: boolean) => {
    const current = info.prefs[kind] ?? [];
    const next = on
      ? [...current, channel]
      : current.filter((c) => c !== channel);
    try {
      setInfo(await api.notifications.setPrefs({ prefs: { [kind]: next } }));
    } catch (e) {
      toast.error(e);
    }
  };
  const available: Record<NotifyChannel, boolean> = {
    inapp: true,
    chat: info.chat_accounts.length > 0,
    email: info.email_available && !!info.email,
  };
  return (
    <div className="stack">
      <div className="card stack">
        <h2>{t("inbox.where")}</h2>
        <div className="grid-2">
          <div className="field">
            <span className="row" style={{ gap: 6 }}>
              <Mail size={15} /> {t("inbox.email")}
            </span>
            <div className="row">
              <input
                type="email"
                value={email}
                placeholder="jmeno@firma.cz"
                onChange={(e) => setEmail(e.target.value)}
                style={{ flex: 1 }}
              />
              <button
                disabled={email === info.email}
                onClick={async () => {
                  try {
                    setInfo(await api.notifications.setPrefs({ email }));
                    toast.ok(t("common.saved"));
                  } catch (e) {
                    toast.error(e);
                  }
                }}
              >
                {t("common.save")}
              </button>
            </div>
            <span className="field-hint">
              {info.email_available
                ? t("inbox.emailHint")
                : t("inbox.emailMissing")}
            </span>
          </div>
          <div className="field">
            <span className="row" style={{ gap: 6 }}>
              <MessageSquare size={15} /> {t("inbox.chat")}
            </span>
            <div>
              {info.chat_accounts.length > 0 ? (
                info.chat_accounts.map((k) => (
                  <span key={k} className="badge" style={{ marginRight: 6 }}>
                    {k}
                  </span>
                ))
              ) : (
                <span className="muted small-text">{t("inbox.chatNone")}</span>
              )}
            </div>
            <span className="field-hint">
              {t("inbox.chatHint")}{" "}
              <Link to="/account">{t("inbox.chatLink")}</Link>
            </span>
          </div>
        </div>
      </div>

      <div className="card stack">
        <div className="row">
          <h2 style={{ margin: 0 }}>{t("inbox.what")}</h2>
          <div className="spacer" />
          <button
            onClick={async () => {
              try {
                const r = await api.notifications.test();
                toast.ok(
                  t("inbox.testSent", {
                    channels: r.channels
                      .map((c) => t(`inbox.channel.${c}` as I18nKey))
                      .join(", "),
                  }),
                );
                inboxChanged();
              } catch (e) {
                toast.error(e);
              }
            }}
          >
            <Send size={15} /> {t("inbox.test")}
          </button>
        </div>
        <p className="field-hint">{t("inbox.whatHint")}</p>
        <div className="table-wrap">
          <table className="prefs-table">
            <thead>
              <tr>
                <th />
                {CHANNELS.map((c) => (
                  <th key={c.id}>
                    <span
                      className="row"
                      style={{ gap: 4, justifyContent: "center" }}
                    >
                      {c.icon} {t(`inbox.channel.${c.id}` as I18nKey)}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {info.kinds.map((k) => (
                <tr key={k.id}>
                  <td>
                    <strong>{pick(k.label)}</strong>
                    <div className="muted small-text">
                      {pick(k.description)}
                    </div>
                  </td>
                  {CHANNELS.map((c) => {
                    const on = (info.prefs[k.id] ?? []).includes(c.id);
                    return (
                      <td key={c.id} style={{ textAlign: "center" }}>
                        <input
                          type="checkbox"
                          checked={on}
                          disabled={!on && !available[c.id]}
                          title={
                            !available[c.id]
                              ? t(`inbox.unavailable.${c.id}` as I18nKey)
                              : ""
                          }
                          onChange={(e) => toggle(k.id, c.id, e.target.checked)}
                        />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
