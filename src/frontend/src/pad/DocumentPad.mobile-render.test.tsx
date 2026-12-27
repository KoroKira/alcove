/**
 * Rendu document mobile (audit iPhone 2026-12-27, guide de démarrage en
 * Aperçu 390px). Chaque bloc reproduit un défaut vu en vidéo sur le vrai
 * DocumentPad : HTML brut dans le code inline, tracker d'habitude sans
 * boîte, decks éclatés, tableaux sans conteneur de défilement, mermaid
 * en thème sombre sur UI claire, et les payloads XSS de la même famille.
 */
import { render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import DocumentPad from './DocumentPad';
import type { Tab } from '../hooks/usePadTabs';
import { parseWikiLink } from '../lib/wikilinks';
import fr from '../i18n/locales/fr.json';
import en from '../i18n/locales/en.json';
import de from '../i18n/locales/de.json';
import es from '../i18n/locales/es.json';
import zhCN from '../i18n/locales/zh-CN.json';

const mermaidMock = vi.hoisted(() => ({
  initialize: vi.fn(),
  render: vi.fn(async (_id: string, _src: string) => ({ svg: '<svg class="mermaid-test-svg"></svg>' })),
}));

vi.mock('@monaco-editor/react', () => ({
  loader: { config: vi.fn() },
  default: ({ value, onChange, options }: { value: string; onChange: (value: string) => void; options: { readOnly?: boolean; ariaLabel?: string } }) => (
    <textarea aria-label={options.ariaLabel} value={value} readOnly={options.readOnly} onChange={event => onChange(event.target.value)} />
  ),
}));
vi.mock('monaco-editor/esm/vs/editor/editor.api', () => ({}));
vi.mock('monaco-editor/esm/vs/basic-languages/monaco.contribution', () => ({}));
vi.mock('monaco-vim', () => ({ initVimMode: vi.fn() }));
vi.mock('mermaid', () => ({ default: mermaidMock }));
vi.mock('../lib/slashCommands', () => ({ registerSlashCommands: vi.fn() }));
vi.mock('../hooks/useRelatedPads', () => ({ useRelatedPads: () => ({ related: [], notIndexed: false }) }));
vi.mock('../ui/ListenButton', () => ({ default: () => null }));

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

function tab(id: string, title: string): Tab {
  return {
    id, title, padType: 'document', ownerId: 'me', sharingPolicy: 'private',
    createdAt: '2026-12-27T00:00:00Z', updatedAt: '2026-12-27T00:00:00Z',
  } as Tab;
}

const SOURCE = tab('source-pad', 'Source');
const TARGET = tab('target-pad', 'Cible');

interface Options {
  tabs?: Tab[];
  targetContent?: string;
  theme?: 'light' | 'dark';
  globalThemeDark?: boolean;
}

async function renderPreview(content: string, opts: Options = {}) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/backlinks')) return response({ backlinks: [] });
    if (url.endsWith('/my-role')) return response({ role: 'owner' });
    if (url.includes('/target-pad')) return response({ content: opts.targetContent ?? '' });
    return response({ content, updated_at: 'version-1' });
  }));
  const { container } = render(
    <DocumentPad
      padId="source-pad"
      tabs={opts.tabs ?? [SOURCE, TARGET]}
      {...(opts.theme ? { theme: opts.theme } : {})}
      {...(opts.globalThemeDark !== undefined ? { globalThemeDark: opts.globalThemeDark } : {})}
    />,
  );
  const preview = () => container.querySelector('.document-pad__preview')!;
  await waitFor(() => expect(container.querySelector('.document-pad__preview')?.innerHTML || '').not.toBe(''), { timeout: 8000 });
  return { container, preview };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  mermaidMock.initialize.mockClear();
  mermaidMock.render.mockClear();
  delete (window as unknown as Record<string, unknown>).__xssMobile;
});

