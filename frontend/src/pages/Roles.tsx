import { Pencil, Plus, ShieldCheck, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Field, Modal, NullableNumber, Switch, useToast } from "../components/ui";
import { api, type Area, type AreaInfo, type Level, type RoleInput, type RoleRow, type Rule } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n, type I18nKey } from "../lib/i18n";

type Item = { id: string; name: string };

/** The built-in role of end users of the simple chat: its rooms can be picked, it stays chat-only. */
const USER_ROLE = "user";

/** Items a rule can pick from, per area (only what you can see yourself). */
async function loadItems(area: Area): Promise<Item[]> {
  switch (area) {
    case "rooms":
      return (await api.rooms.list()).map((r) => ({ id: r.id, name: r.name }));
    case "knowledge":
      return (await api.kb.list()).map((k) => ({ id: k.id, name: k.name }));
    case "mcp":
      return (await api.mcp.list()).map((m) => ({ id: m.id, name: m.name }));
    case "credentials":
      return (await api.credentials.list())
        .filter((c) => c.room_id === null)
        .map((c) => ({ id: c.id, name: `${c.label} (${c.provider})` }));
    case "users":
    case "user_tokens":
      return (await api.users.list()).map((u) => ({ id: u.id, name: u.username }));
    case "roles":
      return (await api.roles.list()).map((r) => ({ id: r.id, name: r.name }));
    default:
      return [];
  }
}

