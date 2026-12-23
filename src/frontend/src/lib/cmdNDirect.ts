/**
 * Cmd+N direct par défaut (#347, défaut validé le 2026-12-23).
 *
 * Par défaut, Cmd+N (Ctrl+N hors macOS) crée immédiatement un
 * document vierge ouvert, nom présélectionné, sans dialogue.
 * L'utilisateur peut désactiver l'option dans Paramètres
 * (Gestes de création) pour retrouver le dialogue « Nouveau
 * document » : document vide focus, Entrée = vierge, templates
 * à un geste. Le dialogue et les templates restent aussi
 * atteignables sans Cmd+N : bouton « Nouvelle note » de la
 * barre latérale, dashboard (fenêtre Ajouter), Cmd+K.
 *
 * Préférence 100 % locale (localStorage de ce navigateur), jamais
 * envoyée au serveur. Sémantique de la clé : « 0 » explicite =
 * dialogue (opt-out conservé) ; « 1 », clé absente ou valeur
 * inconnue = direct (défaut). Les appareils qui avaient activé
 * l'ancien opt-in (« 1 ») restent en direct ; ceux qui l'avaient
 * désactivé avant ce changement n'avaient aucune clé (l'ancien
 * code la retirait), ils suivent donc le nouveau défaut direct
 * et peuvent réactiver le dialogue dans Paramètres, choix alors
 * persisté en « 0 ».
 */

export const CMD_N_DIRECT_STORAGE = 'alcove_cmdn_direct';

export interface CmdNDirectStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function defaultStorage(): CmdNDirectStorage | null {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null;
  } catch {
    return null;
  }
}

/** Activé par défaut : seul un « 0 » explicite (opt-out) rétablit le dialogue. */
export function isCmdNDirectEnabled(
  storage: CmdNDirectStorage | null = defaultStorage(),
): boolean {
  if (!storage) return true;
  try {
    return storage.getItem(CMD_N_DIRECT_STORAGE) !== '0';
  } catch {
    return true;
  }
}

export function setCmdNDirectEnabled(
  enabled: boolean,
  storage: CmdNDirectStorage | null = defaultStorage(),
): void {
  if (!storage) return;
  try {
    // « 0 » explicite plutôt que retrait de la clé : sans lui,
    // l'absence de clé vaudrait direct (défaut) et l'opt-out
    // serait perdu au rechargement.
    storage.setItem(CMD_N_DIRECT_STORAGE, enabled ? '1' : '0');
  } catch {
    /* stockage indisponible : le comportement par défaut s'applique */
  }
}

export interface CmdNDeps {
  /** Préférence (direct par défaut) lue au moment du geste. */
  direct: boolean;
  /** Comportement historique : dialogue « Nouveau document ». */
  openTemplateDialog: () => void;
  /** Funnel local (#344) : création directe comptée, si opt-in funnel. */
  recordDirectCreation: () => void;
  /** Crée le document vierge, l'ouvre, nom présélectionné. */
  createBlankDocument: () => void;
}

/**
 * Un seul point de décision pour Cmd+N, testé unitairement :
 * direct (défaut) = création directe comptée dans le funnel
 * local, sans dialogue ; opt-out explicite = dialogue inchangé.
 */
export function runCmdN(deps: CmdNDeps): 'dialog' | 'direct' {
  if (!deps.direct) {
    deps.openTemplateDialog();
    return 'dialog';
  }
  deps.recordDirectCreation();
  deps.createBlankDocument();
  return 'direct';
}
