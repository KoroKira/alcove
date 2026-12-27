import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { Check, ChevronDown, Layers, Plus, Settings } from "lucide-react";
import WorkspaceSettingsDialog from "./WorkspaceSettingsDialog";
import { apiRequest } from "../api/client";
import { invalidateSharedGet, sharedGet } from "../lib/sharedRequest";
import {
  WORKSPACE_CHANGED_EVENT,
  getWorkspaceScope,
  setWorkspaceScope,
} from "../lib/workspaceScope";
import "./WorkspaceSwitcher.scss";

/**
 * Multi-workspace switcher (issue #62, lot 1). Matte tool-density row
 * under the sidebar header: current workspace, role, and a small menu
 * to switch or create one. Cmd/Ctrl+Shift+W (registry handler in App)
 * toggles the menu through a window event so the sidebar owns no
 * extra state. The selection is an optional filter (#62 UI lot):
 * "Tous" (the default) passes no workspace_id anywhere, so lists and
 * search keep the exact legacy behaviour; picking a workspace
 * persists locally (lib/workspaceScope), still activates server-side
 * (active_workspace_id), and broadcasts `alcove:workspace-changed`
 * so pad lists and search re-scope. Picking "Tous" only clears the
 * local filter, it never rewrites server state.
 *
 * The menu is portalled to <body> and fixed-positioned from the button
 * rect: the sidebar is `overflow: hidden` (58px rail when collapsed),
 * so an absolutely-positioned menu inside it is clipped away entirely
 * no matter its z-index — that shipped invisible in #178. Same escape
 * hatch as NotificationCenter / TabContextMenu (fixed + overlay z).
 */

export interface WorkspaceSummary {
  id: string;
  name: string;
  description: string | null;
  owner_id: string | null;
  is_default: boolean;
  role: "owner" | "admin" | "editor" | "viewer";
  member_count: number;
}

interface WorkspaceList {
  workspaces: WorkspaceSummary[];
  active_workspace_id: string | null;
}

export const WORKSPACE_SWITCHER_EVENT = "alcove:workspace-switcher";
export { WORKSPACE_CHANGED_EVENT };

