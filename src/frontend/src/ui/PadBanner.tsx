import { memo, useMemo, useState } from 'react';
import { patternFor, type Banner, type CardFallback } from '../lib/padBanner';
import './PadBanner.scss';

export const PadBanner = memo(function PadBanner({ id, title, banner, url, text, fallback = 'generated' }: {
  id: string;
  title: string;
  banner?: Partial<Banner> | undefined;
  url?: string | undefined;
  text?: string | undefined;
  fallback?: CardFallback;
}) {
  const [failed, setFailed] = useState<string>();
  const pattern = useMemo(() => patternFor(id, title, banner), [id, title, banner]);
  const showImage = url && failed !== url;
  // Explicit generated choice always renders the pattern; otherwise a
  // pad without image falls back to the generated banner (default) or
  // the content excerpt, per the local preference.
  const showText = !showImage && banner?.kind !== 'generated' && fallback === 'text';
  return (
    <span className="pad-banner" aria-hidden="true">
      {showImage ? (
        <img src={url} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(url)} />
      ) : showText ? (
        <span className="pad-banner__text">{text}</span>
      ) : (
        <svg viewBox="0 0 320 180" preserveAspectRatio="xMidYMid slice" focusable="false">
          <rect width="320" height="180" fill={pattern.background} />
          <g transform={`rotate(${pattern.angle} 160 90)`}>
            {pattern.paths.map((path, i) => <path key={i} {...path} />)}
          </g>
        </svg>
      )}
    </span>
  );
});
