# i18n glossary and quality gate

Alcove ships five locales (`fr`, `en`, `de`, `es`, `zh-CN`), 1896 keys each
in `src/frontend/src/i18n/locales/`. Spanish (#29) and Simplified Chinese
(#30) are complete by key count but have **not had a native-speaker review**.
Nothing in this document or in the automated gate replaces that review.

## Automated gate

`node scripts/check-i18n-quality.mjs` (or `yarn i18n:check` in
`src/frontend`) runs the mechanical checks in
`src/frontend/src/i18n/localeQuality.mjs`; the same checks run in vitest
(`localeQuality.test.ts`, including negative controls). The gate fails on:

- placeholder (`{{name}}`), HTML tag, markdown link/code/bold/wikilink, URL
  or number drift versus `en` (placeholders also versus `fr`)
- broken braces, replacement/control characters, `TODO`/`FIXME`, `...`
  instead of `…`
- whitespace drift (leading/trailing versus `en`, double spaces, space
  before closing punctuation; French keeps its space before `: ; ! ?`)
- Spanish questions/exclamations without `¿` / `¡`
- zh-CN corner quotes `「」` (use mainland `“”`), half-width punctuation
  next to CJK characters, and `Pad` casing (see glossary)
- product-term drift (`Alcove` mentions, pinned pad type labels)
- strings identical to English outside the reviewed allowlist in
  `localeQuality.mjs` (`IDENTICAL_TO_EN_ALLOWLIST`)
- aberrant length ratios and dropped sentences (truncated translations),
  with a short hand-checked list of legitimate sentence merges
- collapsed plural `_one`/`_other` pairs (zh-CN exempt: no plural forms)

When the gate flags a legitimate new string, fix the string first; only
extend an allowlist with a reviewed reason, never to silence a real error.

## Glossary

| Concept | fr | en | de | es | zh-CN |
|---|---|---|---|---|---|
| product | Alcove | Alcove | Alcove | Alcove | Alcove |
| pad (generic) | pad / pads | pad / pads | Pad / Pads | pad / pads | pad / pads |
| pad group label | Pads | Pads | Pads | Pads | Pads |
| canvas type | Canvas | Canvas | Canvas | Canvas | 画布 |
| kanban type | Kanban | Kanban | Kanban | Kanban | 看板 |
| gantt type | Gantt | Gantt | Gantt | Gantt | 甘特图 |
| latex type | LaTeX | LaTeX | LaTeX | LaTeX | LaTeX |
| document type | Document | Document | Dokument | Documento | 文档 |
| database type | Database | Database | Datenbank | Base de datos | 数据库 |
| workspace | workspace / espace de travail | workspace | Workspace / Arbeitsbereich | espacio de trabajo | 工作区 |
| tag | tag | tag | Tag | etiqueta | 标签 |
| flashcard | flashcard | flashcard | Karteikarte | tarjeta | 闪卡 |
| scratch | Scratch | Scratch | Scratch | Borrador | 草稿 |
| webhook | webhook | webhook | Webhook | webhook | webhook |

Notes:

- Generic nouns for canvas/workspace may be translated in prose
  (fr `canevas`, es `lienzo`, de `Leinwand`); the **type labels** above are
  pinned by the gate.
- Register: informal address (`tu` / `tú` / `du` / `你`) in the product
  flow; formal address (`vous` / `usted` / `Sie` / `您`) in account,
  restore, webhook and local-model setup sections. Keep new strings
  consistent with their section.
- zh-CN quotes are `“”`; full-width punctuation (`，。：？！`) next to CJK
  text; a space separates CJK text from Latin terms and placeholders.

## Still needs a native/fluent reviewer

Known open points a mechanical gate cannot settle (2026-12-16):

- es: `Daily standup` and `Smart Research` kept as loanwords/brand;
  `cluster` kept in library-health strings; role labels `editor`/`admin`/
  `manual` kept lowercase to match the English enum labels.
- zh-CN: `Webhooks` and `Agent` kept in Latin script; model description
  tone (您/你 split follows the fr/de section register, to confirm);
  `pad` kept in Latin script instead of a Chinese noun.
- fr/de loanwords shared with en (`Daily note`, `Dashboard`, `Scratch`,
  `Preset…`, `Board`, `Meeting`, `Desktop`) were allowlisted as-is and
  were out of scope for the es/zh-CN pass.
- Layout with CJK text at small widths and screenshots in es/zh-CN
  (acceptance criteria of #29/#30) still need a human pass.
