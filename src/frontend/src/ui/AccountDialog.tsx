import React, { useState, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { Dialog } from "./primitives";
import type { ExcalidrawImperativeAPI } from "@atyrode/excalidraw/types";
import { useGravatarUrl } from "../lib/gravatar";
import "./AccountDialog.scss";
import McpConnections from './McpConnections';
import Webhooks from './Webhooks';
import Sources from './Sources';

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
      {profile && !isLoading && !isError && <Sources />}
      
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

  // Primitives Dialog (violet tokens, focus trap) instead of the Excalidraw
  // one: the account overlay now opens from the sidebar/⌘K on any view,
  // including where no canvas (and no Excalidraw context) is mounted.
  return (
    <Dialog open={modalIsShown} onClose={handleClose} title={t('account.title')}>
      {dialogContent}
    </Dialog>
  );
};

export default AccountDialog;
