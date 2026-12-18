import { CheckCircle2, Mail, Palette, Phone, ShieldCheck, UserCheck } from 'lucide-react';
import type { PortalAccountOut } from '@quorum/contracts';
import { OtpVerificationPanel } from './OtpVerificationPanel';
import { ThemeToggle } from './ui/ThemeToggle';

interface AccountSecurityViewProps {
  account: PortalAccountOut;
  onOtpVerified: () => Promise<void>;
}

export function AccountSecurityView({ account, onOtpVerified }: AccountSecurityViewProps) {
  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <section className="rounded-xl border border-quorum-border bg-quorum-surface p-6 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-quorum-border pb-4">
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-quorum-blueSoft text-quorum-blue">
              <UserCheck className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <h1 className="text-xl font-semibold text-quorum-navy">Account &amp; Identity Verification</h1>
              <p className="text-xs text-quorum-muted">
                Tenant {account.tenant_id} · Customer ID {account.customer_id} · Status {account.account_status}
              </p>
            </div>
          </div>

          <span className="inline-flex items-center gap-1.5 rounded-full border border-quorum-goldBorder bg-quorum-goldSoft px-3 py-1 text-xs font-semibold text-quorum-navy">
            <ShieldCheck className="h-3.5 w-3.5 text-quorum-gold" aria-hidden="true" />
            {account.tier.toUpperCase()} Tier
          </span>
        </div>

        <dl className="mt-5 grid gap-4 sm:grid-cols-2">
          <div className="rounded-lg border border-quorum-border bg-quorum-canvas p-4">
            <dt className="flex items-center gap-1.5 text-xs font-semibold text-quorum-muted">
              <Mail className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Primary Email</span>
            </dt>
            <dd className="mt-1 flex items-center justify-between gap-2">
              <span className="text-sm font-semibold text-quorum-navy tabular-nums">
                {account.email_masked}
              </span>
              {account.email_verified && (
                <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700 dark:text-emerald-300">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Verified
                </span>
              )}
            </dd>
          </div>

          <div className="rounded-lg border border-quorum-border bg-quorum-canvas p-4">
            <dt className="flex items-center gap-1.5 text-xs font-semibold text-quorum-muted">
              <Phone className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Primary Phone</span>
            </dt>
            <dd className="mt-1 flex items-center justify-between gap-2">
              <span className="text-sm font-semibold text-quorum-navy tabular-nums">
                {account.phone_masked}
              </span>
              {account.phone_verified && (
                <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700 dark:text-emerald-300">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Verified
                </span>
              )}
            </dd>
          </div>
        </dl>
      </section>

      <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-quorum-border bg-quorum-surface p-6 shadow-card">
        <div className="flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-quorum-elevated text-quorum-navy">
            <Palette className="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-sm font-semibold text-quorum-navy">Appearance &amp; Theme Preference</h2>
            <p className="text-xs text-quorum-muted">
              Switch between Light and Dark mode across all routes. Saved automatically to your browser profile.
            </p>
          </div>
        </div>
        <ThemeToggle />
      </section>

      <OtpVerificationPanel account={account} onVerified={() => void onOtpVerified()} />
    </div>
  );
}
