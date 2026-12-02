import { useEffect, useState, type FormEvent } from "react";
import { Field } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useI18n, type Lang } from "../lib/i18n";

function LangSelect() {
  const { lang, setLang } = useI18n();
  return (
    <select value={lang} onChange={(e) => setLang(e.target.value as Lang)} style={{ width: "auto" }}>
      <option value="cs">Čeština</option>
      <option value="en">English</option>
    </select>
  );
}

export default function Login({ setup, onDone }: { setup: boolean; onDone: () => void }) {
  const { t, lang } = useI18n();
  const [username, setUsername] = useState(setup ? "admin" : "");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Single sign-on (Authentik): a button that goes to /api/auth/oidc/start and comes back logged in.
  const [sso, setSso] = useState<{ enabled: boolean; label: string } | null>(null);
  const ssoError = new URLSearchParams(location.search).get("sso_error");
  useEffect(() => {
    if (setup) return;
    fetch("/api/auth/sso", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then(setSso)
      .catch(() => setSso(null));
  }, [setup]);
  const here = () => {
    const u = new URL(location.href);
    u.searchParams.delete("sso_error");
    return u.pathname + u.search + u.hash;
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    if (setup) {
      if (!/^[a-zA-Z0-9._-]{2,50}$/.test(username)) return setError(t("auth.badUsername"));
      if (password.length < 6) return setError(t("auth.tooShort"));
      if (password !== repeat) return setError(t("auth.mismatch"));
    }
    setBusy(true);
    try {
      if (setup) await api.auth.setup({ username, password, display_name: displayName, language: lang });
      else await api.auth.login(username, password);
      onDone();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? t("auth.wrong") : t("error.generic"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card stack" onSubmit={submit}>
        <div className="row">
          <img src="/favicon.svg" alt="" width={36} height={36} />
          <div className="spacer" />
          <LangSelect />
        </div>
        <div>
          <h1>{setup ? t("auth.setupTitle") : t("auth.loginTitle")}</h1>
          {setup && <p className="subtitle">{t("auth.setupText")}</p>}
        </div>
        {sso?.enabled && (
          <>
            <a className="button-link sso-button" href={`/api/auth/oidc/start?next=${encodeURIComponent(here())}`}>
              {t("auth.sso", { name: sso.label })}
            </a>
            {ssoError && (
              <div className="error-text">{t(ssoError === "no_account" ? "auth.ssoError.no_account" : "auth.ssoError.other")}</div>
            )}
            <p className="field-hint" style={{ margin: 0, textAlign: "center" }}>{t("auth.ssoOr")}</p>
          </>
        )}
        <Field label={t("auth.username")} hint={setup ? t("auth.usernameHint") : undefined}>
          <input autoFocus={!setup} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
        </Field>
        {setup && (
          <Field label={t("auth.displayName")} hint={t("auth.displayNameHint")}>
            <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
          </Field>
        )}
        <Field label={t("auth.password")}>
          <input
            type="password"
            autoFocus={setup}
            autoComplete={setup ? "new-password" : "current-password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        {setup && (
          <Field label={t("auth.passwordRepeat")}>
            <input type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} />
          </Field>
        )}
        {error && <div className="error-text">{error}</div>}
        <button className="primary" type="submit" disabled={busy || !password || !username}>
          {setup ? t("auth.submitSetup") : t("auth.submitLogin")}
        </button>
        {!setup && <p className="field-hint" style={{ margin: 0 }}>{t("auth.loginHint")}</p>}
      </form>
    </div>
  );
}

/** First login with a temporary password: a new one has to be set before anything else. */
export function ForcePasswordChange({ onDone }: { onDone: () => void }) {
  const { t } = useI18n();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState("");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next.length < 6) return setError(t("auth.tooShort"));
    if (next !== repeat) return setError(t("auth.mismatch"));
    try {
      await api.auth.changePassword(current, next);
      onDone();
    } catch (err) {
      setError(err instanceof ApiError && err.status === 400 ? t("auth.wrong") : t("error.generic"));
    }
  };

  return (
    <div className="login-wrap">
      <form className="card login-card stack" onSubmit={submit}>
        <div className="row">
          <img src="/favicon.svg" alt="" width={36} height={36} />
          <div className="spacer" />
          <LangSelect />
        </div>
        <div>
          <h1>{t("auth.forceTitle")}</h1>
          <p className="subtitle">{t("auth.forceText")}</p>
        </div>
        <Field label={t("auth.currentPassword")}>
          <input type="password" autoFocus value={current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label={t("auth.newPassword")}>
          <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
        </Field>
        <Field label={t("auth.passwordRepeat")}>
          <input type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} />
        </Field>
        {error && <div className="error-text">{error}</div>}
        <button className="primary" type="submit" disabled={!current || !next}>
          {t("auth.forceSubmit")}
        </button>
      </form>
    </div>
  );
}
