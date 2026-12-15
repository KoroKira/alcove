# Accessibility — screen-reader journey

Status of issue #33 after the contrast/keyboard pass (PR #43) and the
screen-reader pass (`fix/a11y-screenreader`). This document records what is
implemented, what automated tests prove, and what still needs a human with a
real screen reader. **No NVDA/VoiceOver session has been run yet** — the
checklist below is the smoke test to run, not a record of one.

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

`vitest` + Testing Library role/label queries (no axe dependency added —
role/name assertions cover the defects fixed here; axe would mainly add
contrast/landmark rules already handled):

- `src/ui/Onboarding.test.tsx` — dialog semantics, focus follows the step.
- `src/pad/KanbanPad.test.tsx` — column regions, keyboard rename, move announced.
- `src/ui/primitives/Toast.test.tsx` — status/alert, no nested live region.
- `src/ui/Dashboard.test.tsx` — region/h1/labelled search/result count,
  card/tag buttons not nested.
- `src/ui/PadSidebar.test.tsx` — complementary label, files heading, filter label.
- Existing: `CommandPalette.test.tsx`, keyboard tests for AI panel/chat,
  locale parity for the new labels (fr/en/de/es/zh-CN).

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

Record browser + screen-reader versions and any defect found on issue #33.
