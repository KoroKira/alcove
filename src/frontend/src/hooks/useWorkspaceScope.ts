import { useEffect, useState } from 'react';
import {
  WORKSPACE_CHANGED_EVENT,
  WORKSPACE_SCOPE_KEY,
  getWorkspaceScope,
} from '../lib/workspaceScope';

/**
 * Reactive workspace filter scope (#62): null = "Tous" (unscoped,
 * legacy behaviour), otherwise the selected workspace id. Follows
 * the switcher broadcast and cross-tab storage changes.
 */
export function useWorkspaceScope(): string | null {
  const [scope, setScope] = useState<string | null>(() => getWorkspaceScope());

  useEffect(() => {
    const onChanged = (e: Event) => {
      const detail = (e as CustomEvent<{ id?: string | null }>).detail;
      setScope(detail?.id ?? getWorkspaceScope());
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === WORKSPACE_SCOPE_KEY) setScope(getWorkspaceScope());
    };
    window.addEventListener(WORKSPACE_CHANGED_EVENT, onChanged);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(WORKSPACE_CHANGED_EVENT, onChanged);
      window.removeEventListener('storage', onStorage);
    };
  }, []);

  return scope;
}
