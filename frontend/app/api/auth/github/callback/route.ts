import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';

const SESSION_COOKIE = 'qevn_session';
const LAST_HINT_COOKIE = 'qevn_last_hint';
const STATE_COOKIE = 'qevn_github_state';

function apiOrigin() {
  return process.env.QEVN_API_URL || 'http://localhost:8000';
}

function publicOrigin(request: NextRequest) {
  const fwdHost = request.headers.get('x-forwarded-host');
  const host = fwdHost || request.headers.get('host');
  if (host && !host.startsWith('0.0.0.0')) {
    const proto = request.headers.get('x-forwarded-proto') || request.nextUrl.protocol.replace(':', '') || 'http';
    return `${proto}://${host}`;
  }
  return process.env.APP_BASE_URL || 'http://localhost:3000';
}

function safeNext(nextPath: unknown, fallback = '/my-dashboard'): string {
  if (typeof nextPath === 'string' && nextPath.startsWith('/') && !nextPath.startsWith('//')) {
    return nextPath;
  }
  return fallback;
}

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get('code') || '';
  const state = searchParams.get('state') || '';
  const oauthErr = searchParams.get('error') || '';
  const origin = publicOrigin(request);

  const jar = await cookies();
  let parsedState: { state?: string; intent?: string; remember?: boolean; next?: string } | null = null;
  try {
    parsedState = JSON.parse(jar.get(STATE_COOKIE)?.value || '');
  } catch {
    parsedState = { state: jar.get(STATE_COOKIE)?.value || '', intent: 'login' };
  }
  const intent = parsedState?.intent === 'connect' ? 'connect' : 'login';

  if (oauthErr) {
    const failDest = intent === 'connect' ? `${origin}/profile?error=${encodeURIComponent(oauthErr)}` : `${origin}/login?error=${encodeURIComponent(oauthErr)}`;
    const res = NextResponse.redirect(failDest);
    res.cookies.delete(STATE_COOKIE);
    return res;
  }

  if (!code || !state || !parsedState?.state || state !== parsedState.state) {
    const failDest = intent === 'connect' ? `${origin}/profile?error=github_oauth_state_mismatch` : `${origin}/login?error=github_oauth_state_mismatch`;
    const response = NextResponse.redirect(failDest);
    response.cookies.delete(STATE_COOKIE);
    return response;
  }

  if (intent === 'connect') {
    const token = jar.get(SESSION_COOKIE)?.value || '';
    const backendRes = await fetch(`${apiOrigin()}/github/oauth/callback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ code, state }),
    }).catch(() => null);

    const dest = backendRes && backendRes.ok
      ? `${origin}${safeNext(parsedState.next, '/profile')}?info=github_connected`
      : `${origin}${safeNext(parsedState.next, '/profile')}?error=github_oauth_failed`;
    const response = NextResponse.redirect(dest);
    response.cookies.delete(STATE_COOKIE);
    return response;
  }

  const redirectUri = `${origin}/api/auth/github/callback`;
  const exchangeRes = await fetch(`${apiOrigin()}/auth/github/exchange`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code, redirect_uri: redirectUri, remember_me: Boolean(parsedState.remember) }),
    cache: 'no-store',
  }).catch(() => null);

  if (!exchangeRes || !exchangeRes.ok) {
    const errBody = exchangeRes ? await exchangeRes.json().catch(() => ({})) : {};
    const msg = typeof errBody?.detail === 'string' ? errBody.detail : 'GitHub sign-in failed.';
    const response = NextResponse.redirect(`${origin}/login?error=${encodeURIComponent(msg)}`);
    response.cookies.delete(STATE_COOKIE);
    return response;
  }

  const data = await exchangeRes.json();
  const token = data?.token;
  if (!token) {
    const response = NextResponse.redirect(`${origin}/login?error=missing_session_token`);
    response.cookies.delete(STATE_COOKIE);
    return response;
  }

  const user = data?.user || {};
  const dest = user.onboarding_completed === false ? '/onboarding' : safeNext(user.last_route || parsedState.next);
  const response = NextResponse.redirect(`${origin}${dest}`);
  response.cookies.set(SESSION_COOKIE, token, {
    httpOnly: true,
    sameSite: 'lax',
    path: '/',
    maxAge: Number(data?.expires_in || 86400),
    secure: origin.startsWith('https://'),
  });
  response.cookies.set(
    LAST_HINT_COOKIE,
    JSON.stringify({
      name: user.name || null,
      email: user.email || null,
      avatar_url: user.avatar_url || null,
      auth_provider: 'github',
      github_username: user.github_username || null,
      last_route: dest,
      updated_at: new Date().toISOString(),
    }),
    {
      httpOnly: false,
      sameSite: 'lax',
      path: '/',
      maxAge: 30 * 86400,
      secure: origin.startsWith('https://'),
    }
  );
  response.cookies.delete(STATE_COOKIE);
  return response;
}
