import { Package, PlusCircle, RefreshCw, Truck } from 'lucide-react';
import type { PortalOrderOut } from '@quorum/contracts';
import { formatCurrencyMinor, formatDateTime } from '../utils/formatters';

interface OrdersViewProps {
  orders: PortalOrderOut[];
  loading: boolean;
  onRefresh: () => void;
  onStartNewRequest: (orderId: string) => void;
}

export function OrdersView({ orders, loading, onRefresh, onStartNewRequest }: OrdersViewProps) {
  return (
    <section className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-quorum-border bg-quorum-surface p-6 shadow-card">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-quorum-navy">Your Verified Orders</h1>
          <p className="mt-1 text-xs text-quorum-muted">
            Live order, carrier shipment, replacement, and refund draft records strictly isolated to your customer profile.
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1.5 text-xs font-semibold text-quorum-ink hover:bg-quorum-elevated disabled:opacity-50"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh Orders</span>
        </button>
      </div>

      {orders.length === 0 ? (
        <div className="rounded-xl border border-dashed border-quorum-border bg-quorum-surface p-10 text-center text-sm text-quorum-muted">
          No orders are currently linked to your account.
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {orders.map((order) => (
            <article
              key={order.order_id}
              className="flex flex-col justify-between rounded-xl border border-quorum-border bg-quorum-surface p-5 shadow-card"
            >
              <div className="space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2.5">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-quorum-blueSoft text-quorum-blue">
                      <Package className="h-4 w-4" aria-hidden="true" />
                    </span>
                    <div>
                      <h2 className="text-sm font-semibold text-quorum-navy tabular-nums">
                        Order {order.order_id}
                      </h2>
                      <p className="text-xs text-quorum-muted">
                        Status: <strong className="text-quorum-ink">{order.order_status}</strong> · {order.shipping_city_region}
                      </p>
                    </div>
                  </div>
                  <span className="text-sm font-semibold text-quorum-navy tabular-nums">
                    {formatCurrencyMinor(order.total_minor, order.currency)}
                  </span>
                </div>

                <ul className="space-y-1.5 rounded-lg border border-quorum-border bg-quorum-canvas p-3 text-xs">
                  {order.items.map((item) => (
                    <li key={item.sku} className="flex items-center justify-between gap-2">
                      <span className="font-medium text-quorum-ink">
                        {item.product_name} × {item.quantity}
                      </span>
                      <span className="text-quorum-muted tabular-nums">
                        {formatCurrencyMinor(item.unit_price_minor, item.currency)}
                      </span>
                    </li>
                  ))}
                </ul>

                {order.shipment && (
                  <div className="flex flex-wrap items-center gap-2 text-xs text-quorum-muted">
                    <Truck className="h-3.5 w-3.5 text-quorum-blue" aria-hidden="true" />
                    <span>
                      {order.shipment.carrier_name} ({order.shipment.tracking_id}) ·{' '}
                      <strong className="text-quorum-ink">{order.shipment.shipment_status}</strong>
                      {order.delivered_at ? ` · Delivered ${formatDateTime(order.delivered_at)}` : ''}
                    </span>
                  </div>
                )}

                {order.replacements.length > 0 && (
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200">
                    Active replacement: <strong>{order.replacements[0].replacement_id}</strong> ({order.replacements[0].status})
                  </div>
                )}

                {order.refund_drafts.length > 0 && (
                  <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200">
                    Refund draft: <strong>{order.refund_drafts[0].refund_id}</strong> ({order.refund_drafts[0].status}) — {order.refund_drafts[0].note}
                  </div>
                )}
              </div>

              <div className="mt-4 flex justify-end border-t border-quorum-border pt-3">
                <button
                  type="button"
                  onClick={() => onStartNewRequest(order.order_id)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-quorum-blue px-3 py-1.5 text-xs font-semibold text-white hover:bg-quorum-blueHover"
                >
                  <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Request support for {order.order_id}</span>
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
