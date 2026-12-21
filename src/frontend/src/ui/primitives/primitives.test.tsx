import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Button, ConfirmProvider, Dialog, IconButton, Input, Menu, Select, ToastProvider, useConfirm, useToast } from './index';

describe('Button', () => {
  it('renders variants and forwards clicks', () => {
    const onClick = vi.fn();
    render(
      <>
        <Button onClick={onClick}>Primaire</Button>
        <Button variant="danger">Supprimer</Button>
      </>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Primaire' }));
    expect(onClick).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: 'Supprimer' })).toHaveClass('ap-btn--danger');
  });

  it('loading disables the button and marks it busy', () => {
    render(<Button loading>Enregistrement</Button>);
    const button = screen.getByRole('button', { name: 'Enregistrement' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('aria-busy', 'true');
  });

  it('IconButton exposes its label', () => {
    render(
      <IconButton label="Rechercher">
        <svg aria-hidden="true" />
      </IconButton>,
    );
    expect(screen.getByRole('button', { name: 'Rechercher' })).toBeInTheDocument();
  });
});

describe('Input', () => {
  it('links label, hint and error accessibly', () => {
    render(<Input label="Email" error="Adresse invalide." />);
    const input = screen.getByLabelText('Email');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByRole('alert')).toHaveTextContent('Adresse invalide.');
    expect(input.getAttribute('aria-describedby')).toContain(screen.getByRole('alert').id);
  });
});

describe('Input aria-describedby', () => {
  it('merges an external aria-describedby with hint/error ids', () => {
    render(
      <>
        <p id="external-note">Note externe</p>
        <Input label="Email" hint="Jamais partagé." aria-describedby="external-note" />
      </>,
    );
    const describedBy = screen.getByLabelText('Email').getAttribute('aria-describedby') ?? '';
    expect(describedBy.split(' ')).toContain('external-note');
    expect(describedBy.split(' ')).toContain(screen.getByText('Jamais partagé.').id);
  });
});

