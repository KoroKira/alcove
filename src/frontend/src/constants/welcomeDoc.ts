import i18n from '../i18n';

/**
 * Contenu du pad guide seedé au premier lancement (depuis l'Onboarding).
 *
 * Ce document est une antisèche VIVANTE : chaque bloc de syntaxe y est montré à la
 * fois en clair (pour copier) et rendu en direct (pour voir le résultat). Comme
 * c'est un vrai pad, il reste dans la liste, éditable, consultable à tout moment —
 * bien plus utile qu'une modale d'onboarding jetable.
 *
 * Le titre et le corps vivent dans les bundles de locale
 * (onboarding.guideTitle / onboarding.guide_content) : le guide est
 * seedé dans la langue active de l'interface, jamais en français figé.
 * Si tu ajoutes/modifies une syntaxe supportée par le moteur de rendu
 * (DocumentPad.tsx), pense à la refléter dans les cinq locales en
 * gardant la structure Markdown strictement parallèle (le quality gate
 * i18n vérifie nombres, gras, wikilinks et blocs de code).
 */

export const welcomeDocTitle = (): string => i18n.t('onboarding.guideTitle');

export const welcomeDocContent = (): string => i18n.t('onboarding.guide_content');

/** Every localized guide title, so an already-seeded guide is found
 * again after a language switch instead of seeding a duplicate. */
export const WELCOME_DOC_TITLES = [
  'Guide Alcove',
  'Alcove Guide',
  'Alcove-Anleitung',
  'Guía de Alcove',
  'Alcove 指南',
] as const;
