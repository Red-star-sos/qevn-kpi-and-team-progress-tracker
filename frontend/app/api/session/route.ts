import { cookies } from 'next/headers';
import { NextRequest, NextResponse } from 'next/server';
import { backendUrl } from '../../lib/backend-url';
import { getAuth } from '../../lib/auth';
import { hasActiveServerSession } from '../../lib/server-token';

const COOKIE_NAME = 'qevn_session';
const LAST_HINT_COOKIE = 'qevn_last_hint';

function isHttpsRequest(request: NextRequest) {
  const proto = request.headers.get('x-forwarded-proto');
  return proto === 'https' || request.nextUrl.protocol === 'https:';
}

function parseHintCookie(raw: string | undefined) {
  if (!raw) return null;
  try {
    const decoded = raw.startsWith('%') ? decodeURIComponent(raw) : raw;
    const parsed = JSON.parse(decoded);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch {
    return null;
  }
}

export async function GET(request: NextRequest) {
  const jar = await cookies();
  const active = await hasActiveServerSession(request.headers);
  const connected = active.connected;
  const lastSessionHint = parseHintCookie(jar.get(LAST_HINT_COOKIE)?.value);
  let localDevAuth = false;
  let googleOauthEnabled = Boolean(process.env.GOOGLE_CLIENT_ID?.trim() && process.env.GOOGLE_CLIENT_SECRET?.trim());
  let githubOauthEnabled = Boolean(process.env.GITHUB_CLIENT_ID?.trim() && process.env.GITHUB_CLIENT_SECRET?.trim());
  let mailProvider = process.env.RESEND_API_KEY?.trim() ? 'resend' : 'log';
  const resendConfigured = Boolean(process.env.RESEND_API_KEY?.trim());
  let smtpConfigured = resendConfigured;
  let localUsers: Array<{
    id: string;
    name: string;
    email: string;
    role_title: string | null;
    employment_type: string;
    avatar_url?: string | null;
    auth_provider?: string | null;
    roles: string[];
  }> = [];

  let organizations: Array<{ id: string; name: string }> = [];

  try {
    const [res, orgRes] = await Promise.all([
      fetch(backendUrl('/auth/local-config'), { cache: 'no-store' }),
      fetch(backendUrl('/auth/organizations'), { cache: 'no-store' }).catch(() => null),
    ]);
    if (res.ok) {
      const cfg = await res.json();
      localDevAuth = Boolean(cfg?.local_dev_auth);
      googleOauthEnabled = googleOauthEnabled || Boolean(cfg?.google_oauth_enabled);
      githubOauthEnabled = githubOauthEnabled || Boolean(cfg?.github_oauth_enabled);
      if (cfg?.mail_provider && cfg.mail_provider !== 'log') mailProvider = String(cfg.mail_provider);
      smtpConfigured = resendConfigured || Boolean(cfg?.smtp_configured);
      if (Array.isArray(cfg?.users)) {
        localUsers = cfg.users;
      }
    }
    if (orgRes && orgRes.ok) {
      const orgList = await orgRes.json();
      if (Array.isArray(orgList)) organizations = orgList;
    }
  } catch {
    // Non-fatal: login UI still shows fallback state cleanly.
  }

  const databaseConfigured = Boolean(
    (
      process.env.DATABASE_URL ||
      process.env.POSTGRES_URL ||
      process.env.POSTGRES_PRISMA_URL ||
      process.env.POSTGRES_URL_NON_POOLING
    )?.trim(),
  );
  const betterAuthSecretConfigured = Boolean((process.env.BETTER_AUTH_SECRET?.trim() || '').length >= 32);

  return NextResponse.json({
    connected,
    auth_provider: active.provider,
    local_dev_auth: localDevAuth,
    google_oauth_enabled: googleOauthEnabled,
    github_oauth_enabled: githubOauthEnabled,
    resend_configured: resendConfigured,
    database_configured: databaseConfigured,
    better_auth_secret_configured: betterAuthSecretConfigured,
    mail_provider: mailProvider,
    smtp_configured: smtpConfigured,
    last_session_hint: lastSessionHint,
    local_users: localUsers,
    organizations,
  });
}

async function exchangeAuthRoute(endpoint: string, payload: Record<string, any>) {
  if (process.env.VERCEL && !process.env.QEVN_API_URL?.trim()) {
    return {
      error: 'Frontend QEVN_API_URL service binding is not configured. Ensure Vercel Root Directory is empty (./) so vercel.json binds backend.',
      status: 503,
    };
  }
  const res = await fetch(backendUrl(endpoint), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    cache: 'no-store',
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail =
      typeof data?.detail === 'string'
        ? data.detail
        : typeof data?.error === 'string'
          ? data.error
          : typeof data?.message === 'string'
            ? data.message
            : res.status >= 500
              ? `Backend authentication error (HTTP ${res.status}). Check backend DATABASE_URL, JWT keys, and database migrations.`
              : 'Authentication failed.';
    return { error: detail, status: res.status };
  }
  return {
    token: data?.token || '',
    maxAge: Number(data?.expires_in || 86400),
    user: data?.user || null,
    signup: data?.detected_role
      ? { detected_role: data.detected_role, detected_role_label: data.detected_role_label, dashboard_route: data.dashboard_route }
      : null,
  };
}

export async function POST(request: NextRequest) {
  const body = await request.json().catch(() => null);
  const secure = isHttpsRequest(request);
  const deviceId =
    (typeof body?.device_id === 'string' && body.device_id.trim()) ||
    request.headers.get('x-device-id') ||
    'qevn-web';
  const rememberMe = Boolean(body?.remember_me);
  let token = typeof body?.token === 'string' ? body.token.trim() : '';
  let maxAge = rememberMe ? 30 * 86400 : 86400;
  let userMeta: Record<string, any> | null = null;
  let signupMeta: Record<string, any> | null = null;

  try {
    if (!token && body?.mode === 'signup') {
      const out = await exchangeAuthRoute('/auth/signup', {
        name: body.name,
        email: body.email,
        password: body.password,
        confirm_password: body.confirm_password,
        passcode: body.passcode,
        timezone: body.timezone || 'Asia/Kolkata',
        org_id: body.org_id || null,
        device_id: deviceId,
        remember_me: rememberMe,
      });
      if ('error' in out) return NextResponse.json({ error: out.error }, { status: out.status });
      token = out.token;
      maxAge = out.maxAge;
      userMeta = out.user;
      signupMeta = out.signup;
    } else if (!token && body?.mode === 'login') {
      const out = await exchangeAuthRoute('/auth/login', {
        email: typeof body.email === 'string' && body.email.trim() ? body.email.trim() : null,
        password: body.password,
        org_id: body.org_id || null,
        device_id: deviceId,
        remember_me: rememberMe,
      });
      if ('error' in out) return NextResponse.json({ error: out.error }, { status: out.status });
      token = out.token;
      maxAge = out.maxAge;
      userMeta = out.user;
    } else if (!token && body?.mode === 'google') {
      const out = await exchangeAuthRoute('/auth/google', {
        credential: body.credential || null,
        dev_google: Boolean(body.dev_google),
        email: body.email || null,
        name: body.name || null,
        avatar_url: body.avatar_url || null,
        device_id: deviceId,
        remember_me: rememberMe,
      });
      if ('error' in out) return NextResponse.json({ error: out.error }, { status: out.status });
      token = out.token;
      maxAge = out.maxAge;
      userMeta = out.user;
    } else if (!token && body?.mode === 'otp_verify') {
      const out = await exchangeAuthRoute('/auth/otp/verify', {
        email: body.email,
        purpose: body.purpose || 'github_signup',
        code: body.code,
        device_id: deviceId,
        remember_me: rememberMe,
      });
      if ('error' in out) return NextResponse.json({ error: out.error }, { status: out.status });
      token = out.token;
      maxAge = out.maxAge;
      userMeta = out.user;
    } else if (!token && (body?.mode === 'local' || body?.local_user_id || body?.email)) {
      const out = await exchangeAuthRoute('/auth/local-login', {
        user_id: body?.local_user_id || null,
        email: body?.email || null,
        device_id: deviceId,
        remember_me: rememberMe,
      });
      if ('error' in out) return NextResponse.json({ error: out.error }, { status: out.status });
      token = out.token;
      maxAge = out.maxAge;
      userMeta = out.user;
    }
  } catch (error) {
    return NextResponse.json(
      {
        error: `QEVN API is unavailable. Check that the local API is running.${
          error instanceof Error && error.name === 'AbortError' ? ' The connection timed out.' : ''
        }`,
      },
      { status: 503 }
    );
  }

  if (typeof token !== 'string' || token.split('.').length !== 3) {
    return NextResponse.json({ error: 'Paste a valid RS256 JWT access token.' }, { status: 400 });
  }

  try {
    const verified = await fetch(backendUrl('/me'), {
      headers: { Authorization: `Bearer ${token}`, 'X-Device-Id': deviceId },
      cache: 'no-store',
    });
    if (!verified.ok) {
      const detail = await verified.json().catch(() => null);
      const reason = typeof detail?.detail === 'string' ? detail.detail : '';
      return NextResponse.json(
        {
          error:
            reason ||
            (verified.status === 401
              ? 'Token was rejected or its QEVN account is inactive.'
              : `QEVN could not verify this session (${verified.status}).`),
        },
        { status: verified.status === 401 || verified.status === 403 ? verified.status : 502 }
      );
    }
    if (!userMeta) {
      const meJson = await verified.json().catch(() => null);
      if (meJson?.user) userMeta = meJson.user;
    }
  } catch (error) {
    return NextResponse.json(
      {
        error: `QEVN API is unavailable. Check that the local API is running.${
          error instanceof Error && error.name === 'AbortError' ? ' The connection timed out.' : ''
        }`,
      },
      { status: 503 }
    );
  }

  const safeHint = userMeta
    ? {
        name: userMeta.name || null,
        email: userMeta.email || null,
        avatar_url: userMeta.avatar_url || userMeta.github_avatar_url || null,
        auth_provider: userMeta.auth_provider || null,
        github_username: userMeta.github_username || null,
        last_route: userMeta.last_route || userMeta.preferences?.last_route || null,
        primary_role: userMeta.primary_role || null,
        dashboard_route: userMeta.dashboard_route || null,
        updated_at: new Date().toISOString(),
      }
    : null;

  const response = NextResponse.json({
    connected: true,
    user: userMeta,
    ...(signupMeta ?? {}),
    last_session_hint: safeHint,
  });
  response.cookies.set(COOKIE_NAME, token, {
    httpOnly: true,
    secure,
    sameSite: 'lax',
    path: '/',
    maxAge,
  });
  if (safeHint) {
    response.cookies.set(LAST_HINT_COOKIE, JSON.stringify(safeHint), {
      httpOnly: false,
      secure,
      sameSite: 'lax',
      path: '/',
      maxAge: 30 * 86400,
    });
  }
  return response;
}

export async function DELETE(request: NextRequest) {
  const forget = request.nextUrl.searchParams.get('forget') === '1';
  const secure = isHttpsRequest(request);
  try {
    await getAuth().api.signOut({ headers: request.headers });
  } catch {
    // Ignore if there is no active Better Auth session
  }
  const response = NextResponse.json({ connected: false });
  response.cookies.set(COOKIE_NAME, '', {
    httpOnly: true,
    secure,
    sameSite: 'lax',
    path: '/',
    maxAge: 0,
  });
  if (forget) {
    response.cookies.set(LAST_HINT_COOKIE, '', {
      httpOnly: false,
      secure,
      sameSite: 'lax',
      path: '/',
      maxAge: 0,
    });
  }
  return response;
}
