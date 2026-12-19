import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { ExcalidrawImperativeAPI } from '@atyrode/excalidraw/types';
import type { MainMenu as MainMenuType } from '@atyrode/excalidraw';

import { LogOut, SquarePlus, LayoutDashboard, User, Text, Settings, Terminal, FileText, FlaskConical, FileCode, MonitorPlay, Grid3X3, BookOpen, PenLine, CalendarDays, Network, Command, Archive, MessageSquare } from 'lucide-react';
import { useGravatarUrl } from '../lib/gravatar';

// Components
import SettingsDialog from './SettingsDialog';

import { useLogout } from '../hooks/useLogout';
import { useAuthStatus } from '../hooks/useAuthStatus';

import { ExcalidrawElementFactory, PlacementMode } from '../lib/elementFactory';
import { INITIAL_APP_DATA } from '../constants';
import { capture } from '../lib/posthog';
import "./MainMenu.scss";
import AccountDialog from './AccountDialog';



interface MainMenuConfigProps {
  MainMenu: typeof MainMenuType;
  excalidrawAPI: ExcalidrawImperativeAPI | null;
  onOpenDashboard?: () => void;
  onNewDocument?: () => void;
  onNewCanvas?: () => void;
  onCommandPalette?: () => void;
  onDailyNote?: () => void;
  onGraph?: () => void;
  onChat?: () => void;
}

