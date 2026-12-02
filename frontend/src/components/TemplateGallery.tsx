import {
  Crown,
  History,
  LayoutTemplate,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api, type CreatedRoom, type RoomTemplate } from "../lib/api";
import { useData } from "../lib/data";
import { useAuth } from "../lib/auth";
import { VersionHistory } from "./AgentVersions";
import { PublishButton } from "./PublishButton";
import { useI18n } from "../lib/i18n";
import { Avatar, Modal, useToast } from "./ui";

/** Built-in and saved room templates; picking one creates a room with its whole team. */
export default function TemplateGallery({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (res: CreatedRoom) => void;
}) {
  const { t, lang, pick } = useI18n();
  const { meta } = useData();
  const toast = useToast();
  const [list, setList] = useState<RoomTemplate[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [history, setHistory] = useState<RoomTemplate | null>(null);
  const { can } = useAuth();

  useEffect(() => {
    api.templates.list(lang).then(setList).catch(toast.error);
  }, [lang, toast.error]);

  const use = async (tpl: RoomTemplate) => {
    setBusy(tpl.id);
    try {
      onCreated(await api.templates.createRoom(tpl.id, { lang }));
    } catch (e) {
      toast.error(e);
      setBusy(null);
    }
  };

  const remove = async (tpl: RoomTemplate) => {
    if (!confirm(t("common.confirmDelete", { name: tpl.name }))) return;
    await api.templates.remove(tpl.id);
    setList((l) => l?.filter((x) => x.id !== tpl.id) ?? null);
  };

  const section = (builtin: boolean) => {
    const items = list?.filter((x) => x.builtin === builtin) ?? [];
    if (!builtin && items.length === 0)
      return <div className="muted small-text">{t("templates.noSaved")}</div>;
    return (
      <div className="card-grid">
        {items.map((tpl) => {
          const strategy = meta?.strategies.find((s) => s.id === tpl.strategy);
          return (
            <div key={tpl.id} className="card room-card template-card">
              <div className="row">
                <strong>{tpl.name}</strong>
                <div className="spacer" />
                {!tpl.builtin && (
                  <button
                    className="ghost small"
                    onClick={() => setHistory(tpl)}
                    title={t("versions.templateTitle")}
                  >
                    <History size={13} /> v{tpl.version ?? 1}
                  </button>
                )}
                {!tpl.builtin && (
                  <PublishButton
                    kind="template"
                    sourceId={tpl.id}
                    className="ghost small"
                  />
                )}
                {!tpl.builtin && can("templates", "edit") && (
                  <button
                    className="ghost icon"
                    onClick={() => remove(tpl)}
                    title={t("common.delete")}
                  >
                    <Trash2 size={14} />
                  </button>
                )}
              </div>
              <div className="row wrap" style={{ gap: 6 }}>
                <span className="badge accent">
                  {pick(strategy?.label) || tpl.strategy}
                </span>
                {tpl.review && (
                  <span className="badge">
                    <ShieldCheck size={11} /> {t("review.title")}
                  </span>
                )}
              </div>
              {tpl.description && (
                <div className="muted small-text">{tpl.description}</div>
              )}
              <div className="stack" style={{ gap: 4 }}>
                {tpl.agents.map((a, i) => (
                  <div key={i} className="row small-text" style={{ gap: 6 }}>
                    <Avatar name={a.name} color={a.color} size={18} />
                    {a.lead && (
                      <Crown size={11} style={{ color: "var(--warn)" }} />
                    )}
                    {a.name}
                  </div>
                ))}
              </div>
              <button
                className="primary"
                style={{ marginTop: "auto" }}
                disabled={!!busy}
                onClick={() => use(tpl)}
              >
                {t("templates.use")}
              </button>
            </div>
          );
        })}
      </div>
    );
  };

  return (
    <Modal wide title={t("templates.title")} onClose={onClose}>
      <p className="field-hint" style={{ marginTop: 0 }}>
        {t("templates.hint")}
      </p>
      {history && (
        <VersionHistory
          kind="template"
          title={t("versions.templateTitle")}
          firstNote={t("versions.firstTemplateVersion")}
          source={api.history.template(history.id)}
          canRestore={can("templates", "edit")}
          onClose={() => setHistory(null)}
          onRestored={() => {
            setHistory(null);
            api.templates.list(lang).then(setList).catch(toast.error);
          }}
        />
      )}
      <h3 className="row">
        <LayoutTemplate size={16} /> {t("templates.builtin")}
      </h3>
      {section(true)}
      <h3>{t("templates.saved")}</h3>
      {section(false)}
    </Modal>
  );
}
