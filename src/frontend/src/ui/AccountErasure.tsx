import React, { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "./primitives";
import { useAuthStatus } from "../hooks/useAuthStatus";
import "./AccountErasure.scss";

// Account erasure (issue #259): export first, see what goes vs what
// transfers to teammates, then type the account email in full. The
// server re-checks the confirmation; this UI only avoids accidents.
interface Preview {
  pads_deleted: number;
  pads_transferred: number;
  workspaces_deleted: number;
  workspaces_transferred: number;
}

const AccountErasure: React.FC = () => {
  const { t } = useTranslation();
  const inputId = useId();
  const { user: profile } = useAuthStatus();
  const [preview, setPreview] = useState<Preview | null>(null);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/users/me/erasure-preview", { credentials: "same-origin" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => { if (!cancelled && data) setPreview(data); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  const email = profile?.email ?? "";
  const armed = email !== "" &&
    confirmation.trim().toLowerCase() === email.toLowerCase() && !busy;

  const erase = async () => {
    if (!armed) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/users/me", {
        method: "DELETE",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmation }),
      });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      setDone(Boolean(data.keycloak_deleted));
    } catch {
      setError(t("account.erasureError"));
      setBusy(false);
    }
  };

  if (done !== null) {
    return (
      <section className="account-erasure" aria-live="polite">
        <h3 className="account-erasure__title">{t("account.erasureTitle")}</h3>
        <p className="account-erasure__text">
          {done ? t("account.erasureDone") : t("account.erasureDoneIdentityPending")}
        </p>
        <Button variant="ghost" size="sm" onClick={() => window.location.assign("/")}>
          {t("account.erasureBackHome")}
        </Button>
      </section>
    );
  }

  return (
    <section className="account-erasure">
      <h3 className="account-erasure__title">{t("account.erasureTitle")}</h3>
      <p className="account-erasure__text">{t("account.erasureIntro")}</p>
      {preview && (
        <p className="account-erasure__text" role="status">
          {t("account.erasurePreview", {
            padsDeleted: preview.pads_deleted,
            padsTransferred: preview.pads_transferred,
            workspacesDeleted: preview.workspaces_deleted,
            workspacesTransferred: preview.workspaces_transferred,
          })}
        </p>
      )}
      <p className="account-erasure__text">{t("account.erasureBackups")}</p>
      <div className="account-erasure__actions">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            const a = document.createElement("a");
            a.href = "/api/pad/export/zip";
            a.download = "alcove-export.zip";
            a.click();
          }}
        >
          {t("account.erasureExportFirst")}
        </Button>
      </div>
      <label className="account-erasure__label" htmlFor={inputId}>
        {t("account.erasureConfirmLabel", { email })}
      </label>
      <input
        id={inputId}
        className="account-erasure__input"
        type="email"
        autoComplete="off"
        value={confirmation}
        onChange={(e) => setConfirmation(e.target.value)}
        placeholder={email}
      />
      {error && <p className="account-erasure__error" role="alert">{error}</p>}
      <div className="account-erasure__actions">
        <Button variant="danger" size="sm" disabled={!armed} onClick={erase}>
          {busy ? t("account.erasureBusy") : t("account.erasureButton")}
        </Button>
      </div>
    </section>
  );
};

export default AccountErasure;
