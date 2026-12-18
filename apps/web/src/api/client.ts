import type {
  AuditCheckpointOut,
  AuditLedgerExportOut,
  BenchmarkReportOut,
  ChaosSwitchboardOut,
  ChaosToggleRequest,
  ConnectorConfigOut,
  ConnectorConnectionTestOut,
  ConnectorReconcileOut,
  ConnectorSyncRunOut,
  ConnectorUpsertRequest,
  CustomerRegisterRequest,
  DeadLetterOut,
  DemoOptionsOut,
  DemoRoleKey,
  DependencyHealth,
  ErrorResponse,
  ForgotPasswordResponse,
  IncidentRecordOut,
  LangfuseTraceSummaryOut,
  LedgerIntegrityReport,
  LivenessResponse,
  ObservabilitySummaryOut,
  OIDCTokenResponse,
  OperationalAlertOut,
  OpsApprovalDetailOut,
  OpsApprovalReviewDecisionOut,
  OpsApprovalReviewDecisionRequest,
  OpsCaseWorkspaceOut,
  OpsEscalationItem,
  OpsFullProofReceipt,
  OpsKBDocumentItem,
  OpsMCPOperationItem,
  OpsOverviewMetricsOut,
  OpsPolicyPackOut,
  OpsTenantSettingsOut,
  OpsTicketInboxItem,
  OpsUserRoleItem,
  OTPChallengeOut,
  OTPVerifyResultOut,
  PortalAccountOut,
  PortalAttachmentOut,
  PortalCaseCreateRequest,
  PortalCaseDetail,
  PortalCaseFeedbackOut,
  PortalCaseSummary,
  PortalClarificationRequest,
  PortalFeedbackRequest,
  PortalOrderOut,
  PortalReopenRequest,
  ProviderCatalogEntry,
  ReadinessResponse,
  RecoveryJobOut,
  ResilienceStatusOut,
  SessionPrincipalOut,
  SystemInfoResponse,
  TenantOptionOut,
  WebhookEventLogOut,
  WorkerJobCreateRequest,
  WorkerJobStatusResponse,
  WorkflowRunOut,
} from '@quorum/contracts';

const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '');
const TOKEN_STORAGE_KEY = 'quorum_portal_access_token';
const TENANT_STORAGE_KEY = 'quorum_portal_tenant_id';
let sessionAbortController = new AbortController();

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly correlationId?: string;

  constructor(status: number, message: string, code = 'API_ERROR', requestId?: string, correlationId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.correlationId = correlationId;
  }
}

export function getStoredAccessToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function getStoredTenantId(): string {
  try {
    return window.sessionStorage.getItem(TENANT_STORAGE_KEY) || 'sandbox-default';
  } catch {
    return 'sandbox-default';
  }
}

export function setStoredTenantId(tenantId: string): void {
  try {
    if (tenantId) window.sessionStorage.setItem(TENANT_STORAGE_KEY, tenantId);
  } catch {
    // Ignore storage unavailable errors
  }
}

export function setStoredSession(token: string | null, tenantId?: string): void {
  try {
    if (token) {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
      if (tenantId) window.sessionStorage.setItem(TENANT_STORAGE_KEY, tenantId);
    } else {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      sessionAbortController.abort();
      sessionAbortController = new AbortController();
    }
  } catch {
    // Ignore storage unavailable errors
  }
}

