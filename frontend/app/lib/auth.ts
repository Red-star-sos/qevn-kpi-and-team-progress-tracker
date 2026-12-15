import { betterAuth } from 'better-auth';
import { nextCookies } from 'better-auth/next-js';
import { emailOTP, jwt } from 'better-auth/plugins';
import { Pool } from 'pg';
import { sendOtpEmail } from './email';

declare global {
  // eslint-disable-next-line no-var
  var __qevnAuthPool: Pool | undefined;
  // eslint-disable-next-line no-var
  var __qevnBetterAuth: ReturnType<typeof createAuthInstance> | undefined;
}

function getPool(): Pool {
  if (!globalThis.__qevnAuthPool) {
    const connectionString = process.env.DATABASE_URL;
    if (!connectionString) {
      throw new Error('DATABASE_URL must be configured for Better Auth PostgreSQL persistence.');
    }
    globalThis.__qevnAuthPool = new Pool({ connectionString });
  }
  return globalThis.__qevnAuthPool;
}

function getAuthSecret(): string {
  const secret = process.env.BETTER_AUTH_SECRET?.trim();
  if (!secret || secret.length < 32) {
    throw new Error('BETTER_AUTH_SECRET (at least 32 characters) must be configured in the environment.');
  }
  return secret;
}

function createAuthInstance() {
  const baseURL = (
    process.env.BETTER_AUTH_URL ||
    process.env.NEXT_PUBLIC_APP_URL ||
    'http://localhost:3000'
  ).replace(/\/+$/, '');

  const googleId = process.env.GOOGLE_CLIENT_ID?.trim();
  const googleSecret = process.env.GOOGLE_CLIENT_SECRET?.trim();
  const githubId = process.env.GITHUB_CLIENT_ID?.trim();
  const githubSecret = process.env.GITHUB_CLIENT_SECRET?.trim();

  const socialProviders: Record<string, any> = {};
  if (googleId && googleSecret) {
    socialProviders.google = {
      clientId: googleId,
      clientSecret: googleSecret,
      redirectURI: `${baseURL}/api/auth/callback/google`,
      prompt: 'select_account',
    };
  }
  if (githubId && githubSecret) {
    socialProviders.github = {
      clientId: githubId,
      clientSecret: githubSecret,
      scope: ['read:user', 'user:email'],
    };
  }

  return betterAuth({
    appName: 'QEVN',
    baseURL,
    secret: getAuthSecret(),
    database: getPool(),
    trustedOrigins: [baseURL, 'http://localhost:3000'],
    user: {
      modelName: 'ba_user',
    },
    session: {
      modelName: 'ba_session',
      expiresIn: 60 * 60 * 24 * 7, // 7 days rolling session
      updateAge: 60 * 60 * 24,
    },
    account: {
      modelName: 'ba_account',
      accountLinking: {
        enabled: true,
        trustedProviders: ['google', 'github', 'email-otp'],
        allowDifferentEmails: false, // Never link accounts with unverified or mismatched emails
      },
    },
    verification: {
      modelName: 'ba_verification',
    },
    emailAndPassword: {
      enabled: true,
    },
    socialProviders,
    rateLimit: {
      enabled: true,
      window: 60,
      max: 40,
      customRules: {
        '/email-otp/send-verification-otp': { window: 60, max: 3 },
        '/sign-in/email-otp': { window: 60, max: 5 },
      },
    },
    plugins: [
      emailOTP({
        otpLength: 6,
        expiresIn: 300, // Exact 5-minute OTP expiration
        allowedAttempts: 5,
        storeOTP: 'hashed',
        sendVerificationOnSignUp: true,
        async sendVerificationOTP({ email, otp, type }) {
          await sendOtpEmail({ to: email, otp, purpose: type });
        },
      }),
      jwt({
        schema: {
          jwks: {
            modelName: 'ba_jwks',
          },
        },
        jwks: {
          keyPairConfig: {
            alg: 'RS256',
          },
        },
        jwt: {
          issuer: process.env.JWT_ISSUER || 'qevn-idp',
          audience: process.env.JWT_AUDIENCE || 'qevn',
          expirationTime: '2h',
          definePayload: ({ user }) => ({
            sub: `ba:${user.id}`,
            email: user.email,
            name: user.name,
            image: user.image || null,
            email_verified: Boolean(user.emailVerified),
          }),
        },
      }),
      nextCookies(),
    ],
  });
}

export function getAuth() {
  if (!globalThis.__qevnBetterAuth) {
    globalThis.__qevnBetterAuth = createAuthInstance();
  }
  return globalThis.__qevnBetterAuth;
}
