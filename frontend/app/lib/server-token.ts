import { cookies } from 'next/headers';
import { getAuth } from './auth';

/**
 * Resolve an RS256 Bearer JWT for FastAPI backend calls from either:
 * 1) Active Better Auth session (signed via Better Auth RS256 JWKS), OR
 * 2) Existing `qevn_session` cookie (password/invite/local auth).
 */
export async function resolveServerBearerToken(reqHeaders: Headers): Promise<string | null> {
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

  const jar = await cookies();
  return jar.get('qevn_session')?.value || null;
}

export async function hasActiveServerSession(reqHeaders: Headers): Promise<{
  connected: boolean;
  provider: 'better-auth' | 'qevn' | null;
  baUser: { id: string; email: string; name: string; image?: string | null; emailVerified?: boolean } | null;
}> {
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

  const jar = await cookies();
  if (jar.get('qevn_session')?.value) {
    return { connected: true, provider: 'qevn', baUser: null };
  }
  return { connected: false, provider: null, baUser: null };
}
