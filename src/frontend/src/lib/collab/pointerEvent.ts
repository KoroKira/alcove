/**
 * Normalise the event handed to Excalidraw's imperative pointer callbacks.
 *
 * The fork is asymmetric: `onPointerDown` is triggered from React's
 * synthetic handler, so the callback receives a synthetic event carrying
 * `nativeEvent`; `onPointerUp` is triggered from a window listener the
 * fork registers on pointer-down, so the callback receives the native
 * `PointerEvent` itself, which has no `nativeEvent` property.
 *
 * Reading `.nativeEvent.clientX` unconditionally therefore threw a
 * TypeError on every pointer-up. Because the fork triggers the callback
 * *before* finalising the in-progress element, the throw aborted stroke
 * finalisation: on a phone, one touch-drag drew, the next gesture was
 * swallowed cleaning up, and drawing only worked every other stroke
 * ("click, then draw, re-click between every stroke").
 *
 * Accept both shapes (and anything else) and return coordinates only
 * when they are usable, so a malformed event can never break drawing.
 */
export function pointerClientCoords(
  event: unknown,
): { clientX: number; clientY: number } | null {
  if (!event || typeof event !== "object") return null;
  const candidate =
    "nativeEvent" in event &&
    (event as { nativeEvent?: unknown }).nativeEvent &&
    typeof (event as { nativeEvent?: unknown }).nativeEvent === "object"
      ? (event as { nativeEvent: object }).nativeEvent
      : event;
  const { clientX, clientY } = candidate as {
    clientX?: unknown;
    clientY?: unknown;
  };
  if (typeof clientX !== "number" || typeof clientY !== "number") return null;
  if (!Number.isFinite(clientX) || !Number.isFinite(clientY)) return null;
  return { clientX, clientY };
}
