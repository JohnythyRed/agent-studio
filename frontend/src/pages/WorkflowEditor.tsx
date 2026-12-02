import {
  addEdge,
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Bot,
  CheckCircle2,
  Flag,
  GitBranch,
  Play,
  Plus,
  Trash2,
  UserCheck,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Field, IdBadge, useToast } from "../components/ui";
import { api, type Agent, type Room } from "../lib/api";
import { useI18n, type I18nKey } from "../lib/i18n";
import { RoomTabs } from "../components/RoomTabs";

type Kind = "start" | "agent" | "condition" | "approval" | "end";
type StepData = {
  label?: string;
  agent_id?: string;
  prompt?: string;
  mode?: "contains" | "regex" | "agent";
  value?: string;
  question?: string;
  template?: string;
};
type StepNode = Node<StepData, Kind>;
type Workflow = {
  nodes: {
    id: string;
    type: Kind;
    data: StepData;
    position: { x: number; y: number };
  }[];
  edges: {
    id: string;
    source: string;
    target: string;
    branch: "true" | "false" | null;
  }[];
};

const ICONS: Record<Kind, ReactNode> = {
  start: <Play size={14} />,
  agent: <Bot size={14} />,
  condition: <GitBranch size={14} />,
  approval: <UserCheck size={14} />,
  end: <Flag size={14} />,
};

function useAgentName() {
  const ctx = useAgentsCtx();
  return (id?: string) => ctx.find((a) => a.id === id)?.name;
}

// The agents of the room, for node labels (set by the page).
let agentsForNodes: Agent[] = [];
function useAgentsCtx() {
  return agentsForNodes;
}

function StepCard({
  kind,
  data,
  children,
}: {
  kind: Kind;
  data: StepData;
  children?: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <div className={`wf-node wf-${kind}`}>
      <div className="wf-node-head">
        {ICONS[kind]}{" "}
        <span>{data.label || t(`workflow.type.${kind}` as I18nKey)}</span>
      </div>
      {children && <div className="wf-node-body">{children}</div>}
    </div>
  );
}

function StartNode({ data }: NodeProps<StepNode>) {
  return (
    <>
      <StepCard kind="start" data={data} />
      <Handle type="source" position={Position.Bottom} />
    </>
  );
}

function AgentNode({ data }: NodeProps<StepNode>) {
  const name = useAgentName()(data.agent_id);
  const { t } = useI18n();
  return (
    <>
      <Handle type="target" position={Position.Top} />
      <StepCard kind="agent" data={data}>
        {name ?? <span className="error-text">{t("workflow.noAgent")}</span>}
      </StepCard>
      <Handle type="source" position={Position.Bottom} />
    </>
  );
}

function BranchNode({ data, type }: NodeProps<StepNode>) {
  const { t } = useI18n();
  const kind = type as Kind;
  return (
    <>
      <Handle type="target" position={Position.Top} />
      <StepCard kind={kind} data={data}>
        <span className="muted">
          {kind === "approval"
            ? data.question || t("workflow.approvalDefault")
            : data.mode === "agent"
              ? t("workflow.condAgent")
              : `${t(`workflow.mode.${data.mode ?? "contains"}` as I18nKey)}: ${data.value ?? ""}`}
        </span>
        <div className="wf-branches">
          <span className="ok-text">{t("workflow.yes")}</span>
          <span className="error-text">{t("workflow.no")}</span>
        </div>
      </StepCard>
      <Handle
        type="source"
        id="true"
        position={Position.Bottom}
        style={{ left: "25%", background: "var(--ok)" }}
      />
      <Handle
        type="source"
        id="false"
        position={Position.Bottom}
        style={{ left: "75%", background: "var(--danger)" }}
      />
    </>
  );
}

function EndNode({ data }: NodeProps<StepNode>) {
  return (
    <>
      <Handle type="target" position={Position.Top} />
      <StepCard kind="end" data={data} />
    </>
  );
}

const nodeTypes = {
  start: StartNode,
  agent: AgentNode,
  condition: BranchNode,
  approval: BranchNode,
  end: EndNode,
};

function edgeStyle(branch: string | null | undefined): Partial<Edge> {
  if (branch === "true")
    return {
      label: "✓",
      style: { stroke: "var(--ok)" },
      labelStyle: { fill: "var(--ok)" },
    };
  if (branch === "false")
    return {
      label: "✗",
      style: { stroke: "var(--danger)" },
      labelStyle: { fill: "var(--danger)" },
    };
  return {};
}

function toFlow(wf: Workflow): { nodes: StepNode[]; edges: Edge[] } {
  return {
    nodes: wf.nodes.map((n) => ({
      id: n.id,
      type: n.type,
      data: n.data,
      position: n.position,
    })),
    edges: wf.edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      sourceHandle: e.branch ?? undefined,
      markerEnd: { type: MarkerType.ArrowClosed },
      ...edgeStyle(e.branch),
    })),
  };
}

