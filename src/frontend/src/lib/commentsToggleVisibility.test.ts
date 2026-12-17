import { describe, expect, it } from 'vitest';
import {
  isCommentsToggleVisible,
  type CommentsToggleSurfaces,
} from './commentsToggleVisibility';

const PAD_VISIBLE: CommentsToggleSurfaces = {
  dashboardOpen: false,
  graphOpen: false,
  chatViewOpen: false,
  reviewDashboardOpen: false,
  flashcardStudioOpen: false,
  aiOpen: false,
  presentationMode: false,
  padPresentation: false,
  onboardingOpen: false,
  trashOpen: false,
  accountOpen: false,
  settingsOpen: false,
  commandPaletteOpen: false,
  quickCaptureOpen: false,
  unifiedAddOpen: false,
  themePickerOpen: false,
  shortcutOpen: false,
  libraryHealthOpen: false,
  docTemplateOpen: false,
};

describe('isCommentsToggleVisible', () => {
  it('shows the toggle while the pad is the visible surface', () => {
    expect(isCommentsToggleVisible(PAD_VISIBLE)).toBe(true);
  });

  it('hides the toggle under every surface that covers the pad', () => {
    for (const key of Object.keys(PAD_VISIBLE) as (keyof CommentsToggleSurfaces)[]) {
      expect(
        isCommentsToggleVisible({ ...PAD_VISIBLE, [key]: true }),
        key,
      ).toBe(false);
    }
  });

  it('hides the toggle in the Assistant, whose send button it covered', () => {
    expect(isCommentsToggleVisible({ ...PAD_VISIBLE, chatViewOpen: true })).toBe(false);
  });
});
