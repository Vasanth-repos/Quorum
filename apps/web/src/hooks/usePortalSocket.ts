import { useCallback, useEffect, useRef, useState } from 'react';
import type { PortalWebSocketEvent } from '@quorum/contracts';
import { buildPortalWebSocketUrl } from '../api/client';

export type SocketConnectionState = 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | 'offline';

interface UsePortalSocketOptions {
  token: string | null;
  onCaseUpdated: (event: PortalWebSocketEvent) => void;
  onReconcile: () => void;
}

export function usePortalSocket({ token, onCaseUpdated, onReconcile }: UsePortalSocketOptions) {
  const [connectionState, setConnectionState] = useState<SocketConnectionState>(() =>
    token ? (typeof navigator !== 'undefined' && !navigator.onLine ? 'offline' : 'connecting') : 'disconnected'
  );
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);

  const onCaseUpdatedRef = useRef(onCaseUpdated);
  const onReconcileRef = useRef(onReconcile);
  onCaseUpdatedRef.current = onCaseUpdated;
  onReconcileRef.current = onReconcile;

  const wsRef = useRef<WebSocket | null>(null);
  const retryCountRef = useRef(0);
  const retryTimerRef = useRef<number | null>(null);
  const heartbeatTimerRef = useRef<number | null>(null);
  const hadPreviousConnectionRef = useRef(false);

  const clearTimers = useCallback(() => {
    if (retryTimerRef.current !== null) {
      window.clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    if (heartbeatTimerRef.current !== null) {
      window.clearInterval(heartbeatTimerRef.current);
      heartbeatTimerRef.current = null;
    }
  }, []);

  const connect = useCallback(() => {
    if (!token) {
      setConnectionState('disconnected');
      return;
    }
    if (typeof navigator !== 'undefined' && !navigator.onLine) {
      setConnectionState('offline');
      return;
    }

    clearTimers();
    if (wsRef.current && wsRef.current.readyState <= WebSocket.OPEN) {
      wsRef.current.close();
    }

    setConnectionState(hadPreviousConnectionRef.current ? 'reconnecting' : 'connecting');

    let ws: WebSocket;
    try {
      ws = new WebSocket(buildPortalWebSocketUrl(token));
    } catch {
      setConnectionState('reconnecting');
      return;
    }
    wsRef.current = ws;

    ws.onopen = () => {
      const reconnected = hadPreviousConnectionRef.current;
      hadPreviousConnectionRef.current = true;
      retryCountRef.current = 0;
      setConnectionState('connected');
      setLastSyncedAt(new Date().toISOString());

      heartbeatTimerRef.current = window.setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'ping' }));
        }
      }, 25000);

      // Reconcile HTTP state automatically whenever connection restores after a drop
      if (reconnected) {
        onReconcileRef.current();
      }
    };

    ws.onmessage = (msg) => {
      try {
        const evt = JSON.parse(String(msg.data)) as PortalWebSocketEvent;
        setLastSyncedAt(evt.timestamp || new Date().toISOString());
        if (evt.type === 'case_updated') {
          onCaseUpdatedRef.current(evt);
        }
      } catch {
        // Ignore malformed frames
      }
    };

    ws.onclose = () => {
      clearTimers();
      if (!token) {
        setConnectionState('disconnected');
        return;
      }
      if (typeof navigator !== 'undefined' && !navigator.onLine) {
        setConnectionState('offline');
        return;
      }
      setConnectionState('reconnecting');
      const delayMs = Math.min(15000, 1000 * 2 ** retryCountRef.current);
      retryCountRef.current += 1;
      retryTimerRef.current = window.setTimeout(() => {
        connect();
      }, delayMs);
    };
  }, [clearTimers, token]);

  useEffect(() => {
    connect();

    const handleOnline = () => {
      connect();
      onReconcileRef.current();
    };
    const handleOffline = () => {
      clearTimers();
      setConnectionState('offline');
    };

    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);

    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
      clearTimers();
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close();
      }
    };
  }, [clearTimers, connect]);

  return {
    connectionState,
    lastSyncedAt,
    reconnectNow: () => {
      retryCountRef.current = 0;
      connect();
      onReconcileRef.current();
    },
  };
}
