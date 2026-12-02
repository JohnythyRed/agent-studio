import { Check, ExternalLink, Mail, Send, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { GuideEmpty } from "./GuideEmpty";
import { useToast } from "./ui";
import { api, type Proposal, type ProposalList } from "../lib/api";
import { useI18n } from "../lib/i18n";

const FILTERS = ["pending", "failed", "sent,approved", "rejected"] as const;

/** The approval queue: what agents want to send out (backend proposals.py). Nothing leaves before you approve. */
export default function ProposalsQueue({
  onCount,
}: {
  onCount: (n: number) => void;
}) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("pending");
  const [data, setData] = useState<ProposalList | null>(null);

  const load = useCallback(() => {
    api.proposals.list(filter).then((d) => {
      setData(d);
      onCount((d.counts.pending || 0) + (d.counts.failed || 0));
    });
  }, [filter, onCount]);
  useEffect(load, [load]);

  if (!data) return null;
  return (
    <div className="stack">
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        <div className="segmented">
          {FILTERS.map((f) => (
            <button
              key={f}
              className={filter === f ? "active" : ""}
              onClick={() => setFilter(f)}
            >
              {t(`proposals.f.${f}` as never)}
              {f !== "sent,approved" && (data.counts[f] || 0) > 0 && (
                <span className="count">{data.counts[f]}</span>
              )}
            </button>
          ))}
        </div>
        <span className="field-hint">
          {t("proposals.limit", {
            sent: data.sent_today,
            limit: data.daily_limit,
          })}
        </span>
      </div>
      {data.items.length === 0 ? (
        <GuideEmpty topic="approvals">
          <div
            className="card stack"
            style={{ alignItems: "center", textAlign: "center" }}
          >
            <Send size={26} />
            <strong>{t("proposals.empty")}</strong>
            <span className="field-hint">{t("proposals.emptyHint")}</span>
          </div>
        </GuideEmpty>
      ) : (
        data.items.map((p) => <ProposalCard key={p.id} p={p} onDone={load} />)
      )}
    </div>
  );
}

function ProposalCard({ p, onDone }: { p: Proposal; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [payload, setPayload] = useState<Record<string, unknown>>(p.payload);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const open = p.status === "pending" || p.status === "failed";

  const decide = async (approved: boolean) => {
    setBusy(true);
    try {
      const r = await api.proposals.decide(p.id, { approved, note, payload });
      if (r.status === "failed") toast.error(r.result);
      else toast.ok(t(`proposals.s.${r.status}` as never));
      onDone();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };

  const text = (key: string, rows = 1) => {
    const value = Array.isArray(payload[key])
      ? (payload[key] as string[]).join(", ")
      : String(payload[key] ?? "");
    const set = (v: string) =>
      setPayload({
        ...payload,
        [key]:
          key === "to"
            ? v
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean)
            : v,
      });
    return rows > 1 ? (
      <textarea
        rows={rows}
        value={value}
        disabled={!open}
        onChange={(e) => set(e.target.value)}
      />
    ) : (
      <input
        value={value}
        disabled={!open}
        onChange={(e) => set(e.target.value)}
      />
    );
  };

  return (
    <div className="card stack">
      <div
        className="row"
        style={{ justifyContent: "space-between", flexWrap: "wrap" }}
      >
        <strong className="row">
          {p.kind === "email" && <Mail size={15} />} {p.title}
        </strong>
        <span className="field-hint">
          {t(`proposals.k.${p.kind}` as never)} ·{" "}
          <Link to={`/rooms/${p.room_id}`}>{p.room_name}</Link>
          {p.agent_name && ` · ${p.agent_name}`} ·{" "}
          {new Date(p.created_at).toLocaleString()}
          {p.record?.key && ` · ${p.record.table}: ${p.record.key}`}
        </span>
      </div>
      {p.kind === "email" ? (
        <div className="stack" style={{ gap: 6 }}>
          <label className="field">
            {t("proposals.to")}
            {text("to")}
          </label>
          <label className="field">
            {t("proposals.subject")}
            {text("subject")}
          </label>
          <label className="field">
            {t("proposals.body")}
            {text("body", 8)}
          </label>
          {open && <span className="field-hint">{t("proposals.optOut")}</span>}
        </div>
      ) : (
        <div className="stack" style={{ gap: 6 }}>
          {Object.keys(payload).map((k) => (
            <label className="field" key={k}>
              {k}
              {typeof payload[k] === "string" ||
              typeof payload[k] === "number" ? (
                text(k, String(payload[k]).length > 80 ? 5 : 1)
              ) : (
                <pre className="code" style={{ whiteSpace: "pre-wrap" }}>
                  {JSON.stringify(payload[k], null, 1)}
                </pre>
              )}
            </label>
          ))}
        </div>
      )}
      {p.sources.length > 0 && (
        <div className="field-hint">
          {t("proposals.sources")}:{" "}
          {p.sources.map((s, i) => (
            <a
              key={i}
              href={s.url}
              target="_blank"
              rel="noreferrer"
              style={{ marginRight: 10 }}
            >
              <ExternalLink size={11} /> {s.title || s.url}
            </a>
          ))}
        </div>
      )}
      {p.result && (
        <div className={p.status === "failed" ? "notice error" : "notice"}>
          {p.result}
        </div>
      )}
      {p.note && !open && (
        <div className="field-hint">
          {t("proposals.note")}: {p.note}
        </div>
      )}
      {open ? (
        <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
          <input
            style={{ flex: 1, minWidth: 200 }}
            placeholder={t("proposals.notePlaceholder")}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <button
            className="danger"
            disabled={busy}
            onClick={() => decide(false)}
          >
            <X size={14} /> {t("proposals.reject")}
          </button>
          <button
            className="primary"
            disabled={busy}
            onClick={() => decide(true)}
          >
            <Check size={14} />{" "}
            {p.kind === "email"
              ? t("proposals.approveSend")
              : t("proposals.approve")}
          </button>
        </div>
      ) : (
        <span className="field-hint">
          {t(`proposals.s.${p.status}` as never)}
        </span>
      )}
    </div>
  );
}
