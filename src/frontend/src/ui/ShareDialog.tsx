import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Copy, Link2, Trash2, UserPlus } from 'lucide-react';
import {
  apiV1,
  type ApiPadMember,
  type ApiShareLink,
  type ShareRole,
} from '../api/client';
import { buildGuestUrl } from '../lib/guestLink';
import { Badge, Button, Dialog, IconButton, Input, Select, useConfirm, useToast } from './primitives';
import './ShareDialog.scss';

/**
 * Fine-grained sharing dialog (issue #63): per-pad and per-folder grants
 * with viewer/commenter/editor/admin roles, optional expiry, revocation,
 * and expiring guest links. Inherited folder grants are shown read-only
 * in the pad view; adding the same person directly creates a per-pad
 * override.
 */
export type ShareTarget =
  | { kind: 'pad'; padId: string; padName: string }
  // ownerId is set when a folder admin manages someone else's folder
  // (#63); omitted for the signed-in user's own folder.
  | { kind: 'folder'; folder: string; ownerId?: string };

interface ShareDialogProps {
  open: boolean;
  onClose: () => void;
  target: ShareTarget;
}

const GRANTABLE: ShareRole[] = ['viewer', 'commenter', 'editor', 'admin'];
const LINK_ROLES = ['viewer', 'commenter'] as const;

function expiryToIso(date: string): string | null {
  if (!date) return null;
  const parsed = new Date(`${date}T23:59:59`);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString();
}

