import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Trash2, UserPlus } from "lucide-react";
import { ApiError, apiRequest } from "../api/client";
import { Button, Dialog, IconButton, Input, Select, useConfirm, useToast } from "./primitives";
import WorkspaceAccessSection from "./WorkspaceAccessSection";
import type { WorkspaceSummary } from "./WorkspaceSwitcher";
import "./WorkspaceSettingsDialog.scss";

/**
 * Workspace settings (issue #62, members UI lot): rename + description,
 * member list, add by email, role changes, removal and leaving — the
 * screen the switcher was missing. The backend (workspaces_router)
 * already enforced every rule; this dialog only mirrors them so the
 * controls shown match what the API will accept:
 *  - rename/description and member management: admin or owner;
 *  - granting or touching the admin role: owner only;
 *  - the owner can neither be re-roled, removed, nor leave;
 *  - adding targets an existing account by email (invitation-only
 *    instance: no account is created here).
 * Non-members never reach this dialog (the switcher only lists the
 * caller's workspaces) and the API keeps answering them 404.
 */

export type WorkspaceRole = WorkspaceSummary["role"];
type GrantableRole = Exclude<WorkspaceRole, "owner">;

export interface WorkspaceMember {
  user_id: string;
  username: string | null;
  email: string | null;
  name: string | null;
  role: WorkspaceRole;
}

interface MembersResponse {
  members: WorkspaceMember[];
  current_user_id: string;
}

export interface WorkspaceSettingsDialogProps {
  workspace: WorkspaceSummary;
  onClose: () => void;
  /** Name/description/member-count changed: let the switcher resync. */
  onChanged: (workspace: WorkspaceSummary) => void;
  /** The caller left the workspace: drop it from the switcher. */
  onLeft: (workspaceId: string) => void;
}

const memberLabel = (member: WorkspaceMember): string =>
  member.name || member.username || member.email || member.user_id;

