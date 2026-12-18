import { forwardRef, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  Shield,
  User,
} from 'lucide-react';
import type { DemoOptionsOut, DemoRoleKey, TenantOptionOut } from '@quorum/contracts';
import { authApi, getStoredTenantId, setStoredTenantId } from '../api/client';
import { AuthLayout } from './AuthLayout';

export type AuthTab = 'login' | 'register';

interface LoginViewProps {
  initialTab?: AuthTab;
  onTabChange?: (tab: AuthTab) => void;
  onLogin: (username: string, password: string, tenantId: string) => Promise<void>;
  onRegister: (body: {
    full_name: string;
    email: string;
    password: string;
    tenant_id: string;
  }) => Promise<void>;
  onDemoLogin: (role: DemoRoleKey, tenantId: string) => Promise<void>;
  loading: boolean;
  error: string | null;
  onClearError?: () => void;
}

const STATIC_TENANTS: TenantOptionOut[] = [
  { tenant_id: 'sandbox-default', name: 'Quorum Sandbox Primary' },
  { tenant_id: 'tenant-beta', name: 'Quorum Sandbox Beta' },
];

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

interface PasswordInputProps {
  id: string;
  name: string;
  label: string;
  value: string;
  onChange: (val: string) => void;
  autoComplete: 'current-password' | 'new-password';
  placeholder: string;
  error?: string | null;
  labelRight?: React.ReactNode;
}

