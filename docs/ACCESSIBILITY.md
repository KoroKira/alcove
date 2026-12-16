# Accessibility — screen-reader journey

Status of issue #33 after the contrast/keyboard pass (PR #43), the
screen-reader pass (`fix/a11y-screenreader`), the automated axe +
keyboard harness pass of 2026-12-16 (branch `feat/a11y-restore-ui-33`) and
the contrast follow-up lot of 2026-12-16 (branch `fix/a11y-contrast-33`).
This document records what is implemented, what automated tests prove, and
what still needs a human with a real screen reader. **No NVDA/VoiceOver
session has been run yet** — the checklist below is the smoke test to run,
not a record of one. Issue #33 stays open until that session happens.

## Implemented

- **Landmarks & skip link**: one `<main id="main-content">` for pad content,
  labelled navigation (`nav.main`), labelled complementary sidebar, dashboard
  as a labelled `region`. First tab stop is a skip link ("Aller au contenu").
- **Headings**: dashboard `h1` + `h2` date sections; sidebar files `h2`;
  onboarding step headings receive focus on step change.
- **Labels**: every icon button carries an `aria-label` (57 `IconButton`s,
  audited); search/filter fields (dashboard, sidebar) have real labels, not
  placeholder-only; QuickCapture dialog + textarea labelled; document TOC
  navigation labelled; Monaco editor gets `ariaLabel`.
- **Command palette (Cmd+K)**: combobox + listbox, `aria-activedescendant`,
  grouped options, result count announced via `role="status"`.
