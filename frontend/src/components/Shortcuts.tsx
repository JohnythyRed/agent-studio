import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Modal } from "./ui";

// "g" then a letter: go to a section.
const GO: Record<string, { path: string; label: I18nKey }> = {
  h: { path: "/", label: "nav.dashboard" },
  r: { path: "/rooms", label: "nav.rooms" },
  t: { path: "/tasks", label: "nav.tasks" },
  k: { path: "/knowledge", label: "nav.knowledge" },
  p: { path: "/prompts", label: "nav.prompts" },
  n: { path: "/notifications", label: "nav.notifications" },
  s: { path: "/stats", label: "nav.stats" },
  a: { path: "/trash", label: "nav.trash" },
  c: { path: "/settings", label: "nav.settings" },
};

const typing = (el: EventTarget | null) =>
  el instanceof HTMLElement &&
  (el.isContentEditable ||
    ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));

/** Keyboard shortcuts for the whole app; "?" shows them. */
export function Shortcuts() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const pending = useRef<number | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return;
      if (e.key === "?") {
        e.preventDefault();
        setOpen((o) => !o);
        return;
      }
      if (e.key === "/") {
        e.preventDefault();
        navigate("/search");
        return;
      }
      if (pending.current !== null) {
        window.clearTimeout(pending.current);
        pending.current = null;
        const target = GO[e.key.toLowerCase()];
        if (target) {
          e.preventDefault();
          navigate(target.path);
          setOpen(false);
        }
        return;
      }
      if (e.key === "g")
        pending.current = window.setTimeout(
          () => (pending.current = null),
          1200,
        );
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);
  if (!open) return null;
  return (
    <Modal title={t("shortcuts.title")} onClose={() => setOpen(false)}>
      <table className="shortcuts">
        <tbody>
          <tr>
            <td>
              <kbd>?</kbd>
            </td>
            <td>{t("shortcuts.help")}</td>
          </tr>
          <tr>
            <td>
              <kbd>Ctrl</kbd> + <kbd>K</kbd>
            </td>
            <td>{t("shortcuts.palette")}</td>
          </tr>
          <tr>
            <td>
              <kbd>Ctrl</kbd> + <kbd>{"\\"}</kbd>
            </td>
            <td>{t("shortcuts.split")}</td>
          </tr>
          <tr>
            <td>
              <kbd>/</kbd>
            </td>
            <td>{t("shortcuts.search")}</td>
          </tr>
          <tr>
            <td>
              <kbd>Enter</kbd> · <kbd>Shift</kbd> + <kbd>Enter</kbd>
            </td>
            <td>{t("shortcuts.send")}</td>
          </tr>
          <tr>
            <td>
              <kbd>Esc</kbd>
            </td>
            <td>{t("shortcuts.close")}</td>
          </tr>
          {Object.entries(GO).map(([key, target]) => (
            <tr key={key}>
              <td>
                <kbd>g</kbd> <kbd>{key}</kbd>
              </td>
              <td>{t("shortcuts.go", { where: t(target.label) })}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Modal>
  );
}
