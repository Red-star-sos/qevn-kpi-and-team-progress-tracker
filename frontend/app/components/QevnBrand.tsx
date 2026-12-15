import React from 'react';

type BrandProps = {
  variant?: 'sidebar' | 'login' | 'compact';
  replayKey?: number;
};

/** Official Qevn geometric emblem (square + quarter arc sweep + wedge from brand logo). */
export function QevnLogoMark({ size = 36 }: { size?: number }) {
  return (
    <span
      className="qevn-mark-badge"
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <svg viewBox="0 0 36 36" fill="none" style={{ width: Math.round(size * 0.62), height: Math.round(size * 0.62) }}>
        {/* Main sweeping curved square */}
        <path
          d="M5 5H29V11C29 20.941 20.941 29 11 29H5V5Z"
          fill="#0A1410"
          className="qevn-mark-body"
        />
        {/* Bottom-right growth wedge */}
        <path
          d="M19.5 31C19.5 24.649 24.649 19.5 31 19.5V31H19.5Z"
          fill="#0A1410"
          className="q-arrow"
        />
      </svg>
    </span>
  );
}

export default function QevnBrand({ variant = 'sidebar', replayKey = 0 }: BrandProps) {
  if (variant === 'login') {
    return (
      <div key={replayKey} className="login-brand-hero">
        <div className="login-brand-lockup">
          <QevnLogoMark size={52} />
          <div className="logo-svg-wrap">
            <svg className="login-wordmark-svg" viewBox="0 0 210 58" fill="none" role="img" aria-label="Qevn">
              {/* Q */}
              <path
                className="logo-letter logo-q"
                d="M30 12C19.5 12 11 20.5 11 31C11 41.5 19.5 50 30 50C40.5 50 49 41.5 49 31C49 20.5 40.5 12 30 12Z"
                stroke="#B4F76E"
                strokeWidth="5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <path
                className="logo-arrow"
                d="M36 37L51 22M51 22H42M51 22V31"
                stroke="#B4F76E"
                strokeWidth="4.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              {/* E */}
              <path
                className="logo-letter logo-e"
                d="M92 14H67V48H92M67 31H87"
                stroke="#A7E3C0"
                strokeWidth="5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              {/* V */}
              <path
                className="logo-letter logo-v"
                d="M108 14L124 48L140 14"
                stroke="#A7E3C0"
                strokeWidth="5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              {/* N */}
              <path
                className="logo-letter logo-n"
                d="M156 48V14L186 48V14"
                stroke="#A7E3C0"
                strokeWidth="5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
        </div>
        <p className="tagline-reveal">Clarity. Execution. Growth.</p>
      </div>
    );
  }

  return (
    <div className="sidebar-logo">
      <QevnLogoMark size={38} />
      <div className="sidebar-brand-text">
        <b>Qevn</b>
        <small>PEOPLE OPS</small>
      </div>
    </div>
  );
}
