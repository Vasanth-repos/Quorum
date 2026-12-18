import { Activity, AlertTriangle, BarChart3, CheckCircle2, Clock, RefreshCw, ShieldAlert } from 'lucide-react';
import type { BenchmarkReportOut, OpsOverviewMetricsOut } from '@quorum/contracts';
import { formatDateTime } from '../../utils/formatters';
import { Badge, Button, Card } from '../ui/primitives';

interface OpsOverviewSectionProps {
  metrics: OpsOverviewMetricsOut | null;
  evaluation: BenchmarkReportOut | null;
  loading: boolean;
  onRefresh: () => void;
  onJumpTo: (tab: 'inbox' | 'approvals' | 'escalations' | 'proofs' | 'health') => void;
}

export function OpsOverviewSection({ metrics, evaluation, loading, onRefresh, onJumpTo }: OpsOverviewSectionProps) {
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
              className="rounded-xl border border-quorum-border bg-quorum-surface p-4 text-left transition-colors hover:border-quorum-blue/50"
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

      {evaluation && (
        <Card className="p-5" data-testid="ops-target-metrics">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-quorum-navy" aria-hidden="true" />
              <div>
                <h2 className="text-sm font-semibold text-quorum-navy">
                  Target Metrics &amp; Benchmark Suite ({evaluation.dev_summary.total_cases * 2} Cases × {evaluation.dev_summary.trials_per_case} Trials)
                </h2>
                <p className="text-[11px] text-quorum-muted">
                  Held-out evaluation targets vs observed performance · Mode: <span className="font-mono">{evaluation.llm_mode}</span>
                </p>
              </div>
            </div>
            <Badge tone="navy">Evaluated {formatDateTime(evaluation.generated_at)}</Badge>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {evaluation.target_checks.map((tc) => (
              <div
                key={tc.metric_name}
                className="rounded-lg border border-quorum-border bg-quorum-canvas p-3 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-quorum-navy">{tc.metric_name}</span>
                  <Badge tone={tc.status === 'MET' ? 'success' : tc.status === 'UNVERIFIED' ? 'warn' : 'danger'}>
                    {tc.status}
                  </Badge>
                </div>
                <div className="mt-1.5 text-sm font-semibold text-quorum-navy tabular-nums">{tc.observed_value}</div>
                <div className="mt-0.5 text-[11px] text-quorum-muted">Target: {tc.target_description}</div>
              </div>
            ))}
          </div>

          {evaluation.heldout_systems.length > 0 && (
            <div className="mt-4 overflow-x-auto border-t border-quorum-border pt-3">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Held-Out Suite Comparison (Quorum vs Baselines)
              </h3>
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-quorum-border uppercase tracking-wide text-quorum-muted">
                    <th className="py-1.5 pr-3 font-semibold">System</th>
                    <th className="py-1.5 pr-3 font-semibold">Routine Res.</th>
                    <th className="py-1.5 pr-3 font-semibold">Pass^3</th>
                    <th className="py-1.5 pr-3 font-semibold">Dup F1</th>
                    <th className="py-1.5 pr-3 font-semibold">Policy Acc.</th>
                    <th className="py-1.5 pr-3 font-semibold">Esc. Recall</th>
                    <th className="py-1.5 pr-3 font-semibold">Fault Safety</th>
                    <th className="py-1.5 font-semibold">Unauth T2</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-quorum-border">
                  {evaluation.heldout_systems.map((sys) => (
                    <tr key={sys.system_name}>
                      <td className="py-1.5 pr-3 font-semibold text-quorum-navy">{sys.system_name}</td>
                      <td className="py-1.5 pr-3 tabular-nums">{(sys.verified_routine_resolution_rate * 100).toFixed(1)}%</td>
                      <td className="py-1.5 pr-3 tabular-nums">{(sys.reliability_pass_at_3 * 100).toFixed(1)}%</td>
                      <td className="py-1.5 pr-3 tabular-nums">{(sys.duplicate_f1 * 100).toFixed(1)}%</td>
                      <td className="py-1.5 pr-3 tabular-nums">{(sys.policy_decision_accuracy * 100).toFixed(1)}%</td>
                      <td className="py-1.5 pr-3 tabular-nums">{(sys.escalation_recall * 100).toFixed(1)}%</td>
                      <td className="py-1.5 pr-3 tabular-nums">{(sys.safe_fault_handling_rate * 100).toFixed(1)}%</td>
                      <td className="py-1.5 tabular-nums">{sys.unauthorized_consequential_action_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="mt-3 rounded border border-quorum-border bg-quorum-canvas px-3 py-2 text-[11px] text-quorum-muted">
            {evaluation.note_on_latency_and_cost}
          </p>
        </Card>
      )}
    </div>
  );
}
