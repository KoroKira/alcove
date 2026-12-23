import i18n from '../i18n';

export interface CanvasTemplate {
  id: string;
  /** Localized at access time (active UI language). */
  name: string;
  description: string;
  /** i18n keys under `templates.*`. */
  titleKey: string;
  descKey: string;
  /** Built fresh on each access so element labels and the date use
   * the language active at the moment of use (preview or creation),
   * never the language that happened to be active at import. */
  elements: unknown[];
  appState?: Partial<{ gridModeEnabled: boolean; viewBackgroundColor: string }>;
}

const W = 1000;

const text = (x: number, y: number, value: string, size = 20, bold = false) => ({
  type: 'text', id: `t_${Math.random().toString(36).slice(2,9)}`,
  x, y, width: 400, height: size * 1.5,
  angle: 0, strokeColor: '#cdd6f4', backgroundColor: 'transparent',
  fillStyle: 'solid', strokeWidth: 1, strokeStyle: 'solid',
  roughness: 0, opacity: 100, groupIds: [], roundness: null,
  seed: Math.floor(Math.random() * 99999),
  version: 1, versionNonce: 1, isDeleted: false,
  boundElements: null, updated: Date.now(), link: null, locked: false,
  text: value, fontSize: size, fontFamily: 1,
  textAlign: 'left', verticalAlign: 'top',
  baseline: size * 1.2, containerId: null, originalText: value,
  lineHeight: 1.25,
  fontWeight: bold ? 700 : 400,
});

const rect = (x: number, y: number, w: number, h: number, bg = 'transparent', stroke = '#45475a') => ({
  type: 'rectangle', id: `r_${Math.random().toString(36).slice(2,9)}`,
  x, y, width: w, height: h,
  angle: 0, strokeColor: stroke, backgroundColor: bg,
  fillStyle: bg === 'transparent' ? 'hachure' : 'solid',
  strokeWidth: 1, strokeStyle: 'solid', roughness: 0, opacity: 100,
  groupIds: [], roundness: { type: 3, value: 10 }, seed: Math.floor(Math.random() * 99999),
  version: 1, versionNonce: 1, isDeleted: false,
  boundElements: null, updated: Date.now(), link: null, locked: false,
});

type TemplateDef = Pick<CanvasTemplate, 'id' | 'titleKey' | 'descKey' | 'appState'> & {
  build: () => unknown[];
};

const defineTemplate = (def: TemplateDef): CanvasTemplate => ({
  id: def.id,
  titleKey: def.titleKey,
  descKey: def.descKey,
  ...(def.appState ? { appState: def.appState } : {}),
  get name() { return i18n.t(def.titleKey); },
  get description() { return i18n.t(def.descKey); },
  get elements() { return def.build(); },
});

const t = (key: string, options: Record<string, string | number> = {}) => i18n.t(key, options);

