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
  "flashcards_i18n": { "en": [{ "question": "…", "answer": "…" }] }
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
- Date placeholders anywhere in `data` strings: `{{today}}`,
  `{{today+14d}}`, `{{today-7d}}` are replaced with ISO dates at clone
  time. Internal `id` values (and references to them) are regenerated on
  every clone, so clones never share identity with the template.

Cloning creates a private pad owned by the cloning user. Nothing is ever
written back to these files.
