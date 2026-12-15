import * as React from 'react';
import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '../../lib/utils';

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 rounded-md text-xs font-semibold transition-colors disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'bg-quorum-navy text-white hover:bg-quorum-navyHover',
        outline: 'border border-quorum-border bg-white text-quorum-navy hover:bg-slate-50',
        gold: 'border border-quorum-goldBorder bg-quorum-goldSoft text-quorum-navy hover:bg-amber-100',
        destructive: 'border border-rose-300 bg-rose-600 text-white hover:bg-rose-700',
        ghost: 'text-quorum-muted hover:bg-slate-100 hover:text-quorum-navy',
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
      className={cn('rounded-xl border border-quorum-border bg-white shadow-sm', className)}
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
      ? 'border-quorum-navy/25 bg-quorum-navySoft text-quorum-navy'
      : tone === 'gold'
        ? 'border-quorum-goldBorder bg-quorum-goldSoft text-amber-900'
        : tone === 'success'
          ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
          : tone === 'danger'
            ? 'border-rose-200 bg-rose-50 text-rose-800'
            : tone === 'warn'
              ? 'border-amber-300 bg-amber-50 text-amber-900'
              : 'border-quorum-border bg-slate-50 text-quorum-muted';
  return (
    <span
      ref={ref}
      className={cn('inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium', toneCls, className)}
      {...props}
    />
  );
});
Badge.displayName = 'Badge';
