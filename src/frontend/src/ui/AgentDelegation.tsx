import React, { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Select } from './primitives';
import './AgentDelegation.scss';

/**
 * #275 traceable delegation, shared by MCP connections and API tokens.
 * A delegate lives inside its mandant's mandate: the form only ever
 * offers a subset of the parent scopes, a bounded expiry, and the
 * budgets/workspace/approval mode are inherited server-side.
 */

export interface DelegateScopeChoice {
  value: string;
  label: string;
}

export function DelegationChainLine({
  parentName, depth,
}: { parentName: string; depth: number }) {
  const { t } = useTranslation();
  return (
    <span className="agent-delegation__chain">
      {t('agentDelegation.delegatedFrom', { name: parentName, depth })}
    </span>
  );
}

export function DelegateForm({
  scopeChoices,
  initialScopes,
  requireScope = true,
  busy,
  onSubmit,
  onCancel,
}: {
  scopeChoices: DelegateScopeChoice[];
  initialScopes: string[];
  requireScope?: boolean;
  busy: boolean;
  onSubmit: (request: {
    name: string; expiresDays: number; scopes: string[];
  }) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [name, setName] = useState('');
  const [expiresDays, setExpiresDays] = useState('30');
  const [scopes, setScopes] = useState<string[]>(initialScopes);
  const [error, setError] = useState('');

  const toggleScope = (value: string) => {
    setScopes(previous => previous.includes(value)
      ? previous.filter(entry => entry !== value)
      : [...previous, value]);
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !name.trim()) return;
    if (requireScope && scopes.length === 0) {
      setError(t('agentDelegation.delegateScopes'));
      return;
    }
    setError('');
    try {
      await onSubmit({
        name: name.trim(), expiresDays: Number(expiresDays), scopes,
      });
    } catch (cause) {
      setError(cause instanceof Error && cause.message
        ? cause.message : t('agentDelegation.createFailed'));
    }
  };

  return (
    <form className="agent-delegation__form" onSubmit={submit}>
      <label htmlFor={`${id}-name`}>{t('agentDelegation.delegateName')}</label>
      <input
        id={`${id}-name`}
        value={name}
        onChange={event => setName(event.target.value)}
        maxLength={120}
        required
        placeholder={t('agentDelegation.delegateNamePlaceholder')}
        disabled={busy}
      />
      <label htmlFor={`${id}-expiry`}>{t('agentDelegation.delegateExpiry')}</label>
      <Select
        id={`${id}-expiry`}
        value={expiresDays}
        onChange={setExpiresDays}
        options={[
          { value: '7', label: t('mcpConnections.expiryDays', { count: 7 }) },
          { value: '30', label: t('mcpConnections.expiryDays', { count: 30 }) },
          { value: '90', label: t('mcpConnections.expiryDays', { count: 90 }) },
        ]}
      />
      {scopeChoices.length > 0 && (
        <fieldset className="agent-delegation__scopes" disabled={busy}>
          <legend>{t('agentDelegation.delegateScopes')}</legend>
          {scopeChoices.map(choice => (
            <label key={choice.value} className="agent-delegation__checkbox">
              <input
                type="checkbox"
                checked={scopes.includes(choice.value)}
                onChange={() => toggleScope(choice.value)}
              />
              <span>{choice.label}</span>
            </label>
          ))}
        </fieldset>
      )}
      <p className="agent-delegation__hint">{t('agentDelegation.delegateHint')}</p>
      {error && <p role="alert">{error}</p>}
      <div className="agent-delegation__row">
        <button type="submit" disabled={busy || !name.trim()}>
          {t('agentDelegation.createDelegate')}
        </button>
        <button type="button" disabled={busy} onClick={onCancel}>
          {t('agentDelegation.cancel')}
        </button>
      </div>
    </form>
  );
}
