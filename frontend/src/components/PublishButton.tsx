import { Share2 } from "lucide-react";
import { api, type CatalogKind } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";
import { useToast } from "./ui";

/** "Publish to the shared catalog" – only for alpha administrators (other buildings can then copy it). */
export function PublishButton({
  kind,
  sourceId,
  className = "",
}: {
  kind: CatalogKind;
  sourceId: string;
  className?: string;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const { user } = useAuth();
  if (!user.is_alpha) return null;
  return (
    <button
      type="button"
      className={className}
      title={t("catalog.publishHint")}
      onClick={async () => {
        try {
          const item = await api.catalog.publish(kind, sourceId);
          toast.ok(
            t("catalog.published", { name: item.name, v: item.version }),
          );
        } catch (e) {
          toast.error(e);
        }
      }}
    >
      <Share2 size={14} /> {t("catalog.publish")}
    </button>
  );
}