export default function RolesPage() {
  const { t, pick } = useI18n();
  const { can } = useAuth();
  const toast = useToast();
  const [roles, setRoles] = useState<RoleRow[] | null>(null);
  const [areas, setAreas] = useState<AreaInfo[]>([]);
  const [editing, setEditing] = useState<RoleRow | "new" | null>(null);

  const load = useCallback(() => api.roles.list().then(setRoles).catch(toast.error), [toast.error]);
  useEffect(() => {
    load();
    api.auth.areas().then(setAreas).catch(() => {});
  }, [load]);

  const areaLabel = (a: Area) => pick(areas.find((x) => x.area === a)?.label) || a;

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1>{t("roles.title")}</h1>
          <p className="subtitle">{t("roles.subtitle")}</p>
        </div>
        {can("roles", "edit") && (
          <button className="primary" onClick={() => setEditing("new")}>
            <Plus size={16} /> {t("roles.new")}
          </button>
        )}
      </div>
      <div className="card-grid">
        {roles?.map((r) => (
          <div key={r.id} className="card stack" style={{ gap: 8 }}>
            <div className="row">
              {r.is_admin && <ShieldCheck size={16} style={{ color: "var(--accent)" }} />}
              <strong>{r.name}</strong>
              <span className="muted small-text">{t("roles.users", { n: r.users })}</span>
              <div className="spacer" />
              {r.chat_only && <span className="badge accent">{t("roles.chatOnlyBadge")}</span>}
              {(!r.builtin || r.id === USER_ROLE) && can("roles", "edit", r.id) && (
                <button className="ghost icon" onClick={() => setEditing(r)} title={t("common.edit")}>
                  <Pencil size={14} />
                </button>
              )}
            </div>
            {r.description && <div className="muted small-text">{r.description}</div>}
            {r.is_admin ? (
              <>
                <div className="small-text">{t("roles.everything")}</div>
                {/* The administrator has every area at its highest level, for all items. */}
                <ul className="rule-list">
                  {areas.map((a) => (
                    <li key={a.area}>
                      <strong>{pick(a.label)}</strong> · {t("roles.scopeAll")} ·{" "}
                      {t(`roles.level.${a.levels[a.levels.length - 1]}` as I18nKey)}
                    </li>
                  ))}
                </ul>
              </>
            ) : r.rules.length === 0 ? (
              <div className="small-text muted">{t("roles.nothing")}</div>
            ) : (
              <ul className="rule-list">
                {r.rules.map((rule, i) => (
                  <li key={i}>
                    <strong>{areaLabel(rule.area)}</strong> ·{" "}
                    {rule.scope === "all" ? t("roles.scopeAll") : t("roles.scopeCount", { n: rule.ids.length })} ·{" "}
                    {t(`roles.level.${rule.level}` as I18nKey)}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </div>
      {editing && (
        <RoleEditor
          role={editing === "new" ? null : editing}
          areas={areas}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      )}
    </div>
  );
}

function RoleEditor({
  role,
  areas,
  onClose,
  onSaved,
}: {
  role: RoleRow | null;
  areas: AreaInfo[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t, pick } = useI18n();
  const toast = useToast();
  const [draft, setDraft] = useState<RoleInput>(() =>
    role
      ? {
          name: role.name,
          description: role.description,
          rules: role.rules,
          limits: role.limits ?? {},
          chat_only: role.chat_only,
        }
      : { name: "", description: "", rules: [], limits: {}, chat_only: false },
  );
  const [items, setItems] = useState<Partial<Record<Area, Item[]>>>({});
  const set = (p: Partial<RoleInput>) => setDraft((d) => ({ ...d, ...p }));
  const setRule = (i: number, p: Partial<Rule>) =>
    set({ rules: draft.rules.map((r, j) => (j === i ? { ...r, ...p } : r)) });

  // Item lists for the areas that use "selected".
  useEffect(() => {
    for (const r of draft.rules) {
      if (r.scope === "selected" && !items[r.area]) {
        setItems((m) => ({ ...m, [r.area]: [] }));
        loadItems(r.area)
          .then((list) => setItems((m) => ({ ...m, [r.area]: list })))
          .catch(() => {});
      }
    }
  }, [draft.rules, items]);

  const addRule = () => {
    const first = areas[0];
    if (first) set({ rules: [...draft.rules, { area: first.area, scope: "all", ids: [], level: first.levels[0] }] });
  };

  const save = async () => {
    try {
      if (role) await api.roles.update(role.id, draft);
      else await api.roles.create(draft);
      onSaved();
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <Modal
      wide
      title={role ? role.name : t("roles.new")}
      onClose={onClose}
      footer={
        <>
          {role && !role.builtin && (
            <button
              className="danger"
              style={{ marginRight: "auto" }}
              disabled={role.users > 0}
              title={role.users > 0 ? t("roles.inUse") : undefined}
              onClick={async () => {
                if (!confirm(t("common.confirmDelete", { name: role.name }))) return;
                try {
                  await api.roles.remove(role.id);
                  onSaved();
                } catch (e) {
                  toast.error(e);
                }
              }}
            >
              <Trash2 size={15} /> {t("common.delete")}
            </button>
          )}
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button className="primary" onClick={save} disabled={!draft.name.trim()}>
            {role ? t("common.save") : t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="grid-2">
          <Field label={t("common.name")}>
            <input autoFocus value={draft.name} onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <Field label={t("common.description")}>
            <input value={draft.description} onChange={(e) => set({ description: e.target.value })} />
          </Field>
        </div>

        <div>
          <Switch
            checked={!!draft.chat_only}
            disabled={role?.id === USER_ROLE}
            label={t("roles.chatOnly")}
            onChange={(v) => set({ chat_only: v })}
          />
          <p className="field-hint">{t("roles.chatOnlyHint")}</p>
        </div>

        <div>
          <h3 style={{ marginBottom: 4 }}>{t("roles.rules")}</h3>
          <p className="field-hint" style={{ marginTop: 0 }}>
            {t("roles.rulesHint")}
          </p>
          <div className="stack" style={{ gap: 8 }}>
            {draft.rules.map((r, i) => {
              const info = areas.find((a) => a.area === r.area);
              return (
                <div key={i} className="rule-row">
                  <select
                    value={r.area}
                    onChange={(e) => {
                      const next = areas.find((a) => a.area === e.target.value)!;
                      setRule(i, {
                        area: next.area,
                        scope: next.itemized ? r.scope : "all",
                        ids: [],
                        level: next.levels.includes(r.level) ? r.level : next.levels[0],
                      });
                    }}
                  >
                    {areas.map((a) => (
                      <option key={a.area} value={a.area}>
                        {pick(a.label)}
                      </option>
                    ))}
                  </select>
                  <select
                    value={r.scope}
                    disabled={!info?.itemized}
                    onChange={(e) => setRule(i, { scope: e.target.value as Rule["scope"], ids: [] })}
                  >
                    <option value="all">{t("roles.scopeAll")}</option>
                    {info?.itemized && <option value="selected">{t("roles.scopeSelected")}</option>}
                  </select>
                  <select value={r.level} onChange={(e) => setRule(i, { level: e.target.value as Level })}>
                    {info?.levels.map((l) => (
                      <option key={l} value={l}>
                        {t(`roles.level.${l}` as I18nKey)}
                      </option>
                    ))}
                  </select>
                  <button className="ghost icon" onClick={() => set({ rules: draft.rules.filter((_, j) => j !== i) })}>
                    <X size={15} />
                  </button>
                  {r.scope === "selected" && (
                    <div className="rule-items">
                      {(items[r.area] ?? []).length === 0 && <span className="muted small-text">{t("roles.noItems")}</span>}
                      {(items[r.area] ?? []).map((it) => (
                        <label key={it.id} className="check">
                          <input
                            type="checkbox"
                            checked={r.ids.includes(it.id)}
                            onChange={(e) =>
                              setRule(i, { ids: e.target.checked ? [...r.ids, it.id] : r.ids.filter((x) => x !== it.id) })
                            }
                          />
                          {it.name}
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
            <div>
              <button onClick={addRule}>
                <Plus size={15} /> {t("roles.addRule")}
              </button>
            </div>
          </div>
          <p className="field-hint">{t("roles.levelsHint")}</p>
        </div>

        <div>
          <h3>{t("roles.limits")}</h3>
          <div className="grid-2">
            <Field label={t("users.monthlyCost")} hint={t("roles.limitsHint")}>
              <NullableNumber
                min={0}
                step={1}
                placeholder={t("roles.noLimit")}
                value={draft.limits.monthly_cost_usd}
                onChange={(v) => set({ limits: { ...draft.limits, monthly_cost_usd: v } })}
              />
            </Field>
            <Field label={t("users.monthlyTokens")}>
              <NullableNumber
                min={0}
                step={10000}
                placeholder={t("roles.noLimit")}
                value={draft.limits.monthly_tokens}
                onChange={(v) => set({ limits: { ...draft.limits, monthly_tokens: v } })}
              />
            </Field>
          </div>
        </div>
      </div>
    </Modal>
  );
}
