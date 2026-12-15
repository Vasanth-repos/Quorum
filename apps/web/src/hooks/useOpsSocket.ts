import { useCallback, useEffect, useRef, useState } from 'react';
import type { OpsWebSocketEvent } from '@quorum/contracts';
import { buildOpsWebSocketUrl } from '../api/client';
import type { SocketConnectionState } from './usePortalSocket';

interface UseOpsSocketOptions {
  token: string | null;
  enabled: boolean;
  onOpsEvent: (event: OpsWebSocketEvent) => void;
  onReconcile: () => void;
}

export function useOpsSocket({ token, enabled, onOpsEvent, onReconcile }: UseOpsSocketOptions) {
  const [connectionState, setConnectionState] = useState<SocketConnectionState>(() =>
    token && enabled
      ? typeof navigator !== 'undefined' && !navigator.onLine
        ? 'offline'
        : 'connecting'
      : 'disconnected'
  );

  const onOpsEventRef = useRef(onOpsEvent);
  const onReconcileRef = useRef(onReconcile);
  onOpsEventRef.current = onOpsEvent;
  onReconcileRef.current = onReconcile;

  const wsRef = useRef<WebSocket | null>(null);
  const retryCountRef = useRef(0);
  const retryTimerRef = useRef<number | null>(null);
  const heartbeatTimerRef = useRef<number | null>(null);
  const hadConnectedRef = useRef(false);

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
    if (!token || !enabled) {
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

    setConnectionState(hadConnectedRef.current ? 'reconnecting' : 'connecting');

    let ws: WebSocket;
    try {
      ws = new WebSocket(buildOpsWebSocketUrl(token));
    } catch {
      setConnectionState('reconnecting');
      return;
    }
    wsRef.current = ws;

    ws.onopen = () => {
      const reconnected = hadConnectedRef.current;
      hadConnectedRef.current = true;
      retryCountRef.current = 0;
      setConnectionState('connected');
      heartbeatTimerRef.current = window.setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: 'ping' }));
        }
      }, 25000);
      if (reconnected) {
        onReconcileRef.current();
      }
    };

    ws.onmessage = (msg) => {
      try {
        const evt = JSON.parse(String(msg.data)) as OpsWebSocketEvent;
        if (evt.type === 'ops_event') {
          onOpsEventRef.current(evt);
        }
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      clearTimers();
      if (!token || !enabled) {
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
  }, [clearTimers, enabled, token]);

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
    reconnectNow: () => {
      retryCountRef.current = 0;
      connect();
      onReconcileRef.current();
    },
  };
}
