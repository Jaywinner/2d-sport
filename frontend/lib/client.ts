'use client';

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/bff${path}`, {
    ...init,
    headers: {'Content-Type': 'application/json', ...(init.headers ?? {})},
    cache: 'no-store',
  });
  if (response.status === 401) {
    if (typeof window !== 'undefined') window.location.href = '/login';
    throw new Error('Authentication required');
  }
  const text = await response.text();
  const data = text ? JSON.parse(text) : {};
  if (!response.ok) {
    throw new Error((data as {detail?: string}).detail ?? `Request failed (${response.status})`);
  }
  return data as T;
}

export const statusLabels: Record<string, string> = {
  QUEUED: 'Queued',
  RESEARCHING: 'Researching',
  SCRIPTING: 'Writing script',
  STORYBOARDING: 'Storyboarding',
  GENERATING_IMAGES: 'Illustrating',
  INSPECTING_IMAGES: 'Inspecting illustrations',
  GENERATING_NARRATION: 'Narrating',
  RENDERING: 'Rendering',
  INSPECTING_VIDEO: 'Inspecting video',
  AWAITING_APPROVAL: 'Awaiting your approval',
  APPROVED: 'Approved',
  UPLOADING: 'Uploading',
  COMPLETED: 'Completed',
  FAILED: 'Failed',
  BLOCKED: 'Blocked',
};

export function formatBytes(bytes?: number | null): string {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatDuration(seconds?: number | null): string {
  if (!seconds) return '—';
  const mins = Math.floor(seconds / 60);
  const secs = Math.round(seconds % 60);
  return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
}

export function remainingLabel(seconds?: number | null): string {
  if (seconds === null || seconds === undefined) return '—';
  if (seconds <= 0) return 'Expired';
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  if (days > 0) return `${days}d ${hours}h left`;
  return `${hours}h ${Math.floor((seconds % 3600) / 60)}m left`;
}
