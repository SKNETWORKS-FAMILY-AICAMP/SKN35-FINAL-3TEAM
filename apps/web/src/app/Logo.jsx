import React from 'react';

// Agent Argus 로고 "열쇠구멍 눈": 감시(눈)와 권한(열쇠구멍). 다크 모드에서는 선을 밝게.
export default function Logo({ size = 28, dark = false }) {
  const line = dark ? '#e8eefb' : '#0b1730';
  const hole = dark ? '#171a1f' : '#ffffff';
  return <svg width={size} height={size} viewBox="0 0 120 120" role="img" aria-label="Agent Argus" className="logo">
    <path d="M8 60 Q60 12 112 60 Q60 108 8 60 Z" fill="none" stroke={line} strokeWidth="8" strokeLinejoin="round" />
    <circle cx="60" cy="60" r="24" fill="#2f6bdb" />
    <circle cx="60" cy="54" r="7.5" fill={hole} />
    <path d="M55.5 57 L64.5 57 L68 76 L52 76 Z" fill={hole} />
  </svg>;
}
