import { useState, type FormEvent } from 'react';
import { AlertCircle, ArrowRight, CheckCircle2, Lock, ShieldCheck } from 'lucide-react';

interface LoginViewProps {
  onLogin: (username: string, password: string, tenantId: string) => Promise<void>;
  loading: boolean;
  error: string | null;
}

const DEV_TEST_FIXTURES = [
  {
    label: 'Customer — Priya Nair (#8841 Damaged Laptop)',
    email: 'priya.nair@example.invalid',
    tenantId: 'sandbox-default',
  },
  {
    label: 'Supervisor — T2 Approval & Escalation Review',
    email: 'supervisor1@quorum.local',
    tenantId: 'sandbox-default',
  },
  {
    label: 'Finance Approver 1 — Refund Drafts & Dual Sign-off',
    email: 'finance1@quorum.local',
    tenantId: 'sandbox-default',
  },
  {
    label: 'Finance Approver 2 — Second Distinct Refund Approver',
    email: 'finance2@quorum.local',
    tenantId: 'sandbox-default',
  },
  {
    label: 'Support Agent — Inbox, Graph & T1 Execution',
    email: 'agent1@quorum.local',
    tenantId: 'sandbox-default',
  },
  {
    label: 'Tenant Admin — Full Governance & Staging Chaos',
    email: 'admin1@quorum.local',
    tenantId: 'sandbox-default',
  },
  {
    label: 'Read-Only Auditor — Ledger & Compliance View',
    email: 'auditor1@quorum.local',
    tenantId: 'sandbox-default',
  },
];

export function LoginView({ onLogin, loading, error }: LoginViewProps) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [tenantId, setTenantId] = useState('sandbox-default');
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setValidationError(null);
    if (!username.trim() || !password) {
      setValidationError('Please enter your account email address and password.');
      return;
    }
    await onLogin(username.trim(), password, tenantId.trim() || 'sandbox-default');
  };

  return (
    <div className="min-h-screen bg-quorum-canvas px-4 py-10 sm:px-6 lg:px-8">
      <div className="mx-auto grid max-w-5xl gap-8 lg:grid-cols-12 lg:items-center">
        <section className="space-y-6 lg:col-span-6">
          <div className="inline-flex items-center gap-2 rounded-full border border-quorum-goldBorder bg-quorum-goldSoft px-3 py-1 text-xs font-semibold text-quorum-navy">
            <ShieldCheck className="h-3.5 w-3.5 text-quorum-gold" aria-hidden="true" />
            <span>Quorum Customer Support</span>
          </div>

          <div className="space-y-3">
            <h1 className="text-3xl font-semibold tracking-tight text-quorum-navy sm:text-4xl">
              Transparent support resolution backed by verified records.
            </h1>
            <p className="text-base leading-relaxed text-quorum-muted">
              Track orders, submit replacement or refund requests, respond to clarification prompts,
              verify your identity via one-time passcode, and receive tamper-evident resolution receipts.
            </p>
          </div>

          <ul className="space-y-3 border-t border-quorum-border pt-5 text-sm text-quorum-ink">
            <li className="flex items-start gap-2.5">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-quorum-gold" aria-hidden="true" />
              <span>Real-time updates via authenticated WebSocket with automatic state reconciliation.</span>
            </li>
            <li className="flex items-start gap-2.5">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-quorum-gold" aria-hidden="true" />
              <span>Customer-isolated order, attachment, and proof receipt access—no shared PII.</span>
            </li>
            <li className="flex items-start gap-2.5">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-quorum-gold" aria-hidden="true" />
              <span>Every replacement, refund draft, and shipment update is independently verified before closure.</span>
            </li>
          </ul>
        </section>

        <section className="rounded-xl border border-quorum-border bg-white p-6 shadow-sm sm:p-8 lg:col-span-6">
          <div className="mb-6 flex items-center gap-3 border-b border-quorum-border pb-4">
            <span className="flex h-10 w-10 items-center justify-center rounded-md border border-quorum-gold/60 bg-quorum-navy text-base font-bold text-white">
              Q
            </span>
            <div>
              <h2 className="text-lg font-semibold text-quorum-navy">Sign in to your account</h2>
              <p className="text-xs text-quorum-muted">Authenticated via Quorum OIDC session gateway</p>
            </div>
          </div>

          {(validationError || error) && (
            <div
              role="alert"
              className="mb-5 flex items-start gap-2.5 rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{validationError || error}</span>
            </div>
          )}

          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
            <div>
              <label htmlFor="portal-email" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Email address
              </label>
              <input
                id="portal-email"
                name="username"
                type="email"
                autoComplete="username"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="name@company.example"
                className="w-full rounded-md border border-quorum-border bg-white px-3.5 py-2 text-sm text-quorum-ink placeholder:text-slate-400 focus:border-quorum-navy focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="portal-password" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Password
              </label>
              <input
                id="portal-password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password"
                className="w-full rounded-md border border-quorum-border bg-white px-3.5 py-2 text-sm text-quorum-ink placeholder:text-slate-400 focus:border-quorum-navy focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="portal-tenant" className="mb-1 block text-xs font-semibold uppercase tracking-wide text-quorum-muted">
                Workspace Tenant
              </label>
              <input
                id="portal-tenant"
                name="tenant_id"
                type="text"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                className="w-full rounded-md border border-quorum-border bg-slate-50 px-3.5 py-2 text-sm text-quorum-ink focus:border-quorum-navy focus:bg-white focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-quorum-navy px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-quorum-navyHover disabled:opacity-60"
            >
              <Lock className="h-4 w-4" aria-hidden="true" />
              <span>{loading ? 'Signing in...' : 'Sign in'}</span>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </button>
          </form>

          {import.meta.env.DEV && (
            <div className="mt-6 rounded-md border border-quorum-border bg-quorum-canvas p-3.5">
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-quorum-muted">
                Development Sandbox Test Fixtures
              </p>
              <div className="space-y-1.5">
                {DEV_TEST_FIXTURES.map((fixture) => (
                  <button
                    key={fixture.email}
                    type="button"
                    onClick={() => {
                      setUsername(fixture.email);
                      setPassword('QuorumDev!2026');
                      setTenantId(fixture.tenantId);
                    }}
                    className="flex w-full items-center justify-between rounded border border-quorum-border bg-white px-2.5 py-1.5 text-left text-xs text-quorum-navy hover:border-quorum-gold"
                  >
                    <span className="font-medium">{fixture.label}</span>
                    <span className="text-[11px] text-quorum-muted">Fill fixture</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
