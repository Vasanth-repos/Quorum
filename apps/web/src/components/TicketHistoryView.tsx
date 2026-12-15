import { useMemo, useState } from 'react';
import { CheckCircle2, RefreshCw, Search } from 'lucide-react';
import type { PortalCaseSummary } from '@quorum/contracts';
import { formatDateTime, getStatusPresentation } from '../utils/formatters';

interface TicketHistoryViewProps {
  cases: PortalCaseSummary[];
  loading: boolean;
  onRefresh: () => void;
  onOpenCase: (workflowId: string) => void;
  onStartNewRequest: () => void;
}

export function TicketHistoryView({
  cases,
  loading,
  onRefresh,
  onOpenCase,
  onStartNewRequest,
}: TicketHistoryViewProps) {
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('ALL');

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return cases.filter((c) => {
      if (statusFilter === 'ACTION_NEEDED' && !c.clarification_needed) return false;
      if (statusFilter === 'APPROVAL' && !c.approval_pending) return false;
      if (statusFilter === 'RESOLVED' && c.status !== 'COMPLETED') return false;
      if (statusFilter === 'ESCALATED' && !c.escalated) return false;
      if (!q) return true;
      return (
        c.subject.toLowerCase().includes(q) ||
        c.case_id.toLowerCase().includes(q) ||
        (c.order_id || '').toLowerCase().includes(q)
      );
    });
  }, [cases, query, statusFilter]);

  return (
    <section className="space-y-4 rounded-xl border border-quorum-border bg-white p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Support Case History</h1>
          <p className="text-xs text-quorum-muted">
            Inspect active requests, clarification prompts, approval statuses, and verified proof receipts.
          </p>
        </div>

        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-md border border-quorum-border bg-white px-3 py-1.5 text-xs font-medium text-quorum-navy hover:bg-slate-50 disabled:opacity-50"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-quorum-border pb-4">
        <div className="relative min-w-[240px] flex-1">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" aria-hidden="true" />
          <label htmlFor="history-search" className="sr-only">
            Search cases by subject, case ID, or order ID
          </label>
          <input
            id="history-search"
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by subject, case ID, or order #..."
            className="w-full rounded-md border border-quorum-border py-1.5 pl-9 pr-3 text-sm focus:border-quorum-navy focus:outline-none"
          />
        </div>

        <div role="group" aria-label="Filter support cases by status" className="flex flex-wrap gap-1.5">
          {[
            { id: 'ALL', label: 'All' },
            { id: 'ACTION_NEEDED', label: 'Clarification Needed' },
            { id: 'APPROVAL', label: 'Approval Pending' },
            { id: 'RESOLVED', label: 'Resolved' },
            { id: 'ESCALATED', label: 'Escalated' },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setStatusFilter(tab.id)}
              aria-pressed={statusFilter === tab.id}
              className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                statusFilter === tab.id
                  ? 'border-quorum-navy bg-quorum-navy text-white'
                  : 'border-quorum-border bg-white text-quorum-muted hover:text-quorum-navy'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {loading && cases.length === 0 ? (
        <div className="py-10 text-center text-sm text-quorum-muted">Loading support cases...</div>
      ) : filtered.length === 0 ? (
        <div className="rounded-lg border border-dashed border-quorum-border bg-quorum-canvas p-8 text-center">
          <p className="text-sm font-medium text-quorum-navy">No matching support cases found.</p>
          <p className="mt-1 text-xs text-quorum-muted">
            Adjust your filter or submit a new support request.
          </p>
          <button
            type="button"
            onClick={onStartNewRequest}
            className="mt-3 rounded-md bg-quorum-navy px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-quorum-navyHover"
          >
            New Support Request
          </button>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-quorum-border text-xs uppercase tracking-wide text-quorum-muted">
                <th className="py-2.5 pr-4 font-semibold">Case &amp; Subject</th>
                <th className="py-2.5 pr-4 font-semibold">Order</th>
                <th className="py-2.5 pr-4 font-semibold">Status</th>
                <th className="py-2.5 pr-4 font-semibold">Proof</th>
                <th className="py-2.5 text-right font-semibold">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-quorum-border">
              {filtered.map((c) => {
                const st = getStatusPresentation(c.status);
                return (
                  <tr key={c.workflow_id} className="hover:bg-slate-50">
                    <td className="py-3 pr-4">
                      <button
                        type="button"
                        onClick={() => onOpenCase(c.workflow_id)}
                        className="text-left font-semibold text-quorum-navy hover:underline"
                      >
                        {c.subject}
                      </button>
                      <div className="text-xs text-quorum-muted tabular-nums">{c.case_id}</div>
                    </td>
                    <td className="py-3 pr-4 text-xs text-quorum-muted tabular-nums">
                      {c.order_id || '—'}
                    </td>
                    <td className="py-3 pr-4">
                      <span className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-medium ${st.className}`}>
                        {st.label}
                      </span>
                    </td>
                    <td className="py-3 pr-4 text-xs">
                      {c.has_proof_receipt ? (
                        <span className="inline-flex items-center gap-1 font-medium text-emerald-800">
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          Receipt Ready
                        </span>
                      ) : (
                        <span className="text-quorum-muted">—</span>
                      )}
                    </td>
                    <td className="py-3 text-right text-xs text-quorum-muted tabular-nums">
                      {formatDateTime(c.updated_at)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
