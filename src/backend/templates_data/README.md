# Starter templates (issue #57)

Plain JSON data files, one template per file, community-submittable by PR.
No code change is needed to add a template: drop a `<id>.json` here and it
appears in the gallery (Dashboard → Templates → Starter pads).

## Schema

```json
{
  "id": "my-template",
  "category": "project",
  "pad_type": "kanban",
  "title": { "fr": "…", "en": "…", "de": "…", "es": "…", "zh-CN": "…" },
  "description": { "fr": "…", "en": "…" },
  "tags": ["projet"],
  "data": { "columns": [] },
  "data_i18n": { "en": { "columns": [] }, "es": { "columns": [] } },
  "flashcards": [{ "question": "…", "answer": "…" }],
  "flashcards_i18n": { "en": [{ "question": "…", "answer": "…" }] },
  "variables": [
    {
      "name": "sujet",
      "label": { "fr": "Sujet", "en": "Subject" },
      "required": true,
      "default": "",
      "placeholder": { "fr": "Point hebdomadaire", "en": "Weekly sync" }
    }
  ]
}
```

- `id`: unique slug (`a-z0-9-`), also the file name.
- `category`: `project` | `study` | `research` | `productivity` | `personal`.
- `pad_type`: `canvas` | `document` | `kanban` | `gantt` | `latex` | `database`.
- `title` / `description`: localized; `fr` and `en` are required, the other
  locales fall back to `fr`.
- `data`: pad content in the same shape the app stores (`pads.data`), see
  `src/backend/domain/pad_schema.py` for each type. Real example content,
  not lorem ipsum: the gallery preview is derived from it. This is the
  French reference content.
- `data_i18n` (optional): the same content in other locales
  (`{ "en": {…}, "es": {…} }`), same shape and same internal `id`s as
  `data`. The gallery preview and the clone use the variant matching
  the requested locale; locales without a variant fall back to `data`.
- `flashcards` (optional): question/answer pairs added to the cloning
  user's FSRS review queue, with the cloned pad as provenance.
- `flashcards_i18n` (optional): the same cards in other locales, in the
  same order and count as `flashcards`; fallback is `flashcards`.

## Placeholders (issue #469)

Any `{{name}}` in a `data`/`data_i18n` string, or in a flashcard question
or answer, is substituted when a user clones the template. Spaces inside
the braces are ignored (`{{ nom }}` == `{{nom}}`).

**Built-ins**, always available, never overridable by a variable of the
same name:

- `{{date}}` / `{{today}}`: ISO date (`YYYY-MM-DD`) of the clone, in
  the cloning user's timezone.
- `{{today+14d}}` / `{{today-7d}}`: ISO date offset from clone day — any
  `±N` up to 4 digits.
- `{{heure}}` / `{{time}}`: `HH:MM`, the cloning user's local time.
  The browser sends its IANA timezone (`"timezone": "Europe/Paris"` in
  the clone body); callers that send none (or an unknown name) fall
  back to `Europe/Paris` — never the server/container clock, which
  runs in UTC in production.
- `{{titre}}` / `{{title}}`: the title of the pad being created (the
  `title` the caller sent to `POST .../clone`, else this template's own
  localized title).

**Named variables** are either declared in an optional `variables` list
(shown above) or simply used in `data`/`flashcards` without being
declared — an undeclared one still works, it is just exposed to the
gallery UI with `label = name` and `required: false`, no default.

A declared variable:

- `name`: letter (accented letters allowed) then letters/digits/`_`/`-`;
  unique; never one of the built-in names above.
- `label`: string or `{ "fr": "…", "en": "…", … }` (same rule as
  `title`/`description`) — shown as the form field's label.
- `required` (optional, default `false`): the clone is rejected with
  HTTP 422 (no pad created) if a required variable has no non-empty
  value in the request.
- `default` / `placeholder` (optional): string or localized object. The
  default is used verbatim (template-authored content, not escaped) when
  the caller supplies no value for that name.

At clone time, for each `{{name}}`: the caller-supplied value, else the
declared default, else the placeholder is left exactly as written
(`{{name}}`) — the clone response lists any such name in
`unresolved_variables`. A caller-supplied value (and the resolved pad
title) is HTML-escaped (`html.escape(..., quote=True)`) before being
inserted, so a variable value can never inject markup into the stored
pad content. Substitution is a single pass over the original text: a
value that is itself e.g. the literal string `{{date}}` is inserted
as-is and never re-interpreted. Internal `id` values (and references to
them) are regenerated before any placeholder substitution, so a supplied
value equal to one of the template's own ids is never swept up in that
remap.

Example clone request for a template declaring a required `sujet`:

```http
POST /api/templates/compte-rendu/clone
{ "locale": "fr", "timezone": "Europe/Paris", "title": "Sync produit", "variables": { "sujet": "Roadmap Q1", "participants": "Alex, Sam" } }
```

Cloning creates a private pad owned by the cloning user. Nothing is ever
written back to these files.
