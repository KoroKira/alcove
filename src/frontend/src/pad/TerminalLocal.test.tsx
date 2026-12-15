import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import TerminalLocal from './TerminalLocal';

vi.mock('../hooks/useAppConfig', () => ({
  useAppConfig: vi.fn(),
}));

import { useAppConfig, type AppConfig } from '../hooks/useAppConfig';

const config = (ttydUrl: string): AppConfig => ({
  coderUrl: '', ttydUrl, posthogKey: '', posthogHost: '', devMode: false, registrationContactEmail: '',
});

describe('TerminalLocal', () => {
  it('does not contact localhost or render an iframe when terminal is not configured', () => {
    vi.mocked(useAppConfig).mockReturnValue({
      config: config(''),
      isLoadingConfig: false,
      configError: null,
      isConfigError: false,
    });

    render(<TerminalLocal />);

    expect(screen.getByRole('status')).toHaveTextContent('terminal.disabled');
    expect(screen.queryByTitle('Terminal configuré')).not.toBeInTheDocument();
  });

  it('loads only the explicitly configured terminal URL', () => {
    vi.mocked(useAppConfig).mockReturnValue({
      config: config('https://terminal.example.test/'),
      isLoadingConfig: false,
      configError: null,
      isConfigError: false,
    });

    render(<TerminalLocal />);

    expect(screen.getByTitle('terminal.configured')).toHaveAttribute('src', 'https://terminal.example.test/');
    expect(screen.getByRole('status')).toHaveTextContent('terminal.loading');
  });
});
