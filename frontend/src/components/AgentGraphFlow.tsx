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

interface Props {
  activeNode?: string;
  status?: string;
  factsDegraded?: boolean;
}

const NODE_DEFS: Array<{ id: string; label: string; sub: string; x: number; y: number }> = [
  { id: 'intake', label: 'Intake', sub: 'Normalize · Dedup', x: 20, y: 112 },
  { id: 'classifier', label: 'Classifier', sub: 'Intent · Priority · Guard', x: 210, y: 112 },
  { id: 'orchestrator', label: 'Orchestrator', sub: 'StateGraph Router', x: 405, y: 18 },
  { id: 'retrieval', label: 'Retrieval', sub: 'CRM · OMS · Billing · KB', x: 400, y: 142 },
  { id: 'policy_verifier', label: 'Policy Gate', sub: 'YAML Rules · Clause', x: 590, y: 142 },
  { id: 'human_approval', label: 'T2 Approval', sub: 'Human Gate · Token', x: 640, y: 18 },
  { id: 'executor', label: 'Executor', sub: 'Snapshot · MCP Writes', x: 780, y: 142 },
  { id: 'verifier', label: 'Verifier', sub: 'Read-back · Receipt', x: 968, y: 142 },
  { id: 'communicator', label: 'Responder', sub: 'Verified Reply · PII', x: 1155, y: 142 },
];

export function AgentGraphFlow({ activeNode, status, factsDegraded }: Props) {
  const nodes: Node[] = useMemo(() => {
    return NODE_DEFS.map((n) => {
      const isCurrent = activeNode === n.id;
      const isOrchestrator = n.id === 'orchestrator';
      const isHuman = n.id === 'human_approval';

      let accent = '#cbd5e1';
      let bg = '#ffffff';
      let color = '#0f172a';

      if (isOrchestrator) {
        bg = '#0f172a';
        color = '#ffffff';
        accent = '#0f172a';
      } else if (isHuman) {
        accent = '#d97706';
      }

      if (isCurrent) {
        accent = status === 'ESCALATED' ? '#dc2626' : status === 'AWAITING_APPROVAL' ? '#d97706' : '#059669';
        if (!isOrchestrator) {
          bg = status === 'ESCALATED' ? '#fef2f2' : status === 'AWAITING_APPROVAL' ? '#fffbeb' : '#ecfdf5';
        }
      }

      const subLabel = n.id === 'retrieval' && factsDegraded ? 'Fallback: Billing + Carrier' : n.sub;

      return {
        id: n.id,
        position: { x: n.x, y: n.y },
        data: {
          label: (
            <div style={{ textAlign: 'left', lineHeight: 1.3 }}>
              <div style={{ fontWeight: 600, fontSize: 12 }}>{n.label}</div>
              <div style={{ fontSize: 10.5, opacity: 0.75, marginTop: 2 }}>{subLabel}</div>
            </div>
          ),
        },
        style: {
          width: 162,
          padding: '8px 11px',
          borderRadius: 8,
          border: `1px solid ${isCurrent ? accent : '#e2e8f0'}`,
          borderLeft: `3px solid ${accent}`,
          background: bg,
          color,
          boxShadow: isCurrent ? '0 0 0 3px rgba(37, 99, 235, 0.14)' : '0 1px 2px rgba(15, 23, 42, 0.04)',
        },
      };
    });
  }, [activeNode, status, factsDegraded]);

  const edges: Edge[] = useMemo(() => {
    const marker = { type: MarkerType.ArrowClosed, color: '#94a3b8' };
    return [
      { id: 'e1', source: 'intake', target: 'classifier', animated: activeNode === 'intake', style: { stroke: '#94a3b8' }, markerEnd: marker },
      { id: 'e2', source: 'classifier', target: 'orchestrator', animated: activeNode === 'classifier', style: { stroke: '#94a3b8' }, markerEnd: marker },
      { id: 'e3', source: 'orchestrator', target: 'retrieval', animated: activeNode === 'retrieval', style: { stroke: '#94a3b8' }, markerEnd: marker },
      { id: 'e4', source: 'retrieval', target: 'policy_verifier', animated: activeNode === 'policy_verifier', style: { stroke: '#94a3b8' }, markerEnd: marker },
      {
        id: 'e5',
        source: 'policy_verifier',
        target: 'human_approval',
        label: 'T2',
        animated: activeNode === 'human_approval',
        style: { stroke: '#d97706' },
        markerEnd: { type: MarkerType.ArrowClosed, color: '#d97706' },
      },
      {
        id: 'e6',
        source: 'human_approval',
        target: 'executor',
        label: 'token',
        animated: activeNode === 'executor',
        style: { stroke: '#d97706' },
        markerEnd: { type: MarkerType.ArrowClosed, color: '#d97706' },
      },
      { id: 'e7', source: 'policy_verifier', target: 'executor', label: 'T0/T1', style: { stroke: '#94a3b8' }, markerEnd: marker },
      { id: 'e8', source: 'executor', target: 'verifier', animated: activeNode === 'executor', style: { stroke: '#94a3b8' }, markerEnd: marker },
      {
        id: 'e9',
        source: 'verifier',
        target: 'orchestrator',
        label: 're-plan',
        style: { strokeDasharray: '4 4', stroke: '#cbd5e1' },
        markerEnd: marker,
      },
      { id: 'e10', source: 'verifier', target: 'communicator', animated: activeNode === 'verifier', style: { stroke: '#94a3b8' }, markerEnd: marker },
    ];
  }, [activeNode]);

  return (
    <div style={{ height: 260, width: '100%', border: '1px solid #e2e8f0', borderRadius: 8, background: '#f8fafc' }}>
      <ReactFlow nodes={nodes} edges={edges} fitView proOptions={{ hideAttribution: true }}>
        <Background gap={18} color="#e2e8f0" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
