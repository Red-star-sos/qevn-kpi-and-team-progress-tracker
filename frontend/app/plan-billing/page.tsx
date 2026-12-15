'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { apiFetch } from '../lib/api';
import type { MeResponse } from '../lib/types';
import BillingView from '../components/views/BillingView';
import QevnBrand from '../components/QevnBrand';

export default function PlanBillingPage() {
  const [me, setMe] = useState<MeResponse | null>(null);

  useEffect(() => {
    apiFetch<MeResponse>('/me').then(setMe).catch(() => {});
  }, []);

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
        <BillingView me={me} />
      </main>
    </div>
  );
}
