import { fireEvent, render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useKeyboardShortcuts } from './useKeyboardShortcuts';

function Harness({ handlers }: { handlers: Parameters<typeof useKeyboardShortcuts>[0] }) {
  useKeyboardShortcuts(handlers);
  return (
    <div
      data-testid="editor"
      onKeyDown={e => {
        // Monaco swallows Ctrl+K as its chord prefix: it stops the
        // event before any bubble-phase document listener sees it.
        if (e.key === 'k') e.stopPropagation();
      }}
    >
      <textarea aria-label="Éditeur" />
    </div>
  );
}

describe('useKeyboardShortcuts', () => {
  it('opens the palette from inside an editor that swallows Ctrl+K', () => {
    const onSearch = vi.fn();
    const { getByLabelText } = render(<Harness handlers={{ onSearch }} />);
    fireEvent.keyDown(getByLabelText('Éditeur'), { key: 'k', ctrlKey: true });
    expect(onSearch).toHaveBeenCalledOnce();
  });

  it('keeps other shortcuts bubble-phase so editor bindings survive', () => {
    const onDashboard = vi.fn();
    const editorSaw = vi.fn();
    const { getByLabelText } = render(
      <div onKeyDown={editorSaw}>
        <Harness handlers={{ onDashboard }} />
      </div>,
    );
    fireEvent.keyDown(getByLabelText('Éditeur'), { key: 'd', ctrlKey: true });
    expect(editorSaw).toHaveBeenCalled();
    expect(onDashboard).toHaveBeenCalledOnce();
  });

  it('does not fire plain keys without a modifier', () => {
    const onSearch = vi.fn();
    const { getByLabelText } = render(<Harness handlers={{ onSearch }} />);
    fireEvent.keyDown(getByLabelText('Éditeur'), { key: 'k' });
    expect(onSearch).not.toHaveBeenCalled();
  });
});
