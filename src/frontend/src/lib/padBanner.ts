export const motifs = ['arcs', 'points', 'diagonales', 'vagues', 'cercles', 'losanges', 'rayures', 'constellation'] as const;
export type Motif = typeof motifs[number];
export const palettes = {
  violet: ['#534AB7', '#AFA9EC', '#7870CE'],
  iris: ['#494678', '#BAB7E3', '#7774AD'],
  prune: ['#654565', '#D4ACCA', '#946C90'],
  indigo: ['#354878', '#A6BAE2', '#647FB5'],
  brume: ['#ACABCA', '#474667', '#8583AC'],
  lilas: ['#BBAED6', '#604D84', '#947FB6'],
} as const;
export type Palette = keyof typeof palettes;
export const paletteNames = Object.keys(palettes) as Palette[];
export interface Banner {
  kind: 'auto' | 'generated' | 'custom';
  motif?: Motif;
  palette?: Palette;
  seed_salt?: string | number;
  url?: string;
  can_edit: boolean;
}

// The sidebar can edit a pad while its dashboard cards stay mounted.
const changed = 'alcove:pad-banner-changed';
export function announceBanner(id: string, banner: Banner) {
  window.dispatchEvent(new CustomEvent(changed, { detail: { id, banner } }));
}

export function observeBanners(update: (id: string, banner: Banner) => void) {
  const receive = (event: Event) => {
    const { id, banner } = (event as CustomEvent<{ id: string; banner: Banner }>).detail;
    update(id, banner);
  };
  window.addEventListener(changed, receive);
  return () => window.removeEventListener(changed, receive);
}

// Precedence: custom upload > explicit generated choice (motif/palette/
// shuffle) > content/PDF image > imported thumbnail > generated auto.
// An explicit generated choice must beat the content image, otherwise
// personalising a pad that has an image changes nothing on the card.
// Fallback when a pad has no image at all: the generated violet
// banner by default (Guilhem's verdict 2026-12-30, reversing the
// Recall-style text-excerpt default of 2026-12-29), or a plain
// content excerpt when the user chooses it. There is no generic
// server-side user-preference store (only notification booleans),
// so this is a documented local preference, chosen in the banner
// menu; an explicit per-pad kind:'generated' choice always beats
// it. Only an explicitly stored 'text' keeps the excerpt: no
// stored choice (new user, never chose) means generated, and a
// stored choice is never overwritten by the new default.
export type CardFallback = 'text' | 'generated';
const fallbackKey = 'alcove-card-fallback';
const fallbackChanged = 'alcove:card-fallback-changed';
export function getCardFallback(): CardFallback {
  try {
    return localStorage.getItem(fallbackKey) === 'text' ? 'text' : 'generated';
  } catch { return 'generated'; }
}
export function setCardFallback(value: CardFallback) {
  try { localStorage.setItem(fallbackKey, value); } catch { /* private mode */ }
  window.dispatchEvent(new CustomEvent(fallbackChanged, { detail: value }));
}
export function observeCardFallback(update: (value: CardFallback) => void) {
  const receive = (event: Event) => update((event as CustomEvent<CardFallback>).detail);
  window.addEventListener(fallbackChanged, receive);
  return () => window.removeEventListener(fallbackChanged, receive);
}

export function coverFor(banner?: Banner, image?: string, thumbnail?: string) {
  if (banner?.kind === 'custom' && banner.url) return banner.url;
  if (banner?.kind === 'generated') return undefined;
  return image || thumbnail || undefined;
}

export function patternFor(id: string, title: string, options: Partial<Banner> = {}) {
  let seed = 2166136261;
  for (const char of JSON.stringify([id, title, options.seed_salt ?? ''])) {
    seed = Math.imul(seed ^ char.codePointAt(0)!, 16777619);
  }
  const random = (limit: number) => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return Math.floor(seed / 4294967296 * limit);
  };
  const defaultMotif = motifs[random(motifs.length)]!;
  const defaultPalette = paletteNames[random(paletteNames.length)]!;
  const motif = options.motif && motifs.includes(options.motif) ? options.motif : defaultMotif;
  const palette = options.palette && paletteNames.includes(options.palette) ? options.palette : defaultPalette;
  const [background, ink, accent] = palettes[palette];
  const angle = random(13) - 6;
  // Shift the whole pattern by up to half a period. Small variations in
  // spacing keep pads with the same phase visually distinct.
  const phase = motif === 'rayures' ? random(31) - 15
    : motif === 'diagonales' ? random(38) - 19
    : motif === 'vagues' ? random(14) - 7 : 0;
  // Paths in the 320 × 180 (16:9) banner zone. Stripes and diagonals
  // extend past the edges so rotation never bares a corner.
  const paths = Array.from({ length: motif === 'points' ? 32 : 12 }, (_, i) => {
    const x = (i % 8) * 44 + random(24);
    const y = random(180);
    const r = 12 + random(28);
    const color = i % 3 ? accent : ink;
    const line = (d: string, width: number) => ({ d, stroke: color, strokeWidth: width, fill: 'none' });
    const circle = (radius: number, cy = y) =>
      `M${x-radius} ${cy}a${radius} ${radius} 0 1 0 ${2*radius} 0a${radius} ${radius} 0 1 0 ${-2*radius} 0`;
    switch (motif) {
      case 'arcs': return line(`M${x-r} ${y}a${r} ${r} 0 0 1 ${2*r} 0`, 5 + random(9));
      case 'points': return { d: circle(3 + random(6), Math.floor(i/8)*45 + random(28)), fill: color };
      case 'diagonales': return line(`M${i * 38 - 110 + phase + x % 9 - 4} 215l110 -250`, r/2);
      case 'vagues': return line(`M-20 ${i * 24 - 40 + phase + y % 5 - 2}q45 ${r} 90 0t90 0t90 0t90 0`, 3 + random(5));
      case 'cercles': return { d: circle(r), fill: color };
      case 'losanges': return { d: `M${x} ${y-r}l${r} ${r} -${r} ${r} -${r} -${r}Z`, fill: color };
      case 'rayures': return line(`M${i * 31 - 10 + phase + x % 9 - 4} -40v260`, r/2);
      case 'constellation': return line(`M${x} ${y}l${r} ${random(110)-55} 34 ${random(90)-45}${circle(3)}`, 2);
    }
  });
  return { motif, palette, background, paths, angle };
}