const WorkspaceSettingsDialog: React.FC<WorkspaceSettingsDialogProps> = ({
  workspace,
  onClose,
  onChanged,
  onLeft,
}) => {
  const { t } = useTranslation();
  const { toast } = useToast();
  const confirm = useConfirm();
  const [name, setName] = useState(workspace.name);
  const [description, setDescription] = useState(workspace.description ?? "");
  const [members, setMembers] = useState<WorkspaceMember[] | null>(null);
  const [currentUserId, setCurrentUserId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [busyMemberId, setBusyMemberId] = useState<string | null>(null);
  const [newEmail, setNewEmail] = useState("");
  const [newRole, setNewRole] = useState<GrantableRole>("viewer");
  const [adding, setAdding] = useState(false);
  // Row to focus once a removed member has left the list (#33): the
  // row that takes its place, or the previous one when the last row
  // goes, so focus is never dropped on body. The state update
  // unmounts the remove button, hence the pending ref + effect.
  const pendingFocusRef = useRef<number | null>(null);
  const membersListRef = useRef<HTMLUListElement>(null);
  const membersHeadingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    pendingFocusRef.current = null;
    const rows = membersListRef.current
      ?.querySelectorAll<HTMLElement>(".ws-settings__member");
    if (rows && rows.length > 0) {
      rows[Math.min(pending, rows.length - 1)]?.focus();
    } else {
      // No row left: keep focus in the members section.
      membersHeadingRef.current?.focus();
    }
  }, [members]);

  const myRole = workspace.role;
  const canManage = myRole === "owner" || myRole === "admin";
  const grantableRoles: GrantableRole[] =
    myRole === "owner" ? ["viewer", "editor", "admin"] : ["viewer", "editor"];
  const roleOptions = grantableRoles.map((role) => ({
    value: role,
    label: t(`workspaces.role.${role}`),
  }));

  const loadMembers = useCallback(async () => {
    try {
      const data = await apiRequest<MembersResponse>(
        `/api/workspaces/${workspace.id}/members`,
      );
      setMembers(data.members);
      setCurrentUserId(data.current_user_id);
      setLoadError(false);
    } catch {
      setLoadError(true);
    }
  }, [workspace.id]);

  useEffect(() => { void loadMembers(); }, [loadMembers]);

  const syncCount = useCallback((count: number) => {
    onChanged({ ...workspace, member_count: count });
  }, [onChanged, workspace]);

  const dirty =
    name.trim() !== workspace.name ||
    description.trim() !== (workspace.description ?? "");

  const save = async () => {
    const trimmed = name.trim();
    if (!trimmed || saving) return;
    setSaving(true);
    try {
      const updated = await apiRequest<WorkspaceSummary>(
        `/api/workspaces/${workspace.id}`,
        {
          method: "PATCH",
          body: { name: trimmed, description: description.trim() || null },
        },
      );
      onChanged(updated);
      toast({ message: t("workspaces.settings.saved"), tone: "success" });
    } catch {
      toast({ message: t("workspaces.settings.saveError"), tone: "error" });
    } finally {
      setSaving(false);
    }
  };

  const addMember = async () => {
    const email = newEmail.trim();
    if (!email || adding) return;
    setAdding(true);
    try {
      await apiRequest(`/api/workspaces/${workspace.id}/members`, {
        method: "POST",
        body: { email, role: newRole },
      });
      setNewEmail("");
      await loadMembers();
      if (members) syncCount(members.length + 1);
      toast({ message: t("workspaces.settings.added"), tone: "success" });
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 0;
      const key =
        status === 404
          ? "workspaces.settings.addNotFound"
          : status === 409
            ? "workspaces.settings.addAlready"
            : "workspaces.settings.addError";
      toast({ message: t(key), tone: "error" });
    } finally {
      setAdding(false);
    }
  };

  const changeRole = async (member: WorkspaceMember, role: GrantableRole) => {
    if (busyMemberId) return;
    setBusyMemberId(member.user_id);
    try {
      await apiRequest(
        `/api/workspaces/${workspace.id}/members/${member.user_id}`,
        { method: "PATCH", body: { role } },
      );
      setMembers((prev) =>
        prev?.map((m) => (m.user_id === member.user_id ? { ...m, role } : m)) ?? prev,
      );
      toast({ message: t("workspaces.settings.roleChanged"), tone: "success" });
    } catch {
      toast({ message: t("workspaces.settings.roleError"), tone: "error" });
      void loadMembers();
    } finally {
      setBusyMemberId(null);
    }
  };

  // Effect announced before confirmation (collaboration lot 2): the
  // backend preview counts exactly what the total revocation cuts.
  const revocationEffect = async (userId: string): Promise<string> => {
    try {
      const preview = await apiRequest<{
        pad_grants: number; folder_grants: number; share_links: number;
        credentials: number; descendant_mandates: number;
        pending_proposals: number; own_pads_kept: number;
      }>(`/api/workspaces/${workspace.id}/members/${userId}/revocation-preview`);
      return ` ${t("workspaces.settings.removeEffect", {
        padGrants: preview.pad_grants,
        folderGrants: preview.folder_grants,
        shareLinks: preview.share_links,
        credentials: preview.credentials,
        descendantMandates: preview.descendant_mandates,
        pendingProposals: preview.pending_proposals,
        ownPadsKept: preview.own_pads_kept,
      })}`;
    } catch {
      return "";
    }
  };

  const removeMember = async (member: WorkspaceMember) => {
    const label = memberLabel(member);
    const effect = await revocationEffect(member.user_id);
    const ok = await confirm({
      title: t("workspaces.settings.removeTitle"),
      message: t("workspaces.settings.removeMessage", { name: label }) + effect,
      confirmLabel: t("workspaces.settings.removeConfirm"),
      danger: true,
    });
    if (!ok || busyMemberId) return;
    setBusyMemberId(member.user_id);
    try {
      await apiRequest(
        `/api/workspaces/${workspace.id}/members/${member.user_id}`,
        { method: "DELETE" },
      );
      // The next row slides into the removed row's slot; the effect
      // clamps to the new last row when the removed one was last.
      pendingFocusRef.current = Math.max(
        0, members?.findIndex((m) => m.user_id === member.user_id) ?? 0);
      setMembers((prev) => prev?.filter((m) => m.user_id !== member.user_id) ?? prev);
      if (members) syncCount(members.length - 1);
      toast({ message: t("workspaces.settings.removed"), tone: "success" });
    } catch {
      toast({ message: t("workspaces.settings.removeError"), tone: "error" });
      void loadMembers();
    } finally {
      setBusyMemberId(null);
    }
  };

  const leave = async () => {
    if (!currentUserId || busyMemberId) return;
    const effect = await revocationEffect(currentUserId);
    const ok = await confirm({
      title: t("workspaces.settings.leaveTitle"),
      message: t("workspaces.settings.leaveMessage", { name: workspace.name }) + effect,
      confirmLabel: t("workspaces.settings.leaveConfirm"),
      danger: true,
    });
    if (!ok) return;
    setBusyMemberId(currentUserId);
    try {
      await apiRequest(
        `/api/workspaces/${workspace.id}/members/${currentUserId}`,
        { method: "DELETE" },
      );
      onLeft(workspace.id);
      onClose();
    } catch {
      toast({ message: t("workspaces.settings.removeError"), tone: "error" });
      setBusyMemberId(null);
    }
  };

  /* ── keyboard navigation between member rows (#33) ──
     Rows were Tab-only (role select + remove per row) and arrows
     were inert outside the role select. Up/Down walk the rows,
     Home/End go to the ends, no wrap-around. Focus only: Tab from a
     focused row reaches its role select and remove button. Arrows
     inside the role select (custom listbox) and fields stay theirs. */
  const onMembersKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    if (target.closest('.ap-select, input, textarea, select, [contenteditable="true"]')) return;
    const current = target.closest<HTMLElement>(".ws-settings__member");
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>(".ws-settings__member"),
    );
    const at = rows.indexOf(current);
    if (at < 0) return;
    const next = event.key === "Home"
      ? rows[0]
      : event.key === "End"
        ? rows.at(-1)
        : rows[at + (event.key === "ArrowDown" ? 1 : -1)];
    event.preventDefault();
    next?.focus();
  };

  const canTouch = (member: WorkspaceMember): boolean =>
    canManage &&
    member.role !== "owner" &&
    member.user_id !== currentUserId &&
    (myRole === "owner" || member.role !== "admin");

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("workspaces.settings.title")}
      description={workspace.name}
      footer={
        <>
          {myRole !== "owner" && currentUserId ? (
            <Button
              variant="danger"
              className="ws-settings__leave"
              disabled={busyMemberId !== null}
              onClick={() => void leave()}
            >
              {t("workspaces.settings.leave")}
            </Button>
          ) : null}
          <Button variant="ghost" onClick={onClose}>
            {t("common.close")}
          </Button>
        </>
      }
    >
      <div className="ws-settings">
        <section className="ws-settings__section">
          <Input
            label={t("workspaces.settings.nameLabel")}
            value={name}
            maxLength={80}
            disabled={!canManage || saving}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && canManage) void save(); }}
          />
          <Input
            label={t("workspaces.settings.descriptionLabel")}
            value={description}
            maxLength={500}
            placeholder={t("workspaces.settings.descriptionPlaceholder")}
            disabled={!canManage || saving}
            onChange={(e) => setDescription(e.target.value)}
          />
          {canManage ? (
            <div className="ws-settings__save-row">
              <Button
                size="sm"
                loading={saving}
                disabled={!dirty || !name.trim()}
                onClick={() => void save()}
              >
                {t("common.save")}
              </Button>
            </div>
          ) : (
            <p className="ws-settings__hint">{t("workspaces.settings.readOnlyHint")}</p>
          )}
        </section>

        <section className="ws-settings__section">
          <h3 ref={membersHeadingRef} className="ws-settings__heading" tabIndex={-1}>
            {t("workspaces.settings.membersTitle")}
            {members ? (
              <span className="ws-settings__count">
                {t("workspaces.members", { count: members.length })}
              </span>
            ) : null}
          </h3>
          {loadError ? (
            <div className="ws-settings__error" role="alert">
              <span>{t("workspaces.settings.loadError")}</span>
              <Button size="sm" variant="ghost" onClick={() => void loadMembers()}>
                {t("common.retry")}
              </Button>
            </div>
          ) : members === null ? (
            <p className="ws-settings__hint">{t("common.loading")}</p>
          ) : (
            <ul
              ref={membersListRef}
              className="ws-settings__members"
              onKeyDown={onMembersKeyDown}
            >
              {members.map((member) => {
                const label = memberLabel(member);
                const isSelf = member.user_id === currentUserId;
                return (
                  // tabIndex -1: reachable with the arrow keys above, no
                  // extra Tab stop per row.
                  <li key={member.user_id} className="ws-settings__member" tabIndex={-1}>
                    <span className="ws-settings__avatar" aria-hidden="true">
                      {label.trim().charAt(0).toUpperCase() || "A"}
                    </span>
                    <span className="ws-settings__identity">
                      <span className="ws-settings__member-name">
                        {label}
                        {isSelf ? (
                          <span className="ws-settings__you">
                            {t("workspaces.settings.you")}
                          </span>
                        ) : null}
                      </span>
                      {member.email && member.email !== label ? (
                        <span className="ws-settings__member-email">{member.email}</span>
                      ) : null}
                    </span>
                    {canTouch(member) ? (
                      <>
                        <Select
                          size="sm"
                          className="ws-settings__role-select"
                          aria-label={t("workspaces.settings.roleLabel", { name: label })}
                          options={roleOptions}
                          value={member.role}
                          disabled={busyMemberId !== null}
                          onChange={(value) => void changeRole(member, value as GrantableRole)}
                        />
                        <IconButton
                          size="sm"
                          label={t("workspaces.settings.removeLabel", { name: label })}
                          disabled={busyMemberId !== null}
                          onClick={() => void removeMember(member)}
                        >
                          <Trash2 aria-hidden="true" />
                        </IconButton>
                      </>
                    ) : (
                      <span className="ws-settings__role-badge">
                        {t(`workspaces.role.${member.role}`)}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          )}

          {canManage ? (
            <div className="ws-settings__add">
              <div className="ws-settings__add-row">
                <Input
                  label={t("workspaces.settings.addEmailLabel")}
                  type="email"
                  value={newEmail}
                  placeholder={t("workspaces.settings.addEmailPlaceholder")}
                  disabled={adding}
                  onChange={(e) => setNewEmail(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") void addMember(); }}
                />
                <Select
                  label={t("workspaces.settings.addRoleLabel")}
                  className="ws-settings__role-select"
                  options={roleOptions}
                  value={newRole}
                  disabled={adding}
                  onChange={(value) => setNewRole(value as GrantableRole)}
                />
                <Button
                  size="sm"
                  className="ws-settings__add-btn"
                  loading={adding}
                  disabled={!newEmail.trim()}
                  onClick={() => void addMember()}
                >
                  <UserPlus size={14} aria-hidden="true" />
                  {t("workspaces.settings.addButton")}
                </Button>
              </div>
              <p className="ws-settings__hint">{t("workspaces.settings.addHint")}</p>
            </div>
          ) : null}
        </section>

        <WorkspaceAccessSection workspaceId={workspace.id} />
      </div>
    </Dialog>
  );
};

export default WorkspaceSettingsDialog;
