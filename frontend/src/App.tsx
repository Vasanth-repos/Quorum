import { useCallback, useEffect, useState } from 'react';
import { Cpu, Link2, MessageSquare, ShieldAlert, UserCheck } from 'lucide-react';
import {
  api,
  type AuthUserInfo,
  type DemoAccountInfo,
  getApiBase,
  getWsUrl,
  setApiBase,
  setAuthToken,
} from './api/client';
import { CommandCentre } from './components/CommandCentre';
import { CustomerPortal } from './components/CustomerPortal';
import { SupervisorDashboard } from './components/SupervisorDashboard';
import type {
  ApprovalItem,
  CaseDetail,
  CaseListItem,
  ChaosFlags,
  EvalSuiteResult,
  HandoffItem,
  ProofReceipt,
  RefundDraftItem,
} from './types/quorum';

type ViewTab = 'portal' | 'supervisor' | 'command';

export default function App() {
  const [tab, setTab] = useState<ViewTab>('portal');
  const [cases, setCases] = useState<CaseListItem[]>([]);
  const [selectedCase, setSelectedCase] = useState<CaseDetail | null>(null);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [handoffs, setHandoffs] = useState<HandoffItem[]>([]);
  const [refunds, setRefunds] = useState<RefundDraftItem[]>([]);
  const [fraudQueue, setFraudQueue] = useState<Array<Record<string, unknown>>>([]);
  const [chaos, setChaos] = useState<ChaosFlags | null>(null);
  const [receipts, setReceipts] = useState<ProofReceipt[]>([]);
  const [evalReport, setEvalReport] = useState<EvalSuiteResult | null>(null);
  const [liveEvents, setLiveEvents] = useState<Array<Record<string, unknown>>>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [backendConnected, setBackendConnected] = useState(true);
  const [apiInput, setApiInput] = useState(() => getApiBase());
  const [currentUser, setCurrentUser] = useState<AuthUserInfo | null>(null);
  const [demoAccounts, setDemoAccounts] = useState<DemoAccountInfo[]>([]);
  const [authError, setAuthError] = useState<string | null>(null);

  const loadAll = useCallback(async (focusCaseId?: string) => {
    try {
      await api.health();
      setBackendConnected(true);
    } catch {
      setBackendConnected(false);
      return;
    }

    try {
      const [meData, accountsData] = await Promise.all([
        api.me().catch(() => null),
        api.listAccounts().catch(() => [] as DemoAccountInfo[]),
      ]);
      setDemoAccounts(accountsData);
      if (!meData) {
        setCurrentUser(null);
        setAuthError('Authentication required. Select a demo role to sign in.');
        return;
      }
      setAuthError(null);
      setCurrentUser(meData);

      const role = meData.role;
      const canSupervisor = role === 'supervisor' || role === 'admin';
      const canAdmin = role === 'admin';

      const [
        casesData,
        eventsData,
        approvalsData,
        handoffsData,
        refundsData,
        fraudData,
        receiptsData,
        chaosData,
        evalData,
      ] = await Promise.all([
        api.listCases(),
        api.recentEvents(),
        canSupervisor ? api.listApprovals() : Promise.resolve([] as ApprovalItem[]),
        canSupervisor ? api.listHandoffs() : Promise.resolve([] as HandoffItem[]),
        canSupervisor ? api.listRefunds() : Promise.resolve([] as RefundDraftItem[]),
        canSupervisor ? api.listFraudQueue() : Promise.resolve([] as Array<Record<string, unknown>>),
        canSupervisor ? api.listReceipts() : Promise.resolve([] as ProofReceipt[]),
        canAdmin ? api.getChaos() : Promise.resolve(null),
        canAdmin ? api.getEval() : Promise.resolve(null),
      ]);

      setCases(casesData);
      setLiveEvents(eventsData);
      setApprovals(approvalsData);
      setHandoffs(handoffsData);
      setRefunds(refundsData);
      setFraudQueue(fraudData);
      setReceipts(receiptsData);
      setChaos(chaosData);
      setEvalReport(evalData);

      const targetId = focusCaseId || selectedCase?.case_id || casesData[0]?.case_id;
      if (targetId) {
        try {
          const detail = await api.getCase(targetId);
          setSelectedCase(detail);
        } catch {
          setSelectedCase(null);
        }
      } else {
        setSelectedCase(null);
      }
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Unable to fetch workspace data');
    }
  }, [selectedCase?.case_id]);

  const handleSwitchAccount = async (username: string) => {
    setAuthError(null);
    if (!username) {
      setAuthToken('');
      setSelectedCase(null);
      await loadAll();
      return;
    }
    try {
      const res = await api.login(username, 'demo');
      setAuthToken(res.access_token);
      setSelectedCase(null);
      if (res.user.role === 'customer') setTab('portal');
      if (res.user.role === 'supervisor' && tab === 'command') setTab('supervisor');
      await loadAll();
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Sign-in failed');
    }
  };

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!backendConnected) return;
    if (window.location.hostname.endsWith('.vercel.app')) return;
    const wsUrl = getWsUrl();
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => setWsConnected(false);
      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(evt.data);
          setLiveEvents((prev) => [...prev.slice(-100), parsed]);
          if (parsed.event === 'case_updated' || parsed.event === 'duplicate_merged') {
            void loadAll(parsed.case_id || parsed.master_ticket_id);
          }
        } catch {
          // ignore
        }
      };
    } catch {
      setWsConnected(false);
    }
    return () => {
      ws?.close();
    };
  }, [backendConnected, loadAll]);

  // Serverless / Vercel live polling fallback when WebSocket telemetry is inactive
  useEffect(() => {
    if (!backendConnected || wsConnected) return;
    const timer = window.setInterval(() => {
      void loadAll();
    }, 4000);
    return () => window.clearInterval(timer);
  }, [backendConnected, wsConnected, loadAll]);

  const handleSelectCase = async (caseId: string) => {
    const detail = await api.getCase(caseId);
    setSelectedCase(detail);
  };

  const pendingApprovalCount = approvals.filter(
    (a) => a.status === 'PENDING' || a.status === 'FIRST_APPROVED'
  ).length;
  const resolvedCount = cases.filter((c) => c.status === 'RESOLVED').length;
  const awaitingCount = cases.filter(
    (c) =>
      c.status === 'AWAITING_APPROVAL' ||
      c.status === 'AWAITING_CUSTOMER' ||
      c.status === 'PENDING_SYSTEM_RECOVERY'
  ).length;
  const activeRole = currentUser?.role || 'customer';
  const canSupervisor = activeRole === 'supervisor' || activeRole === 'admin';
  const canAdmin = activeRole === 'admin';

  const workspaceMeta: Record<ViewTab, { title: string; subtitle: string }> = {
    portal: {
      title: 'Support Desk & Case Intake',
      subtitle: 'Multi-channel customer inquiries, live verification status, and policy-backed resolutions.',
    },
    supervisor: {
      title: 'Approvals & Risk Governance',
      subtitle: 'Human sign-off queue for T2 actions, dual-approver refunds (> ₹10,000), and specialist hand-offs.',
    },
    command: {
      title: 'Operations & Audit Console',
      subtitle: 'Workflow telemetry, fault resilience testing, hash-chained proof ledger, and evaluation metrics.',
    },
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark">Q</div>
            <div className="brand-title">
              Quorum <span className="brand-tag">Support Ops</span>
            </div>
          </div>

          <nav className="nav-tabs" aria-label="Quorum workspace views">
            <button
              className={`nav-tab ${tab === 'portal' ? 'active' : ''}`}
              onClick={() => setTab('portal')}
            >
              <MessageSquare size={14} /> Support Portal
            </button>
            {canSupervisor && (
              <button
                className={`nav-tab ${tab === 'supervisor' ? 'active' : ''}`}
                onClick={() => setTab('supervisor')}
              >
                <ShieldAlert size={14} /> Approvals
                {pendingApprovalCount > 0 && <span className="nav-badge">{pendingApprovalCount}</span>}
              </button>
            )}
            {canAdmin && (
              <button
                className={`nav-tab ${tab === 'command' ? 'active' : ''}`}
                onClick={() => setTab('command')}
              >
                <Cpu size={14} /> Operations &amp; Audit
              </button>
            )}
          </nav>

          <div className="topbar-right">
            {backendConnected && demoAccounts.length > 0 && (
              <label className="role-select-wrap">
                <UserCheck size={13} />
                <select
                  aria-label="Active Quorum role"
                  className="role-select"
                  value={currentUser?.authenticated ? currentUser.user_id : ''}
                  onChange={(e) => void handleSwitchAccount(e.target.value)}
                >
                  {!currentUser?.auth_required && (
                    <option value="">Demo Operator (Admin)</option>
                  )}
                  {demoAccounts.map((acct) => (
                    <option key={acct.username} value={acct.username}>
                      {acct.name} ({acct.role})
                    </option>
                  ))}
                </select>
              </label>
            )}

            <div className="status-pill-live">
              <span
                className="dot-pulse"
                style={{ background: backendConnected ? (wsConnected ? '#10b981' : '#3b82f6') : '#f59e0b' }}
              />
              {!backendConnected
                ? 'Disconnected'
                : wsConnected
                ? 'Live'
                : 'Auto-sync'}
            </div>
          </div>
        </div>
      </header>

      {backendConnected && authError && (
        <div className="notice-bar danger">
          <div className="notice-bar-inner">
            <span>{authError}</span>
            {demoAccounts.length > 0 && (
              <button
                className="btn btn-sm btn-primary"
                type="button"
                onClick={() => void handleSwitchAccount('admin-1')}
              >
                Sign in as Admin
              </button>
            )}
          </div>
        </div>
      )}

      {!backendConnected && (
        <div className="notice-bar">
          <div className="notice-bar-inner">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Link2 size={14} />
              <strong>Backend offline:</strong> Unable to reach{' '}
              <code className="mono">{getApiBase() || window.location.origin}</code>. Connect a running API URL:
            </span>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setApiBase(apiInput);
                void loadAll();
              }}
              style={{ display: 'flex', gap: 6, alignItems: 'center' }}
            >
              <input
                className="input"
                style={{ width: 240, padding: '5px 9px', fontSize: 12 }}
                placeholder="http://127.0.0.1:8000"
                value={apiInput}
                onChange={(e) => setApiInput(e.target.value)}
              />
              <button className="btn btn-sm btn-primary" type="submit">
                Connect
              </button>
            </form>
          </div>
        </div>
      )}

      <main className="main-content">
        <div className="workspace-header">
          <div>
            <h1 className="workspace-title">{workspaceMeta[tab].title}</h1>
            <p className="workspace-sub">{workspaceMeta[tab].subtitle}</p>
          </div>
        </div>

        <div className="kpi-strip">
          <div className="kpi-card">
            <div className="kpi-label">Active Master Tickets</div>
            <div className="kpi-value">{cases.length}</div>
            <div className="kpi-meta">{resolvedCount} verified resolved</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Awaiting Action</div>
            <div className="kpi-value">{awaitingCount}</div>
            <div className="kpi-meta">Customer follow-up or T2 gate</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Pending T2 Approvals</div>
            <div className="kpi-value">{canSupervisor ? pendingApprovalCount : '—'}</div>
            <div className="kpi-meta">Single-use token enforcement</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Proof Receipts Issued</div>
            <div className="kpi-value">{canSupervisor ? receipts.length : '—'}</div>
            <div className="kpi-meta">SHA-256 hash-chained audit</div>
          </div>
        </div>

        {tab === 'portal' && (
          <CustomerPortal
            cases={cases}
            selectedCase={selectedCase}
            onSelectCase={handleSelectCase}
            onRefresh={loadAll}
          />
        )}
        {tab === 'supervisor' && (
          <SupervisorDashboard
            approvals={approvals}
            handoffs={handoffs}
            refunds={refunds}
            fraudQueue={fraudQueue}
            currentUser={currentUser}
            onRefresh={loadAll}
          />
        )}
        {tab === 'command' && (
          <CommandCentre
            selectedCase={selectedCase}
            chaos={chaos}
            receipts={receipts}
            evalReport={evalReport}
            liveEvents={liveEvents}
            onRefresh={() => loadAll()}
          />
        )}
      </main>
    </div>
  );
}
