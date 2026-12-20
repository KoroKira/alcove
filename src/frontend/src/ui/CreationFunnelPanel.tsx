import React, { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  CREATION_ENTRIES,
  CREATION_TYPES,
  clearCreationFunnel,
  isCreationFunnelEnabled,
  readCreationFunnel,
  setCreationFunnelEnabled,
  type CreationFunnelAggregate,
} from "../lib/creationFunnel";
import { Button } from "./primitives";
import "./CreationFunnelPanel.scss";

/**
 * Funnel local opt-in (#344) dans Paramètres : interrupteur désactivé
 * par défaut, agrégat local par point d'entrée/type, effacement.
 * Rien n'est envoyé : tout reste dans le localStorage de ce navigateur.
 */
const CreationFunnelPanel: React.FC = () => {
  const { t } = useTranslation();
  const toggleId = useId();
  const [enabled, setEnabled] = useState<boolean>(() => isCreationFunnelEnabled());
  const [aggregate, setAggregate] = useState<CreationFunnelAggregate | null>(
    () => readCreationFunnel(),
  );

  const onToggle = (next: boolean) => {
    setCreationFunnelEnabled(next);
    setEnabled(next);
    setAggregate(readCreationFunnel());
  };

  const onClear = () => {
    clearCreationFunnel();
    setAggregate(null);
  };

  const rows = CREATION_ENTRIES
    .map((entry) => ({ entry, row: aggregate?.entries[entry] }))
    .filter(({ row }) => row && (
      row.abandoned > 0
      || CREATION_TYPES.some((type) => (row.created[type] ?? 0) > 0)
    ));

  return (
    <div className="creation-funnel" data-testid="creation-funnel-panel">
      <h3 className="settings-dialog__section-title">{t('settings.funnel.title')}</h3>
      <p className="settings-dialog__hint">{t('settings.funnel.hint')}</p>
      <label className="creation-funnel__toggle" htmlFor={toggleId}>
        <input
          id={toggleId}
          type="checkbox"
          role="switch"
          checked={enabled}
          onChange={(event) => onToggle(event.target.checked)}
        />
        <span className="creation-funnel__switch" aria-hidden="true" />
        <span>{t('settings.funnel.enable')}</span>
      </label>
      {aggregate && rows.length > 0 ? (
        <>
          <p className="settings-dialog__hint">
            {t('settings.funnel.since', { day: aggregate.sinceDay })}
          </p>
          <table className="creation-funnel__table">
            <thead>
              <tr>
                <th scope="col">{t('settings.funnel.entry')}</th>
                <th scope="col">{t('settings.funnel.creations')}</th>
                <th scope="col">{t('settings.funnel.abandoned')}</th>
                <th scope="col">{t('settings.funnel.averageDuration')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ entry, row }) => {
                const total = CREATION_TYPES.reduce(
                  (sum, type) => sum + (row?.created[type] ?? 0), 0,
                );
                const breakdown = CREATION_TYPES
                  .filter((type) => (row?.created[type] ?? 0) > 0)
                  .map((type) => `${t(`settings.funnel.types.${type}`)} ${row?.created[type]}`)
                  .join(' · ');
                const average = row && row.durationCount > 0
                  ? `${(row.durationMsTotal / row.durationCount / 1000).toFixed(1)} s`
                  : '—';
                return (
                  <tr key={entry}>
                    <th scope="row">{t(`settings.funnel.entries.${entry}`)}</th>
                    <td>
                      {total}
                      {breakdown && <span className="creation-funnel__breakdown">{breakdown}</span>}
                    </td>
                    <td>{row?.abandoned ?? 0}</td>
                    <td>{average}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      ) : (
        <p className="settings-dialog__hint">{t('settings.funnel.empty')}</p>
      )}
      {aggregate && (
        <div className="creation-funnel__actions">
          <Button variant="ghost" size="sm" onClick={onClear}>
            {t('settings.funnel.clear')}
          </Button>
        </div>
      )}
    </div>
  );
};

export default CreationFunnelPanel;
