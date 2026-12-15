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
        className: 'border-emerald-200 bg-emerald-50 text-emerald-800',
      };
    case 'AWAITING_CUSTOMER':
      return {
        label: 'Clarification Needed',
        className: 'border-quorum-goldBorder bg-quorum-goldSoft text-amber-900',
      };
    case 'AWAITING_APPROVAL':
    case 'PARTIALLY_APPROVED':
      return {
        label: 'Approval Pending',
        className: 'border-quorum-navy/25 bg-quorum-navySoft text-quorum-navy',
      };
    case 'PENDING_EXTERNAL_ACTION':
    case 'VERIFIED_PARTIAL_COMPLETION':
      return {
        label: 'Pending External Action',
        className: 'border-sky-200 bg-sky-50 text-sky-900',
      };
    case 'ESCALATED':
      return {
        label: 'Escalated to Specialist',
        className: 'border-rose-200 bg-rose-50 text-rose-800',
      };
    case 'DEGRADED_MODEL_UNAVAILABLE':
      return {
        label: 'Service Degraded',
        className: 'border-amber-300 bg-amber-50 text-amber-900',
      };
    case 'CANCELLED':
    case 'REJECTED':
      return {
        label: 'Closed / Declined',
        className: 'border-slate-200 bg-slate-100 text-slate-700',
      };
    default:
      return {
        label: status.replace(/_/g, ' '),
        className: 'border-slate-200 bg-slate-50 text-slate-700',
      };
  }
}
