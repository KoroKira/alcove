/**
 * Collaboration conflict / reconnect suite (issue #54).
 *
 * There is no Yjs in the tree despite the marketing copy: realtime collab is
 * Excalidraw element reconciliation (version + versionNonce, lower nonce
 * wins ties — same rule as backend workers/canvas_worker.py) carried over
 * the Portal WebSocket, with a server SCENE_INIT on every (re)connect.
 * These tests drive the real Collab + Portal + @atyrode/excalidraw
 * reconcileElements; only the WebSocket transport and the Excalidraw API
 * surface are faked. No sleeps: reconnect backoff uses fake timers.
 */
import { act, render } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import Portal from "./Portal";
import type CollabType from "./Collab";

/* ------------------------------------------------------------------ */
/* Fake WebSocket transport                                            */
/* ------------------------------------------------------------------ */

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: FakeWebSocket[] = [];

  readyState = FakeWebSocket.CONNECTING;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number; reason: string }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(public url: string) {
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = FakeWebSocket.CLOSED;
  }
  // Test drivers -------------------------------------------------------
  open() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  serverClose(code: number) {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({ code, reason: "" });
  }
  receive(message: unknown) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  sentMessages() {
    return this.sent.map((raw) => JSON.parse(raw));
  }
}

/* ------------------------------------------------------------------ */
/* Element factory                                                     */
/* ------------------------------------------------------------------ */

type El = Record<string, unknown> & {
  id: string;
  version: number;
  versionNonce: number;
  x: number;
  isDeleted: boolean;
};

let fractionalCounter = 0;
const el = (id: string, version: number, versionNonce: number, x = 0, extra: Partial<El> = {}): El => ({
  id,
  type: "rectangle",
  x,
  y: 0,
  width: 100,
  height: 50,
  angle: 0,
  strokeColor: "#000000",
  backgroundColor: "transparent",
  fillStyle: "solid",
  strokeWidth: 2,
  strokeStyle: "solid",
  roughness: 1,
  opacity: 100,
  groupIds: [],
  frameId: null,
  roundness: null,
  seed: 1,
  version,
  versionNonce,
  isDeleted: false,
  boundElements: null,
  updated: 1,
  link: null,
  locked: false,
  fractionalIndex: `a${fractionalCounter++}`,
  ...extra,
});

const wireMessage = (type: string, userId: string, data: unknown, connectionId?: string) => ({
  type,
  pad_id: "pad-1",
  timestamp: new Date().toISOString(),
  user_id: userId,
  ...(connectionId ? { connection_id: connectionId } : {}),
  data,
});

const sceneUpdate = (userId: string, elements: El[], subtype = "SCENE_UPDATE") =>
  wireMessage("scene_update", userId, { update_subtype: subtype, elements });

/* ------------------------------------------------------------------ */
/* Collab client harness                                               */
/* ------------------------------------------------------------------ */

let Collab: typeof CollabType;

beforeAll(async () => {
  // @atyrode/excalidraw probes canvas 2d at import time; jsdom has none.
  const ctx = new Proxy(
    { filter: "none", canvas: null },
    {
      get: (target, key) => (key in target ? target[key as keyof typeof target] : () => undefined),
      set: () => true,
    },
  );
  HTMLCanvasElement.prototype.getContext = (() => ctx) as never;
  Collab = (await import("./Collab")).default;
});

interface Client {
  userId: string;
  elements: () => El[];
  setElements: (elements: El[]) => void;
  socket: () => FakeWebSocket;
  receive: (message: unknown) => void;
}

function makeClient(userId: string, initial: El[]): Client {
  let elements = [...initial];
  const api = {
    getSceneElementsIncludingDeleted: () => elements,
    getAppState: () => ({ editingElement: null, selectedElementIds: {} }),
    updateScene: (scene: { elements?: El[] }) => {
      if (scene.elements) elements = [...scene.elements];
    },
    onChange: () => () => {},
    onPointerDown: () => () => {},
    onPointerUp: () => () => {},
  };
  render(
    <Collab
      excalidrawAPI={api as never}
      user={{ id: userId, username: userId }}
      isOnline
      isLoadingAuth={false}
      padId={`pad-${userId}`}
    />,
  );
  // Each client's sockets (initial + reconnects) share its pad URL.
  const socket = () => {
    const instances = FakeWebSocket.instances.filter((ws) => ws.url.endsWith(`/ws/pad/pad-${userId}`));
    const latest = instances[instances.length - 1];
    if (!latest) throw new Error("client has no socket");
    return latest;
  };
  act(() => socket().open());
  return {
    userId,
    elements: () => elements,
    setElements: (next) => {
      elements = [...next];
    },
    socket,
    receive: (message) => act(() => socket().receive(message)),
  };
}

