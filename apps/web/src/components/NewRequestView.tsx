import { useState, type ChangeEvent, type FormEvent } from 'react';
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Package,
  Paperclip,
  Send,
  Trash2,
  Truck,
} from 'lucide-react';
import type { PortalCaseCategory, PortalCaseCreateRequest, PortalOrderOut } from '@quorum/contracts';
import { formatCurrencyMinor, formatDateTime } from '../utils/formatters';

interface NewRequestViewProps {
  orders: PortalOrderOut[];
  initialOrderId?: string;
  submitting: boolean;
  error: string | null;
  onCancel: () => void;
  onSubmit: (payload: PortalCaseCreateRequest, attachmentFile?: File | null) => Promise<void>;
}

const CATEGORIES: { value: PortalCaseCategory; label: string; description: string }[] = [
  {
    value: 'damaged_item',
    label: 'Damaged Product / Replacement',
    description: 'Report physical transit or hardware damage and request a replacement.',
  },
  {
    value: 'order_tracking',
    label: 'Order Tracking / Missing Delivery',
    description: 'Check live carrier scans or open a verified missing-delivery investigation.',
  },
  {
    value: 'refund',
    label: 'Refund Request',
    description: 'Check return eligibility and stage a verified refund draft for finance review.',
  },
  {
    value: 'account_access',
    label: 'Account Access & Verification',
    description: 'Recovery guidance and OTP-verified account updates.',
  },
  {
    value: 'troubleshooting',
    label: 'Product Troubleshooting',
    description: 'Step-by-step documented diagnostics or hardware escalation.',
  },
];

const ALLOWED_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.pdf', '.txt'];
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

