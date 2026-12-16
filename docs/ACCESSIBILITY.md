# Accessibility — screen-reader journey

Status of issue #33 after the contrast/keyboard pass (PR #43), the
screen-reader pass (`fix/a11y-screenreader`), the automated axe +
keyboard harness pass of 2026-12-16 (branch `feat/a11y-restore-ui-33`), the
contrast follow-up lot of 2026-12-16 (branch `fix/a11y-contrast-33`) and a
real VoiceOver session on iPhone by Guilhem on 2026-12-16 (recorded
below). This document records what is implemented, what automated tests
prove, the keyboard-only journey screen by screen, and what a real
screen-reader session did and did not cover.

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

## Real screen-reader session (2026-12-16, VoiceOver on iPhone)

Guilhem ran a guided session on the production app
(`app-alcove.codicam.fr`) with VoiceOver on iPhone: swipe navigation
through the interface, opening a pad, and search. Verdict, in his words:
« Ça marche bien j'ai l'impression » — no mute or garbled element reported.

Limits, stated plainly: the session was short and guided, on iOS only. It
did not run the formal 9-step protocol below (which targets desktop
VoiceOver/NVDA: skip link, landmark rotor, Cmd+K browsing, kanban move
announcement, toast, onboarding, settings trap, restore flow), and it says
nothing about NVDA or macOS VoiceOver announcement wording/order. It
proves the mobile swipe journey is usable; the desktop protocol remains
the reference for closing #33 formally, and can be run by anyone with a
Mac or Windows machine in about 5 minutes.

## Keyboard-only journey, screen by screen (verified in code, 2026-12-16)

Acceptance journey from issue #33 — login, Cmd-K, open pad, edit, kanban
move, settings — plus the screens around it. "Verified" means read in the
code at `49c9f5c` and, where a test exists, covered by it; it is not a
claim that a human ran the whole journey end to end.

| Screen | Keyboard path | Evidence |
|---|---|---|
| Login gate | Sign-in is a real `<button>` in a labelled modal dialog; the credential form itself is Keycloak's hosted page (outside this repo). Retry and contact link are native button/link. | `src/ui/AuthDialog.tsx`, `AuthDialog.test.tsx`; axe login screen 0 violations |
| Skip link / landmarks | First Tab stop is the skip link to `#main-content` (`tabIndex=-1`); nav, sidebar and main are labelled landmarks. | `src/App.tsx`, `PadSidebar.test.tsx` |
| Dashboard | Search is a labelled field; each card opens from a stretched named button (Enter/Space), tag filters are sibling toggle buttons, result count in `role="status"`. | `src/ui/Dashboard.test.tsx` |
| Command palette | Cmd+K / Cmd+P opens (global shortcut registry), input autofocused as combobox, ArrowUp/Down move `aria-activedescendant`, Enter opens, Escape closes, result count announced. | `src/constants/shortcuts.ts`, `src/ui/CommandPalette.tsx`, `CommandPalette.test.tsx` |
| Document pad (edit) | Monaco editor is Tab-reachable with `ariaLabel`; typing edits, autosave needs no shortcut. Known limit: inside Monaco, Tab indents instead of leaving the editor (Monaco's own behaviour; its screen-reader mode and Ctrl+M focus toggle were not exercised in a real session). Toolbar actions are labelled icon buttons. | `src/pad/DocumentPad.tsx` |
| Kanban pad (move) | Card title is a real button (Enter opens the card dialog, title autofocused, focus trapped, Escape saves and closes); column move is a labelled native `<select>` in that dialog; the move is announced in a polite live region; focus returns to the card button on close (fixed 2026-12-16, was dropped to `<body>`). Column rename is a button, Enter commits, Escape cancels. Drag & drop remains mouse/touch only, with the dialog as the keyboard equivalent. | `src/pad/KanbanPad.tsx`, `KanbanPad.test.tsx` |
| Settings | Shared `Dialog` primitive: focus trapped (Tab/Shift+Tab cycle inside), Escape closes, focus restored to the opener; sliders/selects carry visible labels. | `src/ui/primitives/Dialog.tsx`, `src/a11y/screens.axe.test.tsx` |
| Onboarding | Modal dialog; each step heading receives focus on step change. | `src/ui/Onboarding.test.tsx` |
| Restore (settings) | File picker reachable by Tab with the focus ring painted on its visible label; preview/report headings take focus and are announced. | `src/ui/RestoreArchive.tsx`, axe harness |
| Canvas pad | Chrome (toolbar, menus) is labelled and Tab-reachable; the drawing surface itself (Excalidraw) has no keyboard equivalent for scene content — accepted limit, see below. | `docs/ACCESSIBILITY.md` §Not proven |

Focus visibility: global `:focus-visible` violet ring on buttons, inputs,
textareas, selects, links, `[role="button"]` and `[tabindex]`
(`src/css/_themes.scss`); no `outline: none` without replacement was found
in the journey screens. Focus traps exist only inside modal dialogs
(shared `Dialog`, card modal, command palette combobox pattern).

## Not proven without a real screen reader

- Actual announcement wording/order in NVDA (Windows) and VoiceOver (macOS),
  especially: Cmd+K option browsing, kanban move announcement timing, toast
  politeness, onboarding step transitions. (iOS VoiceOver swipe navigation,
  pad opening and search were exercised 2026-12-16 — see above.)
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
State after 2026-12-16: contrast audit (14 themes, locked by tests),
keyboard journey documented screen by screen above, and a real iOS
VoiceOver session with a positive verdict are done. The desktop run of
steps 1-9 (NVDA + Chrome/Edge on Windows and/or VoiceOver + Safari on
macOS) has not been run yet; it is the only remaining item before #33 can
be closed without asterisks, and it needs a human at a desktop machine —
everything automatable is covered by the harness described above.
