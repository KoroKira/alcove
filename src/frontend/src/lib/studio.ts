import { escapeHtmlText as esc } from './exportUtils';

export interface Source { id: string; title: string; content: string; truncated: boolean }
export interface Labels { intro: string; key: string; end: string; line: string; figures: string; slides: string; info: string }
interface Passage { heading: string; quote: string; line: number }

// Only whole lines. Never turn a cut-off sentence into a claim.
export function passages(source: Source): Passage[] {
  const lines = source.content.slice(0, 20000).split('\n');
  if (source.truncated || source.content.length > 20000) lines.pop();
  const groups: Passage[][] = [];
  let heading = '';
  let group: Passage[] = [];
  let fence = '';
  lines.forEach((raw, i) => {
    const quote = raw.trim();
    const marker = quote.match(/^```|^~~~/)?.[0];
    if (marker) {
      if (!fence) fence = marker;
      else if (marker === fence) fence = '';
      return;
    }
    if (fence || !quote) return;
    const title = quote.match(/^#{1,6}\s+(.+)/);
    if (title) {
      heading = title[1]!.length <= 100 ? title[1]! : '';
      group = [];
      return;
    }
    if (quote.length > 260 || !/[\p{L}\p{N}]/u.test(quote) || /^(?:!\[|<)/.test(quote)) return;
    if (!group.length) groups.push(group);
    group.push({ heading, quote, line: i + 1 });
  });
  const selected = groups.slice(0, 8).map(g => g[0]!);
  const rest = groups.slice(0, 8).flatMap(g => g.slice(1));
  const closing = groups.slice(0, 8).at(-1)?.at(-1);
  if (closing && !selected.includes(closing)) {
    if (selected.length === 8) selected.pop();
    selected.push(closing);
  }
  for (const p of [...rest.filter(p => /\d/.test(p.quote)), ...rest]) {
    if (selected.length >= 8) break;
    if (!selected.includes(p)) selected.push(p);
  }
  return selected.sort((a, b) => a.line - b.line);
}

export function studio(source: Source, labels: Labels, date = new Date().toISOString()) {
  const points = passages(source);
  const origin = [source.title, source.id, date].join(' · ');
  const cite = (p: Passage) => labels.line + ' ' + p.line;
  const segments = points.map((p, i) => ({
    ...p, label: i === 0 ? labels.intro : i === points.length - 1 ? labels.end : labels.key,
    citation: cite(p),
  }));
  const speech = segments.map(s => s.label + '. ' + s.quote).join('\n').slice(0, 2400);
  const script = [origin, ...segments.map(s => s.label + ' [' + s.citation + ']\n« ' + s.quote + ' »')].join('\n\n');

  function html(deck: boolean) {
    const title = deck ? labels.slides : labels.info;
    const footer = '<footer>' + esc(origin) + '</footer>';
    const card = (p: Passage, i: number) => {
      const number = p.quote.replace(/^\d+[.)]\s+/, '').match(/\d+(?:[.,]\d+)?(?: ?%)?/);
      const quote = p.quote.split(/([+−-]?\d+(?:[.,]\d+)?(?: ?%)?)/g)
        .map((part, index) => index % 2 ? '<b>' + esc(part) + '</b>' : esc(part)).join('');
      return `<article><small>${i + 1} / ${points.length} · ${esc(cite(p))}</small>
        <h2>${esc(p.heading || (number ? labels.figures : labels.key))}</h2>
        <blockquote>« ${quote} »</blockquote></article>`;
    };
    const cover = `<header><small>Alcove · ${esc(title)}</small><h1>${esc(source.title)}</h1></header>`;
    const body = deck
      ? [cover, ...points.map(card)].map((item, i) =>
        `<section id="s${i}">${item}${footer}<nav>${i ? `<a href="#s${i-1}">←</a>` : ''} ${i+1} / ${points.length+1} ${i < points.length ? `<a href="#s${i+1}">→</a>` : ''}</nav></section>`).join('')
      : cover + '<main>' + points.map(card).join('') + '</main>' + footer;
    return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(source.title)} · ${esc(title)}</title>
<style>
*{box-sizing:border-box}body{margin:auto;max-width:1080px;padding:0 5vw;color:#252338;background:#faf9fd;font:17px/1.45 system-ui;overflow-wrap:anywhere}
header,footer,nav{padding:1.2rem 0}h1{font-size:clamp(2rem,5vw,4rem);line-height:1.1;margin:.3em 0}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:1rem}
article{background:white;border-top:4px solid #534AB7;padding:1.2rem}small,h2,a{color:#534AB7;font-weight:650}
b{color:#534AB7;font-size:1.16em;font-variant-numeric:tabular-nums}h2,blockquote{margin:.5em 0}footer{font-size:14px;color:#565369}section{min-height:100vh;display:grid;align-content:center;font-size:clamp(18px,3vw,32px)}
nav{text-align:center;font-size:18px}a{padding:12px;text-decoration:none}section{break-after:page}
</style>${body}${deck ? `<script>
const slides=Array.from(document.querySelectorAll('section'));
document.addEventListener('keydown',e=>{
 if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
 const i=slides.reduce((best,s,j)=>Math.abs(s.getBoundingClientRect().top)<Math.abs(slides[best].getBoundingClientRect().top)?j:best,0);
 const next=slides[i+(e.key==='ArrowRight'?1:-1)];
 if(next)location.hash=next.id;
});
</script>` : ''}`;
  }
  return { origin, segments, speech, script, html };
}
