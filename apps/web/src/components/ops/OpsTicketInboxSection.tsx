import { useState } from 'react';
import { AlertTriangle, ChevronLeft, ChevronRight, RefreshCw, Search, UserPlus } from 'lucide-react';
import type { OpsEscalationItem, OpsTicketInboxItem, OpsUserRoleItem } from '@quorum/contracts';
import { formatDateTime, getStatusPresentation } from '../../utils/formatters';
import { Badge, Button, Card } from '../ui/primitives';

interface OpsTicketInboxSectionProps {
  mode: 'inbox' | 'escalations';
  tickets: OpsTicketInboxItem[];
  totalTickets: number;
  pageOffset: number;
  pageSize: number;
  onPageChange: (nextOffset: number) => void;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  statusFilter: string;
  onStatusFilterChange: (s: string) => void;
  escalations: OpsEscalationItem[];
  staffUsers: OpsUserRoleItem[];
  canAssign: boolean;
  loading: boolean;
  onRefresh: () => void;
  onSelectCase: (caseRef: string) => void;
  onAssignEscalation: (ticketId: string, assigneeUserId: string, note: string) => Promise<void>;
}

export function OpsTicketInboxSection({
  mode,
  tickets,
  totalTickets,
  pageOffset,
  pageSize,
  onPageChange,
  searchQuery,
  onSearchChange,
  statusFilter,
  onStatusFilterChange,
  escalations,
  staffUsers,
  canAssign,
  loading,
  onRefresh,
  onSelectCase,
  onAssignEscalation,
}: OpsTicketInboxSectionProps) {
  const [assigneeByTicket, setAssigneeByTicket] = useState<Record<string, string>>({});
  const [noteByTicket, setNoteByTicket] = useState<Record<string, string>>({});
  const [assigningId, setAssigningId] = useState<string | null>(null);

  if (mode === 'escalations') {
    const assignableStaff = staffUsers.filter((u) => u.role !== 'customer' && u.is_active);
    return (
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-quorum-navy">Human Escalation Queue &amp; SLA Tracking</h1>
            <p className="text-xs text-quorum-muted">
              Escalated and SLA-breached cases ordered by earliest resolution deadline.
            </p>
          </div>
          <Button variant="outline" onClick={onRefresh} disabled={loading}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Refresh Queue</span>
          </Button>
        </div>

        {escalations.length === 0 ? (
          <Card className="p-8 text-center text-sm text-quorum-muted">
            No escalated or SLA-breached tickets in this tenant.
          </Card>
        ) : (
          <div className="space-y-3">
            {escalations.map((esc) => (
              <Card key={esc.ticket_id} className="p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onSelectCase(esc.workflow_id || esc.ticket_id)}
                        className="text-sm font-semibold text-quorum-navy hover:underline"
                      >
                        {esc.subject}
                      </button>
                      <Badge tone={esc.sla_breached ? 'danger' : 'warn'}>
                        {esc.sla_breached
                          ? `SLA Breached (${Math.abs(esc.sla_remaining_minutes)}m overdue)`
                          : `SLA ${esc.sla_remaining_minutes}m remaining`}
                      </Badge>
                      <Badge tone="neutral">{esc.priority}</Badge>
                    </div>
                    <p className="mt-1 text-xs text-quorum-muted tabular-nums">
                      Ticket {esc.ticket_id} · Customer {esc.customer_id || 'Unknown'} · Order {esc.order_id || '—'} · Assigned: {esc.assigned_to_user_id || 'Unassigned'}
                    </p>
                    {esc.incident_summary && (
                      <p className="mt-2 flex items-center gap-1.5 text-xs text-rose-800 dark:text-rose-300">
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>
                          Incident {esc.incident_id}: {esc.incident_summary}
                        </span>
                      </p>
                    )}
                  </div>

                  {canAssign && (
                    <div className="flex flex-wrap items-center gap-2">
                      <select
                        aria-label={`Assign operator for ${esc.ticket_id}`}
                        value={assigneeByTicket[esc.ticket_id] ?? esc.assigned_to_user_id ?? assignableStaff[0]?.user_id ?? ''}
                        onChange={(e) => setAssigneeByTicket((p) => ({ ...p, [esc.ticket_id]: e.target.value }))}
                        className="rounded-md border border-quorum-border bg-quorum-surface px-2.5 py-1.5 text-xs text-quorum-ink"
                      >
                        {assignableStaff.map((u) => (
                          <option key={u.user_id} value={u.user_id}>
                            {u.full_name} ({u.role})
                          </option>
                        ))}
                      </select>
                      <input
                        type="text"
                        aria-label={`Assignment note for ${esc.ticket_id}`}
                        placeholder="Handoff note"
                        value={noteByTicket[esc.ticket_id] ?? ''}
                        onChange={(e) => setNoteByTicket((p) => ({ ...p, [esc.ticket_id]: e.target.value }))}
                        className="rounded-md border border-quorum-border px-2.5 py-1.5 text-xs"
                      />
                      <Button
                        size="sm"
                        disabled={assigningId === esc.ticket_id}
                        onClick={async () => {
                          const target =
                            assigneeByTicket[esc.ticket_id] ??
                            esc.assigned_to_user_id ??
                            assignableStaff[0]?.user_id;
                          if (!target) return;
                          setAssigningId(esc.ticket_id);
                          try {
                            await onAssignEscalation(esc.ticket_id, target, noteByTicket[esc.ticket_id] ?? '');
                          } finally {
                            setAssigningId(null);
                          }
                        }}
                      >
                        <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{assigningId === esc.ticket_id ? 'Assigning...' : 'Assign'}</span>
                      </Button>
                    </div>
                  )}
                </div>
              </Card>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Ticket Inbox</h1>
          <p className="text-xs text-quorum-muted">
            Omnichannel customer tickets linked to workflow runs, evidence, and SLA tracking.
          </p>
        </div>
        <Button variant="outline" onClick={onRefresh} disabled={loading}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh</span>
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-3 border-b border-quorum-border pb-4">
        <div className="relative min-w-[240px] flex-1">
          <Search className="pointer-events-none absolute left-3 top-2 h-4 w-4 text-slate-400" aria-hidden="true" />
          <input
            type="search"
            aria-label="Search tickets"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search ticket ID, subject, order #, or customer ID..."
            className="w-full rounded-md border border-quorum-border py-1.5 pl-9 pr-3 text-sm"
          />
        </div>

        <select
          aria-label="Filter inbox by status"
          value={statusFilter}
          onChange={(e) => onStatusFilterChange(e.target.value)}
          className="rounded-md border border-quorum-border bg-quorum-surface px-3 py-1.5 text-sm text-quorum-ink"
        >
          <option value="">All Statuses</option>
          <option value="INVESTIGATING">Investigating</option>
          <option value="AWAITING_CUSTOMER">Awaiting Customer</option>
          <option value="AWAITING_APPROVAL">Awaiting Approval</option>
          <option value="ESCALATED">Escalated</option>
          <option value="RESOLVED">Resolved</option>
        </select>
      </div>

      {tickets.length === 0 ? (
        <div className="py-10 text-center text-sm text-quorum-muted">No matching tickets found.</div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-quorum-border uppercase tracking-wide text-quorum-muted">
                <th className="py-2 pr-3 font-semibold">Ticket &amp; Subject</th>
                <th className="py-2 pr-3 font-semibold">Order</th>
                <th className="py-2 pr-3 font-semibold">Intent</th>
                <th className="py-2 pr-3 font-semibold">Priority / SLA</th>
                <th className="py-2 pr-3 font-semibold">Status</th>
                <th className="py-2 text-right font-semibold">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-quorum-border">
              {tickets.map((t) => {
                const st = getStatusPresentation(t.workflow_status || t.status);
                return (
                  <tr key={t.ticket_id} className="hover:bg-quorum-elevated/60">
                    <td className="py-2.5 pr-3">
                      <button
                        type="button"
                        onClick={() => onSelectCase(t.workflow_id || t.ticket_id)}
                        className="text-left text-sm font-semibold text-quorum-navy hover:underline"
                      >
                        {t.subject}
                      </button>
                      <div className="text-[11px] text-quorum-muted tabular-nums">
                        {t.ticket_id} · {t.primary_channel} · {t.customer_id || 'Guest'}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3 tabular-nums">{t.order_id || '—'}</td>
                    <td className="py-2.5 pr-3">{t.primary_intent}</td>
                    <td className="py-2.5 pr-3 tabular-nums">
                      <Badge tone={t.sla_breached ? 'danger' : 'neutral'}>
                        {t.priority} · {t.sla_breached ? 'Breached' : `${t.sla_remaining_minutes}m`}
                      </Badge>
                    </td>
                    <td className="py-2.5 pr-3">
                      <span className={`inline-flex rounded-full border px-2.5 py-0.5 text-xs font-medium ${st.className}`}>
                        {st.label}
                      </span>
                    </td>
                    <td className="py-2.5 text-right text-quorum-muted tabular-nums">{formatDateTime(t.updated_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex items-center justify-between border-t border-quorum-border pt-3 text-xs text-quorum-muted">
        <span className="tabular-nums">
          Showing {tickets.length === 0 ? 0 : pageOffset + 1}–{pageOffset + tickets.length} of {totalTickets}
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={pageOffset === 0}
            onClick={() => onPageChange(Math.max(0, pageOffset - pageSize))}
          >
            <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Prev</span>
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={pageOffset + pageSize >= totalTickets}
            onClick={() => onPageChange(pageOffset + pageSize)}
          >
            <span>Next</span>
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      </div>
    </Card>
  );
}
