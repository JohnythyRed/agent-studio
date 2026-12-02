import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type UsageBreakdown } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { formatCost, formatTokens } from "./ui";

/** Tables of spending by agent, model and routing role. */
export function CostTables({
  data,
  showRoom,
}: {
  data: UsageBreakdown;
  showRoom?: boolean;
}) {
  const { t } = useI18n();
  if (!data.by_agent.length)
    return <div className="muted small-text">{t("costs.none")}</div>;
  const cols = (
    <>
      <th>{t("costs.calls")}</th>
      <th>{t("run.tokens")}</th>
      <th>{t("run.cost")}</th>
    </>
  );
  const nums = (r: { calls: number; tokens: number; cost_usd: number }) => (
    <>
      <td>{r.calls}</td>
      <td>{formatTokens(r.tokens)}</td>
      <td>{formatCost(r.cost_usd)}</td>
    </>
  );
  return (
    <div className="cost-tables">
      <table>
        <thead>
          <tr>
            <th>{t("costs.agent")}</th>
            {showRoom && <th>{t("floors.roomColumn")}</th>}
            {cols}
          </tr>
        </thead>
        <tbody>
          {data.by_agent.map((r, i) => (
            <tr key={i}>
              <td>{r.agent_name || "—"}</td>
              {showRoom && <td className="muted">{r.room_name}</td>}
              {nums(r)}
            </tr>
          ))}
        </tbody>
      </table>
      <table>
        <thead>
          <tr>
            <th>{t("costs.model")}</th>
            {cols}
          </tr>
        </thead>
        <tbody>
          {data.by_model.map((r, i) => (
            <tr key={i}>
              <td>
                {r.model || "—"}{" "}
                <span className="muted small-text">{r.provider}</span>
              </td>
              {nums(r)}
            </tr>
          ))}
        </tbody>
      </table>
      {data.by_role.some((r) => r.role !== "main") && (
        <table>
          <thead>
            <tr>
              <th>{t("costs.role")}</th>
              {cols}
            </tr>
          </thead>
          <tbody>
            {data.by_role.map((r) => (
              <tr key={r.role}>
                <td>{t(`costs.role.${r.role}` as I18nKey)}</td>
                {nums(r)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function RunCosts({ runId }: { runId: string }) {
  const [data, setData] = useState<UsageBreakdown | null>(null);
  useEffect(() => {
    api.runs
      .usage(runId)
      .then(setData)
      .catch(() => setData({ by_agent: [], by_model: [], by_role: [] }));
  }, [runId]);
  if (!data) return <Loader2 size={14} className="spin" />;
  return (
    <div className="card run-costs">
      <CostTables data={data} />
    </div>
  );
}
