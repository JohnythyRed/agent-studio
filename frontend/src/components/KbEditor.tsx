import { Brain, Database, FileText } from "lucide-react";
import { useState, type ReactNode } from "react";
import {
  api,
  type KBKind,
  type KnowledgeBase,
  type KnowledgeBaseInput,
  type ModelRef,
} from "../lib/api";
import { useData } from "../lib/data";
import { useI18n } from "../lib/i18n";
import { Field, Modal, Switch, useToast } from "./ui";

export const KIND_ICONS: Record<KBKind, ReactNode> = {
  documents: <FileText size={18} />,
  vector: <Database size={18} />,
  memory: <Brain size={18} />,
};

function initial(kb: KnowledgeBase | null): KnowledgeBaseInput {
  if (!kb)
    return {
      name: "",
      description: "",
      kind: "vector",
      embedding: {
        provider: "openai",
        model: "text-embedding-3-small",
        credential_id: null,
      },
      chunking: { size: 1500, overlap: 200 },
      contextual: {
        enabled: false,
        provider: "anthropic",
        model: "claude-haiku-5-5",
        credential_id: null,
      },
    };
  const emb = kb.embedding;
  return {
    name: kb.name,
    description: kb.description,
    kind: kb.kind,
    embedding:
      emb.provider && emb.model
        ? {
            provider: emb.provider,
            model: emb.model,
            credential_id: emb.credential_id ?? null,
          }
        : null,
    chunking: { size: 1500, overlap: 200, ...kb.chunking },
    contextual: {
      enabled: false,
      provider: "anthropic",
      model: "claude-haiku-5-5",
      credential_id: null,
      ...kb.contextual,
    },
  };
}

/** Provider + model + key picker used for embeddings and for contextual chunks. */
function ModelPicker({
  value,
  onChange,
  options,
}: {
  value: ModelRef;
  onChange: (v: ModelRef) => void;
  options: {
    id: string;
    label: string;
    models: string[];
    needs_api_key: boolean;
    needs_base_url: boolean;
  }[];
}) {
  const { t } = useI18n();
  const { credentials } = useData();
  const provider = options.find((o) => o.id === value.provider);
  // Knowledge bases are shared between rooms, so only global keys apply.
  const keys = credentials.filter(
    (c) => c.provider === value.provider && c.room_id === null,
  );
  const listId = `models-${options.map((o) => o.id).join("-")}`;
  return (
    <div className="grid-3">
      <Field label={t("agent.provider")}>
        <select
          value={value.provider}
          onChange={(e) => {
            const p = options.find((o) => o.id === e.target.value);
            onChange({
              provider: e.target.value,
              model: p?.models[0] ?? "",
              credential_id: null,
            });
          }}
        >
          {options.map((o) => (
            <option key={o.id} value={o.id}>
              {o.label}
            </option>
          ))}
        </select>
      </Field>
      <Field label={t("agent.model")}>
        <input
          list={listId}
          value={value.model}
          onChange={(e) => onChange({ ...value, model: e.target.value })}
        />
        <datalist id={listId}>
          {provider?.models.map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
      </Field>
      {(provider?.needs_api_key || provider?.needs_base_url) && (
        <Field label={t("agent.credential")}>
          <select
            value={value.credential_id ?? ""}
            onChange={(e) =>
              onChange({ ...value, credential_id: e.target.value || null })
            }
          >
            <option value="">{t("agent.credentialAuto")}</option>
            {keys.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label} ({c.hint})
              </option>
            ))}
          </select>
        </Field>
      )}
    </div>
  );
}

