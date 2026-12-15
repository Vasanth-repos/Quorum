import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, RefreshCw, WifiOff } from 'lucide-react';
import type {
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
import { LoginView } from './components/LoginView';
import { NewRequestView } from './components/NewRequestView';
import { PortalHeader, type PortalTab } from './components/PortalHeader';
import { TicketHistoryView } from './components/TicketHistoryView';
import { CommandCentreShell } from './components/ops/CommandCentreShell';
import { usePortalSocket } from './hooks/usePortalSocket';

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

  const handleCreateCase = async (payload: PortalCaseCreateRequest) => {
    setSubmittingCase(true);
    setPortalError(null);
    try {
      const detail = await portalApi.createCase(payload);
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
    <div className="min-h-screen bg-quorum-canvas text-quorum-ink">
      <a
        href="#portal-main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-quorum-navy focus:px-3 focus:py-2 focus:text-xs focus:font-semibold focus:text-white"
      >
        Skip to main content
      </a>

      <PortalHeader
        account={account}
        activeTab={activeTab}
        onSelectTab={(tab) => {
          setPortalError(null);
          setActiveTab(tab);
        }}
        connectionState={connectionState}
        onReconnect={reconnectNow}
        onLogout={() => void onLogout()}
      />

      <main id="portal-main" className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {(isOffline || connectionState === 'offline') && (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
          >
            <div className="flex items-center gap-2">
              <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>You appear offline. Actions will pause until connectivity resumes.</span>
            </div>
            <button
              type="button"
              onClick={reconnectNow}
              className="rounded border border-rose-300 bg-white px-3 py-1 text-xs font-semibold text-rose-800 hover:bg-rose-50"
            >
              Retry connection
            </button>
          </div>
        )}

        {portalError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{portalError}</span>
            </div>
            <button
              type="button"
              onClick={() => void loadPortalData(selectedCase?.workflow_id)}
              className="inline-flex items-center gap-1 rounded border border-rose-300 bg-white px-3 py-1 text-xs font-semibold text-rose-800 hover:bg-rose-50"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Retry</span>
            </button>
          </div>
        )}

        {portalLoading && !account ? (
          <div className="rounded-xl border border-quorum-border bg-white p-10 text-center text-sm text-quorum-muted">
            Loading your Quorum Customer Support Portal...
          </div>
        ) : !account ? (
          <div className="rounded-xl border border-quorum-border bg-white p-8 text-center">
            <p className="text-sm font-medium text-quorum-navy">Unable to load customer profile.</p>
            <button
              type="button"
              onClick={() => void loadPortalData()}
              className="mt-3 rounded-md bg-quorum-navy px-4 py-2 text-xs font-semibold text-white hover:bg-quorum-navyHover"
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
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const handleSessionExpired = useCallback(() => {
    setStoredSession(null);
    setToken(null);
    setPrincipal(null);
    setAuthError('Your session has expired. Please sign in again.');
  }, []);

  useEffect(() => {
    if (!token) {
      setPrincipal(null);
      return;
    }
    let cancelled = false;
    setAuthLoading(true);
    authApi
      .me()
      .then((me) => {
        if (!cancelled) setPrincipal(me);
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

  const handleLogin = async (username: string, password: string, tenantId: string) => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      const res = await authApi.login(username, password, tenantId);
      const me = await authApi.me();
      setPrincipal(me);
      setToken(res.access_token);
    } catch (err) {
      setAuthError(err instanceof ApiClientError ? err.message : 'Sign-in failed. Please verify your credentials.');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleLogout = async () => {
    const dyingToken = getStoredAccessToken();
    setStoredSession(null);
    setToken(null);
    setPrincipal(null);
    // Allow mounted views to abort pending requests & close WebSockets cleanly before revoking server session
    await new Promise((resolve) => window.setTimeout(resolve, 60));
    await authApi.logout(dyingToken).catch(() => undefined);
  };

  if (!token || !principal) {
    if (token && authLoading) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-quorum-canvas text-sm text-quorum-muted">
          Verifying Quorum session...
        </div>
      );
    }
    return <LoginView onLogin={handleLogin} loading={authLoading} error={authError} />;
  }

  if (principal.role === 'customer') {
    return (
      <CustomerPortalShell
        token={token}
        onSessionExpired={handleSessionExpired}
        onLogout={handleLogout}
      />
    );
  }

  return <CommandCentreShell token={token} principal={principal} onLogout={handleLogout} />;
}
