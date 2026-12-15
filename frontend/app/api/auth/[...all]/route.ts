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
        message: 'Email OTP requires RESEND_API_KEY and RESEND_FROM (or MAIL_FROM) to be configured in .env.',
      },
      { status: 503 },
    );
  }
  return getAuth().handler(request);
});

export const { GET, POST, PATCH, PUT, DELETE } = handlers;
