import React, { useEffect, useState } from "react";

import { Trans, useTranslation } from "react-i18next";

import { capture } from "../lib/posthog";
import { useAppConfig } from "../hooks/useAppConfig";
import AlcoveArch from "./AlcoveArch";
import "./AuthDialog.scss";


interface AuthDialogProps {
  description?: React.ReactNode;
  warningText?: React.ReactNode;
  children?: React.ReactNode;
  verificationUnavailable?: boolean;
  onRetryVerification?: () => void;
}

/**
 * Sign-in gate (anti-slop lot 6). This used to be the pad.ws marketing
 * splash: a 65px "pad.ws" wordmark with an orange suffix, a mascot with
 * a random speech bubble and a GitHub-star button. It is now a plain
 * tool gate: the arch motif at 28px, the product name, one sentence of
 * what Alcove is, one sign-in button. Violet accent only on the button
 * and the contact link; everything else is a matte neutral surface.
 */
export const AuthDialog = ({
  description,
  warningText,
  children,
  verificationUnavailable = false,
  onRetryVerification,
}: AuthDialogProps) => {
  const { t, i18n } = useTranslation();

  // Desktop shell (Tauri, issue #65): sign-in must navigate the main
  // window through Keycloak and back, not open a popup. A popup in the
  // system browser would authenticate the browser instead of the app,
  // and a popup window depends on per-OS webview behaviour; the
  // full-window redirect (same flow as logout) guarantees the session
  // cookie lands in the app cookie jar. The web flow is unchanged:
  // popup + storage event, so the pad behind the gate is not reloaded.
  const startSignIn = () => {
    // Carry the active UI language so the Keycloak login page opens in
    // the same language as the app instead of the browser default.
    const lang = encodeURIComponent(i18n.language);
    if ("__TAURI_INTERNALS__" in window) {
      window.location.assign(`/api/auth/login?lang=${lang}`);
    } else {
      window.open(`/api/auth/login?popup=1&lang=${lang}`, "authPopup", "width=520,height=720");
    }
  };
  const { config } = useAppConfig();
  const [authError, setAuthError] = useState(false);
  const descriptionNode = description ?? (
    <Trans i18nKey="auth.description" components={{ strong: <strong className="highlight" />, br: <br /> }} />
  );
  const warningNode = warningText ?? (
    <Trans i18nKey="auth.warning" components={{ br: <br /> }} />
  );

  useEffect(() => {
    capture("auth_modal_shown");
  }, []);

  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.get("auth_error") !== "state") return;

    setAuthError(true);
    url.searchParams.delete("auth_error");
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  }, []);

  const dialogContent = (
    <div className="auth-modal__content">
      <p className="auth-modal__description">{descriptionNode}</p>

      <div className="auth-modal__buttons">
        {verificationUnavailable && (
          <div role="alert" className="auth-modal__alert">
            <p>{t('auth.verificationUnavailable')}</p>
            <button type="button" className="auth-modal__retry" onClick={onRetryVerification}>{t('auth.retry')}</button>
          </div>
        )}
        {authError && !verificationUnavailable && (
          <p role="alert" className="auth-modal__alert">
            {t('auth.expired')}
          </p>
        )}
        {!verificationUnavailable && (
          <button
            type="button"
            className="auth-modal__sign-in"
            onClick={startSignIn}
          >
            <span>{t('auth.signIn')}</span>
          </button>
        )}
        {config?.registrationContactEmail && (
          <p className="auth-modal__registration-contact">
            <Trans
              i18nKey="auth.registrationContact"
              values={{ email: config.registrationContactEmail }}
              components={{ link: <a href={`mailto:${config.registrationContactEmail}`} /> }}
            />
          </p>
        )}
      </div>

      <div className="auth-modal__footer">
        <div className="auth-modal__warning">
          {warningNode}
        </div>
      </div>
    </div>
  );

  // Standalone gate (issue #34): this used to render Excalidraw's Dialog,
  // which forced the ~4 MB canvas chunk to load before a signed-out
  // visitor could even see the sign-in button. Plain markup on the app
  // tokens instead; there is nothing to close, so no close affordance.
  return (
    <div className="auth-modal__wrapper">
      <div className="auth-modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">
        <div className="auth-modal__title-container">
          <AlcoveArch size={28} />
          <h2 id="modal-title" className="auth-modal__title">Alcove</h2>
        </div>
        {children || dialogContent}
      </div>
    </div>
  );
};

export default AuthDialog;
