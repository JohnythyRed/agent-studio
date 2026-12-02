import { Copy, KeyRound, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { Field, IdBadge, Modal, useToast } from "../components/ui";
import { api, type ApiTokenRow } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type Lang } from "../lib/i18n";
import { ChatAccountsCard } from "../components/RoomChannels";
import { DEFAULT_EXPIRY, ExpiryPicker, TokenList, expiryIso, type Expiry } from "../components/ApiTokens";
import { PasswordCard } from "./Settings";
import { PersonalCard } from "../components/PersonalCard";


export default function AccountPage() {
  const { t, setLang } = useI18n();
  const { user, reload } = useAuth();
  const toast = useToast();
  const [name, setName] = useState(user.display_name);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>{t("account.title")}</h1>
          <p className="subtitle">
            {user.username} · {t("account.role")}:{" "}
            <strong>{user.role.name}</strong>
            {user.building && <> · {user.building.name}</>}
          </p>
          <div className="row wrap" style={{ gap: 6 }}>
            <IdBadge id={user.id} label={t("account.accountId")} />
            {user.building && <IdBadge id={user.building.id} label={t("account.buildingId")} />}
          </div>
        </div>
      </div>
      <div className="stack">
        <div className="card stack">
          <h2>{t("account.profile")}</h2>
          <div className="grid-2">
            <Field label={t("auth.displayName")}>
              <input value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
            <Field label={t("account.language")}>
              <select
                value={user.language}
                onChange={async (e) => {
                  setLang(e.target.value as Lang);
                  await api.auth.updateMe({ language: e.target.value });
                  await reload();
                }}
              >
                <option value="cs">Čeština</option>
                <option value="en">English</option>
              </select>
            </Field>
          </div>
          <div>
            <button
              className="primary"
              disabled={name === user.display_name}
              onClick={async () => {
                await api.auth.updateMe({ display_name: name });
                await reload();
                toast.ok(t("common.saved"));
              }}
            >
              {t("common.save")}
            </button>
          </div>
        </div>
        <TokensCard />
        <ChatAccountsCard />
        <PersonalCard />
        <PasswordCard />
      </div>
    </div>
  );
}

function TokensCard() {
  const { t } = useI18n();
  const toast = useToast();
  const [tokens, setTokens] = useState<ApiTokenRow[]>([]);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<string | null>(null);
  const load = () => api.tokens.list().then(setTokens).catch(toast.error);
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const origin = window.location.origin;

  return (
    <div className="card stack">
      <div className="row">
        <h2 className="row" style={{ margin: 0 }}>
          <KeyRound size={18} /> {t("account.tokens")}
        </h2>
        <div className="spacer" />
        <button className="primary" onClick={() => setCreating(true)}>
          <Plus size={15} /> {t("account.newToken")}
        </button>
      </div>
      <p className="field-hint" style={{ margin: 0 }}>
        {t("account.tokensHint")}
      </p>
      {created && (
        <div className="notice stack" style={{ gap: 6 }}>
          <strong>{t("account.tokenOnce")}</strong>
          <div className="row">
            <input
              readOnly
              value={created}
              onFocus={(e) => e.target.select()}
              style={{ fontFamily: "monospace" }}
            />
            <button
              onClick={() => {
                navigator.clipboard?.writeText(created);
                toast.ok(t("schedules.copied"));
              }}
            >
              <Copy size={14} />
            </button>
          </div>
          <code className="small-text" style={{ whiteSpace: "pre-wrap" }}>
            {`curl ${origin}/api/rooms -H "Authorization: Bearer ${created}"`}
          </code>
        </div>
      )}
      <TokenList
        tokens={tokens}
        onExpire={async (tk) => {
          if (!confirm(t("tokens.expireConfirm", { name: tk.name }))) return;
          await api.tokens.expire(tk.id).catch(toast.error);
          load();
        }}
        onDelete={async (tk) => {
          if (!confirm(t("account.revokeConfirm", { name: tk.name }))) return;
          await api.tokens.remove(tk.id).catch(toast.error);
          load();
        }}
      />
      <p className="field-hint" style={{ margin: 0 }}>
        {t("account.apiDocs")}{" "}
        <a href="/docs" target="_blank" rel="noreferrer">
          {origin}/docs
        </a>
      </p>
      {creating && (
        <NewTokenDialog
          onClose={() => setCreating(false)}
          onCreated={(token) => {
            setCreating(false);
            setCreated(token);
            load();
          }}
        />
      )}
    </div>
  );
}

function NewTokenDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (token: string) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [name, setName] = useState("");
  const [expires, setExpires] = useState<Expiry>(DEFAULT_EXPIRY);
  return (
    <Modal
      title={t("account.newToken")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            disabled={!name.trim()}
            onClick={async () => {
              try {
                const res = await api.tokens.create(name.trim(), expiryIso(expires));
                onCreated(res.token);
              } catch (e) {
                toast.error(e);
              }
            }}
          >
            {t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        <Field label={t("common.name")}>
          <input
            autoFocus
            value={name}
            placeholder={t("account.tokenNamePlaceholder")}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <div className="field">
          {t("account.expires")}
          <ExpiryPicker value={expires} onChange={setExpires} />
        </div>
      </div>
    </Modal>
  );
}
