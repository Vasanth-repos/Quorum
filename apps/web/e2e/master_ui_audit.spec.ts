import { expect, test } from '@playwright/test';

const BACKEND_URL = 'http://127.0.0.1:8123';

test.describe('Quorum Enterprise UI, Dual Approval, Theme Persistence & Responsive Audit', () => {
  test('centered auth hides dev passwords & Admin demo button, portal light/dark persists across refresh, dual-approver refund UI, glass-box tabs & multi-viewport responsiveness', async ({
    page,
    request,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (res) => {
      if (res.status() >= 500 || res.status() === 403) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    // 1. Auth screen redesign: centered QUORUM, zero passwords in DOM, Try Demo Customer + Supervisor only
    await page.goto('/login');
    await expect(page.getByText('QUORUM', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: /Forgot password\?/i })).toBeVisible();
    await expect(page.getByText(/QuorumDev!2026/i)).toHaveCount(0);
    await expect(page.getByTestId('try-demo-customer')).toBeVisible();
    await expect(page.getByTestId('try-demo-supervisor')).toBeVisible();
    await expect(page.getByTestId('try-demo-tenant_admin')).toHaveCount(0);

    // 2. Customer sign-in & Light/Dark persistence across reload
    await page.getByLabel(/Email address/i).fill('priya.nair@example.invalid');
    await page.getByLabel(/^Password$/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /^Sign in$/i }).click();

    await expect(page).toHaveURL(/\/portal$/);
    await expect(page.getByRole('heading', { name: /Welcome back, Priya/i })).toBeVisible();
    await expect(page.getByText(/Active Cases/i)).toBeVisible();
    await expect(page.getByText(/Awaiting Your Response/i)).toBeVisible();
    await expect(page.getByText(/Resolved Cases/i)).toBeVisible();

    const isDarkInitially = await page.evaluate(() => document.documentElement.classList.contains('dark'));
    expect(isDarkInitially).toBe(false);

    await page.getByTestId('theme-btn-dark').click();
    await expect
      .poll(() => page.evaluate(() => document.documentElement.classList.contains('dark')))
      .toBe(true);
    await page.reload();
    await expect(page).toHaveURL(/\/portal$/);
    await expect
      .poll(() => page.evaluate(() => document.documentElement.classList.contains('dark')))
      .toBe(true);

    await page.getByRole('button', { name: /^Orders$/i }).click();
    await expect(page.getByText('#8841').first()).toBeVisible();
    await expect(page.getByText('#8861').first()).toBeVisible();

    await page.getByRole('button', { name: 'Notifications' }).click();
    await expect(page.getByRole('dialog', { name: 'Case notifications' })).toBeVisible();
    await expect(page.getByText(/Recent Case Activity/i)).toBeVisible();
    await page.getByRole('button', { name: 'Close' }).click();

    // Tablet & Mobile responsive checks on Customer Portal
    for (const vp of [
      { width: 768, height: 1024 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(vp);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow).toBeLessThanOrEqual(4);
    }
    await page.setViewportSize({ width: 1280, height: 800 });

    // 3. Create high-value INR 14,900 refund (#8861) to verify T2 dual-approval UI & distinct approver block
    const custAuth = await request.post(`${BACKEND_URL}/api/v1/auth/token`, {
      data: { username: 'priya.nair@example.invalid', password: 'QuorumDev!2026', tenant_id: 'sandbox-default' },
    });
    expect(custAuth.ok()).toBeTruthy();
    const custTok = (await custAuth.json()).access_token as string;

    const refundCreate = await request.post(`${BACKEND_URL}/api/v1/portal/cases`, {
      headers: { Authorization: `Bearer ${custTok}` },
      data: {
        order_id: '#8861',
        category: 'refund',
        subject: 'Refund request INR 14900 for ThunderDock TB4 Pro',
        message:
          'I need a full refund of 14900 for order #8861 ThunderDock TB4 Pro because the display output port fails intermittently.',
        channel: 'web_form',
      },
    });
    expect(refundCreate.ok()).toBeTruthy();
    const refundCase = await refundCreate.json();

    // Sign out customer & sign in as Finance Approver 1
    await page.getByRole('button', { name: /Sign out/i }).click();
    await page.getByLabel(/Email address/i).fill('finance1@quorum.local');
    await page.getByLabel(/^Password$/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /^Sign in$/i }).click();

    await page.getByRole('button', { name: /Approval Queue/i }).click();
    const fin1Auth = await request.post(`${BACKEND_URL}/api/v1/auth/token`, {
      data: { username: 'finance1@quorum.local', password: 'QuorumDev!2026', tenant_id: 'sandbox-default' },
    });
    expect(fin1Auth.ok()).toBeTruthy();
    const fin1Headers = { Authorization: `Bearer ${(await fin1Auth.json()).access_token as string}` };
    const wfRes = await request.get(`${BACKEND_URL}/api/v1/workflows/${refundCase.workflow_id}`, {
      headers: fin1Headers,
    });
    const wfJson = await wfRes.json();
    const approvalId = wfJson.approvals.approval_id as string;

    const approvalCard = page.getByTestId(`approval-card-${approvalId}`);
    await expect(approvalCard).toBeVisible();
    await expect(approvalCard).toContainText(/Dual-Control T2 Approval Chain/i);
    await expect(approvalCard).toContainText(/First Approver/i);
    await expect(approvalCard).toContainText(/Second Approver/i);

    await approvalCard.getByRole('checkbox', { name: /I explicitly reviewed action/i }).check();
    await approvalCard.getByPlaceholder(/Required review rationale note/i).fill('First finance sign-off verified');
    await approvalCard.getByRole('button', { name: /Approve Exact Action/i }).click();

    await expect(approvalCard).toContainText(/PARTIALLY_APPROVED/i);
    await expect(approvalCard).toContainText(/USR-FIN-1/);
    await expect(approvalCard).toContainText(/Pending distinct co-signer/i);

    await approvalCard.getByRole('checkbox', { name: /I explicitly reviewed action/i }).check();
    await approvalCard.getByPlaceholder(/Required review rationale note/i).fill('Attempt same approver co-sign');
    const [conflictRes] = await Promise.all([
      page.waitForResponse((r) => r.url().includes('/review-and-decide') && r.request().method() === 'POST'),
      approvalCard.getByRole('button', { name: /Approve Exact Action/i }).click(),
    ]);
    expect(conflictRes.status()).toBe(409);
    await expect(page.getByRole('alert')).toBeVisible();

    // Switch to Finance Approver 2 (distinct human) to complete T2 dual approval in the UI
    await page.getByRole('button', { name: /Sign out/i }).click();
    await page.getByLabel(/Email address/i).fill('finance2@quorum.local');
    await page.getByLabel(/^Password$/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /^Sign in$/i }).click();

    await page.getByRole('button', { name: /Approval Queue/i }).click();
    const cardFin2 = page.getByTestId(`approval-card-${approvalId}`);
    await expect(cardFin2).toContainText(/USR-FIN-1/);
    await expect(cardFin2).toContainText(/PARTIALLY_APPROVED/i);
    await cardFin2.getByRole('checkbox', { name: /I explicitly reviewed action/i }).check();
    await cardFin2.getByPlaceholder(/Required review rationale note/i).fill('Second finance co-sign confirmed');
    await cardFin2.getByRole('button', { name: /Approve Exact Action/i }).click();
    await expect(cardFin2).toContainText(/APPROVED/);
    await expect(cardFin2).toContainText(/USR-FIN-2/);

    // Switch back to Light Mode inside Command Centre
    await page.getByTestId('theme-btn-light').click();
    await expect
      .poll(() => page.evaluate(() => document.documentElement.classList.contains('dark')))
      .toBe(false);

    // 4. Tenant Admin inspects all 4 Glass-Box horizontal tabs: Execution Graph, Chaos Switchboard, Audit Chain, System Health
    await page.getByRole('button', { name: /Sign out/i }).click();
    await page.getByLabel(/Email address/i).fill('admin1@quorum.local');
    await page.getByLabel(/^Password$/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /^Sign in$/i }).click();

    await expect(page).toHaveURL(/\/command-centre$/);
    await page.getByRole('button', { name: /Case & Agent Graph/i }).click();
    await expect(page.getByRole('tab', { name: 'Execution Graph' })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'Chaos Switchboard' })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'Audit Chain' })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'System Health' })).toBeVisible();

    await page.getByRole('tab', { name: 'Chaos Switchboard' }).click();
    await expect(page.getByText(/Staging-Only Chaos Switchboard|Chaos Fault Injection Disabled/i)).toBeVisible();
    await page.getByRole('tab', { name: 'Audit Chain' }).click();
    await expect(page.getByText(/Resolution Proof Ledger/i)).toBeVisible();
    await page.getByRole('tab', { name: 'System Health' }).click();
    await expect(page.getByTestId('ops-observability-panel')).toBeVisible();

    expect(serverErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
    expect(consoleErrors.filter((m) => !m.includes('status of 409'))).toEqual([]);
  });
});
