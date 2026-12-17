# Community themes

Alcove themes can be shared as a single JSON file. There is no online
submission or gallery server: you export a theme file, send it to whoever
you like, and they import it from the theme picker (or Settings → Theme).
Imported themes are stored locally in the browser, next to the themes you
build yourself, and can be deleted or re-exported at any time. The Alcove
brand themes (Alcove Clair / Alcove Sombre, violet `#534AB7` / `#AFA9EC`)
stay first-class and are always one click away ("Back to the Alcove
theme" in the picker header).

## Format v1

A theme file is plain JSON data — never CSS or code:

```json
{
  "format": "alcove-theme",
  "version": 1,
  "name": "Forêt Calme",
  "author": "communauté",
  "description": "Matte greens and neutral surfaces, discreet accent.",
  "dark": true,
  "tokens": {
    "--ap-sidebar-bg": "#141a16",
    "--ap-bg0": "#1b221d",
    "--ap-bg1": "#161c18",
    "--ap-bg2": "#27312a",
    "--ap-bg3": "#39463d",
    "--ap-bg4": "#4d5d52",
    "--ap-text0": "#e6ede7",
    "--ap-text1": "#c9d4cb",
    "--ap-text2": "#a7b5aa",
    "--ap-accent": "#7fb069",
    "--ap-accent2": "#a3c585",
    "--ap-on-accent": "#141a16",
    "--ap-green": "#7fb069",
    "--ap-red": "#e07a6b",
    "--ap-yellow": "#d9b45b",
    "--ap-orange": "#d98c5f",
    "--ap-overlay0": "#5d6f63"
  }
}
```

### Fields

| Field | Required | Rules |
| --- | --- | --- |
| `format` | yes | Exactly `"alcove-theme"`. |
| `version` | yes | Exactly `1`. Future versions will be rejected by older apps instead of misapplied. |
| `name` | yes | 1–60 characters, no markup or control characters. |
| `author` | no | 1–60 characters, shown in the gallery as a credit. |
| `description` | no | 1–280 characters, shown in the import preview. |
| `dark` | yes | Boolean. Decides which brand theme fills omitted tokens. |
| `tokens` | yes | Object of colour tokens, see below. |

No other top-level keys are allowed.

### Tokens

Only these 17 tokens may be set. The `-rgb` companions used internally
(`--ap-accent-rgb`, …) are derived automatically and must not be present.

| Token | Role |
| --- | --- |
| `--ap-sidebar-bg` | Sidebar surface |
| `--ap-bg0` | Main canvas / page surface |
| `--ap-bg1` | Raised surface (cards, dialogs) |
| `--ap-bg2` | Hover / secondary surface |
| `--ap-bg3` | Borders |
| `--ap-bg4` | Strong borders / disabled |
| `--ap-text0` | Primary text |
| `--ap-text1` | Secondary text |
| `--ap-text2` | Tertiary text |
| `--ap-accent` | Primary accent |
| `--ap-accent2` | Secondary accent |
| `--ap-on-accent` | Text/icons on top of `--ap-accent` |
| `--ap-green` | Success |
| `--ap-red` | Error / danger |
| `--ap-yellow` | Warning |
| `--ap-orange` | Highlight |
| `--ap-overlay0` | Overlay / muted chrome |

`--ap-bg0`, `--ap-text0` and `--ap-accent` are required. Every other
token is optional: omitted tokens inherit the Alcove brand theme matching
`dark`, so a three-token theme is valid and still looks coherent.

### Values

Literal hex colours only: `#rgb` or `#rrggbb` (case-insensitive, short
form is expanded). Named colours, `rgb()`/`hsl()`, gradients, `var()`,
`url()` and `expression()` are all rejected. This is deliberate: a theme
file must never be able to load a remote resource, run anything, or reach
outside the colour tokens above.

### Limits and validation

- File size: 32 KB maximum, checked before parsing.
- At most 24 custom themes are stored locally (builder + imported).
- Validation is all-or-nothing: one unknown token, one bad value or one
  unexpected key rejects the whole file with a list of errors, and the
  current theme is left untouched.
- Import always shows a miniature preview first; nothing is applied or
  stored until you confirm.
- Contrast minimums are enforced, not just advised: every text token
  (`--ap-text0/1/2`) must reach WCAG AA 4.5:1 on `--ap-bg0` and
  `--ap-bg1`, `--ap-on-accent` 4.5:1 on `--ap-accent`, and `--ap-accent`
  itself 3:1 on `--ap-bg0`. Tokens omitted from the file are checked
  after inheriting the brand base, so an inherited text colour on a
  custom surface cannot slip through either. A failing file is rejected
  with the offending pairs and their ratios.
- Stored themes are re-validated on every load. A tampered or obsolete
  entry is dropped and the app falls back to the brand theme instead of
  applying a broken palette.

## Sharing a theme

1. Open the theme picker, hover your theme, click the download icon
   (Settings → Theme exports the currently applied theme).
2. Send the resulting `*.alcove-theme.json` file however you like.
3. The recipient imports it from the theme picker and confirms the
   preview. Your `name` and `author` travel with the file.

Design guidance, if you want your theme to feel at home in Alcove: matte
neutral surfaces, one restrained accent, no neon, no pastel gradients, no
glassmorphism. The Alcove violet (`#534AB7` / `#AFA9EC`) stays reserved
for the brand themes.

## Gallery

The theme picker ships a small community gallery: example themes in this
exact format, previewed as a miniature of the real interface. Applying
one stores it locally like an imported file (re-exportable, deletable);
the download icon on its card saves the `.alcove-theme.json` file to
share. Current examples, defined in
`src/frontend/src/themes/gallery.ts` and validated by the same code path
as an imported file:

| Theme | Mode | Palette | Preview |
| --- | --- | --- | --- |
| Alcove Clair (brand) | light | Neutral surfaces, violet `#534AB7` | ![Alcove Clair miniature](assets/theme-alcove-clair.svg) |
| Alcove Sombre (brand) | dark | Neutral surfaces, violet `#AFA9EC` | ![Alcove Sombre miniature](assets/theme-alcove-sombre.svg) |
| Forêt Calme | dark | Matte greens, discreet green accent | ![Forêt Calme miniature](assets/theme-foret-calme.svg) |
| Papier Sépia | light | Warm paper, sepia ink, clay accent | ![Papier Sépia miniature](assets/theme-papier-sepia.svg) |
| Ardoise | dark | Slate grey, steel-blue accent | ![Ardoise miniature](assets/theme-ardoise.svg) |

Each preview is a miniature of the real interface (sidebar, pad,
kanban card) painted with the theme's own tokens, generated from
`gallery.ts` / the brand definitions by
`scripts/generate-theme-previews.mjs`; the test suite fails if a
preview no longer matches its palette.

To contribute a gallery theme, add one entry to that file in a pull
request: it must pass schema validation and the contrast minimums
above (the test suite checks every shipped entry), and follow the
design guidance. Sharing a file directly needs no PR at all.
