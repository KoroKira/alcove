/**
 * The floating "pad comments" toggle is fixed to the bottom-right corner.
 * It only makes sense while the pad itself is the visible surface: when a
 * full-screen view (Assistant, graph, review…) or a modal dialog covers
 * the pad, the toggle floats above that surface and can cover its own
 * bottom-right controls — it completely covered the Assistant's
 * "Envoyer" button, making it unclickable.
 */
export interface CommentsToggleSurfaces {
  dashboardOpen: boolean;
  graphOpen: boolean;
  chatViewOpen: boolean;
  reviewDashboardOpen: boolean;
  flashcardStudioOpen: boolean;
  aiOpen: boolean;
  presentationMode: boolean;
  padPresentation: boolean;
  onboardingOpen: boolean;
  trashOpen: boolean;
  accountOpen: boolean;
  settingsOpen: boolean;
  commandPaletteOpen: boolean;
  quickCaptureOpen: boolean;
  unifiedAddOpen: boolean;
  themePickerOpen: boolean;
  shortcutOpen: boolean;
  libraryHealthOpen: boolean;
  docTemplateOpen: boolean;
}

export function isCommentsToggleVisible(surfaces: CommentsToggleSurfaces): boolean {
  return !Object.values(surfaces).some(Boolean);
}
