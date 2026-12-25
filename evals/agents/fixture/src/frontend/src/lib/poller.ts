/** Appelle `fn` toutes les `intervalMs` ms jusqu'à l'appel du stop renvoyé. */
export function startPolling(fn: () => void, intervalMs: number): () => void {
  const id = setInterval(fn, intervalMs);
  return () => clearInterval(id);
}