const RAW_HTML_RE = /<\/?span|class="|wikilink--|transclusion--|TRANSCLUSION_PLACEHOLDER|FLASHDECK_|HABIT_ITEM_|MERMAID_PLACEHOLDER/;

describe('défaut 1 : wikilink et transclusion dans le code restent littéraux', () => {
  it('le guide fr montre [[nom-du-pad]] et ![[nom-du-pad]] tels quels en code inline', async () => {
    const { preview } = await renderPreview(fr.onboarding.guide_content);
    const codes = [...preview().querySelectorAll('code')].map(c => c.textContent);
    expect(codes).toContain('[[nom-du-pad]]');
    expect(codes).toContain('![[nom-du-pad]]');
    for (const code of preview().querySelectorAll('code')) {
      expect(code.querySelector('*')).toBeNull();
      expect(code.textContent).not.toMatch(RAW_HTML_RE);
    }
    // Le lien vivant hors code reste un lien rouge.
    const live = [...preview().querySelectorAll('.wikilink--missing')].map(n => n.textContent);
    expect(live).toContain('mes-idées');
    expect(preview().textContent).not.toMatch(RAW_HTML_RE);
  }, 20000);

  it.each([
    ['en', en.onboarding.guide_content],
    ['de', de.onboarding.guide_content],
    ['es', es.onboarding.guide_content],
    ['zh-CN', zhCN.onboarding.guide_content],
  ])('le guide %s n’affiche aucun HTML brut dans son code inline', async (_loc, guide) => {
    const { preview } = await renderPreview(guide);
    for (const code of preview().querySelectorAll('code')) {
      expect(code.querySelector('*')).toBeNull();
      expect(code.textContent).not.toMatch(RAW_HTML_RE);
    }
    expect(preview().textContent).not.toMatch(RAW_HTML_RE);
  }, 20000);

  it('garde un wikilink vers un pad existant littéral dans le code inline et fencé', async () => {
    const { preview } = await renderPreview('Inline `[[Cible]]` et `![[Cible]]`\n\n```\n[[Cible]]\n![[Cible]]\n```\n');
    const codes = [...preview().querySelectorAll('code')].map(c => c.textContent);
    expect(codes).toContain('[[Cible]]');
    expect(codes).toContain('![[Cible]]');
    expect(codes.some(c => c?.includes('[[Cible]]\n![[Cible]]'))).toBe(true);
    expect(preview().querySelector('code a, code .wikilink, code .transclusion')).toBeNull();
    expect(preview().querySelector('.transclusion')).toBeNull();
  }, 20000);

  it('rend un wikilink trouvé cliquable hors code, texte voisin intact', async () => {
    const { preview } = await renderPreview('Voir [[Cible]] puis la suite.');
    const link = preview().querySelector('a.wikilink--found');
    expect(link?.getAttribute('data-pad-id')).toBe('target-pad');
    expect(link?.textContent).toBe('Cible');
    expect(preview().textContent).toContain('Voir Cible puis la suite.');
  }, 20000);

  it('rend un wikilink dans un callout', async () => {
    const { preview } = await renderPreview('> [!NOTE]\n> Voir [[Cible]] et [[absent]].');
    const body = preview().querySelector('.callout__body');
    expect(body?.querySelector('a.wikilink--found')?.textContent).toBe('Cible');
    expect(body?.querySelector('.wikilink--missing')?.textContent).toBe('absent');
    expect(body?.textContent).not.toContain('[[');
  }, 20000);

  it('rend un wikilink dans une citation, une liste et un titre', async () => {
    const { preview } = await renderPreview('> cite [[Cible]]\n\n- item [[Cible]]\n\n## Titre [[Cible]]\n');
    expect(preview().querySelector('blockquote a.wikilink--found')).not.toBeNull();
    expect(preview().querySelector('li a.wikilink--found')).not.toBeNull();
    expect(preview().querySelector('h2 a.wikilink--found')).not.toBeNull();
  }, 20000);

  it('embarque une transclusion réelle hors code, texte voisin intact', async () => {
    const { preview } = await renderPreview('Avant\n\n![[Cible]]\n\nApres', { targetContent: 'Contenu **cible**' });
    await waitFor(() => expect(preview().querySelector('.transclusion__body')?.textContent).toContain('Contenu cible'), { timeout: 8000 });
    expect(preview().textContent).toContain('Avant');
    expect(preview().textContent).toContain('Apres');
    expect(preview().textContent).not.toMatch(RAW_HTML_RE);
  }, 20000);

  it('embarque une transclusion dans un callout au lieu de laisser ![[…]] brut', async () => {
    const { preview } = await renderPreview('> [!NOTE]\n> Intro\n> ![[Cible]]\n> Fin', { targetContent: 'Contenu cible' });
    await waitFor(() => expect(preview().querySelector('.callout__body .transclusion__body')?.textContent).toContain('Contenu cible'), { timeout: 8000 });
    const body = preview().querySelector('.callout__body')!;
    expect(body.textContent).toContain('Intro');
    expect(body.textContent).toContain('Fin');
    expect(preview().textContent).not.toContain('![[');
    expect(preview().textContent).not.toMatch(RAW_HTML_RE);
  }, 20000);

  it('garde une transclusion dans sa citation', async () => {
    const { preview } = await renderPreview('> Avant\n> ![[Cible]]\n> Apres', { targetContent: 'Contenu cible' });
    await waitFor(() => expect(preview().querySelector('blockquote .transclusion__body')?.textContent).toContain('Contenu cible'), { timeout: 8000 });
    const quote = preview().querySelector('blockquote')!;
    expect(quote.textContent).toContain('Avant');
    expect(quote.textContent).toContain('Apres');
  }, 20000);

  it('transclusion imbriquée : le contenu embarqué garde son code littéral et rend ![[x]] en lien, pas « !lien »', async () => {
    const { preview } = await renderPreview('![[Cible]]', {
      targetContent: 'Code `[[Source]]` ici.\n\nRenvoi ![[Source]] et lien [[Source]].',
    });
    await waitFor(() => expect(preview().querySelector('.transclusion__body')).not.toBeNull(), { timeout: 8000 });
    const body = preview().querySelector('.transclusion__body')!;
    expect([...body.querySelectorAll('code')].map(c => c.textContent)).toContain('[[Source]]');
    expect(body.querySelector('code *')).toBeNull();
    expect(body.querySelectorAll('a.wikilink--found').length).toBe(2);
    expect(body.textContent).not.toContain('!Source');
    expect(body.textContent).not.toMatch(RAW_HTML_RE);
  }, 20000);
});