const byId = (elements: El[]) => new Map(elements.map((e) => [e.id, e]));
// Content summary: reconcileElements may bump the version of elements it
// adopts from the peer, so versions can legitimately differ by direction
// while the visible scene has converged.
const summary = (elements: El[]) =>
  elements
    .map((e) => ({ id: e.id, x: e.x, isDeleted: e.isDeleted }))
    .sort((a, b) => a.id.localeCompare(b.id));

beforeEach(() => {
  FakeWebSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.spyOn(console, "debug").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/* ------------------------------------------------------------------ */
/* Convergence: concurrent edits                                       */
/* ------------------------------------------------------------------ */

describe("collab convergence (two clients, same pad)", () => {
  it("simultaneous edits of the same element at the same version converge identically on both clients", () => {
    // Both clients move element "a" from v1 to v2 while apart: a tie that
    // versionNonce must break the same way everywhere (lower nonce wins).
    const alice = makeClient("alice", [el("a", 2, 111, 10)]);
    const bob = makeClient("bob", [el("a", 2, 222, 99)]);

    alice.receive(sceneUpdate("bob", [el("a", 2, 222, 99)]));
    bob.receive(sceneUpdate("alice", [el("a", 2, 111, 10)]));

    expect(summary(alice.elements())).toEqual(summary(bob.elements()));
    expect(byId(alice.elements()).get("a")?.x).toBe(10); // lower nonce (111) wins
  });

  it("concurrent edits of different elements merge as a union with no duplicates", () => {
    const alice = makeClient("alice", [el("a", 2, 111, 10)]);
    const bob = makeClient("bob", [el("b", 2, 222, 20)]);

    alice.receive(sceneUpdate("bob", [el("b", 2, 222, 20)]));
    bob.receive(sceneUpdate("alice", [el("a", 2, 111, 10)]));

    for (const client of [alice, bob]) {
      const ids = client.elements().map((e) => e.id);
      expect(new Set(ids).size).toBe(ids.length);
      expect([...ids].sort()).toEqual(["a", "b"]);
    }
    expect(summary(alice.elements())).toEqual(summary(bob.elements()));
  });

  it("a delete with a higher version beats a concurrent edit on both clients", () => {
    const alice = makeClient("alice", [el("a", 3, 111, 10)]); // edited
    const bob = makeClient("bob", [el("a", 4, 222, 0, { isDeleted: true })]); // deleted later

    alice.receive(sceneUpdate("bob", [el("a", 4, 222, 0, { isDeleted: true })]));
    bob.receive(sceneUpdate("alice", [el("a", 3, 111, 10)]));

    expect(byId(alice.elements()).get("a")?.isDeleted).toBe(true);
    expect(byId(bob.elements()).get("a")?.isDeleted).toBe(true);
  });

  it("re-delivering the same update is idempotent (no duplicates, no drift)", () => {
    const alice = makeClient("alice", [el("a", 1, 111, 0)]);
    const update = sceneUpdate("bob", [el("a", 2, 222, 42), el("b", 1, 333, 5)]);

    alice.receive(update);
    const once = summary(alice.elements());
    alice.receive(update);
    alice.receive(update);

    expect(summary(alice.elements())).toEqual(once);
    expect(alice.elements()).toHaveLength(2);
  });
});

/* ------------------------------------------------------------------ */
/* Stale clients                                                       */
/* ------------------------------------------------------------------ */

describe("stale client cannot overwrite newer state", () => {
  it("an older-version update does not move a newer element", () => {
    const alice = makeClient("alice", [el("a", 5, 111, 10)]);

    alice.receive(sceneUpdate("bob", [el("a", 1, 999, 777)]));

    expect(byId(alice.elements()).get("a")?.x).toBe(10);
    expect(byId(alice.elements()).get("a")?.version).toBeGreaterThanOrEqual(5);
  });

  it("a same-version update with a higher nonce (tie loser) does not overwrite", () => {
    const alice = makeClient("alice", [el("a", 5, 111, 10)]);

    alice.receive(sceneUpdate("bob", [el("a", 5, 999, 777)]));

    expect(byId(alice.elements()).get("a")?.x).toBe(10);
  });

  it("own echoed messages are ignored", () => {
    const alice = makeClient("alice", [el("a", 5, 111, 10)]);

    alice.receive(sceneUpdate("alice", [el("a", 9, 111, 777)]));

    expect(byId(alice.elements()).get("a")?.x).toBe(10);
  });
});

/* ------------------------------------------------------------------ */
/* Disconnect / reconnect resync                                       */
/* ------------------------------------------------------------------ */

describe("disconnect / reconnect", () => {
  it("first SCENE_INIT replaces local state (no bleed from a previous pad)", () => {
    const alice = makeClient("alice", [el("stale-from-other-pad", 9, 111, 1)]);

    alice.receive(
      wireMessage("scene_update", "alice", { update_subtype: "SCENE_INIT", elements: [el("a", 2, 222, 3)] }, "conn-1"),
    );

    expect(alice.elements().map((e) => e.id)).toEqual(["a"]);
  });

  it("offline edits survive reconnect: SCENE_INIT reconciles, adopts remote edits, and re-broadcasts", () => {
    vi.useFakeTimers();
    const alice = makeClient("alice", [el("a", 1, 111, 0), el("b", 1, 111, 0)]);
    alice.receive(
      wireMessage(
        "scene_update",
        "alice",
        { update_subtype: "SCENE_INIT", elements: [el("a", 1, 111, 0), el("b", 1, 111, 0)] },
        "conn-1",
      ),
    );

    // Connection drops abnormally; Alice keeps editing offline (a: v1->v2,
    // plus a brand-new element c) while Bob edits b on the server (v1->v2).
    act(() => alice.socket().serverClose(1006));
    alice.setElements([el("a", 2, 111, 50), el("b", 1, 111, 0), el("c", 1, 111, 7)]);

    // Portal reconnects after the 1s backoff (fake timers, no sleep).
    act(() => vi.advanceTimersByTime(1000));
    const reconnected = alice.socket();
    expect(reconnected.readyState).toBe(FakeWebSocket.CONNECTING);
    act(() => reconnected.open());

    // Server sends its authoritative snapshot on the new connection.
    alice.receive(
      wireMessage(
        "scene_update",
        "alice",
        { update_subtype: "SCENE_INIT", elements: [el("a", 1, 111, 0), el("b", 2, 222, 60)] },
        "conn-2",
      ),
    );

    const merged = byId(alice.elements());
    expect(merged.get("a")?.x).toBe(50); // offline edit kept
    expect(merged.get("b")?.x).toBe(60); // remote edit adopted
    expect(merged.get("c")?.x).toBe(7); // offline creation kept
    const ids = alice.elements().map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length); // nothing duplicated

    // The offline work is pushed back so the server and peers converge too.
    const broadcasts = reconnected
      .sentMessages()
      .filter((m: { type: string }) => m.type === "scene_update");
    expect(broadcasts.length).toBeGreaterThanOrEqual(1);
    const pushed = byId(broadcasts[broadcasts.length - 1].data.elements as El[]);
    expect(pushed.get("a")?.x).toBe(50);
    expect(pushed.get("c")?.x).toBe(7);
  });
});

/* ------------------------------------------------------------------ */
/* Portal transport: reconnect policy + broadcast dedup                */
/* ------------------------------------------------------------------ */

function makePortal() {
  const statuses: string[] = [];
  const messages: unknown[] = [];
  const portal = new Portal(
    { handlePortalMessage: () => {} } as never,
    "pad-1",
    { id: "alice", username: "alice" },
    true,
    false,
    (status) => statuses.push(status),
    (message) => messages.push(message),
  );
  portal.initiate();
  const socket = () => FakeWebSocket.instances[FakeWebSocket.instances.length - 1] as FakeWebSocket;
  return { portal, statuses, messages, socket };
}

describe("Portal reconnect policy", () => {
  it("reconnects after an abnormal close with 1s backoff and resets the counter on open", () => {
    vi.useFakeTimers();
    const { statuses, socket } = makePortal();
    socket().open();

    socket().serverClose(1006);
    expect(statuses).toContain("Reconnecting");
    act(() => vi.advanceTimersByTime(999));
    expect(FakeWebSocket.instances).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(FakeWebSocket.instances).toHaveLength(2);
    socket().open();
    expect(statuses[statuses.length - 1]).toBe("Open");

    // Counter was reset: the next drop waits 1s again, not 2s.
    socket().serverClose(1006);
    act(() => vi.advanceTimersByTime(1000));
    expect(FakeWebSocket.instances).toHaveLength(3);
  });

  it("backs off exponentially and gives up after 5 attempts (Failed, no further sockets)", () => {
    vi.useFakeTimers();
    const { portal, statuses, socket } = makePortal();
    socket().open();

    for (const delay of [1000, 2000, 4000, 8000, 16000]) {
      socket().serverClose(1006);
      const before = FakeWebSocket.instances.length;
      act(() => vi.advanceTimersByTime(delay - 1));
      expect(FakeWebSocket.instances).toHaveLength(before);
      act(() => vi.advanceTimersByTime(1));
      expect(FakeWebSocket.instances).toHaveLength(before + 1);
    }

    socket().serverClose(1006);
    expect(portal.getStatus()).toBe("Failed");
    expect(statuses[statuses.length - 1]).toBe("Failed");
    const total = FakeWebSocket.instances.length;
    act(() => vi.advanceTimersByTime(10 * 60 * 1000));
    expect(FakeWebSocket.instances).toHaveLength(total);
  });

  it("does not reconnect after a normal close or an explicit disconnect", () => {
    vi.useFakeTimers();
    const first = makePortal();
    first.socket().open();
    first.socket().serverClose(1000);
    act(() => vi.advanceTimersByTime(60 * 1000));
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(first.portal.getStatus()).toBe("Closed");

    const second = makePortal();
    second.socket().open();
    second.portal.disconnect();
    // Even if the dead socket later reports an abnormal close, the detached
    // handlers must not resurrect the connection.
    second.socket().serverClose(1006);
    act(() => vi.advanceTimersByTime(60 * 1000));
    expect(FakeWebSocket.instances).toHaveLength(2);
  });
});

describe("Portal broadcast dedup", () => {
  it("incremental broadcasts send only elements whose version advanced", () => {
    const { portal, socket } = makePortal();
    socket().open();

    portal.broadcastSceneUpdate("SCENE_UPDATE", [el("a", 2, 111), el("b", 1, 222)] as never, false);
    portal.broadcastSceneUpdate("SCENE_UPDATE", [el("a", 2, 111), el("b", 1, 222)] as never, false);
    portal.broadcastSceneUpdate("SCENE_UPDATE", [el("a", 3, 111), el("b", 1, 222)] as never, false);

    const sent = socket().sentMessages().filter((m: { type: string }) => m.type === "scene_update");
    expect(sent).toHaveLength(2);
    expect((sent[0].data.elements as El[]).map((e) => e.id)).toEqual(["a", "b"]);
    expect((sent[1].data.elements as El[]).map((e) => e.id)).toEqual(["a"]);
  });

  it("messages sent while disconnected are dropped, not queued for duplicate delivery", () => {
    const { portal, socket } = makePortal();
    // Socket still CONNECTING: nothing may be queued behind the scenes.
    portal.broadcastSceneUpdate("SCENE_UPDATE", [el("a", 2, 111)] as never, true);
    socket().open();
    expect(socket().sent).toHaveLength(0);
  });

  it("malformed incoming messages are ignored; valid ones are delivered once", () => {
    const { messages, socket } = makePortal();
    socket().open();

    socket().receive({ type: "scene_update", pad_id: "pad-1", timestamp: "not-a-date", data: {} });
    socket().onmessage?.({ data: "{not json" });
    socket().receive(sceneUpdate("bob", [el("a", 2, 222)]));

    expect(messages).toHaveLength(1);
  });
});
