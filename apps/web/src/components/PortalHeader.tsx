import { Home, ListFilter, LogOut, PlusCircle, RefreshCw, ShieldCheck, Wifi, WifiOff } from 'lucide-react';
import type { PortalAccountOut } from '@quorum/contracts';
import type { SocketConnectionState } from '../hooks/usePortalSocket';

export type PortalTab = 'home' | 'new' | 'history' | 'account' | 'case';

interface PortalHeaderProps {
  account: PortalAccountOut | null;
  activeTab: PortalTab;
  onSelectTab: (tab: PortalTab) => void;
  connectionState: SocketConnectionState;
  onReconnect: () => void;
  onLogout: () => void;
}

export function PortalHeader({
  account,
  activeTab,
  onSelectTab,
  connectionState,
  onReconnect,
  onLogout,
}: PortalHeaderProps) {
  const navItems: { id: PortalTab; label: string; icon: typeof Home }[] = [
    { id: 'home', label: 'Overview', icon: Home },
    { id: 'new', label: 'New Request', icon: PlusCircle },
    { id: 'history', label: 'My Cases', icon: ListFilter },
    { id: 'account', label: 'Account & Security', icon: ShieldCheck },
  ];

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
      ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
      : connectionState === 'offline'
        ? 'border-rose-200 bg-rose-50 text-rose-800'
        : 'border-quorum-goldBorder bg-quorum-goldSoft text-amber-900';

  return (
    <header className="sticky top-0 z-30 border-b border-quorum-border bg-quorum-surface">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => onSelectTab('home')}
            className="flex items-center gap-3 rounded-md text-left"
          >
            <span
              className="flex h-9 w-9 items-center justify-center rounded-md border border-quorum-gold/60 bg-quorum-navy text-sm font-bold tracking-wider text-white"
              aria-hidden="true"
            >
              Q
            </span>
            <span>
              <span className="block text-sm font-semibold tracking-tight text-quorum-navy">
                Quorum Support Portal
              </span>
              <span className="block text-xs text-quorum-muted">
                Verified Resolution &amp; Order Care
              </span>
            </span>
          </button>
        </div>

        <nav aria-label="Primary portal navigation" className="flex flex-wrap items-center gap-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectTab(item.id)}
                aria-current={isActive ? 'page' : undefined}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                  isActive
                    ? 'border-b-2 border-quorum-gold bg-quorum-navySoft text-quorum-navy'
                    : 'text-quorum-muted hover:bg-slate-100 hover:text-quorum-navy'
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="flex items-center gap-2.5">
          <div className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${socketStyle}`}>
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
                className="ml-1 rounded p-0.5 hover:bg-white/70"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
              </button>
            )}
          </div>

          {account && (
            <div className="hidden text-right sm:block">
              <div className="text-xs font-semibold text-quorum-navy">{account.full_name}</div>
              <div className="text-[11px] text-quorum-muted tabular-nums">{account.email_masked}</div>
            </div>
          )}

          <button
            type="button"
            onClick={onLogout}
            className="inline-flex items-center gap-1.5 rounded-md border border-quorum-border bg-white px-3 py-1.5 text-xs font-medium text-quorum-navy hover:bg-slate-50"
          >
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Sign out</span>
          </button>
        </div>
      </div>
    </header>
  );
}
