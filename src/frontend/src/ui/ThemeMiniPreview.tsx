import React from 'react';
import type { Theme } from '../themes';

/**
 * Matte miniature of the real interface (sidebar, pad card, text lines)
 * painted with the theme's own tokens. No gradients, no glow: what the
 * gallery shows is what applying the theme actually looks like.
 */
export default function ThemeMiniPreview({ theme }: { theme: Theme }) {
  const v = theme.vars;
  const bg0 = v['--ap-bg0'] ?? '#888';
  const bg1 = v['--ap-bg1'] ?? bg0;
  const bg2 = v['--ap-bg2'] ?? bg1;
  const bg3 = v['--ap-bg3'] ?? bg2;
  const sidebar = v['--ap-sidebar-bg'] ?? bg1;
  const text0 = v['--ap-text0'] ?? '#888';
  const text2 = v['--ap-text2'] ?? text0;
  const accent = v['--ap-accent'] ?? '#534ab7';
  const onAccent = v['--ap-on-accent'] ?? '#fff';
  return (
    <div className="theme-mini" style={{ background: bg0 }} aria-hidden="true">
      <div className="theme-mini__sidebar" style={{ background: sidebar }}>
        <span className="theme-mini__arch" style={{ borderColor: accent }} />
        <span className="theme-mini__nav theme-mini__nav--active" style={{ background: accent }} />
        <span className="theme-mini__nav" style={{ background: text2 }} />
        <span className="theme-mini__nav theme-mini__nav--short" style={{ background: text2 }} />
        <span className="theme-mini__nav" style={{ background: text2 }} />
      </div>
      <div className="theme-mini__main">
        <span className="theme-mini__title" style={{ background: text0 }} />
        <span className="theme-mini__line" style={{ background: text2 }} />
        <div className="theme-mini__card" style={{ background: bg1, borderColor: bg3 }}>
          <span className="theme-mini__chip" style={{ background: accent, color: onAccent }} />
          <span className="theme-mini__line theme-mini__line--card" style={{ background: text0 }} />
          <span className="theme-mini__line theme-mini__line--card-short" style={{ background: text2 }} />
        </div>
        <div className="theme-mini__row">
          <span className="theme-mini__block" style={{ background: bg2 }} />
          <span className="theme-mini__block theme-mini__block--accent" style={{ background: accent }} />
          <span className="theme-mini__block" style={{ background: bg2 }} />
        </div>
      </div>
    </div>
  );
}
