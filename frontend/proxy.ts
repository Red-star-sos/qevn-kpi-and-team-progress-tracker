import { getSessionCookie } from 'better-auth/cookies';
import { NextRequest, NextResponse } from 'next/server';

const PROTECTED_PREFIXES = [
  '/my-dashboard',
  '/admin-dashboard',
  '/developer-dashboard',
  '/intern-dashboard',
  '/system-settings',
  '/my-tasks',
  '/my-goals',
  '/my-attendance',
  '/my-reports',
  '/team-workspace',
  '/team-collab',
  '/review-inbox',
  '/people-organization',
  '/role-library',
  '/performance-cycles',
  '/attendance-administration',
  '/reports-audit',
  '/plan-billing',
  '/profile',
  '/onboarding',
];

export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const isProtected = PROTECTED_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
  if (!isProtected) {
    return NextResponse.next();
  }

  const hasBetterAuthCookie = Boolean(getSessionCookie(request));
  const hasQevnCookie = Boolean(request.cookies.get('qevn_session')?.value);
  if (hasBetterAuthCookie || hasQevnCookie) {
    return NextResponse.next();
  }

  const loginUrl = new URL('/login', request.url);
  loginUrl.searchParams.set('next', pathname);
  return NextResponse.redirect(loginUrl);
}

export const config = {
  matcher: [
    '/my-dashboard/:path*',
    '/admin-dashboard/:path*',
    '/developer-dashboard/:path*',
    '/intern-dashboard/:path*',
    '/system-settings/:path*',
    '/my-tasks/:path*',
    '/my-goals/:path*',
    '/my-attendance/:path*',
    '/my-reports/:path*',
    '/team-workspace/:path*',
    '/team-collab/:path*',
    '/review-inbox/:path*',
    '/people-organization/:path*',
    '/role-library/:path*',
    '/performance-cycles/:path*',
    '/attendance-administration/:path*',
    '/reports-audit/:path*',
    '/plan-billing/:path*',
    '/profile/:path*',
    '/onboarding/:path*',
  ],
};
