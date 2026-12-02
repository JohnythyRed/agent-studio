import { Building2, GraduationCap, LogOut, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { applyTheme } from "../lib/theme";
import { api, type AuthStatus, type TrainingStatus } from "../lib/api";
import { lastBuilding } from "../lib/building";
import { useI18n } from "../lib/i18n";
import Login, { ForcePasswordChange } from "./Login";

/** Outside any building: log in, then pick a building (or go straight to the only one / an old link's one). */
export default function Lobby() {
  const { t, setLang } = useI18n();
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const load = useCallback(
    () =>
      api.auth
        .status()
        .then((s) => {
          setStatus(s);
          if (s.account?.language) setLang(s.account.language);
          if (s.account?.theme) applyTheme(s.account.theme);
        })
        .catch(() => setStatus(null)),
    [setLang],
  );
  useEffect(() => {
    load();
  }, [load]);

  const account = status?.account;
  const list = account?.buildings ?? [];
  const path = window.location.pathname;
  // An old address without a building (/rooms/…) or the start page with a single building: go there.
  const target =
    account && !account.must_change_password && list.length
      ? (list.find((b) => b.slug === lastBuilding()) ?? list[0])
      : null;
  // "/?choose=1" (from the building switcher) always shows the list.
  const choose = new URLSearchParams(window.location.search).has("choose");
  const remembered = list.some((b) => b.slug === lastBuilding());
  const redirect =
    target &&
    !choose &&
    (path !== "/" || remembered || (list.length === 1 && !account?.is_alpha));
  useEffect(() => {
    if (redirect && target)
      window.location.replace(
        `${target.prefix}${path === "/" ? "/" : path}${window.location.search}`,
      );
  }, [redirect, target, path]);

  if (!status) return null;
  if (status.setup_required) return <Login setup onDone={load} />;
  if (!account) return <Login setup={false} onDone={load} />;
  if (account.must_change_password)
    return <ForcePasswordChange onDone={load} />;
  if (redirect) return null;
  return (
    <div className="login-wrap">
      <div className="card login-card stack lobby">
        <div className="row">
          <img src="/favicon.svg" alt="" width={36} height={36} />
          <h1 style={{ margin: 0 }}>{t("buildings.choose")}</h1>
        </div>
        <p className="subtitle">
          {t("buildings.chooseHint", {
            name: account.display_name || account.username,
          })}
        </p>
        {list.length === 0 && (
          <div className="notice">{t("buildings.none")}</div>
        )}
        <div className="stack" style={{ gap: 8 }}>
          {list
            .filter((b) => b.kind !== "training")
            .map((b) => (
              <a key={b.id} className="lobby-building" href={`${b.prefix}/`}>
                <Building2 size={18} />
                <span>
                  <strong>{b.name}</strong>
                  <span className="muted small-text">
                    {" "}
                    · {b.role}
                    {b.kind === "training"
                      ? ` · ${t("buildings.training")}`
                      : ""}
                    {b.status === "archived"
                      ? ` · ${t("buildings.archived")}`
                      : ""}
                  </span>
                </span>
              </a>
            ))}
          <TrainingCard />
          {account.is_alpha && (
            <a className="lobby-building alpha" href="/alpha/">
              <ShieldCheck size={18} />
              <strong>{t("alpha.title")}</strong>
            </a>
          )}
        </div>
        <button
          className="ghost"
          onClick={async () => {
            await api.auth.logout();
            load();
          }}
        >
          <LogOut size={15} /> {t("nav.logout")}
        </button>
      </div>
    </div>
  );
}

/** Your practice building: enter it (created at the first entry) while your access lasts. */
function TrainingCard() {
  const { t } = useI18n();
  const [info, setInfo] = useState<TrainingStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    api.training
      .me()
      .then(setInfo)
      .catch(() => {});
  }, []);
  if (!info || info.status === "none" || info.status === "revoked") return null;
  if (info.status === "expired")
    return <div className="notice small-text">{t("training.expired")}</div>;
  return (
    <div className="lobby-training stack" style={{ gap: 6 }}>
      <button
        className="lobby-building training"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          try {
            const r = await api.training.enter();
            window.location.href = `${r.prefix}/`;
          } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
            setBusy(false);
          }
        }}
      >
        <GraduationCap size={18} />
        <span>
          <strong>
            {info.building ? t("training.continue") : t("training.start")}
          </strong>
          <span className="muted small-text">
            {" "}
            ·{" "}
            {info.expires_at
              ? t("training.until", {
                  date: new Date(info.expires_at).toLocaleDateString(),
                })
              : t("training.days", { days: info.days })}
          </span>
        </span>
      </button>
      {error && <div className="error-text small-text">{error}</div>}
    </div>
  );
}
