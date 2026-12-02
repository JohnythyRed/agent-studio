import { Compass } from "lucide-react";
import type { ReactNode } from "react";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";

export type GuideTopic =
  | "rooms"
  | "tasks"
  | "knowledge"
  | "approvals"
  | "notifications"
  | "tools";
const STEPS = 3;

/** An empty list: in a practice building a short guide what to do here, elsewhere just `children`. */
export function GuideEmpty({
  topic,
  children,
  action,
}: {
  topic: GuideTopic;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  if (user.building?.kind !== "training") return <>{children}</>;
  return (
    <div className="card guide-empty">
      <div className="row">
        <Compass size={18} />
        <strong>{t(`guide.${topic}.title` as I18nKey)}</strong>
      </div>
      <p className="small-text" style={{ margin: 0 }}>
        {t(`guide.${topic}.intro` as I18nKey)}
      </p>
      <ol>
        {Array.from({ length: STEPS }, (_, i) => (
          <li key={i}>{t(`guide.${topic}.${i + 1}` as I18nKey)}</li>
        ))}
      </ol>
      {action && <div className="row wrap">{action}</div>}
    </div>
  );
}
