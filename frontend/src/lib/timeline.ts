// Turns the event stream of a run into a tree of agent invocations ("spans").
import { useEffect, useReducer, useRef } from "react";
import { api, type RunEvent, type RunFile, type RunStatus } from "./api";

export type ToolItem = {
  kind: "tool";
  call_id: string;
  tool: string;
  args: Record<string, unknown>;
  result?: string;
  is_error?: boolean;
  approval?: { id: string; state: "pending" | "approved" | "declined" | "auto" };
  question?: { id: string; text: string; options: string[]; answer?: string };
  subrun?: { run_id: string; room_id: string; room_name: string; conversation_id: string; status?: RunStatus; cost?: number };
};

export type ReviewItem = {
  kind: "review";
  round: number;
  min_rounds: number;
  max_rounds: number;
  passed: boolean;
  accepted: boolean;
  final: boolean;
  score: number | null;
  feedback: string;
};

export type Notice = {
  text: string;
  level: string;
  kind?: string;
  scope?: "run" | "month" | "user";
  metric?: "cost" | "tokens";
  used?: number;
  limit?: number;
};

export type Item =
  | { kind: "text"; text: string; streaming: boolean }
  | { kind: "switch"; model: string; provider: string; reason: string; code: string; value: number }
  | ReviewItem
  | { kind: "thinking"; text: string }
  | ({ kind: "notice" } & Omit<Notice, "kind">)
  | ToolItem;

export type Span = {
  span: string;
  parent: string | null;
  agent_id: string | null;
  agent_name: string;
  color: string;
  model: string;
  label: string;
  task: string;
  items: Item[];
  done: boolean;
  cost: number;
  tokens: number;
  /** Extra models used besides the agent's main one, e.g. ["cheap:claude-haiku-5-5"]. */
  extra: string[];
};

export type Timeline = {
  spans: Record<string, Span>;
  order: string[];
  status: RunStatus;
  cost: number;
  tokens: number;
  error: string | null;
  answer: string | null;
  files: RunFile[];
  reviews: ReviewItem[];
  notices: Notice[];
  approvalsEnabled: boolean;
  lastSeq: number;
};

export function emptyTimeline(): Timeline {
  return {
    spans: {},
    order: [],
    status: "running",
    cost: 0,
    tokens: 0,
    error: null,
    answer: null,
    files: [],
    reviews: [],
    notices: [],
    approvalsEnabled: true,
    lastSeq: 0,
  };
}

function last<T>(arr: T[]): T | undefined {
  return arr[arr.length - 1];
}