export const MainMenuConfig: React.FC<MainMenuConfigProps> = ({
  MainMenu,
  excalidrawAPI,
  onOpenDashboard,
  onNewDocument,
  onNewCanvas,
  onCommandPalette,
  onDailyNote,
  onGraph,
  onChat,
}) => {
  const { t } = useTranslation();
  const [showAccountModal, setShowAccountModal] = useState(false);
  const [showSettingsModal, setShowSettingsModal] = useState(false);

  const { mutate: logoutMutation, isPending: isLoggingOut } = useLogout();
  const { user, isLoading, isError } = useAuthStatus();

  let username = "";
  let email = "";
  if (isLoading) {
    username = t('mainMenu.loadingUser');
  } else if (isError || !user?.username) {
    username = t('mainMenu.unknownUser');
  } else {
    username = user.username;
    email = user.email || "";
  }
  const gravatarSrc = useGravatarUrl(email || null, 32);

  const handleDashboardButtonClick = () => {
    if (!excalidrawAPI) return;
    
    const dashboardElement = ExcalidrawElementFactory.createEmbeddableElement({
      link: "!dashboard",
      width: 360,
      height: 360
    });
    
    ExcalidrawElementFactory.placeInScene(dashboardElement, excalidrawAPI, {
      mode: PlacementMode.NEAR_VIEWPORT_CENTER,
      bufferPercentage: 10,
      scrollToView: true
    });
  };

  const handleInsertButtonClick = () => {
    if (!excalidrawAPI) return;
    
    const buttonElement = ExcalidrawElementFactory.createEmbeddableElement({
      link: "!button",
      width: 460,
      height: 80
    });
    
    ExcalidrawElementFactory.placeInScene(buttonElement, excalidrawAPI, {
      mode: PlacementMode.NEAR_VIEWPORT_CENTER,
      bufferPercentage: 10,
      scrollToView: true
    });
  };
  
  const handleEditorClick = () => {
    if (!excalidrawAPI) return;
    
    const editorElement = ExcalidrawElementFactory.createEmbeddableElement({
      link: "!editor",
      width: 800,
      height: 500
    });
    
    ExcalidrawElementFactory.placeInScene(editorElement, excalidrawAPI, {
      mode: PlacementMode.NEAR_VIEWPORT_CENTER,
      bufferPercentage: 10,
      scrollToView: true
    });
  };
  
  const handleTerminalClick = () => {
    if (!excalidrawAPI) return;

    const terminalElement = ExcalidrawElementFactory.createEmbeddableElement({
      link: "!terminal",
      width: 800,
      height: 500
    });

    ExcalidrawElementFactory.placeInScene(terminalElement, excalidrawAPI, {
      mode: PlacementMode.NEAR_VIEWPORT_CENTER,
      bufferPercentage: 10,
      scrollToView: true
    });
  };

  const handleLocalTerminalClick = () => {
    if (!excalidrawAPI) return;
    ExcalidrawElementFactory.placeInScene(
      ExcalidrawElementFactory.createEmbeddableElement({ link: "!terminal-local", width: 800, height: 500 }),
      excalidrawAPI,
      { mode: PlacementMode.NEAR_VIEWPORT_CENTER, bufferPercentage: 10, scrollToView: true }
    );
  };

  const handleMarkdownClick = () => {
    if (!excalidrawAPI) return;
    ExcalidrawElementFactory.placeInScene(
      ExcalidrawElementFactory.createEmbeddableElement({ link: "!markdown", width: 700, height: 500 }),
      excalidrawAPI,
      { mode: PlacementMode.NEAR_VIEWPORT_CENTER, bufferPercentage: 10, scrollToView: true }
    );
  };

  const handleToggleGrid = () => {
    if (!excalidrawAPI) return;
    const current = excalidrawAPI.getAppState();
    excalidrawAPI.updateScene({ appState: { gridModeEnabled: !current.gridModeEnabled } });
  };

  const handleSettingsClick = () => {
    setShowSettingsModal(true);
  };

  const handleCloseSettingsModal = () => {
    setShowSettingsModal(false);
  };
  
  const handleAccountClick = () => {
    setShowAccountModal(true);
  };

  const handleLogout = () => {
    capture('logout_clicked');

    logoutMutation(undefined, {
      onSuccess: (data) => {
        const keycloakLogoutUrl = data.logout_url;

        const createIframeLoader = (url: string, debugName: string): Promise<void> => {
          return new Promise<void>((resolve, reject) => {
            const iframe = document.createElement("iframe");
            iframe.style.display = "none";
            iframe.src = url;
            console.debug(`[alcove] (Silently) Priming ${debugName} logout for ${url}`);

            let timeoutId: number | undefined;

            const cleanup = (error?: unknown) => {
              if (timeoutId) clearTimeout(timeoutId);
              if (iframe.parentNode) iframe.parentNode.removeChild(iframe);
              if (error) reject(error); else resolve();
            };

            iframe.onload = () => cleanup();
            // Fallback: remove iframe after 2s if onload doesn't fire
            timeoutId = window.setTimeout(() => cleanup(new Error(`${debugName} iframe load timed out`)), 5000);

            iframe.onerror = (event) => { // event can be an ErrorEvent or string
                const errorMsg = typeof event === 'string' ? event : (event instanceof ErrorEvent ? event.message : `Error loading ${debugName} iframe`);
                cleanup(new Error(errorMsg));
            };
            document.body.appendChild(iframe);
          });
        };

        const promises = [createIframeLoader(keycloakLogoutUrl, "Keycloak")];

        Promise.all(promises)
          .then(() => {
            console.debug("[alcove] Keycloak iframe logout process completed successfully.");
          })
          .catch(err => {
            console.error("[alcove] Error during iframe logout process:", err);
          });
      },
      onError: (error) => {
        console.error("[alcove] Logout failed in MainMenu component:", error.message);
      }
    });

    excalidrawAPI?.updateScene(INITIAL_APP_DATA);
    
  };

  return (
    <>
      {showAccountModal && (
        <AccountDialog 
          excalidrawAPI={excalidrawAPI ?? undefined} 
          onClose={() => setShowAccountModal(false)} 
        />
      )}
      {showSettingsModal && (
        <SettingsDialog
          excalidrawAPI={excalidrawAPI}
          onClose={handleCloseSettingsModal}
        />
      )}
      <MainMenu>
        <div className="main-menu__top-row">
          <span className="main-menu__label" style={{ gap: 0.2 }}>
            {email && (
              <img 
                src={gravatarSrc} 
                alt={username} 
                className="main-menu__gravatar" 
                width={20} 
                height={20} 
                style={{ borderRadius: '50%', marginRight: '8px' }}
              />
            )}
            <span className="main-menu__label-username">{username}</span>
          </span>
        </div>
      <MainMenu.Separator />

      <MainMenu.Group title={t('sidebar.files')}>
        <MainMenu.DefaultItems.LoadScene />
        <MainMenu.DefaultItems.Export />
        <MainMenu.DefaultItems.SaveAsImage />
        <MainMenu.DefaultItems.ClearCanvas />
        <MainMenu.Item
          icon={<Archive />}
          onClick={() => { const a = document.createElement('a'); a.href = '/api/pad/export/zip'; a.download = 'alcove-export.zip'; a.click(); }}
        >
          {t('mainMenu.exportAllZip')}
        </MainMenu.Item>
      </MainMenu.Group>
      
      <MainMenu.Separator />
    
      <MainMenu.Group title={t('sidebar.tools')}>
        <MainMenu.Item
          icon={<Text />}
          onClick={handleEditorClick}
        >
          {t('mainMenu.codeEditor')}
        </MainMenu.Item>
        <MainMenu.Item
          icon={<Terminal />}
          onClick={handleTerminalClick}
        >
          {t('mainMenu.terminal')}
        </MainMenu.Item>
        <MainMenu.Item
          icon={<LayoutDashboard />}
          onClick={handleDashboardButtonClick}
        >
          {t('mainMenu.dashboard')}
        </MainMenu.Item>
        <MainMenu.Item
          icon={<SquarePlus />}
          onClick={handleInsertButtonClick}
        >
          {t('mainMenu.actionButton')}
        </MainMenu.Item>
        <MainMenu.Item
          icon={<MonitorPlay />}
          onClick={handleLocalTerminalClick}
        >
          {t('mainMenu.localTerminal')}
        </MainMenu.Item>
        <MainMenu.Item
          icon={<FileCode />}
          onClick={handleMarkdownClick}
        >
          {t('mainMenu.markdown')}
        </MainMenu.Item>
      </MainMenu.Group>

      <MainMenu.Group title={t('mainMenu.knowledge')}>
        <MainMenu.Item icon={<Command />} onClick={() => onCommandPalette?.()}>
          {t('mainMenu.searchCommands')}
        </MainMenu.Item>
        <MainMenu.Item icon={<MessageSquare />} onClick={() => onChat?.()}>
          {t('mainMenu.aiChat')}
        </MainMenu.Item>
        <MainMenu.Item icon={<BookOpen />} onClick={() => onOpenDashboard?.()}>
          {t('mainMenu.knowledgeHub')}
        </MainMenu.Item>
        <MainMenu.Item icon={<Network />} onClick={() => onGraph?.()}>
          {t('mainMenu.knowledgeGraph')}
        </MainMenu.Item>
        <MainMenu.Item icon={<CalendarDays />} onClick={() => onDailyNote?.()}>
          {t('mainMenu.dailyNote')}
        </MainMenu.Item>
        <MainMenu.Item icon={<PenLine />} onClick={() => onNewCanvas?.()}>
          {t('mainMenu.newDrawing')}
        </MainMenu.Item>
        <MainMenu.Item icon={<FileText />} onClick={() => onNewDocument?.()}>
          {t('mainMenu.newDocument')}
        </MainMenu.Item>
      </MainMenu.Group>

      <MainMenu.Group title={t('mainMenu.view')}>
        <MainMenu.Item
          icon={<Grid3X3 />}
          onClick={handleToggleGrid}
        >
          {t('mainMenu.toggleGrid')}
        </MainMenu.Item>
      </MainMenu.Group>

      <MainMenu.Separator />
      
      <MainMenu.Item
          icon={<User />}
          onClick={handleAccountClick}
        >
          {t('mainMenu.account')}
        </MainMenu.Item>
      
      <MainMenu.Item
          icon={<Settings />}
          onClick={handleSettingsClick}
        >
          {t('mainMenu.settings')}
        </MainMenu.Item>
      
      <MainMenu.Item
          icon={<LogOut />}
          onClick={handleLogout}
          disabled={isLoggingOut} // Disable button while logout is in progress
        >
          {isLoggingOut ? t('mainMenu.loggingOut') : t('mainMenu.logout')}
        </MainMenu.Item>
      
    </MainMenu>
    </>
  );
};