const WorkspaceSwitcher: React.FC<{ collapsed?: boolean }> = ({ collapsed = false }) => {
  const { t } = useTranslation();
  const [items, setItems] = useState<WorkspaceSummary[]>([]);
  // Filter scope: null = Tous (unscoped). Deliberately NOT seeded from
  // the server active_workspace_id: rolling this out must not suddenly
  // hide pads (unassigned/shared) from users who never picked a filter.
  const [scopeId, setScopeId] = useState<string | null>(() => getWorkspaceScope());
  const [open, setOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [settingsFor, setSettingsFor] = useState<WorkspaceSummary | null>(null);
  const [error, setError] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [menuPos, setMenuPos] = useState<{ top: number; left: number; width: number } | null>(null);
  // The gear that opens the settings dialog lives in the menu, which
  // unmounts in the same render: Dialog remembers <body> as opener and
  // its close (Escape, Fermer, leave) dropped focus there (#33). Hand
  // it to the switcher button instead, like the menu's own Escape.
  // Runs after Dialog's unmount cleanup (passive destroys go first).
  const settingsWasOpenRef = useRef(false);
  useEffect(() => {
    if (settingsFor) { settingsWasOpenRef.current = true; return; }
    if (!settingsWasOpenRef.current) return;
    settingsWasOpenRef.current = false;
    const active = document.activeElement;
    if (!active || active === document.body) buttonRef.current?.focus();
  }, [settingsFor]);

  const load = useCallback(async () => {
    try {
      const data = await sharedGet<WorkspaceList>("/api/workspaces");
      setItems(data.workspaces);
      // A persisted scope pointing at a deleted/revoked workspace
      // falls back to Tous instead of filtering everything out.
      const scope = getWorkspaceScope();
      if (scope && !data.workspaces.some((w) => w.id === scope)) {
        setWorkspaceScope(null);
        setScopeId(null);
      } else {
        setScopeId(scope);
      }
      setError(false);
    } catch {
      // Unauthenticated/demo or backend without #62 yet: stay invisible
      // rather than breaking the sidebar.
      setError(true);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    const toggle = () => setOpen((v) => !v);
    window.addEventListener(WORKSPACE_SWITCHER_EVENT, toggle);
    return () => window.removeEventListener(WORKSPACE_SWITCHER_EVENT, toggle);
  }, []);

  // Anchor the portalled menu to the button: to the right of the rail,
  // under the full-width row when expanded. Recomputed on resize/scroll
  // (capture, so inner scrollers count) and clamped inside the viewport.
  useLayoutEffect(() => {
    if (!open) { setMenuPos(null); return; }
    const place = () => {
      const btn = buttonRef.current;
      if (!btn) return;
      const rect = btn.getBoundingClientRect();
      const width = collapsed ? 248 : Math.max(rect.width, 220);
      const menuH = menuRef.current?.offsetHeight ?? 0;
      let left = collapsed ? rect.right + 10 : rect.left;
      let top = collapsed ? rect.top : rect.bottom + 2;
      left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
      if (menuH > 0) top = Math.max(8, Math.min(top, window.innerHeight - menuH - 8));
      setMenuPos((prev) =>
        prev && prev.top === top && prev.left === left && prev.width === width
          ? prev
          : { top, left, width });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, collapsed, items.length]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      const target = e.target as Node;
      // The menu lives in a portal outside rootRef: check both.
      if (rootRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      // Capture + stopPropagation : Échap ferme le menu seul, pas la
      // vue derrière (dashboard).
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setOpen(false); buttonRef.current?.focus(); }
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  const active = items.find((w) => w.id === scopeId) ?? null;
  if (error || items.length === 0) return null;
  const activeName = active ? active.name : t("workspaces.all");

  const selectAll = () => {
    setOpen(false);
    if (scopeId === null) return;
    setScopeId(null);
    setWorkspaceScope(null);
  };

  const activate = async (ws: WorkspaceSummary) => {
    setOpen(false);
    if (ws.id === scopeId) return;
    const previous = scopeId;
    setScopeId(ws.id);
    setWorkspaceScope(ws.id);
    try {
      await apiRequest(`/api/workspaces/${ws.id}/activate`, { method: "POST" });
      invalidateSharedGet("/api/workspaces");
    } catch {
      setScopeId(previous);
      setWorkspaceScope(previous);
      void load();
    }
  };

  const create = async () => {
    const name = newName.trim();
    if (!name || busy) return;
    setBusy(true);
    try {
      const ws = await apiRequest<WorkspaceSummary>("/api/workspaces", {
        method: "POST",
        body: { name },
      });
      invalidateSharedGet("/api/workspaces");
      setItems((prev) => [...prev, ws]);
      setScopeId(ws.id);
      setWorkspaceScope(ws.id);
      setNewName("");
      setOpen(false);
    } catch {
      void load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`ws-switcher${collapsed ? " ws-switcher--rail" : ""}`} ref={rootRef}>
      <button
        ref={buttonRef}
        type="button"
        className="ws-switcher__button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("workspaces.switcherLabel", { name: activeName })}
        title={collapsed ? activeName : undefined}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="ws-switcher__mark" aria-hidden="true">
          {active
            ? active.name.trim().charAt(0).toUpperCase() || "A"
            : <Layers size={13} />}
        </span>
        {!collapsed && (
          <>
            <span className="ws-switcher__name">{activeName}</span>
            {active && (
              <span className="ws-switcher__role">{t(`workspaces.role.${active.role}`)}</span>
            )}
            <ChevronDown size={14} aria-hidden="true" />
          </>
        )}
      </button>
      {open && createPortal(
        <div
          ref={menuRef}
          className="ws-switcher__menu"
          role="menu"
          aria-label={t("workspaces.title")}
          style={menuPos
            ? { top: menuPos.top, left: menuPos.left, width: menuPos.width }
            : { visibility: "hidden" as const }}
        >
          <div className="ws-switcher__menu-title">{t("workspaces.title")}</div>
          <button
            type="button"
            role="menuitemradio"
            aria-checked={scopeId === null}
            className="ws-switcher__item"
            onClick={selectAll}
          >
            <span className="ws-switcher__mark ws-switcher__mark--sm" aria-hidden="true">
              <Layers size={11} />
            </span>
            <span className="ws-switcher__item-name">{t("workspaces.all")}</span>
            {scopeId === null && <Check size={14} aria-hidden="true" />}
          </button>
          {items.map((ws) => (
            <div key={ws.id} className="ws-switcher__row">
              <button
                type="button"
                role="menuitemradio"
                aria-checked={ws.id === scopeId}
                className="ws-switcher__item"
                onClick={() => void activate(ws)}
              >
                <span className="ws-switcher__mark ws-switcher__mark--sm" aria-hidden="true">
                  {ws.name.trim().charAt(0).toUpperCase() || "A"}
                </span>
                <span className="ws-switcher__item-name">{ws.name}</span>
                <span
                  className="ws-switcher__item-meta"
                  title={t("workspaces.members", { count: ws.member_count })}
                >
                  {t(`workspaces.role.${ws.role}`)}
                  {" · "}
                  {ws.member_count}
                </span>
                {ws.id === scopeId && <Check size={14} aria-hidden="true" />}
              </button>
              <button
                type="button"
                className="ws-switcher__gear"
                aria-label={t("workspaces.settings.manageLabel", { name: ws.name })}
                title={t("workspaces.settings.manageLabel", { name: ws.name })}
                onClick={() => { setOpen(false); setSettingsFor(ws); }}
              >
                <Settings size={14} aria-hidden="true" />
                {/* Visible label: the members/access dialog is where a
                    workspace is shared, an unlabelled gear hid it. */}
                <span className="ws-switcher__gear-label" aria-hidden="true">
                  {t("workspaces.settings.shareShort")}
                </span>
              </button>
            </div>
          ))}
          <div className="ws-switcher__create">
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void create(); }}
              placeholder={t("workspaces.newPlaceholder")}
              aria-label={t("workspaces.newPlaceholder")}
              maxLength={80}
            />
            <button
              type="button"
              className="ws-switcher__create-btn"
              disabled={!newName.trim() || busy}
              onClick={() => void create()}
            >
              <Plus size={14} aria-hidden="true" />
              {t("workspaces.create")}
            </button>
          </div>
        </div>,
        document.body,
      )}
      {settingsFor && (
        <WorkspaceSettingsDialog
          workspace={settingsFor}
          onClose={() => setSettingsFor(null)}
          onChanged={(updated) => {
            setItems((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
            setSettingsFor((prev) => (prev && prev.id === updated.id ? updated : prev));
          }}
          onLeft={(workspaceId) => {
            setItems((prev) => prev.filter((w) => w.id !== workspaceId));
            if (scopeId === workspaceId) {
              setScopeId(null);
              setWorkspaceScope(null);
            }
          }}
        />
      )}
    </div>
  );
};

export default WorkspaceSwitcher;
