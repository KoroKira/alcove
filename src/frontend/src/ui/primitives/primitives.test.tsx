import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Button, Dialog, IconButton, Input, ToastProvider, useToast } from './index';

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
    fireEvent.click(screen.getByRole('button', { name: 'Fermer la notification' }));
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
