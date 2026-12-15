import { ArrowRight, CheckCircle2, Clock, Package, PlusCircle, ShieldCheck, Truck } from 'lucide-react';
import type { PortalAccountOut, PortalCaseSummary, PortalOrderOut } from '@quorum/contracts';
import { formatCurrencyMinor, formatDateTime, getStatusPresentation } from '../utils/formatters';

interface CustomerHomeViewProps {
  account: PortalAccountOut;
  orders: PortalOrderOut[];
  cases: PortalCaseSummary[];
  onStartNewRequest: (orderId?: string) => void;
  onOpenCase: (workflowId: string) => void;
  onViewAllCases: () => void;
  onOpenSecurity: () => void;
}

export function CustomerHomeView({
  account,
  orders,
  cases,
  onStartNewRequest,
  onOpenCase,
  onViewAllCases,
  onOpenSecurity,
}: CustomerHomeViewProps) {
  const actionRequiredCount = cases.filter((c) => c.clarification_needed).length;
  const activeCases = cases.slice(0, 4);

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-quorum-border bg-white p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-quorum-goldBorder bg-quorum-goldSoft px-2.5 py-0.5 text-xs font-semibold text-quorum-navy">
                <ShieldCheck className="h-3.5 w-3.5 text-quorum-gold" aria-hidden="true" />
                {account.tier.toUpperCase()} Account
              </span>
              <span className="text-xs text-quorum-muted">Customer ID: {account.customer_id}</span>
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-quorum-navy">
              Welcome back, {account.full_name}
            </h1>
            <p className="max-w-2xl text-sm text-quorum-muted">
              Review your verified orders, follow live case timelines, respond to clarification requests,
              and download customer-safe resolution receipts.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={onOpenSecurity}
              className="rounded-md border border-quorum-border bg-white px-3.5 py-2 text-xs font-semibold text-quorum-navy hover:bg-slate-50"
            >
              {account.otp_verified ? 'Identity Verified' : 'Verify Identity (OTP)'}
            </button>
            <button
              type="button"
              onClick={() => onStartNewRequest()}
              className="inline-flex items-center gap-2 rounded-md bg-quorum-navy px-4 py-2 text-sm font-semibold text-white hover:bg-quorum-navyHover"
            >
              <PlusCircle className="h-4 w-4" aria-hidden="true" />
              <span>New Support Request</span>
            </button>
          </div>
        </div>

        {actionRequiredCount > 0 && (
          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-quorum-goldBorder bg-quorum-goldSoft px-4 py-3 text-sm text-quorum-navy">
            <div className="flex items-center gap-2.5">
              <Clock className="h-4 w-4 text-quorum-gold" aria-hidden="true" />
              <span>
                You have <strong>{actionRequiredCount}</strong> active{' '}
                {actionRequiredCount === 1 ? 'case waiting' : 'cases waiting'} for your clarification or evidence.
              </span>
            </div>
            <button
              type="button"
              onClick={() => {
                const pending = cases.find((c) => c.clarification_needed);
                if (pending) onOpenCase(pending.workflow_id);
              }}
              className="inline-flex items-center gap-1 text-xs font-semibold text-quorum-navy underline hover:text-quorum-navyHover"
            >
              <span>Respond now</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}
      </section>

      <div className="grid gap-6 lg:grid-cols-12">
        <section className="space-y-3 lg:col-span-7">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-quorum-navy">Recent Support Cases</h2>
            <button
              type="button"
              onClick={onViewAllCases}
              className="text-xs font-semibold text-quorum-navy hover:underline"
            >
              View full history ({cases.length})
            </button>
          </div>

          {activeCases.length === 0 ? (
            <div className="rounded-lg border border-dashed border-quorum-border bg-white p-8 text-center">
              <p className="text-sm font-medium text-quorum-navy">No support cases submitted yet.</p>
              <p className="mt-1 text-xs text-quorum-muted">
                Select one of your orders on the right or start a new request to begin.
              </p>
              <button
                type="button"
                onClick={() => onStartNewRequest()}
                className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-quorum-navy px-3.5 py-2 text-xs font-semibold text-white hover:bg-quorum-navyHover"
              >
                <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Submit Support Case</span>
              </button>
            </div>
          ) : (
            <ul className="space-y-3">
              {activeCases.map((c) => {
                const st = getStatusPresentation(c.status);
                return (
                  <li key={c.workflow_id}>
                    <button
                      type="button"
                      onClick={() => onOpenCase(c.workflow_id)}
                      className="block w-full rounded-lg border border-quorum-border bg-white p-4 text-left transition-colors hover:border-quorum-navy/40"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-semibold text-quorum-navy">{c.subject}</span>
                            {c.order_id && (
                              <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-quorum-muted tabular-nums">
                                Order {c.order_id}
                              </span>
                            )}
                          </div>
                          <p className="mt-1 text-xs text-quorum-muted tabular-nums">
                            {c.case_id} · Updated {formatDateTime(c.updated_at)}
                          </p>
                        </div>
                        <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${st.className}`}>
                          {st.label}
                        </span>
                      </div>

                      {c.has_proof_receipt && (
                        <div className="mt-2.5 inline-flex items-center gap-1.5 text-xs font-medium text-emerald-800">
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Verified proof receipt available</span>
                        </div>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="space-y-3 lg:col-span-5">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-quorum-navy">Your Verified Orders</h2>
            <span className="text-xs text-quorum-muted">{orders.length} on file</span>
          </div>

          {orders.length === 0 ? (
            <div className="rounded-lg border border-dashed border-quorum-border bg-white p-6 text-center text-xs text-quorum-muted">
              No orders linked to this customer profile.
            </div>
          ) : (
            <div className="space-y-3">
              {orders.map((order) => {
                const leadItem = order.items[0];
                return (
                  <article
                    key={order.order_id}
                    className="rounded-lg border border-quorum-border bg-white p-4"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-start gap-2.5">
                        <Package className="mt-0.5 h-4 w-4 text-quorum-navy" aria-hidden="true" />
                        <div>
                          <h3 className="text-sm font-semibold text-quorum-navy tabular-nums">
                            Order {order.order_id}
                          </h3>
                          <p className="text-xs text-quorum-muted">
                            {leadItem ? `${leadItem.product_name} (Qty ${leadItem.quantity})` : 'Order items'}
                          </p>
                        </div>
                      </div>
                      <span className="text-sm font-semibold text-quorum-navy tabular-nums">
                        {formatCurrencyMinor(order.total_minor, order.currency)}
                      </span>
                    </div>

                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-quorum-border pt-2.5 text-xs text-quorum-muted">
                      <div className="flex items-center gap-1.5">
                        <Truck className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>
                          {order.order_status}
                          {order.shipment ? ` · ${order.shipment.tracking_id}` : ''}
                        </span>
                      </div>

                      <button
                        type="button"
                        onClick={() => onStartNewRequest(order.order_id)}
                        className="font-semibold text-quorum-navy hover:underline"
                      >
                        Get support
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
