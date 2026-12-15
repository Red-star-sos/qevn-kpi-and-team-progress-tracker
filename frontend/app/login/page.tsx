'use client';
import { Suspense, useEffect, useState } from 'react';
import AuthExperience from '../components/AuthExperience';

function LoginInner() {
  const [err, setErr] = useState('');
  useEffect(() => {
    if (typeof window !== 'undefined') {
      const q = new URLSearchParams(window.location.search).get('error');
      if (q) setErr(decodeURIComponent(q));
    }
  }, []);
  return <AuthExperience initialTab="login" initialError={err} />;
}

export default function LoginPage() {
  return (
    <Suspense fallback={<AuthExperience initialTab="login" />}>
      <LoginInner />
    </Suspense>
  );
}
