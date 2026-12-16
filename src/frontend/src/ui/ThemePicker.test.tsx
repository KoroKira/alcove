import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ThemePicker from './ThemePicker';
import { loadCustomThemes } from '../themes/community';
import type { Theme } from '../themes';

const validThemeFile = JSON.stringify({
  format: 'alcove-theme',
  version: 1,
  name: 'Forêt Calme',
  author: 'communauté',
  dark: true,
  tokens: {
    '--ap-bg0': '#1b221d',
    '--ap-text0': '#e6ede7',
    '--ap-accent': '#7fb069',
  },
});

const hostileThemeFile = JSON.stringify({
  format: 'alcove-theme',
  version: 1,
  name: 'Hostile',
  dark: true,
  tokens: {
    '--ap-bg0': 'url(https://evil.example/track.png)',
    '--ap-text0': '#eeeeee',
    '--ap-accent': 'expression(alert(1))',
    '--ap-z-modal': '99999',
  },
});

function setup(currentThemeId = 'pad-light') {
  const onSelect = vi.fn();
  render(
    <ThemePicker
      currentThemeId={currentThemeId}
      onClose={() => {}}
      onSelect={onSelect}
      onOpenBuilder={() => {}}
    />,
  );
  return onSelect;
}

async function importFile(content: string) {
  fireEvent.click(screen.getByRole('button', { name: 'themePicker.import' }));
  const input = document.querySelector<HTMLInputElement>('input[type="file"]');
  expect(input).not.toBeNull();
  const file = new File([content], 'theme.json', { type: 'application/json' });
  fireEvent.change(input!, { target: { files: [file] } });
}

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe('theme gallery (issue #36)', () => {
  it('shows brand themes, community presets and the import entry point', () => {
    setup();
    expect(screen.getByText('Alcove Clair')).toBeInTheDocument();
    expect(screen.getByText('Alcove Sombre')).toBeInTheDocument();
    expect(screen.getByText('Catppuccin Mocha')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'themePicker.import' })).toBeInTheDocument();
    // Already on a brand theme: no reset button needed.
    expect(screen.queryByRole('button', { name: /themePicker.resetBrand/ })).toBeNull();
  });

  it('offers one-click return to the brand theme from a preset', () => {
    const onSelect = setup('mocha');
    fireEvent.click(screen.getByRole('button', { name: /themePicker.resetBrand/ }));
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ id: 'pad-dark' }));
    expect(localStorage.getItem('alcove-theme')).toBe('pad-dark');
  });

  it('previews a valid import before applying or storing anything', async () => {
    const onSelect = setup();
    await importFile(validThemeFile);
    expect(await screen.findByText('themePicker.importPreview')).toBeInTheDocument();
    // Gallery card + import preview both name the theme.
    expect(screen.getAllByText(/Forêt Calme/).length).toBeGreaterThanOrEqual(2);
    // Not applied, not stored yet.
    expect(onSelect).not.toHaveBeenCalled();
    expect(loadCustomThemes()).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: 'themePicker.importApply' }));
    await waitFor(() => expect(onSelect).toHaveBeenCalled());
    const applied = onSelect.mock.calls[0]?.[0] as Theme;
    expect(applied.name).toBe('Forêt Calme');
    expect(applied.source).toBe('imported');
    expect(loadCustomThemes().map(t => t.id)).toEqual([applied.id]);
    expect(localStorage.getItem('alcove-theme')).toBe(applied.id);
    expect(document.documentElement.style.getPropertyValue('--ap-bg0')).toBe('#1b221d');
  });

  it('rejects a hostile file and leaves the current theme untouched', async () => {
    const onSelect = setup();
    document.documentElement.style.setProperty('--ap-bg0', '#fafafa');
    await importFile(hostileThemeFile);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('themePicker.errors.badTokenValue');
    expect(alert.textContent).toContain('themePicker.errors.unknownToken');
    expect(onSelect).not.toHaveBeenCalled();
    expect(loadCustomThemes()).toHaveLength(0);
    expect(document.documentElement.style.getPropertyValue('--ap-bg0')).toBe('#fafafa');
  });

  it('shows the community gallery and applies a gallery theme locally', () => {
    const onSelect = setup();
    expect(screen.getByText('themePicker.gallery')).toBeInTheDocument();
    expect(screen.getByText('Papier Sépia')).toBeInTheDocument();
    expect(screen.getByText('Ardoise')).toBeInTheDocument();
    expect(screen.getByText(/Warm paper, sepia ink/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Papier Sépia/ }));
    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'custom-gallery-papier-sepia', source: 'imported' }),
    );
    expect(loadCustomThemes().map(t => t.id)).toContain('custom-gallery-papier-sepia');
    expect(localStorage.getItem('alcove-theme')).toBe('custom-gallery-papier-sepia');
    expect(document.documentElement.style.getPropertyValue('--ap-bg0')).toBe('#f7f2e9');
  });

  it('exports a stored custom theme as a downloadable file', async () => {
    localStorage.setItem('alcove-custom-themes', JSON.stringify([{
      id: 'custom-sepia', name: 'Atelier Sépia', dark: false, source: 'builder',
      swatches: ['#f4ead8', '#8a5a2b', '#b07d4f', '#5c7350'],
      vars: { '--ap-bg0': '#f4ead8', '--ap-text0': '#3d2c17', '--ap-accent': '#8a5a2b' },
    }]));
    const createObjectURL = vi.fn(() => 'blob:theme');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    setup();
    expect(screen.getByText('Atelier Sépia')).toBeInTheDocument();
    // 3 gallery cards + the stored custom theme all offer export.
    const exportButtons = screen.getAllByRole('button', { name: 'themePicker.export' });
    expect(exportButtons).toHaveLength(4);
    fireEvent.click(exportButtons[exportButtons.length - 1]!);
    expect(createObjectURL).toHaveBeenCalled();
    expect(click).toHaveBeenCalled();
  });
});