function defaultWorkflow(lead: Agent | undefined): Workflow {
  return {
    nodes: [
      { id: "start", type: "start", data: {}, position: { x: 200, y: 20 } },
      {
        id: "step1",
        type: "agent",
        data: { agent_id: lead?.id, prompt: "{{input}}" },
        position: { x: 160, y: 140 },
      },
      { id: "end", type: "end", data: {}, position: { x: 200, y: 280 } },
    ],
    edges: [
      { id: "e1", source: "start", target: "step1", branch: null },
      { id: "e2", source: "step1", target: "end", branch: null },
    ],
  };
}

export default function WorkflowEditor() {
  const { roomId } = useParams();
  const navigate = useNavigate();
  const { t } = useI18n();
  const toast = useToast();
  const [room, setRoom] = useState<Room | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [nodes, setNodes, onNodesChange] = useNodesState<StepNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    if (!roomId) return;
    Promise.all([api.rooms.get(roomId), api.rooms.agents(roomId)])
      .then(([r, list]) => {
        agentsForNodes = list;
        setRoom(r);
        setAgents(list);
        const wf =
          (r.config.workflow as Workflow | undefined) ??
          defaultWorkflow(list.find((a) => a.is_lead));
        const flow = toFlow(wf);
        setNodes(flow.nodes);
        setEdges(flow.edges);
      })
      .catch(() => navigate("/rooms"));
  }, [roomId, navigate, setNodes, setEdges]);

  const onConnect = useCallback(
    (c: Connection) => {
      const branch =
        c.sourceHandle === "true" || c.sourceHandle === "false"
          ? c.sourceHandle
          : null;
      setEdges((eds) =>
        addEdge(
          {
            ...c,
            id: `e${Date.now()}`,
            markerEnd: { type: MarkerType.ArrowClosed },
            ...edgeStyle(branch),
          },
          eds,
        ),
      );
    },
    [setEdges],
  );

  const add = (kind: Kind) => {
    const id = `${kind}${Date.now().toString(36)}`;
    const data: StepData =
      kind === "agent"
        ? {
            agent_id: agents.find((a) => !a.is_lead)?.id ?? agents[0]?.id,
            prompt: "{{prev}}",
          }
        : kind === "condition"
          ? { mode: "contains", value: "" }
          : {};
    setNodes((ns) => [
      ...ns,
      {
        id,
        type: kind,
        data,
        // Next to the right-most step, so a new step never covers an existing one.
        position: {
          x: Math.max(0, ...ns.map((n) => n.position.x)) + 260,
          y: 140 + (ns.length % 3) * 60,
        },
      },
    ]);
    setSelected(id);
  };

  const current = nodes.find((n) => n.id === selected);
  const update = (patch: Partial<StepData>) =>
    setNodes((ns) =>
      ns.map((n) =>
        n.id === selected ? { ...n, data: { ...n.data, ...patch } } : n,
      ),
    );

  const save = async () => {
    if (!room) return;
    const workflow: Workflow = {
      nodes: nodes.map((n) => ({
        id: n.id,
        type: n.type as Kind,
        data: n.data,
        position: n.position,
      })),
      edges: edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        branch:
          e.sourceHandle === "true" || e.sourceHandle === "false"
            ? e.sourceHandle
            : null,
      })),
    };
    try {
      const saved = await api.rooms.update(room.id, {
        ...room,
        strategy: "workflow",
        config: { ...room.config, workflow },
      });
      setRoom(saved);
      toast.ok(t("workflow.saved"));
    } catch (e) {
      toast.error(e);
    }
  };

  const palette = useMemo(
    () =>
      (["agent", "condition", "approval", "end"] as Kind[]).map((k) => ({
        kind: k,
        label: t(`workflow.type.${k}` as I18nKey),
      })),
    [t],
  );

  if (!room) return null;
  const canEdit = room.my_level === "edit";

  return (
    <div className="page wide-page workflow-page">
      <RoomTabs room={room} />
      <div className="page-header">
        <div>
          <h1>{t("workflow.title")}</h1>
          <p className="subtitle">{t("workflow.subtitle")}</p>
        </div>
        <div className="row wrap">
          {room.strategy === "workflow" ? (
            <span className="badge ok">
              <CheckCircle2 size={12} /> {t("workflow.active")}
            </span>
          ) : (
            <span className="badge warn">{t("workflow.inactive")}</span>
          )}
          {canEdit && (
            <button className="primary" onClick={save}>
              {t("workflow.save")}
            </button>
          )}
        </div>
      </div>
      <div className="workflow-layout">
        <div className="workflow-canvas card">
          {canEdit && (
            <div className="workflow-palette">
              {palette.map((p) => (
                <button
                  key={p.kind}
                  className="small"
                  onClick={() => add(p.kind)}
                >
                  <Plus size={12} /> {ICONS[p.kind]} {p.label}
                </button>
              ))}
            </div>
          )}
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={canEdit ? onNodesChange : undefined}
            onEdgesChange={canEdit ? onEdgesChange : undefined}
            onConnect={canEdit ? onConnect : undefined}
            onNodeClick={(_, n) => setSelected(n.id)}
            onPaneClick={() => setSelected(null)}
            nodesDraggable={canEdit}
            nodesConnectable={canEdit}
            deleteKeyCode={canEdit ? ["Delete", "Backspace"] : null}
            fitView
            fitViewOptions={{ maxZoom: 1, padding: 0.25 }}
          >
            <Background gap={16} />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <div className="card workflow-inspector">
          {!current ? (
            <div className="stack small-text">
              <div className="muted">{t("workflow.inspectorHint")}</div>
              <div>
                <strong>{t("workflow.variables")}</strong>
                <ul className="rule-list">
                  <li>
                    <code>{"{{input}}"}</code> – {t("workflow.var.input")}
                  </li>
                  <li>
                    <code>{"{{prev}}"}</code> – {t("workflow.var.prev")}
                  </li>
                  <li>
                    <code>{"{{node:id}}"}</code> – {t("workflow.var.node")}
                  </li>
                  <li>
                    <code>{"{{feedback}}"}</code> – {t("workflow.var.feedback")}
                  </li>
                </ul>
              </div>
            </div>
          ) : (
            <fieldset disabled={!canEdit} className="plain-fieldset stack">
              <div className="row">
                {ICONS[current.type as Kind]}
                <strong>{t(`workflow.type.${current.type}` as I18nKey)}</strong>
                <IdBadge id={current.id} label={t("common.id")} />
                <div className="spacer" />
                {current.type !== "start" && (
                  <button
                    className="ghost icon"
                    onClick={() => {
                      setNodes((ns) => ns.filter((n) => n.id !== current.id));
                      setEdges((es) =>
                        es.filter(
                          (e) =>
                            e.source !== current.id && e.target !== current.id,
                        ),
                      );
                      setSelected(null);
                    }}
                  >
                    <Trash2 size={14} />
                  </button>
                )}
              </div>
              {current.type !== "start" && (
                <Field label={t("workflow.label")}>
                  <input
                    value={current.data.label ?? ""}
                    onChange={(e) => update({ label: e.target.value })}
                  />
                </Field>
              )}
              {(current.type === "agent" ||
                (current.type === "condition" &&
                  current.data.mode === "agent")) && (
                <Field label={t("workflow.agent")}>
                  <select
                    value={current.data.agent_id ?? ""}
                    onChange={(e) => update({ agent_id: e.target.value })}
                  >
                    <option value="">—</option>
                    {agents.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.name}
                      </option>
                    ))}
                  </select>
                </Field>
              )}
              {current.type === "agent" && (
                <Field
                  label={t("workflow.prompt")}
                  hint={t("workflow.promptHint")}
                >
                  <textarea
                    rows={6}
                    value={current.data.prompt ?? ""}
                    onChange={(e) => update({ prompt: e.target.value })}
                  />
                </Field>
              )}
              {current.type === "condition" && (
                <>
                  <Field label={t("workflow.condition")}>
                    <select
                      value={current.data.mode ?? "contains"}
                      onChange={(e) =>
                        update({ mode: e.target.value as StepData["mode"] })
                      }
                    >
                      <option value="contains">
                        {t("workflow.mode.contains")}
                      </option>
                      <option value="regex">{t("workflow.mode.regex")}</option>
                      <option value="agent">{t("workflow.mode.agent")}</option>
                    </select>
                  </Field>
                  <Field
                    label={
                      current.data.mode === "agent"
                        ? t("workflow.question")
                        : t("workflow.value")
                    }
                    hint={
                      current.data.mode === "agent"
                        ? t("workflow.condAgentHint")
                        : undefined
                    }
                  >
                    <input
                      value={current.data.value ?? ""}
                      onChange={(e) => update({ value: e.target.value })}
                    />
                  </Field>
                  <p className="field-hint">{t("workflow.branchHint")}</p>
                </>
              )}
              {current.type === "approval" && (
                <>
                  <Field label={t("workflow.question")}>
                    <input
                      value={current.data.question ?? ""}
                      placeholder={t("workflow.approvalDefault")}
                      onChange={(e) => update({ question: e.target.value })}
                    />
                  </Field>
                  <p className="field-hint">{t("workflow.approvalHint")}</p>
                </>
              )}
              {current.type === "end" && (
                <Field
                  label={t("workflow.template")}
                  hint={t("workflow.templateHint")}
                >
                  <textarea
                    rows={4}
                    value={current.data.template ?? ""}
                    placeholder="{{prev}}"
                    onChange={(e) => update({ template: e.target.value })}
                  />
                </Field>
              )}
            </fieldset>
          )}
        </div>
      </div>
    </div>
  );
}
