import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import App from './App';

describe('Quorum Foundation App', () => {
  it('renders live dependency status from API without hardcoded success states', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/system/info')) {
        return new Response(
          JSON.stringify({
            service: 'quorum-api',
            version: '0.1.0',
            environment: 'test',
            api_prefix: '/api/v1',
            contracts_version: '0.1.0',
            python_version: '3.13.9',
            platform: 'test',
          }),
          { status: 200 }
        );
      }
      if (url.endsWith('/api/v1/system/dependencies')) {
        return new Response(
          JSON.stringify([
            { name: 'database', status: 'up', latency_ms: 1.2 },
            { name: 'redis', status: 'down', latency_ms: 0.4, detail: 'Connection refused' },
          ]),
          { status: 200 }
        );
      }
      if (url.endsWith('/api/v1/system/policies')) {
        return new Response(
          JSON.stringify({
            policy_pack: 'quorum-demo',
            version: '2026.12-demo',
            rule_count: 6,
            rule_ids: ['4.2-damaged-item-replacement'],
          }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 404 });
    });

    vi.stubGlobal('fetch', fetchMock);
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText('quorum-api v0.1.0')).toBeInTheDocument();
    });
    expect(screen.getByText('1 / 2 Up')).toBeInTheDocument();
    expect(screen.getByText('Connection refused')).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
