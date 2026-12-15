import { useState, type FormEvent } from 'react';
import { AlertCircle, ArrowLeft, Package, Send, Truck } from 'lucide-react';
import type { PortalCaseCategory, PortalCaseCreateRequest, PortalOrderOut } from '@quorum/contracts';
import { formatCurrencyMinor, formatDateTime } from '../utils/formatters';

interface NewRequestViewProps {
  orders: PortalOrderOut[];
  initialOrderId?: string;
  submitting: boolean;
  error: string | null;
  onCancel: () => void;
  onSubmit: (payload: PortalCaseCreateRequest) => Promise<void>;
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
  const [validationError, setValidationError] = useState<string | null>(null);

  const selectedOrder = orders.find((o) => o.order_id === selectedOrderId) || null;
  const orderRequired = category === 'damaged_item' || category === 'order_tracking' || category === 'refund';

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

    await onSubmit({
      order_id: selectedOrderId || null,
      category,
      channel,
      subject: subject.trim(),
      message: message.trim(),
      require_damage_evidence: false,
    });
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex items-center justify-between">
        <button
          type="button"
          onClick={onCancel}
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-quorum-navy hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Back to overview</span>
        </button>
      </div>

      <section className="rounded-xl border border-quorum-border bg-white p-6 sm:p-8">
        <div className="border-b border-quorum-border pb-4">
          <h1 className="text-xl font-semibold text-quorum-navy">Submit a Support Request</h1>
          <p className="mt-1 text-sm text-quorum-muted">
            Select the order and issue below. Quorum will verify eligibility against policy rules and keep you
            updated in real time.
          </p>
        </div>

        {(validationError || error) && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{validationError || error}</span>
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-6">
          <fieldset className="space-y-3">
            <legend className="text-xs font-semibold uppercase tracking-wide text-quorum-muted">
              1. Select an order
            </legend>
            {orders.length === 0 ? (
              <p className="rounded-md border border-quorum-border bg-quorum-canvas p-3 text-xs text-quorum-muted">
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
                      className={`cursor-pointer rounded-lg border p-3.5 transition-colors ${
                        selected
                          ? 'border-quorum-navy bg-quorum-navySoft/50 ring-1 ring-quorum-navy'
                          : 'border-quorum-border bg-white hover:border-slate-300'
                      }`}
                    >
                      <div className="flex items-start gap-2.5">
                        <input
                          type="radio"
                          name="selected_order"
                          value={order.order_id}
                          checked={selected}
                          onChange={() => setSelectedOrderId(order.order_id)}
                          className="mt-1 accent-quorum-navy"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-quorum-navy tabular-nums">
                              <Package className="h-3.5 w-3.5" aria-hidden="true" />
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
                  className={`cursor-pointer rounded-lg border p-3.5 transition-colors ${
                    selectedOrderId === ''
                      ? 'border-quorum-navy bg-quorum-navySoft/50 ring-1 ring-quorum-navy'
                      : 'border-quorum-border bg-white hover:border-slate-300'
                  }`}
                >
                  <div className="flex items-start gap-2.5">
                    <input
                      type="radio"
                      name="selected_order"
                      value=""
                      checked={selectedOrderId === ''}
                      onChange={() => setSelectedOrderId('')}
                      className="mt-1 accent-quorum-navy"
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
              <div className="rounded-md border border-quorum-border bg-quorum-canvas px-3.5 py-2.5 text-xs text-quorum-muted">
                Verified shipment on file: <strong className="text-quorum-navy">{selectedOrder.shipment.tracking_id}</strong> ({selectedOrder.shipment.carrier_name}, status {selectedOrder.shipment.shipment_status}).
              </div>
            )}
          </fieldset>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="case-category" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                2. Issue category
              </label>
              <select
                id="case-category"
                value={category}
                onChange={(e) => setCategory(e.target.value as PortalCaseCategory)}
                className="w-full rounded-md border border-quorum-border bg-white px-3 py-2 text-sm text-quorum-ink focus:border-quorum-navy focus:outline-none"
              >
                {CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="case-channel" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Preferred support channel
              </label>
              <select
                id="case-channel"
                value={channel}
                onChange={(e) => setChannel(e.target.value as 'web_form' | 'chat')}
                className="w-full rounded-md border border-quorum-border bg-white px-3 py-2 text-sm text-quorum-ink focus:border-quorum-navy focus:outline-none"
              >
                <option value="web_form">Web Support Form</option>
                <option value="chat">Support Conversation (Chat)</option>
              </select>
            </div>
          </div>

          <div>
            <label htmlFor="case-subject" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
              3. Subject
            </label>
            <input
              id="case-subject"
              type="text"
              required
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              placeholder="e.g., Damaged laptop arrived on order #8841"
              className="w-full rounded-md border border-quorum-border bg-white px-3.5 py-2 text-sm text-quorum-ink placeholder:text-slate-400 focus:border-quorum-navy focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="case-message" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
              4. Describe what happened
            </label>
            <textarea
              id="case-message"
              rows={4}
              required
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              placeholder="Tell us what you experienced. You can upload photos or documents and respond to follow-up questions in the next screen."
              className="w-full rounded-md border border-quorum-border bg-white px-3.5 py-2 text-sm text-quorum-ink placeholder:text-slate-400 focus:border-quorum-navy focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center justify-end gap-3 border-t border-quorum-border pt-4">
            <button
              type="button"
              onClick={onCancel}
              className="rounded-md border border-quorum-border bg-white px-4 py-2 text-sm font-medium text-quorum-navy hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-2 rounded-md bg-quorum-navy px-5 py-2 text-sm font-semibold text-white hover:bg-quorum-navyHover disabled:opacity-60"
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
