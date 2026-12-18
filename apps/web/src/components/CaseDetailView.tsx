import { useState, type ChangeEvent, type FormEvent } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  FileCheck2,
  MessageSquare,
  Paperclip,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Star,
} from 'lucide-react';
import type { PortalAccountOut, PortalCaseDetail } from '@quorum/contracts';
import { ApiClientError, portalApi } from '../api/client';
import { formatCurrencyMinor, formatDateTime, getStatusPresentation } from '../utils/formatters';
import { OtpVerificationPanel } from './OtpVerificationPanel';

interface CaseDetailViewProps {
  detail: PortalCaseDetail;
  account: PortalAccountOut;
  loading: boolean;
  onBack: () => void;
  onRefresh: () => Promise<void>;
  onUpdated: (next: PortalCaseDetail) => void;
}

export function CaseDetailView({
  detail,
  account,
  loading,
  onBack,
  onRefresh,
  onUpdated,
}: CaseDetailViewProps) {
  const [clarificationText, setClarificationText] = useState('');
  const [orderClarify, setOrderClarify] = useState(detail.order_id || '');
  const [submittingClarify, setSubmittingClarify] = useState(false);

  const [uploadingFile, setUploadingFile] = useState(false);
  const [uploadFeedback, setUploadFeedback] = useState<string | null>(null);

  const [otpChallengeId, setOtpChallengeId] = useState<string | undefined>(undefined);
  const [otpCode, setOtpCode] = useState<string | undefined>(undefined);

  const [rating, setRating] = useState<number>(5);
  const [resolvedConfirmed, setResolvedConfirmed] = useState(true);
  const [feedbackComment, setFeedbackComment] = useState('');
  const [submittingFeedback, setSubmittingFeedback] = useState(false);

  const [reopenReason, setReopenReason] = useState('');
  const [showReopenForm, setShowReopenForm] = useState(false);
  const [reopening, setReopening] = useState(false);

  const [actionError, setActionError] = useState<string | null>(null);

  const st = getStatusPresentation(detail.status);
  const isRefundPendingSettlement = detail.verified_actions.some(
    (v) => v.action_type === 'stage_refund_draft'
  );
  const stagesSeen = new Set((detail.timeline || []).map((t) => String(t.stage || '').toLowerCase()));
  const hasIntake =
    stagesSeen.has('intake') ||
    detail.timeline.length > 0 ||
    detail.messages.length > 0;
  const hasClassification =
    stagesSeen.has('classification') ||
    stagesSeen.has('classifier') ||
    ['AWAITING_APPROVAL', 'COMPLETED', 'PENDING_EXTERNAL_ACTION', 'VERIFIED_PARTIAL_COMPLETION', 'ESCALATED'].includes(
      detail.status
    );
  const hasPolicy =
    stagesSeen.has('policy') ||
    stagesSeen.has('policy_verifier') ||
    detail.approval_pending ||
    detail.approval_summary.status !== 'NOT_REQUIRED' ||
    ['COMPLETED', 'PENDING_EXTERNAL_ACTION', 'VERIFIED_PARTIAL_COMPLETION'].includes(detail.status);
  const hasExecutionOrApproval =
    stagesSeen.has('execution') ||
    stagesSeen.has('executor') ||
    stagesSeen.has('approval') ||
    detail.verified_actions.length > 0 ||
    detail.approval_summary.status === 'APPROVED';
  const hasVerification =
    Boolean(detail.proof_receipt) ||
    detail.verified_actions.length > 0 ||
    ['COMPLETED', 'PENDING_EXTERNAL_ACTION', 'VERIFIED_PARTIAL_COMPLETION'].includes(detail.status);
  const hasCommunicated =
    Boolean(detail.proof_receipt) ||
    ['COMPLETED', 'PENDING_EXTERNAL_ACTION', 'VERIFIED_PARTIAL_COMPLETION'].includes(detail.status);

  const pipelineStages = [
    { label: 'Complaint Received', done: hasIntake, active: detail.status === 'AWAITING_CUSTOMER' },
    { label: 'Classification', done: hasClassification, active: false },
    { label: 'Policy Evaluation', done: hasPolicy, active: false },
    {
      label: 'Execution / Approval',
      done: hasExecutionOrApproval,
      active: detail.status === 'AWAITING_APPROVAL' || detail.approval_summary.status === 'PARTIALLY_APPROVED',
    },
    { label: 'Independent Verification', done: hasVerification, active: false },
    { label: 'Resolution Communicated', done: hasCommunicated, active: false },
  ];

  const handleFileChange = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingFile(true);
    setActionError(null);
    setUploadFeedback(null);
    try {
      const uploaded = await portalApi.uploadAttachment(detail.workflow_id, file);
      setUploadFeedback(`Uploaded ${uploaded.filename} (scan status: ${uploaded.scan_status}).`);
      await onRefresh();
    } catch (err) {
      setActionError(err instanceof ApiClientError ? err.message : 'Attachment upload failed security scan.');
    } finally {
      setUploadingFile(false);
      e.target.value = '';
    }
  };

  const handleSubmitClarification = async (e: FormEvent) => {
    e.preventDefault();
    if (clarificationText.trim().length < 2) {
      setActionError('Please enter your clarification response.');
      return;
    }
    setSubmittingClarify(true);
    setActionError(null);
    try {
      const updated = await portalApi.submitClarification(detail.workflow_id, {
        message: clarificationText.trim(),
        order_id: orderClarify.trim() || null,
        otp_challenge_id: otpChallengeId || null,
        otp_code: otpCode || null,
      });
      setClarificationText('');
      onUpdated(updated);
    } catch (err) {
      setActionError(err instanceof ApiClientError ? err.message : 'Unable to submit clarification.');
    } finally {
      setSubmittingClarify(false);
    }
  };

  const handleSubmitFeedback = async (e: FormEvent) => {
    e.preventDefault();
    setSubmittingFeedback(true);
    setActionError(null);
    try {
      await portalApi.submitFeedback(detail.workflow_id, {
        rating,
        resolved_confirmed: resolvedConfirmed,
        comment: feedbackComment.trim(),
      });
      setFeedbackComment('');
      await onRefresh();
    } catch (err) {
      setActionError(err instanceof ApiClientError ? err.message : 'Unable to save feedback.');
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handleReopen = async (e: FormEvent) => {
    e.preventDefault();
    if (reopenReason.trim().length < 5) {
      setActionError('Please describe why you are reopening this case (minimum 5 characters).');
      return;
    }
    setReopening(true);
    setActionError(null);
    try {
      const reopened = await portalApi.reopenCase(detail.workflow_id, { reason: reopenReason.trim() });
      setReopenReason('');
      setShowReopenForm(false);
      onUpdated(reopened);
    } catch (err) {
      setActionError(err instanceof ApiClientError ? err.message : 'Unable to reopen case.');
    } finally {
      setReopening(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-quorum-blue hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Back to case history</span>
        </button>

        <button
          type="button"
          onClick={() => void onRefresh()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1.5 text-xs font-medium text-quorum-ink hover:bg-quorum-elevated disabled:opacity-50"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Reconcile Status</span>
        </button>
      </div>

      {actionError && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{actionError}</span>
        </div>
      )}

      <section className="space-y-4 rounded-2xl border border-quorum-border bg-quorum-surface p-6 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2 text-xs text-quorum-muted tabular-nums">
              <span className="font-mono font-semibold text-quorum-blue">{detail.case_id}</span>
              {detail.ticket_id && <span>· Ticket {detail.ticket_id}</span>}
              {detail.order_id && <span>· Order {detail.order_id}</span>}
              {detail.reopened_count > 0 && (
                <span className="rounded bg-amber-50 px-2 py-0.5 font-medium text-amber-800 dark:bg-amber-950/60 dark:text-amber-200">
                  Reopened ({detail.reopened_count})
                </span>
              )}
            </div>
            <h1 className="text-xl font-semibold text-quorum-navy">{detail.subject}</h1>
            {detail.customer_reply && (
              <p className="text-sm text-quorum-muted">{detail.customer_reply}</p>
            )}
          </div>

          <span
            data-testid="case-status-badge"
            className={`inline-flex items-center rounded-full border px-3 py-1 text-xs font-semibold ${st.className}`}
          >
            {st.label}
          </span>
        </div>

        <ol
          aria-label="Resolution lifecycle stages"
          data-testid="case-pipeline-stages"
          className="grid gap-2 border-t border-quorum-border pt-4 sm:grid-cols-3 lg:grid-cols-6"
        >
          {pipelineStages.map((stage, idx) => (
            <li
              key={stage.label}
              className={`rounded-lg border px-2.5 py-2 text-[11px] font-medium ${
                stage.done
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-500/35 dark:bg-emerald-950/50 dark:text-emerald-200'
                  : stage.active
                    ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/50 dark:text-amber-200'
                    : 'border-quorum-border bg-quorum-canvas text-quorum-muted'
              }`}
            >
              <span className="block font-mono text-[10px] opacity-75">Stage {idx + 1}</span>
              <span className="block font-semibold">{stage.label}</span>
            </li>
          ))}
        </ol>
      </section>

      <div className="grid gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-8">
          {(detail.approval_pending ||
            detail.approval_summary.status === 'AWAITING_APPROVAL' ||
            detail.approval_summary.status === 'PARTIALLY_APPROVED') && (
            <section
              data-testid="approval-pending-banner"
              className="rounded-xl border border-amber-300/70 bg-quorum-goldSoft p-5"
            >
              <div className="flex items-start gap-3">
                <Clock className="mt-0.5 h-5 w-5 shrink-0 text-quorum-gold" aria-hidden="true" />
                <div className="space-y-1">
                  <h2 className="text-sm font-semibold text-quorum-navy">
                    Approval Pending Specialist Authorization ({detail.approval_summary.approvals_completed}/{detail.approval_summary.approvals_required})
                  </h2>
                  <p className="text-sm text-quorum-ink">{detail.approval_summary.summary}</p>
                  <p className="text-xs text-quorum-muted">
                    Quorum protects high-value replacements and refund drafts with authenticated human approval.
                    Your portal updates automatically as soon as review completes.
                  </p>
                </div>
              </div>
            </section>
          )}

          {detail.escalation_summary?.escalated && (
            <section
              data-testid="escalation-banner"
              className="rounded-xl border border-rose-200 bg-rose-50 p-5 dark:border-rose-500/40 dark:bg-rose-950/60"
            >
              <div className="flex items-start gap-3">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-rose-600 dark:text-rose-300" aria-hidden="true" />
                <div className="space-y-1">
                  <h2 className="text-sm font-semibold text-rose-900 dark:text-rose-100">
                    Escalated to Specialist Review
                  </h2>
                  <p className="text-sm text-rose-800 dark:text-rose-200">{detail.escalation_summary.reason}</p>
                  <p className="text-xs text-rose-700 dark:text-rose-300">{detail.escalation_summary.guidance}</p>
                </div>
              </div>
            </section>
          )}

          {detail.can_submit_clarification && (
            <section
              data-testid="clarification-card"
              className="space-y-4 rounded-xl border border-quorum-goldBorder bg-quorum-goldSoft p-5"
            >
              <div className="space-y-1">
                <h2 className="text-sm font-semibold text-quorum-navy">Clarification Requested</h2>
                <p className="text-sm text-quorum-ink">
                  {detail.clarification_question ||
                    'Please provide the requested details or supporting photo evidence so we can proceed.'}
                </p>
              </div>

              {!account.otp_verified && (
                <OtpVerificationPanel
                  compact
                  account={account}
                  onVerified={(cid, code) => {
                    setOtpChallengeId(cid);
                    setOtpCode(code);
                  }}
                />
              )}

              <div className="rounded-lg border border-quorum-border bg-quorum-surface p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold text-quorum-navy">
                      Attach Supporting Evidence (PNG, JPG, PDF, TXT)
                    </p>
                    <p className="text-[11px] text-quorum-muted">
                      Every upload is MIME-verified and malware-scanned prior to linking.
                    </p>
                  </div>
                  <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-canvas px-3 py-1.5 text-xs font-semibold text-quorum-ink hover:bg-quorum-elevated">
                    <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{uploadingFile ? 'Scanning...' : 'Upload file'}</span>
                    <input
                      type="file"
                      accept=".png,.jpg,.jpeg,.pdf,.txt"
                      onChange={(e) => void handleFileChange(e)}
                      disabled={uploadingFile}
                      className="sr-only"
                    />
                  </label>
                </div>
                {uploadFeedback && (
                  <p role="status" className="mt-2 text-xs font-medium text-emerald-700 dark:text-emerald-300">
                    {uploadFeedback}
                  </p>
                )}
              </div>

              <form onSubmit={(e) => void handleSubmitClarification(e)} className="space-y-3">
                {!detail.order_id && (
                  <div>
                    <label htmlFor="clarify-order-id" className="mb-1 block text-xs font-semibold text-quorum-navy">
                      Order ID (if missing)
                    </label>
                    <input
                      id="clarify-order-id"
                      type="text"
                      value={orderClarify}
                      onChange={(e) => setOrderClarify(e.target.value)}
                      placeholder="e.g., #8841"
                      className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1.5 text-sm focus:border-quorum-blue focus:outline-none"
                    />
                  </div>
                )}

                <div>
                  <label htmlFor="clarify-message" className="mb-1 block text-xs font-semibold text-quorum-navy">
                    Your response
                  </label>
                  <textarea
                    id="clarify-message"
                    rows={3}
                    required
                    value={clarificationText}
                    onChange={(e) => setClarificationText(e.target.value)}
                    placeholder="Describe the issue or physical damage clearly (for example: cracked screen and bent bezel)."
                    className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3 py-2 text-sm focus:border-quorum-blue focus:outline-none"
                  />
                </div>

                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={submittingClarify}
                    className="rounded-lg bg-quorum-blue px-4 py-2 text-xs font-semibold text-white hover:bg-quorum-blueHover disabled:opacity-60"
                  >
                    {submittingClarify ? 'Sending response...' : 'Submit Clarification'}
                  </button>
                </div>
              </form>
            </section>
          )}

          {detail.verified_actions.length > 0 && (
            <section
              data-testid="verified-actions-card"
              className="rounded-xl border border-quorum-border bg-quorum-surface p-5 shadow-card"
            >
              <div className="mb-3 flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                <h2 className="text-sm font-semibold text-quorum-navy">Verified Action Summary</h2>
              </div>
              <div className="space-y-3">
                {detail.verified_actions.map((act, idx) => (
                  <div
                    key={`${act.action_type}-${idx}`}
                    className="rounded-lg border border-quorum-border bg-quorum-canvas p-3.5 text-sm"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-quorum-navy">{act.outcome_label}</span>
                      <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                        {act.status.replace(/_/g, ' ')}
                      </span>
                    </div>
                    {act.reference_id && (
                      <p className="mt-1 text-xs text-quorum-muted tabular-nums">
                        Verified Reference: <strong className="text-quorum-navy">{act.reference_id}</strong> · Verified {formatDateTime(act.verified_at)}
                      </p>
                    )}
                    {act.pending_external_note && (
                      <p className="mt-2 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1.5 text-xs text-blue-900 dark:border-zinc-700 dark:bg-zinc-800/80 dark:text-zinc-200">
                        {act.pending_external_note}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {detail.proof_receipt && (
            <section
              data-testid="proof-receipt-card"
              className="overflow-hidden rounded-xl border border-quorum-goldBorder bg-quorum-surface shadow-card"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-quorum-gold/40 bg-quorum-brand px-5 py-3.5 text-white">
                <div className="flex items-center gap-2">
                  <FileCheck2 className="h-4 w-4 text-quorum-gold" aria-hidden="true" />
                  <h2 className="text-sm font-semibold tracking-tight">Customer-Safe Resolution Proof Receipt</h2>
                </div>
                <span className="rounded border border-quorum-gold/50 bg-white/10 px-2.5 py-0.5 text-xs font-medium tabular-nums">
                  {detail.proof_receipt.receipt_id}
                </span>
              </div>

              <div className="space-y-4 p-5 text-xs">
                <dl className="grid gap-3 sm:grid-cols-3">
                  <div>
                    <dt className="text-quorum-muted">Verified Outcome</dt>
                    <dd className="mt-0.5 font-semibold text-quorum-navy">
                      {detail.proof_receipt.verification_outcome.replace(/_/g, ' ')}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-quorum-muted">Policy Version &amp; Clauses</dt>
                    <dd className="mt-0.5 font-semibold text-quorum-navy tabular-nums">
                      v{detail.proof_receipt.policy_version} ({detail.proof_receipt.clause_ids.join(', ') || 'standard'})
                    </dd>
                  </div>
                  <div>
                    <dt className="text-quorum-muted">Human Approval</dt>
                    <dd className="mt-0.5 font-semibold text-quorum-navy">
                      {detail.proof_receipt.human_approved ? 'Verified Approval Recorded' : 'Deterministic Policy Authorized'}
                    </dd>
                  </div>
                </dl>

                <div className="grid gap-3 border-t border-quorum-border pt-3 sm:grid-cols-2">
                  <div className="rounded-md border border-quorum-border bg-quorum-canvas p-3">
                    <div className="mb-1 font-semibold text-quorum-navy">Redacted Before State</div>
                    <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                      {JSON.stringify(detail.proof_receipt.redacted_before_summary, null, 2)}
                    </pre>
                  </div>
                  <div className="rounded-md border border-quorum-border bg-quorum-canvas p-3">
                    <div className="mb-1 font-semibold text-quorum-navy">Redacted Verified After State</div>
                    <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                      {JSON.stringify(detail.proof_receipt.redacted_after_summary, null, 2)}
                    </pre>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-quorum-border pt-3 text-[11px] text-quorum-muted tabular-nums">
                  <span>Audit Chain Fingerprint: {detail.proof_receipt.audit_entry_hash.slice(0, 24)}…</span>
                  <span>Verified at {formatDateTime(detail.proof_receipt.verified_at)}</span>
                </div>

                {isRefundPendingSettlement && (
                  <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200">
                    Note: Only a verified refund draft is recorded inside Quorum. Funds are released strictly via external finance settlement.
                  </p>
                )}
              </div>
            </section>
          )}

          <section className="rounded-xl border border-quorum-border bg-quorum-surface p-5 shadow-card">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-quorum-border pb-3">
              <div className="flex items-center gap-2">
                <MessageSquare className="h-4 w-4 text-quorum-blue" aria-hidden="true" />
                <h2 className="text-sm font-semibold text-quorum-navy">Support Conversation</h2>
              </div>
              {detail.ticket_id && (
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-surface px-2.5 py-1 text-xs font-medium text-quorum-ink hover:bg-quorum-elevated">
                  <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{uploadingFile ? 'Uploading...' : 'Attach file'}</span>
                  <input
                    type="file"
                    accept=".png,.jpg,.jpeg,.pdf,.txt"
                    onChange={(e) => void handleFileChange(e)}
                    disabled={uploadingFile}
                    className="sr-only"
                  />
                </label>
              )}
            </div>

            {detail.messages.length === 0 ? (
              <p className="text-xs text-quorum-muted">No conversation messages recorded yet.</p>
            ) : (
              <ul className="space-y-3">
                {detail.messages.map((m) => (
                  <li
                    key={m.message_id}
                    className={`rounded-lg border p-3.5 text-sm ${
                      m.sender_type === 'customer'
                        ? 'border-quorum-border bg-quorum-canvas'
                        : 'border-quorum-blue/30 bg-quorum-surface'
                    }`}
                  >
                    <div className="mb-1 flex items-center justify-between gap-2 text-xs text-quorum-muted">
                      <span className="font-semibold text-quorum-navy">
                        {m.sender_type === 'customer' ? account.full_name : 'Quorum Support'}
                      </span>
                      <span className="tabular-nums">{formatDateTime(m.timestamp)}</span>
                    </div>
                    <p className="whitespace-pre-wrap text-quorum-ink">{m.text}</p>
                  </li>
                ))}
              </ul>
            )}

            {detail.attachments.length > 0 && (
              <div className="mt-4 border-t border-quorum-border pt-3">
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                  Uploaded Attachments
                </h3>
                <ul className="flex flex-wrap gap-2">
                  {detail.attachments.map((att) => (
                    <li
                      key={att.attachment_id}
                      className="inline-flex items-center gap-2 rounded-lg border border-quorum-border bg-quorum-canvas px-2.5 py-1 text-xs"
                    >
                      <Paperclip className="h-3 w-3 text-quorum-muted" aria-hidden="true" />
                      <span className="font-medium text-quorum-navy">{att.filename}</span>
                      <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
                        {att.scan_status}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>

          {(detail.can_reopen || detail.status === 'PENDING_EXTERNAL_ACTION') && (
            <section className="rounded-xl border border-quorum-border bg-quorum-surface p-5 shadow-card space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-quorum-border pb-3">
                <h2 className="text-sm font-semibold text-quorum-navy">Feedback &amp; Case Follow-Up</h2>
                {detail.can_reopen && (
                  <button
                    type="button"
                    onClick={() => setShowReopenForm((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1 text-xs font-semibold text-quorum-ink hover:bg-quorum-elevated"
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{showReopenForm ? 'Hide reopen form' : 'Reopen case'}</span>
                  </button>
                )}
              </div>

              {detail.feedback ? (
                <div
                  data-testid="submitted-feedback"
                  className="rounded-lg border border-emerald-200 bg-emerald-50 p-3.5 text-xs text-emerald-900 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200"
                >
                  <div className="font-semibold">
                    Feedback recorded ({detail.feedback.rating}/5) ·{' '}
                    {detail.feedback.resolved_confirmed ? 'Resolution confirmed' : 'Issue ongoing'}
                  </div>
                  {detail.feedback.comment && <p className="mt-1">{detail.feedback.comment}</p>}
                </div>
              ) : (
                <form onSubmit={(e) => void handleSubmitFeedback(e)} className="space-y-3">
                  <div>
                    <span className="mb-1 block text-xs font-semibold text-quorum-navy">
                      Rate your support experience
                    </span>
                    <div className="flex items-center gap-1.5" role="group" aria-label="Rating from 1 to 5">
                      {[1, 2, 3, 4, 5].map((n) => (
                        <button
                          key={n}
                          type="button"
                          onClick={() => setRating(n)}
                          aria-label={`${n} out of 5 stars`}
                          aria-pressed={rating === n}
                          className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold ${
                            rating >= n
                              ? 'border-quorum-gold bg-quorum-goldSoft text-quorum-navy'
                              : 'border-quorum-border bg-quorum-surface text-quorum-muted'
                          }`}
                        >
                          <Star className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{n}</span>
                        </button>
                      ))}
                    </div>
                  </div>

                  <label className="flex items-center gap-2 text-xs text-quorum-ink">
                    <input
                      type="checkbox"
                      checked={resolvedConfirmed}
                      onChange={(e) => setResolvedConfirmed(e.target.checked)}
                      className="accent-quorum-blue"
                    />
                    <span>I confirm this action resolved my issue cleanly.</span>
                  </label>

                  <div>
                    <label htmlFor="feedback-comment" className="mb-1 block text-xs font-semibold text-quorum-navy">
                      Optional comment
                    </label>
                    <input
                      id="feedback-comment"
                      type="text"
                      value={feedbackComment}
                      onChange={(e) => setFeedbackComment(e.target.value)}
                      placeholder="Share anything we should know..."
                      className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1.5 text-sm focus:border-quorum-blue focus:outline-none"
                    />
                  </div>

                  <button
                    type="submit"
                    disabled={submittingFeedback}
                    className="rounded-lg bg-quorum-blue px-4 py-1.5 text-xs font-semibold text-white hover:bg-quorum-blueHover disabled:opacity-60"
                  >
                    {submittingFeedback ? 'Submitting...' : 'Submit Feedback'}
                  </button>
                </form>
              )}

              {showReopenForm && detail.can_reopen && (
                <form
                  onSubmit={(e) => void handleReopen(e)}
                  className="space-y-3 border-t border-quorum-border pt-4"
                >
                  <label htmlFor="reopen-reason" className="block text-xs font-semibold text-quorum-navy">
                    Why are you reopening this case?
                  </label>
                  <textarea
                    id="reopen-reason"
                    rows={2}
                    required
                    value={reopenReason}
                    onChange={(e) => setReopenReason(e.target.value)}
                    placeholder="Explain what remains unresolved so Quorum can re-investigate..."
                    className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3 py-2 text-sm focus:border-quorum-blue focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={reopening}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-quorum-blue bg-quorum-surface px-3.5 py-1.5 text-xs font-semibold text-quorum-blue hover:bg-quorum-blueSoft disabled:opacity-60"
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{reopening ? 'Reopening...' : 'Confirm Reopen Case'}</span>
                  </button>
                </form>
              )}
            </section>
          )}
        </div>

        <aside className="space-y-6 lg:col-span-4">
          <section
            data-testid="live-timeline-card"
            className="rounded-xl border border-quorum-border bg-quorum-surface p-5 shadow-card"
          >
            <div className="mb-4 flex items-center gap-2 border-b border-quorum-border pb-3">
              <ShieldCheck className="h-4 w-4 text-quorum-gold" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-quorum-navy">Live Case Timeline</h2>
            </div>

            {detail.timeline.length === 0 ? (
              <p className="text-xs text-quorum-muted">Awaiting case events...</p>
            ) : (
              <ol className="space-y-4">
                {detail.timeline.map((step) => (
                  <li key={step.step_id} className="relative pl-5">
                    <span
                      className="absolute left-0 top-1.5 h-2.5 w-2.5 rounded-full border-2 border-quorum-blue bg-quorum-gold"
                      aria-hidden="true"
                    />
                    <div className="text-xs font-semibold text-quorum-navy">{step.title}</div>
                    <p className="mt-0.5 text-xs text-quorum-muted">{step.detail}</p>
                    <time className="mt-0.5 block text-[11px] text-quorum-muted/80 tabular-nums">
                      {formatDateTime(step.timestamp)}
                    </time>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {detail.order && (
            <section className="rounded-xl border border-quorum-border bg-quorum-surface p-5 text-xs shadow-card space-y-3">
              <div className="flex items-center justify-between border-b border-quorum-border pb-2.5">
                <h2 className="text-sm font-semibold text-quorum-navy tabular-nums">
                  Order {detail.order.order_id}
                </h2>
                <span className="font-semibold text-quorum-navy tabular-nums">
                  {formatCurrencyMinor(detail.order.total_minor, detail.order.currency)}
                </span>
              </div>

              <ul className="space-y-1.5">
                {detail.order.items.map((item) => (
                  <li key={item.sku} className="flex justify-between gap-2 text-quorum-ink">
                    <span>
                      {item.product_name} × {item.quantity}
                    </span>
                    <span className="text-quorum-muted tabular-nums">
                      {formatCurrencyMinor(item.unit_price_minor, item.currency)}
                    </span>
                  </li>
                ))}
              </ul>

              {detail.order.shipment && (
                <div className="rounded-lg border border-quorum-border bg-quorum-canvas p-2.5">
                  <div className="font-semibold text-quorum-navy">
                    Shipment {detail.order.shipment.tracking_id}
                  </div>
                  <div className="text-quorum-muted">
                    {detail.order.shipment.carrier_name} · {detail.order.shipment.shipment_status}
                  </div>
                </div>
              )}

              {detail.order.replacements.length > 0 && (
                <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-2.5 text-emerald-900 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200">
                  <div className="font-semibold">
                    Replacement {detail.order.replacements[0].replacement_id}
                  </div>
                  <div>Status: {detail.order.replacements[0].status}</div>
                </div>
              )}
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}