describe('XSS : payloads littéraux et inertes', () => {
  const PAYLOADS = [
    '<img src=x onerror="window.__xssMobile=1">',
    '<svg onload="window.__xssMobile=2"></svg>',
    '<b onclick="window.__xssMobile=3">b</b>',
  ];

  it.each(PAYLOADS)('label de wikilink %s : texte littéral, aucun élément injecté', async (payload) => {
    const { preview } = await renderPreview(`Avant [[absent|${payload}]] apres et [[Cible|${payload}]].`);
    const missing = preview().querySelector('.wikilink--missing');
    const found = preview().querySelector('a.wikilink--found');
    expect(missing?.textContent).toBe(payload);
    expect(found?.textContent).toBe(payload);
    expect(preview().querySelector('img, svg, b, [onerror], [onload], [onclick]')).toBeNull();
    expect(preview().textContent).toContain('Avant');
    expect(preview().textContent).toContain('apres');
    expect((window as unknown as Record<string, unknown>).__xssMobile).toBeUndefined();
  }, 20000);

  it.each(PAYLOADS)('transclusion manquante, callout, habit et deck %s : inertes', async (payload) => {
    const content = `![[${payload}]]\n\n> [!NOTE]\n> [[${payload}]]\n\n- [ ] ${payload} :: habit\n\nQ: ${payload}\nA: ${payload}\n`;
    const { preview } = await renderPreview(content);
    await waitFor(() => expect(preview().querySelector('.habit-tracker__name')).not.toBeNull(), { timeout: 8000 });
    // A `/` in the payload reads as a folder path: the label is its last
    // segment (wikilink semantics), still plain text.
    const label = parseWikiLink(payload).label;
    expect(preview().querySelector('.transclusion--missing')?.textContent).toBe(`![[${label}]]`);
    expect(preview().querySelector('.callout__body .wikilink--missing')?.textContent).toBe(label);
    expect(preview().querySelector('.habit-tracker__name')?.textContent).toBe(payload);
    expect(preview().querySelector('.flashdeck__text')?.textContent).toBe(payload);
    expect(preview().querySelector('img, svg:not(.lucide), b, [onerror], [onload], [onclick]')).toBeNull();
    expect((window as unknown as Record<string, unknown>).__xssMobile).toBeUndefined();
  }, 20000);

  it('titre de pad transcluse avec HTML : échappé dans l’en-tête', async () => {
    const title = '<img src=x onerror="window.__xssMobile=4">';
    const evil = tab('target-pad', title);
    const { preview } = await renderPreview(`![[${title}]]`, { tabs: [SOURCE, evil], targetContent: 'ok' });
    // Avant le chargement (puce « … ») comme après (en-tête embarqué).
    expect(preview().querySelector('img')).toBeNull();
    await waitFor(() => expect(preview().querySelector('.transclusion__title')?.textContent).toBe(title), { timeout: 8000 });
    expect(preview().querySelector('img')).toBeNull();
    expect((window as unknown as Record<string, unknown>).__xssMobile).toBeUndefined();
  }, 20000);

  it('maths : payload dans $…$ reste du texte', async () => {
    const { preview } = await renderPreview('Formule $<img src=x onerror="window.__xssMobile=5">$ fin');
    expect(preview().querySelector('img, [onerror]')).toBeNull();
    expect(preview().textContent).toContain('fin');
    expect((window as unknown as Record<string, unknown>).__xssMobile).toBeUndefined();
  }, 20000);

  it('mermaid : un SVG renvoyé avec un label img onerror reste inerte', async () => {
    mermaidMock.render.mockImplementationOnce(async () => ({
      svg: '<svg class="mermaid-test-svg"><foreignObject><div><img src=x onerror="window.__xssMobile=6"><span>Idée</span></div></foreignObject></svg>',
    }));
    const { preview } = await renderPreview('```mermaid\nflowchart LR\n  A["<img src=x onerror=window.__xssMobile=6>"] --> B\n```');
    await waitFor(() => expect(preview().querySelector('.mermaid-rendered')).not.toBeNull(), { timeout: 8000 });
    expect(preview().querySelector('[onerror]')).toBeNull();
    expect(preview().querySelector('.mermaid-rendered')?.textContent).toContain('Idée');
    expect((window as unknown as Record<string, unknown>).__xssMobile).toBeUndefined();
  }, 20000);
});

