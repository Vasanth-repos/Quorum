import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { AlertCircle, RefreshCw, WifiOff } from 'lucide-react';
import type {
  DemoRoleKey,
  PortalAccountOut,
  PortalCaseCreateRequest,
  PortalCaseDetail,
  PortalCaseSummary,
  PortalOrderOut,
  PortalWebSocketEvent,
  SessionPrincipalOut,
} from '@quorum/contracts';
import {
  ApiClientError,
  authApi,
  getStoredAccessToken,
  portalApi,
  setStoredSession,
} from './api/client';
import { AccountSecurityView } from './components/AccountSecurityView';
import { CaseDetailView } from './components/CaseDetailView';
import { CustomerHomeView } from './components/CustomerHomeView';
import { LoginView, type AuthTab } from './components/LoginView';
import { NewRequestView } from './components/NewRequestView';
import { OrdersView } from './components/OrdersView';
import { PortalHeader, type PortalTab } from './components/PortalHeader';
import { TicketHistoryView } from './components/TicketHistoryView';
import { CommandCentreShell } from './components/ops/CommandCentreShell';
import { usePortalSocket } from './hooks/usePortalSocket';

const STAFF_ROLES = new Set([
  'support_agent',
  'supervisor',
  'finance_approver',
  'tenant_admin',
  'auditor',
]);

function getRoleHomePath(role: string): string {
  if (role === 'customer') return '/portal';
  if (role === 'supervisor') return '/supervisor';
  if (role === 'tenant_admin') return '/command-centre';
  return '/command-centre';
}

function isSafeInternalPath(path: string | null): path is string {
  return Boolean(path && path.startsWith('/') && !path.startsWith('//'));
}

function isPathAllowedForRole(pathname: string, role: string): boolean {
  if (role === 'customer') {
    return pathname === '/portal';
  }
  if (role === 'supervisor') {
    return pathname === '/supervisor' || pathname === '/command-centre';
  }
  if (STAFF_ROLES.has(role)) {
    return pathname === '/command-centre' || pathname === '/supervisor';
  }
  return false;
}

function resolveInitialAuthTab(pathname: string, search: string): AuthTab {
  const params = new URLSearchParams(search);
  if (pathname === '/register' || params.get('mode') === 'signup') {
    return 'register';
  }
  if (pathname === '/login') {
    return 'login';
  }
  try {
    const saved = window.sessionStorage.getItem('quorum_auth_tab');
    if (saved === 'register' || saved === 'login') return saved;
  } catch {
    // Ignore storage unavailability
  }
  return 'login';
}

function resolvePostAuthPath(role: string, currentPath: string, currentSearch: string): string {
  const params = new URLSearchParams(currentSearch);
  const nextParam = params.get('next');
  if (isSafeInternalPath(nextParam) && isPathAllowedForRole(nextParam, role)) {
    return nextParam;
  }
  if (isPathAllowedForRole(currentPath, role)) {
    return currentPath;
  }
  return getRoleHomePath(role);
}

function ProtectedRoute({
  allowedRoles,
  principal,
  onDeniedRedirect,
  children,
}: {
  allowedRoles: readonly string[];
  principal: SessionPrincipalOut;
  onDeniedRedirect: (targetPath: string) => void;
  children: ReactNode;
}) {
  const allowed = allowedRoles.includes(principal.role);

  useEffect(() => {
    if (!allowed) {
      onDeniedRedirect(getRoleHomePath(principal.role));
    }
  }, [allowed, onDeniedRedirect, principal.role]);

  if (!allowed) {
    return null;
  }
  return <>{children}</>;
}

