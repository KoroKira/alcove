export interface FormatOptions { maxLength?: number }

/** Titre affiché d'un pad : tronqué avec une ellipse au-delà de maxLength. */
export function formatTitle(title: string, opts: FormatOptions = {}): string {
  const max = opts.maxLength ?? 60;
  return title.length > max ? title.slice(0, max - 1) + '…' : title;
}
