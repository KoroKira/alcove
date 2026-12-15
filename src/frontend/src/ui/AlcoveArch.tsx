import React from 'react';

/**
 * The Alcove arch mark (same geometry as public/favicon.svg): a violet
 * outer arch, a light-violet inner arch, one horizontal bar. Used as a
 * discreet brand motif instead of decorative SaaS iconography — flat
 * fills, no gradient, no glow.
 */
export default function AlcoveArch({ size = 40 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 200 200"
      aria-hidden="true"
      focusable="false"
      className="alcove-arch"
    >
      <path d="M30,175 L30,95 A70,70 0 0 1 170,95 L170,175 Z" fill="#534AB7" />
      <path d="M65,175 L65,105 A35,35 0 0 1 135,105 L135,175 Z" fill="#AFA9EC" />
      <rect x="65" y="141" width="70" height="11" fill="#534AB7" />
    </svg>
  );
}
