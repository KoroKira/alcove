/**
 * Regression: drawing on iPhone only worked every other stroke. The
 * fork's onPointerDown hands Collab a React synthetic event, its
 * onPointerUp hands the native PointerEvent; reading
 * `event.nativeEvent.clientX` threw on pointer-up, before the fork
 * finalised the freedraw element, so the next gesture was swallowed.
 */
import { describe, expect, it } from "vitest";
import { pointerClientCoords } from "./pointerEvent";

describe("pointerClientCoords", () => {
  it("reads a native PointerEvent (the onPointerUp shape)", () => {
    const native = new PointerEvent("pointerup", { clientX: 120, clientY: 340 });
    expect(pointerClientCoords(native)).toEqual({ clientX: 120, clientY: 340 });
  });

  it("reads a React synthetic event (the onPointerDown shape)", () => {
    const synthetic = {
      nativeEvent: new PointerEvent("pointerdown", { clientX: 60, clientY: 180 }),
      clientX: 60,
      clientY: 180,
    };
    expect(pointerClientCoords(synthetic)).toEqual({ clientX: 60, clientY: 180 });
  });

  it("never throws on missing or malformed events", () => {
    expect(pointerClientCoords(undefined)).toBeNull();
    expect(pointerClientCoords(null)).toBeNull();
    expect(pointerClientCoords({})).toBeNull();
    expect(pointerClientCoords({ nativeEvent: undefined })).toBeNull();
    expect(pointerClientCoords({ clientX: "60", clientY: 180 })).toBeNull();
    expect(pointerClientCoords({ clientX: Number.NaN, clientY: 180 })).toBeNull();
    expect(pointerClientCoords({ clientX: 60, clientY: Number.POSITIVE_INFINITY })).toBeNull();
  });
});
