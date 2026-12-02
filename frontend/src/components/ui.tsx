import DOMPurify from "dompurify";
import { Check, ChevronDown, Copy, X } from "lucide-react";
import { marked } from "marked";
import { Link } from "react-router-dom";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { RunStatus } from "../lib/api";
import { useI18n } from "../lib/i18n";

export function Modal({
  title,
  onClose,
  children,
  footer,
  wide,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div
      className="modal-backdrop"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="modal"
        style={wide ? { maxWidth: 860 } : undefined}
        role="dialog"
        aria-label={title}
      >
        <div className="modal-header">
          <h2>{title}</h2>
          <button className="ghost icon" onClick={onClose} aria-label="close">
            <X size={18} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

/** Simple mode note: more options are on in the advanced mode (Account → Your view). */
export function SimpleHint() {
  const { t } = useI18n();
  return (
    <div className="field-hint simple-hint">
      {t("personal.simpleHint")}{" "}
      <Link to="/account">{t("personal.toAdvanced")}</Link>
    </div>
  );
}

export function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label?: ReactNode;
  disabled?: boolean;
}) {
  return (
    <label className="switch" style={disabled ? { opacity: 0.5 } : undefined}>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span className="track" />
      {label}
    </label>
  );
}

export function Field({
  label,
  hint,
  children,
}: {
  label: ReactNode;
  hint?: ReactNode;
  children: ReactNode;
}) {
  return (
    <label className="field">
      {label}
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

const PALETTE = [
  "#6d5efc",
  "#e4572e",
  "#17a398",
  "#f0a202",
  "#d1495b",
  "#3a86ff",
  "#8338ec",
  "#2a9d8f",
  "#ef476f",
];

export function colorFor(name: string, preferred?: string): string {
  if (preferred) return preferred;
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

export function Avatar({
  name,
  color,
  size = 26,
}: {
  name: string;
  color?: string;
  size?: number;
}) {
  const initials = name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join("");
  return (
    <span
      className="avatar"
      title={name}
      style={{
        background: colorFor(name, color),
        width: size,
        height: size,
        fontSize: size * 0.42,
      }}
    >
      {initials || "?"}
    </span>
  );
}

marked.setOptions({ gfm: true, breaks: true });

export function Markdown({
  text,
  streaming,
}: {
  text: string;
  streaming?: boolean;
}) {
  const html = useMemo(
    () => DOMPurify.sanitize(marked.parse(text, { async: false }) as string),
    [text],
  );
  return (
    <div
      className={`md${streaming ? " cursor" : ""}`}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

export function StatusBadge({ status }: { status: RunStatus }) {
  const { t } = useI18n();
  const cls = {
    running: "accent",
    completed: "ok",
    failed: "danger",
    cancelled: "",
    limit_reached: "warn",
  }[status];
  return <span className={`badge ${cls}`}>{t(`run.status.${status}`)}</span>;
}

export function formatCost(usd: number): string {
  if (usd === 0) return "$0";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(2)}`;
}

export function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

/** Number input where an empty value means `null` (e.g. "no limit"). */
export function NullableNumber({
  value,
  onChange,
  step,
  min,
  placeholder,
}: {
  value: number | null | undefined;
  onChange: (v: number | null) => void;
  step?: number;
  min?: number;
  placeholder?: string;
}) {
  return (
    <input
      type="number"
      value={value ?? ""}
      step={step}
      min={min}
      placeholder={placeholder}
      onChange={(e) =>
        onChange(e.target.value === "" ? null : Number(e.target.value))
      }
    />
  );
}

type ToastState = { text: string; error?: boolean } | null;
const ToastCtx = createContext<(text: string, error?: boolean) => void>(
  () => {},
);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<ToastState>(null);
  const show = useCallback(
    (text: string, error?: boolean) => setToast({ text, error }),
    [],
  );
  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(null), toast.error ? 6000 : 2500);
    return () => clearTimeout(id);
  }, [toast]);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {toast && (
        <div className={`toast${toast.error ? " error" : ""}`}>
          {toast.text}
        </div>
      )}
    </ToastCtx.Provider>
  );
}

export function useToast() {
  const show = useContext(ToastCtx);
  const { t } = useI18n();
  return useMemo(
    () => ({
      ok: (text: string) => show(text),
      error: (err: unknown) => {
        const text = err instanceof Error ? err.message : String(err);
        // "A room named 'X' already exists …" from the duplicate-name checks, in the UI language.
        const dup = /named '(.+)' already exists/.exec(text);
        show(dup ? t("error.duplicateName", { name: dup[1] }) : text, true);
      },
    }),
    [show, t],
  );
}

/** A button that opens a small panel (e.g. a list of checkboxes); closes on a click outside or Escape. */
export function Dropdown({
  label,
  children,
  className = "",
}: {
  label: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) =>
      ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <div className={`dropdown ${className}`} ref={ref}>
      <button
        type="button"
        className="dropdown-toggle"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {label}
        <ChevronDown size={14} />
      </button>
      {open && <div className="dropdown-menu card">{children}</div>}
    </div>
  );
}

/** Copies text to the clipboard (with a fallback where the Clipboard API is not available, e.g. plain http). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall back below */
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

/** A small button that copies `text`; shows a tick for a moment. */
export function CopyButton({ text, title }: { text: string; title?: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={`copy-btn${copied ? " copied" : ""}`}
      title={copied ? t("common.copied") : (title ?? t("common.copyId"))}
      aria-label={title ?? t("common.copyId")}
      onClick={async (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (await copyText(text)) {
          setCopied(true);
          setTimeout(() => setCopied(false), 1400);
        }
      }}
    >
      {copied ? <Check size={12} /> : <Copy size={12} />}
    </button>
  );
}

/** An ID (for linking the app with other systems), with a button that copies it. */
export function IdBadge({ id, label = "ID" }: { id: string; label?: string }) {
  return (
    <span className="id-badge" onClick={(e) => e.stopPropagation()}>
      <span className="muted">{label}</span>
      <code>{id}</code>
      <CopyButton text={id} />
    </span>
  );
}
