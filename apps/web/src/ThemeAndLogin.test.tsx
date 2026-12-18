import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { authApi } from './api/client';
import { ThemeProvider } from './hooks/useTheme';

describe('Quorum Auth Redesign, Validation & Role Routing', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, '', '/login');
    document.documentElement.classList.remove('dark');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('switches segmented tabs cleanly, toggles password visibility, validates inline & focuses first invalid field', async () => {
    render(
      <ThemeProvider>
        <App />
      </ThemeProvider>
    );

    expect(screen.getByRole('heading', { name: /Sign in to your account/i })).toBeInTheDocument();
    expect(screen.queryByText(/QuorumDev!2026/i)).not.toBeInTheDocument();

    // Empty login submit moves focus to email and renders inline validation error
    fireEvent.click(screen.getByRole('button', { name: /^Sign in$/i }));
    expect(screen.getByText(/Email address is required\./i)).toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByLabelText(/Email address/i));

    // Show/hide password toggle changes input type cleanly
    const loginPwInput = screen.getByLabelText(/^Password$/i) as HTMLInputElement;
    expect(loginPwInput.type).toBe('password');
    fireEvent.click(screen.getByRole('button', { name: /Reveal passphrase/i }));
    expect(loginPwInput.type).toBe('text');

    // Tenant persistence in sessionStorage
    fireEvent.change(screen.getByLabelText(/Workspace tenant/i), { target: { value: 'tenant-beta' } });
    expect(window.sessionStorage.getItem('quorum_portal_tenant_id')).toBe('tenant-beta');

    // Switch tab to Create account without page reload & verify URL + sessionStorage tab memory
    fireEvent.click(screen.getByRole('tab', { name: /Create account/i }));
    expect(screen.getByRole('heading', { name: /Create your customer account/i })).toBeInTheDocument();
    expect(window.location.pathname).toBe('/register');
    expect(window.sessionStorage.getItem('quorum_auth_tab')).toBe('register');

    // Password mismatch validation on Create account
    fireEvent.change(screen.getByLabelText(/Full Name/i), { target: { value: 'Alex Rivera' } });
    fireEvent.change(screen.getByLabelText(/^Email$/i), { target: { value: 'alex@example.com' } });
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'StrongPass!99' } });
    fireEvent.change(screen.getByLabelText(/Confirm Password/i), { target: { value: 'Mismatch!99' } });
    fireEvent.click(screen.getByRole('button', { name: /^Create account$/i }));
    expect(screen.getByText(/Passwords do not match\./i)).toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByLabelText(/Confirm Password/i));
  });

  it('redirects authenticated users by role (/portal, /supervisor, /command-centre) cleanly', async () => {
    vi.spyOn(authApi, 'getDemoOptions').mockResolvedValue({
      enabled: true,
      forgot_password_configured: false,
      forgot_password_notice: 'Configured stub',
      roles: [
        { role: 'customer', label: 'Customer', description: 'Portal', tenant_id: 'sandbox-default' },
        { role: 'supervisor', label: 'Supervisor', description: 'Ops', tenant_id: 'sandbox-default' },
      ],
    });
    vi.spyOn(authApi, 'listTenants').mockResolvedValue([
      { tenant_id: 'sandbox-default', name: 'Quorum Sandbox Primary' },
    ]);

    for (const [role, expectedPath] of [
      ['customer', '/portal'],
      ['supervisor', '/supervisor'],
      ['tenant_admin', '/command-centre'],
    ] as const) {
      window.sessionStorage.clear();
      window.history.replaceState(null, '', '/login');
      vi.spyOn(authApi, 'login').mockResolvedValue({
        access_token: 'tok-test',
        id_token: 'id-test',
        refresh_token: '',
        token_type: 'Bearer',
        expires_in: 3600,
        tenant_id: 'sandbox-default',
        role,
        user_id: 'USR-1',
      });
      vi.spyOn(authApi, 'me').mockResolvedValue({
        user_id: 'USR-1',
        subject: 'sub-1',
        tenant_id: 'sandbox-default',
        role,
        email: `${role}@example.com`,
        customer_id: role === 'customer' ? 'CUST-1001' : null,
        permissions: role === 'customer' ? [] : ['ticketing:read', 'audit:read'],
      });

      const { unmount } = render(
        <ThemeProvider>
          <App />
        </ThemeProvider>
      );

      fireEvent.change(screen.getByLabelText(/Email address/i), { target: { value: `${role}@example.com` } });
      fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'QuorumDev!2026' } });
      fireEvent.click(screen.getByRole('button', { name: /^Sign in$/i }));

      await waitFor(() => {
        expect(window.location.pathname).toBe(expectedPath);
      });
      unmount();
    }
  });
});