export function NewRequestView({
  orders,
  initialOrderId,
  submitting,
  error,
  onCancel,
  onSubmit,
}: NewRequestViewProps) {
  const [selectedOrderId, setSelectedOrderId] = useState<string>(
    initialOrderId ?? orders[0]?.order_id ?? ''
  );
  const [category, setCategory] = useState<PortalCaseCategory>('damaged_item');
  const [channel, setChannel] = useState<'web_form' | 'chat'>('web_form');
  const [subject, setSubject] = useState('');
  const [message, setMessage] = useState('');
  const [attachedFile, setAttachedFile] = useState<File | null>(null);
  const [fileFeedback, setFileFeedback] = useState<string | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);

  const selectedOrder = orders.find((o) => o.order_id === selectedOrderId) || null;
  const orderRequired = category === 'damaged_item' || category === 'order_tracking' || category === 'refund';
  const activeCatMeta = CATEGORIES.find((c) => c.value === category);

  const handleFileSelect = (e: ChangeEvent<HTMLInputElement>) => {
    setValidationError(null);
    setFileFeedback(null);
    const f = e.target.files?.[0];
    if (!f) return;
    const lower = f.name.toLowerCase();
    if (!ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext))) {
      setValidationError('Unsupported file format. Allowed formats: PNG, JPG, JPEG, PDF, or TXT.');
      e.target.value = '';
      return;
    }
    if (f.size > MAX_UPLOAD_BYTES) {
      setValidationError('Attachment exceeds the 10 MB maximum file size limit.');
      e.target.value = '';
      return;
    }
    setAttachedFile(f);
    setFileFeedback(`${f.name} (${Math.max(1, Math.round(f.size / 1024))} KB) ready for quarantine scan on submission.`);
    e.target.value = '';
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setValidationError(null);
    if (subject.trim().length < 3) {
      setValidationError('Please enter a brief subject (at least 3 characters).');
      return;
    }
    if (message.trim().length < 5) {
      setValidationError('Please describe your issue (at least 5 characters).');
      return;
    }
    if (orderRequired && !selectedOrderId) {
      setValidationError('Please select an order or switch category to Account Access.');
      return;
    }

    await onSubmit(
      {
        order_id: selectedOrderId || null,
        category,
        channel,
        subject: subject.trim(),
        message: message.trim(),
        require_damage_evidence: false,
      },
      attachedFile
    );
  };

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <div className="flex items-center justify-between">
        <button
          type="button"
          onClick={onCancel}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-quorum-blue hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Back to overview</span>
        </button>
      </div>

      <section className="rounded-2xl border border-quorum-border bg-quorum-surface p-6 shadow-card sm:p-8">
        <div className="border-b border-quorum-border pb-4">
          <h1 className="text-xl font-semibold text-quorum-navy">Submit a Support Request</h1>
          <p className="mt-1 text-sm text-quorum-muted">
            Follow the five steps below. Quorum evaluates eligibility deterministically against policy rules
            and updates you via live WebSocket.
          </p>
        </div>

        {(validationError || error) && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{validationError || error}</span>
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-7">
          {/* Step 1 */}
          <fieldset className="space-y-3">
            <legend className="text-xs font-semibold uppercase tracking-wide text-quorum-muted">
              Step 1 · Select Verified Order
            </legend>
            {orders.length === 0 ? (
              <p className="rounded-lg border border-quorum-border bg-quorum-canvas p-3 text-xs text-quorum-muted">
                No orders found for your account.
              </p>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                {orders.map((order) => {
                  const selected = selectedOrderId === order.order_id;
                  const firstItem = order.items[0];
                  return (
                    <label
                      key={order.order_id}
                      className={`cursor-pointer rounded-xl border p-3.5 transition-colors ${
                        selected
                          ? 'border-quorum-blue bg-quorum-blueSoft/60 ring-1 ring-quorum-blue'
                          : 'border-quorum-border bg-quorum-surface hover:border-quorum-blue/50'
                      }`}
                    >
                      <div className="flex items-start gap-2.5">
                        <input
                          type="radio"
                          name="selected_order"
                          value={order.order_id}
                          checked={selected}
                          onChange={() => setSelectedOrderId(order.order_id)}
                          className="mt-1 accent-quorum-blue"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-quorum-navy tabular-nums">
                              <Package className="h-3.5 w-3.5 text-quorum-blue" aria-hidden="true" />
                              Order {order.order_id}
                            </span>
                            <span className="text-xs font-semibold text-quorum-navy tabular-nums">
                              {formatCurrencyMinor(order.total_minor, order.currency)}
                            </span>
                          </div>
                          <p className="mt-0.5 truncate text-xs text-quorum-muted">
                            {firstItem ? `${firstItem.product_name} (${firstItem.sku})` : 'Item details'}
                          </p>
                          <p className="mt-1 flex items-center gap-1 text-[11px] text-quorum-muted">
                            <Truck className="h-3 w-3" aria-hidden="true" />
                            <span>
                              {order.order_status}
                              {order.delivered_at ? ` · Delivered ${formatDateTime(order.delivered_at)}` : ''}
                            </span>
                          </p>
                        </div>
                      </div>
                    </label>
                  );
                })}
                <label
                  className={`cursor-pointer rounded-xl border p-3.5 transition-colors ${
                    selectedOrderId === ''
                      ? 'border-quorum-blue bg-quorum-blueSoft/60 ring-1 ring-quorum-blue'
                      : 'border-quorum-border bg-quorum-surface hover:border-quorum-blue/50'
                  }`}
                >
                  <div className="flex items-start gap-2.5">
                    <input
                      type="radio"
                      name="selected_order"
                      value=""
                      checked={selectedOrderId === ''}
                      onChange={() => setSelectedOrderId('')}
                      className="mt-1 accent-quorum-blue"
                    />
                    <div>
                      <span className="block text-sm font-semibold text-quorum-navy">
                        No specific order
                      </span>
                      <span className="block text-xs text-quorum-muted">
                        Use for account access or general questions.
                      </span>
                    </div>
                  </div>
                </label>
              </div>
            )}

            {selectedOrder && selectedOrder.shipment && (
              <div className="rounded-lg border border-quorum-border bg-quorum-canvas px-3.5 py-2.5 text-xs text-quorum-muted">
                Verified shipment on file: <strong className="text-quorum-navy">{selectedOrder.shipment.tracking_id}</strong> ({selectedOrder.shipment.carrier_name}, status {selectedOrder.shipment.shipment_status}).
              </div>
            )}
          </fieldset>

          {/* Step 2 */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="case-category" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Step 2 · Select Complaint Category
              </label>
              <select
                id="case-category"
                value={category}
                onChange={(e) => setCategory(e.target.value as PortalCaseCategory)}
                className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3 py-2 text-sm text-quorum-ink focus:border-quorum-blue focus:outline-none"
              >
                {CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
              {activeCatMeta && (
                <p className="mt-1 text-[11px] text-quorum-muted">{activeCatMeta.description}</p>
              )}
            </div>

            <div>
              <label htmlFor="case-channel" className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Preferred Support Channel
              </label>
              <select
                id="case-channel"
                value={channel}
                onChange={(e) => setChannel(e.target.value as 'web_form' | 'chat')}
                className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3 py-2 text-sm text-quorum-ink focus:border-quorum-blue focus:outline-none"
              >
                <option value="web_form">Web Support Form</option>
                <option value="chat">Support Conversation (Chat)</option>
              </select>
            </div>
          </div>

          {/* Step 3 */}
          <div className="space-y-4">
            <div className="text-xs font-semibold uppercase tracking-wide text-quorum-muted">
              Step 3 · Describe the Issue
            </div>
            <div>
              <label htmlFor="case-subject" className="mb-1 block text-xs font-semibold text-quorum-navy">
                Subject
              </label>
              <input
                id="case-subject"
                type="text"
                required
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="e.g., Damaged laptop arrived on order #8841"
                className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3.5 py-2 text-sm text-quorum-ink placeholder:text-quorum-muted/60 focus:border-quorum-blue focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="case-message" className="mb-1 block text-xs font-semibold text-quorum-navy">
                Describe what happened
              </label>
              <textarea
                id="case-message"
                rows={4}
                required
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                placeholder="Describe the issue clearly (e.g., cracked display, missing parcel, refund reason)."
                className="w-full rounded-lg border border-quorum-border bg-quorum-surface px-3.5 py-2 text-sm text-quorum-ink placeholder:text-quorum-muted/60 focus:border-quorum-blue focus:outline-none"
              />
            </div>
          </div>

          {/* Step 4 */}
          <div className="space-y-2 rounded-xl border border-quorum-border bg-quorum-canvas p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                  Step 4 · Upload Supporting Files (Optional)
                </div>
                <p className="mt-0.5 text-xs text-quorum-muted">
                  Accepted: PNG, JPG, JPEG, PDF, TXT (max 10 MB). Files are MIME-verified and malware-scanned.
                </p>
              </div>
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1.5 text-xs font-semibold text-quorum-ink hover:border-quorum-blue">
                <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Choose File</span>
                <input
                  type="file"
                  accept=".png,.jpg,.jpeg,.pdf,.txt"
                  onChange={handleFileSelect}
                  className="sr-only"
                />
              </label>
            </div>
            {fileFeedback && (
              <div className="flex items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200">
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  {fileFeedback}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setAttachedFile(null);
                    setFileFeedback(null);
                  }}
                  aria-label="Remove staged file"
                  className="text-emerald-800 hover:underline dark:text-emerald-200"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          {/* Step 5 */}
          <div className="rounded-xl border border-quorum-border bg-quorum-elevated/60 p-4 text-xs">
            <div className="mb-2 font-semibold uppercase tracking-wide text-quorum-muted">
              Step 5 · Review &amp; Submit
            </div>
            <div className="grid gap-2 sm:grid-cols-3">
              <div>
                <span className="text-quorum-muted">Order:</span>{' '}
                <strong className="text-quorum-navy tabular-nums">{selectedOrderId || 'None'}</strong>
              </div>
              <div>
                <span className="text-quorum-muted">Category:</span>{' '}
                <strong className="text-quorum-navy">{activeCatMeta?.label}</strong>
              </div>
              <div>
                <span className="text-quorum-muted">Attachment:</span>{' '}
                <strong className="text-quorum-navy">{attachedFile ? attachedFile.name : 'None'}</strong>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-quorum-border pt-4">
            <button
              type="button"
              onClick={onCancel}
              className="rounded-lg border border-quorum-border bg-quorum-surface px-4 py-2 text-sm font-medium text-quorum-ink hover:bg-quorum-elevated"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-2 rounded-lg bg-quorum-blue px-5 py-2 text-sm font-semibold text-white shadow-sm hover:bg-quorum-blueHover disabled:opacity-60"
            >
              <Send className="h-4 w-4" aria-hidden="true" />
              <span>{submitting ? 'Submitting case...' : 'Submit Support Case'}</span>
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
