import type { Tab } from '../hooks/usePadTabs';

type FolderTab = Pick<Tab, 'folder' | 'ownerId'>;

// Index once per input change, even when the sidebar shows thousands of headers.
export function buildOwnFolders(
  folders: readonly string[],
  tabs: readonly FolderTab[],
  pageItems: readonly FolderTab[] | null | undefined,
  currentUserId: string | undefined,
): Set<string> {
  const own = new Set(folders);
  if (!currentUserId) return own;

  for (const source of [tabs, pageItems ?? []]) {
    for (const tab of source) {
      if (tab.ownerId === currentUserId && typeof tab.folder === 'string') {
        own.add(tab.folder);
      }
    }
  }
  return own;
}
