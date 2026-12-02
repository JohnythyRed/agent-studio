import { Bell, Mail, Plus, Send, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import BackupsCard from "../components/Backups";
import { CostTables } from "../components/Costs";
import { Link } from "react-router-dom";
import {
  Field,
  NullableNumber,
  StatusBadge,
  Switch,
  formatCost,
  formatTokens,
  useToast,
} from "../components/ui";
import {
  api,
  type Limits,
  type Price,
  type SandboxStatus,
  type Settings,
  type SmtpSettings,
  type Usage,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type Lang } from "../lib/i18n";
import {
  loadPrefs,
  notificationsSupported,
  savePrefs,
  type NotifyPrefs,
} from "../lib/notifications";

export default function SettingsPage() {
  const { t } = useI18n();
  const { can, user } = useAuth();
  const mayEdit = can("settings", "edit");
  const toast = useToast();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [pricing, setPricing] = useState<[string, Price][]>([]);
  const [sandbox, setSandbox] = useState<SandboxStatus | null>(null);

  useEffect(() => {
    api.settings.get().then((s) => {
      setSettings(s);
      setLimits(s.limits);
      setPricing(Object.entries(s.pricing));
    });
    api.usage().then(setUsage);
    api
      .sandbox()
      .then(setSandbox)
      .catch(() => {});
  }, []);

  if (!settings || !limits) return null;

  const update = async (patch: Partial<Omit<Settings, "default_pricing">>) => {
    try {
      const s = await api.settings.update(patch);
      setSettings(s);
      toast.ok(t("common.saved"));
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <h1>{t("settings.title")}</h1>
      </div>

      {!mayEdit && <div className="notice">{t("settings.readOnly")}</div>}
      <fieldset disabled={!mayEdit} className="plain-fieldset stack">
        <div className="card stack">
          <h2>{t("settings.general")}</h2>
          <div className="grid-2">
            <Field label={t("settings.language")}>
              <select
                value={settings.language}
                onChange={(e) => {
                  update({ language: e.target.value as Lang });
                }}
              >
                <option value="cs">Čeština</option>
                <option value="en">English</option>
              </select>
            </Field>
            <Field
              label={t("settings.publicUrl")}
              hint={t("settings.publicUrlHint")}
            >
              <input
                defaultValue={settings.public_base_url}
                placeholder="https://agents.example.com"
                onBlur={(e) => {
                  if (e.target.value.trim() !== settings.public_base_url)
                    update({ public_base_url: e.target.value.trim() });
                }}
              />
            </Field>
            <Field label={t("settings.auditRetention")}>
              <input
                type="number"
                min={7}
                max={3650}
                defaultValue={settings.audit_retention_days}
                onBlur={(e) => {
                  const days = Number(e.target.value);
                  if (days >= 7 && days !== settings.audit_retention_days)
                    update({ audit_retention_days: days });
                }}
              />
            </Field>
          </div>
          <div>
            <Switch
              checked={settings.approvals_enabled}
              onChange={(v) => update({ approvals_enabled: v })}
              label={t("settings.approvalsGlobal")}
            />
            <div className="field-hint">
              {t("settings.approvalsGlobalHint")}
            </div>
          </div>
        </div>

        {sandbox && <SandboxCard status={sandbox} />}

        <div className="card stack">
          <h2>{t("settings.limits")}</h2>
          <div className="grid-2">
            <Field label={t("settings.perRunCost")}>
              <NullableNumber
                step={0.1}
                min={0}
                value={limits.max_cost_usd_per_run}
                onChange={(v) =>
                  setLimits({ ...limits, max_cost_usd_per_run: v })
                }
              />
            </Field>
            <Field label={t("settings.perRunTokens")}>
              <NullableNumber
                step={1000}
                min={0}
                value={limits.max_tokens_per_run}
                onChange={(v) =>
                  setLimits({ ...limits, max_tokens_per_run: v })
                }
              />
            </Field>
            <Field label={t("settings.monthlyCost")}>
              <NullableNumber
                step={1}
                min={0}
                value={limits.monthly_cost_usd}
                onChange={(v) => setLimits({ ...limits, monthly_cost_usd: v })}
              />
            </Field>
            <Field label={t("settings.monthlyTokens")}>
              <NullableNumber
                step={10000}
                min={0}
                value={limits.monthly_tokens}
                onChange={(v) => setLimits({ ...limits, monthly_tokens: v })}
              />
            </Field>
          </div>
          <div className="row">
            <span className="field-hint">{t("settings.limitsHint")}</span>
            <div className="spacer" />
            <button className="primary" onClick={() => update({ limits })}>
              {t("common.save")}
            </button>
          </div>
        </div>
      </fieldset>
      <NotificationsCard />
      <SmtpCard mayEdit={mayEdit} />
      {usage && <UsageCard usage={usage} />}
      {user?.is_admin && <BackupsCard />}

      <div className="card stack">
        <h2>{t("settings.pricing")}</h2>
        <p className="field-hint" style={{ marginTop: -8 }}>
          {t("settings.pricingHint")}
        </p>
        <table>
          <thead>
            <tr>
              <th>{t("settings.model")}</th>
              <th>{t("settings.input")}</th>
              <th>{t("settings.output")}</th>
              <th>{t("settings.cacheRead")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {pricing.map(([model, price], i) => (
              <tr key={i}>
                <td>
                  <input
                    value={model}
                    onChange={(e) =>
                      setPricing(
                        pricing.map((p, j) =>
                          j === i ? [e.target.value, p[1]] : p,
                        ),
                      )
                    }
                  />
                </td>
                {(["input", "output", "cache_read"] as const).map((k) => (
                  <td key={k}>
                    <input
                      type="number"
                      step={0.01}
                      min={0}
                      value={price[k] ?? ""}
                      onChange={(e) =>
                        setPricing(
                          pricing.map((p, j) =>
                            j === i
                              ? [
                                  p[0],
                                  {
                                    ...p[1],
                                    [k]:
                                      e.target.value === ""
                                        ? undefined
                                        : Number(e.target.value),
                                  },
                                ]
                              : p,
                          ),
                        )
                      }
                    />
                  </td>
                ))}
                <td>
                  <button
                    className="ghost icon danger"
                    onClick={() =>
                      setPricing(pricing.filter((_, j) => j !== i))
                    }
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
            {Object.entries(settings.default_pricing)
              .filter(([m]) => !pricing.some(([p]) => p === m))
              .map(([model, price]) => (
                <tr key={model} className="muted">
                  <td>
                    <code>{model}</code>
                  </td>
                  <td>{price.input}</td>
                  <td>{price.output}</td>
                  <td>{price.cache_read ?? "—"}</td>
                  <td>
                    <button
                      className="ghost small"
                      onClick={() =>
                        setPricing([...pricing, [model, { ...price }]])
                      }
                    >
                      {t("common.edit")}
                    </button>
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
        <div className="row">
          <button
            onClick={() =>
              setPricing([...pricing, ["", { input: 0, output: 0 }]])
            }
          >
            <Plus size={15} /> {t("settings.addPrice")}
          </button>
          <div className="spacer" />
          <button
            className="primary"
            onClick={() => {
              const clean = Object.fromEntries(
                pricing
                  .filter(([m]) => m.trim())
                  .map(([m, p]) => [
                    m.trim(),
                    Object.fromEntries(
                      Object.entries(p).filter(([, v]) => v !== undefined),
                    ) as Price,
                  ]),
              );
              update({ pricing: clean });
            }}
          >
            {t("common.save")}
          </button>
        </div>
      </div>
    </div>
  );
}

function NotificationsCard() {
  const { t } = useI18n();
  const toast = useToast();
  const [prefs, setPrefs] = useState<NotifyPrefs>(loadPrefs);
  const supported = notificationsSupported();
  const [permission, setPermission] = useState(
    supported ? Notification.permission : "denied",
  );
  const change = (p: Partial<NotifyPrefs>) => {
    const next = { ...prefs, ...p };
    setPrefs(next);
    savePrefs(next);
  };
  const enable = async (on: boolean) => {
    if (on && supported && Notification.permission !== "granted") {
      const result = await Notification.requestPermission();
      setPermission(result);
      if (result !== "granted") {
        toast.error(t("notify.blocked"));
        return;
      }
    }
    change({ enabled: on });
  };
  return (
    <div className="card stack">
      <h2 className="row">
        <Bell size={18} /> {t("notify.title")}
      </h2>
      <p className="field-hint" style={{ margin: 0 }}>
        {t("notify.hint")}
      </p>
      {!supported ? (
        <div className="notice">{t("notify.unsupported")}</div>
      ) : (
        <>
          <Switch
            checked={prefs.enabled && permission === "granted"}
            onChange={enable}
            label={t("notify.enable")}
          />
          {permission === "denied" && (
            <div className="notice">{t("notify.blocked")}</div>
          )}
          {prefs.enabled && permission === "granted" && (
            <>
              <div className="row wrap" style={{ gap: 16 }}>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={prefs.approvals}
                    onChange={(e) => change({ approvals: e.target.checked })}
                  />
                  {t("notify.onApprovals")}
                </label>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={prefs.questions}
                    onChange={(e) => change({ questions: e.target.checked })}
                  />
                  {t("notify.onQuestions")}
                </label>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={prefs.finished}
                    onChange={(e) => change({ finished: e.target.checked })}
                  />
                  {t("notify.onFinished")}
                </label>
              </div>
              <div>
                <button
                  onClick={() =>
                    new Notification(t("notify.testTitle"), {
                      body: t("notify.testBody"),
                      icon: "/favicon.svg",
                    })
                  }
                >
                  {t("notify.test")}
                </button>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}

function UsageCard({ usage }: { usage: Usage }) {
  const { t } = useI18n();
  const bar = (value: number, limit: number | null) => {
    if (!limit) return null;
    const pct = Math.min(100, (value / limit) * 100);
    return (
      <div className="progress">
        <div
          className={pct >= 100 ? "over" : ""}
          style={{ width: `${pct}%` }}
        />
      </div>
    );
  };
  return (
    <div className="card stack">
      <h2>{t("settings.usage")}</h2>
      <div className="grid-2">
        <div className="stack" style={{ gap: 6 }}>
          <div>
            <strong style={{ fontSize: 20 }}>
              {formatCost(usage.month.cost_usd)}
            </strong>
            {usage.limits.monthly_cost_usd != null && (
              <span className="muted">
                {" "}
                / {formatCost(usage.limits.monthly_cost_usd)}
              </span>
            )}
          </div>
          {bar(usage.month.cost_usd, usage.limits.monthly_cost_usd)}
        </div>
        <div className="stack" style={{ gap: 6 }}>
          <div>
            <strong style={{ fontSize: 20 }}>
              {formatTokens(usage.month.tokens)}
            </strong>{" "}
            <span className="muted">{t("run.tokens")}</span>
            {usage.limits.monthly_tokens != null && (
              <span className="muted">
                {" "}
                / {formatTokens(usage.limits.monthly_tokens)}
              </span>
            )}
          </div>
          {bar(usage.month.tokens, usage.limits.monthly_tokens)}
        </div>
      </div>
      {usage.by_agent.length > 0 && (
        <>
          <h3>{t("costs.breakdownMonth")}</h3>
          <CostTables data={usage} showRoom />
        </>
      )}
      {usage.rooms.length > 0 && (
        <>
          <h3>{t("settings.byRoom")}</h3>
          <table>
            <thead>
              <tr>
                <th>{t("floors.roomColumn")}</th>
                <th>{t("settings.runs")}</th>
                <th>{t("run.tokens")}</th>
                <th>{t("run.cost")}</th>
              </tr>
            </thead>
            <tbody>
              {usage.rooms.map((r) => (
                <tr key={r.room_id}>
                  <td>
                    <Link to={`/rooms/${r.room_id}`}>{r.name}</Link>
                  </td>
                  <td>{r.runs}</td>
                  <td>{formatTokens(r.tokens)}</td>
                  <td>{formatCost(r.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {usage.recent_runs.length > 0 && (
        <>
          <h3>{t("settings.recentRuns")}</h3>
          <table>
            <tbody>
              {usage.recent_runs.map((r) => (
                <tr key={r.id}>
                  <td>{new Date(r.started_at).toLocaleString()}</td>
                  <td>
                    <StatusBadge status={r.status} />
                  </td>
                  <td>{formatTokens(r.input_tokens + r.output_tokens)}</td>
                  <td>{formatCost(r.cost_usd)}</td>
                  <td>
                    <Link to={`/rooms/${r.room_id}/c/${r.conversation_id}`}>
                      →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

export function PasswordCard() {
  const { t } = useI18n();
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  return (
    <div className="card stack">
      <h2>{t("settings.password")}</h2>
      <div className="grid-2">
        <Field label={t("settings.currentPassword")}>
          <input
            type="password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
          />
        </Field>
        <Field label={t("settings.newPassword")}>
          <input
            type="password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
          />
        </Field>
      </div>
      <div className="row">
        <div className="spacer" />
        <button
          className="primary"
          disabled={!current || next.length < 6}
          onClick={async () => {
            try {
              await api.auth.changePassword(current, next);
              setCurrent("");
              setNext("");
              toast.ok(t("settings.passwordChanged"));
            } catch (e) {
              toast.error(e);
            }
          }}
        >
          {t("common.save")}
        </button>
      </div>
    </div>
  );
}

function SandboxCard({ status }: { status: SandboxStatus }) {
  const { t } = useI18n();
  const row = (label: string, h: SandboxStatus["sandbox"]) => (
    <div className="row wrap">
      <strong>{label}</strong>
      {h === null ? (
        <span className="badge">{t("sandbox.off")}</span>
      ) : h.ok ? (
        <>
          <span className="badge ok">{t("sandbox.running")}</span>
          <span className="muted small-text">{h.languages?.join(", ")}</span>
        </>
      ) : (
        <>
          <span className="badge danger">{t("sandbox.down")}</span>
          <span className="muted small-text">{h.error}</span>
        </>
      )}
    </div>
  );
  return (
    <div className="card stack">
      <h2>{t("sandbox.title")}</h2>
      <p className="field-hint" style={{ margin: 0 }}>
        {status.configured ? t("sandbox.hint") : t("sandbox.local")}
      </p>
      {status.configured && row(t("sandbox.isolated"), status.sandbox)}
      {status.configured && row(t("sandbox.network"), status.network_sandbox)}
    </div>
  );
}

/** The building's e-mail server: notifications go out through it (each building has its own). */
function SmtpCard({ mayEdit }: { mayEdit: boolean }) {
  const { t } = useI18n();
  const toast = useToast();
  const [cfg, setCfg] = useState<SmtpSettings | null>(null);
  const [password, setPassword] = useState("");
  useEffect(() => {
    api.notifications
      .smtp()
      .then(setCfg)
      .catch(() => {});
  }, []);
  if (!cfg) return null;
  const set = (p: Partial<SmtpSettings>) => setCfg({ ...cfg, ...p });
  const save = async () => {
    try {
      const { has_password: _h, allow_private: _a, ...body } = cfg;
      const saved = await api.notifications.setSmtp({ ...body, ...(password ? { password } : {}) });
      setCfg(saved);
      setPassword("");
      toast.ok(t("common.saved"));
    } catch (e) {
      toast.error(e);
    }
  };
  return (
    <div className="card stack">
      <h2 className="row">
        <Mail size={18} /> {t("smtp.title")}
      </h2>
      <p className="field-hint">{t("smtp.hint")}</p>
      <fieldset disabled={!mayEdit} className="plain-fieldset stack">
        <Switch checked={cfg.enabled} onChange={(v) => set({ enabled: v })} label={t("smtp.enabled")} />
        <div className="grid-3">
          <Field label={t("smtp.host")}>
            <input value={cfg.host} placeholder="smtp.example.com" onChange={(e) => set({ host: e.target.value })} />
          </Field>
          <Field label={t("smtp.port")}>
            <input type="number" value={cfg.port} onChange={(e) => set({ port: Number(e.target.value) || 587 })} />
          </Field>
          <Field label={t("smtp.security")}>
            <select
              value={cfg.security}
              onChange={(e) => set({ security: e.target.value as SmtpSettings["security"] })}
            >
              <option value="starttls">STARTTLS</option>
              <option value="ssl">SSL/TLS</option>
              <option value="none">{t("smtp.none")}</option>
            </select>
          </Field>
          <Field label={t("smtp.username")}>
            <input value={cfg.username} autoComplete="off" onChange={(e) => set({ username: e.target.value })} />
          </Field>
          <Field label={t("smtp.password")} hint={cfg.has_password ? t("smtp.passwordKept") : undefined}>
            <input
              type="password"
              autoComplete="new-password"
              value={password}
              placeholder={cfg.has_password ? "••••••••" : ""}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          <Field label={t("smtp.from")}>
            <input
              value={cfg.from_addr}
              placeholder="agenti@firma.cz"
              onChange={(e) => set({ from_addr: e.target.value })}
            />
          </Field>
        </div>
        <Field label={t("smtp.fromName")}>
          <input value={cfg.from_name} onChange={(e) => set({ from_name: e.target.value })} />
        </Field>
        <div className="row">
          <button
            onClick={async () => {
              try {
                const r = await api.notifications.testSmtp();
                toast.ok(t("smtp.testSent", { to: r.to }));
              } catch (e) {
                toast.error(e);
              }
            }}
          >
            <Send size={15} /> {t("smtp.test")}
          </button>
          <div className="spacer" />
          <button className="primary" onClick={save}>
            {t("common.save")}
          </button>
        </div>
      </fieldset>
    </div>
  );
}