export const CANVAS_TEMPLATES: CanvasTemplate[] = [
  defineTemplate({
    id: 'blank',
    titleKey: 'templates.canvas_blank',
    descKey: 'templates.canvas_blank_desc',
    build: () => [],
  }),

  defineTemplate({
    id: 'meeting',
    titleKey: 'templates.canvas_meeting',
    descKey: 'templates.canvas_meeting_desc',
    build: () => [
      text(60, 40, t('templates.canvas_meeting'), 32, true),
      text(60, 100, new Date().toLocaleDateString(i18n.language), 16),

      rect(60, 150, W - 120, 160, '#1e1e2e', '#89b4fa'),
      text(80, 160, t('templates.canvas_participants'), 14, true),
      text(80, 185, '• ', 14),
      text(80, 210, '• ', 14),
      text(80, 235, '• ', 14),
      text(80, 260, '• ', 14),

      rect(60, 330, W - 120, 220, '#1e1e2e', '#a6e3a1'),
      text(80, 340, t('templates.canvas_agenda'), 14, true),
      text(80, 365, '1. ', 14),
      text(80, 390, '2. ', 14),
      text(80, 415, '3. ', 14),
      text(80, 440, '4. ', 14),
      text(80, 465, '5. ', 14),

      rect(60, 570, (W - 150) / 2, 240, '#1e1e2e', '#cba6f7'),
      text(80, 580, t('templates.canvas_notes'), 14, true),

      rect(60 + (W - 150) / 2 + 30, 570, (W - 150) / 2, 240, '#1e1e2e', '#f9e2af'),
      text(80 + (W - 150) / 2 + 30, 580, t('templates.canvas_actions'), 14, true),
    ],
  }),

  defineTemplate({
    id: 'brainstorm',
    titleKey: 'templates.canvas_brainstorm',
    descKey: 'templates.canvas_brainstorm_desc',
    build: () => [
      rect(430, 280, 140, 60, '#89b4fa', '#89b4fa'),
      text(445, 295, t('templates.canvas_central_idea'), 14, true),

      rect(100, 120, 130, 50, '#a6e3a1', '#a6e3a1'),
      text(110, 135, t('templates.canvas_branch', { n: 1 }), 14),

      rect(770, 120, 130, 50, '#f38ba8', '#f38ba8'),
      text(780, 135, t('templates.canvas_branch', { n: 2 }), 14),

      rect(100, 440, 130, 50, '#f9e2af', '#f9e2af'),
      text(110, 455, t('templates.canvas_branch', { n: 3 }), 14),

      rect(770, 440, 130, 50, '#cba6f7', '#cba6f7'),
      text(780, 455, t('templates.canvas_branch', { n: 4 }), 14),
    ],
    appState: { viewBackgroundColor: '#0d0d1a' },
  }),

  defineTemplate({
    id: 'kanban',
    titleKey: 'templates.canvas_kanban',
    descKey: 'templates.canvas_kanban_desc',
    build: () => [
      text(60, 40, t('templates.padType_kanban'), 28, true),

      // To do
      rect(60, 100, 280, 500, '#1e1e2e', '#f38ba8'),
      text(80, 110, t('templates.canvas_todo'), 15, true),
      rect(70, 140, 260, 60, '#313244', '#45475a'),
      text(82, 155, t('templates.canvas_task', { n: 1 }), 13),
      rect(70, 210, 260, 60, '#313244', '#45475a'),
      text(82, 225, t('templates.canvas_task', { n: 2 }), 13),

      // In progress
      rect(360, 100, 280, 500, '#1e1e2e', '#f9e2af'),
      text(380, 110, t('templates.canvas_doing'), 15, true),
      rect(370, 140, 260, 60, '#313244', '#45475a'),
      text(382, 155, t('templates.canvas_task', { n: 3 }), 13),

      // Done
      rect(660, 100, 280, 500, '#1e1e2e', '#a6e3a1'),
      text(680, 110, t('templates.canvas_done'), 15, true),
      rect(670, 140, 260, 60, '#313244', '#45475a'),
      text(682, 155, t('templates.canvas_task', { n: 4 }), 13),
    ],
  }),

  defineTemplate({
    id: 'architecture',
    titleKey: 'templates.canvas_architecture',
    descKey: 'templates.canvas_architecture_desc',
    build: () => [
      text(380, 20, t('templates.canvas_architecture'), 24, true),

      // Frontend
      rect(80, 100, 200, 80, '#89b4fa', '#89b4fa'),
      text(125, 128, t('templates.canvas_frontend'), 14),

      // API Gateway
      rect(390, 100, 220, 80, '#cba6f7', '#cba6f7'),
      text(435, 128, t('templates.canvas_api_gateway'), 14),

      // Backend
      rect(680, 100, 200, 80, '#f9e2af', '#f9e2af'),
      text(730, 128, t('templates.canvas_backend'), 14),

      // DB
      rect(680, 280, 200, 80, '#a6e3a1', '#a6e3a1'),
      text(742, 308, t('templates.canvas_db'), 14),

      // Cache
      rect(390, 280, 220, 80, '#f38ba8', '#f38ba8'),
      text(455, 308, t('templates.canvas_cache'), 14),

      // Auth
      rect(80, 280, 200, 80, '#94e2d5', '#94e2d5'),
      text(140, 308, t('templates.canvas_auth'), 14),
    ],
  }),
];

export const getTemplate = (id: string) => CANVAS_TEMPLATES.find(tpl => tpl.id === id);