const PasswordInput = forwardRef<HTMLInputElement, PasswordInputProps>(function PasswordInput(
  { id, name, label, value, onChange, autoComplete, placeholder, error, labelRight },
  ref
) {
  const [visible, setVisible] = useState(false);

  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <label htmlFor={id} className="block text-xs font-semibold text-[#14202E]">
          {label}
        </label>
        {labelRight}
      </div>
      <div className="relative">
        <input
          ref={ref}
          id={id}
          name={name}
          type={visible ? 'text' : 'password'}
          autoComplete={autoComplete}
          required
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${id}-error` : undefined}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          className={`h-12 w-full rounded-[10px] border bg-white pl-3.5 pr-12 text-sm text-[#14202E] placeholder:text-[#4A5568]/65 focus:outline-none focus:ring-2 focus:ring-[#14202E] ${
            error ? 'border-rose-600' : 'border-[#C5CCD8] focus:border-[#14202E]'
          }`}
        />
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          aria-pressed={visible}
          aria-label={visible ? 'Hide passphrase' : 'Reveal passphrase'}
          className="absolute right-0.5 top-0.5 flex h-11 w-11 items-center justify-center rounded-[9px] text-[#4A5568] transition-colors hover:text-[#14202E] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E]"
        >
          {visible ? <EyeOff className="h-4 w-4" aria-hidden="true" /> : <Eye className="h-4 w-4" aria-hidden="true" />}
        </button>
      </div>
      {error && (
        <p id={`${id}-error`} role="alert" aria-live="polite" className="mt-1.5 text-xs font-medium text-rose-700">
          {error}
        </p>
      )}
    </div>
  );
});

export function LoginView({
  initialTab = 'login',
  onTabChange,
  onLogin,
  onRegister,
  onDemoLogin,
  loading,
  error,
  onClearError,
}: LoginViewProps) {
  const [activeTab, setActiveTab] = useState<AuthTab>(initialTab);
  const [forgotMode, setForgotMode] = useState(false);

  // Sign in state
  const [loginEmail, setLoginEmail] = useState('');
  const [loginPassword, setLoginPassword] = useState('');
  const [tenantId, setTenantId] = useState(() => getStoredTenantId());
  const [tenants, setTenants] = useState<TenantOptionOut[]>(STATIC_TENANTS);
  const [loginFieldErrors, setLoginFieldErrors] = useState<{ email?: string; password?: string }>({});

  // Register state
  const [fullName, setFullName] = useState('');
  const [regEmail, setRegEmail] = useState('');
  const [regPassword, setRegPassword] = useState('');
  const [regConfirm, setRegConfirm] = useState('');
  const [regFieldErrors, setRegFieldErrors] = useState<{
    fullName?: string;
    email?: string;
    password?: string;
    confirmPassword?: string;
  }>({});

  // Forgot password state
  const [forgotEmail, setForgotEmail] = useState('');
  const [forgotError, setForgotError] = useState<string | null>(null);
  const [forgotLoading, setForgotLoading] = useState(false);
  const [forgotResult, setForgotResult] = useState<string | null>(null);

  // Try Demo state
  const [demoOptions, setDemoOptions] = useState<DemoOptionsOut | null>(null);
  const [demoBusyRole, setDemoBusyRole] = useState<DemoRoleKey | null>(null);

  // Refs for focusing the first invalid input
  const loginEmailRef = useRef<HTMLInputElement>(null);
  const loginPasswordRef = useRef<HTMLInputElement>(null);
  const regNameRef = useRef<HTMLInputElement>(null);
  const regEmailRef = useRef<HTMLInputElement>(null);
  const regPasswordRef = useRef<HTMLInputElement>(null);
  const regConfirmRef = useRef<HTMLInputElement>(null);
  const forgotEmailRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    let cancelled = false;
    authApi
      .getDemoOptions()
      .then((res) => {
        if (!cancelled) setDemoOptions(res);
      })
      .catch(() => {
        if (!cancelled) setDemoOptions(null);
      });
    authApi
      .listTenants()
      .then((rows) => {
        if (!cancelled && Array.isArray(rows) && rows.length > 0) {
          setTenants(rows);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const switchTab = (next: AuthTab) => {
    setActiveTab(next);
    setForgotMode(false);
    setForgotResult(null);
    setForgotError(null);
    setLoginFieldErrors({});
    setRegFieldErrors({});
    onClearError?.();
    try {
      window.sessionStorage.setItem('quorum_auth_tab', next);
    } catch {
      // Ignore storage errors
    }
    onTabChange?.(next);
  };

  const handleTenantChange = (nextTenant: string) => {
    setTenantId(nextTenant);
    setStoredTenantId(nextTenant);
  };

  const handleLoginSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (loading) return;
    onClearError?.();

    const errs: { email?: string; password?: string } = {};
    const cleanedEmail = loginEmail.trim().toLowerCase();
    if (!cleanedEmail) {
      errs.email = 'Email address is required.';
    } else if (!EMAIL_RE.test(cleanedEmail)) {
      errs.email = 'Please enter a valid email address.';
    }
    if (!loginPassword) {
      errs.password = 'Password is required.';
    }

    setLoginFieldErrors(errs);
    if (errs.email) {
      loginEmailRef.current?.focus();
      return;
    }
    if (errs.password) {
      loginPasswordRef.current?.focus();
      return;
    }

    const chosenTenant = tenantId.trim() || 'sandbox-default';
    setStoredTenantId(chosenTenant);
    await onLogin(cleanedEmail, loginPassword, chosenTenant);
  };

  const handleRegisterSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (loading) return;
    onClearError?.();

    const errs: {
      fullName?: string;
      email?: string;
      password?: string;
      confirmPassword?: string;
    } = {};

    const cleanedName = fullName.trim().replace(/\s+/g, ' ');
    const cleanedEmail = regEmail.trim().toLowerCase();

    if (!cleanedName) {
      errs.fullName = 'Full name is required.';
    } else if (cleanedName.length < 2) {
      errs.fullName = 'Full name must be at least 2 characters.';
    }

    if (!cleanedEmail) {
      errs.email = 'Email address is required.';
    } else if (!EMAIL_RE.test(cleanedEmail)) {
      errs.email = 'Please enter a valid email address.';
    }

    if (!regPassword) {
      errs.password = 'Password is required.';
    } else if (regPassword.length < 8) {
      errs.password = 'Password must be at least 8 characters.';
    } else if (
      !/[A-Z]/.test(regPassword) ||
      !/[a-z]/.test(regPassword) ||
      !/[0-9]/.test(regPassword) ||
      !/[^A-Za-z0-9\s]/.test(regPassword)
    ) {
      errs.password = 'Use uppercase, lowercase, number, and special character.';
    }

    if (!regConfirm) {
      errs.confirmPassword = 'Please confirm your password.';
    } else if (regPassword !== regConfirm) {
      errs.confirmPassword = 'Passwords do not match.';
    }

    setRegFieldErrors(errs);
    if (errs.fullName) {
      regNameRef.current?.focus();
      return;
    }
    if (errs.email) {
      regEmailRef.current?.focus();
      return;
    }
    if (errs.password) {
      regPasswordRef.current?.focus();
      return;
    }
    if (errs.confirmPassword) {
      regConfirmRef.current?.focus();
      return;
    }

    const chosenTenant = tenantId.trim() || 'sandbox-default';
    setStoredTenantId(chosenTenant);
    await onRegister({
      full_name: cleanedName,
      email: cleanedEmail,
      password: regPassword,
      tenant_id: chosenTenant,
    });
  };

  const handleForgotSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (forgotLoading) return;
    setForgotError(null);
    const cleanedEmail = forgotEmail.trim().toLowerCase();
    if (!cleanedEmail || !EMAIL_RE.test(cleanedEmail)) {
      setForgotError('Please enter a valid email address.');
      forgotEmailRef.current?.focus();
      return;
    }
    setForgotLoading(true);
    try {
      const res = await authApi.forgotPassword(cleanedEmail, tenantId || 'sandbox-default');
      setForgotResult(res.message);
    } catch {
      // Keep neutral message consistent if reset request completes/falls back
      setForgotError('Unable to reach the reset service. Please try again.');
    } finally {
      setForgotLoading(false);
    }
  };

  const handleTryDemo = async (role: DemoRoleKey, roleTenant: string) => {
    if (loading) return;
    onClearError?.();
    setDemoBusyRole(role);
    try {
      const chosenTenant = tenantId.trim() || roleTenant || 'sandbox-default';
      setStoredTenantId(chosenTenant);
      await onDemoLogin(role, chosenTenant);
    } finally {
      setDemoBusyRole(null);
    }
  };

  const demoRoles = (demoOptions?.roles || []).filter(
    (r) => r.role === 'customer' || r.role === 'supervisor'
  );

  return (
    <AuthLayout>
      {/* Card 1: Main Authentication Card */}
      <div className="rounded-2xl border border-[#C5CCD8] bg-white p-6 shadow-soft sm:p-7">
        {/* Segmented tabs */}
        <div
          role="tablist"
          aria-label="Authentication mode"
          className="mb-5 grid grid-cols-2 gap-1 rounded-[10px] border border-[#C5CCD8] bg-[#F2F4F8] p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={!forgotMode && activeTab === 'login'}
            onClick={() => switchTab('login')}
            className={`min-h-[44px] rounded-[8px] px-3 text-xs font-bold transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E] ${
              !forgotMode && activeTab === 'login'
                ? 'bg-white text-[#14202E] shadow-sm'
                : 'text-[#4A5568] hover:text-[#14202E]'
            }`}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={!forgotMode && activeTab === 'register'}
            onClick={() => switchTab('register')}
            className={`min-h-[44px] rounded-[8px] px-3 text-xs font-bold transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E] ${
              !forgotMode && activeTab === 'register'
                ? 'bg-white text-[#14202E] shadow-sm'
                : 'text-[#4A5568] hover:text-[#14202E]'
            }`}
          >
            Create account
          </button>
        </div>

        {forgotMode ? (
          <div>
            <div className="mb-5">
              <h1 className="text-lg font-bold tracking-tight text-[#14202E]">
                Reset your password
              </h1>
              <p className="mt-1 text-xs leading-relaxed text-[#4A5568]">
                Enter the email associated with your Quorum account to request a reset link.
              </p>
            </div>

            {forgotResult ? (
              <div
                role="status"
                aria-live="polite"
                className="mb-5 flex items-start gap-2.5 rounded-[10px] border border-emerald-200 bg-emerald-50 px-3.5 py-3 text-xs font-medium text-emerald-900"
              >
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-700" aria-hidden="true" />
                <span>{forgotResult}</span>
              </div>
            ) : (
              <form noValidate onSubmit={(e) => void handleForgotSubmit(e)} className="space-y-4">
                <div>
                  <label htmlFor="forgot-email" className="mb-1.5 block text-xs font-semibold text-[#14202E]">
                    Email address
                  </label>
                  <input
                    ref={forgotEmailRef}
                    id="forgot-email"
                    name="email"
                    type="email"
                    autoComplete="email"
                    required
                    aria-invalid={Boolean(forgotError)}
                    aria-describedby={forgotError ? 'forgot-email-error' : undefined}
                    value={forgotEmail}
                    onChange={(e) => setForgotEmail(e.target.value)}
                    placeholder="name@company.com"
                    className={`h-12 w-full rounded-[10px] border bg-white px-3.5 text-sm text-[#14202E] placeholder:text-[#4A5568]/65 focus:outline-none focus:ring-2 focus:ring-[#14202E] ${
                      forgotError ? 'border-rose-600' : 'border-[#C5CCD8] focus:border-[#14202E]'
                    }`}
                  />
                  {forgotError && (
                    <p id="forgot-email-error" role="alert" aria-live="polite" className="mt-1.5 text-xs font-medium text-rose-700">
                      {forgotError}
                    </p>
                  )}
                </div>

                <button
                  type="submit"
                  disabled={forgotLoading}
                  className="inline-flex h-12 w-full items-center justify-center gap-2 rounded-[10px] bg-[#14202E] px-4 text-sm font-bold text-white transition-opacity hover:opacity-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-65"
                  style={{ boxShadow: 'inset 0 -3px 0 0 #E3B94E' }}
                >
                  {forgotLoading && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                  <span>{forgotLoading ? 'Sending link...' : 'Send reset link'}</span>
                </button>
              </form>
            )}

            <div className="mt-5 border-t border-[#C5CCD8]/70 pt-3">
              <button
                type="button"
                onClick={() => {
                  setForgotMode(false);
                  setForgotResult(null);
                  setForgotError(null);
                }}
                className="inline-flex min-h-[44px] items-center gap-1.5 text-xs font-semibold text-[#14202E] hover:underline"
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Back to sign in</span>
              </button>
            </div>
          </div>
        ) : activeTab === 'login' ? (
          <div>
            <div className="mb-5">
              <h1 className="text-lg font-bold tracking-tight text-[#14202E]">
                Sign in to your account
              </h1>
              <p className="mt-1 text-xs text-[#4A5568]">
                Quorum Customer Support &amp; Enterprise Operations
              </p>
            </div>

            <form noValidate onSubmit={(e) => void handleLoginSubmit(e)} className="space-y-4">
              <div>
                <label htmlFor="portal-email" className="mb-1.5 block text-xs font-semibold text-[#14202E]">
                  Email address
                </label>
                <input
                  ref={loginEmailRef}
                  id="portal-email"
                  name="username"
                  type="email"
                  autoComplete="email"
                  required
                  aria-invalid={Boolean(loginFieldErrors.email)}
                  aria-describedby={loginFieldErrors.email ? 'portal-email-error' : undefined}
                  value={loginEmail}
                  onChange={(e) => setLoginEmail(e.target.value)}
                  placeholder="name@company.com"
                  className={`h-12 w-full rounded-[10px] border bg-white px-3.5 text-sm text-[#14202E] placeholder:text-[#4A5568]/65 focus:outline-none focus:ring-2 focus:ring-[#14202E] ${
                    loginFieldErrors.email ? 'border-rose-600' : 'border-[#C5CCD8] focus:border-[#14202E]'
                  }`}
                />
                {loginFieldErrors.email && (
                  <p id="portal-email-error" role="alert" aria-live="polite" className="mt-1.5 text-xs font-medium text-rose-700">
                    {loginFieldErrors.email}
                  </p>
                )}
              </div>

              <PasswordInput
                ref={loginPasswordRef}
                id="portal-password"
                name="password"
                label="Password"
                value={loginPassword}
                onChange={setLoginPassword}
                autoComplete="current-password"
                placeholder="Enter your password"
                error={loginFieldErrors.password}
                labelRight={
                  <button
                    type="button"
                    onClick={() => {
                      setForgotEmail(loginEmail);
                      setForgotError(null);
                      setForgotResult(null);
                      setForgotMode(true);
                    }}
                    className="inline-flex min-h-[28px] items-center text-xs font-semibold text-[#14202E] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E]"
                  >
                    Forgot password?
                  </button>
                }
              />

              <div>
                <label htmlFor="portal-tenant" className="mb-1.5 block text-xs font-semibold text-[#14202E]">
                  Workspace tenant
                </label>
                <select
                  id="portal-tenant"
                  name="tenant_id"
                  value={tenantId}
                  onChange={(e) => handleTenantChange(e.target.value)}
                  className="h-12 w-full rounded-[10px] border border-[#C5CCD8] bg-white px-3.5 text-sm text-[#14202E] focus:border-[#14202E] focus:outline-none focus:ring-2 focus:ring-[#14202E]"
                >
                  {tenants.map((t) => (
                    <option key={t.tenant_id} value={t.tenant_id}>
                      {t.name} ({t.tenant_id})
                    </option>
                  ))}
                </select>
              </div>

              {error && (
                <div
                  role="alert"
                  aria-live="assertive"
                  className="flex items-start gap-2 rounded-[10px] border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={loading}
                className="inline-flex h-12 w-full items-center justify-center gap-2 rounded-[10px] bg-[#14202E] px-4 text-sm font-bold text-white transition-opacity hover:opacity-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-65"
                style={{ boxShadow: 'inset 0 -3px 0 0 #E3B94E' }}
              >
                {loading && !demoBusyRole && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                <span>{loading && !demoBusyRole ? 'Signing in...' : 'Sign in'}</span>
              </button>
            </form>

            <div className="mt-4 flex items-center justify-between border-t border-[#C5CCD8]/70 pt-3 text-xs">
              <span className="text-[#4A5568]">New customer to Quorum?</span>
              <button
                type="button"
                onClick={() => switchTab('register')}
                className="inline-flex min-h-[44px] items-center font-bold text-[#14202E] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E]"
              >
                Create Account
              </button>
            </div>
          </div>
        ) : (
          <div>
            <div className="mb-5">
              <h1 className="text-lg font-bold tracking-tight text-[#14202E]">
                Create your customer account
              </h1>
              <p className="mt-1 text-xs text-[#4A5568]">
                Self-service support, order tracking, and verified proof receipts.
              </p>
            </div>

            <form noValidate onSubmit={(e) => void handleRegisterSubmit(e)} className="space-y-4">
              <div>
                <label htmlFor="register-full-name" className="mb-1.5 block text-xs font-semibold text-[#14202E]">
                  Full Name
                </label>
                <input
                  ref={regNameRef}
                  id="register-full-name"
                  name="full_name"
                  type="text"
                  autoComplete="name"
                  required
                  aria-invalid={Boolean(regFieldErrors.fullName)}
                  aria-describedby={regFieldErrors.fullName ? 'register-full-name-error' : undefined}
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Alex Rivera"
                  className={`h-12 w-full rounded-[10px] border bg-white px-3.5 text-sm text-[#14202E] placeholder:text-[#4A5568]/65 focus:outline-none focus:ring-2 focus:ring-[#14202E] ${
                    regFieldErrors.fullName ? 'border-rose-600' : 'border-[#C5CCD8] focus:border-[#14202E]'
                  }`}
                />
                {regFieldErrors.fullName && (
                  <p id="register-full-name-error" role="alert" aria-live="polite" className="mt-1.5 text-xs font-medium text-rose-700">
                    {regFieldErrors.fullName}
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="register-email" className="mb-1.5 block text-xs font-semibold text-[#14202E]">
                  Email
                </label>
                <input
                  ref={regEmailRef}
                  id="register-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  aria-invalid={Boolean(regFieldErrors.email)}
                  aria-describedby={regFieldErrors.email ? 'register-email-error' : undefined}
                  value={regEmail}
                  onChange={(e) => setRegEmail(e.target.value)}
                  placeholder="name@company.com"
                  className={`h-12 w-full rounded-[10px] border bg-white px-3.5 text-sm text-[#14202E] placeholder:text-[#4A5568]/65 focus:outline-none focus:ring-2 focus:ring-[#14202E] ${
                    regFieldErrors.email ? 'border-rose-600' : 'border-[#C5CCD8] focus:border-[#14202E]'
                  }`}
                />
                {regFieldErrors.email && (
                  <p id="register-email-error" role="alert" aria-live="polite" className="mt-1.5 text-xs font-medium text-rose-700">
                    {regFieldErrors.email}
                  </p>
                )}
              </div>

              <PasswordInput
                ref={regPasswordRef}
                id="register-password"
                name="password"
                label="Password"
                value={regPassword}
                onChange={setRegPassword}
                autoComplete="new-password"
                placeholder="Minimum 8 characters"
                error={regFieldErrors.password}
              />

              <PasswordInput
                ref={regConfirmRef}
                id="register-confirm-password"
                name="confirm_password"
                label="Confirm Password"
                value={regConfirm}
                onChange={setRegConfirm}
                autoComplete="new-password"
                placeholder="Re-enter your password"
                error={regFieldErrors.confirmPassword}
              />

              {error && (
                <div
                  role="alert"
                  aria-live="assertive"
                  className="flex items-start gap-2 rounded-[10px] border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={loading}
                className="inline-flex h-12 w-full items-center justify-center gap-2 rounded-[10px] bg-[#14202E] px-4 text-sm font-bold text-white transition-opacity hover:opacity-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-65"
                style={{ boxShadow: 'inset 0 -3px 0 0 #E3B94E' }}
              >
                {loading && !demoBusyRole && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                <span>{loading && !demoBusyRole ? 'Creating account...' : 'Create account'}</span>
              </button>
            </form>

            <div className="mt-4 flex items-center justify-between border-t border-[#C5CCD8]/70 pt-3 text-xs">
              <span className="text-[#4A5568]">Already have an account?</span>
              <button
                type="button"
                onClick={() => switchTab('login')}
                className="inline-flex min-h-[44px] items-center font-bold text-[#14202E] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E]"
              >
                Sign in
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Card 2: Try Demo Card (only shown when dev demo-options enabled; strictly Customer & Supervisor) */}
      {demoOptions?.enabled && demoRoles.length > 0 && (
        <section
          aria-label="Try Demo"
          data-testid="try-demo-panel"
          className="rounded-2xl border border-[#C5CCD8] bg-white p-5 shadow-card"
        >
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="text-xs font-extrabold tracking-wider text-[#14202E]">TRY DEMO</span>
            <span
              className="rounded-full px-2.5 py-0.5 text-[10px] font-bold tracking-wide text-[#14202E]"
              style={{ backgroundColor: '#E3B94E' }}
            >
              DEV SANDBOX
            </span>
          </div>
          <p className="mb-3.5 text-xs text-[#4A5568]">
            Instant JWT session using pre-seeded sandbox roles.
          </p>

          <div className="grid grid-cols-2 gap-3">
            {demoRoles.map((opt) => {
              const Icon = opt.role === 'supervisor' ? Shield : User;
              const isBusy = loading && demoBusyRole === opt.role;
              return (
                <button
                  key={opt.role}
                  type="button"
                  data-testid={`try-demo-${opt.role}`}
                  disabled={loading}
                  onClick={() => void handleTryDemo(opt.role, opt.tenant_id)}
                  className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-[10px] border border-[#C5CCD8] bg-[#F2F4F8] px-3 py-2 text-xs font-bold text-[#14202E] transition-colors hover:border-[#14202E] hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14202E] disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {isBusy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Icon className="h-3.5 w-3.5 text-[#14202E]" aria-hidden="true" />
                  )}
                  <span>{isBusy ? 'Opening...' : opt.label}</span>
                </button>
              );
            })}
          </div>
        </section>
      )}
    </AuthLayout>
  );
}
