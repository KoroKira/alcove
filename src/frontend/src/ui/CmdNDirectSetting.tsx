import React, { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { isCmdNDirectEnabled, setCmdNDirectEnabled } from "../lib/cmdNDirect";
import "./CmdNDirectSetting.scss";

/**
 * Cmd+N direct par défaut (#347) dans Paramètres, juste avant la
 * mesure locale des gestes de création : interrupteur activé par
 * défaut. Activé, Cmd+N crée un document vierge immédiatement, sans
 * le dialogue « Nouveau document » ; désactivé, Cmd+N rouvre ce
 * dialogue. Les templates restent à portée (bouton Nouvelle note,
 * dashboard, Cmd+K). Préférence locale à cet appareil.
 */
const CmdNDirectSetting: React.FC = () => {
  const { t } = useTranslation();
  const toggleId = useId();
  const hintId = useId();
  const [enabled, setEnabled] = useState<boolean>(() => isCmdNDirectEnabled());

  const onToggle = (next: boolean) => {
    setCmdNDirectEnabled(next);
    setEnabled(next);
  };

  return (
    <div className="cmdn-direct" data-testid="cmdn-direct-setting">
      <h3 className="settings-dialog__section-title">{t('settings.cmdNDirect.title')}</h3>
      <p className="settings-dialog__hint" id={hintId}>{t('settings.cmdNDirect.hint')}</p>
      <label className="cmdn-direct__toggle" htmlFor={toggleId}>
        <input
          id={toggleId}
          type="checkbox"
          role="switch"
          checked={enabled}
          aria-describedby={hintId}
          onChange={(event) => onToggle(event.target.checked)}
        />
        <span className="cmdn-direct__switch" aria-hidden="true" />
        <span>{t('settings.cmdNDirect.enable')}</span>
      </label>
      <p className="settings-dialog__hint">{t('settings.cmdNDirect.templatesHint')}</p>
    </div>
  );
};

export default CmdNDirectSetting;
