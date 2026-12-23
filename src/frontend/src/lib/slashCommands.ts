/**
 * Slash-command menu for the Markdown editor. Registers a Monaco completion
 * provider triggered by "/" that inserts snippets (Mermaid, tables, callouts,
 * flashcards, headings, …) with tab-stops. Uses Monaco's native suggest widget,
 * so keyboard nav + filtering come for free.
 */

import type * as Monaco from 'monaco-editor';
import i18n from '../i18n';

let registered = false;

interface SlashDef {
  cmd: string;               // without the leading slash
  detail: string;            // shown to the right in the widget
  body: string | (() => string); // snippet text (may be dynamic, e.g. date)
}

// Built at completion time so details and snippet placeholders use the
// language active when the menu opens, not the one at import.
const slashCommands = (): SlashDef[] => {
  const t = (key: string, options: Record<string, string | number> = {}) => i18n.t(key, options);
  return [
    { cmd: 'mermaid', detail: t('editor.slashMermaid'), body: '```mermaid\nflowchart TD\n  ${1:A[' + t('editor.slashMermaidStart') + ']} --> ${2:B[' + t('editor.slashMermaidEnd') + ']}\n```\n' },
    { cmd: 'table', detail: t('editor.slashTable'), body: '| ${1:' + t('editor.slashColumn', { n: 1 }) + '} | ${2:' + t('editor.slashColumn', { n: 2 }) + '} |\n| --- | --- |\n| ${3:a} | ${4:b} |\n' },
    { cmd: 'flashcard', detail: t('editor.slashFlashcard'), body: 'Q: ${1:' + t('editor.slashQuestion') + '}\nA: ${2:' + t('editor.slashAnswer') + '}\n' },
    { cmd: 'note', detail: t('editor.slashNote'), body: '> [!NOTE]\n> ${1:' + t('editor.slashCalloutText') + '}\n' },
    { cmd: 'tip', detail: t('editor.slashTip'), body: '> [!TIP]\n> ${1:' + t('editor.slashCalloutText') + '}\n' },
    { cmd: 'warning', detail: t('editor.slashWarning'), body: '> [!WARNING]\n> ${1:' + t('editor.slashCalloutText') + '}\n' },
    { cmd: 'code', detail: t('editor.slashCode'), body: '```${1:js}\n${2:// code}\n```\n' },
    { cmd: 'todo', detail: t('editor.slashTodo'), body: '- [ ] ${1:' + t('editor.slashTodoItem') + '}' },
    { cmd: 'h1', detail: t('editor.slashHeading', { n: 1 }), body: '# ${1:' + t('editor.slashHeadingText') + '}' },
    { cmd: 'h2', detail: t('editor.slashHeading', { n: 2 }), body: '## ${1:' + t('editor.slashHeadingText') + '}' },
    { cmd: 'h3', detail: t('editor.slashHeading', { n: 3 }), body: '### ${1:' + t('editor.slashHeadingText') + '}' },
    { cmd: 'wikilink', detail: t('editor.slashWikilink'), body: '[[${1:' + t('editor.slashWikilinkTarget') + '}]]' },
    { cmd: 'katex', detail: t('editor.slashKatex'), body: '$$\n${1:E = mc^2}\n$$\n' },
    { cmd: 'divider', detail: t('editor.slashDivider'), body: '\n---\n' },
    {
      cmd: 'date',
      detail: t('editor.slashDate'),
      body: () => new Date().toISOString().slice(0, 10),
    },
  ];
};

export function registerSlashCommands(monaco: typeof Monaco) {
  if (registered) return;
  registered = true;

  monaco.languages.registerCompletionItemProvider('markdown', {
    triggerCharacters: ['/'],
    provideCompletionItems(model: Monaco.editor.ITextModel, position: Monaco.Position) {
      const lineToCursor: string = model.getValueInRange({
        startLineNumber: position.lineNumber,
        startColumn: 1,
        endLineNumber: position.lineNumber,
        endColumn: position.column,
      });
      // Only trigger when the "/" starts a token (line start or after whitespace).
      const match = lineToCursor.match(/(?:^|\s)\/(\w*)$/);
      if (!match) return { suggestions: [] };

      const typed = match[1] ?? '';
      const startColumn = position.column - typed.length - 1; // include the "/"
      const range = {
        startLineNumber: position.lineNumber,
        endLineNumber: position.lineNumber,
        startColumn,
        endColumn: position.column,
      };

      const suggestions = slashCommands().map((s, i) => ({
        label: `/${s.cmd}`,
        kind: monaco.languages.CompletionItemKind.Snippet,
        detail: s.detail,
        insertText: typeof s.body === 'function' ? s.body() : s.body,
        insertTextRules: monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
        filterText: `/${s.cmd}`,
        sortText: String(i).padStart(2, '0'),
        range,
      }));

      return { suggestions };
    },
  });
}
