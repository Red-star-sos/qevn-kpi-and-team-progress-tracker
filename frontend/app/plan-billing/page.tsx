'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { apiFetch, hasPerm } from '../lib/api';
import type { MeResponse } from '../lib/types';
import BillingView from '../components/views/BillingView';
import QevnBrand from '../components/QevnBrand';

export default function PlanBillingPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);

  useEffect(() => {
    apiFetch<MeResponse>('/me')
      .then(setMe)
      .catch((e: any) => {
        if (e?.code === 'PASSCODE_REQUIRED') router.replace('/my-dashboard');
      });
  }, [router]);

  return (
    <div style={{ minHeight: '100vh', background: 'var(--bg)' }}>
      <header className="topbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <Link href="/my-dashboard" className="secondary smallbtn">← Back to Dashboard</Link>
          <span className="crumb"><strong>Plan &amp; Billing</strong></span>
        </div>
        <Link href="/my-dashboard" style={{ textDecoration: 'none' }}>
          <QevnBrand variant="sidebar" />
        </Link>
      </header>
      <main className="content" style={{ maxWidth: 1040 }}>
        {!me ? null : hasPerm(me, 'org', 'edit', ['org_wide']) ? (
          <BillingView me={me} />
        ) : (
          <div className="card" style={{ padding: 32, textAlign: 'center' }}>
            <h2>403 — Access Restricted</h2>
            <p className="muted">Plan &amp; Billing is available to workspace administrators only.</p>
            <Link href="/my-dashboard" className="secondary smallbtn">Back to dashboard</Link>
          </div>
        )}
      </main>
    </div>
  );
}
