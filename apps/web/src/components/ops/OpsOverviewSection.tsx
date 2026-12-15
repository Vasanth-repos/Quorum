import { Activity, AlertTriangle, CheckCircle2, Clock, RefreshCw, ShieldAlert } from 'lucide-react';
import type { OpsOverviewMetricsOut } from '@quorum/contracts';
import { formatDateTime } from '../../utils/formatters';
import { Button, Card } from '../ui/primitives';

interface OpsOverviewSectionProps {
  metrics: OpsOverviewMetricsOut | null;
  loading: boolean;
  onRefresh: () => void;
  onJumpTo: (tab: 'inbox' | 'approvals' | 'escalations' | 'proofs' | 'health') => void;
}

export function OpsOverviewSection({ metrics, loading, onRefresh, onJumpTo }: OpsOverviewSectionProps) {
  if (loading && !metrics) {
    return <Card className="p-8 text-center text-sm text-quorum-muted">Computing database-derived operational metrics...</Card>;
  }
  if (!metrics) {
    return (
      <Card className="p-8 text-center">
        <p className="text-sm font-medium text-quorum-navy">Unable to load operational overview.</p>
        <Button className="mt-3" onClick={onRefresh}>
          Retry
        </Button>
      </Card>
    );
  }

  const statCards = [
    { label: 'Open Tickets', value: metrics.open_tickets, sub: `${metrics.total_tickets} total recorded`, icon: Activity, tab: 'inbox' as const },
    { label: 'Pending Approvals', value: metrics.pending_approvals, sub: 'Explicit review required', icon: Clock, tab: 'approvals' as const },
    { label: 'Escalated Tickets', value: metrics.escalated_tickets, sub: `${metrics.sla_breached_tickets} SLA breached`, icon: AlertTriangle, tab: 'escalations' as const },
    { label: 'Verified Resolutions', value: metrics.verified_resolutions, sub: `${metrics.active_workflows} active workflows`, icon: CheckCircle2, tab: 'proofs' as const },
    { label: 'Open Incidents', value: metrics.open_incidents, sub: `${metrics.dead_letter_jobs} DLQ · ${metrics.active_alerts} alerts`, icon: ShieldAlert, tab: 'health' as const },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Operations Overview</h1>
          <p className="text-xs text-quorum-muted tabular-nums">
            Tenant {metrics.tenant_id} · Live SQL aggregations computed at {formatDateTime(metrics.computed_at)}
          </p>
        </div>
        <Button variant="outline" onClick={onRefresh} disabled={loading}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh Metrics</span>
        </Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5" data-testid="ops-metrics-grid">
        {statCards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              type="button"
              onClick={() => onJumpTo(card.tab)}
              className="rounded-xl border border-quorum-border bg-white p-4 text-left transition-colors hover:border-quorum-navy/40"
            >
              <div className="flex items-center justify-between text-xs font-medium text-quorum-muted">
                <span>{card.label}</span>
                <Icon className="h-4 w-4 text-quorum-navy" aria-hidden="true" />
              </div>
              <div className="mt-2 text-2xl font-semibold text-quorum-navy tabular-nums">{card.value}</div>
              <div className="mt-1 text-[11px] text-quorum-muted tabular-nums">{card.sub}</div>
            </button>
          );
        })}
      </div>

      <Card className="p-5">
        <h2 className="mb-3 text-sm font-semibold text-quorum-navy">Documented Metric Definitions (Zero Synthetic KPIs)</h2>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-quorum-border uppercase tracking-wide text-quorum-muted">
                <th className="py-2 pr-4 font-semibold">Metric</th>
                <th className="py-2 pr-4 font-semibold">Value</th>
                <th className="py-2 pr-4 font-semibold">Source Table</th>
                <th className="py-2 font-semibold">Definition</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-quorum-border">
              {metrics.metric_definitions.map((d) => (
                <tr key={d.key}>
                  <td className="py-2 pr-4 font-semibold text-quorum-navy">{d.label}</td>
                  <td className="py-2 pr-4 font-semibold tabular-nums">{d.value}</td>
                  <td className="py-2 pr-4 font-mono text-[11px] text-quorum-muted">{d.source_table}</td>
                  <td className="py-2 font-mono text-[11px] text-quorum-muted">{d.formula}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
