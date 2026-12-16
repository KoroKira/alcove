import { describe, expect, it } from 'vitest';
import { prepareGuestCanvas } from './guestCanvas';

const scene = {
  elements: [
    {
      id: 'rect-1', type: 'rectangle', x: 0, y: 0, width: 120, height: 60,
      link: 'https://example.com/secret-target',
      customData: { source: '<script>alert(1)</script>' },
    },
    { id: 'label', type: 'text', x: 10, y: 80, text: 'Capteur' },
    { id: 'label-2', type: 'text', x: 10, y: 20, text: 'Pompe' },
    { id: 'gone', type: 'text', x: 0, y: 0, text: 'Supprimé', isDeleted: true },
    { id: 'img-1', type: 'image', x: 200, y: 0, fileId: 'file-inline' },
    { id: 'img-2', type: 'image', x: 320, y: 0, fileId: 'file-external' },
    { id: 'embed-1', type: 'embeddable', x: 0, y: 160, link: 'https://video.example/x' },
    { id: 'weird', type: 'hologram', x: 0, y: 0 },
  ],
  files: {
    'file-inline': { id: 'file-inline', dataURL: 'data:image/png;base64,AAAA' },
    'file-external': { id: 'file-external', dataURL: 'https://tracker.example/pixel.png' },
    'file-unreferenced': { id: 'file-unreferenced', dataURL: 'data:image/png;base64,BBBB' },
  },
  appState: { 'owner-user-id': { viewBackgroundColor: '#000000' } },
};

describe('prepareGuestCanvas (#63)', () => {
  it('keeps shapes and strips links and customData', () => {
    const prepared = prepareGuestCanvas(scene);
    const rect = prepared.elements.find(element => element.id === 'rect-1');
    expect(rect).toBeDefined();
    expect(rect).not.toHaveProperty('link');
    expect(rect).not.toHaveProperty('customData');
    const embed = prepared.elements.find(element => element.id === 'embed-1');
    expect(embed).not.toHaveProperty('link');
    // Unknown element types never reach the renderer.
    expect(prepared.elements.some(element => element.id === 'weird')).toBe(false);
  });

  it('keeps only referenced inline image files', () => {
    const prepared = prepareGuestCanvas(scene);
    expect(Object.keys(prepared.files)).toEqual(['file-inline']);
  });

  it('counts visible elements and lists texts in reading order', () => {
    const prepared = prepareGuestCanvas(scene);
    // 8 raw - 1 unknown - 1 deleted = 6 visible.
    expect(prepared.visibleCount).toBe(6);
    expect(prepared.texts.map(item => item.text)).toEqual(['Pompe', 'Capteur']);
  });

  it('tolerates malformed payloads', () => {
    expect(prepareGuestCanvas(null)).toEqual({
      elements: [], files: {}, visibleCount: 0, texts: [],
    });
    expect(prepareGuestCanvas({ elements: 'nope', files: [] }).visibleCount).toBe(0);
    expect(prepareGuestCanvas({ elements: [null, 42, { type: 'rectangle' }] })
      .visibleCount).toBe(1);
  });
});
