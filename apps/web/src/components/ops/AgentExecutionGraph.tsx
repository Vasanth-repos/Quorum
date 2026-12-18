import { useMemo } from 'react';
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import type { OperationalEvent, WorkflowRunOut } from '@quorum/contracts';
import { formatDateTime } from '../../utils/formatters';
import { Badge, Card } from '../ui/primitives';

interface AgentExecutionGraphProps {
  workflow: WorkflowRunOut | null;
}

const NODE_LAYOUT: Array<{
  id: string;
  label: string;
  agentKey: string;
  x: number;
  y: number;
}> = [
  { id: 'intake', label: '1. Intake Agent', agentKey: 'intake', x: 20, y: 90 },
  { id: 'clarification', label: 'Clarification Gate', agentKey: 'intake_clarification', x: 20, y: 230 },
  { id: 'classifier', label: '2. Classifier & Plan', agentKey: 'classifier', x: 220, y: 90 },
  { id: 'retrieval', label: '3. Retrieval Agent', agentKey: 'retrieval', x: 420, y: 90 },
  { id: 'policy_verifier', label: '4. Policy Engine', agentKey: 'policy_verifier', x: 620, y: 90 },
  { id: 'approval_gate', label: 'Approval Gate (T2)', agentKey: 'approval_gate', x: 620, y: 230 },
  { id: 'executor', label: '5. MCP Executor', agentKey: 'executor', x: 820, y: 90 },
  { id: 'verifier', label: '6. Verifier Read-Back', agentKey: 'verifier', x: 1020, y: 90 },
  { id: 'communicator', label: '7. Communicator', agentKey: 'communicator', x: 1220, y: 90 },
  { id: 'escalate', label: 'Escalation Handoff', agentKey: 'escalate', x: 1020, y: 230 },
];

const EDGE_DEFS: Array<[string, string, string?]> = [
  ['intake', 'clarification', 'Needs details'],
  ['clarification', 'classifier', 'Resumed'],
  ['intake', 'classifier'],
  ['classifier', 'retrieval'],
  ['retrieval', 'policy_verifier'],
  ['policy_verifier', 'approval_gate', 'T2 required'],
  ['approval_gate', 'executor', 'Approved'],
  ['policy_verifier', 'executor', 'T0/T1 allowed'],
  ['executor', 'verifier'],
  ['verifier', 'communicator', 'Verified'],
  ['policy_verifier', 'escalate', 'Denied'],
  ['verifier', 'escalate', 'Exhausted'],
];

function summarizeNodeState(
  nodeId: string,
  workflow: WorkflowRunOut | null,
  eventsByAgent: Map<string, OperationalEvent[]>
): { status: 'visited' | 'active' | 'escalated' | 'idle'; latestEvent?: OperationalEvent } {
  if (!workflow) return { status: 'idle' };

  const active = workflow.active_agent;
  if (nodeId === 'clarification') {
    const evs = (workflow.operational_events || []).filter((e) => e.event_type.includes('CLARIFICATION'));
    if (workflow.status === 'AWAITING_CUSTOMER') return { status: 'active', latestEvent: evs[evs.length - 1] };
    if (evs.length > 0) return { status: 'visited', latestEvent: evs[evs.length - 1] };
    return { status: 'idle' };
  }
  if (nodeId === 'approval_gate') {
    const evs = (workflow.operational_events || []).filter((e) => e.event_type.includes('APPROVAL'));
    if (workflow.status === 'AWAITING_APPROVAL') return { status: 'active', latestEvent: evs[evs.length - 1] };
    if (evs.length > 0) return { status: 'visited', latestEvent: evs[evs.length - 1] };
    return { status: 'idle' };
  }
  if (nodeId === 'escalate') {
    const evs = (workflow.operational_events || []).filter((e) => e.event_type === 'WORKFLOW_ESCALATED');
    if (workflow.status === 'ESCALATED' || evs.length > 0) {
      return { status: 'escalated', latestEvent: evs[evs.length - 1] };
    }
    return { status: 'idle' };
  }

  const evs = eventsByAgent.get(nodeId) || [];
  const latest = evs[evs.length - 1];
  if (workflow.status === 'ESCALATED' && latest?.status === 'ESCALATED') {
    return { status: 'escalated', latestEvent: latest };
  }
  if (active === nodeId && (workflow.status === 'RUNNING' || workflow.status === 'AWAITING_APPROVAL' || workflow.status === 'AWAITING_CUSTOMER')) {
    return { status: 'active', latestEvent: latest };
  }
  if (evs.length > 0) {
    return { status: 'visited', latestEvent: latest };
  }
  return { status: 'idle' };
}

