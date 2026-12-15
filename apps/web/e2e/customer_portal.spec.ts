import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';

const BACKEND_URL = 'http://127.0.0.1:8123';
const OUTBOX_FILE = path.resolve(process.cwd(), 'e2e', '.tmp', 'otp_outbox.json');

test.describe('Quorum Customer Support Portal — Real End-to-End Customer Journeys', () => {
  test('damaged-product journey: login, OTP verification, order selection, clarification + PNG upload, approval pending, WebSocket update & verified replacement receipt, feedback & reopen', async ({
    page,
    request,
    context,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        consoleErrors.push(msg.text());
      }
    });
    page.on('response', (res) => {
      if (res.status() >= 500) {
        serverErrors.push(`${res.status()} ${res.url()}`);
      }
    });

    await page.goto('/');

    // 1. Authentication screen & contrast/form labels
    await expect(page.getByRole('heading', { name: /Sign in to your account/i })).toBeVisible();
    await page.getByLabel(/Email address/i).fill('priya.nair@example.invalid');
    await page.getByLabel(/Password/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /Sign in/i }).click();

    // 2. Customer Home & WebSocket Live indicator
    await expect(page.getByRole('heading', { name: /Welcome back, Priya Nair/i })).toBeVisible();
    await expect(page.getByTestId('ws-status')).toHaveText(/Live updates/i);
    await expect(page.getByRole('heading', { name: 'Order #8841' })).toBeVisible();

    // 3. OTP Verification via Account & Security tab
    await page.getByRole('button', { name: /Account & Security/i }).click();
    await expect(page.getByRole('heading', { name: /Account & Identity Verification/i })).toBeVisible();
    await page.getByRole('button', { name: /Send Code/i }).click();
    await expect(page.getByLabel(/Code sent to/i)).toBeVisible();

    const otpRaw = fs.readFileSync(OUTBOX_FILE, 'utf-8');
    const otpPayload = JSON.parse(otpRaw) as { otp_code: string };
    await page.getByLabel(/Code sent to/i).fill(otpPayload.otp_code);
    await page.getByRole('button', { name: /Verify OTP/i }).click();
    await expect(page.getByText(/Identity verified for sensitive account/i)).toBeVisible();

    // 4. Order selection & Damaged-Product case submission (brief message -> triggers Clarification)
    await page.getByRole('button', { name: /New Request/i }).click();
    await expect(page.getByRole('heading', { name: /Submit a Support Request/i })).toBeVisible();
    await page.locator('input[name="selected_order"][value="#8841"]').check();
    await page.getByLabel(/Subject/i).fill('Laptop order #8841 arrived damaged');
    await page
      .getByLabel(/Describe what happened/i)
      .fill('My laptop from order #8841 arrived damaged and I need a replacement.');
    await page.getByRole('button', { name: /Submit Support Case/i }).click();

    // 5. Clarification Gate + Secure Attachment Upload + Clarification Response
    await expect(page.getByTestId('case-status-badge')).toHaveText(/Clarification Needed/i);
    await expect(page.getByTestId('clarification-card')).toBeVisible();

    const pngHeader = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x4f, 0x4b]);
    await page.locator('[data-testid="clarification-card"] input[type="file"]').setInputFiles({
      name: 'damage-screen.png',
      mimeType: 'image/png',
      buffer: pngHeader,
    });
    await expect(page.getByText(/Uploaded damage-screen.png \(scan status: CLEAN\)/i)).toBeVisible();

    await page
      .getByLabel(/Your response/i)
      .fill('The laptop screen is cracked and hinge is bent as shown in the uploaded photo.');
    await page.getByRole('button', { name: /Submit Clarification/i }).click();

    // 6. Approval-Pending view (strictly customer-safe; zero credential_token/proposed_plan leaks)
    await expect(page.getByTestId('case-status-badge')).toHaveText(/Approval Pending/i);
    await expect(page.getByTestId('approval-pending-banner')).toBeVisible();
    const pageHtml = await page.content();
    expect(pageHtml).not.toContain('credential_token');
    expect(pageHtml).not.toContain('proposed_plan');

    // 7. Authorized Supervisor approves & resumes the workflow via Quorum API (human operator side)
    const supLogin = await request.post(`${BACKEND_URL}/api/v1/auth/token`, {
      data: { username: 'supervisor1@quorum.local', password: 'QuorumDev!2026', tenant_id: 'sandbox-default' },
    });
    expect(supLogin.ok()).toBeTruthy();
    const supToken = (await supLogin.json()).access_token as string;

    const wfList = await request.get(`${BACKEND_URL}/api/v1/workflows`, {
      headers: { Authorization: `Bearer ${supToken}` },
    });
    expect(wfList.ok()).toBeTruthy();
    const wfItems = (await wfList.json()).items as Array<{ workflow_id: string; approvals: { approval_id?: string } }>;
    const targetWf = wfItems[0];
    const approvalId = targetWf.approvals.approval_id!;

    const appRes = await request.post(`${BACKEND_URL}/api/v1/approvals/${approvalId}/approve`, {
      headers: { Authorization: `Bearer ${supToken}` },
      data: { note: 'Verified damaged laptop replacement evidence in Playwright E2E' },
    });
    expect(appRes.ok()).toBeTruthy();
    let cred = (await appRes.json()).issued_credential_token as string | null;

    if (!cred) {
      const admLogin = await request.post(`${BACKEND_URL}/api/v1/auth/token`, {
        data: { username: 'admin1@quorum.local', password: 'QuorumDev!2026', tenant_id: 'sandbox-default' },
      });
      const admToken = (await admLogin.json()).access_token as string;
      const appRes2 = await request.post(`${BACKEND_URL}/api/v1/approvals/${approvalId}/approve`, {
        headers: { Authorization: `Bearer ${admToken}` },
        data: { note: 'Second approval in Playwright E2E' },
      });
      cred = (await appRes2.json()).issued_credential_token as string;
    }

    const resumeRes = await request.post(`${BACKEND_URL}/api/v1/workflows/${targetWf.workflow_id}/resume`, {
      headers: { Authorization: `Bearer ${supToken}` },
      data: {
        resume_type: 'human_approval',
        approved: true,
        approval_id: approvalId,
        credential_token: cred,
      },
    });
    expect(resumeRes.ok()).toBeTruthy();

    // 8. Browser receives WebSocket case_updated -> automatically reconciles to Verified & Resolved + Proof Receipt!
    await expect(page.getByTestId('case-status-badge')).toHaveText(/Verified & Resolved/i);
    await expect(page.getByTestId('verified-actions-card')).toBeVisible();
    await expect(page.getByTestId('proof-receipt-card')).toBeVisible();
    await expect(page.getByTestId('proof-receipt-card')).toContainText(/RCP-/);
    await expect(page.getByTestId('verified-actions-card')).toContainText(/REP-/);
    await expect(page.getByTestId('live-timeline-card')).toBeVisible();

    // 9. Feedback submission & Case Reopening
    await page.getByLabel(/Optional comment/i).fill('Replacement verification was quick and clear.');
    await page.getByRole('button', { name: /Submit Feedback/i }).click();
    await expect(page.getByTestId('submitted-feedback')).toContainText('5/5');

    await page.getByRole('button', { name: /Reopen case/i }).click();
    await page.getByLabel(/Why are you reopening this case\?/i).fill('Checking courier pickup schedule for damaged unit.');
    await page.getByRole('button', { name: /Confirm Reopen Case/i }).click();
    await expect(page.getByText(/Reopened \(\d+\)/i)).toBeVisible();

    // 10. Ticket History navigation & Responsive Viewport + Offline/Reconnect state check
    await page.getByRole('button', { name: /My Cases/i }).click();
    await expect(page.getByRole('heading', { name: /Support Case History/i })).toBeVisible();
    await expect(page.getByText(/Laptop order #8841 arrived damaged/i).first()).toBeVisible();

    await page.setViewportSize({ width: 390, height: 844 });
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(mobileOverflow).toBeLessThanOrEqual(4);
    await page.setViewportSize({ width: 1280, height: 800 });

    // Assert zero runtime/console/5xx errors across the entire online journey before intentionally triggering offline mode
    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);

    await context.setOffline(true);
    await expect(page.getByText(/You appear offline/i)).toBeVisible();
    await context.setOffline(false);
    await expect(page.getByText(/You appear offline/i)).toBeHidden();
  });
});
