import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Check, ChevronDown, Plus } from "lucide-react";
import { apiRequest } from "../api/client";
import "./WorkspaceSwitcher.scss";

/**
 * Multi-workspace switcher (issue #62, lot 1). Matte tool-density row
 * under the sidebar header: current workspace, role, and a small menu
 * to switch or create one. Cmd/Ctrl+Shift+W (registry handler in App)
 * toggles the menu through a window event so the sidebar owns no
 * extra state. Switching persists server-side (active_workspace_id)
 * and broadcasts `alcove:workspace-changed`; scoping pad/search/RAG
 * reads by workspace is lot 2, so nothing else re-renders yet.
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
export const WORKSPACE_CHANGED_EVENT = "alcove:workspace-changed";

const WorkspaceSwitcher: React.FC<{ collapsed?: boolean }> = ({ collapsed = false }) => {
  const { t } = useTranslation();
  const [items, setItems] = useState<WorkspaceSummary[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const data = await apiRequest<WorkspaceList>("/api/workspaces");
      setItems(data.workspaces);
      setActiveId(data.active_workspace_id ?? data.workspaces[0]?.id ?? null);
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

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const active = items.find((w) => w.id === activeId) ?? items[0];
  if (error || !active) return null;

  const activate = async (ws: WorkspaceSummary) => {
    setOpen(false);
    if (ws.id === active.id) return;
    setActiveId(ws.id);
    try {
      await apiRequest(`/api/workspaces/${ws.id}/activate`, { method: "POST" });
      window.dispatchEvent(new CustomEvent(WORKSPACE_CHANGED_EVENT, { detail: { id: ws.id } }));
    } catch {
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
      setItems((prev) => [...prev, ws]);
      setActiveId(ws.id);
      setNewName("");
      setOpen(false);
      window.dispatchEvent(new CustomEvent(WORKSPACE_CHANGED_EVENT, { detail: { id: ws.id } }));
    } catch {
      void load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`ws-switcher${collapsed ? " ws-switcher--rail" : ""}`} ref={rootRef}>
      <button
        type="button"
        className="ws-switcher__button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("workspaces.switcherLabel", { name: active.name })}
        title={collapsed ? active.name : undefined}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="ws-switcher__mark" aria-hidden="true">
          {active.name.trim().charAt(0).toUpperCase() || "A"}
        </span>
        {!collapsed && (
          <>
            <span className="ws-switcher__name">{active.name}</span>
            <span className="ws-switcher__role">{t(`workspaces.role.${active.role}`)}</span>
            <ChevronDown size={14} aria-hidden="true" />
          </>
        )}
      </button>
      {open && (
        <div className="ws-switcher__menu" role="menu" aria-label={t("workspaces.title")}>
          <div className="ws-switcher__menu-title">{t("workspaces.title")}</div>
          {items.map((ws) => (
            <button
              key={ws.id}
              type="button"
              role="menuitemradio"
              aria-checked={ws.id === active.id}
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
              {ws.id === active.id && <Check size={14} aria-hidden="true" />}
            </button>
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
        </div>
      )}
    </div>
  );
};

export default WorkspaceSwitcher;
