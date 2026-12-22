/**
 * Cmd+N direct en opt-in (#347).
 *
 * Par défaut, Cmd+N (Ctrl+N hors macOS) ouvre le dialogue
 * « Nouveau document » : document vide focus, Entrée = vierge,
 * templates à un geste. L'utilisateur peut activer dans Paramètres
 * la création directe : Cmd+N crée alors immédiatement un document
 * vierge ouvert, nom présélectionné, sans dialogue. Les templates
 * restent atteignables depuis le dashboard (fenêtre Ajouter, Cmd+K).
 *
 * Préférence 100 % locale (localStorage de ce navigateur), jamais
 * envoyée au serveur. Le choix du défaut reste ouvert (#347) :
 * ce réglage ne le tranche pas.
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

/** Désactivé par défaut : seul un « 1 » explicite active le direct. */
export function isCmdNDirectEnabled(
  storage: CmdNDirectStorage | null = defaultStorage(),
): boolean {
  if (!storage) return false;
  try {
    return storage.getItem(CMD_N_DIRECT_STORAGE) === '1';
  } catch {
    return false;
  }
}

export function setCmdNDirectEnabled(
  enabled: boolean,
  storage: CmdNDirectStorage | null = defaultStorage(),
): void {
  if (!storage) return;
  try {
    if (enabled) storage.setItem(CMD_N_DIRECT_STORAGE, '1');
    else storage.removeItem(CMD_N_DIRECT_STORAGE);
  } catch {
    /* stockage indisponible : le comportement par défaut s'applique */
  }
}

export interface CmdNDeps {
  /** Préférence opt-in lue au moment du geste. */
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
 * désactivé = dialogue inchangé ; activé = création directe comptée
 * dans le funnel local, sans dialogue.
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
