# Mobile / anti-slop guardrail (#117)

Two layers, cheap one first. The static check runs in CI on every PR
(blocking step in the `frontend` job since lot 16); the screenshot audit is the
real proof and runs per UI lot, by hand, on an isolated dev instance.

## 1. Static check (CI, blocking)

```bash
node scripts/check-mobile-guardrail.mjs
```

No dependency, no browser. It ratchets the regressions the 390/360px
audits kept re-fixing:

- `backdrop-filter` — banned (glassmorphism), budget 0.
- `border-radius: 999px` pills — banned, budget 0. Use the
  `--ap-radius-*` tool tokens; at the 44px mobile touch height a pill
  balloons into an oval (measured lot 15: ingest tag chips, video
  regen button, inline timestamps).
- Gradients — functional ones only, allowlisted by file in the script
  (tab fade mask, slider fill, guest wide-table scroll shadows).
  Adding a file to the allowlist needs the functional reason in the
  same commit.
- `transition: all` — banned, budget 0 since lot 16. Name the
  properties that actually animate (background-color, color, ...).
- Phone text fields / virtual keyboard (#117 keyboard lot): the
  global 16px anti-iOS-zoom rule must keep covering
  input/textarea/select and contenteditable, fields keep their
  keyboard `scroll-margin`, the command palette and dialogs stay
  budgeted on the visible slice (`--ap-vv-height`, published by
  `src/lib/visualViewport.ts` — `100dvh` does not shrink when the
  iOS keyboard opens), Monaco hosts must not return to a bare
  sub-16px `fontSize` (`editorFontSize()` raises it to 16px on
  phones), and the viewport meta must never disable pinch zoom.

The CI step is blocking since `transition: all` reached 0 (lot 16);
it was advisory while the budget was being paid down.

## 2. Screenshot audit (per UI lot)

What lots 5–15 did, kept reproducible:

1. Isolated Vite dev instance (own port, mocked `fetch`, no prod
   data, no credentials) rendering the lot's components with
   realistic French content — long titles, real counts, worst cases.
2. Playwright captures at **390px and 360px** (touch, mobile) plus
   **1440px** desktop for the same screens, before and after.
3. DOM audit on every capture: horizontal overflow elements, touch
   targets under 44×44px, text fields under 16px (iOS focus zoom).
   Documented exceptions only: Monaco internals, and inline-in-prose
   markers (`.ai-msg__cite`, `.video-timestamp`) where 44px destroys
   the line height.
4. Read the captures with human eyes before claiming anything: the
   DOM audit misses clipped headers, panels running under the bottom
   nav, truncated names and missing scroll affordances — all real
   lot-15 findings the counters alone did not flag.
5. Desktop boxes must stay identical unless the lot says otherwise;
   mobile fixes go in component media queries (they cascade after
   `src/css/_responsive.scss`) or, for global-rule exceptions, in
   `_responsive.scss` with the measured reason in a comment.

Design direction the audits enforce: violet `#534AB7` / `#AFA9EC` as a
rare, controlled accent, matte neutral surfaces, real-content
previews, the arch as a discreet motif, assumed tool density. No
glow, neon, bento grids, pastel gradients, glassmorphism, oversized
decorative icons or marketing serif titles.

Still human-only (#117): real touch drag (canvas/kanban/Gantt) and
the virtual keyboard on a physical phone. No harness proves those.
