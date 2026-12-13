import { useCallback, useEffect, useState } from 'react';
import { Activity, CheckCircle2, Play, RefreshCw, Server, XCircle } from 'lucide-react';
import type { DependencyHealth, SystemInfoResponse, WorkerJobStatusResponse } from '@quorum/contracts';
import { ApiClientError, foundationApi, type PolicyPackMeta } from './api/client';

export default function App() {
  const [info, setInfo] = useState<SystemInfoResponse | null>(null);
  const [dependencies, setDependencies] = useState<DependencyHealth[]>([]);
  const [policyMeta, setPolicyMeta] = useState<PolicyPackMeta | null>(null);
  const [workerJob, setWorkerJob] = useState<WorkerJobStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [runningJob, setRunningJob] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadFoundationState = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sysInfo, deps, policies] = await Promise.all([
        foundationApi.getSystemInfo(),
        foundationApi.getDependencies(),
        foundationApi.getPolicyMeta(),
      ]);
      setInfo(sysInfo);
      setDependencies(deps);
      setPolicyMeta(policies);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(`${err.code}: ${err.message}`);
      } else {
        setError(err instanceof Error ? err.message : 'Unable to reach Quorum API');
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadFoundationState();
  }, [loadFoundationState]);

  const handleRunWorkerTest = async () => {
    setRunningJob(true);
    setError(null);
    try {
      const job = await foundationApi.enqueueWorkerJob({
        job_type: 'echo',
        payload: { source: 'apps/web', check: 'phase01_worker_connectivity' },
      });
      setWorkerJob(job);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to enqueue worker test job');
    } finally {
      setRunningJob(false);
    }
  };

  const handleRefreshJob = async () => {
    if (!workerJob) return;
    try {
      const updated = await foundationApi.getWorkerJob(workerJob.job_id);
      setWorkerJob(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to refresh job status');
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-8 w-8 items-center justify-center rounded-md bg-slate-900 text-sm font-bold text-white">
              Q
            </div>
            <div>
              <h1 className="text-base font-semibold tracking-tight text-slate-900">
                Quorum Engineering Foundation
              </h1>
              <p className="text-xs text-slate-500">
                Phase 01 Platform Diagnostics · API v1, Persistence, Storage &amp; Worker Connectivity
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => void loadFoundationState()}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh Checks
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-6 py-6">
        {error && (
          <div
            role="alert"
            className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
          >
            {error}
          </div>
        )}

        <section className="grid gap-4 md:grid-cols-3">
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-slate-500">
              <Server className="h-3.5 w-3.5" /> API Service
            </div>
            <div className="mt-2 text-lg font-semibold text-slate-900">
              {info ? `${info.service} v${info.version}` : 'Unavailable'}
            </div>
            <div className="mt-1 text-xs text-slate-500">
              {info ? `Env: ${info.environment} · Python ${info.python_version}` : 'Waiting for /api/v1/system/info'}
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-slate-500">
              <Activity className="h-3.5 w-3.5" /> Policy Pack Loaded
            </div>
            <div className="mt-2 text-lg font-semibold text-slate-900">
              {policyMeta ? `${policyMeta.policy_pack} (${policyMeta.version})` : 'Not Loaded'}
            </div>
            <div className="mt-1 text-xs text-slate-500">
              {policyMeta ? `${policyMeta.rule_count} deterministic rules validated` : 'YAML schema check'}
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
              Dependency Readiness
            </div>
            <div className="mt-2 text-lg font-semibold text-slate-900">
              {dependencies.filter((d) => d.status === 'up').length} / {dependencies.length || 0} Up
            </div>
            <div className="mt-1 text-xs text-slate-500">
              Live probe of DB, Redis, S3 &amp; Celery worker
            </div>
          </div>
        </section>

        <section className="rounded-lg border border-slate-200 bg-white p-5">
          <h2 className="text-sm font-semibold text-slate-900">Real Dependency Probes</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Status reflects live infrastructure probes from <code className="font-mono">/api/v1/system/dependencies</code>.
          </p>

          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs uppercase text-slate-500">
                  <th className="py-2 pr-4">Dependency</th>
                  <th className="py-2 pr-4">Status</th>
                  <th className="py-2 pr-4">Latency</th>
                  <th className="py-2">Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {dependencies.map((dep) => (
                  <tr key={dep.name}>
                    <td className="py-2.5 pr-4 font-mono text-xs font-medium text-slate-800">{dep.name}</td>
                    <td className="py-2.5 pr-4">
                      {dep.status === 'up' ? (
                        <span className="inline-flex items-center gap-1 rounded bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">
                          <CheckCircle2 className="h-3.5 w-3.5" /> up
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded bg-rose-50 px-2 py-0.5 text-xs font-medium text-rose-700">
                          <XCircle className="h-3.5 w-3.5" /> {dep.status}
                        </span>
                      )}
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-xs text-slate-600">
                      {dep.latency_ms !== null && dep.latency_ms !== undefined ? `${dep.latency_ms} ms` : '—'}
                    </td>
                    <td className="py-2.5 font-mono text-xs text-slate-500">{dep.detail || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="rounded-lg border border-slate-200 bg-white p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">Background Worker Connectivity</h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Enqueues a foundation test task via Celery (<code className="font-mono">/api/v1/system/worker-jobs</code>).
              </p>
            </div>
            <div className="flex items-center gap-2">
              {workerJob && (
                <button
                  type="button"
                  onClick={() => void handleRefreshJob()}
                  className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Poll Status
                </button>
              )}
              <button
                type="button"
                onClick={() => void handleRunWorkerTest()}
                disabled={runningJob}
                className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                {runningJob ? 'Enqueueing…' : 'Enqueue Worker Test Job'}
              </button>
            </div>
          </div>

          {workerJob && (
            <pre className="mt-4 overflow-x-auto rounded-md border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800">
              {JSON.stringify(workerJob, null, 2)}
            </pre>
          )}
        </section>
      </main>
    </div>
  );
}
