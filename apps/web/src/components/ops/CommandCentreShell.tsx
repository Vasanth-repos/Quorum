import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  BookOpen,
  FileCheck2,
  Flame,
  Inbox,
  LogOut,
  Network,
  RefreshCw,
  Scale,
  Server,
  ShieldCheck,
  Users,
  Wifi,
  WifiOff,
  Wrench,
} from 'lucide-react';
import type {
  BenchmarkReportOut,
  ChaosSwitchboardOut,
  ConnectorConfigOut,
  ConnectorSyncRunOut,
  DeadLetterOut,
  DependencyHealth,
  IncidentRecordOut,
  LangfuseTraceSummaryOut,
  LedgerIntegrityReport,
  ObservabilitySummaryOut,
  OperationalAlertOut,
  OpsApprovalDetailOut,
  OpsCaseWorkspaceOut,
  OpsEscalationItem,
  OpsFullProofReceipt,
  OpsKBDocumentItem,
  OpsMCPOperationItem,
  OpsOverviewMetricsOut,
  OpsPolicyPackOut,
  OpsTenantSettingsOut,
  OpsTicketInboxItem,
  ProviderCatalogEntry,
  RecoveryJobOut,
  ResilienceStatusOut,
  SessionPrincipalOut,
  WebhookEventLogOut,
  WorkflowRunOut,
} from '@quorum/contracts';
import { ApiClientError, foundationApi, integrationsApi, observabilityApi, opsApi } from '../../api/client';
import { useOpsSocket } from '../../hooks/useOpsSocket';
import { Badge, Button } from '../ui/primitives';
import { ThemeToggle } from '../ui/ThemeToggle';
import { OpsApprovalQueueSection } from './OpsApprovalQueueSection';
import { OpsCaseWorkspaceSection } from './OpsCaseWorkspaceSection';
import {
  OpsKBAdminSection,
  OpsPolicyManagementSection,
  OpsProofLedgerSection,
  OpsToolHistorySection,
} from './OpsGovernanceSections';
import { OpsOverviewSection } from './OpsOverviewSection';
import {
  OpsChaosSwitchboardSection,
  OpsIntegrationHealthSection,
  OpsTenantSettingsSection,
} from './OpsPlatformAdminSections';
import { OpsTicketInboxSection } from './OpsTicketInboxSection';

export type OpsSectionId =
  | 'overview'
  | 'inbox'
  | 'workspace'
  | 'approvals'
  | 'escalations'
  | 'tools'
  | 'proofs'
  | 'kb'
  | 'policies'
  | 'tenant'
  | 'health'
  | 'chaos';

interface CommandCentreShellProps {
  token: string;
  principal: SessionPrincipalOut;
  onLogout: () => Promise<void>;
}

