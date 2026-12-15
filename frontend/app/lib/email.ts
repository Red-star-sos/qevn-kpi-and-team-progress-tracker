import { Resend } from 'resend';

type SendOtpParams = {
  to: string;
  otp: string;
  purpose: 'sign-in' | 'email-verification' | 'forget-password' | 'change-email';
};

export function isResendConfigured(): boolean {
  return Boolean(process.env.RESEND_API_KEY?.trim());
}

export async function sendOtpEmail({ to, otp, purpose }: SendOtpParams): Promise<void> {
  const apiKey = process.env.RESEND_API_KEY?.trim();
  if (!apiKey) {
    throw new Error(
      'Email OTP delivery is not configured on this server. Set RESEND_API_KEY and RESEND_FROM (or MAIL_FROM) in .env.',
    );
  }

  const from =
    process.env.RESEND_FROM?.trim() ||
    process.env.MAIL_FROM?.trim() ||
    'QEVN <onboarding@resend.dev>';

  const titleMap: Record<SendOtpParams['purpose'], string> = {
    'sign-in': 'Sign in to QEVN',
    'email-verification': 'Verify your QEVN email',
    'forget-password': 'Reset your QEVN password',
    'change-email': 'Confirm your new QEVN email',
  };
  const heading = titleMap[purpose] || 'Your QEVN verification code';

  const resend = new Resend(apiKey);
  const { error } = await resend.emails.send({
    from,
    to: [to],
    subject: `${otp} — ${heading}`,
    text: [
      `${heading}`,
      '',
      `Your 6-digit verification code is: ${otp}`,
      '',
      'This code expires in 5 minutes and can only be used once.',
      'If you did not request this code, you can safely ignore this email.',
      '',
      '— QEVN People Operations',
    ].join('\n'),
    html: `
      <div style="font-family:'Plus Jakarta Sans',Inter,Arial,sans-serif;max-width:520px;margin:24px auto;padding:24px;border:1px solid #e3e8e5;border-radius:14px;background:#ffffff;color:#0d1f18;">
        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px;">
          <span style="display:inline-block;width:12px;height:12px;border-radius:3px;background:#b4f76e;border:1px solid #0f3d2e;"></span>
          <strong style="font-size:15px;letter-spacing:-0.01em;color:#0f3d2e;">QEVN People Operations</strong>
        </div>
        <h2 style="margin:0 0 8px;font-size:20px;color:#0f3d2e;">${heading}</h2>
        <p style="margin:0 0 18px;font-size:14px;line-height:1.5;color:#5b6b64;">
          Enter the 6-digit verification code below to finish signing in. This OTP expires in <strong>5 minutes</strong>.
        </p>
        <div style="font-family:'JetBrains Mono',monospace;font-size:30px;font-weight:700;letter-spacing:0.32em;text-align:center;padding:16px 12px;border-radius:10px;background:#f1f4f2;color:#0f3d2e;border:1px solid #e3e8e5;margin-bottom:18px;">
          ${otp}
        </div>
        <p style="margin:0;font-size:12px;color:#5b6b64;">
          For security, never share this code. If you didn't request it, you can safely ignore this message.
        </p>
      </div>
    `,
  });

  if (error) {
    throw new Error(`Failed to send verification email via Resend: ${error.message || 'unknown error'}`);
  }
}
