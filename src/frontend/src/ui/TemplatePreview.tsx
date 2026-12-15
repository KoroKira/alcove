import React from 'react';
import './TemplatePreview.scss';

/**
 * Miniature real-content preview for template cards (anti-slop lot 7).
 * Replaces the decorative emoji tile: canvas templates render their own
 * rectangles/labels scaled down in matte neutrals (the template's pastel
 * element colours are deliberately not reproduced), document templates
 * render their first markdown lines. Violet stays a rare accent.
 */

type CanvasElement = {
  type?: string;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  text?: string;
};

const stripEmoji = (s: string) =>
  s.replace(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]/gu, '').trim();

export function CanvasTemplatePreview({ elements }: { elements: unknown[] }) {
  const els = (elements as CanvasElement[]).filter(
    e => typeof e?.x === 'number' && typeof e?.y === 'number',
  );
  if (!els.length) {
    return (
      <span className="tpl-preview tpl-preview--blank" aria-hidden="true">
        <svg viewBox="0 0 200 200" className="tpl-preview__arch">
          <path d="M30,175 L30,95 A70,70 0 0 1 170,95 L170,175 Z" fill="none" stroke="var(--ap-accent)" strokeWidth="7" strokeDasharray="10 9" />
          <rect x="65" y="141" width="70" height="11" fill="var(--ap-accent2, #AFA9EC)" />
        </svg>
      </span>
    );
  }
  const minX = Math.min(...els.map(e => e.x!));
  const minY = Math.min(...els.map(e => e.y!));
  const maxX = Math.max(...els.map(e => e.x! + (e.width ?? 0)));
  const maxY = Math.max(...els.map(e => e.y! + (e.height ?? 0)));
  const pad = 24;
  return (
    <span className="tpl-preview" aria-hidden="true">
      <svg
        viewBox={`${minX - pad} ${minY - pad} ${maxX - minX + pad * 2} ${maxY - minY + pad * 2}`}
        preserveAspectRatio="xMidYMid meet"
        className="tpl-preview__svg"
      >
        {els.filter(e => e.type === 'rectangle' || e.type === 'ellipse').map((e, i) =>
          e.type === 'ellipse' ? (
            <ellipse key={i} cx={e.x! + (e.width ?? 0) / 2} cy={e.y! + (e.height ?? 0) / 2}
              rx={(e.width ?? 0) / 2} ry={(e.height ?? 0) / 2}
              fill="var(--ap-bg2)" stroke="var(--ap-bg3)" strokeWidth="3" />
          ) : (
            <rect key={i} x={e.x} y={e.y} width={e.width} height={e.height} rx="10"
              fill="var(--ap-bg2)" stroke="var(--ap-bg3)" strokeWidth="3" />
          ),
        )}
        {els.filter(e => e.type === 'text' && e.text && stripEmoji(e.text)).slice(0, 14).map((e, i) => (
          <text key={i} x={e.x} y={(e.y ?? 0) + 30} fontSize="30" fill="var(--ap-text2)">
            {stripEmoji(e.text!).slice(0, 22)}
          </text>
        ))}
      </svg>
    </span>
  );
}

export function MarkdownTemplatePreview({ content }: { content: string }) {
  const lines = content
    .split('\n')
    .map(raw => {
      const heading = /^#{1,3}\s/.test(raw);
      const text = raw
        .replace(/^#{1,6}\s*/, '')
        .replace(/^>\s?(\[!NOTE\]\s*)?/, '')
        .replace(/^[-*]\s*(\[[ x]\]\s*)?/, '– ')
        .replace(/\|/g, ' ')
        .trim();
      return { heading, text: stripEmoji(text) };
    })
    .filter(l => l.text && !/^[-: ]+$/.test(l.text))
    .slice(0, 5);
  if (!lines.length) {
    return (
      <span className="tpl-preview tpl-preview--blank" aria-hidden="true">
        <svg viewBox="0 0 200 200" className="tpl-preview__arch">
          <path d="M30,175 L30,95 A70,70 0 0 1 170,95 L170,175 Z" fill="none" stroke="var(--ap-accent)" strokeWidth="7" strokeDasharray="10 9" />
          <rect x="65" y="141" width="70" height="11" fill="var(--ap-accent2, #AFA9EC)" />
        </svg>
      </span>
    );
  }
  return (
    <span className="tpl-preview tpl-preview--md" aria-hidden="true">
      {lines.map((l, i) => (
        <span key={i} className={l.heading ? 'tpl-preview__line tpl-preview__line--head' : 'tpl-preview__line'}>
          {l.text}
        </span>
      ))}
    </span>
  );
}
