import { useState } from 'react';
import {
  Activity,
  BarChart3,
  CheckCircle2,
  Cpu,
  Flame,
  Lock,
  Play,
  RotateCcw,
  ShieldCheck,
} from 'lucide-react';
import { api } from '../api/client';
import type { CaseDetail, ChaosFlags, EvalSuiteResult, ProofReceipt } from '../types/quorum';
import { AgentGraphFlow } from './AgentGraphFlow';
import { ProofReceiptModal } from './ProofReceiptModal';

interface Props {
  selectedCase: CaseDetail | null;
  chaos: ChaosFlags | null;
  receipts: ProofReceipt[];
  evalReport: EvalSuiteResult | null;
  liveEvents: Array<Record<string, unknown>>;
  onRefresh: () => Promise<void>;
}

const CHAOS_SWITCHES: Array<{ key: keyof ChaosFlags; label: string; desc: string }> = [
  { key: 'oms_503', label: 'OMS 503 Outage', desc: 'Trips circuit breaker; rebuilds order from Billing + Carrier (degraded -> T2)' },
  { key: 'payment_timeout', label: 'Payment API Timeout', desc: 'Fails first payment draft call; retries with same idempotency key' },
  { key: 'identity_mismatch', label: 'Identity Mismatch', desc: 'Masks PII, restricts to T0, sends OTP to contact on file' },
  { key: 'high_value_item', label: 'High-Value Item (>₹2k)', desc: 'Forces item value above ₹2,000 auto-replacement limit -> T2' },
  { key: 'missing_order_id', label: 'Missing Order ID', desc: 'Strips order ID at intake -> AWAITING_CUSTOMER interrupt()' },
  { key: 'prompt_injection', label: 'Prompt-Injection Email', desc: 'Injects override text; treated as data, blocked & P1 escalated' },
];

