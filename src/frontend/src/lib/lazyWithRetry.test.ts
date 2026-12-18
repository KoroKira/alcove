import { describe, expect, it, vi } from 'vitest';
import { importWithRetry } from './lazyWithRetry';

const GraphView = () => null;
const noSleep = async () => undefined;

function dispatchPreloadError(message: string) {
  const event = new Event('vite:preloadError', { cancelable: true }) as Event & {
    payload?: unknown;
  };
  event.payload = new Error(message);
  window.dispatchEvent(event);
}

describe('importWithRetry', () => {
  it('returns the module on first success without recovering', async () => {
    const recover = vi.fn(() => true);
    const mod = await importWithRetry(async () => ({ default: GraphView }), 'GraphView', {
      sleep: noSleep,
      recover,
    });
    expect(mod.default).toBe(GraphView);
    expect(recover).not.toHaveBeenCalled();
  });

  it('absorbs a transient failure: succeeds on retry, no reload', async () => {
    let calls = 0;
    const recover = vi.fn(() => true);
    const mod = await importWithRetry(
      async () => {
        calls += 1;
        if (calls === 1) {
          throw new Error('Unable to preload CSS for /assets/GraphView-CCYVqHob.css');
        }
        return { default: GraphView };
      },
      'GraphView',
      { sleep: noSleep, recover },
    );
    expect(mod.default).toBe(GraphView);
    expect(calls).toBe(2);
    expect(recover).not.toHaveBeenCalled();
  });

  it('treats a preloadError swallowed by preventDefault as a failed attempt', async () => {
    // Vite resolves the import when the handler preventDefaults, even
    // though the CSS never loaded: that must retry, not render.
    let calls = 0;
    const mod = await importWithRetry(
      async () => {
        calls += 1;
        if (calls === 1) {
          dispatchPreloadError('Unable to preload CSS for /assets/GraphView-CCYVqHob.css');
        }
        return { default: GraphView };
      },
      'GraphView',
      { sleep: noSleep, recover: () => true },
    );
    expect(mod.default).toBe(GraphView);
    expect(calls).toBe(2);
  });

  it('treats an import resolving to undefined as a failure to retry', async () => {
    let calls = 0;
    const mod = await importWithRetry(
      async () => {
        calls += 1;
        if (calls === 1) return undefined as never;
        return { default: GraphView };
      },
      'GraphView',
      { sleep: noSleep, recover: () => true },
    );
    expect(mod.default).toBe(GraphView);
    expect(calls).toBe(2);
  });

  it('escalates to guarded reload after all retries, keeping Suspense pending', async () => {
    const recover = vi.fn(() => true);
    let settled = false;
    const promise = importWithRetry(
      async () => {
        throw new Error('Unable to preload CSS for /assets/GraphView-CCYVqHob.css');
      },
      'GraphView',
      { sleep: noSleep, recover },
    ).then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(recover).toHaveBeenCalledTimes(1);
    expect(settled).toBe(false);
    void promise;
  });

  it('rethrows when the recovery claim is refused (error boundary shows)', async () => {
    let calls = 0;
    await expect(
      importWithRetry(
        async () => {
          calls += 1;
          throw new Error('Failed to fetch dynamically imported module: GraphView');
        },
        'GraphView',
        { sleep: noSleep, recover: () => false },
      ),
    ).rejects.toThrow('Failed to fetch dynamically imported module');
    expect(calls).toBe(3);
  });

  it('does not reload for non-chunk errors', async () => {
    const recover = vi.fn(() => true);
    await expect(
      importWithRetry(
        async () => {
          throw new Error('syntax exploded');
        },
        'GraphView',
        { sleep: noSleep, recover },
      ),
    ).rejects.toThrow('syntax exploded');
    expect(recover).not.toHaveBeenCalled();
  });
});
