import { memo, useMemo, useState } from 'react';
import { patternFor, type Banner } from '../lib/padBanner';
import './PadBanner.scss';

export const PadBanner = memo(function PadBanner({ id, title, banner, url }: {
  id: string;
  title: string;
  banner?: Partial<Banner> | undefined;
  url?: string | undefined;
}) {
  const [failed, setFailed] = useState<string>();
  const pattern = useMemo(() => patternFor(id, title, banner), [id, title, banner]);
  return (
    <span className="pad-banner" aria-hidden="true">
      {url && failed !== url ? (
        <img src={url} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(url)} />
      ) : (
        <svg viewBox="0 0 320 96" preserveAspectRatio="xMidYMid slice" focusable="false">
          <rect width="320" height="96" fill={pattern.background} />
          <g transform={`rotate(${pattern.angle} 160 48)`}>
            {pattern.paths.map((path, i) => <path key={i} {...path} />)}
          </g>
        </svg>
      )}
    </span>
  );
});
