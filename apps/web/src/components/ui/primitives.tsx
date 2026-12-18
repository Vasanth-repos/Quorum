import * as React from 'react';
import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '../../lib/utils';

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 rounded-lg text-xs font-semibold transition-all duration-150 disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'bg-quorum-blue text-white shadow-sm hover:bg-quorum-blueHover',
        outline:
          'border border-quorum-border bg-quorum-surface text-quorum-ink hover:bg-quorum-elevated',
        gold: 'border border-amber-300/70 bg-amber-50 text-amber-900 hover:bg-amber-100 dark:border-amber-500/40 dark:bg-amber-950/60 dark:text-amber-200 dark:hover:bg-amber-900/60',
        destructive:
          'border border-rose-500/40 bg-rose-600 text-white shadow-sm hover:bg-rose-700',
        ghost: 'text-quorum-muted hover:bg-quorum-elevated hover:text-quorum-ink',
      },
      size: {
        default: 'px-3.5 py-2',
        sm: 'px-2.5 py-1.5',
        lg: 'px-4 py-2.5 text-sm',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : 'button';
    return <Comp ref={ref} className={cn(buttonVariants({ variant, size, className }))} {...props} />;
  }
);
Button.displayName = 'Button';

export const Card = React.forwardRef<HTMLDivElement, React.HTMLAttributes<HTMLDivElement>>(
  ({ className, ...props }, ref) => (
    <div
      ref={ref}
      className={cn(
        'rounded-xl border border-quorum-border bg-quorum-surface text-quorum-ink shadow-card transition-colors',
        className
      )}
      {...props}
    />
  )
);
Card.displayName = 'Card';

export const Badge = React.forwardRef<
  HTMLSpanElement,
  React.HTMLAttributes<HTMLSpanElement> & {
    tone?: 'neutral' | 'navy' | 'gold' | 'success' | 'danger' | 'warn';
  }
>(({ className, tone = 'neutral', ...props }, ref) => {
  const toneCls =
    tone === 'navy'
      ? 'border-blue-200 bg-blue-50 text-blue-800 dark:border-zinc-700 dark:bg-zinc-800/80 dark:text-zinc-200'
      : tone === 'gold'
        ? 'border-amber-300/70 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200'
        : tone === 'success'
          ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-200'
          : tone === 'danger'
            ? 'border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-500/35 dark:bg-rose-950/60 dark:text-rose-200'
            : tone === 'warn'
              ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/60 dark:text-amber-200'
              : 'border-quorum-border bg-quorum-elevated text-quorum-muted';
  return (
    <span
      ref={ref}
      className={cn('inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium', toneCls, className)}
      {...props}
    />
  );
});
Badge.displayName = 'Badge';
