import { ArrowRight, CheckCircle2, Clock, FolderKanban, Package, PlusCircle, ShieldCheck, Truck } from 'lucide-react';
import type { PortalAccountOut, PortalCaseSummary, PortalOrderOut } from '@quorum/contracts';
import { formatCurrencyMinor, formatDateTime, getStatusPresentation } from '../utils/formatters';

interface CustomerHomeViewProps {
  account: PortalAccountOut;
  orders: PortalOrderOut[];
  cases: PortalCaseSummary[];
  onStartNewRequest: (orderId?: string) => void;
  onOpenCase: (workflowId: string) => void;
  onViewAllCases: () => void;
  onViewAllOrders?: () => void;
  onOpenSecurity: () => void;
}

export function CustomerHomeView({
  account,
  orders,
  cases,
  onStartNewRequest,
  onOpenCase,
  onViewAllCases,
  onViewAllOrders,
  onOpenSecurity,
}: CustomerHomeViewProps) {
  const firstName = (account.full_name || 'Customer').trim().split(/\s+/)[0];
  const resolvedCount = cases.filter(
    (c) => c.status === 'COMPLETED' || c.outcome_type === 'VERIFIED_RESOLUTION'
  ).length;
  const awaitingResponseCount = cases.filter((c) => c.clarification_needed).length;
  const activeCount = cases.filter(
    (c) => !['COMPLETED', 'CANCELLED', 'FAILED'].includes(c.status)
  ).length;
  const recentCases = cases.slice(0, 4);

  const metricCards = [
    {
      label: 'Active Cases',
      value: activeCount,
      sub: 'In progress or awaiting approval',
      icon: FolderKanban,
      accent: 'text-quorum-blue bg-quorum-blueSoft',
    },
    {
      label: 'Awaiting Your Response',
      value: awaitingResponseCount,
      sub: awaitingResponseCount > 0 ? 'Clarification requested' : 'No actions pending from you',
      icon: Clock,
      accent: 'text-amber-700 bg-amber-50 dark:text-amber-300 dark:bg-amber-950/60',
    },
    {
      label: 'Resolved Cases',
      value: resolvedCount,
      sub: 'Independently verified outcomes',
      icon: CheckCircle2,
      accent: 'text-emerald-700 bg-emerald-50 dark:text-emerald-300 dark:bg-emerald-950/60',
    },
  ];

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-quorum-border bg-quorum-surface p-6 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-quorum-goldBorder bg-quorum-goldSoft px-2.5 py-0.5 text-xs font-semibold text-quorum-navy">
                <ShieldCheck className="h-3.5 w-3.5 text-quorum-gold" aria-hidden="true" />
                {account.tier.toUpperCase()} Account
              </span>
              <span className="text-xs text-quorum-muted tabular-nums">
                {account.full_name} · {account.customer_id}
              </span>
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-quorum-navy">
              Welcome back, {firstName}.
            </h1>
            <p className="max-w-2xl text-sm text-quorum-muted">
              Manage your orders, raise support requests and track every resolution in one place.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={onOpenSecurity}
              className="rounded-lg border border-quorum-border bg-quorum-surface px-3.5 py-2 text-xs font-semibold text-quorum-ink hover:bg-quorum-elevated"
            >
              {account.otp_verified ? 'Identity Verified' : 'Verify Identity (OTP)'}
            </button>
            <button
              type="button"
              onClick={() => onStartNewRequest()}
              className="inline-flex items-center gap-2 rounded-lg bg-quorum-blue px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-quorum-blueHover"
            >
              <PlusCircle className="h-4 w-4" aria-hidden="true" />
              <span>New Support Request</span>
            </button>
          </div>
        </div>

        <div className="mt-6 grid gap-4 sm:grid-cols-3" data-testid="portal-metrics-grid">
          {metricCards.map((card) => {
            const Icon = card.icon;
            return (
              <div
                key={card.label}
                className="rounded-xl border border-quorum-border bg-quorum-canvas p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-quorum-muted">{card.label}</span>
                  <span className={`flex h-7 w-7 items-center justify-center rounded-lg ${card.accent}`}>
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                </div>
                <div className="mt-2 text-2xl font-semibold text-quorum-navy tabular-nums">
                  {card.value}
                </div>
                <div className="mt-0.5 text-[11px] text-quorum-muted">{card.sub}</div>
              </div>
            );
          })}
        </div>

        {awaitingResponseCount > 0 && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-quorum-goldBorder bg-quorum-goldSoft px-4 py-3 text-sm text-quorum-ink">
            <div className="flex items-center gap-2.5">
              <Clock className="h-4 w-4 text-quorum-gold" aria-hidden="true" />
              <span>
                You have <strong>{awaitingResponseCount}</strong> active{' '}
                {awaitingResponseCount === 1 ? 'case waiting' : 'cases waiting'} for your clarification or evidence.
              </span>
            </div>
            <button
              type="button"
              onClick={() => {
                const pending = cases.find((c) => c.clarification_needed);
                if (pending) onOpenCase(pending.workflow_id);
              }}
              className="inline-flex items-center gap-1 text-xs font-semibold text-quorum-blue hover:underline"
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
              className="text-xs font-semibold text-quorum-blue hover:underline"
            >
              View all cases ({cases.length})
            </button>
          </div>

          {recentCases.length === 0 ? (
            <div className="rounded-xl border border-dashed border-quorum-border bg-quorum-surface p-8 text-center">
              <p className="text-sm font-medium text-quorum-navy">No support cases submitted yet.</p>
              <p className="mt-1 text-xs text-quorum-muted">
                Select one of your orders on the right or start a new request to begin.
              </p>
              <button
                type="button"
                onClick={() => onStartNewRequest()}
                className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-quorum-blue px-3.5 py-2 text-xs font-semibold text-white hover:bg-quorum-blueHover"
              >
                <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Submit Support Case</span>
              </button>
            </div>
          ) : (
            <ul className="space-y-3">
              {recentCases.map((c) => {
                const st = getStatusPresentation(c.status);
                return (
                  <li key={c.workflow_id}>
                    <button
                      type="button"
                      onClick={() => onOpenCase(c.workflow_id)}
                      className="block w-full rounded-xl border border-quorum-border bg-quorum-surface p-4 text-left shadow-card transition-all hover:border-quorum-blue/50"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-xs font-semibold text-quorum-blue">
                              {c.case_id}
                            </span>
                            <span className="text-sm font-semibold text-quorum-navy">{c.subject}</span>
                            {c.order_id && (
                              <span className="rounded-md border border-quorum-border bg-quorum-elevated px-2 py-0.5 text-[11px] font-medium text-quorum-muted tabular-nums">
                                Order {c.order_id}
                              </span>
                            )}
                          </div>
                          {c.intent && (
                            <p className="mt-1 text-xs text-quorum-muted">
                              Category: {c.intent.replace(/_/g, ' ')}
                              {c.approval_pending ? ' · Undergoing required approval' : ''}
                              {c.clarification_needed ? ' · Clarification requested' : ''}
                            </p>
                          )}
                          <p className="mt-1 text-[11px] text-quorum-muted tabular-nums">
                            Updated {formatDateTime(c.updated_at)}
                          </p>
                        </div>
                        <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${st.className}`}>
                          {st.label}
                        </span>
                      </div>

                      {c.has_proof_receipt && (
                        <div className="mt-2.5 inline-flex items-center gap-1.5 text-xs font-medium text-emerald-700 dark:text-emerald-300">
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
            <button
              type="button"
              onClick={onViewAllOrders}
              className="text-xs font-semibold text-quorum-blue hover:underline"
            >
              {orders.length} on file
            </button>
          </div>

          {orders.length === 0 ? (
            <div className="rounded-xl border border-dashed border-quorum-border bg-quorum-surface p-6 text-center text-xs text-quorum-muted">
              No orders linked to this customer profile.
            </div>
          ) : (
            <div className="space-y-3">
              {orders.slice(0, 4).map((order) => {
                const leadItem = order.items[0];
                return (
                  <article
                    key={order.order_id}
                    className="rounded-xl border border-quorum-border bg-quorum-surface p-4 shadow-card"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-start gap-2.5">
                        <Package className="mt-0.5 h-4 w-4 text-quorum-blue" aria-hidden="true" />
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
                        className="font-semibold text-quorum-blue hover:underline"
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
