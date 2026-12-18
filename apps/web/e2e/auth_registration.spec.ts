import { expect, test } from '@playwright/test';

test.describe('Quorum Auth Redesign — Registration, Login Flows, Role Guard & Try Demo', () => {
  test('all auth flows work cleanly: 360px responsive, register, wrong password, forgot password, role redirects, protected guard, demo Customer/Supervisor only & Admin login', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    const uniqueEmail = `sam.taylor.${Date.now()}@example.com`;

    // 1. Login screen layout + 360px responsiveness + zero left marketing panel + Try Demo (2 roles only)
    await page.setViewportSize({ width: 360, height: 780 });
    await page.goto('/login');
    await expect(page.getByText('QUORUM', { exact: true })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'Sign in' })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'Create account' })).toBeVisible();
    await expect(page.getByText(/Customer support that actually resolves/i)).toHaveCount(0);

    await expect(page.getByTestId('try-demo-panel')).toBeVisible();
    await expect(page.getByTestId('try-demo-customer')).toBeVisible();
    await expect(page.getByTestId('try-demo-supervisor')).toBeVisible();
    await expect(page.getByTestId('try-demo-tenant_admin')).toHaveCount(0);

    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth
    );
    expect(mobileOverflow).toBeLessThanOrEqual(4);
    await page.setViewportSize({ width: 1280, height: 800 });

    // 2. Wrong password returns generic error alert above submit button
    await page.getByLabel(/Email address/i).fill('priya.nair@example.invalid');
    await page.getByLabel(/^Password$/i).fill('WrongPassword!999');
    await page.getByRole('button', { name: /^Sign in$/i }).click();
    await expect(page.getByRole('alert').last()).toContainText(/Invalid email or password/i);

    // 3. Forgot password opens inline form and always returns neutral message
    await page.getByRole('button', { name: /Forgot password\?/i }).click();
    await page.getByLabel(/Email address/i).fill('nonexistent.user@example.com');
    await page.getByRole('button', { name: /Send reset link/i }).click();
    await expect(page.getByRole('status')).toContainText(/If this email exists, we sent a reset link/i);
    await page.getByRole('button', { name: /Back to sign in/i }).click();

    // 4. Deep link ?mode=signup opens Create account tab, registers Customer & redirects to /portal
    await page.goto('/login?mode=signup');
    await expect(page.getByRole('heading', { name: /Create your customer account/i })).toBeVisible();

    await page.getByLabel(/Full Name/i).fill('Sam Taylor');
    await page.getByLabel(/^Email$/i).fill(uniqueEmail);
    await page.getByLabel(/^Password$/i).fill('QuorumUser!2026');
    await page.getByLabel(/Confirm Password/i).fill('QuorumUser!2026');
    await page.getByRole('button', { name: /^Create account$/i }).click();

    await expect(page).toHaveURL(/\/portal$/);
    await expect(page.getByRole('heading', { name: /Welcome back, Sam\./i })).toBeVisible();

    // 5. Logged-in customer visiting /login or /supervisor is redirected cleanly back to /portal
    await page.goto('/login');
    await expect(page).toHaveURL(/\/portal$/);
    await page.goto('/supervisor');
    await expect(page).toHaveURL(/\/portal$/);
    await expect(page.getByRole('heading', { name: /Operations Overview/i })).toHaveCount(0);

    // 6. Logout returns to /login & duplicate email registration is rejected cleanly (409)
    await page.getByRole('button', { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await page.getByRole('tab', { name: 'Create account' }).click();
    await page.getByLabel(/Full Name/i).fill('Sam Duplicate');
    await page.getByLabel(/^Email$/i).fill(uniqueEmail);
    await page.getByLabel(/^Password$/i).fill('QuorumUser!2026');
    await page.getByLabel(/Confirm Password/i).fill('QuorumUser!2026');
    await page.getByRole('button', { name: /^Create account$/i }).click();
    await expect(page.getByRole('alert').last()).toContainText(/already exists/i);

    // 7. Customer Demo button -> /portal
    await page.getByTestId('try-demo-customer').click();
    await expect(page).toHaveURL(/\/portal$/);
    await expect(page.getByRole('heading', { name: /Welcome back, Priya\./i })).toBeVisible();
    await page.getByRole('button', { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    // 8. Supervisor Demo button -> /supervisor
    await page.getByTestId('try-demo-supervisor').click();
    await expect(page).toHaveURL(/\/supervisor$/);
    await expect(page.getByRole('heading', { name: /Operations Overview/i })).toBeVisible();
    await page.getByRole('button', { name: /Sign out/i }).click();

    // 9. Admin real credential login -> /command-centre
    await page.getByLabel(/Email address/i).fill('admin1@quorum.local');
    await page.getByLabel(/^Password$/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /^Sign in$/i }).click();
    await expect(page).toHaveURL(/\/command-centre$/);
    await expect(page.getByText(/Quorum Glass-Box Command Centre/i)).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(
      consoleErrors.filter((m) => !m.includes('status of 401') && !m.includes('status of 409'))
    ).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