async function request<T>(path: string, options?: RequestInit & { isMultipart?: boolean }): Promise<T> {
  const correlationId =
    typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `web-${Date.now()}`;
  const token = getStoredAccessToken();
  const headers: Record<string, string> = {
    'X-Correlation-ID': correlationId,
    ...(options?.isMultipart ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };

  if (options?.headers) {
    Object.assign(headers, options.headers as Record<string, string>);
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      signal: options?.signal ?? sessionAbortController.signal,
      headers,
      credentials: 'include',
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new ApiClientError(0, 'Network connection interrupted. Please check your connection and retry.', 'OFFLINE');
  }

  if (!res.ok) {
    if (
      res.status === 401 &&
      !path.startsWith('/api/v1/auth/token') &&
      !path.startsWith('/api/v1/auth/register') &&
      !path.startsWith('/api/v1/auth/demo-login')
    ) {
      try {
        window.dispatchEvent(new CustomEvent('quorum:unauthorized'));
      } catch {
        // Ignore outside browser DOM
      }
    }
    try {
      const body = (await res.json()) as Partial<ErrorResponse> & { detail?: string };
      if (body?.error) {
        throw new ApiClientError(
          res.status,
          body.error.message,
          body.error.code,
          body.error.request_id,
          body.error.correlation_id
        );
      }
      if (typeof body?.detail === 'string') {
        throw new ApiClientError(res.status, body.detail, `HTTP_${res.status}`);
      }
    } catch (err) {
      if (err instanceof ApiClientError) throw err;
    }
    throw new ApiClientError(res.status, `Request failed with HTTP ${res.status}`, `HTTP_${res.status}`);
  }

  return res.json() as Promise<T>;
}

export function buildPortalWebSocketUrl(token: string): string {
  const encoded = encodeURIComponent(token);
  if (API_BASE.startsWith('https://')) {
    return `wss://${API_BASE.slice(8)}/api/v1/portal/ws?token=${encoded}`;
  }
  if (API_BASE.startsWith('http://')) {
    return `ws://${API_BASE.slice(7)}/api/v1/portal/ws?token=${encoded}`;
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/api/v1/portal/ws?token=${encoded}`;
}

export function buildOpsWebSocketUrl(token: string): string {
  const encoded = encodeURIComponent(token);
  if (API_BASE.startsWith('https://')) {
    return `wss://${API_BASE.slice(8)}/api/v1/ops/ws?token=${encoded}`;
  }
  if (API_BASE.startsWith('http://')) {
    return `ws://${API_BASE.slice(7)}/api/v1/ops/ws?token=${encoded}`;
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/api/v1/ops/ws?token=${encoded}`;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export const opsApi = {
  getOverview: () => request<OpsOverviewMetricsOut>('/api/v1/ops/overview'),
  getEvaluationSummary: () => request<BenchmarkReportOut>('/api/v1/ops/evaluation-summary'),
  listTickets: (params: {
    q?: string;
    status?: string;
    priority?: string;
    channel?: string;
    escalated_only?: boolean;
    limit?: number;
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set('q', params.q);
    if (params.status) qs.set('status', params.status);
    if (params.priority) qs.set('priority', params.priority);
    if (params.channel) qs.set('channel', params.channel);
    if (params.escalated_only) qs.set('escalated_only', 'true');
    qs.set('limit', String(params.limit ?? 20));
    qs.set('offset', String(params.offset ?? 0));
    return request<Paginated<OpsTicketInboxItem>>(`/api/v1/ops/tickets?${qs.toString()}`);
  },
  getCaseWorkspace: (caseRef: string) =>
    request<OpsCaseWorkspaceOut>(`/api/v1/ops/cases/${encodeURIComponent(caseRef)}`),
  listApprovals: (params?: { status?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    qs.set('limit', String(params?.limit ?? 25));
    qs.set('offset', String(params?.offset ?? 0));
    return request<Paginated<OpsApprovalDetailOut>>(`/api/v1/ops/approvals?${qs.toString()}`);
  },
  reviewAndDecideApproval: (approvalId: string, body: OpsApprovalReviewDecisionRequest) =>
    request<OpsApprovalReviewDecisionOut>(
      `/api/v1/ops/approvals/${encodeURIComponent(approvalId)}/review-and-decide`,
      {
        method: 'POST',
        body: JSON.stringify(body),
      }
    ),
  listEscalations: (params?: { limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    qs.set('limit', String(params?.limit ?? 50));
    qs.set('offset', String(params?.offset ?? 0));
    return request<Paginated<OpsEscalationItem>>(`/api/v1/ops/escalations?${qs.toString()}`);
  },
  assignEscalation: (ticketId: string, assigneeUserId: string, note: string) =>
    request<OpsEscalationItem>(`/api/v1/ops/escalations/${encodeURIComponent(ticketId)}/assign`, {
      method: 'POST',
      body: JSON.stringify({ assignee_user_id: assigneeUserId, note }),
    }),
  listWorkflows: (limit = 25) =>
    request<Paginated<WorkflowRunOut>>(`/api/v1/workflows?limit=${limit}`),
  startWorkflowCase: (body: {
    sender_ref: string;
    subject: string;
    message: string;
    order_id?: string | null;
    identity_verified_override?: boolean;
  }) =>
    request<WorkflowRunOut>('/api/v1/workflows/cases', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listMcpOperations: (params?: { tool_name?: string; case_id?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.tool_name) qs.set('tool_name', params.tool_name);
    if (params?.case_id) qs.set('case_id', params.case_id);
    qs.set('limit', String(params?.limit ?? 25));
    qs.set('offset', String(params?.offset ?? 0));
    return request<Paginated<OpsMCPOperationItem>>(`/api/v1/mcp/operations?${qs.toString()}`);
  },
  listProofReceipts: (limit = 25, offset = 0) =>
    request<Paginated<OpsFullProofReceipt>>(`/api/v1/proofs/receipts?limit=${limit}&offset=${offset}`),
  verifyAuditLedger: () => request<LedgerIntegrityReport>('/api/v1/audit-ledger/verify'),
  createAuditCheckpoint: () =>
    request<AuditCheckpointOut>('/api/v1/audit-ledger/checkpoints', { method: 'POST' }),
  exportAuditLedger: () => request<AuditLedgerExportOut>('/api/v1/audit-ledger/export'),
  listKbDocuments: (limit = 50, offset = 0) =>
    request<Paginated<OpsKBDocumentItem>>(`/api/v1/knowledge/documents?limit=${limit}&offset=${offset}`),
  searchKb: (query: string) =>
    request<{ results: Array<{ chunk_id: string; document_id: string; clause_id?: string; excerpt: string; score: number }> }>(
      '/api/v1/knowledge/search',
      { method: 'POST', body: JSON.stringify({ query, top_k: 5 }) }
    ),
  uploadKbDocument: (form: FormData) =>
    request<OpsKBDocumentItem>('/api/v1/knowledge/documents', {
      method: 'POST',
      body: form,
      isMultipart: true,
    }),
  reindexKbDocument: (docId: string) =>
    request<OpsKBDocumentItem>(`/api/v1/knowledge/documents/${encodeURIComponent(docId)}/reindex`, {
      method: 'POST',
    }),
  deleteKbDocument: (docId: string) =>
    request<OpsKBDocumentItem>(`/api/v1/knowledge/documents/${encodeURIComponent(docId)}`, {
      method: 'DELETE',
    }),
  getPolicyPack: () => request<OpsPolicyPackOut>('/api/v1/ops/policies'),
  evaluatePolicyDryRun: (body: {
    case_id: string;
    intent_category: string;
    proposed_action: string;
    facts: Record<string, unknown>;
  }) =>
    request<Record<string, unknown>>('/api/v1/policy/evaluate', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getTenantSettings: () => request<OpsTenantSettingsOut>('/api/v1/ops/tenant-settings'),
  updateUserRole: (userId: string, role: string) =>
    request<OpsUserRoleItem>(`/api/v1/ops/users/${encodeURIComponent(userId)}/role`, {
      method: 'POST',
      body: JSON.stringify({ role }),
    }),
  listSecurityEvents: (limit = 25, offset = 0) =>
    request<Paginated<Record<string, unknown>>>(`/api/v1/audit/security-events?limit=${limit}&offset=${offset}`),
  getResilienceStatus: () => request<ResilienceStatusOut>('/api/v1/resilience/status'),
  listIncidents: () => request<IncidentRecordOut[]>('/api/v1/resilience/incidents'),
  listAlerts: () => request<OperationalAlertOut[]>('/api/v1/resilience/alerts'),
  ackAlert: (alertId: string) =>
    request<{ alert_id: string; acknowledged: boolean }>(
      `/api/v1/resilience/alerts/${encodeURIComponent(alertId)}/ack`,
      { method: 'POST' }
    ),
  listRecoveryJobs: () => request<RecoveryJobOut[]>('/api/v1/resilience/recovery/jobs'),
  listDeadLetters: () => request<DeadLetterOut[]>('/api/v1/resilience/dead-letters'),
  runRecoveryCycle: () => request<Record<string, number>>('/api/v1/resilience/recovery/run', { method: 'POST' }),
  resetCircuitBreakers: () =>
    request<Record<string, unknown>>('/api/v1/resilience/circuit-breakers/reset', { method: 'POST' }),
  getChaosStatus: () => request<ChaosSwitchboardOut>('/api/v1/chaos/status'),
  toggleChaosFault: (body: ChaosToggleRequest) =>
    request<ChaosSwitchboardOut>('/api/v1/chaos/toggle', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  resetChaos: () => request<ChaosSwitchboardOut>('/api/v1/chaos/reset', { method: 'POST' }),
};

export interface PolicyPackMeta {
  policy_pack: string;
  version: string;
  rule_count: number;
  rule_ids: string[];
}

export const authApi = {
  login: async (username: string, password: string, tenant_id = 'sandbox-default'): Promise<OIDCTokenResponse> => {
    const res = await request<OIDCTokenResponse>('/api/v1/auth/token', {
      method: 'POST',
      body: JSON.stringify({ grant_type: 'password', username, password, tenant_id, issue_cookie: true }),
    });
    setStoredSession(res.access_token, res.tenant_id);
    return res;
  },
  register: async (body: CustomerRegisterRequest): Promise<OIDCTokenResponse> => {
    const res = await request<OIDCTokenResponse>('/api/v1/auth/register', {
      method: 'POST',
      body: JSON.stringify({ ...body, issue_cookie: true }),
    });
    setStoredSession(res.access_token, res.tenant_id);
    return res;
  },
  listTenants: () => request<TenantOptionOut[]>('/api/v1/auth/tenants'),
  forgotPassword: (email: string, tenant_id = 'sandbox-default') =>
    request<ForgotPasswordResponse>('/api/v1/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email, tenant_id }),
    }),
  getDemoOptions: () => request<DemoOptionsOut>('/api/v1/auth/demo-options'),
  demoLogin: async (role: DemoRoleKey, tenant_id = 'sandbox-default'): Promise<OIDCTokenResponse> => {
    const res = await request<OIDCTokenResponse>('/api/v1/auth/demo-login', {
      method: 'POST',
      body: JSON.stringify({ role, tenant_id, issue_cookie: true }),
    });
    setStoredSession(res.access_token, res.tenant_id);
    return res;
  },
  logout: async (explicitToken?: string | null): Promise<void> => {
    try {
      const headers = explicitToken ? { Authorization: `Bearer ${explicitToken}` } : undefined;
      if (explicitToken || getStoredAccessToken()) {
        await request('/api/v1/auth/logout', {
          method: 'POST',
          headers,
          signal: new AbortController().signal,
        });
      }
    } finally {
      if (getStoredAccessToken()) {
        setStoredSession(null);
      }
    }
  },
  me: () => request<SessionPrincipalOut>('/api/v1/auth/me'),
};

export const portalApi = {
  getAccount: () => request<PortalAccountOut>('/api/v1/portal/account'),
  listOrders: () => request<PortalOrderOut[]>('/api/v1/portal/orders'),
  listCases: (statusFilter?: string) => {
    const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : '';
    return request<PortalCaseSummary[]>(`/api/v1/portal/cases${qs}`);
  },
  getCase: (caseRef: string) =>
    request<PortalCaseDetail>(`/api/v1/portal/cases/${encodeURIComponent(caseRef)}`),
  createCase: (body: PortalCaseCreateRequest) =>
    request<PortalCaseDetail>('/api/v1/portal/cases', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  submitClarification: (caseRef: string, body: PortalClarificationRequest) =>
    request<PortalCaseDetail>(`/api/v1/portal/cases/${encodeURIComponent(caseRef)}/clarify`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  uploadAttachment: (caseRef: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<PortalAttachmentOut>(`/api/v1/portal/cases/${encodeURIComponent(caseRef)}/attachments`, {
      method: 'POST',
      body: form,
      isMultipart: true,
    });
  },
  requestOtpChallenge: (customer_id: string, channel: 'email' | 'sms') =>
    request<OTPChallengeOut>('/api/v1/identity/otp/challenge', {
      method: 'POST',
      body: JSON.stringify({ customer_id, channel }),
    }),
  verifyOtp: (challenge_id: string, otp_code: string) =>
    request<OTPVerifyResultOut>('/api/v1/identity/otp/verify', {
      method: 'POST',
      body: JSON.stringify({ challenge_id, otp_code }),
    }),
  submitFeedback: (caseRef: string, body: PortalFeedbackRequest) =>
    request<PortalCaseFeedbackOut>(`/api/v1/portal/cases/${encodeURIComponent(caseRef)}/feedback`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  reopenCase: (caseRef: string, body: PortalReopenRequest) =>
    request<PortalCaseDetail>(`/api/v1/portal/cases/${encodeURIComponent(caseRef)}/reopen`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};

export const foundationApi = {
  getLiveness: () => request<LivenessResponse>('/health/live'),
  getReadiness: () => request<ReadinessResponse>('/health/ready'),
  getSystemInfo: () => request<SystemInfoResponse>('/api/v1/system/info'),
  getDependencies: () => request<DependencyHealth[]>('/api/v1/system/dependencies'),
  getPolicyMeta: () => request<PolicyPackMeta>('/api/v1/system/policies'),
  enqueueWorkerJob: (body: WorkerJobCreateRequest) =>
    request<WorkerJobStatusResponse>('/api/v1/system/worker-jobs', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getWorkerJob: (jobId: string) =>
    request<WorkerJobStatusResponse>(`/api/v1/system/worker-jobs/${encodeURIComponent(jobId)}`),
};

export const integrationsApi = {
  getCatalog: () => request<ProviderCatalogEntry[]>('/api/v1/integrations/catalog'),
  listConnectors: () => request<ConnectorConfigOut[]>('/api/v1/integrations/connectors'),
  upsertConnector: (body: ConnectorUpsertRequest) =>
    request<ConnectorConfigOut>('/api/v1/integrations/connectors', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  testConnector: (connectorId: string) =>
    request<ConnectorConnectionTestOut>(
      `/api/v1/integrations/connectors/${encodeURIComponent(connectorId)}/test`,
      { method: 'POST' }
    ),
  activateConnector: (connectorId: string) =>
    request<ConnectorConfigOut>(
      `/api/v1/integrations/connectors/${encodeURIComponent(connectorId)}/activate`,
      { method: 'POST' }
    ),
  syncConnector: (connectorId: string) =>
    request<ConnectorSyncRunOut>(
      `/api/v1/integrations/connectors/${encodeURIComponent(connectorId)}/sync`,
      { method: 'POST', body: JSON.stringify({ max_pages: 3, page_size: 25 }) }
    ),
  listSyncRuns: () => request<ConnectorSyncRunOut[]>('/api/v1/integrations/sync-runs'),
  listWebhookEvents: () => request<WebhookEventLogOut[]>('/api/v1/integrations/webhooks/events'),
  reconcile: () => request<ConnectorReconcileOut>('/api/v1/integrations/reconcile', { method: 'POST' }),
};

export const observabilityApi = {
  getSummary: () => request<ObservabilitySummaryOut>('/api/v1/observability/summary'),
  listTraces: (limit = 15) => request<LangfuseTraceSummaryOut[]>(`/api/v1/observability/traces?limit=${limit}`),
};
