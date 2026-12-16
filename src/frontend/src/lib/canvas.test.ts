import { describe, expect, it } from 'vitest';
import { adaptSceneToTheme, canvasPaperColor, ensureCanvasCollaborators, initialCanvasData, mixHex, normalizeCanvasData, resolveCanvasItemColors } from './canvas';
import { INITIAL_APP_DATA } from '../constants';

describe('initial canvas data', () => {
  it('provides Excalidraw a collaborator map before a pad scene loads', () => {
    expect(INITIAL_APP_DATA.appState.collaborators).toBeInstanceOf(Map);
  });
});

describe('ensureCanvasCollaborators', () => {
  it('supplies the iterable required by Excalidraw after partial app-state updates', () => {
    expect(ensureCanvasCollaborators({ theme: 'dark' }).collaborators).toBeInstanceOf(Map);
  });

  it('preserves the current collaborator map', () => {
    const collaborators = new Map();
    expect(ensureCanvasCollaborators({ collaborators }).collaborators).toBe(collaborators);
  });
});

describe('normalizeCanvasData', () => {
  it.each([
    ['missing', undefined],
    ['null', null],
    ['array', []],
    ['invalid object', {}],
  ])('normalizes %s searchMatches to null', (_label, searchMatches) => {
    const appState = searchMatches === undefined ? {} : { searchMatches };
    const normalized = normalizeCanvasData({ elements: [], appState });

    expect(normalized.appState.searchMatches).toBeNull();
  });

  it('preserves existing search matches', () => {
    const searchMatches = { focusedId: null, matches: [{ id: 'shape-1', focus: false, matchedLines: [] }] };
    const normalized = normalizeCanvasData({ elements: [], appState: { searchMatches } });

    expect(normalized.appState.searchMatches).toBe(searchMatches);
  });
});

describe('canvasPaperColor', () => {
  it('keeps the official pad.ws paper near-neutral', () => {
    expect(canvasPaperColor('#fafafa', false)).toBe('#fafafa');
    expect(canvasPaperColor('#1a1a1a', true)).toBe('#17171a');
  });

  it('only whispers a saturated theme tint into the paper', () => {
    // Nord bg0 #2e3440 raw would fight pastel fills; paper stays dark-neutral.
    const paper = canvasPaperColor('#2e3440', true);
    expect(paper).toBe(mixHex('#16161a', '#2e3440', 0.3));
    expect(paper).not.toBe('#2e3440');
  });
});

describe('adaptSceneToTheme', () => {
  it('never recolours existing elements', () => {
    const elements = [
      { id: 'a', strokeColor: '#1e1e1e', backgroundColor: '#a5d8ff' },
      { id: 'b', strokeColor: '#ffffff', backgroundColor: 'transparent' },
    ];
    const scene = { elements, appState: { viewBackgroundColor: '#ffffff' } };
    const adapted = adaptSceneToTheme(scene, '#17171a', '#fafafa', true);
    expect(adapted.elements).toBe(elements);
    expect(adapted.appState.theme).toBe('dark');
    expect(adapted.appState.viewBackgroundColor).toBe('#17171a');
    expect(adapted.appState.currentItemStrokeColor).toBe('#fafafa');
    expect(adapted.appState.currentItemBackgroundColor).toBe('transparent');
  });
});

describe('user-chosen canvas colours', () => {
  it('preserves stroke and fill picked by the user across theme changes', () => {
    const scene = {
      elements: [],
      appState: { currentItemStrokeColor: '#e03131', currentItemBackgroundColor: '#a5d8ff' },
    };
    const adapted = adaptSceneToTheme(scene, '#17171a', '#fafafa', true, '#1f2328');
    expect(adapted.appState.currentItemStrokeColor).toBe('#e03131');
    expect(adapted.appState.currentItemBackgroundColor).toBe('#a5d8ff');
  });

  it('only the previous default ink follows the theme', () => {
    expect(
      resolveCanvasItemColors({ currentItemStrokeColor: '#4c4f69' }, '#cdd6f4', '#4c4f69'),
    ).toEqual({ currentItemStrokeColor: '#cdd6f4', currentItemBackgroundColor: 'transparent' });
    // Factory default and unset both take the theme ink.
    expect(resolveCanvasItemColors({ currentItemStrokeColor: '#1e1e1e' }, '#fafafa').currentItemStrokeColor).toBe('#fafafa');
    expect(resolveCanvasItemColors(undefined, '#fafafa').currentItemStrokeColor).toBe('#fafafa');
    // A deliberate transparent fill is a user choice too.
    expect(
      resolveCanvasItemColors(
        { currentItemStrokeColor: '#e03131', currentItemBackgroundColor: 'transparent' },
        '#fafafa',
      ).currentItemBackgroundColor,
    ).toBe('transparent');
  });
});

describe('initialCanvasData (first-load dark canvas race)', () => {
  it('mounts a dark app theme on dark paper, never the white default', () => {
    const data = initialCanvasData({ bg: '#17171a', ink: '#fafafa', dark: true });
    expect(data.appState.theme).toBe('dark');
    expect(data.appState.viewBackgroundColor).toBe('#17171a');
    expect(data.appState.currentItemStrokeColor).toBe('#fafafa');
  });

  it('mounts a light app theme as light, not the hardcoded dark initial theme', () => {
    const data = initialCanvasData({ bg: '#fafafa', ink: '#333333', dark: false });
    expect(data.appState.theme).toBe('light');
    expect(data.appState.viewBackgroundColor).toBe('#fafafa');
    expect(data.appState.currentItemStrokeColor).toBe('#333333');
  });

  it('keeps the mount invariants Excalidraw needs (collaborators, grid, empty scene)', () => {
    const data = initialCanvasData({ bg: '#17171a', ink: '#fafafa', dark: true });
    expect(data.appState.collaborators).toBeInstanceOf(Map);
    expect(data.appState.gridModeEnabled).toBe(true);
    expect(data.elements).toEqual([]);
  });
});
