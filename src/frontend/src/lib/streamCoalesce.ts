/**
 * Coalesce streamed assistant chunks before they reach React state
 * (fluidity lot 2026-12-20).
 *
 * A local model can emit a chunk every few milliseconds; each one
 * used to setState and re-render the whole conversation, re-running
 * marked + DOMPurify over the growing answer and every earlier
 * message. Buffering for one short window caps state updates at
 * ~20/s — still visibly streaming — while the final flushNow()
 * guarantees no tail text is lost when the stream settles, errors
 * or is aborted.
 */
export interface ChunkCoalescer {
  push: (chunk: string) => void;
  flushNow: () => void;
}

export function createChunkCoalescer(
  flush: (text: string) => void,
  delayMs = 50,
): ChunkCoalescer {
  let buffer = '';
  let timer: ReturnType<typeof setTimeout> | null = null;

  const flushNow = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    if (buffer) {
      const text = buffer;
      buffer = '';
      flush(text);
    }
  };

  return {
    push(chunk: string) {
      buffer += chunk;
      if (timer === null) timer = setTimeout(flushNow, delayMs);
    },
    flushNow,
  };
}