describe('défaut 4 : tracker d’habitude en une boîte', () => {
  it('écrit label, case et 7 points dans un wrapper .habit-tracker', async () => {
    const { preview } = await renderPreview('Avant\n\n- [ ] Boire de l\'eau :: habit\n\nApres');
    await waitFor(() => expect(preview().querySelector('.habit-tracker__name')).not.toBeNull(), { timeout: 8000 });
    const tracker = preview().querySelector('.habit-item > .habit-tracker');
    expect(tracker).not.toBeNull();
    expect(tracker?.querySelector('.habit-tracker__label .habit-tracker__check')).not.toBeNull();
    expect(tracker?.querySelectorAll('.habit-tracker__grid .habit-tracker__dot').length).toBe(7);
    expect(tracker?.querySelector('.habit-tracker__name')?.textContent).toBe('Boire de l\'eau');
    expect(preview().textContent).toContain('Avant');
    expect(preview().textContent).toContain('Apres');
  }, 20000);
});

describe('défaut 5 : paires Q/A séparées par des lignes vides', () => {
  it('le guide fr rend un seul deck de 2 cartes', async () => {
    const { preview } = await renderPreview(fr.onboarding.guide_content);
    await waitFor(() => expect(preview().querySelector('.flashdeck__counter')).not.toBeNull(), { timeout: 8000 });
    const decks = preview().querySelectorAll('.flashdeck');
    expect(decks.length).toBe(1);
    expect(decks[0]?.querySelector('.flashdeck__counter')?.textContent).toBe('1 / 2');
  }, 20000);

  it('ne fusionne pas deux decks séparés par du texte ou un titre', async () => {
    const { preview } = await renderPreview('Q: a\nA: b\n\nTexte\n\nQ: c\nA: d\n\n## Titre\n\nQ: e\nA: f\n');
    await waitFor(() => expect(preview().querySelectorAll('.flashdeck__counter').length).toBe(3), { timeout: 8000 });
    expect([...preview().querySelectorAll('.flashdeck__counter')].map(n => n.textContent)).toEqual(['1 / 1', '1 / 1', '1 / 1']);
    expect(preview().textContent).toContain('Texte');
    expect(preview().querySelector('h2')?.textContent).toBe('Titre');
  }, 20000);

  it('groupe les paires séparées par des lignes vides dans une citation, sans doublon', async () => {
    const { preview } = await renderPreview('> Q: a\n> A: b\n>\n> Q: c\n> A: d\n\nfin');
    await waitFor(() => expect(preview().querySelector('blockquote .flashdeck__counter')).not.toBeNull(), { timeout: 8000 });
    expect(preview().querySelectorAll('.flashdeck').length).toBe(1);
    expect(preview().querySelector('.flashdeck__counter')?.textContent).toBe('1 / 2');
    expect(preview().textContent).toContain('fin');
  }, 20000);
});