export default function KbEditor({
  kb,
  onClose,
  onSaved,
}: {
  kb: KnowledgeBase | null;
  onClose: () => void;
  onSaved: (kb: KnowledgeBase) => void;
}) {
  const { t } = useI18n();
  const { meta } = useData();
  const toast = useToast();
  const [draft, setDraft] = useState<KnowledgeBaseInput>(() => initial(kb));
  const set = (p: Partial<KnowledgeBaseInput>) =>
    setDraft((d) => ({ ...d, ...p }));
  const embedders = meta?.embedders ?? [];
  const chatProviders = meta?.providers ?? [];
  const defaultEmbedding: ModelRef = {
    provider: embedders[0]?.id ?? "openai",
    model: embedders[0]?.models[0] ?? "",
    credential_id: null,
  };

  const save = async () => {
    const body: KnowledgeBaseInput = {
      ...draft,
      embedding: draft.kind === "documents" ? null : draft.embedding,
    };
    try {
      onSaved(
        kb ? await api.kb.update(kb.id, body) : await api.kb.create(body),
      );
    } catch (e) {
      toast.error(e);
    }
  };

  return (
    <Modal
      wide
      title={kb ? kb.name : t("kb.new")}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>{t("common.cancel")}</button>
          <button
            className="primary"
            onClick={save}
            disabled={!draft.name.trim()}
          >
            {kb ? t("common.save") : t("common.create")}
          </button>
        </>
      }
    >
      <div className="stack">
        {!kb && (
          <div className="kind-cards">
            {(["documents", "vector", "memory"] as KBKind[]).map((k) => (
              <button
                key={k}
                className={`kind-card${draft.kind === k ? " active" : ""}`}
                onClick={() =>
                  set({
                    kind: k,
                    embedding:
                      k === "documents"
                        ? null
                        : (draft.embedding ??
                          (k === "vector" ? defaultEmbedding : null)),
                  })
                }
              >
                <div className="row">
                  {KIND_ICONS[k]}
                  <strong>{t(`kb.kind.${k}`)}</strong>
                </div>
                <span className="muted small-text">
                  {t(`kb.kindHint.${k}`)}
                </span>
              </button>
            ))}
          </div>
        )}

        <div className="grid-2">
          <Field label={t("common.name")}>
            <input
              autoFocus
              value={draft.name}
              onChange={(e) => set({ name: e.target.value })}
            />
          </Field>
          <Field label={t("common.description")}>
            <input
              value={draft.description}
              onChange={(e) => set({ description: e.target.value })}
            />
          </Field>
        </div>

        {draft.kind !== "documents" && (
          <div>
            <h3>{t("kb.embedding")}</h3>
            {draft.kind === "memory" && (
              <div style={{ marginBottom: 10 }}>
                <Switch
                  checked={draft.embedding === null}
                  onChange={(v) =>
                    set({ embedding: v ? null : defaultEmbedding })
                  }
                  label={t("kb.embeddingNone")}
                />
              </div>
            )}
            {draft.embedding && (
              <ModelPicker
                value={draft.embedding}
                onChange={(v) => set({ embedding: v })}
                options={embedders}
              />
            )}
            <p className="field-hint">{t("kb.embeddingHint")}</p>
          </div>
        )}

        {draft.kind !== "memory" && (
          <div>
            <h3>{t("kb.chunking")}</h3>
            <div className="grid-2">
              <Field label={t("kb.chunkSize")}>
                <input
                  type="number"
                  min={200}
                  max={8000}
                  step={100}
                  value={draft.chunking.size}
                  onChange={(e) =>
                    set({
                      chunking: {
                        ...draft.chunking,
                        size: Number(e.target.value),
                      },
                    })
                  }
                />
              </Field>
              <Field label={t("kb.chunkOverlap")}>
                <input
                  type="number"
                  min={0}
                  max={2000}
                  step={50}
                  value={draft.chunking.overlap}
                  onChange={(e) =>
                    set({
                      chunking: {
                        ...draft.chunking,
                        overlap: Number(e.target.value),
                      },
                    })
                  }
                />
              </Field>
            </div>
          </div>
        )}

        {draft.kind === "vector" && (
          <div>
            <Switch
              checked={draft.contextual.enabled}
              onChange={(v) =>
                set({ contextual: { ...draft.contextual, enabled: v } })
              }
              label={<strong>{t("kb.contextual")}</strong>}
            />
            <p className="field-hint">{t("kb.contextualHint")}</p>
            {draft.contextual.enabled && (
              <ModelPicker
                value={{
                  provider: draft.contextual.provider ?? "anthropic",
                  model: draft.contextual.model ?? "",
                  credential_id: draft.contextual.credential_id,
                }}
                onChange={(v) =>
                  set({ contextual: { ...draft.contextual, ...v } })
                }
                options={chatProviders}
              />
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
