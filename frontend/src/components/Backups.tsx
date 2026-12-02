import {
  Download,
  HardDriveDownload,
  KeyRound,
  Loader2,
  RotateCcw,
  Trash2,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type BackupAuto, type BackupInfo } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, Modal, Switch, useToast } from "./ui";

function size(bytes: number) {
  if (bytes > 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes > 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} kB`;
}

/** Backups of the whole app (administrators): create, download, upload, restore, daily automatic backups. */
export default function BackupsCard() {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<BackupInfo[]>([]);
  const [auto, setAuto] = useState<BackupAuto | null>(null);
  const [dir, setDir] = useState("");
  const [workspaces, setWorkspaces] = useState(true);
  const [withKey, setWithKey] = useState(false);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [restoring, setRestoring] = useState<BackupInfo | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    const data = await api.backups.list();
    setItems(data.items);
    setAuto(data.auto);
    setDir(data.dir);
  }, []);
  useEffect(() => {
    load().catch(toast.error);
  }, [load, toast.error]);

  const create = async () => {
    setBusy(true);
    try {
      await api.backups.create({
        include_workspaces: workspaces,
        password: withKey ? password : null,
      });
      setPassword("");
      await load();
      toast.ok(t("backup.created"));
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  const saveAuto = async (next: BackupAuto) => {
    setAuto(next);
    try {
      setAuto(await api.backups.setAuto(next));
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="card stack">
      <h2 className="row">
        <HardDriveDownload size={18} /> {t("backup.title")}
      </h2>
      <p className="field-hint" style={{ margin: 0 }}>
        {t("backup.hint", { dir })}
      </p>

      <div className="row wrap">
        <Switch
          checked={workspaces}
          onChange={setWorkspaces}
          label={t("backup.workspaces")}
        />
        <Switch
          checked={withKey}
          onChange={setWithKey}
          label={t("backup.withKey")}
        />
      </div>
      {withKey && (
        <Field label={t("backup.password")} hint={t("backup.passwordHint")}>
          <input
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
      )}
      <div className="row wrap">
        <button
          className="primary"
          disabled={busy || (withKey && password.length < 8)}
          onClick={create}
        >
          {busy ? (
            <Loader2 size={14} className="spin" />
          ) : (
            <HardDriveDownload size={14} />
          )}{" "}
          {t("backup.create")}
        </button>
        <button onClick={() => input.current?.click()}>
          <Upload size={14} /> {t("backup.upload")}
        </button>
        <input
          ref={input}
          type="file"
          accept=".zip"
          hidden
          onChange={async (e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (!file) return;
            setBusy(true);
            try {
              await api.backups.upload(file);
              await load();
              toast.ok(t("backup.uploaded"));
            } catch (err) {
              toast.error(err);
            } finally {
              setBusy(false);
            }
          }}
        />
      </div>

      {items.length > 0 && (
        <table className="backups-table">
          <tbody>
            {items.map((b) => (
              <tr key={b.name}>
                <td>
                  <strong>
                    {b.created_at
                      ? new Date(b.created_at).toLocaleString()
                      : b.name}
                  </strong>
                  <div className="muted small-text">
                    {t(`backup.kind.${b.kind}` as I18nKey) ===
                    `backup.kind.${b.kind}`
                      ? b.kind
                      : t(`backup.kind.${b.kind}` as I18nKey)}
                    {b.created_by ? ` · ${b.created_by}` : ""} · {size(b.size)}{" "}
                    ·{" "}
                    {t("backup.counts", {
                      rooms: b.counts.rooms ?? 0,
                      runs: b.counts.runs ?? 0,
                    })}
                  </div>
                </td>
                <td>
                  <div className="row wrap">
                    {b.has_key && (
                      <span className="badge accent" title={t("backup.hasKey")}>
                        <KeyRound size={11} /> {t("backup.key")}
                      </span>
                    )}
                    {!b.same_key && (
                      <span className="badge warn">{t("backup.otherKey")}</span>
                    )}
                    {!b.include_workspaces && (
                      <span className="badge">{t("backup.noWorkspaces")}</span>
                    )}
                  </div>
                </td>
                <td>
                  <div className="row" style={{ justifyContent: "flex-end" }}>
                    <button
                      className="small"
                      title={t("backup.download")}
                      onClick={() =>
                        window.location.assign(api.backups.url(b.name))
                      }
                    >
                      <Download size={13} />
                    </button>
                    <button className="small" onClick={() => setRestoring(b)}>
                      <RotateCcw size={13} /> {t("backup.restore")}
                    </button>
                    <button
                      className="small danger"
                      onClick={async () => {
                        if (
                          !confirm(t("common.confirmDelete", { name: b.name }))
                        )
                          return;
                        try {
                          await api.backups.remove(b.name);
                          await load();
                        } catch (e) {
                          toast.error(e);
                        }
                      }}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {auto && (
        <div className="stack backup-auto">
          <Switch
            checked={auto.enabled}
            onChange={(v) => saveAuto({ ...auto, enabled: v })}
            label={t("backup.auto")}
          />
          {auto.enabled && (
            <div className="row wrap">
              <Field label={t("backup.autoHour")}>
                <select
                  value={auto.hour}
                  onChange={(e) =>
                    saveAuto({ ...auto, hour: Number(e.target.value) })
                  }
                >
                  {Array.from({ length: 24 }, (_, h) => (
                    <option key={h} value={h}>
                      {String(h).padStart(2, "0")}:00
                    </option>
                  ))}
                </select>
              </Field>
              <Field label={t("backup.autoKeep")}>
                <input
                  type="number"
                  min={1}
                  max={90}
                  value={auto.keep}
                  onChange={(e) =>
                    saveAuto({
                      ...auto,
                      keep: Math.max(1, Number(e.target.value)),
                    })
                  }
                />
              </Field>
              <Switch
                checked={auto.include_workspaces}
                onChange={(v) => saveAuto({ ...auto, include_workspaces: v })}
                label={t("backup.workspaces")}
              />
            </div>
          )}
          {auto.enabled && <p className="field-hint">{t("backup.autoHint")}</p>}
        </div>
      )}

      {restoring && (
        <RestoreDialog backup={restoring} onClose={() => setRestoring(null)} />
      )}
    </div>
  );
}

function RestoreDialog({
  backup,
  onClose,
}: {
  backup: BackupInfo;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [password, setPassword] = useState("");
  const [allowMismatch, setAllowMismatch] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [busy, setBusy] = useState(false);
  const word = t("backup.confirmWord");
  const needPassword = !backup.same_key && backup.has_key;

  const restore = async () => {
    setBusy(true);
    try {
      const result = await api.backups.restore(backup.name, {
        password: needPassword ? password : null,
        allow_key_mismatch: allowMismatch,
      });
      toast.ok(t("backup.restored", { safety: result.safety_backup }));
      setTimeout(() => window.location.assign("/"), 1200); // everything changed: start fresh
    } catch (e) {
      toast.error(e);
      setBusy(false);
    }
  };

  return (
    <Modal
      title={t("backup.restoreTitle")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="danger"
            disabled={
              busy ||
              confirmText.trim().toLowerCase() !== word.toLowerCase() ||
              (needPassword && !password) ||
              (!backup.same_key && !backup.has_key && !allowMismatch)
            }
            onClick={restore}
          >
            {busy && <Loader2 size={14} className="spin" />}{" "}
            {t("backup.restore")}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="notice">{t("backup.restoreWarning")}</div>
        {needPassword && (
          <Field label={t("backup.password")} hint={t("backup.restoreKeyHint")}>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
        )}
        {!backup.same_key && !backup.has_key && (
          <>
            <div className="notice error">{t("backup.mismatch")}</div>
            <Switch
              checked={allowMismatch}
              onChange={setAllowMismatch}
              label={t("backup.allowMismatch")}
            />
          </>
        )}
        <Field label={t("backup.confirm", { word })}>
          <input
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
          />
        </Field>
      </div>
    </Modal>
  );
}
