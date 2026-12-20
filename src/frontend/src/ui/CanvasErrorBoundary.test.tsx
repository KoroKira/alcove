import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import CanvasErrorBoundary from './CanvasErrorBoundary';
import ErrorBoundary from './ErrorBoundary';
import { setLanguage } from '../i18n';

afterEach(() => vi.restoreAllMocks());
// Error boundaries read the real i18n instance (class components);
// jsdom reports en-US, so pin French for these assertions.
beforeAll(async () => { await setLanguage('fr'); });

describe('CanvasErrorBoundary', () => {
  it('keeps global navigation available and remounts the canvas on retry', () => {
    const onOpenLibrary = vi.fn();
    let shouldThrow = true;
    vi.spyOn(console, 'error').mockImplementation(() => {});

    function Canvas() {
      if (shouldThrow) throw new Error('canvas render failed');
      return <div>Canvas restored</div>;
    }

    render(
      <>
        <nav aria-label="Navigation principale"><button>Accueil</button></nav>
        <CanvasErrorBoundary onOpenLibrary={onOpenLibrary}>
          <Canvas />
        </CanvasErrorBoundary>
      </>,
    );

    expect(screen.getByRole('alert')).toHaveTextContent('Les dernières modifications peuvent ne pas avoir été enregistrées.');
    expect(screen.getByRole('navigation', { name: 'Navigation principale' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ouvrir l’accueil' }));
    expect(onOpenLibrary).toHaveBeenCalledOnce();

    shouldThrow = false;
    fireEvent.click(screen.getByRole('button', { name: 'Réessayer la page de dessin' }));
    expect(screen.getByText('Canvas restored')).toBeInTheDocument();
  });
});

describe('ErrorBoundary', () => {
  it('does not claim unsaved data is safe and offers a real reload', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    function BrokenApp(): never { throw new Error('app render failed'); }

    render(<ErrorBoundary><BrokenApp /></ErrorBoundary>);

    expect(screen.getByRole('alert')).toHaveTextContent('Les dernières modifications peuvent ne pas avoir été enregistrées');
    expect(screen.getByRole('button', { name: 'Recharger la page' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Réessayer sans recharger' })).not.toBeInTheDocument();
  });
});

describe('chunk-load recovery in error boundaries (GraphView incident)', () => {
  const chunkError = () =>
    new Error('Unable to preload CSS for /assets/GraphView-CCYVqHob.css');

  it('ErrorBoundary auto-recovers instead of the crash screen', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const recoverChunk = vi.fn(() => true);
    function BrokenApp(): never { throw chunkError(); }
    render(
      <ErrorBoundary recoverChunk={recoverChunk}>
        <BrokenApp />
      </ErrorBoundary>,
    );
    expect(recoverChunk).toHaveBeenCalledOnce();
    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('ErrorBoundary shows the crash screen when the claim is refused', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const recoverChunk = vi.fn(() => false);
    function BrokenApp(): never { throw chunkError(); }
    render(
      <ErrorBoundary recoverChunk={recoverChunk}>
        <BrokenApp />
      </ErrorBoundary>,
    );
    expect(recoverChunk).toHaveBeenCalledOnce();
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('ErrorBoundary does not recover non-chunk errors', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const recoverChunk = vi.fn(() => true);
    function BrokenApp(): never { throw new Error('render bug'); }
    render(
      <ErrorBoundary recoverChunk={recoverChunk}>
        <BrokenApp />
      </ErrorBoundary>,
    );
    expect(recoverChunk).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('CanvasErrorBoundary auto-recovers chunk errors', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const recoverChunk = vi.fn(() => true);
    function BrokenCanvas(): never {
      throw new Error('Failed to fetch dynamically imported module: CanvasView');
    }
    render(
      <CanvasErrorBoundary onOpenLibrary={() => {}} recoverChunk={recoverChunk}>
        <BrokenCanvas />
      </CanvasErrorBoundary>,
    );
    expect(recoverChunk).toHaveBeenCalledOnce();
    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