- **Kanban**: columns are labelled regions with card counts, column rename is
  a real button (was double-click only), card moves (drag & drop and the card
  dialog's column picker) are announced in a polite live region.
- **Dashboard cards**: no interactive element nested inside a button; the card
  opens from a stretched named button, tag filters are sibling buttons.
  Result count announced via `role="status"`.
- **Toasts**: `role="status"` / `role="alert"` on the toast itself, no nested
  `aria-live` wrapper (which double-announced).
- **Dialogs**: shared `Dialog` primitive traps focus, restores it on close,
  `aria-modal` + labelledby/describedby. Onboarding is a modal dialog.
- **Focus visible**: global `:focus-visible` violet ring; reduced-motion
  respected globally.

## Proven by automated tests

`vitest` + Testing Library role/label queries:

- `src/ui/Onboarding.test.tsx` — dialog semantics, focus follows the step.
- `src/pad/KanbanPad.test.tsx` — column regions, keyboard rename, move announced.
- `src/ui/primitives/Toast.test.tsx` — status/alert, no nested live region.
- `src/ui/Dashboard.test.tsx` — region/h1/labelled search/result count,
  card/tag buttons not nested.
- `src/ui/PadSidebar.test.tsx` — complementary label, files heading, filter label.
- Existing: `CommandPalette.test.tsx`, keyboard tests for AI panel/chat,
  locale parity for the new labels (fr/en/de/es/zh-CN).

### axe-core harness (2026-12-16)

`src/frontend/src/a11y/screens.axe.test.tsx` renders the key screens with
seeded mocked data — login gate, dashboard, document pad, kanban pad,
settings dialog (incl. the restore section) and the restore dry-run
preview — and runs axe-core 4.11 (WCAG 2.0/2.1 A + AA tags). Serious or
critical violations fail the suite. The same file carries the keyboard
journey tests: settings dialog focus trap (Tab and Shift+Tab never escape,
Escape closes), restore file picker reachable by Tab, settings slider named
by its visible label, closed selects carry no dangling `aria-controls`,
restore preview moves focus to its heading.

jsdom limits, stated plainly: axe cannot measure colour contrast, target
size or reflow without a layout engine, so those rules return
"incomplete" in the suite and are not proven there. The 2026-12-16 pass
therefore also ran axe in a real Chromium against an isolated dev instance
with seeded data (default light theme, fr-FR). Results:

| Screen | Before | After |
| --- | --- | --- |
| Login | 0 violations | 0 |
| Dashboard | serious `color-contrast` x4 (1.7:1 inactive tab, 2.63:1 tag chips, 3.91:1 active chip) | 0 |
| Document | serious `color-contrast` x3 (2.53-3.03:1 stats/status/related-empty) | 0 |
| Kanban | 0 | 0 |
| Settings | 0 violations, 1 incomplete `aria-valid-attr-value` (dangling `aria-controls`) | 0, no incomplete |
| Restore idle / preview / done | 0 | 0 |

Root cause of the contrast failures: `--ap-overlay0` / `--ap-bg4`
(#999999 on the default light theme) used as small-text colour, plus
opacity-muted status text. Fixed on the measured screens by using the
muted-text token `--ap-text2` and the brand accent `#534AB7` for the active
tag chip.

### Contrast follow-up lot (2026-12-16, branch `fix/a11y-contrast-33`)

The remaining `color: var(--ap-overlay0)` uses and their equivalents were
audited across the whole frontend and fixed with the same pattern:

- 24 overlay0 text/icon colours (HistoryPanel, AIPanel, ListenButton,
  DocumentTemplateDialog, GraphView, PomodoroTimer, CommandPalette,
  PadSidebar), 4 surface-token text colours (`--ap-bg3`/`--ap-bg4` in
  PomodoroTimer and SplitDocPanel) and 11 alpha-muted text/placeholder
  colours (Gantt, field editor, kanban, quick capture, presentation hint,
  unified-add hint) now use `--ap-text2`. That token is proven >= 4.5:1 on
  bg0/bg1/bg2 in all 14 themes by `src/themes/index.test.ts`; overlay0 was
  2.1-4.5:1 depending on theme and surface. `src/a11y/contrastTokens.test.ts`
  now fails the suite if a surface/overlay token or alpha muting comes back
  as a text colour (backgrounds, borders and the dialog scrim are exempt).
- Tinted semantic chips (history reason, badge tones, quick-capture saved
  state) mix their semantic colour 55% toward `--ap-text0`, which darkens
  on light themes and lightens on dark ones: the measured light-theme
  failures (2.67-3.96:1) are gone in both brand themes.
- The axe harness now also renders command palette, template dialog,
  history panel, pomodoro, quick capture and split panel (12 screens).
  GraphView stays measured in real Chromium only (its canvas physics loop
  does not run under jsdom).
- Real-Chromium axe pass (fr-FR, seeded harness, both brand themes):
  palette with an empty query, templates, history, pomodoro, graph, AI
  panel conversations and quick capture went from 1-7 serious/critical
  violations per screen to **0 on all 7 screens in light and dark**.
  That pass also caught, and this lot fixed: an empty command-palette
  listbox (axe critical `aria-required-children`), the template dialog
  having no dialog role/focus trap/initial focus and a delete button nested
  inside the card button, title-only pomodoro icon buttons, an unnamed
  split-panel close button, an unlabelled AI model select, and the
  document loading placeholder carrying `aria-label` with no role.

Keyboard defects found and fixed in the same pass:

- Restore file picker: the visually hidden input took Tab focus with the
  ring painted on a 1x1px box — invisible. The ring now paints on the
  visible label (`:focus-visible + label`, verified computed style in
  Chromium: `solid 2px` on the label).
- Restore preview/report: focus dropped to `<body>` after picking a file,
  so the dry-run result was never announced. Focus now moves to the
  preview (then report) heading, `tabIndex=-1`.
- Settings embed-lock slider: its visible label was not associated and the
  `Range` wrapper label gave it the accessible name "150ms 5000ms". The
  label is now associated via `htmlFor`/`id` and the wrapper is a `div`.
- Select primitive: `aria-controls` pointed at the listbox id even while
  closed and unmounted; it is now only set while open.

## Not proven without a real screen reader

- Actual announcement wording/order in NVDA (Windows) and VoiceOver (macOS),
  especially: Cmd+K option browsing, kanban move announcement timing, toast
  politeness, onboarding step transitions.
- Canvas pads (Excalidraw): drawing content is inherently visual; only the
  surrounding chrome is labelled. No text alternative for scene elements.
- Monaco editor screen-reader mode behaviour (it has its own accessibility
  support; needs a real session to judge).
- Braille display output, voice control (Dragon/Voice Control) target names.
- Zoom/reflow at 200–400 % (separate from the screen-reader pass).

## 5-minute smoke test (VoiceOver on Mac, NVDA on Windows)

1. Open the app, press Tab once: the skip link appears; Enter lands in the
   pad content, past the sidebar.
2. Landmark rotor (VO-U / NVDA-D): main, main navigation, files sidebar.
3. Cmd+K, type a query: result count is announced; arrow keys read each
   result; Enter opens the pad.
4. Dashboard (Home): heading "Alcove", search field labelled, cards read as
   "Open <title>", tag filters are separate toggle buttons.
5. Kanban pad: columns read as regions with counts; open a card, change its
   column in the dialog — "Card … moved to …" is announced.
6. Trigger a toast (e.g. save a pad): announced once, without moving focus.
7. First-run onboarding (clear `alcove_onboarded` in localStorage): each step
   heading is announced as you advance.
8. Settings: the embed-lock slider reads its label and value; Tab cycles
   inside the dialog and never reaches the page behind it; Escape closes
   and focus returns to the opener.
9. Settings, Export and restore: Tab reaches "Choose an archive to
   restore" with a visible ring; after picking an export ZIP, the restore
   preview heading is announced, the counts and options are reachable in
   order, and confirming announces the completion heading.

Record browser + screen-reader versions and any defect found on issue #33.
That session — NVDA + Chrome/Edge on Windows and/or VoiceOver + Safari on
macOS, steps 1-9 above — is the only remaining blocker for closing #33;
everything automatable is covered by the harness described above.
