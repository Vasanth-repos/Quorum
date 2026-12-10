import { useCallback, useEffect, useState } from 'react';
import { Cpu, MessageSquare, ShieldAlert } from 'lucide-react';
import { api } from './api/client';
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

  const loadAll = useCallback(async (focusCaseId?: string) => {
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
  }, [selectedCase?.case_id]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${proto}//${window.location.host}/ws/events`;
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
  }, [loadAll]);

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
          <span className="dot-pulse" />
          {wsConnected ? 'Live Telemetry Connected' : 'API Connected'}
        </div>
      </header>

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
