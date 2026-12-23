import React, { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { apiFetch } from "../api/client";
import "./InvitationsAdmin.scss";

type Req = { id: string; email: string; message: string; status: string };
type Inv = { id: string; email: string; status: string; invite_url?: string };

/**
 * Invite administration inside Settings (anti-slop lot 6): this was raw
 * unstyled English HTML in an otherwise localised, token-styled dialog.
 * Same behaviour, now matte surfaces and i18n like the rest of Settings.
 */
export default function InvitationsAdmin() {
  const { t } = useTranslation();
  const [admin, setAdmin] = useState(false);
  const [requests, setRequests] = useState<Req[]>([]);
  const [invites, setInvites] = useState<Inv[]>([]);
  const [email, setEmail] = useState("");
  const [link, setLink] = useState("");
  // Request row to focus once an approve/reject reload lands (#33):
  // the decided row leaves the pending list, so the next row takes
  // its place (the previous one when the last row goes) instead of
  // focus being dropped on body while the invite-link input appears.
  const pendingFocusRef = useRef<number | null>(null);
  const requestsListRef = useRef<HTMLUListElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    pendingFocusRef.current = null;
    const rows = requestsListRef.current
      ?.querySelectorAll<HTMLElement>(".invitations-admin__request");
    if (rows && rows.length > 0) {
      rows[Math.min(pending, rows.length - 1)]?.focus();
    } else {
      // No pending request left: keep focus in the section (the
      // invite form) instead of dropping it on body.
      emailRef.current?.focus();
    }
  }, [requests]);
  const load = async () => {
    // slim=1: only roles are read here; the default form serialises a
    // summary of every readable pad (whole library) for nothing.
    const me = await apiFetch("/api/users/me?slim=1").then(r => r.ok ? r.json() : null).catch(() => null);
    if (!me?.roles?.includes("admin")) return;
    setAdmin(true);
    const [a, b] = await Promise.all([
      apiFetch("/api/invitations/admin/requests").then(r => r.ok ? r.json() : []),
      apiFetch("/api/invitations/admin").then(r => r.ok ? r.json() : []),
    ]);
    setRequests(a); setInvites(b);
  };
  useEffect(() => { load(); }, []);
  if (!admin) return null;
  const post = async (url: string, body?: unknown) => {
    const r = await apiFetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, ...(body ? { body: JSON.stringify(body) } : {}) });
    const d = await r.json().catch(() => ({}));
    if (d.invite_url) setLink(d.invite_url);
    load();
  };
  const pending = requests.filter(r => r.status === "pending");
  const decide = (request: Req, action: "approve" | "reject") => {
    pendingFocusRef.current = Math.max(
      0, pending.findIndex(row => row.id === request.id));
    post(`/api/invitations/admin/requests/${request.id}/${action}`);
  };

  /* ── keyboard navigation between rows (#33) ──
     Every row was Tab-only and arrows were inert. Up/Down walk the
     rows, Home/End go to the ends, no wrap-around. Focus only:
     Enter/Space keep activating the focused control, Tab from a
     focused row reaches its actions. Arrows inside form fields and
     selects stay theirs. */
  const onListKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    if (target.closest('.ap-select, input, textarea, select, [contenteditable="true"]')) return;
    const current = target.closest<HTMLElement>('.invitations-admin__request, .invitations-admin__invite');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>(
        current.classList.contains('invitations-admin__invite')
          ? '.invitations-admin__invite'
          : '.invitations-admin__request'),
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

  return (
    <section className="invitations-admin" aria-label={t("invitations.title")}>
      <h3 className="invitations-admin__title">{t("invitations.title")}</h3>
      <p className="invitations-admin__hint">{t("invitations.hint")}</p>
      <form
        className="invitations-admin__form"
        onSubmit={e => { e.preventDefault(); post("/api/invitations/admin", { email }); setEmail(""); }}
      >
        <label className="invitations-admin__label" htmlFor="invitations-admin-email">
          {t("invitations.emailLabel")}
        </label>
        <div className="invitations-admin__row">
          <input
            ref={emailRef}
            id="invitations-admin-email"
            className="invitations-admin__input"
            type="email"
            required
            value={email}
            onChange={e => setEmail(e.target.value)}
            placeholder="friend@example.com"
          />
          <button type="submit" className="invitations-admin__create">{t("invitations.create")}</button>
        </div>
      </form>
      {link && (
        <p className="invitations-admin__link">
          <label className="invitations-admin__label" htmlFor="invitations-admin-link">
            {t("invitations.linkLabel")}
          </label>
          <input
            id="invitations-admin-link"
            className="invitations-admin__input"
            readOnly
            value={link}
            onFocus={e => e.target.select()}
          />
        </p>
      )}
      {pending.length > 0 && (
        <>
          <h4 className="invitations-admin__subtitle">{t("invitations.pendingTitle", { count: pending.length })}</h4>
          <ul ref={requestsListRef} className="invitations-admin__list" onKeyDown={onListKeyDown}>
            {pending.map(r => (
              // tabIndex -1: reachable with the arrow keys above, no
              // extra Tab stop. Tab from a focused row reaches its actions.
              <li key={r.id} className="invitations-admin__request" tabIndex={-1}>
                <span className="invitations-admin__request-text">
                  <strong>{r.email}</strong>
                  {r.message ? <span className="invitations-admin__message"> — {r.message}</span> : null}
                </span>
                <span className="invitations-admin__actions">
                  <button type="button" onClick={() => decide(r, "approve")}>{t("invitations.approve")}</button>
                  <button type="button" onClick={() => decide(r, "reject")}>{t("invitations.reject")}</button>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {invites.length > 0 && (
        <>
          <h4 className="invitations-admin__subtitle">{t("invitations.recentTitle")}</h4>
          <ul className="invitations-admin__list" onKeyDown={onListKeyDown}>
            {invites.slice(0, 10).map(i => (
              // tabIndex -1: arrow-key reachable, no extra Tab stop.
              <li key={i.id} className="invitations-admin__invite" tabIndex={-1}>
                <span>{i.email}</span>
                <span className="invitations-admin__status">{t(`invitations.status_${i.status}`, { defaultValue: i.status })}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
