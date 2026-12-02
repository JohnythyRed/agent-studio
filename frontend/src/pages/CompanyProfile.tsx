import { Building2, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Field, useToast } from "../components/ui";
import {
  api,
  type CompanyField,
  type CompanyProfileInfo,
  type CompanyValue,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { useI18n } from "../lib/i18n";

type Profile = Record<string, Record<string, CompanyValue>>;

/** The client's company profile: filled in once, read by every business room (backend company.py). */
export default function CompanyProfilePage() {
  const { t } = useI18n();
  const { can } = useAuth();
  const mayEdit = can("settings", "edit");
  const toast = useToast();
  const [info, setInfo] = useState<CompanyProfileInfo | null>(null);
  const [profile, setProfile] = useState<Profile>({});
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    api.company.get().then((i) => {
      setInfo(i);
      setProfile(i.profile);
    });
  }, []);

  if (!info) return null;

  const set = (section: string, field: string, value: CompanyValue) => {
    setProfile((p) => ({
      ...p,
      [section]: { ...(p[section] || {}), [field]: value },
    }));
    setDirty(true);
  };

  const save = async () => {
    try {
      const i = await api.company.save(profile);
      setInfo(i);
      setProfile(i.profile);
      setDirty(false);
      toast.ok(t("common.saved"));
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="row">
            <Building2 size={22} /> {t("company.title")}
          </h1>
          <p className="field-hint">{t("company.hint")}</p>
        </div>
        {mayEdit && (
          <button className="primary" disabled={!dirty} onClick={save}>
            {t("common.save")}
          </button>
        )}
      </div>
      <div className="notice">{info.summary}</div>
      <fieldset disabled={!mayEdit} className="plain-fieldset stack">
        {info.schema.map((section) => (
          <div className="card stack" key={section.id}>
            <h2>{section.label}</h2>
            <div className="grid-2">
              {section.fields.map((f) => (
                <div
                  key={f.id}
                  style={
                    f.type === "table" || f.type === "longtext"
                      ? { gridColumn: "1 / -1" }
                      : undefined
                  }
                >
                  <FieldInput
                    field={f}
                    value={profile[section.id]?.[f.id]}
                    onChange={(v) => set(section.id, f.id, v)}
                  />
                </div>
              ))}
            </div>
          </div>
        ))}
      </fieldset>
      {mayEdit && dirty && (
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="primary" onClick={save}>
            {t("common.save")}
          </button>
        </div>
      )}
    </div>
  );
}

function FieldInput({
  field,
  value,
  onChange,
}: {
  field: CompanyField;
  value: CompanyValue | undefined;
  onChange: (v: CompanyValue) => void;
}) {
  const { t } = useI18n();
  if (field.type === "table") {
    const rows = (Array.isArray(value) ? value : []) as Record<
      string,
      string | number
    >[];
    const cols = field.columns || [];
    const setCell = (i: number, col: string, v: string) =>
      onChange(rows.map((r, j) => (j === i ? { ...r, [col]: v } : r)));
    return (
      <Field label={field.label} hint={field.hint}>
        <div style={{ overflowX: "auto" }}>
          <table className="table">
            <thead>
              <tr>
                {cols.map((c) => (
                  <th key={c.id} title={c.hint}>
                    {c.label}
                  </th>
                ))}
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  {cols.map((c) => (
                    <td key={c.id}>
                      <input
                        value={r[c.id] ?? ""}
                        inputMode={c.type === "number" ? "decimal" : undefined}
                        placeholder={c.hint}
                        onChange={(e) => setCell(i, c.id, e.target.value)}
                      />
                    </td>
                  ))}
                  <td>
                    <button
                      type="button"
                      className="small danger"
                      title={t("common.delete")}
                      onClick={() => onChange(rows.filter((_, j) => j !== i))}
                    >
                      <Trash2 size={13} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <button
          type="button"
          className="small"
          style={{ alignSelf: "flex-start" }}
          onClick={() => onChange([...rows, {}])}
        >
          <Plus size={13} /> {t("company.addRow")}
        </button>
      </Field>
    );
  }
  if (field.type === "list") {
    const items = Array.isArray(value) ? (value as string[]) : [];
    return (
      <Field label={field.label} hint={field.hint || t("company.listHint")}>
        <input
          defaultValue={items.join(", ")}
          onBlur={(e) =>
            onChange(
              e.target.value
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
            )
          }
        />
      </Field>
    );
  }
  if (field.type === "longtext")
    return (
      <Field label={field.label} hint={field.hint}>
        <textarea
          rows={3}
          value={(value as string) ?? ""}
          onChange={(e) => onChange(e.target.value)}
        />
      </Field>
    );
  return (
    <Field label={field.label} hint={field.hint}>
      <input
        value={(value as string | number) ?? ""}
        inputMode={field.type === "number" ? "decimal" : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  );
}