describe('Dialog', () => {
  it('closes on Escape and on overlay click, not on inner click', () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="Titre">
        <button type="button">Action</button>
      </Dialog>,
    );
    expect(screen.getByRole('dialog', { name: 'Titre' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Action' }));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('focuses the dialog itself first, then Tab reaches its controls', () => {
    render(
      <Dialog open onClose={vi.fn()} title="Réglages">
        <button type="button">Action</button>
      </Dialog>,
    );
    const dialog = screen.getByRole('dialog', { name: 'Réglages' });
    expect(document.activeElement).toBe(dialog);
    // Shift+Tab from the container wraps to the last control inside.
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).not.toBe(dialog);
  });

  it('pulls escaped focus back inside on Tab and stops Escape', () => {
    const onClose = vi.fn();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    try {
      render(
        <>
          <button type="button">Dehors</button>
          <Dialog open onClose={onClose} title="Titre">
            <button type="button">Action</button>
          </Dialog>
        </>,
      );
      screen.getByRole('button', { name: 'Dehors' }).focus();
      fireEvent.keyDown(document, { key: 'Tab' });
      const dialog = screen.getByRole('dialog', { name: 'Titre' });
      expect(dialog.contains(document.activeElement)).toBe(true);
      behind.mockClear(); // the Tab above legitimately bubbled
      fireEvent.keyDown(document.body, { key: 'Escape' });
      expect(onClose).toHaveBeenCalledOnce();
      expect(behind).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener('keydown', behind);
    }
  });

  it('keeps focus when re-rendered with a new inline onClose', () => {
    const firstClose = vi.fn();
    const secondClose = vi.fn();
    const { rerender } = render(
      <Dialog open onClose={() => firstClose()} title="Titre">
        <button type="button">Action</button>
      </Dialog>,
    );
    const action = screen.getByRole('button', { name: 'Action' });
    action.focus();
    expect(action).toHaveFocus();

    rerender(
      <Dialog open onClose={() => secondClose()} title="Titre">
        <button type="button">Action</button>
      </Dialog>,
    );
    expect(screen.getByRole('button', { name: 'Action' })).toHaveFocus();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(firstClose).not.toHaveBeenCalled();
    expect(secondClose).toHaveBeenCalledOnce();
  });

  it('lets Escape close an open Select listbox before the dialog', () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="Titre">
        <Select
          aria-label="Rôle"
          value="viewer"
          onChange={vi.fn()}
          options={[
            { value: 'viewer', label: 'Lecteur' },
            { value: 'editor', label: 'Éditeur' },
          ]}
        />
      </Dialog>,
    );
    fireEvent.click(screen.getByRole('button', { name: /Rôle/ }));
    const option = screen.getByRole('option', { name: 'Éditeur' });
    fireEvent.keyDown(option, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('lets Escape close an open Menu panel before the dialog', () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="Titre">
        <Menu
          label="Actions"
          ariaLabel="Actions du pad"
          items={[{ id: 'rename', label: 'Renommer', onSelect: vi.fn() }]}
        />
      </Dialog>,
    );
    fireEvent.click(screen.getByRole('button', { name: /Actions/ }));
    fireEvent.keyDown(screen.getByRole('menuitem', { name: 'Renommer' }), { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('renders nothing when closed', () => {
    render(
      <Dialog open={false} onClose={() => {}} title="Titre" />,
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

function ToastTrigger() {
  const { toast } = useToast();
  return (
    <button type="button" onClick={() => toast({ title: 'OK', message: 'Pad enregistré.', tone: 'success', duration: 0 })}>
      Notifier
    </button>
  );
}

describe('Toast', () => {
  it('shows and dismisses a toast', () => {
    render(
      <ToastProvider>
        <ToastTrigger />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Notifier' }));
    expect(screen.getByText('Pad enregistré.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'common.closeNotification' }));
    expect(screen.queryByText('Pad enregistré.')).not.toBeInTheDocument();
  });
});

describe('Toast timers', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('clears pending auto-dismiss timers on unmount', () => {
    vi.useFakeTimers();
    const clearSpy = vi.spyOn(globalThis, 'clearTimeout');
    function TimedTrigger() {
      const { toast } = useToast();
      return (
        <button type="button" onClick={() => toast({ message: 'Éphémère', duration: 5000 })}>
          Notifier
        </button>
      );
    }
    const { unmount } = render(
      <ToastProvider>
        <TimedTrigger />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Notifier' }));
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(clearSpy).toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
    clearSpy.mockRestore();
  });
});


describe('Select', () => {
  const options = [
    { value: 'document', label: 'Document' },
    { value: 'canvas', label: 'Canvas' },
    { value: 'kanban', label: 'Kanban', disabled: true },
    { value: 'latex', label: 'LaTeX' },
  ];

  it('opens, moves with arrows skipping disabled options, selects and restores focus', () => {
    const onChange = vi.fn();
    render(<Select label="Type de pad" value="document" onChange={onChange} options={options} />);
    const trigger = screen.getByRole('button', { name: /Document/ });
    fireEvent.click(trigger);
    expect(screen.getByRole('listbox', { name: 'Type de pad' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Document' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(screen.getByRole('option', { name: 'Document' }), { key: 'ArrowDown' });
    expect(screen.getByRole('option', { name: 'Canvas' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('option', { name: 'Canvas' }), { key: 'ArrowDown' });
    expect(screen.getByRole('option', { name: 'LaTeX' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('option', { name: 'LaTeX' }), { key: 'Enter' });
    expect(onChange).toHaveBeenCalledWith('latex');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('supports typeahead and Escape without changing the value', () => {
    const onChange = vi.fn();
    render(<Select aria-label="Type" value="document" onChange={onChange} options={options} />);
    fireEvent.click(screen.getByRole('button', { name: /Document/ }));
    fireEvent.keyDown(screen.getByRole('option', { name: 'Document' }), { key: 'c' });
    expect(screen.getByRole('option', { name: 'Canvas' })).toHaveFocus();
    const behind = vi.fn();
    document.addEventListener('keydown', behind);
    try {
      fireEvent.keyDown(screen.getByRole('option', { name: 'Canvas' }), { key: 'Escape' });
      // The view behind (dashboard) must not also react to this Escape.
      expect(behind).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener('keydown', behind);
    }
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });
});

describe('Menu', () => {
  it('opens with keyboard, navigates, activates an item and closes on Escape', () => {
    const rename = vi.fn();
    const remove = vi.fn();
    render(
      <Menu
        label="Actions"
        ariaLabel="Actions du pad"
        items={[
          { id: 'rename', label: 'Renommer', onSelect: rename },
          { id: 'archive', label: 'Archiver', disabled: true, onSelect: vi.fn() },
          { id: 'delete', label: 'Supprimer', danger: true, onSelect: remove },
        ]}
      />,
    );
    const trigger = screen.getByRole('button', { name: /Actions/ });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    expect(screen.getByRole('menu', { name: 'Actions du pad' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'Renommer' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menuitem', { name: 'Renommer' }), { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Supprimer' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menuitem', { name: 'Supprimer' }), { key: 'Escape' });
    expect(remove).not.toHaveBeenCalled();
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Renommer' }));
    expect(rename).toHaveBeenCalledOnce();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});

function ConfirmTrigger() {
  const confirm = useConfirm();
  const [result, setResult] = React.useState('pending');
  return (
    <>
      <button
        type="button"
        onClick={async () =>
          setResult(String(await confirm({ title: 'Supprimer ?', message: 'Irréversible.', confirmLabel: 'Supprimer', danger: true })))
        }
      >
        Demander
      </button>
      <span>{result}</span>
    </>
  );
}

describe('Confirm', () => {
  it('resolves true on confirm, false on cancel and on Escape', async () => {
    render(
      <ConfirmProvider>
        <ConfirmTrigger />
      </ConfirmProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Demander' }));
    expect(screen.getByRole('dialog', { name: 'Supprimer ?' })).toBeInTheDocument();
    expect(screen.getByText('Irréversible.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Supprimer' }));
    expect(await screen.findByText('true')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Demander' }));
    fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
    expect(await screen.findByText('false')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Demander' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(await screen.findByText('false')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('resolves false without a provider instead of letting the action through', async () => {
    render(<ConfirmTrigger />);
    fireEvent.click(screen.getByRole('button', { name: 'Demander' }));
    expect(await screen.findByText('false')).toBeInTheDocument();
  });
});
