import type {
  DependencyHealth,
  ErrorResponse,
  LivenessResponse,
  ReadinessResponse,
  SystemInfoResponse,
  WorkerJobCreateRequest,
  WorkerJobStatusResponse,
} from '@quorum/contracts';

const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '');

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

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const correlationId = typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `web-${Date.now()}`;
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      'X-Correlation-ID': correlationId,
      ...(options?.headers || {}),
    },
    ...options,
  });

  if (!res.ok) {
    try {
      const body = (await res.json()) as ErrorResponse;
      if (body?.error) {
        throw new ApiClientError(
          res.status,
          body.error.message,
          body.error.code,
          body.error.request_id,
          body.error.correlation_id
        );
      }
    } catch (err) {
      if (err instanceof ApiClientError) throw err;
    }
    throw new ApiClientError(res.status, `HTTP ${res.status}`);
  }

  return res.json() as Promise<T>;
}

export interface PolicyPackMeta {
  policy_pack: string;
  version: string;
  rule_count: number;
  rule_ids: string[];
}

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
