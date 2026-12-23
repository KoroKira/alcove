import i18n from '../i18n';

const today = () =>
  new Date().toLocaleDateString(i18n.language, { day: 'numeric', month: 'long', year: 'numeric' });

export interface DocumentTemplate {
  id: string;
  titleKey: string;
  descKey: string;
  content: () => string;
}

// Template bodies live in the locale bundles (templates.*_content) so
// the inserted document is written in the active UI language, with the
// date formatted in that language too. content() resolves at use time,
// never at import: a language switch applies to the next creation.
const fromLocale = (key: string) => () => i18n.t(key, { date: today() });

export const DOCUMENT_TEMPLATES: DocumentTemplate[] = [
  {
    id: 'blank',
    titleKey: 'templates.blank',
    descKey: 'templates.blank_desc',
    content: () => '',
  },
  {
    id: 'meeting',
    titleKey: 'templates.meeting',
    descKey: 'templates.meeting_desc',
    content: fromLocale('templates.meeting_content'),
  },
  {
    id: 'project',
    titleKey: 'templates.project',
    descKey: 'templates.project_desc',
    content: fromLocale('templates.project_content'),
  },
  {
    id: 'daily',
    titleKey: 'templates.daily',
    descKey: 'templates.daily_desc',
    content: fromLocale('templates.daily_content'),
  },
  {
    id: 'retro',
    titleKey: 'templates.retro',
    descKey: 'templates.retro_desc',
    content: fromLocale('templates.retro_content'),
  },
  {
    id: 'spec',
    titleKey: 'templates.spec',
    descKey: 'templates.spec_desc',
    content: fromLocale('templates.spec_content'),
  },
];
