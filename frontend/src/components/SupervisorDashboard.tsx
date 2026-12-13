import { useEffect, useState } from 'react';
import {
  AlertOctagon,
  Banknote,
  Check,
  Edit3,
  FileWarning,
  ShieldAlert,
  Users,
  XCircle,
} from 'lucide-react';
import { api, type AuthUserInfo } from '../api/client';
import type { ApprovalItem, HandoffItem, RefundDraftItem } from '../types/quorum';

interface Props {
  approvals: ApprovalItem[];
  handoffs: HandoffItem[];
  refunds: RefundDraftItem[];
  fraudQueue: Array<Record<string, unknown>>;
  currentUser?: AuthUserInfo | null;
  onRefresh: (focusCaseId?: string) => Promise<void>;
}

export function SupervisorDashboard({ approvals, handoffs, refunds, fraudQueue, currentUser, onRefresh }: Props) {
  const [approverId, setApproverId] = useState('supervisor-1');
  const [secondApproverId, setSecondApproverId] = useState('supervisor-2');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editAmount, setEditAmount] = useState('');
  const [note, setNote] = useState('');
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (currentUser?.authenticated && currentUser.role === 'supervisor') {
      setApproverId(currentUser.user_id);
    }
  }, [currentUser?.authenticated, currentUser?.role, currentUser?.user_id]);

  const handleDecision = async (item: ApprovalItem, decision: 'approve' | 'reject' | 'edit') => {
    setBusyId(item.approval_id);
    setError(null);
    setFeedback(null);
    try {
      const res = await api.decideApproval(item.approval_id, {
        approver_id: approverId,
        decision,
        note: note || undefined,
        edited_payload:
          decision === 'edit' && editAmount ? { amount: Number(editAmount) } : undefined,
      });
      if (res.message) setFeedback(res.message);
      setEditingId(null);
      setEditAmount('');
      setNote('');
      await onRefresh(item.case_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval action failed');
    } finally {
      setBusyId(null);
    }
  };

  const handleReleaseRefund = async (rf: RefundDraftItem) => {
    setBusyId(rf.refund_id);
    setError(null);
    setFeedback(null);
    try {
      const res = await api.releaseRefund(
        rf.refund_id,
        approverId,
        rf.requires_second_approver ? secondApproverId : undefined
      );
      setFeedback(`Refund ${res.refund_id} released by human operator (${approverId}).`);
      await onRefresh(rf.ticket_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Refund release failed');
    } finally {
      setBusyId(null);
    }
  };

  const pendingApprovals = approvals.filter((a) => a.status === 'PENDING' || a.status === 'FIRST_APPROVED');
  const resolvedApprovals = approvals.filter((a) => a.status === 'APPROVED' || a.status === 'REJECTED');

  return (
    <div style={{ display: 'grid', gap: 18 }}>
      {/* Top Operator Bar */}
      <div className="card" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <h2 className="card-title">
            <Users size={17} /> Supervisor Approval & Escalation Dashboard
          </h2>
          <p className="card-subtitle">
            Humans hold money and every T2 consequential action. Single-use approval tokens are enforced in the MCP tool layer.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
          <div>
            <span className="label" style={{ marginBottom: 2 }}>Active Approver ID</span>
            <select className="select" value={approverId} onChange={(e) => setApproverId(e.target.value)}>
              <option value="supervisor-1">supervisor-1 (L2 Lead)</option>
              <option value="supervisor-2">supervisor-2 (Finance Ops)</option>
              <option value="cx-director">cx-director (Senior Approver)</option>
            </select>
          </div>
          <div>
            <span className="label" style={{ marginBottom: 2 }}>2nd Approver (&gt; ₹10,000)</span>
            <select className="select" value={secondApproverId} onChange={(e) => setSecondApproverId(e.target.value)}>
              <option value="supervisor-2">supervisor-2 (Finance Ops)</option>
              <option value="cx-director">cx-director (Senior Approver)</option>
              <option value="supervisor-1">supervisor-1 (L2 Lead)</option>
            </select>
          </div>
        </div>
      </div>

      {error && (
        <div className="badge badge-escalated" style={{ padding: '10px 14px', borderRadius: 10 }}>
          <AlertOctagon size={15} /> {error}
        </div>
      )}
      {feedback && (
        <div className="badge badge-resolved" style={{ padding: '10px 14px', borderRadius: 10 }}>
          <Check size={15} /> {feedback}
        </div>
      )}

      {/* Pending T2 Approval Cards */}
      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            <ShieldAlert size={16} color="#d97706" /> T2 Approval Cards ({pendingApprovals.length} pending)
          </h3>
        </div>

        {pendingApprovals.length === 0 ? (
          <div style={{ fontSize: 13, color: '#6b7280', padding: '14px 0' }}>
            No pending T2 approval requests. Submit a high-value item (&gt; ₹2,000), degraded-fact case, or refund request in the Customer Portal.
          </div>
        ) : (
          <div style={{ display: 'grid', gap: 14 }}>
            {pendingApprovals.map((item) => (
              <div
                key={item.approval_id}
                style={{
                  border: '1px solid #fcd34d',
                  background: '#fffdf7',
                  borderRadius: 10,
                  padding: 15,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                  <div>
                    <span className="mono" style={{ fontWeight: 700, fontSize: 14, color: '#0f2744' }}>
                      {item.approval_id} · Ticket {item.ticket_id}
                    </span>
                    <div style={{ fontSize: 12.5, color: '#4b5563', marginTop: 2 }}>
                      Action: <strong className="mono">{item.action}</strong> · Amount:{' '}
                      <strong>₹{item.amount.toLocaleString()}</strong> · Policy:{' '}
                      <span className="mono">{item.clause_id}</span> (v{item.policy_version})
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                    <span className="badge badge-awaiting">{item.tier}</span>
                    <span className="badge badge-awaiting">{item.status}</span>
                    {item.requires_second_approver && (
                      <span className="badge badge-escalated">Dual Approver (&gt; ₹10,000)</span>
                    )}
                    {item.risk_flags.map((rf) => (
                      <span key={rf} className="badge badge-escalated mono">
                        {rf}
                      </span>
                    ))}
                  </div>
                </div>

                {item.approver_1 && (
                  <div style={{ fontSize: 12, color: '#92400e', marginTop: 8 }}>
                    First approval signed by <strong className="mono">{item.approver_1}</strong>. Switch Active Approver above to a different person for 2nd sign-off.
                  </div>
                )}

                <div className="grid-2" style={{ marginTop: 12 }}>
                  <div>
                    <div className="label">Before State (Snapshot)</div>
                    <pre className="diff-box">{JSON.stringify(item.before_state, null, 2)}</pre>
                  </div>
                  <div>
                    <div className="label">Expected After State</div>
                    <pre className="diff-box">{JSON.stringify(item.expected_after_state, null, 2)}</pre>
                  </div>
                </div>

                {editingId === item.approval_id && (
                  <div style={{ display: 'flex', gap: 10, marginTop: 10, flexWrap: 'wrap' }}>
                    <input
                      className="input"
                      style={{ maxWidth: 200 }}
                      type="number"
                      placeholder="Edited amount (₹)"
                      value={editAmount}
                      onChange={(e) => setEditAmount(e.target.value)}
                    />
                    <input
                      className="input"
                      style={{ flex: 1 }}
                      placeholder="Supervisor decision note"
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                    />
                  </div>
                )}

                <div style={{ display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
                  <button
                    className="btn btn-emerald"
                    disabled={busyId === item.approval_id}
                    onClick={() => handleDecision(item, editingId === item.approval_id ? 'edit' : 'approve')}
                  >
                    <Check size={14} />{' '}
                    {busyId === item.approval_id
                      ? 'Minting Single-Use Token…'
                      : item.requires_second_approver && !item.approver_1
                      ? 'Sign 1st Approval'
                      : item.requires_second_approver && item.approver_1
                      ? 'Sign 2nd Approval & Mint Token'
                      : 'Approve & Mint Single-Use Token'}
                  </button>
                  <button
                    className="btn"
                    onClick={() => {
                      setEditingId(editingId === item.approval_id ? null : item.approval_id);
                      setEditAmount(String(item.amount));
                    }}
                  >
                    <Edit3 size={14} /> Edit Payload
                  </button>
                  <button
                    className="btn btn-rose"
                    disabled={busyId === item.approval_id}
                    onClick={() => handleDecision(item, 'reject')}
                  >
                    <XCircle size={14} /> Reject
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Refund Drafts (Human-only Release) */}
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <Banknote size={16} /> Staged Refund Drafts (Human-Only Release)
            </h3>
            <p className="card-subtitle">
              Agents can only call stage_refund_draft. Release happens strictly here in the human dashboard.
            </p>
          </div>
        </div>
        {refunds.length === 0 ? (
          <div style={{ fontSize: 13, color: '#6b7280' }}>No refund drafts staged yet.</div>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Refund ID</th>
                <th>Ticket / Order</th>
                <th>Amount</th>
                <th>Approvers</th>
                <th>Status</th>
                <th>Human Release</th>
              </tr>
            </thead>
            <tbody>
              {refunds.map((rf) => (
                <tr key={rf.refund_id}>
                  <td className="mono">{rf.refund_id}</td>
                  <td className="mono">{rf.ticket_id} / {rf.order_id}</td>
                  <td>₹{rf.amount.toLocaleString()}</td>
                  <td className="mono">
                    {rf.approver_1 || '—'} {rf.requires_second_approver ? `+ ${rf.approver_2 || 'needed'}` : ''}
                  </td>
                  <td>
                    <span className={`badge ${rf.status === 'RELEASED' ? 'badge-resolved' : 'badge-awaiting'}`}>
                      {rf.status}
                    </span>
                  </td>
                  <td>
                    {rf.status !== 'RELEASED' ? (
                      <button
                        className="btn btn-sm btn-emerald"
                        disabled={busyId === rf.refund_id}
                        onClick={() => handleReleaseRefund(rf)}
                      >
                        Release Funds
                      </button>
                    ) : (
                      <span style={{ fontSize: 12, color: '#059669' }}>Settled</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Department Hand-offs & Fraud Escalation Queue */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <FileWarning size={16} /> Department Hand-Off Queue ({handoffs.length})
            </h3>
          </div>
          {handoffs.length === 0 ? (
            <div style={{ fontSize: 13, color: '#6b7280' }}>No department sub-tickets opened yet.</div>
          ) : (
            <div style={{ display: 'grid', gap: 10 }}>
              {handoffs.map((h) => (
                <div key={h.handoff_id} style={{ border: '1px solid #dde3ec', borderRadius: 9, padding: 11 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span className="mono" style={{ fontWeight: 700, fontSize: 13 }}>
                      {h.handoff_id} · {h.department}
                    </span>
                    <span className="badge badge-investigating">SLA {h.sla_hours}h</span>
                  </div>
                  <div style={{ fontSize: 12.5, color: '#374151', marginTop: 4 }}>{h.summary}</div>
                  <div className="mono" style={{ fontSize: 11, color: '#6b7280', marginTop: 4 }}>
                    Ticket {h.ticket_id} · Evidence Pack: {JSON.stringify(h.evidence_pack)}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <AlertOctagon size={16} color="#dc2626" /> Security, Fraud & Approval History
            </h3>
          </div>
          {fraudQueue.length === 0 && resolvedApprovals.length === 0 ? (
            <div style={{ fontSize: 13, color: '#6b7280' }}>No escalations or finalized approvals yet.</div>
          ) : (
            <div style={{ display: 'grid', gap: 8 }}>
              {fraudQueue.map((fq) => (
                <div key={String(fq.case_id)} style={{ border: '1px solid #fecaca', background: '#fef2f2', borderRadius: 9, padding: 10 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span className="mono" style={{ fontWeight: 700, fontSize: 12.5 }}>
                      {String(fq.case_id)} · {String(fq.priority)}
                    </span>
                    <span className="badge badge-escalated">
                      {fq.fraud_flagged ? 'FRAUD FLAG' : String(fq.status)}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, color: '#7f1d1d', marginTop: 3 }}>
                    {String(fq.subject)} → {String(fq.assigned_team)}
                  </div>
                </div>
              ))}
              {resolvedApprovals.map((a) => (
                <div key={a.approval_id} style={{ border: '1px solid #dde3ec', borderRadius: 9, padding: 9 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span className="mono" style={{ fontSize: 12, fontWeight: 600 }}>
                      {a.approval_id} · {a.ticket_id} ({a.action})
                    </span>
                    <span className={`badge ${a.status === 'APPROVED' ? 'badge-resolved' : 'badge-escalated'}`}>
                      {a.status}
                    </span>
                  </div>
                  <div style={{ fontSize: 11.5, color: '#4b5563', marginTop: 2 }}>
                    Approvers: {a.approver_1 || '—'} {a.approver_2 ? `& ${a.approver_2}` : ''}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
