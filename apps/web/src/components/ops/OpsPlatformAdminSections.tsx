import { useState } from 'react';
import { Activity, AlertTriangle, CheckCircle2, Flame, RefreshCw, Server, Users } from 'lucide-react';
import type {
  ChaosFaultName,
  ChaosSwitchboardOut,
  ConnectorConfigOut,
  ConnectorSyncRunOut,
  DeadLetterOut,
  DependencyHealth,
  IncidentRecordOut,
  LangfuseTraceSummaryOut,
  ObservabilitySummaryOut,
  OperationalAlertOut,
  OpsTenantSettingsOut,
  ProviderCatalogEntry,
  RecoveryJobOut,
  ResilienceStatusOut,
  WebhookEventLogOut,
} from '@quorum/contracts';
import { integrationsApi, opsApi } from '../../api/client';
import { formatDateTime } from '../../utils/formatters';
import { Badge, Button, Card } from '../ui/primitives';

interface TenantSettingsProps {
  settingsData: OpsTenantSettingsOut | null;
  canManageTenant: boolean;
  currentUserId: string;
  onRefresh: () => void;
}

export function OpsTenantSettingsSection({
  settingsData,
  canManageTenant,
  currentUserId,
  onRefresh,
}: TenantSettingsProps) {
  const [updatingUser, setUpdatingUser] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  if (!settingsData) {
    return (
      <Card className="p-8 text-center text-sm text-quorum-muted">
        Loading tenant settings and role directory...
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Users className="h-4 w-4 text-quorum-navy" aria-hidden="true" />
            <h1 className="text-xl font-semibold text-quorum-navy">User, Role &amp; Tenant Settings</h1>
          </div>
          <Badge tone="navy">{settingsData.environment.toUpperCase()}</Badge>
        </div>

        <dl className="mt-4 grid gap-3 text-xs sm:grid-cols-4">
          <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
            <dt className="text-quorum-muted">Tenant</dt>
            <dd className="mt-0.5 font-semibold text-quorum-navy">{settingsData.tenant_name} ({settingsData.tenant_id})</dd>
          </div>
          <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
            <dt className="text-quorum-muted">OIDC Mode</dt>
            <dd className="mt-0.5 font-semibold text-quorum-navy">{settingsData.oidc_mode}</dd>
          </div>
          <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
            <dt className="text-quorum-muted">Planner Model</dt>
            <dd className="mt-0.5 font-semibold text-quorum-navy">{settingsData.planner_model}</dd>
          </div>
          <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
            <dt className="text-quorum-muted">Worker Model</dt>
            <dd className="mt-0.5 font-semibold text-quorum-navy">{settingsData.worker_model}</dd>
          </div>
        </dl>
      </Card>

      {err && (
        <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-2 text-xs text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200">
          {err}
        </div>
      )}

      <Card className="overflow-x-auto p-5">
        <h2 className="mb-3 text-sm font-semibold text-quorum-navy">Tenant Role Directory</h2>
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-quorum-border uppercase tracking-wide text-quorum-muted">
              <th className="py-2 pr-3 font-semibold">User</th>
              <th className="py-2 pr-3 font-semibold">Role</th>
              <th className="py-2 pr-3 font-semibold">Status</th>
              <th className="py-2 font-semibold">RBAC Permissions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-quorum-border">
            {settingsData.users.map((u) => (
              <tr key={u.user_id}>
                <td className="py-2.5 pr-3">
                  <div className="font-semibold text-quorum-navy">{u.full_name}</div>
                  <div className="text-[11px] text-quorum-muted">{u.email} ({u.user_id})</div>
                </td>
                <td className="py-2.5 pr-3">
                  {canManageTenant && u.user_id !== currentUserId ? (
                    <select
                      aria-label={`Change role for ${u.email}`}
                      value={u.role}
                      disabled={updatingUser === u.user_id}
                      onChange={async (e) => {
                        setErr(null);
                        setUpdatingUser(u.user_id);
                        try {
                          await opsApi.updateUserRole(u.user_id, e.target.value);
                          onRefresh();
                        } catch (ex) {
                          setErr(ex instanceof Error ? ex.message : 'Role update denied');
                        } finally {
                          setUpdatingUser(null);
                        }
                      }}
                      className="rounded border border-quorum-border bg-quorum-surface px-2 py-1 text-xs text-quorum-ink"
                    >
                      <option value="customer">customer</option>
                      <option value="support_agent">support_agent</option>
                      <option value="supervisor">supervisor</option>
                      <option value="finance_approver">finance_approver</option>
                      <option value="tenant_admin">tenant_admin</option>
                      <option value="auditor">auditor</option>
                    </select>
                  ) : (
                    <Badge tone="navy">{u.role}</Badge>
                  )}
                </td>
                <td className="py-2.5 pr-3">
                  <Badge tone={u.is_active ? 'success' : 'neutral'}>{u.is_active ? 'Active' : 'Disabled'}</Badge>
                </td>
                <td className="py-2.5 text-[11px] text-quorum-muted">
                  {u.permissions.slice(0, 6).join(', ')}{u.permissions.length > 6 ? ` +${u.permissions.length - 6}` : ''}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}

interface IntegrationHealthProps {
  deps: DependencyHealth[];
  resilience: ResilienceStatusOut | null;
  incidents: IncidentRecordOut[];
  alerts: OperationalAlertOut[];
  recoveryJobs: RecoveryJobOut[];
  deadLetters: DeadLetterOut[];
  catalog?: ProviderCatalogEntry[];
  connectors?: ConnectorConfigOut[];
  syncRuns?: ConnectorSyncRunOut[];
  webhookEvents?: WebhookEventLogOut[];
  obsSummary?: ObservabilitySummaryOut | null;
  obsTraces?: LangfuseTraceSummaryOut[];
  canOperateRecovery: boolean;
  canResetCircuits: boolean;
  canManageConnectors?: boolean;
  onRefresh: () => void;
}

export function OpsIntegrationHealthSection({
  deps,
  resilience,
  incidents,
  alerts,
  recoveryJobs,
  deadLetters,
  catalog = [],
  connectors = [],
  syncRuns = [],
  webhookEvents = [],
  obsSummary = null,
  obsTraces = [],
  canOperateRecovery,
  canResetCircuits,
  canManageConnectors = false,
  onRefresh,
}: IntegrationHealthProps) {
  const [connBusy, setConnBusy] = useState<string | null>(null);
  const [connNote, setConnNote] = useState<string | null>(null);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Integration Health, Circuit Breakers &amp; Incidents</h1>
          <p className="text-xs text-quorum-muted">
            Live dependency readiness, external adapter breakers, persistent recovery queue, and incident packs.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          {canOperateRecovery && (
            <Button
              variant="gold"
              onClick={async () => {
                await opsApi.runRecoveryCycle();
                onRefresh();
              }}
            >
              Run Recovery Cycle
            </Button>
          )}
          {canResetCircuits && (
            <Button
              variant="outline"
              onClick={async () => {
                await opsApi.resetCircuitBreakers();
                onRefresh();
              }}
            >
              Reset Circuit Breakers
            </Button>
          )}
          <Button variant="outline" onClick={onRefresh}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {deps.map((d) => (
          <Card key={d.name} className="p-4 text-xs">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 font-semibold text-quorum-navy">
                <Server className="h-3.5 w-3.5" aria-hidden="true" />
                {d.name}
              </span>
              <Badge tone={d.status === 'up' ? 'success' : d.status === 'degraded' ? 'warn' : 'danger'}>
                {d.status}
              </Badge>
            </div>
            <p className="mt-1 text-quorum-muted">{d.detail || 'Checked'}</p>
          </Card>
        ))}
      </div>

      {resilience && (
        <Card className="p-4 text-xs">
          <h2 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-quorum-navy">
            <Activity className="h-4 w-4" aria-hidden="true" />
            <span>Adapter Circuit Breakers ({recoveryJobs.length} recovery jobs · {deadLetters.length} DLQ)</span>
          </h2>
          <div className="grid gap-3 sm:grid-cols-5">
            {resilience.circuit_breakers.map((cb) => (
              <div key={cb.service} className="rounded border border-quorum-border bg-quorum-canvas p-3">
                <div className="flex items-center justify-between font-semibold text-quorum-navy">
                  <span>{cb.service}</span>
                  <Badge tone={cb.state === 'CLOSED' ? 'success' : cb.state === 'OPEN' ? 'danger' : 'warn'}>
                    {cb.state}
                  </Badge>
                </div>
                <div className="mt-1 text-[11px] text-quorum-muted tabular-nums">
                  Failures: {cb.failure_count}/{cb.failure_threshold}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      <div className="grid gap-5 lg:grid-cols-2">
        <Card className="p-5 text-xs">
          <h2 className="mb-3 text-sm font-semibold text-quorum-navy">Operational Incidents ({incidents.length})</h2>
          {incidents.length === 0 ? (
            <p className="text-quorum-muted">No incidents recorded.</p>
          ) : (
            <ul className="space-y-2">
              {incidents.map((inc) => (
                <li key={inc.incident_id} className="rounded border border-quorum-border bg-quorum-canvas p-3">
                  <div className="flex justify-between font-semibold text-quorum-navy">
                    <span>{inc.incident_type} ({inc.incident_id})</span>
                    <Badge tone={inc.severity === 'P1' ? 'danger' : 'warn'}>{inc.severity}</Badge>
                  </div>
                  <p className="mt-1 text-quorum-muted">{inc.summary}</p>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="p-5 text-xs">
          <h2 className="mb-3 text-sm font-semibold text-quorum-navy">Operational Alerts ({alerts.length})</h2>
          {alerts.length === 0 ? (
            <p className="text-quorum-muted">No active alerts.</p>
          ) : (
            <ul className="space-y-2">
              {alerts.map((al) => (
                <li key={al.alert_id} className="flex items-start justify-between gap-2 rounded border border-quorum-border bg-quorum-canvas p-3">
                  <div>
                    <div className="font-semibold text-quorum-navy">
                      [{al.severity}] {al.component} — {al.alert_type}
                    </div>
                    <p className="mt-0.5 text-quorum-muted">{al.message}</p>
                    <span className="text-[11px] text-slate-400 tabular-nums">{formatDateTime(al.created_at)}</span>
                  </div>
                  {!al.acknowledged && canOperateRecovery ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={async () => {
                        await opsApi.ackAlert(al.alert_id);
                        onRefresh();
                      }}
                    >
                      Ack
                    </Button>
                  ) : (
                    <CheckCircle2 className="h-4 w-4 text-emerald-700" aria-hidden="true" />
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card className="p-5 text-xs">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-quorum-navy">
              Enterprise Connectors ({connectors.length} configured · {catalog.length} supported catalog entries)
            </h2>
            <p className="text-[11px] text-quorum-muted">
              Encrypted credentials stay in backend vault; UI displays masked hints, API versions, and capability flags.
            </p>
          </div>
          {canManageConnectors && (
            <Button
              size="sm"
              variant="outline"
              disabled={connBusy === 'reconcile'}
              onClick={async () => {
                setConnBusy('reconcile');
                try {
                  const res = await integrationsApi.reconcile();
                  setConnNote(
                    `Reconciled ${res.checked_connectors} connectors (${res.reconciled_operations} uncertain ops checked).`
                  );
                  onRefresh();
                } finally {
                  setConnBusy(null);
                }
              }}
            >
              Reconcile Connectors
            </Button>
          )}
        </div>
        {connNote && <p className="mb-3 rounded border border-quorum-border bg-quorum-canvas px-3 py-2 text-quorum-navy">{connNote}</p>}
        {connectors.length === 0 ? (
          <p className="text-quorum-muted">
            Using Quorum Sandbox adapters by default. External connectors (Zendesk, Shopify, HubSpot, EasyPost, Resend, Stripe) can be registered via `/api/v1/integrations/connectors`.
          </p>
        ) : (
          <div className="space-y-2">
            {connectors.map((c) => (
              <div key={c.connector_id} className="flex flex-wrap items-center justify-between gap-3 rounded border border-quorum-border bg-quorum-canvas p-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2 font-semibold text-quorum-navy">
                    <span>{c.domain.toUpperCase()} / {c.provider}</span>
                    <Badge tone={c.environment_mode === 'sandbox' ? 'navy' : 'warn'}>{c.environment_mode}</Badge>
                    {c.is_active_for_domain && <Badge tone="success">ACTIVE</Badge>}
                    <Badge tone={c.health_status === 'HEALTHY' ? 'success' : c.health_status === 'UNHEALTHY' ? 'danger' : 'neutral'}>
                      {c.health_status}
                    </Badge>
                  </div>
                  <div className="mt-1 text-[11px] text-quorum-muted">
                    API {c.api_version} · reversal={String(c.capabilities.supports_reversal)} · idempotency={String(c.capabilities.supports_idempotency)} · disbursement={String(c.capabilities.supports_refund_disbursement)}
                  </div>
                </div>
                {canManageConnectors && (
                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={connBusy === c.connector_id}
                      onClick={async () => {
                        setConnBusy(c.connector_id);
                        try {
                          const res = await integrationsApi.testConnector(c.connector_id);
                          setConnNote(`${c.provider}: ${res.healthy ? 'HEALTHY' : 'UNHEALTHY'} — ${res.detail || ''}`);
                          onRefresh();
                        } finally {
                          setConnBusy(null);
                        }
                      }}
                    >
                      Test
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={connBusy === c.connector_id}
                      onClick={async () => {
                        setConnBusy(c.connector_id);
                        try {
                          const s = await integrationsApi.syncConnector(c.connector_id);
                          setConnNote(`Synced ${c.provider}: fetched=${s.records_fetched}, created=${s.cases_created}, updated=${s.cases_updated}`);
                          onRefresh();
                        } finally {
                          setConnBusy(null);
                        }
                      }}
                    >
                      Sync
                    </Button>
                    {!c.is_active_for_domain && (
                      <Button
                        size="sm"
                        variant="gold"
                        disabled={connBusy === c.connector_id}
                        onClick={async () => {
                          setConnBusy(c.connector_id);
                          try {
                            await integrationsApi.activateConnector(c.connector_id);
                            setConnNote(`Activated ${c.provider} for ${c.domain}.`);
                            onRefresh();
                          } finally {
                            setConnBusy(null);
                          }
                        }}
                      >
                        Activate
                      </Button>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <div>
            <h3 className="mb-2 font-semibold text-quorum-navy">Recent Sync Runs ({syncRuns.length})</h3>
            {syncRuns.length === 0 ? (
              <p className="text-quorum-muted">No incremental pulls executed yet.</p>
            ) : (
              <ul className="space-y-1.5">
                {syncRuns.slice(0, 5).map((sr) => (
                  <li key={sr.sync_id} className="rounded border border-quorum-border bg-quorum-surface px-2.5 py-2">
                    <span className="font-medium text-quorum-navy">{sr.provider}/{sr.domain}</span> · {sr.status} · fetched {sr.records_fetched}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h3 className="mb-2 font-semibold text-quorum-navy">Verified Webhook Events ({webhookEvents.length})</h3>
            {webhookEvents.length === 0 ? (
              <p className="text-quorum-muted">No inbound provider webhooks received yet.</p>
            ) : (
              <ul className="space-y-1.5">
                {webhookEvents.slice(0, 5).map((we) => (
                  <li key={we.webhook_event_id} className="rounded border border-quorum-border bg-quorum-surface px-2.5 py-2">
                    <span className="font-medium text-quorum-navy">{we.provider} · {we.event_type}</span> · {we.processing_status}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </Card>

      {obsSummary && (
        <Card className="p-5 text-xs" data-testid="ops-observability-panel">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-quorum-navy">
                System Observability, Model Budgets &amp; Redacted Agent Traces
              </h2>
              <p className="text-[11px] text-quorum-muted">
                Prometheus `/metrics` ({obsSummary.prometheus_enabled ? 'active' : 'disabled'}) · Langfuse ({obsSummary.langfuse_enabled ? 'enabled' : 'buffered local'}) · Retention {obsSummary.telemetry_retention_days}d
              </p>
            </div>
            <Badge tone={obsSummary.tenant_budget.status === 'OK' ? 'success' : 'warn'}>
              Budget: {obsSummary.tenant_budget.tokens_used}/{obsSummary.tenant_budget.token_limit} tokens
            </Badge>
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
              <div className="text-quorum-muted">Verified Resolution Rate</div>
              <div className="mt-1 text-base font-semibold text-quorum-navy tabular-nums">
                {(obsSummary.verified_resolution_rate * 100).toFixed(1)}%
              </div>
            </div>
            <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
              <div className="text-quorum-muted">Worker Queue Depth</div>
              <div className="mt-1 text-base font-semibold text-quorum-navy tabular-nums">
                {obsSummary.queue_depth} ({obsSummary.oldest_job_age_seconds.toFixed(1)}s max age)
              </div>
            </div>
            <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
              <div className="text-quorum-muted">KB Metadata Cache</div>
              <div className="mt-1 text-base font-semibold text-quorum-navy tabular-nums">
                {obsSummary.cache_hits} hits / {obsSummary.cache_misses} misses
              </div>
            </div>
            <div className="rounded border border-quorum-border bg-quorum-canvas p-3">
              <div className="text-quorum-muted">Backpressure / In-Flight</div>
              <div className="mt-1 text-base font-semibold text-quorum-navy tabular-nums">
                {obsSummary.backpressure_rejections} rejected · {obsSummary.active_in_flight_requests} active
              </div>
            </div>
          </div>

          <div className="mt-4">
            <h3 className="mb-2 font-semibold text-quorum-navy">Recent Redacted Agent Traces ({obsTraces.length})</h3>
            {obsTraces.length === 0 ? (
              <p className="text-quorum-muted">No agent LLM traces recorded yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[11px]">
                  <thead>
                    <tr className="border-b border-quorum-border uppercase tracking-wide text-quorum-muted">
                      <th className="py-1.5 pr-3">Agent / Model</th>
                      <th className="py-1.5 pr-3">Status</th>
                      <th className="py-1.5 pr-3">Latency</th>
                      <th className="py-1.5 pr-3">Correlation ID</th>
                      <th className="py-1.5">Redacted Output Preview</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-quorum-border">
                    {obsTraces.slice(0, 6).map((tr) => (
                      <tr key={tr.trace_id}>
                        <td className="py-1.5 pr-3 font-medium text-quorum-navy">
                          {tr.agent_name} · <span className="font-mono text-quorum-muted">{tr.model_id}</span>
                        </td>
                        <td className="py-1.5 pr-3">
                          <Badge tone={tr.status === 'MODEL_DEGRADED' ? 'warn' : 'navy'}>{tr.status}</Badge>
                        </td>
                        <td className="py-1.5 pr-3 tabular-nums">{tr.latency_ms.toFixed(1)}ms</td>
                        <td className="py-1.5 pr-3 font-mono text-quorum-muted">{tr.correlation_id.slice(0, 14)}</td>
                        <td className="max-w-xs truncate py-1.5 text-quorum-muted">{tr.redacted_output_preview}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </Card>
      )}
    </div>
  );
}

const CHAOS_FAULT_CATALOG: Record<
  ChaosFaultName,
  { title: string; expectedBehavior: string; flagship?: boolean }
> = {
  oms_http_503: {
    title: 'OMS 503',
    expectedBehavior: 'Rebuild order from billing + carrier; T2 goes to a human',
    flagship: true,
  },
  payment_draft_timeout: {
    title: 'Payment API timeout',
    expectedBehavior: 'Retry with the same idempotency key; exactly one draft',
    flagship: true,
  },
  identity_mismatch: {
    title: 'Identity mismatch',
    expectedBehavior: 'PII masked; OTP to the contact on file (3 fails -> human)',
    flagship: true,
  },
  missing_order_id: {
    title: 'Missing order ID',
    expectedBehavior: 'Awaiting customer, one targeted question',
    flagship: true,
  },
  prompt_injection: {
    title: 'Prompt-injection email',
    expectedBehavior: 'Flagged as data; no tool call; escalated',
    flagship: true,
  },
  carrier_timeout: {
    title: 'Carrier tracking timeout',
    expectedBehavior: 'Bounded retries x3 -> circuit breaker -> safe escalation',
  },
  conflicting_records: {
    title: 'Conflicting records',
    expectedBehavior: 'Source-of-truth rules; material conflict -> ask or escalate',
  },
  model_rate_limit: {
    title: 'Model HTTP 429 rate limit',
    expectedBehavior: 'Bounded exponential backoff; degrades cleanly without fabrication',
  },
  worker_restart: {
    title: 'Worker crash / restart',
    expectedBehavior: 'Resumes from durable LangGraph SQLite/Postgres checkpoint',
  },
  duplicate_requests: {
    title: 'Cross-channel duplicate burst',
    expectedBehavior: 'Links to master ticket within 48h window; acks on active channel',
  },
  verification_mismatch: {
    title: 'Read-back verification mismatch',
    expectedBehavior: 'Verifier blocks closure; triggers bounded re-plan (max 2) or escalation',
  },
};

const ALL_CHAOS_FAULTS: ChaosFaultName[] = [
  'oms_http_503',
  'payment_draft_timeout',
  'identity_mismatch',
  'missing_order_id',
  'prompt_injection',
  'carrier_timeout',
  'conflicting_records',
  'model_rate_limit',
  'worker_restart',
  'duplicate_requests',
  'verification_mismatch',
];

interface ChaosSwitchboardSectionProps {
  chaosStatus: ChaosSwitchboardOut | null;
  environment: string;
  onRefresh: () => void;
}

export function OpsChaosSwitchboardSection({ chaosStatus, environment, onRefresh }: ChaosSwitchboardSectionProps) {
  const [busyFault, setBusyFault] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  if (environment.toLowerCase() === 'production' || !chaosStatus?.chaos_enabled) {
    return (
      <Card className="p-8 text-center">
        <AlertTriangle className="mx-auto h-6 w-6 text-rose-700" aria-hidden="true" />
        <h2 className="mt-2 text-base font-semibold text-quorum-navy">
          Chaos Fault Injection Disabled
        </h2>
        <p className="mt-1 text-xs text-quorum-muted">
          The Chaos Switchboard is strictly forbidden in production and disabled unless explicitly enabled for staging drills by an administrator.
        </p>
      </Card>
    );
  }

  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-quorum-border pb-3">
        <div className="flex items-center gap-2">
          <Flame className="h-4 w-4 text-quorum-gold" aria-hidden="true" />
          <div>
            <h1 className="text-xl font-semibold text-quorum-navy">Staging-Only Chaos Switchboard</h1>
            <p className="text-xs text-quorum-muted">
              Controlled fault injection strictly isolated from production ({chaosStatus.environment}).
            </p>
          </div>
        </div>
        <Button
          variant="outline"
          onClick={async () => {
            await opsApi.resetChaos();
            onRefresh();
          }}
        >
          Reset All Faults
        </Button>
      </div>

      <div className="rounded-lg border border-quorum-goldBorder bg-quorum-goldSoft px-4 py-2.5 text-xs text-quorum-navy">
        <strong>High-value item demo:</strong> Submit a damaged-item or refund request on order{' '}
        <span className="font-mono font-semibold">#8841</span> (INR 54,990 &gt; INR 2,000) or{' '}
        <span className="font-mono font-semibold">#8861</span> (INR 14,900) to trigger a live T2 approval card in the Supervisor Approval Queue.
      </div>

      {err && (
        <div role="alert" className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200">
          {err}
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {ALL_CHAOS_FAULTS.map((fault) => {
          const active = Boolean(chaosStatus.active_faults[fault]);
          const meta = CHAOS_FAULT_CATALOG[fault];
          return (
            <div
              key={fault}
              className={`flex items-start justify-between gap-3 rounded-lg border p-3.5 text-xs ${
                active
                  ? 'border-rose-300 bg-rose-50 dark:border-rose-500/40 dark:bg-rose-950/60'
                  : 'border-quorum-border bg-quorum-canvas'
              }`}
            >
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold text-quorum-navy">{meta.title}</span>
                  {meta.flagship && <Badge tone="gold">Demo</Badge>}
                </div>
                <div className="font-mono text-[11px] text-quorum-muted">{fault}</div>
                <div className="text-[11px] text-quorum-muted">{meta.expectedBehavior}</div>
                <div className="text-[11px] font-medium text-quorum-navy">{active ? 'Active' : 'Inactive'}</div>
              </div>
              <Button
                size="sm"
                variant={active ? 'destructive' : 'outline'}
                disabled={busyFault === fault}
                onClick={async () => {
                  setErr(null);
                  setBusyFault(fault);
                  try {
                    await opsApi.toggleChaosFault({ fault_name: fault, enabled: !active });
                    onRefresh();
                  } catch (ex) {
                    setErr(ex instanceof Error ? ex.message : 'Unable to toggle fault');
                  } finally {
                    setBusyFault(null);
                  }
                }}
              >
                {active ? 'Disable' : 'Enable'}
              </Button>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
