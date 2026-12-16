/**
 * Guest canvas scene preparation (issue #63).
 *
 * The resolve payload already carries the canvas scene (elements +
 * files) scoped to the share token, so rendering shapes for a guest
 * needs no extra endpoint. This module is the pure, Excalidraw-free
 * half: it decides what a guest viewer may see, so the lazy
 * GuestCanvasView chunk only has to mount it read-only.
 *
 * Privacy rules applied here, before anything reaches the renderer:
 * - element links are stripped (a guest click must never navigate to
 *   a URL the pad author embedded, and link targets are not content
 *   the guest needs);
 * - customData is stripped (custom embeddables carry markdown/HTML
 *   source; guests get a matte placeholder, never executed markup);
 * - only image files actually referenced by a visible image element
 *   are kept, and only inline ``data:image/`` payloads: an external
 *   file URL would leak the guest's visit to a third party;
 * - unknown element types are dropped rather than handed to the
 *   renderer blind.
 */

const KNOWN_TYPES = new Set([
  'rectangle', 'diamond', 'ellipse', 'arrow', 'line', 'freedraw',
  'text', 'image', 'frame', 'magicframe', 'embeddable',
]);

export interface GuestCanvasScene {
  elements: Record<string, unknown>[];
  files: Record<string, unknown>;
  /** Non-deleted elements, i.e. what the guest actually sees. */
  visibleCount: number;
  /** Text elements in reading order, for the accessible fallback. */
  texts: { id: string; text: string }[];
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function prepareGuestCanvas(data: unknown): GuestCanvasScene {
  const root = asRecord(data);
  const rawElements = Array.isArray(root.elements) ? root.elements : [];
  const rawFiles = asRecord(root.files);

  const elements: Record<string, unknown>[] = [];
  const referencedFileIds = new Set<string>();
  let visibleCount = 0;

  for (const raw of rawElements) {
    const element = asRecord(raw);
    const type = typeof element.type === 'string' ? element.type : '';
    if (!KNOWN_TYPES.has(type)) continue;
    // Copy minus the fields a guest renderer must not act on. Deleted
    // elements stay in the scene: Excalidraw hides them, and bound
    // elements / containers may still reference their ids.
    const { link: _link, customData: _customData, ...rest } = element;
    elements.push(rest);
    if (element.isDeleted === true) continue;
    visibleCount += 1;
    if (type === 'image' && typeof element.fileId === 'string') {
      referencedFileIds.add(element.fileId);
    }
  }

  const files: Record<string, unknown> = {};
  for (const fileId of referencedFileIds) {
    const file = asRecord(rawFiles[fileId]);
    const dataURL = typeof file.dataURL === 'string' ? file.dataURL : '';
    if (dataURL.startsWith('data:image/')) files[fileId] = file;
  }

  const texts = elements
    .filter(element => element.type === 'text' && element.isDeleted !== true
      && typeof element.text === 'string' && element.text.trim())
    .sort((a, b) => (Number(a.y) || 0) - (Number(b.y) || 0)
      || (Number(a.x) || 0) - (Number(b.x) || 0))
    .map((element, index) => ({
      id: typeof element.id === 'string' && element.id ? element.id : `text-${index}`,
      text: element.text as string,
    }));

  return { elements, files, visibleCount, texts };
}
