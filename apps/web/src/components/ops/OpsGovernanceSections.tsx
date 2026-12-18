import { useState, type FormEvent } from 'react';
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Download,
  FileCheck2,
  RefreshCw,
  Scale,
  Search,
  Trash2,
  Upload,
  Wrench,
} from 'lucide-react';
import type {
  LedgerIntegrityReport,
  OpsFullProofReceipt,
  OpsKBDocumentItem,
  OpsMCPOperationItem,
  OpsPolicyPackOut,
} from '@quorum/contracts';
import { opsApi } from '../../api/client';
import { formatDateTime } from '../../utils/formatters';
import { Badge, Button, Card } from '../ui/primitives';

interface ToolHistoryProps {
  operations: OpsMCPOperationItem[];
  total: number;
  loading: boolean;
  onFilter: (toolName: string, caseId: string) => void;
}

export function OpsToolHistorySection({ operations, total, loading, onFilter }: ToolHistoryProps) {
  const [toolFilter, setToolFilter] = useState('');
  const [caseFilter, setCaseFilter] = useState('');

  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">MCP Tool Execution History</h1>
          <p className="text-xs text-quorum-muted">
            Audited gateway invocations with Presidio-redacted inputs/outputs, risk tier, and latency ({total} total).
          </p>
        </div>
        <Button variant="outline" onClick={() => onFilter(toolFilter, caseFilter)} disabled={loading}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh</span>
        </Button>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          onFilter(toolFilter, caseFilter);
        }}
        className="flex flex-wrap gap-2"
      >
        <input
          type="text"
          aria-label="Filter by tool name"
          value={toolFilter}
          onChange={(e) => setToolFilter(e.target.value)}
          placeholder="Tool name (e.g. oms_create_replacement_request)"
          className="min-w-[240px] flex-1 rounded-md border border-quorum-border px-3 py-1.5 text-xs"
        />
        <input
          type="text"
          aria-label="Filter by case ID"
          value={caseFilter}
          onChange={(e) => setCaseFilter(e.target.value)}
          placeholder="Case ID"
          className="w-48 rounded-md border border-quorum-border px-3 py-1.5 text-xs"
        />
        <Button type="submit" size="sm">
          Filter
        </Button>
      </form>

      {operations.length === 0 ? (
        <div className="py-8 text-center text-sm text-quorum-muted">No MCP tool operations recorded yet.</div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-quorum-border uppercase tracking-wide text-quorum-muted">
                <th className="py-2 pr-3 font-semibold">Operation / Tool</th>
                <th className="py-2 pr-3 font-semibold">Case / Agent</th>
                <th className="py-2 pr-3 font-semibold">Tier</th>
                <th className="py-2 pr-3 font-semibold">Status</th>
                <th className="py-2 pr-3 font-semibold">Latency</th>
                <th className="py-2 font-semibold">Redacted Payload</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-quorum-border">
              {operations.map((op) => (
                <tr key={op.operation_id}>
                  <td className="py-2.5 pr-3">
                    <div className="flex items-center gap-1.5 font-mono font-semibold text-quorum-navy">
                      <Wrench className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{op.tool_name}</span>
                    </div>
                    <div className="text-[11px] text-quorum-muted tabular-nums">{op.operation_id}</div>
                  </td>
                  <td className="py-2.5 pr-3">
                    <div className="font-medium">{op.case_id}</div>
                    <div className="text-[11px] text-quorum-muted">{op.agent_id} ({op.actor_role})</div>
                  </td>
                  <td className="py-2.5 pr-3">
                    <Badge tone="navy">{op.risk_tier}</Badge>
                  </td>
                  <td className="py-2.5 pr-3">
                    <Badge tone={op.status === 'SUCCEEDED' || op.status === 'RECONCILED' ? 'success' : 'danger'}>
                      {op.status}
                    </Badge>
                  </td>
                  <td className="py-2.5 pr-3 tabular-nums">{op.latency_ms}ms</td>
                  <td className="max-w-xs py-2.5">
                    <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                      {JSON.stringify(op.redacted_input)}
                    </pre>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

interface ProofLedgerProps {
  receipts: OpsFullProofReceipt[];
  integrity: LedgerIntegrityReport | null;
  canCreateCheckpoint: boolean;
  loading: boolean;
  onRefresh: () => void;
  onVerify: () => Promise<void>;
  onCheckpoint: () => Promise<void>;
}

export function OpsProofLedgerSection({
  receipts,
  integrity,
  canCreateCheckpoint,
  loading,
  onRefresh,
  onVerify,
  onCheckpoint,
}: ProofLedgerProps) {
  const [exporting, setExporting] = useState(false);

  const handleExport = async () => {
    setExporting(true);
    try {
      const data = await opsApi.exportAuditLedger();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `quorum-audit-ledger-${data.tenant_id}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Resolution Proof Ledger &amp; Integrity</h1>
          <p className="text-xs text-quorum-muted">
            Tamper-evident hash-chained receipts verified against HMAC-signed checkpoints.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" onClick={() => void onVerify()} disabled={loading}>
            <FileCheck2 className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Verify Chain</span>
          </Button>
          {canCreateCheckpoint && (
            <Button variant="gold" onClick={() => void onCheckpoint()} disabled={loading}>
              <span>Create Checkpoint</span>
            </Button>
          )}
          <Button variant="default" onClick={() => void handleExport()} disabled={exporting}>
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{exporting ? 'Exporting...' : 'Export JSON'}</span>
          </Button>
          <Button variant="outline" onClick={onRefresh} disabled={loading}>
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      </div>

      {integrity && (
        <Card
          data-testid="ledger-integrity-card"
          className={`p-4 text-xs ${
            integrity.valid
              ? 'border-emerald-200 bg-emerald-50 dark:border-emerald-500/35 dark:bg-emerald-950/50'
              : 'border-rose-200 bg-rose-50 dark:border-rose-500/40 dark:bg-rose-950/60'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 font-semibold">
            <span className="flex items-center gap-1.5 text-quorum-navy">
              {integrity.valid ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-700" aria-hidden="true" />
              ) : (
                <AlertCircle className="h-4 w-4 text-rose-700" aria-hidden="true" />
              )}
              Ledger Verification: {integrity.valid ? 'VALID' : 'TAMPER DETECTED'}
            </span>
            <span className="tabular-nums">
              {integrity.checked_entries} entries · {integrity.checked_checkpoints} signed checkpoints
            </span>
          </div>
          <p className="mt-1 text-quorum-muted">{integrity.limitations_notice}</p>
        </Card>
      )}

      {receipts.length === 0 ? (
        <Card className="p-8 text-center text-sm text-quorum-muted">No proof receipts issued yet.</Card>
      ) : (
        <div className="space-y-3">
          {receipts.map((r) => (
            <Card key={r.receipt_id} className="p-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-quorum-navy">{r.receipt_id}</span>
                  <Badge tone={r.verification_outcome === 'VERIFIED_SUCCESS' ? 'success' : 'warn'}>
                    {r.verification_outcome}
                  </Badge>
                  <Badge tone="navy">Audit #{r.audit_seq_id}</Badge>
                </div>
                <span className="text-quorum-muted tabular-nums">{formatDateTime(r.verified_at)}</span>
              </div>
              <div className="mt-2 grid gap-2 sm:grid-cols-3 text-quorum-muted">
                <span>Case: <strong className="text-quorum-navy">{r.case_id}</strong></span>
                <span>Action: <strong className="text-quorum-navy">{r.proposed_action}</strong></span>
                <span>Policy: <strong className="text-quorum-navy">v{r.policy_version} ({r.clause_ids.join(', ')})</strong></span>
              </div>
              <div className="mt-2.5 grid gap-2 sm:grid-cols-3" data-testid={`proof-diff-${r.receipt_id}`}>
                <div className="rounded border border-quorum-border bg-quorum-canvas p-2.5">
                  <div className="mb-1 font-semibold text-quorum-navy">Before State</div>
                  <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                    {JSON.stringify(r.redacted_before_state, null, 2)}
                  </pre>
                </div>
                <div className="rounded border border-quorum-border bg-quorum-canvas p-2.5">
                  <div className="mb-1 font-semibold text-quorum-navy">Verified After State</div>
                  <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                    {JSON.stringify(r.redacted_after_state, null, 2)}
                  </pre>
                </div>
                <div className="rounded border border-quorum-border bg-quorum-canvas p-2.5">
                  <div className="mb-1 font-semibold text-quorum-navy">State Diff</div>
                  <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-quorum-muted">
                    {JSON.stringify(r.state_diff, null, 2)}
                  </pre>
                </div>
              </div>
              <div className="mt-2 font-mono text-[11px] text-quorum-muted">
                SHA-256 Chain Hash: {r.audit_entry_hash}
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

interface KBAdminProps {
  docs: OpsKBDocumentItem[];
  canWrite: boolean;
  canAdmin: boolean;
  loading: boolean;
  onRefresh: () => void;
}

export function OpsKBAdminSection({ docs, canWrite, canAdmin, loading, onRefresh }: KBAdminProps) {
  const [searchQ, setSearchQ] = useState('');
  const [searchResults, setSearchResults] = useState<Array<{ chunk_id: string; clause_id?: string; excerpt: string; score: number }>>([]);
  const [docKey, setDocKey] = useState('');
  const [title, setTitle] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const handleSearch = async (e: FormEvent) => {
    e.preventDefault();
    if (!searchQ.trim()) return;
    const res = await opsApi.searchKb(searchQ.trim());
    setSearchResults(res.results);
  };

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || !docKey.trim() || !title.trim()) return;
    const form = new FormData();
    form.append('doc_key', docKey.trim());
    form.append('title', title.trim());
    form.append('category', 'support_policy');
    form.append('file', file);
    await opsApi.uploadKbDocument(form);
    setDocKey('');
    setTitle('');
    setFile(null);
    setStatusMsg('Knowledge document uploaded, hashed, and indexed cleanly.');
    onRefresh();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-quorum-navy">Knowledge Base Administration</h1>
          <p className="text-xs text-quorum-muted">
            Tenant-isolated versioned policy &amp; support corpus ({docs.length} active records).
          </p>
        </div>
        <Button variant="outline" onClick={onRefresh} disabled={loading}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh Corpus</span>
        </Button>
      </div>

      {statusMsg && (
        <div className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/50 dark:text-emerald-200">
          {statusMsg}
        </div>
      )}

      <Card className="p-4">
        <form onSubmit={(e) => void handleSearch(e)} className="flex flex-wrap gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-2 h-4 w-4 text-slate-400" aria-hidden="true" />
            <input
              type="search"
              aria-label="Test hybrid KB search"
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
              placeholder="Test hybrid lexical + vector KB retrieval..."
              className="w-full rounded-md border border-quorum-border py-1.5 pl-9 pr-3 text-xs"
            />
          </div>
          <Button type="submit" size="sm">
            Search KB
          </Button>
        </form>
        {searchResults.length > 0 && (
          <ul className="mt-3 space-y-2 text-xs">
            {searchResults.map((r) => (
              <li key={r.chunk_id} className="rounded border border-quorum-border bg-quorum-canvas p-2.5">
                <div className="font-semibold text-quorum-navy">
                  Clause {r.clause_id || '—'} · score {r.score.toFixed(3)}
                </div>
                <p className="mt-0.5 text-quorum-muted">{r.excerpt}</p>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {canWrite && (
        <Card className="p-4">
          <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-quorum-muted">
            Upload New Document (MD, TXT, PDF, HTML)
          </h2>
          <form onSubmit={(e) => void handleUpload(e)} className="grid gap-2.5 sm:grid-cols-3">
            <input
              type="text"
              required
              value={docKey}
              onChange={(e) => setDocKey(e.target.value)}
              placeholder="Document key (e.g. policy-damaged-v2)"
              className="rounded-md border border-quorum-border px-3 py-1.5 text-xs"
            />
            <input
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Title"
              className="rounded-md border border-quorum-border px-3 py-1.5 text-xs"
            />
            <input
              type="file"
              required
              accept=".md,.txt,.pdf,.html"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
              className="text-xs"
            />
            <div className="sm:col-span-3 flex justify-end">
              <Button type="submit" size="sm">
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Ingest &amp; Index</span>
              </Button>
            </div>
          </form>
        </Card>
      )}

      <div className="space-y-2.5">
        {docs.map((d) => (
          <Card key={d.document_id} className="flex flex-wrap items-center justify-between gap-3 p-4 text-xs">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <BookOpen className="h-3.5 w-3.5 text-quorum-navy" aria-hidden="true" />
                <span className="font-semibold text-quorum-navy">{d.title}</span>
                <Badge tone="navy">v{d.version_number} ({d.policy_version})</Badge>
                <Badge tone={d.status === 'ACTIVE' ? 'success' : 'neutral'}>{d.status}</Badge>
              </div>
              <p className="mt-1 text-quorum-muted tabular-nums">
                {d.document_id} · Key: {d.doc_key} · Chunks: {d.chunk_count} · Provider: {d.embedding_provider}
              </p>
            </div>

            {canAdmin && (
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    await opsApi.reindexKbDocument(d.document_id);
                    onRefresh();
                  }}
                >
                  Reindex
                </Button>
                <Button
                  variant="destructive"
                  size="sm"
                  onClick={async () => {
                    await opsApi.deleteKbDocument(d.document_id);
                    onRefresh();
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Delete</span>
                </Button>
              </div>
            )}
          </Card>
        ))}
      </div>
    </div>
  );
}

interface PolicyManagementProps {
  pack: OpsPolicyPackOut | null;
  canEvaluate: boolean;
  onRefresh: () => void;
}

export function OpsPolicyManagementSection({ pack, canEvaluate, onRefresh }: PolicyManagementProps) {
  const [evalIntent, setEvalIntent] = useState('damaged_item');
  const [evalAmount, setEvalAmount] = useState('5499000');
  const [evalResult, setEvalResult] = useState<Record<string, unknown> | null>(null);

  const handleDryRun = async (e: FormEvent) => {
    e.preventDefault();
    const res = await opsApi.evaluatePolicyDryRun({
      case_id: `DRYRUN-${Date.now()}`,
      intent_category: evalIntent,
      proposed_action: evalIntent === 'refund' ? 'stage_refund_draft' : 'create_replacement_request',
      facts: {
        identity_verified: true,
        order_status: 'delivered',
        days_since_delivery: 2,
        item_value_minor: Number(evalAmount) || 0,
        amount_minor: Number(evalAmount) || 0,
        currency: 'INR',
        damage_evidence_provided: true,
        inventory_available: true,
      },
    });
    setEvalResult(res);
  };

  if (!pack) {
    return (
      <Card className="p-8 text-center">
        <p className="text-sm text-quorum-muted">Policy pack unavailable.</p>
        <Button className="mt-3" onClick={onRefresh}>Retry</Button>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Scale className="h-4 w-4 text-quorum-navy" aria-hidden="true" />
            <h1 className="text-xl font-semibold text-quorum-navy">Versioned Policy Pack Governance</h1>
          </div>
          <div className="flex items-center gap-2">
            <Badge tone="navy">v{pack.version}</Badge>
            {pack.is_synthetic && <Badge tone="gold">Synthetic Tenant Policy</Badge>}
            <Badge tone={pack.expired ? 'danger' : 'success'}>{pack.expired ? 'Expired' : 'Active'}</Badge>
          </div>
        </div>
        <p className="mt-2 text-xs text-quorum-muted">
          Deterministic YAML rules authorize every workflow step independently of LLM suggestions. Thresholds: {JSON.stringify(pack.thresholds)}
        </p>
      </Card>

      {canEvaluate && (
        <Card className="p-4">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-quorum-muted">
            Deterministic Policy Evaluation Simulator
          </h2>
          <form onSubmit={(e) => void handleDryRun(e)} className="flex flex-wrap items-end gap-3 text-xs">
            <div>
              <label className="mb-1 block font-medium text-quorum-navy">Intent</label>
              <select
                value={evalIntent}
                onChange={(e) => setEvalIntent(e.target.value)}
                className="rounded border border-quorum-border px-2.5 py-1.5"
              >
                <option value="damaged_item">damaged_item</option>
                <option value="refund">refund</option>
                <option value="order_tracking">order_tracking</option>
                <option value="address_change">address_change</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-quorum-navy">Amount (minor units, e.g. paise)</label>
              <input
                type="number"
                value={evalAmount}
                onChange={(e) => setEvalAmount(e.target.value)}
                className="w-44 rounded border border-quorum-border px-2.5 py-1.5 tabular-nums"
              />
            </div>
            <Button type="submit" size="sm">Evaluate Rule</Button>
          </form>
          {evalResult && (
            <pre className="mt-3 overflow-x-auto rounded border border-quorum-border bg-quorum-canvas p-3 text-[11px] text-quorum-ink">
              {JSON.stringify(evalResult, null, 2)}
            </pre>
          )}
        </Card>
      )}

      <div className="space-y-3">
        {pack.rules.map((r) => (
          <Card key={r.id} className="p-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-semibold text-quorum-navy">
                {r.clause} — {r.title}
              </span>
              <div className="flex items-center gap-1.5">
                <Badge tone="navy">{r.applies_to}</Badge>
                <Badge tone={r.reversible ? 'success' : 'gold'}>
                  {r.reversible ? 'Reversible' : 'Non-Reversible'}
                </Badge>
              </div>
            </div>
            <p className="mt-1 text-quorum-muted">{r.description}</p>
            <div className="mt-2 font-mono text-[11px] text-quorum-muted">
              Action: {r.action || 'rule-tiered'} · Required roles: {r.required_approval_roles.join(', ')}
            </div>
          </Card>
        ))}
      </div>
    </div>
  );
}
