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
  const activeRole = currentUser?.role || 'customer';
  const canSupervisor = activeRole === 'supervisor' || activeRole === 'admin';
  const canAdmin = activeRole === 'admin';

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">Q</div>
          <div>
            <div className="brand-title">Quorum</div>
            <div className="brand-sub">
              Don&apos;t just answer complaints. Resolve them, and prove it. · GENISYS &apos;27 PS04
            </div>
          </div>
        </div>

        <nav className="nav-tabs" aria-label="Quorum three views">
          <button
            className={`nav-tab ${tab === 'portal' ? 'active' : ''}`}
            onClick={() => setTab('portal')}
          >
            <MessageSquare size={15} /> Customer Portal
          </button>
          {canSupervisor && (
            <button
              className={`nav-tab ${tab === 'supervisor' ? 'active' : ''}`}
              onClick={() => setTab('supervisor')}
            >
              <ShieldAlert size={15} /> Supervisor Dashboard
              {pendingApprovalCount > 0 && <span className="nav-badge">{pendingApprovalCount}</span>}
            </button>
          )}
          {canAdmin && (
            <button
              className={`nav-tab ${tab === 'command' ? 'active' : ''}`}
              onClick={() => setTab('command')}
            >
              <Cpu size={15} /> Glass-Box Command Centre
            </button>
          )}
        </nav>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          {backendConnected && demoAccounts.length > 0 && (
            <label
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                fontSize: 12,
                color: '#e2e8f0',
                background: 'rgba(255,255,255,0.08)',
                padding: '4px 9px',
                borderRadius: 999,
                border: '1px solid rgba(255,255,255,0.16)',
              }}
            >
              <UserCheck size={13} />
              <select
                aria-label="Active Quorum role"
                value={currentUser?.authenticated ? currentUser.user_id : ''}
                onChange={(e) => void handleSwitchAccount(e.target.value)}
                style={{
                  background: 'transparent',
                  color: '#ffffff',
                  border: 'none',
                  fontSize: 12,
                  outline: 'none',
                  cursor: 'pointer',
                }}
              >
                {!currentUser?.auth_required && (
                  <option value="" style={{ color: '#0f172a' }}>
                    Demo Operator (Open Admin)
                  </option>
                )}
                {demoAccounts.map((acct) => (
                  <option key={acct.username} value={acct.username} style={{ color: '#0f172a' }}>
                    {acct.name} ({acct.role})
                  </option>
                ))}
              </select>
            </label>
          )}

          <div className="status-pill-live">
            <span className="dot-pulse" style={{ background: backendConnected ? '#34d399' : '#fbbf24' }} />
            {!backendConnected
              ? 'Static UI (Connect Backend)'
              : wsConnected
              ? 'Live Telemetry (WS)'
              : 'Live Polling (4s)'}
          </div>
        </div>
      </header>

      {backendConnected && authError && (
        <div
          style={{
            background: '#fef2f2',
            borderBottom: '1px solid #fecaca',
            padding: '8px 24px',
            fontSize: 12.5,
            color: '#991b1b',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
          }}
        >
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
      )}

      {!backendConnected && (
        <div
          style={{
            background: '#fffbeb',
            borderBottom: '1px solid #fcd34d',
            padding: '10px 24px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 10,
            fontSize: 12.5,
            color: '#92400e',
          }}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <Link2 size={14} />
            <strong>Static Frontend Hosted Mode:</strong> No live FastAPI backend reachable at{' '}
            <code className="mono">{getApiBase() || window.location.origin}</code>. Run{' '}
            <code className="mono">docker compose -f docker-compose.prod.yml up</code> locally or enter your backend URL:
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
              style={{ width: 260, padding: '5px 9px', fontSize: 12 }}
              placeholder="http://127.0.0.1:8000"
              value={apiInput}
              onChange={(e) => setApiInput(e.target.value)}
            />
            <button className="btn btn-sm btn-primary" type="submit">
              Connect
            </button>
          </form>
        </div>
      )}

      <main className="main-content">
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
