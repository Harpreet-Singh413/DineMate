import type {
  HealthResponse,
  MenuResponse,
  SendMessageResponse,
  Session,
} from './types';

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? '';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) {
        message = body.detail;
      }
    } catch {
      // Keep fallback status message
    }
    throw new Error(message);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function getHealth(): Promise<HealthResponse> {
  return request<HealthResponse>('/api/health');
}

export function getMenu(): Promise<MenuResponse> {
  return request<MenuResponse>('/api/menu');
}

export function resetMenu(): Promise<MenuResponse> {
  return request<MenuResponse>('/api/menu/reset', { method: 'POST' });
}

export function listSessions(): Promise<Session[]> {
  return request<Session[]>('/api/sessions');
}

export function createSession(tableLabel?: string): Promise<Session> {
  return request<Session>('/api/sessions', {
    method: 'POST',
    body: JSON.stringify(tableLabel ? { table_label: tableLabel } : {}),
  });
}

export function getSession(sessionId: string): Promise<Session> {
  return request<Session>(`/api/sessions/${sessionId}`);
}

export function sendMessage(
  sessionId: string,
  message: string,
): Promise<SendMessageResponse> {
  return request<SendMessageResponse>(`/api/sessions/${sessionId}/messages`, {
    method: 'POST',
    body: JSON.stringify({ message }),
  });
}

export function deleteSession(sessionId: string): Promise<void> {
  return request<void>(`/api/sessions/${sessionId}`, { method: 'DELETE' });
}
