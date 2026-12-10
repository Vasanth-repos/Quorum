import { useCallback, useEffect, useState } from 'react';
import { Cpu, Link2, MessageSquare, ShieldAlert } from 'lucide-react';
import { api, getApiBase, getWsUrl, setApiBase } from './api/client';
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

  const loadAll = useCallback(async (focusCaseId?: string) => {
    try {
      const [
        casesData,
        approvalsData,
        handoffsData,
        refundsData,
        fraudData,
        chaosData,
        receiptsData,
        eventsData,
        evalData,
      ] = await Promise.all([
        api.listCases(),
        api.listApprovals(),
        api.listHandoffs(),
        api.listRefunds(),
        api.listFraudQueue(),
        api.getChaos(),
        api.listReceipts(),
        api.recentEvents(),
        api.getEval(),
      ]);
      setBackendConnected(true);
      setCases(casesData);
      setApprovals(approvalsData);
      setHandoffs(handoffsData);
      setRefunds(refundsData);
      setFraudQueue(fraudData);
      setChaos(chaosData);
      setReceipts(receiptsData);
      setLiveEvents(eventsData);
      setEvalReport(evalData);

      const targetId = focusCaseId || selectedCase?.case_id || casesData[0]?.case_id;
      if (targetId) {
        try {
          const detail = await api.getCase(targetId);
          setSelectedCase(detail);
        } catch {
          // ignore missing
        }
      }
    } catch {
      setBackendConnected(false);
    }
  }, [selectedCase?.case_id]);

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

  const handleSelectCase = async (caseId: string) => {
    const detail = await api.getCase(caseId);
    setSelectedCase(detail);
  };

  const pendingApprovalCount = approvals.filter(
    (a) => a.status === 'PENDING' || a.status === 'FIRST_APPROVED'
  ).length;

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
          <button
            className={`nav-tab ${tab === 'supervisor' ? 'active' : ''}`}
            onClick={() => setTab('supervisor')}
          >
            <ShieldAlert size={15} /> Supervisor Dashboard
            {pendingApprovalCount > 0 && <span className="nav-badge">{pendingApprovalCount}</span>}
          </button>
          <button
            className={`nav-tab ${tab === 'command' ? 'active' : ''}`}
            onClick={() => setTab('command')}
          >
            <Cpu size={15} /> Glass-Box Command Centre
          </button>
        </nav>

        <div className="status-pill-live">
          <span className="dot-pulse" style={{ background: backendConnected ? '#34d399' : '#fbbf24' }} />
          {!backendConnected
            ? 'Static UI (Connect Backend)'
            : wsConnected
            ? 'Live Telemetry Connected'
            : 'API Connected'}
        </div>
      </header>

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
