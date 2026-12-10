import { Download, ShieldCheck, X } from 'lucide-react';
import type { ProofReceipt } from '../types/quorum';

interface Props {
  receipt: ProofReceipt | null;
  onClose: () => void;
}

export function ProofReceiptModal({ receipt, onClose }: Props) {
  if (!receipt) return null;

  const downloadJson = () => {
    const blob = new Blob([JSON.stringify(receipt, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${receipt.receipt_id}-${receipt.ticket_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <ShieldCheck size={18} color="#059669" />
              Resolution Proof Receipt · <span className="mono">{receipt.receipt_id}</span>
            </h3>
            <p className="card-subtitle">
              Ticket {receipt.ticket_id} · Audit SHA-256:{' '}
              <span className="mono">{receipt.audit_entry_hash.slice(0, 24)}…</span>
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="btn btn-sm" onClick={downloadJson}>
              <Download size={14} /> Export JSON
            </button>
            <button className="btn btn-sm" onClick={onClose} aria-label="Close modal">
              <X size={14} />
            </button>
          </div>
        </div>

        <div style={{ display: 'grid', gap: 14 }}>
          <div>
            <div className="label">1. Request & Linked Channels</div>
            <pre className="diff-box">{JSON.stringify(receipt.request_summary, null, 2)}</pre>
          </div>

          <div>
            <div className="label">2. Verified Facts (Source Systems & Degraded Flag)</div>
            <pre className="diff-box">{JSON.stringify(receipt.verified_facts, null, 2)}</pre>
          </div>

          <div>
            <div className="label">3. Deterministic Policy Decision</div>
            <pre className="diff-box">{JSON.stringify(receipt.policy_decision, null, 2)}</pre>
          </div>

          <div>
            <div className="label">4. Before → After State Diff (Read-back Verified)</div>
            <pre className="diff-box">{JSON.stringify(receipt.state_diff, null, 2)}</pre>
          </div>

          {receipt.approval && (
            <div>
              <div className="label">5. Human Approval & Token Record</div>
              <pre className="diff-box">{JSON.stringify(receipt.approval, null, 2)}</pre>
            </div>
          )}

          <div>
            <div className="label">6. MCP Tool Calls & Agent Hand-offs</div>
            <pre className="diff-box">
              {JSON.stringify(
                { tool_calls: receipt.tool_calls, agent_handoffs: receipt.agent_handoffs },
                null,
                2
              )}
            </pre>
          </div>
        </div>
      </div>
    </div>
  );
}
