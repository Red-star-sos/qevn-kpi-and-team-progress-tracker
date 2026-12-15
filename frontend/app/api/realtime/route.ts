import { NextRequest } from 'next/server';
import { resolveServerBearerToken } from '../../lib/server-token';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const token = await resolveServerBearerToken(request.headers);
  if (!token) {
    return new Response('Authentication required', { status: 401 });
  }
  const base = process.env.QEVN_API_URL || 'http://localhost:8000';
  try {
    const upstream = await fetch(`${base}/realtime/stream`, {
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: 'text/event-stream',
      },
      cache: 'no-store',
    });
    if (!upstream.ok || !upstream.body) {
      return new Response('Realtime stream unavailable', { status: upstream.status || 502 });
    }
    return new Response(upstream.body, {
      status: 200,
      headers: {
        'Content-Type': 'text/event-stream; charset=utf-8',
        'Cache-Control': 'no-cache, no-transform',
        Connection: 'keep-alive',
        'X-Accel-Buffering': 'no',
      },
    });
  } catch {
    return new Response('Realtime stream unavailable', { status: 503 });
  }
}
