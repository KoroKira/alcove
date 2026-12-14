import React, { useMemo, useEffect, useState } from "react";

import { Dialog } from "@atyrode/excalidraw";
import { Trans, useTranslation } from "react-i18next";

import { capture } from "../lib/posthog";
import { useAppConfig } from "../hooks/useAppConfig";
import "./AuthDialog.scss";


interface AuthDialogProps {
  description?: React.ReactNode;
  warningText?: React.ReactNode;
  children?: React.ReactNode;
  verificationUnavailable?: boolean;
  onRetryVerification?: () => void;
}

export const AuthDialog = ({
  description,
  warningText,
  children,
  verificationUnavailable = false,
  onRetryVerification,
}: AuthDialogProps) => {
  const { t } = useTranslation();
  const { config } = useAppConfig();
  const [authError, setAuthError] = useState(false);
  const logoMessageIndex = useMemo(() => Math.floor(Math.random() * 9) + 1, []);
  const descriptionNode = description ?? (
    <Trans i18nKey="auth.description" components={{ strong: <strong className="highlight" />, br: <br /> }} />
  );
  const warningNode = warningText ?? (
    <Trans i18nKey="auth.warning" components={{ br: <br /> }} />
  );

  useEffect(() => {
    capture("auth_modal_shown");
    
    // Load GitHub buttons script
    const script = document.createElement('script');
    script.src = 'https://buttons.github.io/buttons.js';
    script.async = true;
    script.defer = true;
    document.body.appendChild(script);
    
    return () => {
      // Clean up script when component unmounts
      if (document.body.contains(script)) {
        document.body.removeChild(script);
      }
    };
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
          <div role="alert">
            <p>{t('auth.verificationUnavailable')}</p>
            <button type="button" onClick={onRetryVerification}>{t('auth.retry')}</button>
          </div>
        )}
        {authError && !verificationUnavailable && (
          <p role="alert">
            {t('auth.expired')}
          </p>
        )}
        {!verificationUnavailable && (
          <button onClick={() => window.open("/api/auth/login?popup=1", "authPopup", "width=520,height=720")}>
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

        {/* GitHub Star button */}
        <a className="github-button"
           href="https://github.com/KoroKira/alcove"
           data-color-scheme="no-preference: dark_dimmed; light: dark_dimmed; dark: dark_dimmed;"
           data-icon="octicon-star"
           data-size="large"
           data-show-count="true"
           aria-label={t('auth.githubStarAria')}>
          {t('auth.githubStar')}
        </a>
      </div>
    </div>
  );

  return (
    <div className="auth-modal__wrapper">
      <div className="auth-modal__logo-container">
        <img src="/assets/images/favicon.png" alt={t('auth.logoAlt')} className="auth-modal__logo" />
        <div className="auth-modal__logo-speech-bubble">{t(`auth.logoMessage${logoMessageIndex}`)}</div>
      </div>
      <Dialog
        className="auth-modal"
        size="small"
        onCloseRequest={() => { }}
        title={
          <div id="modal-title" className="auth-modal__title-container">
            <h2 className="auth-modal__title">pad<span className="auth-modal__title-dot">.ws</span></h2>
          </div>
        }
        closeOnClickOutside={false}
        children={children || dialogContent}
      />
    </div>
  );
};

export default AuthDialog;
