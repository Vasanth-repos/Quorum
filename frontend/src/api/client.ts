import type {
  ApprovalItem,
  CaseDetail,
  CaseListItem,
  ChannelType,
  ChaosFlags,
  EvalSuiteResult,
  HandoffItem,
  ProofReceipt,
  RefundDraftItem,
} from '../types/quorum';

const STORAGE_KEY = 'quorum_api_base';
const TOKEN_STORAGE_KEY = 'quorum_auth_token';

export interface AuthUserInfo {
  user_id: string;
  role: 'customer' | 'supervisor' | 'admin';
  name: string;
  email?: string | null;
  authenticated?: boolean;
  auth_required?: boolean;
}

export interface DemoAccountInfo {
  username: string;
  role: 'customer' | 'supervisor' | 'admin';
  name: string;
  email?: string | null;
}

export function getAuthToken(): string {
  if (typeof window === 'undefined') return '';
  return window.localStorage.getItem(TOKEN_STORAGE_KEY) || '';
}

export function setAuthToken(token: string): void {
  if (typeof window === 'undefined') return;
  const cleaned = token.trim();
  if (cleaned) {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, cleaned);
  } else {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export function getApiBase(): string {
  if (typeof window !== 'undefined') {
    const param = new URLSearchParams(window.location.search).get('api');
    if (param) {
      const cleaned = param.replace(/\/+$/, '');
      window.localStorage.setItem(STORAGE_KEY, cleaned);
      return cleaned;
    }
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored) return stored.replace(/\/+$/, '');
  }
  return (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '');
}

export function setApiBase(url: string): void {
  if (typeof window === 'undefined') return;
  const cleaned = url.trim().replace(/\/+$/, '');
  if (cleaned) {
    window.localStorage.setItem(STORAGE_KEY, cleaned);
  } else {
    window.localStorage.removeItem(STORAGE_KEY);
  }
}

export function getWsUrl(): string {
  const base = getApiBase();
  if (base.startsWith('https://')) return `${base.replace('https://', 'wss://')}/ws/events`;
  if (base.startsWith('http://')) return `${base.replace('http://', 'ws://')}/ws/events`;
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws/events`;
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const fullUrl = url.startsWith('http') ? url : `${getApiBase()}${url}`;
  const token = getAuthToken();
  const authHeader: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
  const res = await fetch(fullUrl, {
    headers: { 'Content-Type': 'application/json', ...authHeader, ...(options?.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      detail = err.detail || detail;
    } catch {
      // ignore non-json
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  health: () => request<{ status: string; service: string }>('/health'),
  login: (username: string, passcode = 'demo') =>
    request<{ access_token: string; token_type: string; user: AuthUserInfo }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, passcode }),
    }),
  me: () => request<AuthUserInfo>('/api/auth/me'),
  listAccounts: () => request<DemoAccountInfo[]>('/api/auth/accounts'),
  submitCase: (payload: {
    channel: ChannelType;
    sender_email?: string;
    sender_phone?: string;
    customer_name?: string;
    subject: string;
    message: string;
    order_id?: string;
    attachments?: string[];
    new_shipping_address?: string;
  }) => request<CaseDetail>('/api/cases', { method: 'POST', body: JSON.stringify(payload) }),

  listCases: () => request<CaseListItem[]>('/api/cases'),
  getCase: (caseId: string) => request<CaseDetail>(`/api/cases/${encodeURIComponent(caseId)}`),
  replyCase: (caseId: string, payload: { message: string; channel: ChannelType; order_id?: string }) =>
    request<CaseDetail>(`/api/cases/${encodeURIComponent(caseId)}/reply`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  verifyOtp: (caseId: string, otpCode: string) =>
    request<Record<string, unknown>>(`/api/cases/${encodeURIComponent(caseId)}/verify-otp`, {
      method: 'POST',
      body: JSON.stringify({ otp_code: otpCode }),
    }),
  recoverCase: (caseId: string) =>
    request<Record<string, unknown>>(`/api/cases/${encodeURIComponent(caseId)}/recover`, { method: 'POST' }),
  recentEvents: () => request<Array<Record<string, unknown>>>('/api/cases/events/recent'),

  listApprovals: () => request<ApprovalItem[]>('/api/approvals'),
  decideApproval: (
    approvalId: string,
    payload: {
      approver_id: string;
      decision: 'approve' | 'reject' | 'edit';
      note?: string;
      edited_payload?: Record<string, unknown>;
    }
  ) =>
    request<{ approval_status: string; message?: string; case?: CaseDetail }>(
      `/api/approvals/${encodeURIComponent(approvalId)}/decide`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  listHandoffs: () => request<HandoffItem[]>('/api/handoffs'),
  listRefunds: () => request<RefundDraftItem[]>('/api/refunds'),
  releaseRefund: (refundId: string, approver_id: string, second_approver_id?: string) =>
    request<{ refund_id: string; status: string; released_at: string }>(
      `/api/refunds/${encodeURIComponent(refundId)}/release`,
      { method: 'POST', body: JSON.stringify({ approver_id, second_approver_id }) }
    ),
  listFraudQueue: () => request<Array<Record<string, unknown>>>('/api/fraud-queue'),

  getChaos: () => request<ChaosFlags>('/api/chaos'),
  updateChaos: (patch: Partial<ChaosFlags>) =>
    request<ChaosFlags>('/api/chaos', { method: 'POST', body: JSON.stringify(patch) }),
  resetChaos: () => request<ChaosFlags>('/api/chaos/reset', { method: 'POST' }),
  enterpriseSnapshot: () => request<Record<string, unknown>>('/api/chaos/enterprise-snapshot'),

  listReceipts: () => request<ProofReceipt[]>('/api/audit/receipts'),
  getAuditChain: () =>
    request<{ integrity: Record<string, unknown>; entries: Array<Record<string, unknown>> }>('/api/audit/chain'),
  verifyAuditChain: () => request<Record<string, unknown>>('/api/audit/verify'),

  getEval: () => request<EvalSuiteResult>('/api/eval'),
  runEval: () => request<EvalSuiteResult>('/api/eval/run', { method: 'POST' }),
};
