import { Copy, Pencil, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Field, IdBadge, Modal, NullableNumber, Switch, useToast } from "../components/ui";
import { api, type ApiTokenRow, type RoleRow, type UserInput, type UserRow } from "../lib/api";
import { useAuth } from "../lib/auth";
import { DEFAULT_EXPIRY, ExpiryPicker, TokenList, expiryIso, type Expiry } from "../components/ApiTokens";
import { useI18n } from "../lib/i18n";
import { SortSelect } from "../components/SortSelect";
import { sortItems, useUiPrefs } from "../lib/uiprefs";

export default function UsersPage() {
  const { t } = useI18n();
  const { user: me, can } = useAuth();
  const toast = useToast();
  const [users, setUsers] = useState<UserRow[] | null>(null);
  const { sortOf } = useUiPrefs();
  const [roles, setRoles] = useState<RoleRow[]>([]);
  const [editing, setEditing] = useState<UserRow | "new" | null>(null);

  const load = useCallback(() => {
    api.users.list().then(setUsers).catch(toast.error);
    api.roles.list().then(setRoles).catch(() => {});
  }, [toast.error]);
  useEffect(load, [load]);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>{t("users.title")}</h1>
          <p className="subtitle">{t("users.subtitle")}</p>
        </div>
        {can("users", "edit") && (
          <button className="primary" onClick={() => setEditing("new")}>
            <Plus size={16} /> {t("users.new")}
          </button>
        )}
      </div>
      <div className="row" style={{ marginBottom: 10 }}>
        <SortSelect list="users" modes={["az", "za", "newest", "oldest", "updated"]} fallback="az" />
      </div>
      <div className="card">
        <table>
          <thead>
            <tr>
              <th>{t("users.username")}</th>
              <th>{t("auth.displayName")}</th>
              <th>{t("users.role")}</th>
              <th>{t("users.status")}</th>
              <th>{t("users.lastLogin")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {sortItems(users ?? [], sortOf("users", "az"), {
              id: (u) => u.id,
              name: (u) => u.display_name || u.username,
              created: (u) => u.created_at,
              updated: (u) => u.last_login_at ?? "",
            }).map((u) => (
              <tr key={u.id}>
                <td>
                  <strong>{u.username}</strong> {u.id === me.id && <span className="badge">{t("users.you")}</span>}
                </td>
                <td>{u.display_name}</td>
                <td>
                  <span className={`badge${u.role.is_admin ? " accent" : ""}`}>{u.role.name}</span>
                </td>
                <td>
                  {!u.active ? (
                    <span className="badge danger">{t("users.inactive")}</span>
                  ) : u.must_change_password ? (
                    <span className="badge warn">{t("users.pendingPassword")}</span>
                  ) : (
                    <span className="badge ok">{t("users.active")}</span>
                  )}
                </td>
                <td className="muted small-text">{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "—"}</td>
                <td style={{ textAlign: "right" }}>
                  {(can("users", "edit", u.id) || can("user_tokens", "edit", u.id)) && (
                    <button className="ghost icon" onClick={() => setEditing(u)} title={t("common.edit")}>
                      <Pencil size={14} />
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && (
        <UserEditor
          user={editing === "new" ? null : editing}
          roles={roles}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
    </div>
  );
}

function UserEditor({
  user,
  roles,
  onClose,
  onSaved,
}: {
  user: UserRow | null;
  roles: RoleRow[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const { user: me, can } = useAuth();
  const toast = useToast();
  // Holders of "API keys for other users" without the users right see the account read-only.
  const editable = !user || can("users", "edit", user.id);
  const canIssue = !!user && (me.is_admin || user.id === me.id || can("user_tokens", "edit", user.id));
  const [newToken, setNewToken] = useState<{ name: string; expires: Expiry } | null>(null);
  const [created, setCreated] = useState<string | null>(null);
  const [draft, setDraft] = useState<UserInput>(() =>
    user
      ? {
          username: user.username,
          display_name: user.display_name,
          role_id: user.role.id,
          active: user.active,
          language: user.language,
          limits: user.limits ?? {},
          password: null,
        }
      : { username: "", display_name: "", role_id: roles.find((r) => !r.is_admin)?.id ?? "", active: true, language: "cs", limits: {}, password: "" },
  );
  const [tokens, setTokens] = useState<ApiTokenRow[]>([]);
  const set = (p: Partial<UserInput>) => setDraft((d) => ({ ...d, ...p }));
  const self = user?.id === me.id;

  useEffect(() => {
    if (user) api.users.tokens(user.id).then(setTokens).catch(() => {});
  }, [user]);

  const save = async () => {
    try {
      const body = { ...draft, password: draft.password || null };
      if (user) await api.users.update(user.id, body);
      else await api.users.create(body);
      onSaved();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <Modal
      wide
      title={user ? user.username : t("users.new")}
      onClose={onClose}
      footer={
        <>
          {user && !self && editable && (
            <button
              className="danger"
              style={{ marginRight: "auto" }}
              onClick={async () => {
                if (!confirm(t("users.deleteConfirm", { name: user.username }))) return;
                try {
                  await api.users.remove(user.id);
                  onSaved();
                } catch (e) {
                  toast.error(e);
                }
              }}
            >
              <Trash2 size={15} /> {t("common.delete")}
            </button>
          )}
          <button onClick={onClose}>{editable ? t("common.cancel") : t("common.close")}</button>
          {editable && (
            <button className="primary" onClick={save} disabled={!draft.username || !draft.role_id || (!user && !draft.password)}>
              {user ? t("common.save") : t("common.create")}
            </button>
          )}
        </>
      }
    >
      <div className="stack">
        {user && <IdBadge id={user.id} />}
        <fieldset className="plain-fieldset stack" disabled={!editable}>
        <div className="grid-2">
          <Field label={t("users.username")} hint={t("users.usernameHint")}>
            <input autoFocus value={draft.username} onChange={(e) => set({ username: e.target.value })} />
          </Field>
          <Field label={t("auth.displayName")}>
            <input value={draft.display_name} onChange={(e) => set({ display_name: e.target.value })} />
          </Field>
        </div>
        <div className="grid-2">
          <Field label={t("users.role")} hint={self ? t("users.ownRole") : undefined}>
            <select value={draft.role_id} disabled={self && !me.is_admin} onChange={(e) => set({ role_id: e.target.value })}>
              {roles.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label={user ? t("users.resetPassword") : t("users.tempPassword")} hint={t("users.tempPasswordHint")}>
            <input type="text" autoComplete="off" value={draft.password ?? ""} onChange={(e) => set({ password: e.target.value })} />
          </Field>
        </div>
        <div>
          <h3>{t("users.limits")}</h3>
          <div className="grid-2">
            <Field label={t("users.monthlyCost")} hint={t("users.limitsHint")}>
              <NullableNumber
                min={0}
                step={1}
                placeholder={t("users.fromRole")}
                value={draft.limits.monthly_cost_usd}
                onChange={(v) => set({ limits: { ...draft.limits, monthly_cost_usd: v } })}
              />
            </Field>
            <Field label={t("users.monthlyTokens")}>
              <NullableNumber
                min={0}
                step={10000}
                placeholder={t("users.fromRole")}
                value={draft.limits.monthly_tokens}
                onChange={(v) => set({ limits: { ...draft.limits, monthly_tokens: v } })}
              />
            </Field>
          </div>
        </div>
        {!self && <Switch checked={draft.active} onChange={(v) => set({ active: v })} label={t("users.activeSwitch")} />}
        </fieldset>
        {user && (
          <div className="stack" style={{ gap: 8 }}>
            <div className="row">
              <h3 style={{ margin: 0 }}>{t("account.tokens")}</h3>
              <div className="spacer" />
              {canIssue && !newToken && (
                <button className="small" onClick={() => setNewToken({ name: "", expires: DEFAULT_EXPIRY })}>
                  <Plus size={13} /> {t("users.newTokenFor")}
                </button>
              )}
            </div>
            {canIssue && !self && <p className="field-hint" style={{ margin: 0 }}>{t("users.tokenForHint")}</p>}
            {newToken && (
              <div className="row wrap" style={{ gap: 8 }}>
                <input
                  autoFocus
                  style={{ flex: 1, minWidth: 160 }}
                  value={newToken.name}
                  placeholder={t("account.tokenNamePlaceholder")}
                  onChange={(e) => setNewToken({ ...newToken, name: e.target.value })}
                />
                <ExpiryPicker value={newToken.expires} onChange={(expires) => setNewToken({ ...newToken, expires })} />
                <button
                  className="primary small"
                  disabled={!newToken.name.trim()}
                  onClick={async () => {
                    try {
                      const res = await api.users.createToken(
                        user.id,
                        newToken.name.trim(),
                        expiryIso(newToken.expires),
                      );
                      setCreated(res.token);
                      setNewToken(null);
                      setTokens(await api.users.tokens(user.id));
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  {t("common.create")}
                </button>
                <button className="small" onClick={() => setNewToken(null)}>
                  {t("common.cancel")}
                </button>
              </div>
            )}
            {created && (
              <div className="notice stack" style={{ gap: 6 }}>
                <strong>{t("users.tokenOnceFor", { name: user.username })}</strong>
                <div className="row">
                  <input readOnly value={created} onFocus={(e) => e.target.select()} style={{ fontFamily: "monospace" }} />
                  <button
                    onClick={() => {
                      navigator.clipboard?.writeText(created);
                      toast.ok(t("schedules.copied"));
                    }}
                  >
                    <Copy size={14} />
                  </button>
                </div>
              </div>
            )}
            <TokenList
              tokens={tokens}
              ownerId={user.id}
              onExpire={async (tk) => {
                if (!confirm(t("tokens.expireConfirm", { name: tk.name }))) return;
                try {
                  await api.users.expireToken(user.id, tk.id);
                  setTokens(await api.users.tokens(user.id));
                } catch (e) {
                  toast.error(e);
                }
              }}
              onDelete={async (tk) => {
                if (!confirm(t("account.revokeConfirm", { name: tk.name }))) return;
                try {
                  await api.users.revokeToken(user.id, tk.id);
                  setTokens((l) => l.filter((x) => x.id !== tk.id));
                } catch (e) {
                  toast.error(e);
                }
              }}
            />
          </div>
        )}
      </div>
    </Modal>
  );
}
