export interface DebouncedFunction<T extends unknown[]> {
  (...args: T): void;
  /**
   * Immediately executes the debounced function with the last provided arguments
   * and cancels any scheduled executions.
   */
  flush: () => void;
  /**
   * Cancels any scheduled executions without executing the function.
   */
  cancel: () => void;
}

export const debounce = <T extends unknown[]>(
  fn: (...args: T) => void,
  delayMs: number,
): DebouncedFunction<T> => {
  let timeoutId = 0;
  let pendingArgs: T | null = null;
  
  const debouncedFn = (...args: T): void => {
    pendingArgs = args;
    clearTimeout(timeoutId);
    timeoutId = window.setTimeout(() => {
      pendingArgs = null;
      fn(...args);
    }, delayMs);
  };

  debouncedFn.flush = (): void => {
    clearTimeout(timeoutId);
    if (pendingArgs) {
      const currentArgs = pendingArgs;
      pendingArgs = null;
      fn(...currentArgs);
    }
  };

  debouncedFn.cancel = (): void => {
    pendingArgs = null;
    clearTimeout(timeoutId);
  };

  return debouncedFn;
};
