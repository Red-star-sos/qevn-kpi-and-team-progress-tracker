'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { apiFetch } from '../../lib/api';
import type { MeResponse } from '../../lib/types';

type Plan = {
  key: string;
  name: string;
  price_cents: number;
  max_active_seats: number;
  max_github_repos: number;
  max_storage_mb: number;
  sync_interval_seconds: number;
  advanced_exports_enabled: boolean;
  custom_roles_enabled: boolean;
};

type BillingStatus = {
  plan: Plan & { status: string; trial_ends_at: string | null; current_period_end: string | null; subscribed_plan?: string };
  usage: {
    seats: { used: number; max: number };
    github_repos: { used: number; max: number };
    storage_mb: { used: number; max: number };
  };
  plans: Plan[];
  stripe_configured: boolean;
  sandbox: boolean;
  has_customer: boolean;
};

type OnboardingItem = { key: string; title: string; detail?: string; done: boolean; href?: string };

function fmtPrice(cents: number) {
  return cents === 0 ? 'Free' : `$${(cents / 100).toFixed(0)}/mo`;
}

export default function BillingView({ me }: { me: MeResponse | null }) {
  const [plans, setPlans] = useState<Plan[]>([]);
  const [status, setStatus] = useState<BillingStatus | null>(null);
  const [onboarding, setOnboarding] = useState<OnboardingItem[]>([]);
  const [onboardingDismissed, setOnboardingDismissed] = useState(false);
  const [checkoutBusy, setCheckoutBusy] = useState<string | null>(null);
  const [portalBusy, setPortalBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');

  async function loadBilling() {
    setLoading(true);
    try {
      const [plRes, stRes, obRes] = await Promise.all([
        apiFetch<{ plans: Plan[]; current_plan: string }>('/billing/plans').catch(() => null),
        apiFetch<BillingStatus>('/billing/status').catch(() => null),
        apiFetch<{ items: OnboardingItem[]; dismissed?: boolean }>('/workspace/onboarding').catch(() => null),
      ]);
      if (plRes?.plans) setPlans(plRes.plans);
      if (stRes) {
        setStatus(stRes);
        if (stRes.plans?.length) setPlans(stRes.plans);
      }
      if (obRes) {
        setOnboarding(obRes.items || []);
        setOnboardingDismissed(!!obRes.dismissed);
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadBilling();
    if (typeof window !== 'undefined') {
      const q = new URLSearchParams(window.location.search);
      if (q.get('checkout') === 'success') setMsg('Subscription activated — thank you!');
      if (q.get('checkout') === 'cancelled' || q.get('checkout') === 'cancel') {
        setMsg('Checkout cancelled. No billing changes were made.');
      }
    }
  }, [me?.user?.user_id]);

  async function handleCheckout(planKey: string) {
    setCheckoutBusy(planKey);
    setErr('');
    setMsg('');
    try {
      const r = await apiFetch<{ mode: string; plan_key?: string; checkout_url?: string | null; message?: string }>(
        '/billing/checkout',
        { method: 'POST', body: { plan_key: planKey } },
      );
      if (r.checkout_url) {
        window.location.href = r.checkout_url;
      } else {
        setMsg(r.message || `Switched plan to ${planKey}.`);
        await loadBilling();
      }
    } catch (e: any) {
      setErr(e.message || 'Could not update subscription plan.');
    } finally {
      setCheckoutBusy(null);
    }
  }

  async function handlePortal() {
    setPortalBusy(true);
    setErr('');
    try {
      const r = await apiFetch<{ mode: string; portal_url?: string | null; message?: string }>('/billing/portal', {
        method: 'POST',
      });
      if (r.portal_url) {
        window.location.href = r.portal_url;
      } else if (r.message) {
        setMsg(r.message);
      }
    } catch (e: any) {
      setErr(e.message || 'Could not open billing portal.');
    } finally {
      setPortalBusy(false);
    }
  }

  async function dismissOnboarding() {
    await apiFetch('/workspace/onboarding/dismiss', { method: 'POST' }).catch(() => {});
    setOnboardingDismissed(true);
  }

  const doneCount = onboarding.filter((i) => i.done).length;

  return (
    <div style={{ display: 'grid', gap: 18 }}>
      <section className="greeting" style={{ marginBottom: 6 }}>
        <div>
          <div className="eyebrow">Workspace Administration</div>
          <h1>Plan &amp; Billing</h1>
          <p>Manage your workspace subscription tier, seat capacity, GitHub repositories, and onboarding setup.</p>
        </div>
        {status?.sandbox && <span className="pill warn">Sandbox Billing Mode</span>}
      </section>

      {err && (
        <div className="errorbox" role="alert">
          <span>{err}</span>
          <button type="button" onClick={() => setErr('')} aria-label="Dismiss">×</button>
        </div>
      )}
      {msg && (
        <div className="hint">
          <span>{msg}</span>
          <button type="button" className="secondary smallbtn" onClick={() => setMsg('')}>Dismiss</button>
        </div>
      )}

      {!onboardingDismissed && onboarding.length > 0 && (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>Workspace Onboarding Checklist ({doneCount}/{onboarding.length} complete)</h2>
              <p>Finish these setup milestones to unlock full people ops &amp; engineering visibility.</p>
            </div>
            <button type="button" className="ghost smallbtn" onClick={dismissOnboarding}>Dismiss</button>
          </div>
          <div className="grid-2">
            {onboarding.map((item) => (
              <div key={item.key} className="card-sub" style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
                <span
                  className="material-symbols-outlined"
                  aria-hidden="true"
                  style={{ fontSize: 20, color: item.done ? 'var(--mid-green)' : 'var(--muted)', marginTop: 2 }}
                >
                  {item.done ? 'check_circle' : 'radio_button_unchecked'}
                </span>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 13, textDecoration: item.done ? 'line-through' : undefined }}>
                    {item.href && !item.done ? <Link href={item.href} className="more">{item.title}</Link> : item.title}
                  </div>
                  {item.detail && <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>{item.detail}</div>}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {loading && !status ? (
        <div className="skel-card" style={{ height: 220 }} />
      ) : status ? (
        <section className="panel">
          <div className="panelhead">
            <div>
              <h2>Current Plan: {status.plan.name}</h2>
              <p>
                {status.plan.trial_ends_at
                  ? `Trial ends ${new Date(status.plan.trial_ends_at).toLocaleDateString()}`
                  : 'Live multi-tenant workspace quotas enforced automatically'}
              </p>
            </div>
            <div className="btn-row">
              <span className={`pill ${status.plan.status === 'active' ? '' : 'warn'}`}>{status.plan.status}</span>
              {status.has_customer && (
                <button type="button" className="secondary smallbtn" disabled={portalBusy} onClick={handlePortal}>
                  {portalBusy ? 'Opening…' : 'Manage Invoices →'}
                </button>
              )}
            </div>
          </div>

          <div className="grid-3">
            {[
              { label: 'Active Seats & Pending Invites', used: status.usage.seats.used, max: status.usage.seats.max },
              { label: 'Connected GitHub Repos', used: status.usage.github_repos.used, max: status.usage.github_repos.max },
              { label: 'Storage Used (MB)', used: status.usage.storage_mb.used, max: status.usage.storage_mb.max },
            ].map((m) => {
              const pct = m.max > 0 ? Math.min(100, Math.round((m.used / m.max) * 100)) : 0;
              return (
                <div key={m.label} className="card-sub">
                  <div style={{ fontSize: 12, color: 'var(--muted)', fontWeight: 600 }}>{m.label}</div>
                  <div className="mono" style={{ fontSize: 20, fontWeight: 700, color: 'var(--green)', margin: '4px 0' }}>
                    {m.used} <span style={{ fontSize: 13, color: 'var(--muted)', fontWeight: 500 }}>/ {m.max}</span>
                  </div>
                  <div className="progress" style={{ marginTop: 6 }}>
                    <i style={{ width: `${pct}%`, background: pct > 85 ? '#DC2626' : 'var(--mid-green)' }} />
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      <section className="panel">
        <div className="panelhead">
          <div>
            <h2>Available Subscription Plans</h2>
            <p>Upgrade or switch plans anytime; historical data and audit logs remain preserved.</p>
          </div>
        </div>
        <div className="grid-3">
          {plans.map((plan) => {
            const isCurrent = status?.plan.key === plan.key;
            return (
              <div
                key={plan.key}
                className="card-sub"
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'space-between',
                  gap: 14,
                  border: isCurrent ? '2px solid var(--mid-green)' : '1px solid var(--line)',
                  background: isCurrent ? 'var(--mint)' : 'var(--bg)',
                }}
              >
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <strong style={{ fontSize: 16, color: 'var(--green)' }}>{plan.name}</strong>
                    {isCurrent && <span className="pill">Current</span>}
                  </div>
                  <div style={{ fontSize: 24, fontWeight: 800, color: 'var(--green)', margin: '6px 0 10px' }}>
                    {fmtPrice(plan.price_cents)}
                  </div>
                  <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 6, fontSize: 12.5 }}>
                    <li>✓ Up to {plan.max_active_seats} active seats</li>
                    <li>✓ Up to {plan.max_github_repos} GitHub repositories</li>
                    <li>✓ {plan.max_storage_mb >= 1024 ? `${(plan.max_storage_mb / 1024).toFixed(0)} GB` : `${plan.max_storage_mb} MB`} evidence &amp; file storage</li>
                    <li>{plan.advanced_exports_enabled ? '✓ CSV & PDF scheduled exports' : '— Basic exports only'}</li>
                    <li>{plan.custom_roles_enabled ? '✓ Custom RBAC roles' : '— Standard RBAC roles'}</li>
                    <li style={{ color: 'var(--muted)' }}>GitHub auto-sync every {Math.max(1, Math.round(plan.sync_interval_seconds / 60))} min</li>
                  </ul>
                </div>
                {!isCurrent && (
                  <button
                    type="button"
                    className="primary smallbtn"
                    disabled={!!checkoutBusy}
                    onClick={() => handleCheckout(plan.key)}
                  >
                    {checkoutBusy === plan.key ? 'Updating…' : plan.price_cents === 0 ? 'Switch to Starter' : `Upgrade to ${plan.name}`}
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