/** Applies one event to the timeline in place. */
export function applyEvent(tl: Timeline, e: RunEvent): void {
  if (e.seq <= tl.lastSeq) return;
  tl.lastSeq = e.seq;
  const d = e.data;
  const span = d.span ? tl.spans[d.span] : undefined;

  switch (e.type) {
    case "run_started":
      tl.approvalsEnabled = !!d.approvals_enabled;
      break;
    case "agent_started":
      tl.spans[d.span] = {
        span: d.span,
        parent: d.parent_span ?? null,
        agent_id: e.agent_id,
        agent_name: e.agent_name ?? "?",
        color: d.color ?? "",
        model: d.model ?? "",
        label: d.label ?? "",
        task: d.task ?? "",
        items: [],
        done: false,
        cost: 0,
        tokens: 0,
        extra: [],
      };
      tl.order.push(d.span);
      break;
    case "thinking_delta": {
      if (!span) break;
      const prev = last(span.items);
      if (prev?.kind === "thinking") prev.text += d.text;
      else span.items.push({ kind: "thinking", text: d.text });
      break;
    }
    case "text_delta": {
      if (!span) break;
      const prev = last(span.items);
      if (prev?.kind === "text" && prev.streaming) prev.text += d.text;
      else span.items.push({ kind: "text", text: d.text, streaming: true });
      break;
    }
    case "agent_message": {
      if (!span) break;
      const prev = last(span.items);
      if (prev?.kind === "text" && prev.streaming) {
        prev.text = d.text || prev.text;
        prev.streaming = false;
      } else if (d.text) {
        span.items.push({ kind: "text", text: d.text, streaming: false });
      }
      break;
    }
    case "tool_call":
      span?.items.push({ kind: "tool", call_id: d.call_id, tool: d.tool, args: d.arguments ?? {} });
      break;
    case "tool_result": {
      const item = findTool(span, d.call_id);
      if (item) {
        item.result = d.content;
        item.is_error = d.is_error;
      }
      break;
    }
    case "approval_required": {
      const item = findTool(span, d.call_id);
      if (item) item.approval = { id: d.approval_id, state: "pending" };
      break;
    }
    case "approval_auto": {
      const item = findTool(span, d.call_id);
      if (item) item.approval = { id: d.rule_id, state: "auto" };
      break;
    }
    case "approval_resolved": {
      const item = findTool(span, d.call_id);
      if (item?.approval) item.approval.state = d.approved ? "approved" : "declined";
      break;
    }
    case "question_asked": {
      const item = findTool(span, d.call_id);
      if (item) item.question = { id: d.question_id, text: d.question, options: d.options ?? [] };
      break;
    }
    case "question_answered": {
      const item = findTool(span, d.call_id);
      if (item?.question) item.question.answer = d.answer;
      break;
    }
    case "subrun_started": {
      const item = findTool(span, d.call_id);
      if (item)
        item.subrun = { run_id: d.run_id, room_id: d.room_id, room_name: d.room_name, conversation_id: d.conversation_id };
      break;
    }
    case "subrun_finished": {
      const item = findTool(span, d.call_id);
      if (item?.subrun) {
        item.subrun.status = d.status;
        item.subrun.cost = d.cost_usd;
      }
      break;
    }
    case "llm_call":
      if (span) {
        const tag = `${d.role}:${d.model}`;
        if (d.role && d.role !== "main" && !span.extra.includes(tag)) span.extra.push(tag);
        span.cost += d.cost_usd ?? 0;
        span.tokens += (d.input_tokens ?? 0) + (d.output_tokens ?? 0) + (d.cache_read_tokens ?? 0);
      }
      tl.cost = d.run_cost_usd ?? tl.cost;
      tl.tokens = d.run_tokens ?? tl.tokens;
      break;
    case "notice": {
      const notice: Notice = { ...d, text: d.text, level: d.level ?? "warning" };
      if (span) span.items.push({ ...notice, kind: "notice" });
      else tl.notices.push(notice);
      break;
    }
    case "model_switch":
      span?.items.push({
        kind: "switch",
        model: d.model,
        provider: d.provider,
        reason: d.reason ?? "",
        code: d.reason_code ?? "",
        value: d.value ?? 0,
      });
      break;
    case "review": {
      const review: ReviewItem = {
        kind: "review",
        round: d.round,
        min_rounds: d.min_rounds,
        max_rounds: d.max_rounds,
        passed: !!d.passed,
        accepted: !!d.accepted,
        final: !!d.final,
        score: d.score ?? null,
        feedback: d.feedback ?? "",
      };
      tl.reviews.push(review);
      // The verdict belongs to the critic's latest invocation; its raw JSON reply is replaced by the card.
      const critic = [...tl.order].reverse().map((id) => tl.spans[id]).find((s) => s.agent_id === e.agent_id);
      if (critic) {
        const prev = last(critic.items);
        if (prev?.kind === "text" && prev.text.includes('"pass"')) critic.items.pop();
        critic.items.push(review);
      }
      break;
    }
    case "agent_finished":
      if (span) {
        span.done = true;
        for (const item of span.items) if (item.kind === "text") item.streaming = false;
      }
      break;
    case "run_finished":
      tl.status = d.status;
      tl.error = d.error ?? null;
      tl.answer = d.answer ?? null;
      tl.files = d.files ?? [];
      tl.cost = d.cost_usd ?? tl.cost;
      tl.tokens = (d.input_tokens ?? 0) + (d.output_tokens ?? 0);
      for (const s of Object.values(tl.spans)) {
        s.done = true;
        for (const item of s.items) {
          if (item.kind === "text") item.streaming = false;
          if (item.kind === "tool" && item.approval?.state === "pending") item.approval.state = "declined";
        }
      }
      break;
  }
}

function findTool(span: Span | undefined, callId: string): ToolItem | undefined {
  return span?.items.find((i): i is ToolItem => i.kind === "tool" && i.call_id === callId);
}

/**
 * Live timeline of a run. Active runs are streamed over SSE (reconnecting
 * from the last seen event); finished runs are loaded once when `enabled`.
 */
export function useRunTimeline(runId: string, active: boolean, enabled: boolean, onFinished?: () => void) {
  const tl = useRef<Timeline>(emptyTimeline());
  const [, rerender] = useReducer((n: number) => n + 1, 0);
  const finishedRef = useRef(onFinished);
  finishedRef.current = onFinished;

  useEffect(() => {
    tl.current = emptyTimeline();
    rerender();
  }, [runId]);

  useEffect(() => {
    if (!enabled) return;
    let source: EventSource | null = null;
    let frame = 0;
    let closed = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(() => ((frame = 0), rerender()));
    };

    if (!active) {
      api.runs
        .get(runId)
        .then((res) => {
          if (closed) return;
          for (const e of res.events) applyEvent(tl.current, e);
          tl.current.status = res.run.status;
          tl.current.error = res.run.error;
          rerender();
        })
        .catch(() => {});
      return () => {
        closed = true;
      };
    }

    const connect = () => {
      source = new EventSource(api.runs.streamUrl(runId, tl.current.lastSeq));
      source.addEventListener("run", (msg) => {
        const event = JSON.parse((msg as MessageEvent).data) as RunEvent;
        applyEvent(tl.current, event);
        schedule();
        if (event.type === "run_finished") finishedRef.current?.();
      });
      source.addEventListener("end", () => {
        source?.close();
        closed = true;
      });
      source.onerror = () => {
        source?.close();
        if (!closed) retry = setTimeout(connect, 1500);
      };
    };
    connect();
    return () => {
      closed = true;
      source?.close();
      clearTimeout(retry);
      cancelAnimationFrame(frame);
    };
  }, [runId, active, enabled]);

  return tl.current;
}
