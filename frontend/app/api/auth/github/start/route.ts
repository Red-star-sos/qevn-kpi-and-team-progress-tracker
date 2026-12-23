import crypto from 'node:crypto';
import { NextRequest, NextResponse } from 'next/server';
import { backendUrl } from '../../../../lib/backend-url';
import { resolveServerBearerToken } from '../../../../lib/server-token';

const STATE_COOKIE = 'qevn_github_state';

function publicOrigin(request: NextRequest) {
  const fwdHost = request.headers.get('x-forwarded-host');
  const host = fwdHost || request.headers.get('host');
  if (host && !host.startsWith('0.0.0.0')) {
    const proto = request.headers.get('x-forwarded-proto') || request.nextUrl.protocol.replace(':', '') || 'http';
    return `${proto}://${host}`;
  }
  return process.env.APP_BASE_URL || 'http://localhost:3000';
}

export async function GET(request: NextRequest) {
  const intent = request.nextUrl.searchParams.get('intent') === 'connect' ? 'connect' : 'login';
  const remember = request.nextUrl.searchParams.get('remember') !== '0';
  const nextPath = request.nextUrl.searchParams.get('next') || (intent === 'connect' ? '/profile' : '/my-dashboard');
  const origin = publicOrigin(request);
  const redirectUri = `${origin}/api/auth/github/callback`;
  const stateToken = crypto.randomBytes(24).toString('hex');

  if (intent === 'connect') {
    const token = await resolveServerBearerToken(request.headers);
    if (!token) {
      return NextResponse.redirect(`${origin}/login?error=Sign+in+first+to+connect+GitHub`);
    }
    const backendRes = await fetch(backendUrl('github/oauth/start'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ scope_kind: 'user' }),
    }).catch(() => null);
    if (!backendRes || !backendRes.ok) {
      return NextResponse.redirect(`${origin}/profile?error=github_oauth_not_configured`);
    }
    const data = await backendRes.json();
    const authUrl = data?.authorize_url || data?.url || data?.authorization_url;
    if (!authUrl) {
      return NextResponse.redirect(`${origin}/profile?error=github_oauth_start_failed`);
    }
    const response = NextResponse.redirect(authUrl);
    response.cookies.set(
      STATE_COOKIE,
      JSON.stringify({ state: data.state || stateToken, intent: 'connect', next: nextPath }),
      {
        httpOnly: true,
        sameSite: 'lax',
        path: '/',
        maxAge: 600,
        secure: origin.startsWith('https://'),
      }
    );
    return response;
  }

  const cfgRes = await fetch(backendUrl('auth/oauth/config'), { cache: 'no-store' }).catch(() => null);
  const cfg = cfgRes && cfgRes.ok ? await cfgRes.json() : null;
  if (!cfg?.github_oauth_enabled || !cfg?.github_client_id) {
    return NextResponse.redirect(`${origin}/login?github_otp=1`);
  }

  const ghUrl = new URL('https://github.com/login/oauth/authorize');
  ghUrl.searchParams.set('client_id', cfg.github_client_id);
  ghUrl.searchParams.set('redirect_uri', redirectUri);
  ghUrl.searchParams.set('scope', 'read:user user:email');
  ghUrl.searchParams.set('state', stateToken);

  const response = NextResponse.redirect(ghUrl.toString());
  response.cookies.set(STATE_COOKIE, JSON.stringify({ state: stateToken, intent: 'login', remember, next: nextPath }), {
    httpOnly: true,
    sameSite: 'lax',
    path: '/',
    maxAge: 600,
    secure: origin.startsWith('https://'),
  });
  return response;
}
