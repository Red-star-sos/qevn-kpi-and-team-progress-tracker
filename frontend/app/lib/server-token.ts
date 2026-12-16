import { cookies } from 'next/headers';
import { getAuth } from './auth';

/**
 * Resolve an RS256 Bearer JWT for FastAPI backend calls from either:
 * 1) Active Better Auth session (signed via Better Auth RS256 JWKS), OR
 * 2) Existing `qevn_session` cookie (password/invite/local auth).
 */
function hasBetterAuthCookie(reqHeaders: Headers): boolean {
  const cookieHeader = reqHeaders.get('cookie') || '';
  return cookieHeader.includes('better-auth.');
}

export async function resolveServerBearerToken(reqHeaders: Headers): Promise<string | null> {
  const jar = await cookies();
  const qevnToken = jar.get('qevn_session')?.value;
  if (qevnToken) {
    return qevnToken;
  }

  if (!hasBetterAuthCookie(reqHeaders)) {
    return null;
  }

  try {
    const auth = getAuth();
    const session = await auth.api.getSession({ headers: reqHeaders }).catch(() => null);
    if (session?.user) {
      const tokRes = await auth.api.getToken({ headers: reqHeaders }).catch(() => null);
      if (tokRes?.token) {
        return tokRes.token;
      }
    }
  } catch {
    // Fall through cleanly if Better Auth env vars are unset in isolated local mode
  }

  return null;
}

export async function hasActiveServerSession(reqHeaders: Headers): Promise<{
  connected: boolean;
  provider: 'better-auth' | 'qevn' | null;
  baUser: { id: string; email: string; name: string; image?: string | null; emailVerified?: boolean } | null;
}> {
  const jar = await cookies();
  if (jar.get('qevn_session')?.value) {
    return { connected: true, provider: 'qevn', baUser: null };
  }

  if (!hasBetterAuthCookie(reqHeaders)) {
    return { connected: false, provider: null, baUser: null };
  }

  try {
    const auth = getAuth();
    const session = await auth.api.getSession({ headers: reqHeaders }).catch(() => null);
    if (session?.user) {
      return {
        connected: true,
        provider: 'better-auth',
        baUser: {
          id: session.user.id,
          email: session.user.email,
          name: session.user.name,
          image: session.user.image || null,
          emailVerified: Boolean(session.user.emailVerified),
        },
      };
    }
  } catch {
    // Ignore when Better Auth session absent
  }

  return { connected: false, provider: null, baUser: null };
}
