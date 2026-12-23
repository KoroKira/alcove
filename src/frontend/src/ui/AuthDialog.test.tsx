import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuthDialog from './AuthDialog';

// No Excalidraw mock: the gate is standalone markup since issue #34.
vi.mock('../hooks/useAppConfig', () => ({ useAppConfig: () => ({ config: undefined }) }));
vi.mock('../lib/posthog', () => ({ capture: vi.fn() }));

afterEach(() => {
  window.history.replaceState({}, '', '/');
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
});

describe('AuthDialog', () => {
  it('explains an expired or replayed login state and removes the stale query flag', async () => {
    window.history.replaceState({}, '', '/?auth_error=state&keep=1#workspace');

    render(<AuthDialog />);

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'auth.expired',
    );
    expect(screen.getByRole('button', { name: 'auth.signIn' })).toBeInTheDocument();
    await waitFor(() => expect(window.location.href).toContain('/?keep=1#workspace'));
  });

  it('brands the gate as Alcove, with no pad.ws splash or star button', () => {
    const { container } = render(<AuthDialog />);
    expect(screen.getByRole('heading', { name: 'Alcove' })).toBeInTheDocument();
    expect(container.textContent).not.toContain('pad.ws');
    expect(screen.queryByRole('link', { name: /star/i })).not.toBeInTheDocument();
  });

  it('does not show a login error for a normal visit', () => {
    render(<AuthDialog />);

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('distinguishes an unavailable session check from a confirmed signed-out state', () => {
    const retry = vi.fn();
    render(<AuthDialog verificationUnavailable onRetryVerification={retry} />);

    expect(screen.getByRole('alert')).toHaveTextContent('auth.verificationUnavailable');
    expect(screen.getByRole('button', { name: 'auth.retry' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'auth.signIn' })).not.toBeInTheDocument();

    screen.getByRole('button', { name: 'auth.retry' }).click();
    expect(retry).toHaveBeenCalledOnce();
  });

  it('opens the login popup on the web (unchanged flow)', () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    const assign = vi.fn();
    vi.stubGlobal('location', { href: 'http://localhost/', assign });

    render(<AuthDialog />);
    screen.getByRole('button', { name: 'auth.signIn' }).click();

    expect(open).toHaveBeenCalledWith(
      '/api/auth/login?popup=1&lang=fr',
      'authPopup',
      'width=520,height=720',
    );
    expect(assign).not.toHaveBeenCalled();
  });

  it('redirects the main window to login inside the Tauri shell (#65)', () => {
    // The shell injects __TAURI_INTERNALS__ into every webview; a popup
    // there would authenticate the wrong cookie jar, so sign-in is a
    // full-window redirect through Keycloak and back to /.
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    const assign = vi.fn();
    vi.stubGlobal('location', { href: 'https://app-alcove.codicam.fr/', assign });

    render(<AuthDialog />);
    screen.getByRole('button', { name: 'auth.signIn' }).click();

    expect(assign).toHaveBeenCalledWith('/api/auth/login?lang=fr');
    expect(open).not.toHaveBeenCalled();
  });
});
