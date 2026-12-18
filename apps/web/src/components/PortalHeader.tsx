import { useState } from 'react';
import {
  Bell,
  Home,
  ListFilter,
  LogOut,
  Package,
  PlusCircle,
  RefreshCw,
  ShieldCheck,
  Wifi,
  WifiOff,
} from 'lucide-react';
import type { PortalAccountOut, PortalCaseSummary } from '@quorum/contracts';
import type { SocketConnectionState } from '../hooks/usePortalSocket';
import { formatDateTime } from '../utils/formatters';
import { ThemeToggle } from './ui/ThemeToggle';

export type PortalTab = 'home' | 'new' | 'history' | 'orders' | 'account' | 'case';

interface PortalHeaderProps {
  account: PortalAccountOut | null;
  cases?: PortalCaseSummary[];
  activeTab: PortalTab;
  onSelectTab: (tab: PortalTab) => void;
  onOpenCase?: (workflowId: string) => void;
  connectionState: SocketConnectionState;
  onReconnect: () => void;
  onLogout: () => void;
}

export function PortalHeader({
  account,
  cases = [],
  activeTab,
  onSelectTab,
  onOpenCase,
  connectionState,
  onReconnect,
  onLogout,
}: PortalHeaderProps) {
  const [notifOpen, setNotifOpen] = useState(false);

  const navItems: { id: PortalTab; label: string; icon: typeof Home }[] = [
    { id: 'home', label: 'Overview', icon: Home },
    { id: 'new', label: 'New Request', icon: PlusCircle },
    { id: 'history', label: 'My Cases', icon: ListFilter },
    { id: 'orders', label: 'Orders', icon: Package },
    { id: 'account', label: 'Account & Security', icon: ShieldCheck },
  ];

  const notifications = cases.filter(
    (c) => c.clarification_needed || c.approval_pending || c.has_proof_receipt
  );

  const socketLabel =
    connectionState === 'connected'
      ? 'Live updates'
      : connectionState === 'offline'
        ? 'Offline'
        : connectionState === 'reconnecting'
          ? 'Reconnecting'
          : 'Connecting';

  const socketStyle =
    connectionState === 'connected'
      ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200'
      : connectionState === 'offline'
        ? 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-500/35 dark:bg-rose-950/60 dark:text-rose-200'
        : 'border-amber-300/70 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200';

  return (
    <header className="sticky top-0 z-30 border-b border-quorum-border bg-quorum-surface/95 backdrop-blur-sm transition-colors">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => onSelectTab('home')}
            className="flex items-center gap-3 rounded-lg text-left"
          >
            <span
              className="flex h-9 w-9 items-center justify-center rounded-lg bg-quorum-brand text-sm font-bold tracking-wider text-white shadow-sm"
              aria-hidden="true"
            >
              Q
            </span>
            <span>
              <span className="block text-sm font-semibold tracking-tight text-quorum-navy">
                Quorum
              </span>
              <span className="block text-[11px] text-quorum-muted">
                Customer Support Portal
              </span>
            </span>
          </button>
        </div>

        <nav aria-label="Primary portal navigation" className="flex flex-wrap items-center gap-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id || (item.id === 'history' && activeTab === 'case');
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectTab(item.id)}
                aria-current={isActive ? 'page' : undefined}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors sm:text-sm ${
                  isActive
                    ? 'bg-quorum-blueSoft text-quorum-blue dark:bg-quorum-elevated dark:text-quorum-gold dark:border dark:border-quorum-goldBorder/50'
                    : 'text-quorum-muted hover:bg-quorum-elevated hover:text-quorum-ink'
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="flex flex-wrap items-center gap-2">
          <div className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium sm:inline-flex ${socketStyle}`}>
            {connectionState === 'offline' ? (
              <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Wifi className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span data-testid="ws-status">{socketLabel}</span>
            {connectionState !== 'connected' && (
              <button
                type="button"
                onClick={onReconnect}
                aria-label="Reconnect live updates"
                className="ml-1 rounded p-0.5 hover:bg-quorum-surface/60"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
              </button>
            )}
          </div>

          <div className="relative">
            <button
              type="button"
              onClick={() => setNotifOpen((v) => !v)}
              aria-label="Notifications"
              aria-expanded={notifOpen}
              className="relative inline-flex h-8 w-8 items-center justify-center rounded-lg border border-quorum-border bg-quorum-surface text-quorum-muted hover:bg-quorum-elevated hover:text-quorum-ink"
            >
              <Bell className="h-4 w-4" aria-hidden="true" />
              {notifications.length > 0 && (
                <span className="absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-quorum-blue px-1 text-[10px] font-bold text-white tabular-nums">
                  {notifications.length}
                </span>
              )}
            </button>

            {notifOpen && (
              <div
                role="dialog"
                aria-label="Case notifications"
                className="absolute right-0 mt-2 w-80 rounded-xl border border-quorum-border bg-quorum-surface p-3 shadow-soft z-50"
              >
                <div className="mb-2 flex items-center justify-between border-b border-quorum-border pb-2">
                  <span className="text-xs font-semibold text-quorum-navy">Recent Case Activity</span>
                  <button
                    type="button"
                    onClick={() => setNotifOpen(false)}
                    className="text-[11px] font-medium text-quorum-muted hover:text-quorum-ink"
                  >
                    Close
                  </button>
                </div>
                {notifications.length === 0 ? (
                  <p className="py-3 text-center text-xs text-quorum-muted">No active notifications.</p>
                ) : (
                  <ul className="max-h-64 space-y-1.5 overflow-y-auto">
                    {notifications.slice(0, 5).map((item) => (
                      <li key={item.workflow_id}>
                        <button
                          type="button"
                          onClick={() => {
                            setNotifOpen(false);
                            onOpenCase?.(item.workflow_id);
                          }}
                          className="block w-full rounded-lg border border-quorum-border bg-quorum-canvas p-2.5 text-left hover:border-quorum-blue/50"
                        >
                          <div className="flex items-center justify-between text-xs font-semibold text-quorum-navy">
                            <span>{item.case_id}</span>
                            <span className="text-[10px] text-quorum-blue">
                              {item.clarification_needed
                                ? 'Clarification'
                                : item.approval_pending
                                  ? 'Approval Pending'
                                  : 'Proof Ready'}
                            </span>
                          </div>
                          <p className="mt-0.5 truncate text-[11px] text-quorum-muted">{item.subject}</p>
                          <p className="mt-0.5 text-[10px] text-quorum-muted tabular-nums">
                            {formatDateTime(item.updated_at)}
                          </p>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>

          <ThemeToggle compact />

          {account && (
            <div className="hidden text-right md:block">
              <div className="text-xs font-semibold text-quorum-navy">{account.full_name}</div>
              <div className="text-[11px] text-quorum-muted tabular-nums">{account.email_masked}</div>
            </div>
          )}

          <button
            type="button"
            onClick={onLogout}
            className="inline-flex items-center gap-1.5 rounded-lg border border-quorum-border bg-quorum-surface px-3 py-1.5 text-xs font-semibold text-quorum-ink hover:bg-quorum-elevated"
          >
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Sign out</span>
          </button>
        </div>
      </div>
    </header>
  );
}
