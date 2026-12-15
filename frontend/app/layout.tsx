import './style.css';
import type { ReactNode } from 'react';

export const metadata = {
  title: 'Qevn | Clarity. Execution. Growth.',
  description: 'QEVN People Operations platform for goals, KPI forecasts, tasks, attendance, and reviews.',
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        <link
          href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap"
          rel="stylesheet"
        />
        <link
          href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&display=block"
          rel="stylesheet"
        />
        <link rel="icon" href="/qevn-logo.jpg" />
      </head>
      <body>{children}</body>
    </html>
  );
}
