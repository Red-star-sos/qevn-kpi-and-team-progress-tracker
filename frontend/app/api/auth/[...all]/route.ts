import { toNextJsHandler } from 'better-auth/next-js';
import { NextResponse } from 'next/server';
import { getAuth } from '../../../lib/auth';
import { isResendConfigured } from '../../../lib/email';

export const dynamic = 'force-dynamic';

const handlers = toNextJsHandler(async (request: Request) => {
  const url = new URL(request.url);
  if (url.pathname.endsWith('/email-otp/send-verification-otp') && !isResendConfigured()) {
    return NextResponse.json(
      {
        code: 'EMAIL_PROVIDER_NOT_CONFIGURED',
        message: 'Email OTP requires RESEND_API_KEY and RESEND_FROM (or MAIL_FROM) to be configured in the environment.',
      },
      { status: 503 },
    );
  }
  try {
    return await getAuth().handler(request);
  } catch (error) {
    const msg = error instanceof Error ? error.message : 'Authentication service error';
    console.error('[auth][better-auth]', msg);
    const isConfigMissing =
      msg.includes('DATABASE_URL') ||
      msg.includes('BETTER_AUTH_SECRET');
    return NextResponse.json(
      {
        code: isConfigMissing ? 'AUTH_CONFIG_INCOMPLETE' : 'AUTH_SERVICE_UNAVAILABLE',
        message: isConfigMissing
          ? msg
          : 'Authentication service could not connect to PostgreSQL or run auth tables. Verify DATABASE_URL and migrations.',
      },
      { status: 503 },
    );
  }
});

export const { GET, POST, PATCH, PUT, DELETE } = handlers;
