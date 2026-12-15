import type { MeResponse, PermissionGrant } from './types';

export function makeIdemKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `k-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function getDeviceId(): string {
  if (typeof window === 'undefined') return 'qevn-web';
  const key = 'qevn_device_id';
  let existing = window.sessionStorage.getItem(key);
  if (!existing) {
    existing = `qevn-web-${Math.random().toString(36).slice(2, 8)}`;
    window.sessionStorage.setItem(key, existing);
  }
  return existing;
}

export function extractErrorMessage(payload: any, status: number): string {
  if (!payload) return `Request failed (${status})`;
  if (typeof payload === 'string') return payload;
  if (typeof payload.error === 'string') return payload.error;
  const d = payload.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) {
    return d
      .map((item) => {
        if (typeof item === 'string') return item.replaceAll('_', ' ');
        if (item?.msg) return `${Array.isArray(item.loc) ? item.loc.join('.') + ': ' : ''}${item.msg}`;
        return JSON.stringify(item);
      })
      .join('; ');
  }
  if (d && typeof d === 'object') {
    return d.message || d.code || JSON.stringify(d);
  }
  return payload.message || payload.code || `Request failed (${status})`;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  payload?: any;
  constructor(message: string, status: number, payload?: any) {
    super(message);
    this.status = status;
    this.payload = payload;
    this.code = payload?.detail?.code || payload?.code;
  }
}

export async function apiFetch<T = any>(
  path: string,
  options: {
    method?: string;
    body?: any;
    idempotent?: boolean;
    deviceId?: string;
  } = {}
): Promise<T> {
  const method = options.method || 'GET';
  const headers: Record<string, string> = {
    'X-Device-Id': options.deviceId || getDeviceId(),
  };
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (options.idempotent !== false && method !== 'GET' && method !== 'HEAD') {
    headers['Idempotency-Key'] = makeIdemKey();
  }
  const res = await fetch(`/api/backend${path}`, {
    method,
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    cache: 'no-store',
  });
  if (res.status === 204) return null as T;
  const json = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(extractErrorMessage(json, res.status), res.status, json);
  }
  return json as T;
}

export async function apiUpload<T = any>(path: string, formData: FormData): Promise<T> {
  const res = await fetch(`/api/backend${path}`, {
    method: 'POST',
    headers: {
      'X-Device-Id': getDeviceId(),
    },
    body: formData,
    cache: 'no-store',
  });
  const json = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(extractErrorMessage(json, res.status), res.status, json);
  }
  return json as T;
}

export function hasPerm(
  me: MeResponse | null,
  module: string,
  action: string,
  requiredScopes?: string[]
): boolean {
  if (!me) return false;
  const grant = me.permissions.find((p: PermissionGrant) => p.module === module && p.action === action);
  if (!grant || grant.scopes.length === 0) return false;
  if (!requiredScopes || requiredScopes.length === 0) return true;
  return requiredScopes.some((s) => grant.scopes.includes(s));
}

export function hasAnyScope(me: MeResponse | null, module: string, action: string, scopes: string[]): boolean {
  return hasPerm(me, module, action, scopes);
}

export function fmtSeconds(sec: number | null | undefined): string {
  const n = Math.max(0, Math.floor(Number(sec || 0)));
  const h = Math.floor(n / 3600);
  const m = Math.floor((n % 3600) / 60);
  const s = n % 60;
  return [h, m, s].map((x) => String(x).padStart(2, '0')).join(':');
}

export function fmtShortHours(sec: number | null | undefined): string {
  const n = Math.max(0, Math.floor(Number(sec || 0)));
  const h = Math.floor(n / 3600);
  const m = Math.floor((n % 3600) / 60);
  return `${h}h ${String(m).padStart(2, '0')}m`;
}

export function fmtDate(val: string | null | undefined, tz?: string): string {
  if (!val) return '—';
  const d = new Date(val);
  if (Number.isNaN(d.getTime())) return String(val);
  return d.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: tz || undefined,
  });
}

export function fmtDateTime(val: string | null | undefined, tz?: string): string {
  if (!val) return '—';
  const d = new Date(val);
  if (Number.isNaN(d.getTime())) return String(val);
  return d.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: tz || undefined,
  });
}

export function statusLabel(s: string | null | undefined): string {
  if (!s) return '—';
  const map: Record<string, string> = {
    draft: 'Draft',
    assigned: 'Assigned',
    in_progress: 'In progress',
    blocked: 'Blocked',
    submitted_for_review: 'Submitted for review',
    changes_requested: 'Changes requested',
    accepted_completed: 'Accepted',
    cancelled: 'Cancelled',
    not_started: 'Not started',
    working: 'Working',
    on_break: 'On break',
    logged_out_ended: 'Logged out',
    target_met: 'Target met',
    needs_review: 'Needs review',
    published: 'Published',
    active: 'Active',
    under_review: 'Under review',
    closed: 'Closed',
    archived: 'Archived',
    superseded: 'Superseded',
    pending: 'Pending',
    approved: 'Approved',
    rejected: 'Rejected',
    computed: 'Computed',
    missing: 'Missing',
    incomplete: 'Incomplete',
  };
  return map[s] || s.replaceAll('_', ' ');
}

export function initials(name?: string | null): string {
  if (!name) return 'U';
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}
