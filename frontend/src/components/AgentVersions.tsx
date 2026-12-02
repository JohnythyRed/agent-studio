import { RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type AgentVersionDetail, type AgentVersionRow } from "../lib/api";

export type VersionSource = {
  list: () => Promise<AgentVersionRow[]>;
  get: (v: number) => Promise<AgentVersionDetail>;
  restore: (v: number) => Promise<unknown>;
};
import { asText, diffLines } from "../lib/diff";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Modal, useToast } from "./ui";

function fieldLabel(
  t: ReturnType<typeof useI18n>["t"],
  field: string,
  kind: string,
) {
  for (const key of [
    `versions.${kind}.field.${field}`,
    `versions.field.${field}`,
  ] as I18nKey[]) {
    const text = t(key);
    if (text !== key) return text;
  }
  return field;
}

/** History of an agent's configuration with a diff against the previous version. */
export default function AgentVersions({
  agentId,
  canRestore,
  onClose,
  onRestored,
}: {
  agentId: string;
  canRestore: boolean;
  onClose: () => void;
  onRestored: () => void;
}) {
  const { t } = useI18n();
  return (
    <VersionHistory
      kind="agent"
      title={t("versions.title")}
      firstNote={t("versions.noChanges")}
      source={{
        list: () => api.agents.versions(agentId),
        get: (v) => api.agents.version(agentId, v),
        restore: (v) => api.agents.restore(agentId, v),
      }}
      canRestore={canRestore}
      onClose={onClose}
      onRestored={onRestored}
    />
  );
}

/** Versions of anything (agent, room settings, custom tool, template): list, diff against the previous one, restore. */
export function VersionHistory({
  kind,
  title,
  firstNote,
  source,
  canRestore,
  onClose,
  onRestored,
}: {
  /** Picks field labels "versions.<kind>.field.x" before the shared "versions.field.x". */
  kind: string;
  title: string;
  firstNote: string;
  source: VersionSource;
  canRestore: boolean;
  onClose: () => void;
  onRestored: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [rows, setRows] = useState<AgentVersionRow[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<AgentVersionDetail | null>(null);

  // The source is rebuilt on every render of the parent: keep the first one.
  const [src] = useState(source);
  useEffect(() => {
    src
      .list()
      .then((list) => {
        setRows(list);
        if (list.length) setSelected(list[0].version);
      })
      .catch(toast.error);
  }, [src, toast.error]);

  useEffect(() => {
    if (selected === null) return;
    src.get(selected).then(setDetail).catch(toast.error);
  }, [src, selected, toast.error]);

  const current = rows[0]?.version;
  const changed = detail
    ? Object.keys(detail.snapshot).filter(
        (f) =>
          asText(detail.snapshot[f]) !==
          asText(detail.previous ? detail.previous[f] : undefined),
      )
    : [];

  return (
    <Modal wide title={title} onClose={onClose}>
      <div className="versions">
        <div className="list versions-list">
          {rows.map((r) => (
            <button
              key={r.version}
              className={`list-item${r.version === selected ? " active" : ""}`}
              onClick={() => setSelected(r.version)}
            >
              <div style={{ minWidth: 0 }}>
                <div className="title">
                  v{r.version}{" "}
                  {r.version === current && (
                    <span className="badge ok">{t("versions.current")}</span>
                  )}
                </div>
                <div className="meta">
                  {new Date(r.created_at).toLocaleString()}
                  {r.user ? ` · ${r.user}` : ""}
                </div>
                <div className="meta">
                  {r.note ||
                    r.changed.map((f) => fieldLabel(t, f, kind)).join(", ") ||
                    "—"}
                </div>
              </div>
            </button>
          ))}
        </div>
        <div className="versions-diff">
          {detail && (
            <>
              <div className="row">
                <strong>
                  {detail.previous_version
                    ? `v${detail.previous_version} → v${detail.version}`
                    : `v${detail.version}`}
                </strong>
                <div className="spacer" />
                {canRestore && detail.version !== current && (
                  <button
                    className="primary small"
                    onClick={async () => {
                      if (
                        !confirm(
                          t("versions.restoreConfirm", { v: detail.version }),
                        )
                      )
                        return;
                      try {
                        await src.restore(detail.version);
                        toast.ok(t("versions.restored", { v: detail.version }));
                        onRestored();
                      } catch (e) {
                        toast.error(e);
                      }
                    }}
                  >
                    <RotateCcw size={13} /> {t("versions.restore")}
                  </button>
                )}
              </div>
              {!detail.previous && (
                <div className="muted small-text">{firstNote}</div>
              )}
              {changed.map((field) => (
                <div key={field}>
                  <div
                    className="small-text muted"
                    style={{ margin: "10px 0 4px" }}
                  >
                    {fieldLabel(t, field, kind)}
                  </div>
                  <pre className="diff">
                    {(detail.previous
                      ? diffLines(
                          asText(detail.previous[field]),
                          asText(detail.snapshot[field]),
                        )
                      : asText(detail.snapshot[field])
                          .split("\n")
                          .map((text) => ({ kind: "same" as const, text }))
                    ).map((line, i) => (
                      <div key={i} className={`diff-${line.kind}`}>
                        {line.kind === "add"
                          ? "+ "
                          : line.kind === "del"
                            ? "- "
                            : "  "}
                        {line.text}
                      </div>
                    ))}
                  </pre>
                </div>
              ))}
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