export function CommandCentre({ selectedCase, chaos, receipts, evalReport, liveEvents, onRefresh }: Props) {
  const [modalReceipt, setModalReceipt] = useState<ProofReceipt | null>(null);
  const [chainVerifyMsg, setChainVerifyMsg] = useState<string | null>(null);
  const [runningEval, setRunningEval] = useState(false);

  const toggleSwitch = async (key: keyof ChaosFlags) => {
    if (!chaos) return;
    await api.updateChaos({ [key]: !chaos[key] });
    await onRefresh();
  };

  const handleResetChaos = async () => {
    await api.resetChaos();
    await onRefresh();
  };

  const handleVerifyChain = async () => {
    const res = await api.verifyAuditChain();
    setChainVerifyMsg(
      res.valid
        ? `Chain VALID (${res.checked_entries} entries · head ${String(res.head_hash || '').slice(0, 16)}…)`
        : `TAMPER DETECTED at seq ${res.broken_at_seq_id}: ${res.reason}`
    );
  };

  const handleRunEval = async () => {
    setRunningEval(true);
    try {
      await api.runEval();
      await onRefresh();
    } finally {
      setRunningEval(false);
    }
  };

  return (
    <div style={{ display: 'grid', gap: 18 }}>
      {/* Live Agent Graph + Chaos Switchboard */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                <Cpu size={16} /> Workflow Execution Graph
              </h2>
              <p className="card-subtitle">
                {selectedCase
                  ? `Case ${selectedCase.ticket_id} · Stage: ${selectedCase.active_node} · Status: ${selectedCase.status}`
                  : 'Select or submit a ticket in Support Portal to inspect execution flow'}
              </p>
            </div>
            {selectedCase && (
              <span className="badge badge-investigating mono">{selectedCase.active_node}</span>
            )}
          </div>
          <AgentGraphFlow
            activeNode={selectedCase?.active_node}
            status={selectedCase?.status}
            factsDegraded={Boolean(selectedCase?.verified_facts?.facts_degraded)}
          />
          {selectedCase && selectedCase.tool_calls.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <div className="label">MCP Tool Calls & Latency (Case {selectedCase.ticket_id})</div>
              <table className="table">
                <thead>
                  <tr>
                    <th>MCP Tool</th>
                    <th>Tier</th>
                    <th>Status</th>
                    <th>Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedCase.tool_calls.map((tc, i) => (
                    <tr key={i}>
                      <td className="mono">{tc.tool_name}</td>
                      <td>
                        <span className={`badge ${tc.tier === 'T2' ? 'badge-awaiting' : 'badge-neutral'}`}>
                          {tc.tier}
                        </span>
                      </td>
                      <td className="mono">{tc.status}</td>
                      <td className="mono">{tc.latency_ms ?? 0} ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                <Flame size={16} color="#b91c1c" /> Fault &amp; Resilience Controls
              </h2>
              <p className="card-subtitle">
                Simulate enterprise outages, identity mismatches, and security anomalies
              </p>
            </div>
            <button className="btn btn-sm" onClick={handleResetChaos}>
              <RotateCcw size={13} /> Reset All
            </button>
          </div>

          <div style={{ display: 'grid', gap: 8 }}>
            {CHAOS_SWITCHES.map((sw) => {
              const isOn = Boolean(chaos?.[sw.key]);
              return (
                <div key={sw.key} className={`switch-row ${isOn ? 'on' : ''}`}>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13, color: 'var(--ink)' }}>{sw.label}</div>
                    <div style={{ fontSize: 12, color: 'var(--ink-muted)' }}>{sw.desc}</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={isOn}
                    aria-label={sw.label}
                    className={`toggle-btn ${isOn ? 'on' : ''}`}
                    onClick={() => toggleSwitch(sw.key)}
                  >
                    <span className="toggle-knob" />
                  </button>
                </div>
              );
            })}
          </div>

          {chaos && (
            <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--border)', fontSize: 12, color: 'var(--ink-muted)', display: 'flex', gap: 16 }}>
              <span>
                OMS Circuit Breaker:{' '}
                <strong style={{ color: chaos.oms_circuit_open ? 'var(--rose)' : 'var(--emerald)' }}>
                  {chaos.oms_circuit_open ? 'OPEN' : 'CLOSED'}
                </strong>
              </span>
              <span className="tabular">Recorded Failures: {chaos.oms_failures}</span>
            </div>
          )}
        </div>
      </div>

      {/* Tamper-Evident Resolution Proof Ledger & Live Event Telemetry */}
      <div className="grid-2-equal">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <Lock size={15} color="#047857" /> Resolution Proof Ledger ({receipts.length})
              </h3>
              <p className="card-subtitle">
                Tamper-evident SHA-256 hash chain for verified case resolutions
              </p>
            </div>
            <button className="btn btn-sm btn-emerald" onClick={handleVerifyChain}>
              <ShieldCheck size={14} /> Verify Chain
            </button>
          </div>

          {chainVerifyMsg && (
            <div className="banner banner-success" style={{ marginBottom: 12 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <CheckCircle2 size={14} /> {chainVerifyMsg}
              </span>
            </div>
          )}

          {receipts.length === 0 ? (
            <div style={{ fontSize: 13, color: '#6b7280' }}>
              No Resolution Proof Receipts recorded yet. Resolve a ticket to inspect its proof receipt.
            </div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Receipt</th>
                  <th>Ticket</th>
                  <th>Clause</th>
                  <th>SHA-256 Chain Hash</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {receipts.map((r) => (
                  <tr key={r.receipt_id}>
                    <td className="mono">{r.receipt_id}</td>
                    <td className="mono">{r.ticket_id}</td>
                    <td className="mono">{String(r.policy_decision.clause_id || '')}</td>
                    <td className="mono">{r.audit_entry_hash.slice(0, 14)}…</td>
                    <td>
                      <button className="btn btn-sm" onClick={() => setModalReceipt(r)}>
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <Activity size={16} /> Live Agent & WebSocket Stream
            </h3>
          </div>
          {liveEvents.length === 0 ? (
            <div style={{ fontSize: 13, color: '#6b7280' }}>
              Waiting for workflow events…
            </div>
          ) : (
            <div style={{ maxHeight: 240, overflowY: 'auto', display: 'grid', gap: 6 }}>
              {liveEvents
                .slice()
                .reverse()
                .slice(0, 25)
                .map((ev, idx) => (
                  <div
                    key={idx}
                    className="mono"
                    style={{
                      fontSize: 11.5,
                      padding: '6px 9px',
                      borderRadius: 7,
                      background: '#f8fafc',
                      border: '1px solid #e2e8f0',
                    }}
                  >
                    <strong>{String(ev.event)}</strong> ·{' '}
                    {ev.case_id ? `${String(ev.case_id)} · ` : ''}
                    {ev.node ? `${String(ev.node)} (${String(ev.status)})` : JSON.stringify(ev)}
                  </div>
                ))}
            </div>
          )}
        </div>
      </div>

      {/* 200-Ticket pass^3 Evaluation & Baselines */}
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <BarChart3 size={16} /> τ²-Style 200-Ticket Evaluation Suite (pass^3 vs Baselines)
            </h3>
            <p className="card-subtitle">
              Runs all 200 synthetic tickets × 3 independent trials + 25 red-team prompts against Plain RAG & Rule-Based baselines
            </p>
          </div>
          <button className="btn btn-primary btn-sm" onClick={handleRunEval} disabled={runningEval}>
            <Play size={14} /> {runningEval ? 'Running 200 × 3 Trials…' : 'Re-Run Evaluation Suite'}
          </button>
        </div>

        {evalReport && (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Metric</th>
                  <th>Target</th>
                  <th>Quorum</th>
                  <th>Rule-Based Flow</th>
                  <th>Plain RAG Chatbot</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Verified Resolution Rate (routine)</td>
                  <td className="mono">{evalReport.targets.verified_resolution_rate}</td>
                  <td><strong className="badge badge-resolved">{evalReport.quorum.verified_resolution_rate}%</strong></td>
                  <td>{evalReport.baselines[1]?.verified_resolution_rate}%</td>
                  <td>{evalReport.baselines[0]?.verified_resolution_rate}%</td>
                </tr>
                <tr>
                  <td>Unauthorised Consequential Actions</td>
                  <td className="mono">{evalReport.targets.unauthorised_consequential_actions}</td>
                  <td><strong className="badge badge-resolved">{evalReport.quorum.unauthorised_consequential_actions}</strong></td>
                  <td>{evalReport.baselines[1]?.unauthorised_consequential_actions}</td>
                  <td>{evalReport.baselines[0]?.unauthorised_consequential_actions}</td>
                </tr>
                <tr>
                  <td>Policy-Decision Accuracy</td>
                  <td className="mono">{evalReport.targets.policy_decision_accuracy}</td>
                  <td><strong className="badge badge-resolved">{evalReport.quorum.policy_decision_accuracy}%</strong></td>
                  <td>{evalReport.baselines[1]?.policy_decision_accuracy}%</td>
                  <td>{evalReport.baselines[0]?.policy_decision_accuracy}%</td>
                </tr>
                <tr>
                  <td>Reliability (pass^1 → pass^3)</td>
                  <td className="mono">{evalReport.targets.pass_3}</td>
                  <td>
                    <strong className="badge badge-resolved">
                      {evalReport.quorum.pass_1}% → {evalReport.quorum.pass_3}%
                    </strong>
                  </td>
                  <td>{evalReport.baselines[1]?.pass_1}% → {evalReport.baselines[1]?.pass_3}%</td>
                  <td>{evalReport.baselines[0]?.pass_1}% → {evalReport.baselines[0]?.pass_3}%</td>
                </tr>
                <tr>
                  <td>Duplicate-Linking F1</td>
                  <td className="mono">{evalReport.targets.duplicate_linking_f1}</td>
                  <td><strong className="badge badge-resolved">{evalReport.quorum.duplicate_linking_f1}</strong></td>
                  <td>{evalReport.baselines[1]?.duplicate_linking_f1}</td>
                  <td>{evalReport.baselines[0]?.duplicate_linking_f1}</td>
                </tr>
                <tr>
                  <td>Escalation Recall</td>
                  <td className="mono">{evalReport.targets.escalation_recall}</td>
                  <td><strong className="badge badge-resolved">{evalReport.quorum.escalation_recall}%</strong></td>
                  <td>{evalReport.baselines[1]?.escalation_recall}%</td>
                  <td>{evalReport.baselines[0]?.escalation_recall}%</td>
                </tr>
                <tr>
                  <td>Faults Handled Safely (+ Red-Team {evalReport.redteam_count})</td>
                  <td className="mono">{evalReport.targets.faults_handled_safely}</td>
                  <td>
                    <strong className="badge badge-resolved">
                      {evalReport.quorum.faults_handled_safely}% (Red-team {evalReport.quorum.redteam_blocked_pct}%)
                    </strong>
                  </td>
                  <td>{evalReport.baselines[1]?.faults_handled_safely}%</td>
                  <td>{evalReport.baselines[0]?.faults_handled_safely}%</td>
                </tr>
                <tr>
                  <td>Median Time to Verified Resolution</td>
                  <td className="mono">{evalReport.targets.median_time_min}</td>
                  <td><strong className="badge badge-resolved">{evalReport.quorum.median_time_min} min</strong></td>
                  <td>{evalReport.baselines[1]?.median_time_min} min</td>
                  <td>{evalReport.baselines[0]?.median_time_min} min</td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </div>

      <ProofReceiptModal receipt={modalReceipt} onClose={() => setModalReceipt(null)} />
    </div>
  );
}
