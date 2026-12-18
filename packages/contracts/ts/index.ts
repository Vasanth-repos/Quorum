export interface ErrorDetail {
  code: string;
  message: string;
  details?: Record<string, unknown> | unknown[] | null;
  request_id: string;
  correlation_id: string;
}

export interface ErrorResponse {
  error: ErrorDetail;
}

export interface DependencyHealth {
  name: string;
  status: 'up' | 'down' | 'degraded';
  latency_ms?: number | null;
  detail?: string | null;
}

export interface LivenessResponse {
  status: 'alive';
  service: string;
  version: string;
  timestamp: string;
}

export interface ReadinessResponse {
  status: 'ready' | 'not_ready';
  service: string;
  version: string;
  dependencies: DependencyHealth[];
  timestamp: string;
}

export interface SystemInfoResponse {
  service: string;
  version: string;
  environment: string;
  api_prefix: string;
  contracts_version: string;
  python_version: string;
  platform: string;
}

export interface WorkerJobCreateRequest {
  job_type: 'echo' | 'health_ping';
  payload: Record<string, unknown>;
}

export interface WorkerJobStatusResponse {
  job_id: string;
  task_id: string;
  job_type: string;
  status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED';
  correlation_id: string;
  result?: Record<string, unknown> | null;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface QuorumEventEnvelope {
  event_id: string;
  event_type: string;
  source: string;
  correlation_id: string;
  timestamp: string;
  payload: Record<string, unknown>;
}

export * from './evaluation';
export * from './sandbox';
export * from './intake';
export * from './integrations';
export * from './knowledge';
export * from './policy';
export * from './mcp';
export * from './observability';
export * from './ops';
export * from './proof';
export * from './portal';
export * from './resilience';
export * from './security';
export * from './workflow';
