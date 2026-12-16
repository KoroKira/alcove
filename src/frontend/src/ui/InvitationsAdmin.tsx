import React, { useEffect, useState } from "react";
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
  const load = async () => {
    const me = await apiFetch("/api/users/me").then(r => r.ok ? r.json() : null).catch(() => null);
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
          <ul className="invitations-admin__list">
            {pending.map(r => (
              <li key={r.id} className="invitations-admin__request">
                <span className="invitations-admin__request-text">
                  <strong>{r.email}</strong>
                  {r.message ? <span className="invitations-admin__message"> — {r.message}</span> : null}
                </span>
                <span className="invitations-admin__actions">
                  <button type="button" onClick={() => post(`/api/invitations/admin/requests/${r.id}/approve`)}>{t("invitations.approve")}</button>
                  <button type="button" onClick={() => post(`/api/invitations/admin/requests/${r.id}/reject`)}>{t("invitations.reject")}</button>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {invites.length > 0 && (
        <>
          <h4 className="invitations-admin__subtitle">{t("invitations.recentTitle")}</h4>
          <ul className="invitations-admin__list">
            {invites.slice(0, 10).map(i => (
              <li key={i.id} className="invitations-admin__invite">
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
