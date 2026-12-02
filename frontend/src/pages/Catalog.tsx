import {
  Download,
  Eye,
  LayoutTemplate,
  ScrollText,
  Trash2,
  Wrench,
} from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Markdown, useToast } from "../components/ui";
import { api, type CatalogItem, type CatalogKind } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";

const ICON: Record<CatalogKind, ReactNode> = {
  template: <LayoutTemplate size={15} />,
  prompt: <ScrollText size={15} />,
  custom_tool: <Wrench size={15} />,
};
// Where a copy lands in this building.
const TARGET: Record<CatalogKind, string> = {
  template: "/rooms",
  prompt: "/prompts",
  custom_tool: "/tools",
};

/** Shared catalog: templates, prompts and tools published by alpha administrators, copied into this building. */
export default function CatalogPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { user } = useAuth();
  const [items, setItems] = useState<CatalogItem[] | null>(null);
  const [kind, setKind] = useState<CatalogKind | "">("");
  const [preview, setPreview] = useState<
    Record<string, Record<string, unknown>>
  >({});
  const [done, setDone] = useState<Record<string, string>>({});
  const load = useCallback(
    () => api.catalog.list().then(setItems).catch(toast.error),
    [toast],
  );
  useEffect(() => {
    load();
  }, [load]);
  if (items === null) return null;
  const shown = items.filter((i) => !kind || i.kind === kind);

  const install = async (item: CatalogItem) => {
    try {
      const r = await api.catalog.install(item.id);
      setDone((d) => ({ ...d, [item.id]: r.name }));
      toast.ok(
        r.secret_names?.length
          ? t("catalog.installedSecrets", {
              name: r.name,
              secrets: r.secret_names.join(", "),
            })
          : t("catalog.installed", { name: r.name }),
      );
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="page wide-page">
      <h1>{t("catalog.title")}</h1>
      <p className="subtitle">
        {user.is_alpha ? t("catalog.subtitleAlpha") : t("catalog.subtitle")}
      </p>
      <div className="segmented" role="tablist" style={{ marginBottom: 16 }}>
        {(["", "template", "prompt", "custom_tool"] as const).map((k) => (
          <button
            key={k || "all"}
            className={kind === k ? "active" : ""}
            onClick={() => setKind(k)}
          >
            {t(k ? `catalog.kind.${k}` : "catalog.all")} (
            {items.filter((i) => !k || i.kind === k).length})
          </button>
        ))}
      </div>
      {shown.length === 0 && <div className="muted">{t("catalog.empty")}</div>}
      <div className="card-grid">
        {shown.map((item) => (
          <div key={item.id} className="card stack catalog-card">
            <div className="row">
              {ICON[item.kind]}
              <strong>{item.name}</strong>
              <div className="spacer" />
              <span className="badge">v{item.version}</span>
            </div>
            <span className="badge accent" style={{ alignSelf: "flex-start" }}>
              {t(`catalog.kind.${item.kind}`)}
            </span>
            {item.description && (
              <div className="small-text">{item.description}</div>
            )}
            <div className="small-text muted">
              {item.kind === "template" &&
                (item.summary.agents ?? []).join(", ")}
              {item.kind === "prompt" &&
                item.summary.category &&
                t("catalog.inCategory", { name: item.summary.category })}
              {item.kind === "custom_tool" &&
                [
                  item.summary.tool_kind?.toUpperCase(),
                  ...(item.summary.secret_names?.length
                    ? [
                        t("catalog.needsSecrets", {
                          secrets: item.summary.secret_names.join(", "),
                        }),
                      ]
                    : []),
                ].join(" · ")}
            </div>
            <div className="small-text muted">
              {t("catalog.from", {
                building: item.source_building_name,
                who: item.published_by_name || "—",
                date: new Date(item.updated_at).toLocaleDateString(lang),
              })}
            </div>
            {preview[item.id] && (
              <CatalogPreview item={item} data={preview[item.id]} />
            )}
            <div className="row wrap" style={{ marginTop: "auto" }}>
              {item.can_install && (
                <button className="primary small" onClick={() => install(item)}>
                  <Download size={14} /> {t("catalog.install")}
                </button>
              )}
              <button
                className="small"
                onClick={async () => {
                  if (preview[item.id]) {
                    setPreview(({ [item.id]: _, ...rest }) => rest);
                    return;
                  }
                  try {
                    const full = await api.catalog.get(item.id);
                    setPreview((p) => ({ ...p, [item.id]: full.data }));
                  } catch (e) {
                    toast.error(e);
                  }
                }}
              >
                <Eye size={14} /> {t("catalog.preview")}
              </button>
              {item.can_remove && (
                <button
                  className="ghost icon"
                  title={t("catalog.remove")}
                  onClick={async () => {
                    if (
                      !confirm(t("catalog.removeConfirm", { name: item.name }))
                    )
                      return;
                    try {
                      await api.catalog.remove(item.id);
                      load();
                    } catch (e) {
                      toast.error(e);
                    }
                  }}
                >
                  <Trash2 size={14} />
                </button>
              )}
            </div>
            {done[item.id] && (
              <div className="small-text">
                {t("catalog.copiedAs", { name: done[item.id] })}{" "}
                <Link to={TARGET[item.kind]}>{t("catalog.open")}</Link>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function CatalogPreview({
  item,
  data,
}: {
  item: CatalogItem;
  data: Record<string, unknown>;
}) {
  if (item.kind === "prompt")
    return (
      <div className="catalog-preview">
        <Markdown text={String(data.content ?? "")} />
      </div>
    );
  const body =
    item.kind === "template"
      ? (
          (
            data.template as
              | { agents?: { name?: string; description?: string }[] }
              | undefined
          )?.agents ?? []
        )
          .map(
            (a) => `• ${a.name}${a.description ? ` – ${a.description}` : ""}`,
          )
          .join("\n")
      : JSON.stringify({ params: data.params, config: data.config }, null, 2);
  return <pre className="catalog-preview">{body}</pre>;
}
