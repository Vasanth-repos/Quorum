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
  { id: 'intake', label: '1. Intake Agent', sub: 'Normalise · Link Duplicates', x: 20, y: 110 },
  { id: 'classifier', label: '2. Classifier', sub: 'Intent · P1-P4 · Firewall', x: 210, y: 110 },
  { id: 'orchestrator', label: 'Orchestrator', sub: 'LangGraph StateGraph', x: 410, y: 20 },
  { id: 'retrieval', label: '3. Retrieval', sub: 'CRM · OMS · Billing · RAG', x: 400, y: 140 },
  { id: 'policy_verifier', label: '4. Policy Verifier', sub: 'YAML Rules · Clause ID', x: 590, y: 140 },
  { id: 'human_approval', label: 'Human T2 Gate', sub: 'interrupt() · Token', x: 640, y: 20 },
  { id: 'executor', label: '5. Executor', sub: 'Snapshot · MCP Writes', x: 780, y: 140 },
  { id: 'verifier', label: '6. Verifier', sub: 'Read-back · Diff · Receipt', x: 965, y: 140 },
  { id: 'communicator', label: '7. Communicator', sub: 'Verified Reply · PII Guard', x: 1155, y: 140 },
];

export function AgentGraphFlow({ activeNode, status, factsDegraded }: Props) {
  const nodes: Node[] = useMemo(() => {
    return NODE_DEFS.map((n) => {
      const isCurrent = activeNode === n.id;
      const isOrchestrator = n.id === 'orchestrator';
      const isHuman = n.id === 'human_approval';
      let bg = '#ffffff';
      let border = '#cbd5e1';
      let color = '#0f2744';

      if (isOrchestrator) {
        bg = '#0f2744';
        color = '#ffffff';
        border = '#0f2744';
      } else if (isHuman) {
        bg = '#fffbeb';
        border = '#f59e0b';
        color = '#92400e';
      }

      if (isCurrent) {
        border = status === 'ESCALATED' ? '#dc2626' : status === 'AWAITING_APPROVAL' ? '#d97706' : '#059669';
        if (!isOrchestrator) {
          bg = status === 'ESCALATED' ? '#fef2f2' : status === 'AWAITING_APPROVAL' ? '#fef3c7' : '#ecfdf5';
        }
      }

      const subLabel = n.id === 'retrieval' && factsDegraded ? 'DEGRADED: Billing+Carrier' : n.sub;

      return {
        id: n.id,
        position: { x: n.x, y: n.y },
        data: {
          label: (
            <div style={{ textAlign: 'left', lineHeight: 1.25 }}>
              <div style={{ fontWeight: 700, fontSize: 12 }}>{n.label}</div>
              <div style={{ fontSize: 10, opacity: 0.85, marginTop: 2 }}>{subLabel}</div>
            </div>
          ),
        },
        style: {
          width: 162,
          padding: '8px 10px',
          borderRadius: 10,
          border: `2px solid ${border}`,
          background: bg,
          color,
          boxShadow: isCurrent ? '0 0 0 4px rgba(37, 99, 235, 0.2)' : '0 1px 3px rgba(0,0,0,0.06)',
        },
      };
    });
  }, [activeNode, status, factsDegraded]);

  const edges: Edge[] = useMemo(() => {
    const marker = { type: MarkerType.ArrowClosed, color: '#64748b' };
    return [
      { id: 'e1', source: 'intake', target: 'classifier', animated: activeNode === 'intake', markerEnd: marker },
      { id: 'e2', source: 'classifier', target: 'orchestrator', animated: activeNode === 'classifier', markerEnd: marker },
      { id: 'e3', source: 'orchestrator', target: 'retrieval', animated: activeNode === 'retrieval', markerEnd: marker },
      { id: 'e4', source: 'retrieval', target: 'policy_verifier', animated: activeNode === 'policy_verifier', markerEnd: marker },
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
      { id: 'e7', source: 'policy_verifier', target: 'executor', label: 'T0/T1', markerEnd: marker },
      { id: 'e8', source: 'executor', target: 'verifier', animated: activeNode === 'executor', markerEnd: marker },
      {
        id: 'e9',
        source: 'verifier',
        target: 'orchestrator',
        label: 're-plan (max 2)',
        style: { strokeDasharray: '4 4', stroke: '#94a3b8' },
        markerEnd: marker,
      },
      { id: 'e10', source: 'verifier', target: 'communicator', animated: activeNode === 'verifier', markerEnd: marker },
    ];
  }, [activeNode]);

  return (
    <div style={{ height: 270, width: '100%', border: '1px solid #dde3ec', borderRadius: 10, background: '#f8fafc' }}>
      <ReactFlow nodes={nodes} edges={edges} fitView proOptions={{ hideAttribution: true }}>
        <Background gap={16} color="#e2e8f0" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
