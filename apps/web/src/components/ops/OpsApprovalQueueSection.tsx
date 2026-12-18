import { useState } from 'react';
import { AlertCircle, CheckCircle2, HelpCircle, RefreshCw, ShieldCheck, XCircle } from 'lucide-react';
import type { OpsApprovalDetailOut } from '@quorum/contracts';
import { formatCurrencyMinor, formatDateTime } from '../../utils/formatters';
import { Badge, Button, Card } from '../ui/primitives';

interface OpsApprovalQueueSectionProps {
  approvals: OpsApprovalDetailOut[];
  canDecide: boolean;
  userRole: string;
  loading: boolean;
  onRefresh: () => void;
  onOpenCase: (caseRef: string) => void;
  onDecide: (
    approval: OpsApprovalDetailOut,
    decision: 'approve' | 'reject' | 'request_info',
    note: string
  ) => Promise<void>;
}

export function OpsApprovalQueueSection({
  approvals,
  canDecide,
  userRole,
  loading,
  onRefresh,
  onOpenCase,
  onDecide,
}: OpsApprovalQueueSectionProps) {
  const [reviewedMap, setReviewedMap] = useState<Record<string, boolean>>({});
  const [notesMap, setNotesMap] = useState<Record<string, string>>({});
  const [submittingId, setSubmittingId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Human Approval Queue (T2 Governance)</h1>
          <p className="text-xs text-quorum-muted">
            Explicit per-item review of proposed action, policy clauses, amount, and before/after diff. Bulk approval is disabled by security policy.
          </p>
        </div>
        <Button variant="outline" onClick={onRefresh} disabled={loading}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh Queue</span>
        </Button>
      </div>

      {!canDecide && (
        <div className="rounded-lg border border-quorum-goldBorder bg-quorum-goldSoft px-4 py-3 text-xs text-quorum-navy">
          Your current role (<strong>{userRole}</strong>) has read-only access to the approval queue. Explicit approval decisions require Supervisor, Finance Approver, or Tenant Admin authorization.
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMsg}</span>
        </div>
      )}

      {approvals.length === 0 ? (
        <Card className="p-8 text-center text-sm text-quorum-muted">
          No approval requests found.
        </Card>
      ) : (
        <div className="space-y-4">
          {approvals.map((app) => {
            const isActionable = app.status === 'PENDING' || app.status === 'PARTIALLY_APPROVED';
            const roleEligible = app.required_roles.includes(userRole);
            const reviewed = Boolean(reviewedMap[app.approval_id]);
            const noteVal = notesMap[app.approval_id] ?? '';
            const hasDegradedEvidence = (app.evidence_refs || []).some(
              (ev) =>
                ev.source.toLowerCase().includes('degraded') ||
                (ev.provenance || '').toLowerCase().includes('degraded') ||
                ev.summary.toLowerCase().includes('rebuilt')
            );

            return (
              <Card key={app.approval_id} className="overflow-hidden" data-testid={`approval-card-${app.approval_id}`}>
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-quorum-border bg-quorum-canvas px-5 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-semibold text-quorum-navy">{app.approval_id}</span>
                    <Badge tone="navy">Risk {app.risk_tier}</Badge>
                    <Badge tone={isActionable ? 'gold' : app.status === 'APPROVED' ? 'success' : 'danger'}>
                      {app.status}
                    </Badge>
                    {app.requires_dual_approval && <Badge tone="warn">Dual Distinct Approval Required</Badge>}
                    {hasDegradedEvidence && <Badge tone="warn">Degraded Facts (Billing + Carrier)</Badge>}
                  </div>
                  <div className="flex items-center gap-2 text-xs">
                    <button
                      type="button"
                      onClick={() => onOpenCase(app.workflow_id || app.case_id)}
                      className="font-semibold text-quorum-navy hover:underline"
                    >
                      Inspect Case Workspace ({app.case_id})
                    </button>
                  </div>
                </div>

                <div className="space-y-4 p-5 text-xs">
                  <div className="grid gap-4 sm:grid-cols-4">
                    <div>
                      <div className="text-quorum-muted">Exact Proposed Action</div>
                      <div className="mt-0.5 font-semibold text-quorum-navy">{app.proposed_action}</div>
                    </div>
                    <div>
                      <div className="text-quorum-muted">Amount &amp; Order</div>
                      <div className="mt-0.5 font-semibold text-quorum-navy tabular-nums">
                        {formatCurrencyMinor(app.amount_minor, app.currency)} · {app.order_id || '—'}
                      </div>
                    </div>
                    <div>
                      <div className="text-quorum-muted">Policy Citations</div>
                      <div className="mt-0.5 font-semibold text-quorum-navy">
                        v{app.policy_version} ({app.clause_ids.join(', ') || app.rule_id || '—'})
                      </div>
                    </div>
                    <div>
                      <div className="text-quorum-muted">Evidence Freshness &amp; Expiry</div>
                      <div className="mt-0.5 font-medium text-quorum-navy">{app.evidence_freshness_label}</div>
                      <div className="text-[11px] text-quorum-muted tabular-nums">Expires {formatDateTime(app.expires_at)}</div>
                    </div>
                  </div>

                  <div
                    className="rounded-lg border border-quorum-border bg-quorum-canvas p-3.5"
                    data-testid={`approval-governance-${app.approval_id}`}
                  >
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-quorum-navy">
                        {app.requires_dual_approval ? 'Dual-Control T2 Approval Chain' : 'T2 Approval Chain'}
                      </span>
                      <span className="text-[11px] text-quorum-muted">
                        Required roles: {app.required_roles.join(', ')}
                      </span>
                    </div>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="rounded-md border border-quorum-border bg-quorum-surface p-2.5">
                        <div className="text-[11px] uppercase tracking-wide text-quorum-muted">First Approver</div>
                        {app.approver_1_user_id ? (
                          <>
                            <div className="mt-0.5 font-semibold text-quorum-navy">
                              {app.approver_1_user_id} ({app.approver_1_role || 'approver'})
                            </div>
                            <div className="text-[11px] text-emerald-700 dark:text-emerald-300 tabular-nums">
                              Signed {app.approved_1_at ? formatDateTime(app.approved_1_at) : 'recorded'}
                            </div>
                          </>
                        ) : (
                          <div className="mt-0.5 text-quorum-muted">Awaiting first authorized approver</div>
                        )}
                      </div>

                      <div className="rounded-md border border-quorum-border bg-quorum-surface p-2.5">
                        <div className="text-[11px] uppercase tracking-wide text-quorum-muted">Second Approver</div>
                        {!app.requires_dual_approval ? (
                          <div className="mt-0.5 text-quorum-muted">Not required under current policy threshold</div>
                        ) : app.approver_2_user_id ? (
                          <>
                            <div className="mt-0.5 font-semibold text-quorum-navy">
                              {app.approver_2_user_id} ({app.approver_2_role || 'approver'})
                            </div>
                            <div className="text-[11px] text-emerald-700 dark:text-emerald-300 tabular-nums">
                              Signed {app.approved_2_at ? formatDateTime(app.approved_2_at) : 'recorded'}
                            </div>
                          </>
                        ) : (
                          <div className="mt-0.5 font-medium text-amber-700 dark:text-amber-300">
                            Pending distinct co-signer (same approver blocked)
                          </div>
                        )}
                      </div>
                    </div>
                    <div className="mt-2.5 text-[11px] text-quorum-muted">
                      <strong className="text-quorum-navy">Pending conditions:</strong>{' '}
                      {app.status === 'APPROVED'
                        ? 'All required approvals verified; single-use credential minted.'
                        : app.status === 'REJECTED' || app.status === 'EXPIRED'
                        ? `Closed as ${app.status}; execution blocked.`
                        : app.requires_dual_approval && app.status === 'PARTIALLY_APPROVED'
                        ? `1 of 2 distinct signatures recorded (${app.approver_1_user_id} already signed). A second authorized user must co-sign before MCP execution can proceed.`
                        : app.requires_dual_approval
                        ? '2 distinct authorized approvers must independently confirm before MCP execution can proceed.'
                        : '1 authorized T2 approver confirmation required prior to execution.'}
                    </div>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="rounded-md border border-quorum-border bg-quorum-canvas p-3">
                      <div className="mb-1 font-semibold text-quorum-navy">Before State Preview</div>
                      <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                        {JSON.stringify(app.before_preview, null, 2)}
                      </pre>
                    </div>
                    <div className="rounded-md border border-quorum-border bg-quorum-canvas p-3">
                      <div className="mb-1 font-semibold text-quorum-navy">Proposed After State &amp; Parameters</div>
                      <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                        {JSON.stringify({ after: app.after_preview, parameters: app.parameters }, null, 2)}
                      </pre>
                    </div>
                  </div>

                  {isActionable && canDecide && (
                    <div className="space-y-3 rounded-lg border border-quorum-navy/20 bg-quorum-navySoft/40 p-4">
                      {!roleEligible && (
                        <p className="text-xs font-medium text-rose-800 dark:text-rose-300">
                          Required roles for this action: {app.required_roles.join(', ')}. Backend authorization will deny {userRole}.
                        </p>
                      )}

                      <label className="flex items-start gap-2 text-xs font-medium text-quorum-navy">
                        <input
                          type="checkbox"
                          checked={reviewed}
                          onChange={(e) => setReviewedMap((p) => ({ ...p, [app.approval_id]: e.target.checked }))}
                          className="mt-0.5 accent-quorum-blue"
                        />
                        <span>
                          I explicitly reviewed action <strong>{app.proposed_action}</strong> ({formatCurrencyMinor(app.amount_minor, app.currency)}), policy clauses ({app.clause_ids.join(', ')}), and before/after state preview.
                        </span>
                      </label>

                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="text"
                          aria-label={`Review rationale for ${app.approval_id}`}
                          placeholder="Required review rationale note..."
                          value={noteVal}
                          onChange={(e) => setNotesMap((p) => ({ ...p, [app.approval_id]: e.target.value }))}
                          className="min-w-[240px] flex-1 rounded-md border border-quorum-border bg-quorum-surface px-3 py-1.5 text-xs text-quorum-ink"
                        />

                        <Button
                          variant="default"
                          disabled={!reviewed || submittingId === app.approval_id}
                          onClick={async () => {
                            setErrorMsg(null);
                            setSubmittingId(app.approval_id);
                            try {
                              await onDecide(app, 'approve', noteVal.trim() || 'Reviewed exact parameters and approved');
                            } catch (err) {
                              setErrorMsg(err instanceof Error ? err.message : 'Approval failed');
                            } finally {
                              setSubmittingId(null);
                            }
                          }}
                        >
                          <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Approve Exact Action</span>
                        </Button>

                        <Button
                          variant="outline"
                          disabled={!reviewed || submittingId === app.approval_id}
                          onClick={async () => {
                            setErrorMsg(null);
                            setSubmittingId(app.approval_id);
                            try {
                              await onDecide(app, 'request_info', noteVal.trim() || 'Additional verified evidence required');
                            } catch (err) {
                              setErrorMsg(err instanceof Error ? err.message : 'Request info failed');
                            } finally {
                              setSubmittingId(null);
                            }
                          }}
                        >
                          <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Request Info</span>
                        </Button>

                        <Button
                          variant="destructive"
                          disabled={!reviewed || submittingId === app.approval_id}
                          onClick={async () => {
                            setErrorMsg(null);
                            setSubmittingId(app.approval_id);
                            try {
                              await onDecide(app, 'reject', noteVal.trim() || 'Rejected after manual policy review');
                            } catch (err) {
                              setErrorMsg(err instanceof Error ? err.message : 'Rejection failed');
                            } finally {
                              setSubmittingId(null);
                            }
                          }}
                        >
                          <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Reject</span>
                        </Button>
                      </div>
                    </div>
                  )}

                  {app.status === 'APPROVED' && (
                    <div className="flex items-center gap-1.5 text-xs font-medium text-emerald-800">
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      <span>Approved cleanly ({app.decision_note || 'Authorized'})</span>
                    </div>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