function CustomerPortalShell({
  token,
  onSessionExpired,
  onLogout,
}: {
  token: string;
  onSessionExpired: () => void;
  onLogout: () => Promise<void>;
}) {
  const [account, setAccount] = useState<PortalAccountOut | null>(null);
  const [orders, setOrders] = useState<PortalOrderOut[]>([]);
  const [cases, setCases] = useState<PortalCaseSummary[]>([]);
  const [selectedCase, setSelectedCase] = useState<PortalCaseDetail | null>(null);

  const [activeTab, setActiveTab] = useState<PortalTab>('home');
  const [preselectedOrderId, setPreselectedOrderId] = useState<string | undefined>(undefined);

  const [portalLoading, setPortalLoading] = useState(false);
  const [submittingCase, setSubmittingCase] = useState(false);
  const [portalError, setPortalError] = useState<string | null>(null);
  const [isOffline, setIsOffline] = useState<boolean>(
    typeof navigator !== 'undefined' ? !navigator.onLine : false
  );

  const loadPortalData = useCallback(
    async (activeWorkflowId?: string | null) => {
      setPortalLoading(true);
      setPortalError(null);
      try {
        const [acctRes, ordersRes, casesRes] = await Promise.all([
          portalApi.getAccount(),
          portalApi.listOrders(),
          portalApi.listCases(),
        ]);
        setAccount(acctRes);
        setOrders(ordersRes);
        setCases(casesRes);
        if (activeWorkflowId) {
          const detail = await portalApi.getCase(activeWorkflowId);
          setSelectedCase(detail);
        }
      } catch (err) {
        if (err instanceof ApiClientError && err.status === 401) {
          onSessionExpired();
        } else {
          setPortalError(
            err instanceof ApiClientError ? err.message : 'Unable to synchronize customer portal state.'
          );
        }
      } finally {
        setPortalLoading(false);
      }
    },
    [onSessionExpired]
  );

  useEffect(() => {
    void loadPortalData();
  }, [loadPortalData]);

  useEffect(() => {
    const goOnline = () => setIsOffline(false);
    const goOffline = () => setIsOffline(true);
    window.addEventListener('online', goOnline);
    window.addEventListener('offline', goOffline);
    return () => {
      window.removeEventListener('online', goOnline);
      window.removeEventListener('offline', goOffline);
    };
  }, []);

  const handleSocketCaseUpdated = useCallback(
    (evt: PortalWebSocketEvent) => {
      const currentWfId = selectedCase?.workflow_id;
      const shouldReloadDetail =
        currentWfId && (evt.workflow_id === currentWfId || evt.case_id === selectedCase?.case_id);
      void loadPortalData(shouldReloadDetail ? currentWfId : undefined);
    },
    [loadPortalData, selectedCase?.case_id, selectedCase?.workflow_id]
  );

  const handleReconcile = useCallback(() => {
    void loadPortalData(selectedCase?.workflow_id);
  }, [loadPortalData, selectedCase?.workflow_id]);

  const { connectionState, reconnectNow } = usePortalSocket({
    token,
    onCaseUpdated: handleSocketCaseUpdated,
    onReconcile: handleReconcile,
  });

  const handleStartNewRequest = (orderId?: string) => {
    setPreselectedOrderId(orderId);
    setPortalError(null);
    setActiveTab('new');
  };

  const handleOpenCase = async (workflowId: string) => {
    setPortalLoading(true);
    setPortalError(null);
    try {
      const detail = await portalApi.getCase(workflowId);
      setSelectedCase(detail);
      setActiveTab('case');
    } catch (err) {
      setPortalError(err instanceof ApiClientError ? err.message : 'Unable to load case details.');
    } finally {
      setPortalLoading(false);
    }
  };

  const handleCreateCase = async (payload: PortalCaseCreateRequest, attachmentFile?: File | null) => {
    setSubmittingCase(true);
    setPortalError(null);
    try {
      let detail = await portalApi.createCase(payload);
      if (attachmentFile) {
        await portalApi.uploadAttachment(detail.workflow_id, attachmentFile);
        detail = await portalApi.getCase(detail.workflow_id);
      }
      setSelectedCase(detail);
      setActiveTab('case');
      await loadPortalData();
    } catch (err) {
      setPortalError(err instanceof ApiClientError ? err.message : 'Failed to submit support case.');
    } finally {
      setSubmittingCase(false);
    }
  };

  return (
    <div className="min-h-screen bg-quorum-canvas text-quorum-ink transition-colors">
      <a
        href="#portal-main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-quorum-blue focus:px-3 focus:py-2 focus:text-xs focus:font-semibold focus:text-white"
      >
        Skip to main content
      </a>

      <PortalHeader
        account={account}
        cases={cases}
        activeTab={activeTab}
        onSelectTab={(tab) => {
          setPortalError(null);
          setActiveTab(tab);
        }}
        onOpenCase={(wfId) => void handleOpenCase(wfId)}
        connectionState={connectionState}
        onReconnect={reconnectNow}
        onLogout={() => void onLogout()}
      />

      <main id="portal-main" className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {(isOffline || connectionState === 'offline') && (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200"
          >
            <div className="flex items-center gap-2">
              <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>You appear offline. Actions will pause until connectivity resumes.</span>
            </div>
            <button
              type="button"
              onClick={reconnectNow}
              className="rounded-lg border border-rose-300 bg-quorum-surface px-3 py-1 text-xs font-semibold text-rose-800 hover:bg-rose-50 dark:text-rose-200"
            >
              Retry connection
            </button>
          </div>
        )}

        {portalError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/60 dark:text-rose-200"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{portalError}</span>
            </div>
            <button
              type="button"
              onClick={() => void loadPortalData(selectedCase?.workflow_id)}
              className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-quorum-surface px-3 py-1 text-xs font-semibold text-rose-800 hover:bg-rose-50 dark:text-rose-200"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Retry</span>
            </button>
          </div>
        )}

        {portalLoading && !account ? (
          <div className="rounded-xl border border-quorum-border bg-quorum-surface p-10 text-center text-sm text-quorum-muted">
            Loading your Quorum Customer Support Portal...
          </div>
        ) : !account ? (
          <div className="rounded-xl border border-quorum-border bg-quorum-surface p-8 text-center">
            <p className="text-sm font-medium text-quorum-navy">Unable to load customer profile.</p>
            <button
              type="button"
              onClick={() => void loadPortalData()}
              className="mt-3 rounded-lg bg-quorum-blue px-4 py-2 text-xs font-semibold text-white hover:bg-quorum-blueHover"
            >
              Retry loading portal
            </button>
          </div>
        ) : activeTab === 'home' ? (
          <CustomerHomeView
            account={account}
            orders={orders}
            cases={cases}
            onStartNewRequest={handleStartNewRequest}
            onOpenCase={(wfId) => void handleOpenCase(wfId)}
            onViewAllCases={() => setActiveTab('history')}
            onViewAllOrders={() => setActiveTab('orders')}
            onOpenSecurity={() => setActiveTab('account')}
          />
        ) : activeTab === 'new' ? (
          <NewRequestView
            orders={orders}
            initialOrderId={preselectedOrderId}
            submitting={submittingCase}
            error={portalError}
            onCancel={() => setActiveTab('home')}
            onSubmit={handleCreateCase}
          />
        ) : activeTab === 'history' ? (
          <TicketHistoryView
            cases={cases}
            loading={portalLoading}
            onRefresh={() => void loadPortalData()}
            onOpenCase={(wfId) => void handleOpenCase(wfId)}
            onStartNewRequest={() => handleStartNewRequest()}
          />
        ) : activeTab === 'orders' ? (
          <OrdersView
            orders={orders}
            loading={portalLoading}
            onRefresh={() => void loadPortalData()}
            onStartNewRequest={handleStartNewRequest}
          />
        ) : activeTab === 'account' ? (
          <AccountSecurityView
            account={account}
            onOtpVerified={async () => {
              await loadPortalData(selectedCase?.workflow_id);
            }}
          />
        ) : selectedCase ? (
          <CaseDetailView
            detail={selectedCase}
            account={account}
            loading={portalLoading}
            onBack={() => setActiveTab('history')}
            onRefresh={() => loadPortalData(selectedCase.workflow_id)}
            onUpdated={(next) => {
              setSelectedCase(next);
              void loadPortalData();
            }}
          />
        ) : (
          <TicketHistoryView
            cases={cases}
            loading={portalLoading}
            onRefresh={() => void loadPortalData()}
            onOpenCase={(wfId) => void handleOpenCase(wfId)}
            onStartNewRequest={() => handleStartNewRequest()}
          />
        )}
      </main>
    </div>
  );
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => getStoredAccessToken());
  const [principal, setPrincipal] = useState<SessionPrincipalOut | null>(null);
  const [pathname, setPathname] = useState<string>(() => window.location.pathname || '/');
  const [search, setSearch] = useState<string>(() => window.location.search || '');
  const [authScreen, setAuthScreen] = useState<AuthTab>(() =>
    resolveInitialAuthTab(window.location.pathname || '/', window.location.search || '')
  );
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const resolvedTokenRef = useRef<string | null>(null);

  const navigateUrl = useCallback((nextPathWithQuery: string, replace = false) => {
    const url = new URL(nextPathWithQuery, window.location.origin);
    if (window.location.pathname !== url.pathname || window.location.search !== url.search) {
      if (replace) {
        window.history.replaceState(null, '', `${url.pathname}${url.search}`);
      } else {
        window.history.pushState(null, '', `${url.pathname}${url.search}`);
      }
    }
    setPathname(url.pathname);
    setSearch(url.search);
  }, []);

  useEffect(() => {
    const onPopState = () => {
      const nextPath = window.location.pathname || '/';
      const nextSearch = window.location.search || '';
      setPathname(nextPath);
      setSearch(nextSearch);
      if (nextPath === '/register' || new URLSearchParams(nextSearch).get('mode') === 'signup') {
        setAuthScreen('register');
      } else if (nextPath === '/login') {
        setAuthScreen('login');
      }
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const handleSessionExpired = useCallback(() => {
    resolvedTokenRef.current = null;
    setStoredSession(null);
    setToken(null);
    setPrincipal(null);
    setAuthLoading(false);
    setAuthScreen('login');
    navigateUrl('/login', true);
    setAuthError('Your session has expired. Please sign in again.');
  }, [navigateUrl]);

  useEffect(() => {
    const onUnauthorized = () => {
      handleSessionExpired();
    };
    window.addEventListener('quorum:unauthorized', onUnauthorized);
    return () => window.removeEventListener('quorum:unauthorized', onUnauthorized);
  }, [handleSessionExpired]);

  useEffect(() => {
    if (!token) {
      resolvedTokenRef.current = null;
      setPrincipal(null);
      setAuthLoading(false);
      return;
    }
    if (resolvedTokenRef.current === token) {
      return;
    }
    let cancelled = false;
    setAuthLoading(true);
    authApi
      .me()
      .then((me) => {
        if (!cancelled) {
          resolvedTokenRef.current = token;
          setPrincipal(me);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          if (err instanceof ApiClientError && err.status === 401) {
            handleSessionExpired();
          } else {
            setAuthError(err instanceof Error ? err.message : 'Unable to resolve session.');
          }
        }
      })
      .finally(() => {
        if (!cancelled) setAuthLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [handleSessionExpired, token]);

  // Redirect authenticated users away from /login, /register, or unauthorized paths
  useEffect(() => {
    if (!token || !principal) return;
    if (pathname === '/' || pathname === '/login' || pathname === '/register') {
      const dest = resolvePostAuthPath(principal.role, pathname, search);
      navigateUrl(dest, true);
      return;
    }
    if (!isPathAllowedForRole(pathname, principal.role)) {
      navigateUrl(getRoleHomePath(principal.role), true);
    }
  }, [navigateUrl, pathname, principal, search, token]);

  // Capture unauthenticated deep-linked protected routes into ?next= while rendering /login cleanly
  useEffect(() => {
    if (token) return;
    if (pathname === '/portal' || pathname === '/supervisor' || pathname === '/command-centre') {
      const targetTab = authScreen === 'register' ? '&mode=signup' : '';
      navigateUrl(`/login?next=${encodeURIComponent(pathname)}${targetTab}`, true);
    }
  }, [authScreen, navigateUrl, pathname, token]);

  const applyAuthenticatedSession = async (accessToken: string) => {
    const me = await authApi.me();
    resolvedTokenRef.current = accessToken;
    const target = resolvePostAuthPath(me.role, window.location.pathname || '/', window.location.search || '');
    setPrincipal(me);
    setToken(accessToken);
    navigateUrl(target, true);
  };

  const handleLogin = async (username: string, password: string, tenantId: string) => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      const res = await authApi.login(username, password, tenantId);
      await applyAuthenticatedSession(res.access_token);
    } catch (err) {
      setAuthError(
        err instanceof ApiClientError ? err.message : 'Sign-in failed. Please verify your credentials.'
      );
    } finally {
      setAuthLoading(false);
    }
  };

  const handleRegister = async (body: {
    full_name: string;
    email: string;
    password: string;
    tenant_id: string;
  }) => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      const res = await authApi.register(body);
      await applyAuthenticatedSession(res.access_token);
    } catch (err) {
      setAuthError(
        err instanceof ApiClientError ? err.message : 'Unable to create account. Please review your details.'
      );
    } finally {
      setAuthLoading(false);
    }
  };

  const handleDemoLogin = async (role: DemoRoleKey, tenantId: string) => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      const res = await authApi.demoLogin(role, tenantId);
      await applyAuthenticatedSession(res.access_token);
    } catch (err) {
      setAuthError(err instanceof ApiClientError ? err.message : 'Demo sign-in unavailable.');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleLogout = async () => {
    const dyingToken = getStoredAccessToken();
    resolvedTokenRef.current = null;
    setStoredSession(null);
    setToken(null);
    setPrincipal(null);
    setAuthLoading(false);
    setAuthScreen('login');
    navigateUrl('/login', true);
    // Allow mounted views to abort pending requests & close WebSockets cleanly before revoking server session
    await new Promise((resolve) => window.setTimeout(resolve, 60));
    await authApi.logout(dyingToken).catch(() => undefined);
  };

  const handleTabChange = (next: AuthTab) => {
    setAuthScreen(next);
    const params = new URLSearchParams(search);
    const nextParam = params.get('next');
    const qs = nextParam && isSafeInternalPath(nextParam) ? `?next=${encodeURIComponent(nextParam)}` : '';
    navigateUrl(next === 'register' ? `/register${qs}` : `/login${qs}`, true);
  };

  if (!token || !principal) {
    if (token && authLoading) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-quorum-canvas text-sm text-quorum-muted">
          Verifying Quorum session...
        </div>
      );
    }
    return (
      <LoginView
        initialTab={authScreen}
        onTabChange={handleTabChange}
        onLogin={handleLogin}
        onRegister={handleRegister}
        onDemoLogin={handleDemoLogin}
        onClearError={() => setAuthError(null)}
        loading={authLoading}
        error={authError}
      />
    );
  }

  if (principal.role === 'customer') {
    return (
      <ProtectedRoute
        allowedRoles={['customer']}
        principal={principal}
        onDeniedRedirect={(dest) => navigateUrl(dest, true)}
      >
        <CustomerPortalShell
          token={token}
          onSessionExpired={handleSessionExpired}
          onLogout={handleLogout}
        />
      </ProtectedRoute>
    );
  }

  return (
    <ProtectedRoute
      allowedRoles={['support_agent', 'supervisor', 'finance_approver', 'tenant_admin', 'auditor']}
      principal={principal}
      onDeniedRedirect={(dest) => navigateUrl(dest, true)}
    >
      <CommandCentreShell token={token} principal={principal} onLogout={handleLogout} />
    </ProtectedRoute>
  );
}
