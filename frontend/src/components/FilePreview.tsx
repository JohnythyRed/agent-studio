import {
  Download,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  Loader2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api, type FilePreview, type RunFile } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { Markdown } from "./ui";

export function fileIcon(path: string, size = 14) {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  if (["png", "jpg", "jpeg", "gif", "webp"].includes(ext))
    return <ImageIcon size={size} />;
  if (["xlsx", "csv", "tsv"].includes(ext))
    return <FileSpreadsheet size={size} />;
  return <FileText size={size} />;
}

export function formatSize(bytes: number) {
  return bytes < 1024 * 1024
    ? `${(bytes / 1024).toFixed(1)} kB`
    : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** Chips with the files a run produced; a click opens the preview. */
export function RunFiles({
  roomId,
  files,
}: {
  roomId: string;
  files: RunFile[];
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState<string | null>(null);
  if (!files.length) return null;
  return (
    <div className="run-files">
      <span className="muted small-text">{t("files.fromRun")}</span>
      <div className="bubble-attachments">
        {files.map((f) => (
          <button
            key={f.path}
            className="attachment-chip"
            onClick={() => setOpen(f.path)}
            title={formatSize(f.size)}
          >
            {fileIcon(f.path)} {f.path}
          </button>
        ))}
      </div>
      {open && (
        <FilePreviewModal
          roomId={roomId}
          path={open}
          onClose={() => setOpen(null)}
        />
      )}
    </div>
  );
}

export function FilePreviewModal({
  roomId,
  path,
  onClose,
}: {
  roomId: string;
  path: string;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [data, setData] = useState<FilePreview | null>(null);
  const [failed, setFailed] = useState(false);
  const [sheet, setSheet] = useState(0);

  useEffect(() => {
    setData(null);
    setSheet(0);
    api.rooms
      .preview(roomId, path)
      .then(setData)
      .catch(() => setFailed(true));
  }, [roomId, path]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const inline = api.rooms.fileUrl(roomId, path, true);
  let body: React.ReactNode = <Loader2 size={18} className="spin" />;
  if (failed) body = <div className="muted">{t("files.previewFailed")}</div>;
  else if (data) {
    switch (data.kind) {
      case "image":
        body = <img className="preview-image" src={inline} alt={data.name} />;
        break;
      case "pdf":
        body = (
          <iframe className="preview-frame" src={inline} title={data.name} />
        );
        break;
      case "markdown":
        body = <Markdown text={data.content ?? ""} />;
        break;
      case "html":
        // No allow-same-origin: the document cannot touch the app or its session.
        body = (
          <iframe
            className="preview-frame"
            sandbox=""
            srcDoc={data.content}
            title={data.name}
          />
        );
        break;
      case "table": {
        const sheets = data.sheets ?? [];
        const rows = sheets[sheet]?.rows ?? [];
        body = (
          <>
            {sheets.length > 1 && (
              <div className="tabs" style={{ marginBottom: 10 }}>
                {sheets.map((s, i) => (
                  <button
                    key={s.name}
                    className={i === sheet ? "active" : ""}
                    onClick={() => setSheet(i)}
                  >
                    {s.name}
                  </button>
                ))}
              </div>
            )}
            <div className="preview-table">
              <table>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i}>
                      {r.map((c, j) =>
                        i === 0 ? <th key={j}>{c}</th> : <td key={j}>{c}</td>,
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(data.truncated || rows.length >= 300) && (
              <p className="field-hint">{t("files.truncated")}</p>
            )}
          </>
        );
        break;
      }
      case "text":
        body = <pre className="preview-text">{data.content}</pre>;
        break;
      default:
        body = <div className="muted">{t("files.noPreview")}</div>;
    }
  }

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div className="modal preview-modal" role="dialog" aria-label={path}>
        <div className="modal-header">
          <h2 className="row" style={{ minWidth: 0 }}>
            {fileIcon(path, 18)}
            <span
              style={{
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {path}
            </span>
          </h2>
          <div className="row">
            {data && (
              <span className="muted small-text">{formatSize(data.size)}</span>
            )}
            <a
              className="btn"
              style={{ textDecoration: "none" }}
              href={api.rooms.fileUrl(roomId, path)}
            >
              <Download size={15} /> {t("files.download")}
            </a>
            <button className="ghost icon" onClick={onClose} aria-label="close">
              <X size={18} />
            </button>
          </div>
        </div>
        <div className="modal-body preview-body">{body}</div>
      </div>
    </div>
  );
}
