import React, { useEffect, useState } from "react";
import { apiFetch } from "../api/client";

type Req = { id: string; email: string; message: string; status: string };
type Inv = { id: string; email: string; status: string; invite_url?: string };

export default function InvitationsAdmin() {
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
  return (
    <div>
      <h3>Invitations</h3>
      <p>Alcove is invite-only. Links are single-use and expire after 7 days.</p>
      <form onSubmit={e => { e.preventDefault(); post("/api/invitations/admin", { email }); setEmail(""); }}>
        <input type="email" required value={email} onChange={e => setEmail(e.target.value)} placeholder="friend@example.com" />
        <button type="submit">Create invitation link</button>
      </form>
      {link && <p><input readOnly value={link} onFocus={e => e.target.select()} style={{ width: "100%" }} /></p>}
      {requests.filter(r => r.status === "pending").map(r => (
        <div key={r.id}>
          <strong>{r.email}</strong> — {r.message}
          <button onClick={() => post(`/api/invitations/admin/requests/${r.id}/approve`)}>Approve</button>
          <button onClick={() => post(`/api/invitations/admin/requests/${r.id}/reject`)}>Reject</button>
        </div>
      ))}
      {invites.slice(0, 10).map(i => <div key={i.id}>{i.email} · {i.status}</div>)}
    </div>
  );
}
