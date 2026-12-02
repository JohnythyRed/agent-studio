import { CheckCircle2, KeyRound, Plus, Star, Trash2, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Field, Modal, Switch, useToast } from "../components/ui";
import { api, type Credential, type Room } from "../lib/api";
import { useData } from "../lib/data";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";

const BASE_URL_PRESETS = [
  { label: "Ollama (local)", url: "http://localhost:11434/v1" },
  { label: "LM Studio (local)", url: "http://localhost:1234/v1" },
  { label: "OpenRouter", url: "https://openrouter.ai/api/v1" },
  { label: "Groq", url: "https://api.groq.com/openai/v1" },
  { label: "Mistral", url: "https://api.mistral.ai/v1" },
  { label: "DeepSeek", url: "https://api.deepseek.com/v1" },
  { label: "xAI (Grok)", url: "https://api.x.ai/v1" },
];

type TestResult = { ok: boolean; message: string } | null;

export default function KeysPage() {
  const { t } = useI18n();
  const { credentials } = useData();
  const [rooms, setRooms] = useState<Room[]>([]);
  useEffect(() => {
    api.rooms.list().then(setRooms).catch(() => {});
  }, []);
  const roomKeys = rooms
    .map((room) => ({ room, keys: credentials.filter((c) => c.room_id === room.id) }))
    .filter((x) => x.keys.length > 0);

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>{t("keys.title")}</h1>
          <p className="subtitle">{t("keys.subtitle")}</p>
        </div>
      </div>

      <div className="stack" style={{ gap: 24 }}>
        <section>
          <h2>{t("keys.global")}</h2>
          <p className="field-hint" style={{ marginTop: -6 }}>
            {t("keys.globalHint")}
          </p>
          <KeyList roomId={null} />
        </section>

        <section>
          <h2>{t("keys.roomKeys")}</h2>
          <p className="field-hint" style={{ marginTop: -6 }}>
            {t("keys.roomKeysHint")}
          </p>
          {roomKeys.length === 0 && <div className="muted small-text">{t("keys.noRoomKeys")}</div>}
          <div className="stack">
            {roomKeys.map(({ room }) => (
              <div key={room.id}>
                <h3>
                  <Link to={`/rooms/${room.id}`}>{room.name}</Link>
                </h3>
                <KeyList roomId={room.id} compact />
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}

/** Keys of one scope (a room, or the global keys when roomId is null) with add/test/edit/delete. */
export function KeyList({ roomId, compact }: { roomId: string | null; compact?: boolean }) {
  const { can } = useAuth();
  // A room's keys belong to its editors (this list is only shown to them); global keys need the permission.
  const mayEdit = (id?: string) => (roomId ? can("rooms", "edit", roomId) : can("credentials", "edit", id));
  const { t } = useI18n();
  const { credentials, meta, reloadCredentials } = useData();
  const toast = useToast();
  const [editing, setEditing] = useState<Credential | "new" | null>(null);
  const [results, setResults] = useState<Record<string, TestResult>>({});
  const keys = credentials.filter((c) => (c.room_id ?? null) === roomId);

  const providerLabel = (id: string) =>
    meta?.providers.find((p) => p.id === id)?.label ?? meta?.embedders.find((e) => e.id === id)?.label ?? id;

  const test = async (c: Credential) => {
    setResults((r) => ({ ...r, [c.id]: null }));
    try {
      const res = await api.credentials.test(c.id);
      setResults((r) => ({ ...r, [c.id]: res }));
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="stack" style={{ gap: 8 }}>
      {keys.length === 0 && !compact && (
        <div className="empty" style={{ padding: 24 }}>
          <KeyRound size={22} />
          <p style={{ margin: "6px 0 0" }}>{roomId ? t("keys.emptyRoom") : t("keys.empty")}</p>
        </div>
      )}
      {keys.length > 0 && (
        <div className="card" style={{ padding: 0 }}>
          <table>
            <tbody>
              {keys.map((c) => {
                const res = results[c.id];
                return (
                  <tr key={c.id}>
                    <td>
                      <div className="row">
                        <strong>{c.label}</strong>
                        {c.is_default && (
                          <span className="badge accent">
                            <Star size={11} /> {t("keys.default")}
                          </span>
                        )}
                      </div>
                      {c.base_url && <div className="muted small-text">{c.base_url}</div>}
                    </td>
                    <td>{providerLabel(c.provider)}</td>
                    <td>
                      <code>{c.hint}</code>
                    </td>
                    <td>
                      <div className="row" style={{ justifyContent: "flex-end" }}>
                        {res && (
                          <span className={res.ok ? "ok-text small-text" : "error-text small-text"} title={res.message}>
                            {res.ok ? <CheckCircle2 size={14} /> : <XCircle size={14} />}{" "}
                            {res.ok ? t("keys.testOk") : res.message.slice(0, 60)}
                          </span>
                        )}
                        {mayEdit(c.id) && (
                        <>
                        <button className="small" onClick={() => test(c)}>
                          {t("common.test")}
                        </button>
                        <button className="small" onClick={() => setEditing(c)}>
                          {t("common.edit")}
                        </button>
                        <button
                          className="small danger"
                          onClick={async () => {
                            if (!confirm(t("common.confirmDelete", { name: c.label }))) return;
                            await api.credentials.remove(c.id);
                            await reloadCredentials();
                          }}
                        >
                          <Trash2 size={14} />
                        </button>
                        </>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {!compact && mayEdit() && (
        <div>
          <button className={roomId ? "small" : "primary"} onClick={() => setEditing("new")}>
            <Plus size={roomId ? 14 : 16} /> {t("keys.add")}
          </button>
        </div>
      )}

      {editing && (
        <CredentialDialog
          credential={editing === "new" ? null : editing}
          roomId={roomId}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            await reloadCredentials();
            setEditing(null);
            toast.ok(t("common.saved"));
          }}
        />
      )}
    </div>
  );
}

export function CredentialDialog({
  credential,
  roomId,
  onClose,
  onSaved,
  fixedProvider,
}: {
  credential: Credential | null;
  /** Scope of a new key: a room id, or null for a global key. */
  roomId: string | null;
  onClose: () => void;
  onSaved: (c: Credential) => void;
  fixedProvider?: string;
}) {
  const { t } = useI18n();
  const { meta } = useData();
  const toast = useToast();
  // Chat providers plus embedding-only ones (e.g. Voyage AI); keys are shared by id.
  const providers = [
    ...(meta?.providers ?? []),
    ...(meta?.embedders ?? []).filter((e) => !meta?.providers.some((p) => p.id === e.id)),
  ].filter((p) => p.needs_api_key || p.needs_base_url);
  const [provider, setProvider] = useState(credential?.provider ?? fixedProvider ?? providers[0]?.id ?? "anthropic");
  const [label, setLabel] = useState(credential?.label ?? "");
  const [secret, setSecret] = useState("");
  const [baseUrl, setBaseUrl] = useState(credential?.base_url ?? "");
  const [isDefault, setIsDefault] = useState(credential?.is_default ?? false);
  const [testResult, setTestResult] = useState<TestResult>(null);
  const [busy, setBusy] = useState(false);
  const info = providers.find((p) => p.id === provider);

  const save = async () => {
    setBusy(true);
    try {
      const saved = credential
        ? await api.credentials.update(credential.id, {
            label,
            base_url: baseUrl,
            is_default: isDefault,
            ...(secret ? { secret } : {}),
          })
        : await api.credentials.create({
            room_id: roomId,
            label: label || info?.label || provider,
            provider,
            secret,
            base_url: baseUrl || null,
            is_default: isDefault,
          });
      onSaved(saved);
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  const testNow = async () => {
    setTestResult(null);
    setBusy(true);
    try {
      setTestResult(
        credential && !secret
          ? await api.credentials.test(credential.id)
          : await api.credentials.testUnsaved({ provider, secret, base_url: baseUrl || null }),
      );
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={credential ? credential.label : t("keys.add")}
      onClose={onClose}
      footer={
        <>
          {testResult && (
            <span className={testResult.ok ? "ok-text small-text" : "error-text small-text"} style={{ marginRight: "auto" }}>
              {testResult.ok ? `${t("keys.testOk")}: ` : `${t("keys.testFail")}: `}
              {testResult.message}
            </span>
          )}
          <button onClick={testNow} disabled={busy}>
            {t("common.test")}
          </button>
          <button className="primary" onClick={save} disabled={busy || (!credential && !secret && !info?.needs_base_url)}>
            {t("common.save")}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="grid-2">
          <Field label={t("agent.provider")}>
            <select value={provider} disabled={!!credential || !!fixedProvider} onChange={(e) => setProvider(e.target.value)}>
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label={t("keys.label")}>
            <input value={label} placeholder={info?.label} onChange={(e) => setLabel(e.target.value)} />
          </Field>
        </div>
        <Field
          label={credential ? t("keys.secretReplace") : t("keys.secret")}
          hint={info?.needs_base_url ? t("common.optional") : undefined}
        >
          <input
            type="password"
            autoComplete="off"
            value={secret}
            placeholder={credential ? credential.hint : ""}
            onChange={(e) => setSecret(e.target.value)}
          />
        </Field>
        {(info?.needs_base_url || provider === "anthropic" || provider === "openai") && (
          <Field label={t("keys.baseUrl")} hint={info?.needs_base_url ? t("keys.dockerHint") : t("common.optional")}>
            <input value={baseUrl} placeholder="https://…/v1" onChange={(e) => setBaseUrl(e.target.value)} />
          </Field>
        )}
        {info?.needs_base_url && (
          <div className="row wrap">
            <span className="muted small-text">{t("keys.presets")}:</span>
            {BASE_URL_PRESETS.map((p) => (
              <button
                key={p.url}
                className="small"
                onClick={() => {
                  setBaseUrl(p.url);
                  if (!label) setLabel(p.label);
                }}
              >
                {p.label}
              </button>
            ))}
          </div>
        )}
        <Switch checked={isDefault} onChange={setIsDefault} label={t("keys.makeDefault")} />
      </div>
    </Modal>
  );
}
