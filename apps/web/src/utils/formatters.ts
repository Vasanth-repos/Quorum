export function formatCurrencyMinor(amountMinor: number, currency = 'INR'): string {
  const major = amountMinor / 100;
  try {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: currency.toUpperCase(),
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(major);
  } catch {
    return `${currency.toUpperCase()} ${major.toFixed(2)}`;
  }
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function getStatusPresentation(status: string): { label: string; className: string } {
  switch (status) {
    case 'COMPLETED':
    case 'VERIFIED_RESOLUTION':
    case 'VERIFIED_SUCCESS':
      return {
        label: 'Verified & Resolved',
        className:
          'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200',
      };
    case 'AWAITING_CUSTOMER':
      return {
        label: 'Clarification Needed',
        className:
          'border-amber-300/80 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200',
      };
    case 'AWAITING_APPROVAL':
    case 'PARTIALLY_APPROVED':
      return {
        label: 'Approval Pending',
        className:
          'border-amber-300/80 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200',
      };
    case 'PENDING_EXTERNAL_ACTION':
    case 'VERIFIED_PARTIAL_COMPLETION':
      return {
        label: 'Pending External Action',
        className:
          'border-blue-200 bg-blue-50 text-blue-800 dark:border-zinc-700 dark:bg-zinc-800/80 dark:text-zinc-200',
      };
    case 'ESCALATED':
      return {
        label: 'Escalated to Specialist',
        className:
          'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-500/35 dark:bg-rose-950/60 dark:text-rose-200',
      };
    case 'DEGRADED_MODEL_UNAVAILABLE':
      return {
        label: 'Service Degraded',
        className:
          'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200',
      };
    case 'CANCELLED':
    case 'REJECTED':
      return {
        label: 'Closed / Declined',
        className:
          'border-quorum-border bg-quorum-elevated text-quorum-muted',
      };
    default:
      return {
        label: status.replace(/_/g, ' '),
        className:
          'border-quorum-border bg-quorum-elevated text-quorum-muted',
      };
  }
}
