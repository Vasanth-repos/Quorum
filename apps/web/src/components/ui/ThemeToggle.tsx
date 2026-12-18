import { Moon, Sun } from 'lucide-react';
import { useTheme } from '../../hooks/useTheme';

interface ThemeToggleProps {
  compact?: boolean;
}

export function ThemeToggle({ compact = false }: ThemeToggleProps) {
  const { theme, setTheme } = useTheme();

  return (
    <div
      role="group"
      aria-label="Theme switcher"
      data-testid="theme-switcher"
      className="inline-flex items-center rounded-lg border border-quorum-border bg-quorum-elevated p-0.5 text-xs font-medium"
    >
      <button
        type="button"
        onClick={() => setTheme('light')}
        aria-pressed={theme === 'light'}
        data-testid="theme-btn-light"
        className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 transition-all ${
          theme === 'light'
            ? 'bg-quorum-surface text-quorum-ink shadow-sm'
            : 'text-quorum-muted hover:text-quorum-ink'
        }`}
      >
        <Sun className="h-3.5 w-3.5 text-amber-500" aria-hidden="true" />
        {!compact && <span>Light</span>}
      </button>
      <button
        type="button"
        onClick={() => setTheme('dark')}
        aria-pressed={theme === 'dark'}
        data-testid="theme-btn-dark"
        className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 transition-all ${
          theme === 'dark'
            ? 'bg-quorum-surface text-quorum-ink shadow-sm'
            : 'text-quorum-muted hover:text-quorum-ink'
        }`}
      >
        <Moon className="h-3.5 w-3.5 text-quorum-muted dark:text-quorum-gold" aria-hidden="true" />
        {!compact && <span>Dark</span>}
      </button>
    </div>
  );
}
