import React, { useState, useCallback, useEffect, useId } from "react";
import { useTranslation } from "react-i18next";
import { Dialog } from "./primitives";
import { Range } from "./Range";
import ApiTokens from "./ApiTokens";
import AgentJournal from "./AgentJournal";
import AgentApprovals from "./AgentApprovals";
import InvitationsAdmin from "./InvitationsAdmin";
import RestoreArchive from "./RestoreArchive";
import AccountErasure from "./AccountErasure";
import AboutAlcove from "./AboutAlcove";
import ThemeImportPanel from "./ThemeImportPanel";
import CreationFunnelPanel from "./CreationFunnelPanel";
import CmdNDirectSetting from "./CmdNDirectSetting";
import { Button } from "./primitives";
import { applyTheme, getTheme, loadSavedTheme, type Theme } from "../themes";
import { downloadTheme } from "../themes/community";
import { UserSettings } from "./types";
import { DEFAULT_SETTINGS } from "../constants";
import type { ExcalidrawImperativeAPI } from "@atyrode/excalidraw/types";
import { LANGUAGES, normalizeLang, setLanguage, type LangCode } from "../i18n";

import "./SettingsDialog.scss";

interface SettingsDialogProps {
  excalidrawAPI?: ExcalidrawImperativeAPI | null;
  onClose?: () => void;
}

const SettingsDialog: React.FC<SettingsDialogProps> = ({
  excalidrawAPI,
  onClose,
}) => {
  const { t, i18n } = useTranslation();
  const embedLockId = useId();
  const languageId = useId();
  const currentLanguage = normalizeLang(i18n.language) ?? "fr";
  const [modalIsShown, setModalIsShown] = useState(true);
  const [settings, setSettings] = useState<UserSettings>(DEFAULT_SETTINGS);
  const [currentTheme, setCurrentTheme] = useState<Theme>(loadSavedTheme);

  // Get current settings from excalidrawAPI when component mounts
  useEffect(() => {
    if (excalidrawAPI) {
      const appState = excalidrawAPI.getAppState();
      const userSettings = appState?.pad?.userSettings || {};
      setSettings({
        ...DEFAULT_SETTINGS,
        ...userSettings
      });
    }
  }, [excalidrawAPI]);

  const handleClose = useCallback(() => {
    setModalIsShown(false);
    if (onClose) {
      onClose();
    }
  }, [onClose]);

  /**
   * Updates a specific setting and syncs it with the excalidraw app state
   * @param key The setting key to update
   * @param value The new value for the setting
   */
  const updateSetting = <K extends keyof UserSettings>(key: K, value: UserSettings[K]) => {
    if (!excalidrawAPI) return;

    const newSettings = {
      ...settings,
      [key]: value
    };
    
    setSettings(newSettings);
    
    // Update the appState
    const appState = excalidrawAPI.getAppState();
    const updatedAppState = {
      ...appState,
      pad: {
        ...appState.pad,
        userSettings: newSettings
      }
    };
    
    excalidrawAPI.updateScene({
      appState: updatedAppState
    });
  };

  // Dialog content
  const dialogContent = (
    <div className="settings-dialog__content">
      {/* The embed lock lives in canvas app state; opened from the
          dashboard before any canvas mounted, the slider would be a dead
          control, so the section only shows with a canvas. Theme, API
          tokens, invitations and archive restore work everywhere. */}
      {excalidrawAPI && (
      <div className="settings-dialog__section">
        <h3 className="settings-dialog__section-title">{t('settings.embed')}</h3>
        <div className="settings-dialog__setting">
          <label className="settings-dialog__label" htmlFor={embedLockId}>
            {t('settings.embedLockTime', { ms: settings.embedLockDebounceTime })}
          </label>
          <div className="settings-dialog__range-container">
          <Range
            id={embedLockId}
            value={Math.round(((settings.embedLockDebounceTime || 350) - 150) / 4850 * 100)}
            onChange={(value) => updateSetting(
              'embedLockDebounceTime',
              // Map 0-100 range to 150-5000ms, rounded to nearest multiple of 50
              Math.round((150 + (value / 100) * 4850) / 50) * 50
            )}
            min={0}
            max={100}
            step={1}
            minLabel="150ms"
            maxLabel="5000ms"
            showValueBubble={false}
          />
          </div>
        </div>
      </div>
      )}
      <div className="settings-dialog__section">
        <h3 className="settings-dialog__section-title">{t('settings.language')}</h3>
        <p className="settings-dialog__hint">{t('settings.languageHint')}</p>
        <label className="settings-dialog__label" htmlFor={languageId}>
          {t('settings.language')}
        </label>
        <select
          id={languageId}
          className="settings-dialog__select"
          value={currentLanguage}
          onChange={(event) => { void setLanguage(event.target.value as LangCode); }}
        >
          {(Object.entries(LANGUAGES) as [LangCode, { label: string; shortCode: string }][]).map(([code, { label, shortCode }]) => (
            <option key={code} value={code} lang={code}>
              {label} ({shortCode})
            </option>
          ))}
        </select>
      </div>
      <div className="settings-dialog__section">
        <h3 className="settings-dialog__section-title">{t('settings.theme')}</h3>
        <p className="settings-dialog__hint">{t('settings.themeHint')}</p>
        <ThemeImportPanel onImported={setCurrentTheme} />
        <div className="settings-dialog__theme-actions">
          <Button variant="ghost" size="sm" onClick={() => downloadTheme(currentTheme)}>
            {t('themePicker.export')}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              const brand = getTheme(currentTheme.dark ? 'pad-dark' : 'pad-light');
              applyTheme(brand);
              setCurrentTheme(brand);
            }}
          >
            {t('themePicker.resetBrand')}
          </Button>
        </div>
      </div>
      <div className="settings-dialog__section">
        <CmdNDirectSetting />
      </div>
      <div className="settings-dialog__section">
        <CreationFunnelPanel />
      </div>
      <div className="settings-dialog__section">
        <AgentApprovals />
        <ApiTokens />
        <AgentJournal />
        <InvitationsAdmin />
        <RestoreArchive />
        <AccountErasure />
      </div>
      <AboutAlcove />
    </div>
  );

  return (
    <Dialog open={modalIsShown} onClose={handleClose} title={t('settings.title')}>
      {dialogContent}
    </Dialog>
  );
};

export default SettingsDialog;
