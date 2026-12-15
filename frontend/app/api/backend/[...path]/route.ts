import { NextRequest, NextResponse } from 'next/server';
import { backendUrl } from '../../../lib/backend-url';
import { resolveServerBearerToken } from '../../../lib/server-token';

async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const token = await resolveServerBearerToken(request.headers);
  if (!token) {
    return NextResponse.json({ detail: 'Authentication required' }, { status: 401 });
  }
  const { path } = await context.params;
  const url = backendUrl(path.map(encodeURIComponent).join('/'));
  url.search = request.nextUrl.search;
  const headers = new Headers();
  headers.set('Authorization', `Bearer ${token}`);
  for (const key of ['Content-Type', 'Idempotency-Key', 'X-Device-Id']) {
    const value = request.headers.get(key);
    if (value) headers.set(key, value);
  }
  const body = ['GET', 'HEAD'].includes(request.method) ? undefined : await request.arrayBuffer();
  const upstream = await fetch(url, { method: request.method, headers, body, cache: 'no-store' });
  const outHeaders = new Headers();
  for (const key of ['Content-Type', 'Content-Disposition', 'Retry-After']) {
    const value = upstream.headers.get(key);
    if (value) outHeaders.set(key, value);
  }
  return new NextResponse(upstream.body, { status: upstream.status, headers: outHeaders });
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