export function CommandCentreShell({ token, principal, onLogout }: CommandCentreShellProps) {
  const [section, setSection] = useState<OpsSectionId>('overview');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [overview, setOverview] = useState<OpsOverviewMetricsOut | null>(null);
  const [evaluation, setEvaluation] = useState<BenchmarkReportOut | null>(null);
  const [tickets, setTickets] = useState<OpsTicketInboxItem[]>([]);
  const [totalTickets, setTotalTickets] = useState(0);
  const [ticketOffset, setTicketOffset] = useState(0);
  const [ticketSearch, setTicketSearch] = useState('');
  const [ticketStatusFilter, setTicketStatusFilter] = useState('');

  const [workflows, setWorkflows] = useState<WorkflowRunOut[]>([]);
  const [workspace, setWorkspace] = useState<OpsCaseWorkspaceOut | null>(null);
  const [selectedCaseRef, setSelectedCaseRef] = useState<string | null>(null);

  const [approvals, setApprovals] = useState<OpsApprovalDetailOut[]>([]);
  const [escalations, setEscalations] = useState<OpsEscalationItem[]>([]);

  const [mcpOps, setMcpOps] = useState<OpsMCPOperationItem[]>([]);
  const [mcpTotal, setMcpTotal] = useState(0);

  const [receipts, setReceipts] = useState<OpsFullProofReceipt[]>([]);
  const [integrity, setIntegrity] = useState<LedgerIntegrityReport | null>(null);

  const [kbDocs, setKbDocs] = useState<OpsKBDocumentItem[]>([]);
  const [policyPack, setPolicyPack] = useState<OpsPolicyPackOut | null>(null);
  const [tenantSettings, setTenantSettings] = useState<OpsTenantSettingsOut | null>(null);

  const [deps, setDeps] = useState<DependencyHealth[]>([]);
  const [resilience, setResilience] = useState<ResilienceStatusOut | null>(null);
  const [incidents, setIncidents] = useState<IncidentRecordOut[]>([]);
  const [alerts, setAlerts] = useState<OperationalAlertOut[]>([]);
  const [recoveryJobs, setRecoveryJobs] = useState<RecoveryJobOut[]>([]);
  const [deadLetters, setDeadLetters] = useState<DeadLetterOut[]>([]);
  const [chaosStatus, setChaosStatus] = useState<ChaosSwitchboardOut | null>(null);
  const [connectorCatalog, setConnectorCatalog] = useState<ProviderCatalogEntry[]>([]);
  const [connectors, setConnectors] = useState<ConnectorConfigOut[]>([]);
  const [syncRuns, setSyncRuns] = useState<ConnectorSyncRunOut[]>([]);
  const [webhookEvents, setWebhookEvents] = useState<WebhookEventLogOut[]>([]);
  const [obsSummary, setObsSummary] = useState<ObservabilitySummaryOut | null>(null);
  const [obsTraces, setObsTraces] = useState<LangfuseTraceSummaryOut[]>([]);
  const hasOverviewRef = useRef(false);
  const hasTenantSettingsRef = useRef(false);

  const perms = useMemo(() => new Set(principal.permissions), [principal.permissions]);
  const isTenantAdmin = principal.role === 'tenant_admin' && perms.has('tenants:manage');
  const canReadApprovals = perms.has('approvals:read');
  const canDecideApprovals = perms.has('approvals:decide');
  const canReadAudit = perms.has('audit:read');
  const canReadKb = perms.has('kb:read');

  const navItems = useMemo(() => {
    const items: Array<{ id: OpsSectionId; label: string; icon: typeof Activity; visible: boolean }> = [
      { id: 'overview', label: 'Operations Overview', icon: Activity, visible: true },
      { id: 'inbox', label: 'Ticket Inbox', icon: Inbox, visible: perms.has('ticketing:read') || canReadAudit },
      { id: 'workspace', label: 'Case & Agent Graph', icon: Network, visible: true },
      { id: 'approvals', label: 'Approval Queue', icon: ShieldCheck, visible: canReadApprovals },
      { id: 'escalations', label: 'Escalations & SLA', icon: AlertTriangle, visible: perms.has('ticketing:read') || canReadAudit },
      { id: 'tools', label: 'MCP Tool History', icon: Wrench, visible: perms.has('mcp:read') },
      { id: 'proofs', label: 'Proof Ledger', icon: FileCheck2, visible: true },
      { id: 'kb', label: 'Knowledge Base', icon: BookOpen, visible: canReadKb },
      { id: 'policies', label: 'Policy Governance', icon: Scale, visible: canReadKb || canReadAudit || perms.has('policy:evaluate') },
      { id: 'tenant', label: 'Users & Tenant', icon: Users, visible: isTenantAdmin || canReadAudit || perms.has('ticketing:read') },
      { id: 'health', label: 'Observability & Health', icon: Server, visible: canReadAudit },
      {
        id: 'chaos',
        label: 'Chaos Switchboard',
        icon: Flame,
        visible: isTenantAdmin && resilience?.environment !== 'production',
      },
    ];
    return items.filter((i) => i.visible);
  }, [canReadApprovals, canReadAudit, canReadKb, isTenantAdmin, perms, resilience?.environment]);

  const loadSectionData = useCallback(
    async (targetSection: OpsSectionId, overrideCaseRef?: string | null, signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        if (targetSection === 'overview' || !hasOverviewRef.current) {
          const [ov, ev] = await Promise.all([
            opsApi.getOverview(),
            opsApi.getEvaluationSummary().catch(() => null),
          ]);
          if (signal?.aborted) return;
          hasOverviewRef.current = true;
          setOverview(ov);
          if (ev) setEvaluation(ev);
        }
        if (targetSection === 'tenant' || targetSection === 'escalations' || !hasTenantSettingsRef.current) {
          const ts = await opsApi.getTenantSettings().catch(() => null);
          if (signal?.aborted) return;
          if (ts) {
            hasTenantSettingsRef.current = true;
            setTenantSettings(ts);
          }
        }

        if (targetSection === 'inbox' || targetSection === 'overview') {
          const tktRes = await opsApi.listTickets({
            q: ticketSearch,
            status: ticketStatusFilter,
            limit: 20,
            offset: ticketOffset,
          });
          setTickets(tktRes.items);
          setTotalTickets(tktRes.total);
        }
        if (targetSection === 'workspace') {
          const wfRes = await opsApi.listWorkflows(25);
          setWorkflows(wfRes.items);
          const refToLoad = overrideCaseRef ?? selectedCaseRef ?? wfRes.items[0]?.workflow_id;
          if (refToLoad) {
            setSelectedCaseRef(refToLoad);
            setWorkspace(await opsApi.getCaseWorkspace(refToLoad));
          }
        }
        if (targetSection === 'approvals' && canReadApprovals) {
          const appRes = await opsApi.listApprovals({ limit: 50 });
          setApprovals(appRes.items);
        }
        if (targetSection === 'escalations') {
          const escRes = await opsApi.listEscalations({ limit: 50 });
          setEscalations(escRes.items);
        }
        if (targetSection === 'tools' && perms.has('mcp:read')) {
          const opRes = await opsApi.listMcpOperations({ limit: 30 });
          setMcpOps(opRes.items);
          setMcpTotal(opRes.total);
        }
        if (targetSection === 'proofs') {
          const [rcpRes, verRes] = await Promise.all([
            opsApi.listProofReceipts(25, 0),
            canReadAudit ? opsApi.verifyAuditLedger() : Promise.resolve(null),
          ]);
          setReceipts(rcpRes.items);
          if (verRes) setIntegrity(verRes);
        }
        if (targetSection === 'kb' && canReadKb) {
          const kbRes = await opsApi.listKbDocuments(50, 0);
          setKbDocs(kbRes.items);
        }
        if (targetSection === 'policies') {
          setPolicyPack(await opsApi.getPolicyPack());
        }
        if (targetSection === 'health' && canReadAudit) {
          const [d, res, inc, al, rj, dlq, cat, conns, srs, whks, oSum, oTraces] = await Promise.all([
            foundationApi.getDependencies(),
            opsApi.getResilienceStatus(),
            opsApi.listIncidents(),
            opsApi.listAlerts(),
            opsApi.listRecoveryJobs(),
            opsApi.listDeadLetters(),
            integrationsApi.getCatalog().catch(() => []),
            integrationsApi.listConnectors().catch(() => []),
            integrationsApi.listSyncRuns().catch(() => []),
            integrationsApi.listWebhookEvents().catch(() => []),
            observabilityApi.getSummary().catch(() => null),
            observabilityApi.listTraces(12).catch(() => []),
          ]);
          setDeps(d);
          setResilience(res);
          setIncidents(inc);
          setAlerts(al);
          setRecoveryJobs(rj);
          setDeadLetters(dlq);
          setConnectorCatalog(cat);
          setConnectors(conns);
          setSyncRuns(srs);
          setWebhookEvents(whks);
          setObsSummary(oSum);
          setObsTraces(oTraces);
        } else if (isTenantAdmin && !resilience) {
          const res = await opsApi.getResilienceStatus().catch(() => null);
          if (res) setResilience(res);
        }
        if (targetSection === 'chaos' && isTenantAdmin) {
          setChaosStatus(await opsApi.getChaosStatus());
        }
      } catch (err) {
        if (signal?.aborted || (err instanceof DOMException && err.name === 'AbortError')) {
          return;
        }
        setError(err instanceof ApiClientError ? err.message : 'Unable to refresh Command Centre view.');
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [
      canReadApprovals,
      canReadAudit,
      canReadKb,
      isTenantAdmin,
      perms,
      resilience,
      selectedCaseRef,
      ticketOffset,
      ticketSearch,
      ticketStatusFilter,
    ]
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadSectionData(section, null, controller.signal);
    return () => controller.abort();
  }, [loadSectionData, section]);

  const handleOpsSocketEvent = useCallback(() => {
    void loadSectionData(section);
  }, [loadSectionData, section]);

  const handleOpsReconcile = useCallback(() => {
    void loadSectionData(section);
  }, [loadSectionData, section]);

  const { connectionState, reconnectNow } = useOpsSocket({
    token,
    enabled: true,
    onOpsEvent: handleOpsSocketEvent,
    onReconcile: handleOpsReconcile,
  });

  const openCaseWorkspace = async (caseRef: string) => {
    setSelectedCaseRef(caseRef);
    setSection('workspace');
    await loadSectionData('workspace', caseRef);
  };

  return (
    <div className="min-h-screen bg-quorum-canvas text-quorum-ink">
      <header className="sticky top-0 z-30 border-b border-quorum-border bg-quorum-surface/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="flex h-9 w-9 items-center justify-center rounded-md border border-quorum-gold/60 bg-quorum-brand text-sm font-bold text-white">
              Q
            </span>
            <div>
              <span className="block text-sm font-semibold text-quorum-navy">
                Quorum Glass-Box Command Centre
              </span>
              <span className="block text-xs text-quorum-muted">
                Tenant {principal.tenant_id} · Role {principal.role}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <ThemeToggle compact />
            <div className="inline-flex items-center gap-1.5 rounded-full border border-quorum-border bg-quorum-canvas px-2.5 py-1 text-xs font-medium text-quorum-navy">
              {connectionState === 'offline' ? (
                <WifiOff className="h-3.5 w-3.5 text-rose-700 dark:text-rose-300" aria-hidden="true" />
              ) : (
                <Wifi className="h-3.5 w-3.5 text-emerald-700 dark:text-emerald-300" aria-hidden="true" />
              )}
              <span data-testid="ops-ws-status">
                {connectionState === 'connected' ? 'Ops Stream Live' : connectionState}
              </span>
              {connectionState !== 'connected' && (
                <button
                  type="button"
                  onClick={reconnectNow}
                  aria-label="Reconnect Ops WebSocket"
                  className="ml-1 rounded p-0.5 hover:bg-quorum-elevated"
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                </button>
              )}
            </div>

            <Badge tone="navy">{principal.email}</Badge>
            <Button variant="outline" onClick={() => void onLogout()}>
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Sign out</span>
            </Button>
          </div>
        </div>
      </header>

      <div className="mx-auto grid max-w-[1440px] gap-6 px-4 py-6 sm:px-6 lg:grid-cols-12">
        <aside className="lg:col-span-3 xl:col-span-2">
          <nav aria-label="Command Centre workspaces" className="space-y-1 rounded-xl border border-quorum-border bg-quorum-surface p-2.5 shadow-card">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = section === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setError(null);
                    setSection(item.id);
                  }}
                  aria-current={active ? 'page' : undefined}
                  className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-xs font-semibold transition-colors ${
                    active
                      ? 'border-l-2 border-quorum-gold bg-quorum-navySoft text-quorum-navy'
                      : 'text-quorum-muted hover:bg-quorum-elevated hover:text-quorum-navy'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>
        </aside>

        <main className="space-y-5 lg:col-span-9 xl:col-span-10">
          {(section === 'workspace' || section === 'chaos' || section === 'proofs' || section === 'health') && (
            <div
              role="tablist"
              aria-label="Glass-Box Command Centre sections"
              className="flex flex-wrap items-center gap-1.5 rounded-xl border border-quorum-border bg-quorum-surface p-1.5 shadow-card"
            >
              {(
                [
                  { id: 'workspace' as const, label: 'Execution Graph', visible: true },
                  {
                    id: 'chaos' as const,
                    label: 'Chaos Switchboard',
                    visible: Boolean(
                      navItems.find((n) => n.id === 'chaos' && n.visible),
                    ),
                  },
                  { id: 'proofs' as const, label: 'Audit Chain', visible: true },
                  {
                    id: 'health' as const,
                    label: 'System Health',
                    visible: canReadAudit,
                  },
                ] as const
              )
                .filter((t) => t.visible)
                .map((tab) => {
                  const active = section === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => {
                        setError(null);
                        setSection(tab.id);
                      }}
                      className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                        active
                          ? 'bg-quorum-blue text-white'
                          : 'text-quorum-muted hover:bg-quorum-elevated hover:text-quorum-navy'
                      }`}
                    >
                      {tab.label}
                    </button>
                  );
                })}
            </div>
          )}

          {error && (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200">
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{error}</span>
              </div>
              <Button variant="outline" size="sm" onClick={() => void loadSectionData(section)}>
                Retry
              </Button>
            </div>
          )}

          {section === 'overview' && (
            <OpsOverviewSection
              metrics={overview}
              evaluation={evaluation}
              loading={loading}
              onRefresh={() => void loadSectionData('overview')}
              onJumpTo={(tab) => setSection(tab)}
            />
          )}

          {(section === 'inbox' || section === 'escalations') && (
            <OpsTicketInboxSection
              mode={section}
              tickets={tickets}
              totalTickets={totalTickets}
              pageOffset={ticketOffset}
              pageSize={20}
              onPageChange={(next) => setTicketOffset(next)}
              searchQuery={ticketSearch}
              onSearchChange={(q) => {
                setTicketOffset(0);
                setTicketSearch(q);
              }}
              statusFilter={ticketStatusFilter}
              onStatusFilterChange={(s) => {
                setTicketOffset(0);
                setTicketStatusFilter(s);
              }}
              escalations={escalations}
              staffUsers={tenantSettings?.users || []}
              canAssign={perms.has('ticketing:write') || canDecideApprovals}
              loading={loading}
              onRefresh={() => void loadSectionData(section)}
              onSelectCase={(ref) => void openCaseWorkspace(ref)}
              onAssignEscalation={async (ticketId, assignee, note) => {
                await opsApi.assignEscalation(ticketId, assignee, note);
                await loadSectionData('escalations');
              }}
            />
          )}

          {section === 'workspace' && (
            <OpsCaseWorkspaceSection
              workspace={workspace}
              workflows={workflows}
              canStartWorkflow={perms.has('policy:evaluate')}
              loading={loading}
              onSelectWorkflow={(ref) => void openCaseWorkspace(ref)}
              onStartWorkflow={async (body) => {
                const wf = await opsApi.startWorkflowCase(body);
                await openCaseWorkspace(wf.workflow_id);
              }}
              onRefresh={() => void loadSectionData('workspace')}
              onBack={() => setSection('inbox')}
            />
          )}

          {section === 'approvals' && (
            <OpsApprovalQueueSection
              approvals={approvals}
              canDecide={canDecideApprovals}
              userRole={principal.role}
              loading={loading}
              onRefresh={() => void loadSectionData('approvals')}
              onOpenCase={(ref) => void openCaseWorkspace(ref)}
              onDecide={async (app, decision, note) => {
                await opsApi.reviewAndDecideApproval(app.approval_id, {
                  decision,
                  confirm_exact_action_reviewed: true,
                  expected_proposed_action: app.proposed_action,
                  expected_amount_minor: app.amount_minor,
                  note,
                  auto_resume_workflow: true,
                });
                await loadSectionData('approvals');
              }}
            />
          )}

          {section === 'tools' && (
            <OpsToolHistorySection
              operations={mcpOps}
              total={mcpTotal}
              loading={loading}
              onFilter={async (toolName, caseId) => {
                const res = await opsApi.listMcpOperations({
                  tool_name: toolName || undefined,
                  case_id: caseId || undefined,
                  limit: 30,
                });
                setMcpOps(res.items);
                setMcpTotal(res.total);
              }}
            />
          )}

          {section === 'proofs' && (
            <OpsProofLedgerSection
              receipts={receipts}
              integrity={integrity}
              canCreateCheckpoint={canReadAudit}
              loading={loading}
              onRefresh={() => void loadSectionData('proofs')}
              onVerify={async () => {
                setIntegrity(await opsApi.verifyAuditLedger());
              }}
              onCheckpoint={async () => {
                await opsApi.createAuditCheckpoint();
                await loadSectionData('proofs');
              }}
            />
          )}

          {section === 'kb' && (
            <OpsKBAdminSection
              docs={kbDocs}
              canWrite={perms.has('kb:write')}
              canAdmin={perms.has('kb:admin')}
              loading={loading}
              onRefresh={() => void loadSectionData('kb')}
            />
          )}

          {section === 'policies' && (
            <OpsPolicyManagementSection
              pack={policyPack}
              canEvaluate={perms.has('policy:evaluate')}
              onRefresh={() => void loadSectionData('policies')}
            />
          )}

          {section === 'tenant' && (
            <OpsTenantSettingsSection
              settingsData={tenantSettings}
              canManageTenant={isTenantAdmin}
              currentUserId={principal.user_id}
              onRefresh={() => void loadSectionData('tenant')}
            />
          )}

          {section === 'health' && (
            <OpsIntegrationHealthSection
              deps={deps}
              resilience={resilience}
              incidents={incidents}
              alerts={alerts}
              recoveryJobs={recoveryJobs}
              deadLetters={deadLetters}
              catalog={connectorCatalog}
              connectors={connectors}
              syncRuns={syncRuns}
              webhookEvents={webhookEvents}
              obsSummary={obsSummary}
              obsTraces={obsTraces}
              canOperateRecovery={perms.has('policy:evaluate')}
              canResetCircuits={isTenantAdmin}
              canManageConnectors={isTenantAdmin}
              onRefresh={() => void loadSectionData('health')}
            />
          )}

          {section === 'chaos' && (
            <OpsChaosSwitchboardSection
              chaosStatus={chaosStatus}
              environment={resilience?.environment || 'development'}
              onRefresh={() => void loadSectionData('chaos')}
            />
          )}
        </main>
      </div>
    </div>
  );
}
