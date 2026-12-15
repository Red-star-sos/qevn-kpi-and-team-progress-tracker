import { cookies, headers } from 'next/headers';
import { redirect } from 'next/navigation';
import { hasActiveServerSession } from './lib/server-token';

export const dynamic = 'force-dynamic';

export default async function Home() {
  const reqHeaders = await headers();
  const active = await hasActiveServerSession(reqHeaders);
  if (!active.connected) {
    redirect('/login');
  }

  let dest = '/my-dashboard';
  const jar = await cookies();
  const rawHint = jar.get('qevn_last_hint')?.value;
  if (rawHint) {
    try {
      const hint = JSON.parse(rawHint.startsWith('%') ? decodeURIComponent(rawHint) : rawHint);
      if (
        typeof hint?.last_route === 'string' &&
        hint.last_route.startsWith('/') &&
        !hint.last_route.startsWith('//') &&
        hint.last_route !== '/login' &&
        hint.last_route !== '/signup'
      ) {
        dest = hint.last_route;
      }
    } catch {
      // Fallback to dashboard
    }
  }
  redirect(dest);
}
