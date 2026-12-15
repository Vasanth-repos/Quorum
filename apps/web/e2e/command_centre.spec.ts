import { expect, test } from '@playwright/test';

const BACKEND_URL = 'http://127.0.0.1:8123';

test.describe('Quorum Supervisor & Glass-Box Command Centre — Phase 13 E2E', () => {
  test('role-aware access, overview DB metrics, React Flow execution graph, explicit approval workflow, proof ledger, observability panel & zero console/5xx errors', async ({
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
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
      if (res.status() === 401) serverErrors.push(`401 ${res.url()}`);
    });
    // Seed a real pending T2 workflow (#8841 damaged laptop) via customer portal endpoint
    const custLogin = await request.post(`${BACKEND_URL}/api/v1/auth/token`, {
      data: { username: 'priya.nair@example.invalid', password: 'QuorumDev!2026', tenant_id: 'sandbox-default' },
    });
    expect(custLogin.ok()).toBeTruthy();
    const custTok = (await custLogin.json()).access_token as string;

    const wfCreated = await request.post(`${BACKEND_URL}/api/v1/portal/cases`, {
      headers: { Authorization: `Bearer ${custTok}` },
      data: {
        order_id: '#8861',
        category: 'damaged_item',
        subject: 'Damaged Thunderbolt dock #8861 Command Centre E2E',
        message: 'My Thunderbolt dock from order #8861 arrived with a crushed USB-C port and bent chassis.',
        channel: 'web_form',
      },
    });
    expect(wfCreated.ok()).toBeTruthy();

    // 1. Support Agent sees read-only notice in Approvals & cannot see Chaos Switchboard
    await page.goto('/');
    await page.getByLabel(/Email address/i).fill('agent1@quorum.local');
    await page.getByLabel(/Password/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /Sign in/i }).click();

    await expect(page.getByText(/Quorum Glass-Box Command Centre/i)).toBeVisible();
    await expect(page.getByTestId('ops-ws-status')).toHaveText(/Ops Stream Live/i);
    await expect(page.getByRole('button', { name: /Chaos Switchboard/i })).toHaveCount(0);
    await page.getByRole('button', { name: /Approval Queue/i }).click();
    await expect(page.getByText(/read-only access to the approval queue/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /Approve Exact Action/i })).toHaveCount(0);
    await page.getByRole('button', { name: /Sign out/i }).click();

    // 2. Authorized Supervisor inspects Metrics, Inbox, React Flow Agent Graph, Approves #8841 & inspects Proof Ledger
    await page.getByLabel(/Email address/i).fill('supervisor1@quorum.local');
    await page.getByLabel(/Password/i).fill('QuorumDev!2026');
    await page.getByRole('button', { name: /Sign in/i }).click();

    await expect(page.getByRole('heading', { name: /Operations Overview/i })).toBeVisible();
    await expect(page.getByTestId('ops-metrics-grid')).toContainText(/Pending T2 Approvals|Pending Approvals/i);
    await expect(page.getByRole('button', { name: /Chaos Switchboard/i })).toHaveCount(0);

    // Ticket Inbox -> open Case & Agent Graph
    await page.getByRole('button', { name: /Ticket Inbox/i }).click();
    await page.getByRole('button', { name: /Damaged Thunderbolt dock #8861 Command Centre E2E/i }).first().click();
    await expect(page.getByTestId('react-flow-graph')).toBeVisible();
    await expect(page.getByText(/1\. Intake Agent/i)).toBeVisible();
    await expect(page.getByText(/Approval Gate \(T2\)/i)).toBeVisible();

    // Explicit Approval Queue review (cannot approve without explicit confirmation checkbox)
    await page.getByRole('button', { name: /Approval Queue/i }).click();
    const approveBtn = page.getByRole('button', { name: /Approve Exact Action/i }).first();
    await expect(approveBtn).toBeDisabled();

    await page.getByRole('checkbox', { name: /I explicitly reviewed action/i }).first().check();
    await page.getByPlaceholder(/Required review rationale note/i).first().fill('Reviewed damaged Thunderbolt dock evidence');
    await expect(approveBtn).toBeEnabled();
    await approveBtn.click();

    // Verify Proof Ledger displays verified receipt + Verify Chain succeeds
    await page.getByRole('button', { name: /Proof Ledger/i }).click();
    await expect(page.getByText(/RCP-/).first()).toBeVisible();
    await page.getByRole('button', { name: /Verify Chain/i }).click();
    await expect(page.getByTestId('ledger-integrity-card')).toContainText(/VALID/i);

    // Check Policy Governance & MCP Tool History
    await page.getByRole('button', { name: /MCP Tool History/i }).click();
    await expect(page.getByText(/oms_create_replacement_request/i).first()).toBeVisible();

    await page.getByRole('button', { name: /Policy Governance/i }).click();
    await expect(page.getByText(/Versioned Policy Pack Governance/i)).toBeVisible();

    // Check Observability & Health panel renders Prometheus/Langfuse/Budget telemetry cleanly
    await page.getByRole('button', { name: /Observability & Health/i }).click();
    await expect(page.getByTestId('ops-observability-panel')).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