describe('défaut 7 : tableaux dans un conteneur de défilement', () => {
  it('enveloppe chaque table markdown (preview et transclusion) dans .table-scroll', async () => {
    const table = '| A | B |\n|---|---|\n| 1 | 2 |\n';
    const { preview } = await renderPreview(`${table}\n![[Cible]]\n`, { targetContent: table });
    await waitFor(() => expect(preview().querySelector('.transclusion__body table')).not.toBeNull(), { timeout: 8000 });
    const tables = [...preview().querySelectorAll('table')];
    expect(tables.length).toBe(2);
    for (const t of tables) expect(t.parentElement?.classList.contains('table-scroll')).toBe(true);
  }, 20000);
});

describe('défaut 8 : mermaid suit le thème global', () => {
  it.each([
    ['UI claire, pad sombre par défaut', undefined, false, 'light'],
    ['UI sombre', undefined, true, 'dark'],
    ['pad clair', 'light' as const, true, 'light'],
  ])('%s', async (_name, theme, globalThemeDark, expected) => {
    const { preview } = await renderPreview('```mermaid\nflowchart LR\n  A --> B\n```', {
      ...(theme ? { theme } : {}),
      globalThemeDark,
    });
    await waitFor(() => expect(preview().querySelector('.mermaid-rendered')).not.toBeNull(), { timeout: 8000 });
    const config = mermaidMock.initialize.mock.calls.at(-1)?.[0] as Record<string, unknown>;
    expect(config.securityLevel).toBe('strict');
    expect(config.theme).toBe('base');
    const vars = config.themeVariables as Record<string, string>;
    expect(vars.primaryBorderColor?.toLowerCase()).toBe('#534ab7');
    expect(vars.darkMode).toBe(expected === 'dark');
  }, 20000);
});
