import React, { useState, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { Dialog } from "@atyrode/excalidraw";
import type { ExcalidrawImperativeAPI } from "@atyrode/excalidraw/types";
import { useGravatarUrl } from "../lib/gravatar";
import "./AccountDialog.scss";
import McpConnections from './McpConnections';
import Webhooks from './Webhooks';

// Hooks
import { useAuthStatus } from "../hooks/useAuthStatus";

interface AccountDialogProps {
  excalidrawAPI?: ExcalidrawImperativeAPI | undefined;
  onClose?: () => void;
}


const AccountDialog: React.FC<AccountDialogProps> = ({
  onClose,
}) => {
  const { t } = useTranslation();
  const [modalIsShown, setModalIsShown] = useState(true);

  const { user: profile, isLoading, isError } = useAuthStatus();
  const gravatarSrc = useGravatarUrl(profile?.email, 100);

  const handleClose = useCallback(() => {
    setModalIsShown(false);
    if (onClose) {
      onClose();
    }
  }, [onClose]);

  // Dialog content with user profile information
  const dialogContent = (
    <div className="account-dialog__content">
      {isLoading && (
        <div className="account-dialog__loading" role="status">
          {t('account.loading')}
        </div>
      )}
      
      {isError && (
        <div className="account-dialog__error" role="alert">
          {t('account.error')}
        </div>
      )}
      {profile && !isLoading && !isError && <McpConnections />}
      {profile && !isLoading && !isError && <Webhooks />}
      
      {profile && !isLoading && !isError && (
        <div className="account-dialog__profile">
          <div className="account-dialog__avatar">
            <img 
              src={gravatarSrc} 
              alt=""
              className="account-dialog__gravatar" 
            />
          </div>
          <div className="account-dialog__user-info">
            <h2 className="account-dialog__name">
              {profile.name || profile.username}
            </h2>
            <p className="account-dialog__username">{profile.username}</p>
            <p className="account-dialog__user-id">{profile.id}</p>
            <a href="/api/auth/account" target="_blank" rel="noreferrer">
              {t('account.manageProfile')}
            </a>
            {profile.isAdmin && (
              <a href="/api/auth/admin" target="_blank" rel="noreferrer">
                {t('account.manageUsers')}
              </a>
            )}
          </div>
        </div>
      )}
    </div>
  );

  return (
    <>
      {modalIsShown && (
        <div className="account-dialog__wrapper">
          <Dialog
            className="account-dialog"
            size="small"
            onCloseRequest={handleClose}
            title={
              <div className="account-dialog__title-container">
                <h2 className="account-dialog__title">{t('account.title')}</h2>
              </div>
            }
            closeOnClickOutside={true}
            children={dialogContent}
          />
        </div>
      )}
    </>
  );
};

export default AccountDialog;
