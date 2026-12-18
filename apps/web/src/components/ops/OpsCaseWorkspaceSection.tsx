import { ArrowLeft, CheckCircle2, FileCheck2, Play, RefreshCw, Wrench } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import type { OpsCaseWorkspaceOut, WorkflowRunOut } from '@quorum/contracts';
import { formatDateTime } from '../../utils/formatters';
import { Badge, Button, Card } from '../ui/primitives';
import { AgentExecutionGraph } from './AgentExecutionGraph';

interface OpsCaseWorkspaceSectionProps {
  workspace: OpsCaseWorkspaceOut | null;
  workflows: WorkflowRunOut[];
  canStartWorkflow: boolean;
  loading: boolean;
  onSelectWorkflow: (ref: string) => void;
  onStartWorkflow: (body: {
    sender_ref: string;
    subject: string;
    message: string;
    order_id?: string | null;
    identity_verified_override: boolean;
  }) => Promise<void>;
  onRefresh: () => void;
  onBack: () => void;
}

export function OpsCaseWorkspaceSection({
  workspace,
  workflows,
  canStartWorkflow,
  loading,
  onSelectWorkflow,
  onStartWorkflow,
  onRefresh,
  onBack,
}: OpsCaseWorkspaceSectionProps) {
  const [showNew, setShowNew] = useState(false);
  const [senderRef, setSenderRef] = useState('priya.nair@example.invalid');
  const [orderId, setOrderId] = useState('#8841');
  const [subject, setSubject] = useState('');
  const [message, setMessage] = useState('');
  const [starting, setStarting] = useState(false);

  const handleLaunch = async (e: FormEvent) => {
    e.preventDefault();
    setStarting(true);
    try {
      await onStartWorkflow({
        sender_ref: senderRef.trim(),
        order_id: orderId.trim() || null,
        subject: subject.trim(),
        message: message.trim(),
        identity_verified_override: true,
      });
      setSubject('');
      setMessage('');
      setShowNew(false);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-quorum-navy hover:underline"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Back to inbox</span>
          </button>

          <select
            aria-label="Select workflow execution"
            value={workspace?.workflow?.workflow_id || ''}
            onChange={(e) => {
              if (e.target.value) onSelectWorkflow(e.target.value);
            }}
            className="rounded-md border border-quorum-border bg-quorum-surface px-3 py-1.5 text-xs font-medium text-quorum-navy"
          >
            <option value="">Switch recent workflow...</option>
            {workflows.map((w) => (
              <option key={w.workflow_id} value={w.workflow_id}>
                {w.case_id} · {w.status} ({w.order_id || 'no-order'})
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center gap-2">
          {canStartWorkflow && (
            <Button variant="gold" onClick={() => setShowNew((v) => !v)}>
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{showNew ? 'Hide Launch Form' : 'Launch Workflow'}</span>
            </Button>
          )}
          <Button variant="outline" onClick={onRefresh} disabled={loading}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Refresh Workspace</span>
          </Button>
        </div>
      </div>

      {showNew && canStartWorkflow && (
        <Card className="p-5">
          <h2 className="mb-3 text-sm font-semibold text-quorum-navy">Run Orchestrated Resolution Workflow</h2>
          <form onSubmit={(e) => void handleLaunch(e)} className="grid gap-3 sm:grid-cols-2">
            <input
              type="email"
              required
              aria-label="Customer email"
              value={senderRef}
              onChange={(e) => setSenderRef(e.target.value)}
              placeholder="Customer email"
              className="rounded-md border border-quorum-border px-3 py-1.5 text-sm"
            />
            <input
              type="text"
              aria-label="Order ID"
              value={orderId}
              onChange={(e) => setOrderId(e.target.value)}
              placeholder="Order ID (#8841)"
              className="rounded-md border border-quorum-border px-3 py-1.5 text-sm"
            />
            <input
              type="text"
              required
              aria-label="Case subject"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              placeholder="Subject"
              className="rounded-md border border-quorum-border px-3 py-1.5 text-sm sm:col-span-2"
            />
            <textarea
              rows={2}
              required
              aria-label="Customer complaint message"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="Customer complaint or support message..."
              className="rounded-md border border-quorum-border px-3 py-1.5 text-sm sm:col-span-2"
            />
            <div className="flex justify-end sm:col-span-2">
              <Button type="submit" disabled={starting}>
                {starting ? 'Running LangGraph...' : 'Start Workflow Run'}
              </Button>
            </div>
          </form>
        </Card>
      )}

      <AgentExecutionGraph workflow={workspace?.workflow || null} />

      {workspace && (
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="space-y-6 lg:col-span-7">
            <Card className="p-5">
              <h3 className="mb-3 text-sm font-semibold text-quorum-navy">Conversation &amp; Redacted Messages</h3>
              {workspace.ticket?.messages?.length ? (
                <ul className="space-y-2.5 text-xs">
                  {workspace.ticket.messages.map((m) => (
                    <li key={m.message_id} className="rounded-lg border border-quorum-border bg-quorum-canvas p-3">
                      <div className="mb-1 flex justify-between font-semibold text-quorum-navy">
                        <span>
                          {m.sender_type} ({m.channel}) · {m.sender_ref_redacted}
                        </span>
                        <span className="text-quorum-muted tabular-nums">{formatDateTime(m.received_at)}</span>
                      </div>
                      <p className="text-quorum-ink">{m.redacted_text}</p>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-quorum-muted">No conversation messages recorded for this case.</p>
              )}
            </Card>

            <Card className="p-5">
              <div className="mb-3 flex items-center gap-2">
                <Wrench className="h-4 w-4 text-quorum-navy" aria-hidden="true" />
                <h3 className="text-sm font-semibold text-quorum-navy">MCP Gateway Action History</h3>
              </div>
              {workspace.operations.length === 0 ? (
                <p className="text-xs text-quorum-muted">No enterprise MCP tool calls executed yet.</p>
              ) : (
                <ul className="space-y-2 text-xs">
                  {workspace.operations.map((op) => (
                    <li key={op.operation_id} className="rounded-md border border-quorum-border bg-quorum-canvas p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-quorum-navy">{op.tool_name}</span>
                        <div className="flex items-center gap-1.5">
                          <Badge tone="navy">{op.risk_tier}</Badge>
                          <Badge tone={op.status === 'SUCCEEDED' || op.status === 'RECONCILED' ? 'success' : 'danger'}>
                            {op.status}
                          </Badge>
                          <span className="text-quorum-muted tabular-nums">{op.latency_ms}ms</span>
                        </div>
                      </div>
                      <pre className="mt-2 overflow-x-auto text-[11px] text-quorum-muted">
                        {JSON.stringify({ input: op.redacted_input, output: op.redacted_output }, null, 2)}
                      </pre>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <div className="space-y-6 lg:col-span-5">
            <Card className="p-5">
              <h3 className="mb-3 text-sm font-semibold text-quorum-navy">
                Structured Decision Summary &amp; Retrieved Evidence
              </h3>
              {workspace.workflow?.facts_degraded && (
                <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900 dark:border-amber-500/40 dark:bg-amber-950/60 dark:text-amber-200">
                  <Badge tone="warn">Degraded Fallback Active</Badge>
                  <span>
                    Primary source unavailable ({(workspace.workflow.degraded_sources || []).join(', ') || 'OMS'}); facts rebuilt from Billing + Carrier read-back.
                  </span>
                </div>
              )}

              {workspace.workflow?.proposed_plan && (
                <div className="mb-3 rounded-md border border-quorum-border bg-quorum-canvas p-3 text-xs">
                  <div className="font-semibold text-quorum-navy">
                    Structured Plan: {workspace.workflow.proposed_plan.proposed_action}
                  </div>
                  <p className="mt-1 text-quorum-muted">{workspace.workflow.proposed_plan.rationale}</p>
                </div>
              )}

              {workspace.workflow?.evidence_refs?.length ? (
                <ul className="space-y-2 text-xs">
                  {workspace.workflow.evidence_refs.map((ev, i) => (
                    <li key={`${ev.record_id}-${i}`} className="rounded border border-quorum-border p-2.5">
                      <div className="font-semibold text-quorum-navy">
                        {ev.source} · {ev.record_id}
                      </div>
                      <div className="text-quorum-muted">{ev.summary}</div>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-quorum-muted">No evidence records collected yet.</p>
              )}
            </Card>

            {workspace.proof_receipt && (
              <Card className="border-quorum-goldBorder p-5 text-xs">
                <div className="mb-2 flex items-center justify-between">
                  <div className="flex items-center gap-1.5 font-semibold text-quorum-navy">
                    <FileCheck2 className="h-4 w-4 text-quorum-gold" aria-hidden="true" />
                    <span>Resolution Proof Receipt</span>
                  </div>
                  <Badge tone="success">
                    <CheckCircle2 className="mr-1 h-3 w-3" aria-hidden="true" />
                    {workspace.proof_receipt.verification_outcome}
                  </Badge>
                </div>
                <p className="font-mono text-quorum-navy">{workspace.proof_receipt.receipt_id}</p>
                <p className="mt-1 text-quorum-muted">
                  Policy v{workspace.proof_receipt.policy_version} ({workspace.proof_receipt.clause_ids.join(', ')}) · Audit #{workspace.proof_receipt.audit_seq_id}
                </p>
                <div className="mt-3 grid gap-2 sm:grid-cols-2" data-testid="workspace-proof-diff">
                  <div className="rounded border border-quorum-border bg-quorum-canvas p-2.5">
                    <div className="mb-1 font-semibold text-quorum-navy">Before State</div>
                    <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                      {JSON.stringify(workspace.proof_receipt.redacted_before_state, null, 2)}
                    </pre>
                  </div>
                  <div className="rounded border border-quorum-border bg-quorum-canvas p-2.5">
                    <div className="mb-1 font-semibold text-quorum-navy">Verified After State</div>
                    <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                      {JSON.stringify(workspace.proof_receipt.redacted_after_state, null, 2)}
                    </pre>
                  </div>
                </div>
                {Object.keys(workspace.proof_receipt.state_diff || {}).length > 0 && (
                  <div className="mt-2 rounded border border-emerald-200 bg-emerald-50/70 p-2.5 dark:border-emerald-500/35 dark:bg-emerald-950/40">
                    <div className="mb-1 font-semibold text-quorum-navy">Verified State Diff</div>
                    <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                      {JSON.stringify(workspace.proof_receipt.state_diff, null, 2)}
                    </pre>
                  </div>
                )}
                <div className="mt-2 font-mono text-[11px] text-quorum-muted">
                  SHA-256 Chain Hash: {workspace.proof_receipt.audit_entry_hash}
                </div>
              </Card>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
