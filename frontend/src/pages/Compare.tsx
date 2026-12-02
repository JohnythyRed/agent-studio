import { Columns2, ExternalLink, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { RunFiles } from "../components/FilePreview";
import { Stars } from "../components/RunActions";
import { Markdown, StatusBadge, formatCost, formatTokens, useToast } from "../components/ui";
import { api, type CompareItem } from "../lib/api";
import { useCompareTray } from "../lib/compare";
import { useI18n } from "../lib/i18n";

function formatDuration(s: number | null) {
  if (s === null) return "—";
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

export default function ComparePage() {
  const { t } = useI18n();
  const toast = useToast();
  const tray = useCompareTray();
  const [params] = useSearchParams();
  // ?ids=a,b makes a comparison linkable; otherwise the tray is used.
  const fromUrl = params.get("ids")?.split(",").filter(Boolean);
  const ids = fromUrl?.length ? fromUrl : tray.ids;
  const key = ids.join(",");
  const [items, setItems] = useState<CompareItem[] | null>(null);

  useEffect(() => {
    if (!key) return setItems([]);
    api.compare(key.split(",")).then(setItems).catch(toast.error);
  }, [key, toast.error]);

  const best = (pick: (i: CompareItem) => number | null, lower: boolean) => {
    const values = (items ?? []).map(pick).filter((v): v is number => v !== null);
    if (values.length < 2) return null;
    const target = lower ? Math.min(...values) : Math.max(...values);
    return values.filter((v) => v === target).length === values.length ? null : target;
  };
  const cheapest = best((i) => i.run.cost_usd, true);
  const fastest = best((i) => i.duration_s, true);
  const topRated = best((i) => i.run.rating ?? null, false);

  const rate = async (item: CompareItem, rating: number | null) => {
    try {
      const run = await api.runs.rate(item.run.id, rating, item.run.rating_comment ?? "");
      setItems((list) => list?.map((x) => (x.run.id === run.id ? { ...x, run } : x)) ?? null);
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="page wide-page">
      <div className="page-header">
        <div>
          <h1 className="row">
            <Columns2 size={22} /> {t("compare.title")}
          </h1>
          <p className="subtitle">{t("compare.subtitle")}</p>
        </div>
        {!fromUrl?.length && tray.ids.length > 0 && (
          <button onClick={tray.clear}>{t("compare.clear")}</button>
        )}
      </div>
      {items && items.length === 0 && <div className="empty">{t("compare.empty")}</div>}
      {items && items.length > 0 && (
        <div className="compare-grid" style={{ gridTemplateColumns: `repeat(${items.length}, minmax(300px, 1fr))` }}>
          {items.map((item) => (
            <div key={item.run.id} className="card compare-col">
              <div className="row">
                <strong>{item.room?.name ?? "?"}</strong>
                {item.run.rerun_of && <span className="badge">↻</span>}
                <div className="spacer" />
                <Link to={`/rooms/${item.run.room_id}/c/${item.run.conversation_id}`} title={t("compare.openRun")}>
                  <ExternalLink size={14} />
                </Link>
                {!fromUrl?.length && (
                  <button className="ghost icon" onClick={() => tray.remove(item.run.id)} title={t("compare.remove")}>
                    <X size={14} />
                  </button>
                )}
              </div>
              <div className="muted small-text">{new Date(item.run.started_at).toLocaleString()}</div>
              <dl className="compare-stats">
                <dt>{t("compare.status")}</dt>
                <dd>
                  <StatusBadge status={item.run.status} />
                </dd>
                <dt>{t("compare.rating")}</dt>
                <dd>
                  <Stars value={item.run.rating ?? null} onChange={(v) => rate(item, v)} size={15} />
                  {topRated !== null && item.run.rating === topRated && <span className="badge ok">{t("compare.best")}</span>}
                </dd>
                <dt>{t("run.cost")}</dt>
                <dd>
                  {formatCost(item.run.cost_usd)}
                  {cheapest !== null && item.run.cost_usd === cheapest && <span className="badge ok">{t("compare.cheapest")}</span>}
                </dd>
                <dt>{t("run.tokens")}</dt>
                <dd>{formatTokens(item.run.input_tokens + item.run.output_tokens)}</dd>
                <dt>{t("compare.duration")}</dt>
                <dd>
                  {formatDuration(item.duration_s)}
                  {fastest !== null && item.duration_s === fastest && <span className="badge ok">{t("compare.fastest")}</span>}
                </dd>
                <dt>{t("compare.models")}</dt>
                <dd>{item.by_model.map((m) => m.model).join(", ") || "—"}</dd>
                <dt>{t("compare.agents")}</dt>
                <dd>
                  {item.by_agent
                    .map((a) => {
                      const v = a.agent_id ? item.run.agent_versions?.[a.agent_id] : undefined;
                      return v ? `${a.agent_name} v${v}` : a.agent_name;
                    })
                    .join(", ") || "—"}
                </dd>
              </dl>
              {item.run.rating_comment && <div className="muted small-text">„{item.run.rating_comment}“</div>}
              <details>
                <summary className="muted small-text">{t("compare.question")}</summary>
                <div className="small-text" style={{ whiteSpace: "pre-wrap" }}>
                  {item.question}
                </div>
              </details>
              <div className="compare-answer">
                {item.answer ? <Markdown text={item.answer} /> : <div className="muted">{item.run.error ?? "—"}</div>}
              </div>
              <RunFiles roomId={item.run.room_id} files={item.run.files ?? []} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
