import React, { useRef, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import i18n from '../i18n';
import { BannerMenu } from './BannerMenu';
import type { Banner } from '../lib/padBanner';
import { useWorkspaceScope } from '../hooks/useWorkspaceScope';
import { withWorkspaceScope } from '../lib/workspaceScope';
import clsx from 'clsx';

import './TabContextMenu.scss';
import { apiFetch } from '../api/client';
import { usePadShareRight } from '../hooks/usePadShareRight';
import { useMenuKeyboard } from '../hooks/useMenuKeyboard';
import { useConfirm, useToast } from './primitives';
import ShareDialog from './ShareDialog';
import type { ConfirmOptions } from './primitives';
import type { AppState } from '@atyrode/excalidraw/types';

const CONTEXT_MENU_SEPARATOR = "separator";

type ContextMenuItem = typeof CONTEXT_MENU_SEPARATOR | Action;
type ContextMenuItems = (ContextMenuItem | false | null | undefined)[];

interface Action {
  name: string;
  label: string | (() => string);
  predicate?: () => boolean;
  checked?: (appState: Partial<AppState>) => boolean;
  dangerous?: boolean;
  /** Shown but never actionable (#453: share right unknown). */
  disabled?: boolean;
  /** Secondary line under the label, part of the accessible name. */
  hint?: string;
}

interface ContextMenuProps {
  actionManager: ActionManager;
  items: ContextMenuItems;
  top: number;
  left: number;
  onClose: (callback?: () => void) => void;
  // Action names in here open an inline edit view (rename/tags) instead of
  // running through actionManager.executeAction — see the "Édition en
  // ligne" block below. Keeps this list generic (canvas context menus reuse
  // it too) while letting TabContextMenu intercept just these two.
  interceptActions?: Record<string, () => void>;
}

interface ActionManager {
  executeAction: (action: Action, source: string) => void;
  app: {
    props: Record<string, unknown>;
  };
}

interface TabContextMenuProps {
  bannerEditing?: boolean;
  x: number;
  y: number;
  padId: string;
  padName: string;
  onRename: (padId: string, newName: string) => void;
  onDelete: (padId: string) => void;
  onUpdateSharingPolicy: (padId: string, policy: string) => void;
  onUpdateTheme: (padId: string) => void;
  onUpdateTags?: (padId: string, tags: string[]) => void;
  onMoveToFolder?: (padId: string) => void;
  currentFolder?: string;
  onClose: () => void;
  currentUserId?: string;
  tabOwnerId?: string;
  sharingPolicy?: string;
  currentTheme?: string;
  currentTags?: string[];
  onLeaveSharedPad: (padId: string) => void;
  onToggleReadLater?: (padId: string, newTags: string[]) => void;
  // Share-management right (#63): owner or admin. When omitted, the
  // menu resolves it through my-role for non-owners; tests and callers
  // that already know the role can pass it directly.
  canShare?: boolean;
  /** Creation escape hatch: blank drawing page, no template. */
  onNewDrawing?: () => void;
  /** #346: same gesture filed in this pad's folder (own pads only;
      the caller resolves folder + home workspace). When present
      they replace the root-level drawing entry: "ici" is explicit. */
  onNewDrawingInFolder?: () => void;
  onNewDocumentInFolder?: () => void;
  onDuplicate?: (padId: string, displayName: string) => void;
}

// Popover component
const Popover: React.FC<{
  onCloseRequest: () => void;
  top: number;
  left: number;
  fitInViewport?: boolean;
  offsetLeft?: number;
  offsetTop?: number;
  viewportWidth?: number;
  viewportHeight?: number;
  children: React.ReactNode;
}> = ({
  onCloseRequest,
  top,
  left,
  children,
  fitInViewport = false,
  offsetLeft = 0,
  offsetTop = 0,
  viewportWidth = window.innerWidth,
  viewportHeight = window.innerHeight
}) => {
    const popoverRef = useRef<HTMLDivElement>(null);

    // Handle clicks outside the popover to close it
    useEffect(() => {
      const handleClickOutside = (event: MouseEvent) => {
        if (popoverRef.current && !popoverRef.current.contains(event.target as Node)) {
          onCloseRequest();
        }
      };

      document.addEventListener('mousedown', handleClickOutside);
      return () => {
        document.removeEventListener('mousedown', handleClickOutside);
      };
    }, [onCloseRequest]);

    // Adjust position if needed to fit in viewport
    useEffect(() => {
      if (fitInViewport && popoverRef.current) {
        const rect = popoverRef.current.getBoundingClientRect();
        const adjustedLeft = Math.min(left, viewportWidth - rect.width);
        const adjustedTop = Math.min(top, viewportHeight - rect.height);

        if (popoverRef.current) {
          popoverRef.current.style.left = `${adjustedLeft}px`;
          popoverRef.current.style.top = `${adjustedTop}px`;
        }
      }
    }, [fitInViewport, left, top, viewportWidth, viewportHeight]);

    return (
      <div
        ref={popoverRef}
        style={{
          position: 'fixed',
          top: `${top}px`,
          left: `${left}px`,
          zIndex: 1000,
        }}
      >
        {children}
      </div>
    );
  };

// ContextMenu component
const ContextMenu: React.FC<ContextMenuProps> = ({
  actionManager,
  items,
  top,
  left,
  onClose,
  interceptActions,
}) => {
  const menuRef = useRef<HTMLUListElement>(null);
  useMenuKeyboard(menuRef, true, onClose);

  // Filter items based on predicate
  const filteredItems = items.reduce((acc: ContextMenuItem[], item) => {
    if (
      item &&
      (item === CONTEXT_MENU_SEPARATOR ||
        !item.predicate ||
        item.predicate())
    ) {
      acc.push(item);
    }
    return acc;
  }, []);

  return (
    <Popover
      onCloseRequest={() => {
        onClose();
      }}
      top={top}
      left={left}
      fitInViewport={true}
      viewportWidth={window.innerWidth}
      viewportHeight={window.innerHeight}
    >
      <ul
        ref={menuRef}
        className="context-menu"
        role="menu"
        onContextMenu={(event) => event.preventDefault()}
      >
        {filteredItems.map((item, idx) => {
          if (item === CONTEXT_MENU_SEPARATOR) {
            if (
              !filteredItems[idx - 1] ||
              filteredItems[idx - 1] === CONTEXT_MENU_SEPARATOR
            ) {
              return null;
            }
            return <hr key={idx} className="context-menu-item-separator" />;
          }

          const actionName = item.name;
          let label = "";
          if (item.label) {
            if (typeof item.label === "function") {
              label = item.label();
            } else {
              label = item.label;
            }
          }

          return (
            <li
              key={idx}
              data-testid={actionName}
              onClick={() => {
                if (item.disabled) return;
                const intercept = interceptActions?.[actionName];
                if (intercept) { intercept(); return; }

                // Store the callback to execute after closing
                const callback = () => {
                  actionManager.executeAction(item, "contextMenu");
                };

                // Close the menu and execute the callback
                onClose(callback);
              }}
            >
              <button
                type="button"
                role="menuitem"
                style={actionName === 'banner' ? { minHeight: 44 } : undefined}
                disabled={item.disabled}
                aria-disabled={item.disabled || undefined}
                className={clsx("context-menu-item", {
                  dangerous: item.dangerous || actionName === "deleteSelectedElements",
                  checkmark: item.checked && item.checked({}),
                  "context-menu-item--disabled": item.disabled,
                })}
              >
                <div className="context-menu-item__label">
                  {label}
                  {item.hint && <span className="context-menu-item__hint">{item.hint}</span>}
                </div>
                <kbd className="context-menu-item__shortcut"></kbd>
              </button>
            </li>
          );
        })}
      </ul>
    </Popover>
  );
};

// Simple ActionManager implementation for the tab context menu
class TabActionManager implements ActionManager {
  padId: string;
  padName: string;
  onRename: (padId: string, newName: string) => void;
  onDelete: (padId: string) => void;
  onUpdateSharingPolicy: (padId: string, policy: string) => void;
  onUpdateTheme: (padId: string) => void;
  onUpdateTags?: (padId: string, tags: string[]) => void;
  onToggleReadLater?: (padId: string, newTags: string[]) => void;
  onMoveToFolder?: (padId: string) => void;
  currentTags?: string[];
  app: { props: Record<string, unknown> };
  sharingPolicy?: string;
  onLeaveSharedPad: (padId: string) => void;
  // Injected by the TabContextMenu component (hooks live there): the
  // root ConfirmProvider/ToastProvider outlive this menu, which
  // unmounts as soon as an action fires.
  requestConfirm?: (options: ConfirmOptions) => Promise<boolean>;
  notify?: (message: string, tone: 'warning' | 'error') => void;

  constructor(
    padId: string,
    padName: string,
    onRename: (padId: string, newName: string) => void,
    onDelete: (padId: string) => void,
    onUpdateSharingPolicy: (padId: string, policy: string) => void,
    onLeaveSharedPad: (padId: string) => void,
    onUpdateTheme: (padId: string) => void,
    sharingPolicy?: string,
    onUpdateTags?: (padId: string, tags: string[]) => void,
    currentTags?: string[],
    onToggleReadLater?: (padId: string, newTags: string[]) => void,
  ) {
    this.padId = padId;
    this.padName = padName;
    this.onRename = onRename;
    this.onDelete = onDelete;
    this.onUpdateSharingPolicy = onUpdateSharingPolicy;
    this.onUpdateTheme = onUpdateTheme;
    this.onLeaveSharedPad = onLeaveSharedPad;
    if (sharingPolicy !== undefined) this.sharingPolicy = sharingPolicy;
    if (onUpdateTags !== undefined) this.onUpdateTags = onUpdateTags;
    if (currentTags !== undefined) this.currentTags = currentTags;
    if (onToggleReadLater !== undefined) this.onToggleReadLater = onToggleReadLater;
    this.app = { props: {} };
  }

  executeAction(action: Action, source: string) {
    // 'rename' and 'editTags' are intercepted before reaching here — see
    // TabContextMenu's `interceptActions` (inline edit view instead of
    // window.prompt, which blocks the page's JS thread).
    if (action.name === 'aiRename') {
      this.aiRename();
    } else if (action.name === 'deleteOwnedPad') {
      void this.requestConfirm?.({
        title: i18n.t('contextMenu.delete'),
        message: i18n.t('contextMenu.deleteConfirm', { name: this.padName }),
        confirmLabel: i18n.t('contextMenu.delete'),
        danger: true,
      }).then(confirmed => {
        if (confirmed) {
          this.onDelete(this.padId);
        }
      });
    } else if (action.name === 'leaveSharedPad') {
      void this.requestConfirm?.({
        title: i18n.t('contextMenu.leave'),
        message: i18n.t('contextMenu.leaveConfirm', { name: this.padName }),
        confirmLabel: i18n.t('contextMenu.leave'),
        danger: true,
      }).then(confirmed => {
        if (confirmed) this.onLeaveSharedPad(this.padId);
      });
    } else if (action.name === 'toggleSharingPolicy') {
      const newPolicy = this.sharingPolicy === 'public' ? 'private' : 'public';
      this.onUpdateSharingPolicy(this.padId, newPolicy);
    } else if (action.name === 'toggleTheme') {
      this.onUpdateTheme(this.padId);
    } else if (action.name === 'moveToFolder') {
      this.onMoveToFolder?.(this.padId);
    } else if (action.name === 'copyUrl') {
      const url = `${window.location.origin}/pad/${this.padId}`;
      navigator.clipboard.writeText(url).catch(err => {
        console.error('[alcove] Failed to copy URL:', err);
      });
    } else if (action.name === 'toggleReadLater') {
      const tags = [...(this.currentTags || [])];
      const idx = tags.indexOf('read-later');
      if (idx >= 0) tags.splice(idx, 1);
      else tags.push('read-later');
      this.onToggleReadLater?.(this.padId, tags);
    }
  }

  /** Fetch the pad's text and ask Ollama for a title, then rename. */
  private async aiRename() {
    try {
      const resp = await apiFetch(`/api/pad/${this.padId}`);
      if (!resp.ok) throw new Error(`fetch pad ${resp.status}`);
      const pad = await resp.json();
      const data = pad.data ?? {};
      const content: string = typeof data.content === 'string'
        ? data.content
        : (data.elements ?? [])
            .map((el: { text?: unknown }) => (typeof el.text === 'string' ? el.text : ''))
            .filter(Boolean)
            .join('\n');
      if (!content.trim()) {
        this.notify?.(i18n.t('contextMenu.aiRenameEmpty'), 'warning');
        return;
      }
      const model = localStorage.getItem('pad-ws-ai-model') || 'llama3.2';
      const lang = i18n.language.startsWith('fr') ? 'fr' : 'en';
      const { suggestTitle } = await import('../lib/aiPrompts');
      const title = await suggestTitle(model, content, lang);
      if (title) this.onRename(this.padId, title);
      else this.notify?.(i18n.t('contextMenu.aiRenameFailed'), 'error');
    } catch (e) {
      this.notify?.(i18n.t('contextMenu.aiRenameFailed'), 'error');
    }
  }
}

// Main TabContextMenu component
const TabContextMenu: React.FC<TabContextMenuProps> = ({
  bannerEditing = false,
  x,
  y,
  padId,
  padName,
  onRename,
  onDelete,
  onUpdateSharingPolicy,
  onUpdateTheme,
  onUpdateTags,
  onMoveToFolder,
  currentFolder,
  onClose,
  currentUserId,
  tabOwnerId,
  sharingPolicy,
  currentTheme,
  currentTags,
  onLeaveSharedPad,
  onToggleReadLater,
  canShare: canShareProp,
  onNewDrawing,
  onNewDrawingInFolder,
  onNewDocumentInFolder,
  onDuplicate,
}) => {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const { toast } = useToast();
  const isOwner = currentUserId && tabOwnerId && currentUserId === tabOwnerId;
  const isPadPublic = sharingPolicy === 'public';
  const isReadLater = (currentTags || []).includes('read-later');

  // Inline rename/tags editing — replaces window.prompt(), which blocked
  // the page's JS thread (broke browser-automation testing, and looked
  // jarring against the dark theme anyway).
  const [editMode, setEditMode] = useState<'rename' | 'tags' | null>(null);
  const scope = useWorkspaceScope();
  const [editable, setEditable] = useState<{ id: string; banner: Banner }>();
  const [bannerOpen, setBannerOpen] = useState(false);
  useEffect(() => {
    setEditable(undefined);
    setBannerOpen(false);
    if (!bannerEditing) return;
    const controller = new AbortController();
    const url = withWorkspaceScope(`/api/pad/previews?ids=${encodeURIComponent(padId)}`, scope);
    void apiFetch(url, { signal: controller.signal }).then(async response => {
      if (!response.ok) return;
      const banner = (await response.json()).banners?.[padId];
      if (!controller.signal.aborted && banner?.can_edit) setEditable({ id: padId, banner });
    }).catch(() => { /* Unknown rights, keep the entry hidden. */ });
    return () => controller.abort();
  }, [bannerEditing, padId, scope]);
  const banner = bannerEditing && editable?.id === padId ? editable.banner : undefined;
  const [shareTarget, setShareTarget] = useState<{ padId: string; userId: string | undefined } | null>(null);
  // Admins (non-owners) manage sharing too (#63). Owners know it
  // synchronously; everyone else resolves through my-role, failing
  // closed: no entry while loading or for a confirmed non-admin role,
  // and (#453) a disabled entry with an "unavailable" mention when
  // my-role fails, so the missing Share is explained, never clickable.
  const shareRight = usePadShareRight({
    padId,
    currentUserId,
    ownerId: tabOwnerId,
    known: canShareProp,
  });
  const canShare = shareRight === 'allowed';
  const [editValue, setEditValue] = useState('');
  const editInputRef = useRef<HTMLInputElement>(null);
  // Element focused when the menu opened (sidebar row / kebab): the
  // inline rename/tags edit returns focus there on Escape instead of
  // dropping it on <body>.
  const openerRef = useRef<Element | null>(document.activeElement);

  useEffect(() => {
    if (editMode) editInputRef.current?.focus();
  }, [editMode]);

  const submitEdit = () => {
    if (editMode === 'rename') {
      const trimmed = editValue.trim();
      if (trimmed) onRename(padId, trimmed);
    } else if (editMode === 'tags') {
      const tags = editValue.split(',').map(t => t.trim()).filter(Boolean);
      onUpdateTags?.(padId, tags);
    }
    onClose();
  };

  const actionManager = new TabActionManager(padId, padName, onRename, onDelete, onUpdateSharingPolicy, onLeaveSharedPad, onUpdateTheme, sharingPolicy, onUpdateTags, currentTags, onToggleReadLater);
  if (onMoveToFolder !== undefined) actionManager.onMoveToFolder = onMoveToFolder;
  actionManager.requestConfirm = confirm;
  actionManager.notify = (message, tone) => toast({ message, tone });

  // Define menu items
  const menuItemsResult: ContextMenuItems = [];

  if (onNewDrawingInFolder && currentFolder) {
    menuItemsResult.push({
      name: 'newDrawingInFolder',
      label: t('contextMenu.newDrawingInFolder', { folder: currentFolder }),
    });
    if (onNewDocumentInFolder) {
      menuItemsResult.push({
        name: 'newDocumentInFolder',
        label: t('contextMenu.newDocumentInFolder', { folder: currentFolder }),
      });
    }
    menuItemsResult.push(CONTEXT_MENU_SEPARATOR);
  } else if (onNewDrawing) {
    menuItemsResult.push({ name: 'newDrawing', label: t('create.blankDrawing') });
    menuItemsResult.push(CONTEXT_MENU_SEPARATOR);
  }

  if (isOwner) {
    menuItemsResult.push({
      name: 'rename',
      label: t('contextMenu.rename'),
    });
    menuItemsResult.push({
      name: 'aiRename',
      label: t('contextMenu.aiRename'),
    });
  }

  if (onDuplicate) {
    menuItemsResult.push({
      name: 'duplicatePad',
      label: t('contextMenu.duplicate'),
    });
  }

  menuItemsResult.push({
    name: 'copyUrl',
    label: t('contextMenu.copyUrl'),
  });

  if (onToggleReadLater) {
    menuItemsResult.push({
      name: 'toggleReadLater',
      label: isReadLater ? t('contextMenu.removeFromReading') : t('contextMenu.addToReading'),
    });
  }
  
  if (canShare) {
    // Add separator if rename was added, before toggle policy
    const renameItemIndex = menuItemsResult.findIndex(item => item && typeof item !== 'string' && item.name === 'rename');
    const copyUrlItemIndex = menuItemsResult.findIndex(item => item && typeof item !== 'string' && item.name === 'copyUrl');

    if (renameItemIndex !== -1 && copyUrlItemIndex !== -1 && copyUrlItemIndex > renameItemIndex) {
       menuItemsResult.splice(copyUrlItemIndex, 0, CONTEXT_MENU_SEPARATOR);
    } else if (renameItemIndex !== -1 && copyUrlItemIndex === -1) {
      // If copyUrl is not there for some reason, but rename is, add separator after rename
      menuItemsResult.push(CONTEXT_MENU_SEPARATOR);
    }

    menuItemsResult.push({
      name: 'sharePad',
      label: t('contextMenu.share'),
    });
    menuItemsResult.push({
      name: 'toggleSharingPolicy',
      label: isPadPublic ? t('contextMenu.setPrivate') : t('contextMenu.setPublic'),
    });
  } else if (shareRight === 'error') {
    // #453: right unknown (my-role failed). Loading keeps the entry
    // absent: a disabled flash would mislead the usual viewer case.
    menuItemsResult.push({
      name: 'sharePadUnavailable',
      label: t('contextMenu.share'),
      hint: t('contextMenu.shareUnavailable'),
      disabled: true,
    });
  }

  if (isOwner) {
    menuItemsResult.push({
      // Cycle: follow app theme (currentTheme undefined) → forced dark → forced light → follow app theme
      name: 'toggleTheme',
      label: currentTheme === undefined
        ? t('contextMenu.switchDark')
        : currentTheme === 'dark'
          ? t('contextMenu.switchLight')
          : t('contextMenu.switchAuto'),
    });
    menuItemsResult.push({
      name: 'editTags',
      label: (currentTags && currentTags.length > 0)
        ? t('contextMenu.hasTags', { tags: currentTags.map(tag => '#' + tag).join(' ') })
        : t('contextMenu.addTags'),
    });
    if (onMoveToFolder) {
      menuItemsResult.push({
        name: 'moveToFolder',
        label: currentFolder
          ? t('contextMenu.inFolder', { folder: currentFolder })
          : t('contextMenu.moveToFolder'),
      });
    }
  }

  if (banner?.can_edit) menuItemsResult.push({ name: 'banner', label: t('banner.edit') });

  // Separator before delete/leave
  if (menuItemsResult.length > 0 && menuItemsResult[menuItemsResult.length -1] !== CONTEXT_MENU_SEPARATOR) {
      menuItemsResult.push(CONTEXT_MENU_SEPARATOR);
  }

  menuItemsResult.push({
    name: !isOwner ? 'leaveSharedPad' : 'deleteOwnedPad', // Dynamically set action name
    label: !isOwner ? t('contextMenu.leave') : t('contextMenu.delete'),
    dangerous: true,
  });
  
  const menuItems = menuItemsResult.filter(Boolean) as ContextMenuItems;


  // Create a wrapper for onClose that handles the callback
  const handleClose = (callback?: () => void) => {
    onClose();
    if (callback) {
      callback();
    }
  };

  if (editMode) {
    return (
      <Popover onCloseRequest={onClose} top={y - 80} left={x} fitInViewport>
        <form
          className="tab-context-menu"
          onSubmit={e => { e.preventDefault(); submitEdit(); }}
        >
          <input
            ref={editInputRef}
            type="text"
            value={editValue}
            onChange={e => setEditValue(e.target.value)}
            placeholder={editMode === 'tags' ? t('contextMenu.tagsPrompt') : t('contextMenu.renamePrompt')}
            onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); if (openerRef.current instanceof HTMLElement && openerRef.current.isConnected) openerRef.current.focus(); onClose(); } }}
          />
          <button type="submit">{t('contextMenu.confirm')}</button>
        </form>
      </Popover>
    );
  }

  if (bannerOpen && banner?.can_edit) {
    return <BannerMenu id={padId} title={padName} banner={banner} x={x} y={y}
      onChange={next => setEditable({ id: padId, banner: next })}
      onClose={() => {
        if (openerRef.current instanceof HTMLElement) openerRef.current.focus();
        onClose();
      }} />;
  }

  // An open dialog must never follow the menu to another pad or account.
  if (canShare && shareTarget?.padId === padId && shareTarget.userId === currentUserId) {
    return (
      <ShareDialog
        open
        onClose={() => {
          // The context-menu item that opened the dialog is already
          // unmounted, so the Dialog primitive cannot restore focus
          // to it (#33): hand focus back to the pad row/tab that
          // opened the menu instead of dropping it on body.
          if (openerRef.current instanceof HTMLElement && openerRef.current.isConnected) {
            openerRef.current.focus();
          }
          onClose();
        }}
        target={{ kind: 'pad', padId, padName }}
      />
    );
  }

  return (
    <ContextMenu
      actionManager={actionManager}
      items={menuItems}
      top={y - 80} // Position above the cursor
      left={x}
      onClose={handleClose}
      interceptActions={{
        ...(onNewDrawing ? { newDrawing: () => { onClose(); onNewDrawing(); } } : {}),
        ...(onNewDrawingInFolder ? { newDrawingInFolder: () => { onClose(); onNewDrawingInFolder(); } } : {}),
        ...(onNewDocumentInFolder ? { newDocumentInFolder: () => { onClose(); onNewDocumentInFolder(); } } : {}),
        rename: () => { setEditValue(padName); setEditMode('rename'); },
        editTags: () => { setEditValue((currentTags || []).join(', ')); setEditMode('tags'); },
        banner: () => setBannerOpen(true),
        sharePad: () => { setShareTarget({ padId, userId: currentUserId }); },
        ...(onDuplicate ? { duplicatePad: () => { onClose(); onDuplicate(padId, t('contextMenu.copyName', { name: padName })); } } : {}),
      }}
    />
  );
};

export default TabContextMenu;