const ShareDialog: React.FC<ShareDialogProps> = ({ open, onClose, target }) => {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const confirm = useConfirm();
  const [members, setMembers] = useState<ApiPadMember[]>([]);
  const [links, setLinks] = useState<ApiShareLink[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [identity, setIdentity] = useState('');
  const [role, setRole] = useState<ShareRole>('viewer');
  const [expiry, setExpiry] = useState('');
  const [linkRole, setLinkRole] = useState<'viewer' | 'commenter'>('viewer');
  const [linkExpiry, setLinkExpiry] = useState('');
  const [createdLink, setCreatedLink] = useState('');
  const [busy, setBusy] = useState(false);
  // Row to focus once a revoked member/link has left its list (#33):
  // the row that takes its place, or the previous one when the last
  // row goes, so focus is never dropped on body while rows remain.
  // Reloading unmounts the lists, hence the pending ref + effect.
  const pendingFocusRef = useRef<{ list: 'members' | 'links'; index: number } | null>(null);
  const membersListRef = useRef<HTMLUListElement>(null);
  const linksListRef = useRef<HTMLUListElement>(null);

  const isPad = target.kind === 'pad';

  // Callers pass a fresh target object per render; key the effects on the
  // stable identity so a re-render never reloads (or wipes a fresh token).
  const targetKey = target.kind === 'pad'
    ? `pad:${target.padId}`
    : `folder:${target.ownerId ?? ''}:${target.folder}`;
  const folderOwnerId = target.kind === 'folder' ? target.ownerId : undefined;

  const reload = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [memberRows, linkRows] = await Promise.all([
        target.kind === 'pad'
          ? apiV1.listPadMembers(target.padId)
          : apiV1.listFolderMembers(target.folder, folderOwnerId),
        target.kind === 'pad'
          ? apiV1.listPadShareLinks(target.padId)
          : apiV1.listFolderShareLinks(target.folder, folderOwnerId),
      ]);
      setMembers(memberRows);
      setLinks(linkRows);
    } catch {
      setError(t('share.loadError'));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKey, t]);

  useEffect(() => {
    if (loading) return;
    const pending = pendingFocusRef.current;
    if (!pending) return;
    pendingFocusRef.current = null;
    const list = pending.list === 'members' ? membersListRef.current : linksListRef.current;
    const rows = list?.querySelectorAll<HTMLElement>('.share-dialog__row');
    if (rows && rows.length > 0) rows[Math.min(pending.index, rows.length - 1)]?.focus();
  }, [loading, members, links]);

  useEffect(() => {
    if (open) {
      setCreatedLink('');
      setIdentity('');
      void reload();
    }
    // reload identity follows `t`, which is not stable in every
    // react-i18next setup; opening/target change is the real trigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, targetKey]);

  const roleOptions = GRANTABLE.map(value => ({
    value,
    label: t(`share.role.${value}`),
  }));

  const addMember = async () => {
    if (!identity.trim() || busy) return;
    setBusy(true);
    setError('');
    try {
      const body = { identity: identity.trim(), role, expires_at: expiryToIso(expiry) };
      if (target.kind === 'pad') await apiV1.addPadMemberByIdentity(target.padId, body);
      else await apiV1.addFolderMemberByIdentity(target.folder, body, folderOwnerId);
      setIdentity('');
      setExpiry('');
      toast({ message: t('share.memberAdded'), tone: 'success' });
      await reload();
    } catch {
      setError(t('share.addError'));
    } finally {
      setBusy(false);
    }
  };

  const changeRole = async (member: ApiPadMember, nextRole: ShareRole) => {
    setBusy(true);
    setError('');
    try {
      const body = { user_id: member.user_id, role: nextRole, expires_at: member.expires_at };
      if (target.kind === 'pad') await apiV1.upsertPadMember(target.padId, member.user_id, body);
      else await apiV1.upsertFolderMember(target.folder, member.user_id, body, folderOwnerId);
      await reload();
    } catch {
      setError(t('share.updateError'));
    } finally {
      setBusy(false);
    }
  };

  const removeMember = async (member: ApiPadMember) => {
    // Effect announced before confirmation (collaboration lot 2):
    // open sessions and realtime frames are cut immediately.
    const label = member.name || member.username || member.email || member.user_id;
    const ok = await confirm({
      title: t('share.removeMemberTitle'),
      message: t('share.removeMemberMessage', { name: label }),
      confirmLabel: t('share.removeMemberConfirm'),
      danger: true,
    });
    if (!ok || busy) return;
    pendingFocusRef.current = {
      list: 'members',
      index: Math.max(0, members.findIndex(item => item.id === member.id && item.source === member.source)),
    };
    setBusy(true);
    setError('');
    try {
      if (target.kind === 'pad') await apiV1.removePadMember(target.padId, member.user_id);
      else await apiV1.removeFolderMember(target.folder, member.user_id, folderOwnerId);
      toast({ message: t('share.memberRemoved'), tone: 'success' });
      await reload();
    } catch {
      setError(t('share.updateError'));
    } finally {
      setBusy(false);
    }
  };

  const createLink = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const body = { role: linkRole, expires_at: expiryToIso(linkExpiry) };
      const created = target.kind === 'pad'
        ? await apiV1.createPadShareLink(target.padId, body)
        : await apiV1.createFolderShareLink(target.folder, body, folderOwnerId);
      // Show the ready-to-send guest URL (token in the fragment),
      // not the bare token: the link is the product surface.
      setCreatedLink(buildGuestUrl(window.location.origin, created.token));
      setLinkExpiry('');
      await reload();
    } catch {
      setError(t('share.linkError'));
    } finally {
      setBusy(false);
    }
  };

  const revokeLink = async (link: ApiShareLink) => {
    const ok = await confirm({
      title: t('share.revokeLinkTitle'),
      message: t('share.revokeLinkMessage'),
      confirmLabel: t('share.revokeLink'),
      danger: true,
    });
    if (!ok || busy) return;
    pendingFocusRef.current = {
      list: 'links',
      index: Math.max(0, links.findIndex(item => item.id === link.id)),
    };
    setBusy(true);
    setError('');
    try {
      await apiV1.revokeShareLink(link.id);
      await reload();
    } catch {
      setError(t('share.linkError'));
    } finally {
      setBusy(false);
    }
  };

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(createdLink);
      toast({ message: t('share.linkCopied'), tone: 'success' });
    } catch {
      setError(t('share.copyError'));
    }
  };

  /* ── keyboard navigation between rows (#33) ──
     Every person/link row was Tab-only (role select + revoke per
     row) and arrows were inert outside the role select. Up/Down
     walk the rows of each list, Home/End go to its ends, no
     wrap-around. Focus only: Enter/Space keep activating the
     focused control, Tab from a focused row reaches its role
     select and revoke button. Arrows inside the role select
     (custom listbox) and form fields stay theirs. */
  const onListKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    if (target.closest('.ap-select, input, textarea, [contenteditable="true"]')) return;
    const current = target.closest<HTMLElement>('.share-dialog__row');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.share-dialog__row'),
    );
    const at = rows.indexOf(current);
    if (at < 0) return;
    const next = event.key === 'Home'
      ? rows[0]
      : event.key === 'End'
        ? rows.at(-1)
        : rows[at + (event.key === 'ArrowDown' ? 1 : -1)];
    event.preventDefault();
    next?.focus();
  };

  const title = isPad
    ? t('share.titlePad', { name: target.padName })
    : t('share.titleFolder', { name: target.folder });

  return (
    <Dialog open={open} onClose={onClose} title={title} description={t('share.description')}>
      <div className="share-dialog">
        {error && <p className="share-dialog__error" role="alert">{error}</p>}
        {loading ? (
          <p className="share-dialog__muted">{t('share.loading')}</p>
        ) : (
          <>
            <h3 className="share-dialog__section">{t('share.people')}</h3>
            {members.length === 0 ? (
              <p className="share-dialog__muted">{t('share.noMembers')}</p>
            ) : (
              <ul ref={membersListRef} className="share-dialog__list" onKeyDown={onListKeyDown}>
                {members.map(member => {
                  // #434: folder grants are inherited (read-only) only
                  // in the pad view. In folder mode they ARE the direct
                  // grants being managed, so role change and revocation
                  // must stay available.
                  const inherited = isPad && member.source === 'folder';
                  const isOwner = member.role === 'owner';
                  const label = member.name || member.username || member.email || member.user_id;
                  return (
                    // tabIndex -1: reachable with the arrow keys above, no
                    // extra Tab stop. Tab from a focused row reaches its
                    // role select and revoke button.
                    <li key={`${member.source}-${member.id}`} className="share-dialog__row" tabIndex={-1}>
                      <span className="share-dialog__identity">
                        <span className="share-dialog__name">{label}</span>
                        {member.email && member.email !== label && (
                          <span className="share-dialog__muted">{member.email}</span>
                        )}
                        {inherited && <Badge>{t('share.inherited')}</Badge>}
                        {member.expires_at && (
                          <span className="share-dialog__muted">
                            {t('share.expiresOn', {
                              date: new Date(member.expires_at).toLocaleDateString(i18n.language),
                            })}
                          </span>
                        )}
                      </span>
                      {isOwner ? (
                        <Badge>{t('share.role.owner')}</Badge>
                      ) : (
                        <>
                          <Select
                            size="sm"
                            aria-label={t('share.roleFor', { name: label })}
                            options={roleOptions}
                            value={member.role}
                            disabled={inherited || busy}
                            onChange={value => void changeRole(member, value as ShareRole)}
                          />
                          {!inherited && (
                            <IconButton
                              size="sm"
                              label={t('share.revokeFor', { name: label })}
                              disabled={busy}
                              onClick={() => void removeMember(member)}
                            >
                              <Trash2 size={14} />
                            </IconButton>
                          )}
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}

            <form
              className="share-dialog__add"
              onSubmit={event => {
                event.preventDefault();
                void addMember();
              }}
            >
              <Input
                value={identity}
                onChange={event => setIdentity(event.target.value)}
                placeholder={t('share.identityPlaceholder')}
                aria-label={t('share.identityLabel')}
              />
              <Select
                size="sm"
                aria-label={t('share.roleLabel')}
                options={roleOptions}
                value={role}
                onChange={value => setRole(value as ShareRole)}
              />
              <label className="share-dialog__expiry">
                <span>{t('share.expiryLabel')}</span>
                <input
                  type="date"
                  value={expiry}
                  onChange={event => setExpiry(event.target.value)}
                  aria-label={t('share.expiryLabel')}
                />
              </label>
              <Button type="submit" size="sm" disabled={!identity.trim() || busy}>
                <UserPlus size={14} /> {t('share.add')}
              </Button>
            </form>

            <h3 className="share-dialog__section">{t('share.guestLinks')}</h3>
            <p className="share-dialog__muted">{t('share.linkNote')}</p>
            {links.length > 0 && (
              <ul ref={linksListRef} className="share-dialog__list" onKeyDown={onListKeyDown}>
                {links.map(link => (
                  <li key={link.id} className="share-dialog__row" tabIndex={-1}>
                    <span className="share-dialog__identity">
                      <Link2 size={14} />
                      <span>{t(`share.role.${link.role}`)}</span>
                      {link.expires_at && (
                        <span className="share-dialog__muted">
                          {t('share.expiresOn', {
                            date: new Date(link.expires_at).toLocaleDateString(i18n.language),
                          })}
                        </span>
                      )}
                      {link.revoked_at && <Badge>{t('share.revoked')}</Badge>}
                    </span>
                    {!link.revoked_at && (
                      <IconButton
                        size="sm"
                        label={t('share.revokeLink')}
                        disabled={busy}
                        onClick={() => void revokeLink(link)}
                      >
                        <Trash2 size={14} />
                      </IconButton>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <div className="share-dialog__add">
              <Select
                size="sm"
                aria-label={t('share.linkRoleLabel')}
                options={LINK_ROLES.map(value => ({
                  value,
                  label: t(`share.role.${value}`),
                }))}
                value={linkRole}
                onChange={value => setLinkRole(value as 'viewer' | 'commenter')}
              />
              <label className="share-dialog__expiry">
                <span>{t('share.expiryLabel')}</span>
                <input
                  type="date"
                  value={linkExpiry}
                  onChange={event => setLinkExpiry(event.target.value)}
                  aria-label={t('share.linkExpiryLabel')}
                />
              </label>
              <Button type="button" size="sm" disabled={busy} onClick={() => void createLink()}>
                <Link2 size={14} /> {t('share.createLink')}
              </Button>
            </div>
            {createdLink && (
              <div className="share-dialog__token">
                <code>{createdLink}</code>
                <IconButton size="sm" label={t('share.copyLink')} onClick={() => void copyLink()}>
                  <Copy size={14} />
                </IconButton>
                <p className="share-dialog__muted">{t('share.tokenOnce')}</p>
              </div>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
};

export default ShareDialog;
