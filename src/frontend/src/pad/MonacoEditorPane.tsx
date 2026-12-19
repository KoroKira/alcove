import type { ComponentProps } from 'react';
import Editor, { loader } from '@monaco-editor/react';
// Bundle only Monaco's core editor API (+ language registrations)
// instead of the full package (all 60+ languages OOMs the build).
// This local instance is shared with monaco-vim and works offline
// (PWA). It lives in its own lazy chunk (perf lot 2026-12-19):
// DocumentPad imports this pane dynamically, so the 2.76 MB editor
// keeps a stable hash across DocumentPad changes and a document
// opened in preview-only mode never downloads it.
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api';
import 'monaco-editor/esm/vs/basic-languages/monaco.contribution'; // syntax highlighting (incl. markdown)
// Ctrl+M (Ctrl+Shift+M on macOS) toggles "Tab moves focus" — the
// keyboard exit from the editor (issue #33). editor.api alone does
// not register this action, so the shortcut was dead.
import 'monaco-editor/esm/vs/editor/contrib/toggleTabFocusMode/browser/toggleTabFocusMode';

// Markdown/LaTeX need no language worker; stub it to silence the worker error.
(self as typeof self & { MonacoEnvironment?: monaco.Environment }).MonacoEnvironment = {
  // No-op worker stub: only the methods Monaco calls on it are provided.
  getWorker: () => ({ postMessage() {}, terminate() {}, addEventListener() {}, removeEventListener() {} }) as unknown as Worker,
};
loader.config({ monaco });

export default function MonacoEditorPane(props: ComponentProps<typeof Editor>) {
  return <Editor {...props} />;
}