export function AgentExecutionGraph({ workflow }: AgentExecutionGraphProps) {
  const eventsByAgent = useMemo(() => {
    const map = new Map<string, OperationalEvent[]>();
    for (const ev of workflow?.operational_events || []) {
      const list = map.get(ev.agent) || [];
      list.push(ev);
      map.set(ev.agent, list);
    }
    return map;
  }, [workflow]);

  const { nodes, edges } = useMemo(() => {
    const stateMap = new Map<string, ReturnType<typeof summarizeNodeState>>();
    for (const n of NODE_LAYOUT) {
      stateMap.set(n.id, summarizeNodeState(n.id, workflow, eventsByAgent));
    }

    const builtNodes: Node[] = NODE_LAYOUT.map((spec) => {
      const info = stateMap.get(spec.id)!;
      const borderColor =
        info.status === 'active'
          ? '#B08A3C'
          : info.status === 'escalated'
            ? '#BE123C'
            : info.status === 'visited'
              ? '#0F2342'
              : '#CBD5E1';
      const bgColor =
        info.status === 'active'
          ? '#FAF5E8'
          : info.status === 'escalated'
            ? '#FFF1F2'
            : info.status === 'visited'
              ? '#EEF2F8'
              : '#FFFFFF';

      return {
        id: spec.id,
        position: { x: spec.x, y: spec.y },
        draggable: false,
        data: {
          label: (
            <div className="min-w-[140px] text-left">
              <div className="text-[11px] font-semibold text-quorum-navy">{spec.label}</div>
              <div className="mt-0.5 text-[10px] text-quorum-muted">
                {info.latestEvent ? `${info.latestEvent.event_type} (${info.latestEvent.status})` : 'Not executed'}
              </div>
            </div>
          ),
        },
        style: {
          border: `1.5px solid ${borderColor}`,
          background: bgColor,
          borderRadius: '8px',
          padding: '8px 10px',
          width: 170,
        },
      };
    });

    const builtEdges: Edge[] = EDGE_DEFS.map(([source, target, label], idx) => {
      const srcState = stateMap.get(source)?.status;
      const tgtState = stateMap.get(target)?.status;
      const activePath =
        srcState && tgtState && srcState !== 'idle' && tgtState !== 'idle';
      return {
        id: `e-${idx}-${source}-${target}`,
        source,
        target,
        label,
        animated: false,
        style: {
          stroke: activePath ? 'rgb(var(--q-blue))' : 'rgb(var(--q-border))',
          strokeWidth: activePath ? 2 : 1.25,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: activePath ? 'rgb(var(--q-blue))' : 'rgb(var(--q-border))',
        },
        labelStyle: { fontSize: 10, fill: 'rgb(var(--q-muted))' },
      };
    });

    return { nodes: builtNodes, edges: builtEdges };
  }, [eventsByAgent, workflow]);

  if (!workflow) {
    return (
      <Card className="p-6 text-center text-sm text-quorum-muted">
        Select a case or workflow from the inbox to inspect its live React Flow agent execution graph.
      </Card>
    );
  }

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-quorum-border bg-quorum-surface px-4 py-3">
        <div>
          <h3 className="text-sm font-semibold text-quorum-navy">
            Live Agent Execution Graph ({workflow.workflow_id})
          </h3>
          <p className="text-xs text-quorum-muted">
            Rendered directly from persisted LangGraph transitions and operational events (replans:{' '}
            {workflow.replan_count}/2 · tool calls: {workflow.tool_calls_used}/{workflow.tool_call_budget})
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {workflow.facts_degraded && (
            <Badge tone="warn">
              Degraded Fallback ({(workflow.degraded_sources || []).join(', ') || 'Billing + Carrier'})
            </Badge>
          )}
          {workflow.prompt_injection_detected && <Badge tone="danger">Prompt Injection Blocked</Badge>}
          <Badge tone="navy">Planner: {workflow.planner_model}</Badge>
          <Badge tone={workflow.status === 'COMPLETED' ? 'success' : workflow.status === 'ESCALATED' ? 'danger' : 'gold'}>
            {workflow.status}
          </Badge>
        </div>
      </div>

      <div className="h-[340px] w-full bg-quorum-canvas" data-testid="react-flow-graph">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          fitView
          proOptions={{ hideAttribution: true }}
          nodesConnectable={false}
        >
          <Background color="rgb(var(--q-border))" gap={18} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>

      <div className="border-t border-quorum-border bg-quorum-surface px-4 py-3">
        <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-quorum-muted">
          Recorded Operational Event Trace ({workflow.operational_events.length})
        </h4>
        <ul className="max-h-40 space-y-1.5 overflow-y-auto text-xs">
          {workflow.operational_events.map((ev) => (
            <li key={ev.event_id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-quorum-border bg-quorum-canvas px-2.5 py-1.5">
              <span>
                <strong className="text-quorum-navy">{ev.agent}</strong> · {ev.event_type} ({ev.status})
              </span>
              <span className="text-[11px] text-quorum-muted tabular-nums">{formatDateTime(ev.timestamp)}</span>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  );
}
