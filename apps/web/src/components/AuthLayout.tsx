import type { ReactNode } from 'react';

interface AuthLayoutProps {
  children: ReactNode;
}

export function AuthLayout({ children }: AuthLayoutProps) {
  return (
    <div
      className="quorum-auth-screen flex min-h-screen flex-col items-center justify-center px-4 py-8 sm:px-6"
      style={{
        backgroundColor: 'var(--q-auth-bg, #F2F4F8)',
        color: 'var(--q-auth-navy, #14202E)',
        fontFamily: "var(--q-auth-font, 'Montserrat', Arial, sans-serif)",
      }}
    >
      <div className="w-full max-w-[440px] space-y-5">
        <div className="flex flex-col items-center justify-center text-center">
          <div className="inline-flex items-center gap-3">
            <span
              className="flex h-11 w-11 items-center justify-center rounded-[10px] text-xl font-extrabold tracking-tight shadow-sm"
              style={{
                backgroundColor: 'var(--q-auth-navy, #14202E)',
                color: 'var(--q-auth-gold, #E3B94E)',
              }}
              aria-hidden="true"
            >
              Q
            </span>
            <span
              className="text-2xl font-extrabold tracking-[0.14em]"
              style={{ color: 'var(--q-auth-navy, #14202E)' }}
            >
              QUORUM
            </span>
          </div>
        </div>

        {children}
      </div>
    </div>
  );
}
