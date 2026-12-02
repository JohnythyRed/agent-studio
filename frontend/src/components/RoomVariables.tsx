import {
  Braces,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Plus,
  Trash2,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  api,
  type Room,
  type RoomVariable,
  type RoomVariableValue,
  type TaskPriority,
  type TaskTemplate,
  type TaskTemplateField,
  type TemplateFieldType,
} from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { Field, Modal, Switch, useToast } from "./ui";

const FIELD_TYPES: TemplateFieldType[] = [
  "text",
  "textarea",
  "number",
  "date",
  "select",
  "checkbox",
];
const PRIORITIES: TaskPriority[] = ["low", "normal", "high", "urgent"];

/** {{variables}} of a room: its own (editable) and what it inherits from parent rooms and built-ins. */
export function VariablesSection({
  roomId,
  variables,
  onChange,
}: {
  roomId?: string;
  variables: RoomVariable[];
  onChange: (v: RoomVariable[]) => void;
}) {
  const { t } = useI18n();
  const [inherited, setInherited] = useState<RoomVariableValue[]>([]);
  useEffect(() => {
    if (roomId)
      api.rooms
        .variables(roomId)
        .then(setInherited)
        .catch(() => {});
  }, [roomId]);
  const own = new Set(variables.map((v) => v.name));
  const other = inherited.filter(
    (v) => !own.has(v.name) && (v.builtin || v.room_id !== roomId),
  );
  const update = (i: number, p: Partial<RoomVariable>) =>
    onChange(variables.map((v, j) => (j === i ? { ...v, ...p } : v)));
  return (
    <div>
      <h3 className="row" style={{ margin: 0 }}>
        <Braces size={17} /> {t("vars.title")}
      </h3>
      <p className="field-hint">{t("vars.hint")}</p>
      <div className="stack" style={{ gap: 6 }}>
        {variables.map((v, i) => (
          <div key={i} className="var-row">
            <input
              className="mono"
              placeholder={t("vars.name")}
              value={v.name}
              onChange={(e) =>
                update(i, {
                  name: e.target.value.replace(/[^A-Za-z0-9_]/g, "_"),
                })
              }
            />
            <input
              placeholder={t("vars.value")}
              value={v.value}
              onChange={(e) => update(i, { value: e.target.value })}
            />
            <input
              placeholder={t("vars.note")}
              value={v.description ?? ""}
              onChange={(e) => update(i, { description: e.target.value })}
            />
            <button
              className="icon-btn"
              title={t("common.delete")}
              onClick={() => onChange(variables.filter((_, j) => j !== i))}
            >
              <Trash2 size={14} />
            </button>
          </div>
        ))}
        <div>
          <button
            onClick={() => onChange([...variables, { name: "", value: "" }])}
          >
            <Plus size={15} /> {t("vars.add")}
          </button>
        </div>
        {other.length > 0 && (
          <div className="var-inherited small-text">
            <div className="muted">{t("vars.inherited")}</div>
            {other.map((v) => (
              <div key={v.name} className="row" style={{ gap: 8 }}>
                <code>{`{{${v.name}}}`}</code>
                <span className="truncate">{v.value}</span>
                <span className="badge">
                  {v.builtin ? t("vars.builtin") : v.room_name}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/** Task templates of a room: a title and text with {{field}} placeholders, and the form that fills them in. */
export function TaskTemplatesSection({
  templates,
  onChange,
}: {
  templates: TaskTemplate[];
  onChange: (v: TaskTemplate[]) => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState<number | null>(null);
  const update = (i: number, p: Partial<TaskTemplate>) =>
    onChange(templates.map((x, j) => (j === i ? { ...x, ...p } : x)));
  return (
    <div>
      <h3 className="row" style={{ margin: 0 }}>
        <ClipboardList size={17} /> {t("ttpl.title")}
      </h3>
      <p className="field-hint">{t("ttpl.hint")}</p>
      <div className="stack" style={{ gap: 8 }}>
        {templates.map((tpl, i) => (
          <div key={tpl.id ?? i} className="ttpl-card">
            <div className="row" style={{ gap: 8 }}>
              <button
                className="icon-btn"
                onClick={() => setOpen(open === i ? null : i)}
              >
                {open === i ? (
                  <ChevronDown size={15} />
                ) : (
                  <ChevronRight size={15} />
                )}
              </button>
              <strong className="truncate" style={{ flex: 1 }}>
                {tpl.name || t("ttpl.unnamed")}
              </strong>
              <span className="muted small-text">
                {t("ttpl.fieldsCount", { count: tpl.fields.length })}
              </span>
              <button
                className="icon-btn"
                title={t("common.delete")}
                onClick={() => {
                  onChange(templates.filter((_, j) => j !== i));
                  setOpen(null);
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
            {open === i && (
              <TemplateEditor value={tpl} onChange={(p) => update(i, p)} />
            )}
          </div>
        ))}
        <div>
          <button
            onClick={() => {
              onChange([
                ...templates,
                {
                  name: "",
                  title: "",
                  body: "",
                  priority: "normal",
                  needs_review: true,
                  fields: [],
                },
              ]);
              setOpen(templates.length);
            }}
          >
            <Plus size={15} /> {t("ttpl.add")}
          </button>
        </div>
      </div>
    </div>
  );
}

function TemplateEditor({
  value,
  onChange,
}: {
  value: TaskTemplate;
  onChange: (p: Partial<TaskTemplate>) => void;
}) {
  const { t } = useI18n();
  const [labels, setLabels] = useState((value.labels ?? []).join(", "));
  const setField = (i: number, p: Partial<TaskTemplateField>) =>
    onChange({
      fields: value.fields.map((f, j) => (j === i ? { ...f, ...p } : f)),
    });
  return (
    <div className="stack" style={{ marginTop: 10 }}>
      <div className="grid-2">
        <Field label={t("ttpl.name")}>
          <input
            value={value.name}
            onChange={(e) => onChange({ name: e.target.value })}
          />
        </Field>
        <Field label={t("ttpl.description")}>
          <input
            value={value.description ?? ""}
            onChange={(e) => onChange({ description: e.target.value })}
          />
        </Field>
      </div>
      <Field label={t("ttpl.taskTitle")} hint={t("ttpl.taskTitleHint")}>
        <input
          value={value.title}
          onChange={(e) => onChange({ title: e.target.value })}
        />
      </Field>
      <Field label={t("ttpl.body")}>
        <textarea
          rows={4}
          value={value.body ?? ""}
          onChange={(e) => onChange({ body: e.target.value })}
        />
      </Field>
      <div className="grid-3">
        <Field label={t("tasks.field.priority")}>
          <select
            value={value.priority ?? "normal"}
            onChange={(e) =>
              onChange({ priority: e.target.value as TaskPriority })
            }
          >
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {t(`tasks.priority.${p}` as I18nKey)}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t("ttpl.dueIn")}>
          <input
            type="number"
            min={0}
            max={3650}
            placeholder="–"
            value={value.due_in_days ?? ""}
            onChange={(e) =>
              onChange({
                due_in_days:
                  e.target.value === "" ? null : Number(e.target.value),
              })
            }
          />
        </Field>
        <Field label={t("tasks.field.labels")}>
          <input
            value={labels}
            onChange={(e) => {
              setLabels(e.target.value);
              onChange({
                labels: e.target.value
                  .split(",")
                  .map((x) => x.trim())
                  .filter(Boolean),
              });
            }}
          />
        </Field>
      </div>
      <Switch
        checked={value.needs_review !== false}
        onChange={(v) => onChange({ needs_review: v })}
        label={t("tasks.field.needsReview")}
      />
      <div>
        <div className="muted small-text" style={{ marginBottom: 6 }}>
          {t("ttpl.fields")}
        </div>
        <div className="stack" style={{ gap: 6 }}>
          {value.fields.map((f, i) => (
            <div key={i} className="ttpl-field">
              <input
                className="mono"
                placeholder={t("ttpl.key")}
                value={f.key}
                onChange={(e) =>
                  setField(i, {
                    key: e.target.value.replace(/[^A-Za-z0-9_]/g, "_"),
                  })
                }
              />
              <input
                placeholder={t("ttpl.label")}
                value={f.label}
                onChange={(e) => setField(i, { label: e.target.value })}
              />
              <select
                value={f.type}
                onChange={(e) =>
                  setField(i, { type: e.target.value as TemplateFieldType })
                }
              >
                {FIELD_TYPES.map((x) => (
                  <option key={x} value={x}>
                    {t(`ttpl.type.${x}` as I18nKey)}
                  </option>
                ))}
              </select>
              {f.type === "select" ? (
                <input
                  placeholder={t("ttpl.options")}
                  value={(f.options ?? []).join(", ")}
                  onChange={(e) =>
                    setField(i, {
                      options: e.target.value
                        .split(",")
                        .map((x) => x.trimStart()),
                    })
                  }
                />
              ) : (
                <input
                  placeholder={t("ttpl.default")}
                  value={f.default ?? ""}
                  onChange={(e) => setField(i, { default: e.target.value })}
                />
              )}
              <label className="check small-text">
                <input
                  type="checkbox"
                  checked={!!f.required}
                  onChange={(e) => setField(i, { required: e.target.checked })}
                />
                {t("ttpl.required")}
              </label>
              <button
                className="icon-btn"
                title={t("common.delete")}
                onClick={() =>
                  onChange({ fields: value.fields.filter((_, j) => j !== i) })
                }
              >
                <Trash2 size={14} />
              </button>
            </div>
          ))}
          <div>
            <button
              onClick={() =>
                onChange({
                  fields: [
                    ...value.fields,
                    {
                      key: `field_${value.fields.length + 1}`,
                      label: "",
                      type: "text",
                      required: false,
                    },
                  ],
                })
              }
            >
              <Plus size={15} /> {t("ttpl.addField")}
            </button>
          </div>
        </div>
        {value.fields.length > 0 && (
          <p className="field-hint">
            {t("ttpl.useFields")}{" "}
            {value.fields.map((f) => (
              <code
                key={f.key}
                style={{ marginRight: 6 }}
              >{`{{${f.key}}}`}</code>
            ))}
          </p>
        )}
      </div>
    </div>
  );
}

export function roomTemplates(room: Room | undefined): TaskTemplate[] {
  const list = (room?.config?.task_templates ?? []) as TaskTemplate[];
  return Array.isArray(list) ? list.filter((x) => x.id) : [];
}

/** A new task from a room's template: pick the template, fill in its form. */
export function TemplateTaskDialog({
  rooms,
  defaultRoom,
  onClose,
  onSaved,
}: {
  rooms: Room[];
  defaultRoom?: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const withTemplates = rooms.filter((r) => roomTemplates(r).length > 0);
  const [roomId, setRoomId] = useState(
    withTemplates.find((r) => r.id === defaultRoom)?.id ??
      withTemplates[0]?.id ??
      "",
  );
  const templates = roomTemplates(withTemplates.find((r) => r.id === roomId));
  const [templateId, setTemplateId] = useState(templates[0]?.id ?? "");
  const template = templates.find((x) => x.id === templateId) ?? templates[0];
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const missing = (template?.fields ?? []).some(
    (f) =>
      f.required &&
      f.type !== "checkbox" &&
      !String(values[f.key] ?? f.default ?? "").trim(),
  );
  const save = async () => {
    if (!template?.id) return;
    setBusy(true);
    try {
      await api.tasks.fromTemplate({
        room_id: roomId,
        template_id: template.id,
        values,
        due_date: due || null,
      });
      onSaved();
    } catch (e) {
      toast.error(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={t("ttpl.newTask")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            disabled={!template || missing || busy}
            onClick={save}
          >
            {t("common.create")}
          </button>
        </>
      }
    >
      {withTemplates.length === 0 ? (
        <p className="muted">{t("ttpl.none")}</p>
      ) : (
        <div className="stack">
          <div className="grid-2">
            <Field label={t("tasks.field.room")}>
              <select
                value={roomId}
                onChange={(e) => {
                  setRoomId(e.target.value);
                  setTemplateId(
                    roomTemplates(rooms.find((r) => r.id === e.target.value))[0]
                      ?.id ?? "",
                  );
                  setValues({});
                }}
              >
                {withTemplates.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t("ttpl.template")}>
              <select
                value={template?.id ?? ""}
                onChange={(e) => {
                  setTemplateId(e.target.value);
                  setValues({});
                }}
              >
                {templates.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          {template?.description && (
            <p className="field-hint">{template.description}</p>
          )}
          {template?.fields.map((f) => (
            <TemplateFieldInput
              key={`${template.id}-${f.key}`}
              field={f}
              value={values[f.key]}
              onChange={(v) => setValues((x) => ({ ...x, [f.key]: v }))}
            />
          ))}
          <Field
            label={t("tasks.field.due")}
            hint={
              template?.due_in_days != null
                ? t("ttpl.dueDefault", { days: template.due_in_days })
                : undefined
            }
          >
            <input
              type="date"
              value={due}
              onChange={(e) => setDue(e.target.value)}
            />
          </Field>
        </div>
      )}
    </Modal>
  );
}

function TemplateFieldInput({
  field,
  value,
  onChange,
}: {
  field: TaskTemplateField;
  value: string | boolean | undefined;
  onChange: (v: string | boolean) => void;
}) {
  const label = `${field.label || field.key}${field.required ? " *" : ""}`;
  const text = typeof value === "string" ? value : (field.default ?? "");
  if (field.type === "checkbox")
    return (
      <Switch
        checked={
          value === undefined
            ? ["ano", "yes", "true", "1"].includes(field.default ?? "")
            : !!value
        }
        onChange={onChange}
        label={label}
      />
    );
  return (
    <Field label={label} hint={field.help || undefined}>
      {field.type === "textarea" ? (
        <textarea
          rows={4}
          value={text}
          onChange={(e) => onChange(e.target.value)}
        />
      ) : field.type === "select" ? (
        <select value={text} onChange={(e) => onChange(e.target.value)}>
          <option value="">–</option>
          {(field.options ?? []).map((o) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
      ) : (
        <input
          type={
            field.type === "number"
              ? "number"
              : field.type === "date"
                ? "date"
                : "text"
          }
          value={text}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </Field>
  );
}
