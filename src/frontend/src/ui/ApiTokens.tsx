import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { apiV1, type ApiToken, type ApiTokenScope } from '../api/client';
import { Badge, Button, Dialog, EmptyState, Input, Select, useConfirm, useToast } from './primitives';
import './ApiTokens.scss';
import {
  EMPTY_BUDGET_INPUTS, KeyBudgetEditor, KeyBudgetFields, KeyBudgetGauge,
  parseBudgetInputs, setBudgetValues, type KeyBudgetInputs, type KeyBudgetValues,
} from './KeyBudgets';
import { DelegateForm, DelegationChainLine } from './AgentDelegation';

/** Scopes accepted by POST /api/v1/tokens (backend ALL_EXTERNAL_SCOPES). */
const SCOPES: Array<{ value: ApiTokenScope; labelKey: string }> = [
  { value: 'me:read', labelKey: 'apiTokens.scopeMeRead' },
  { value: 'pads:read', labelKey: 'apiTokens.scopePadsRead' },
  { value: 'pads:write', labelKey: 'apiTokens.scopePadsWrite' },
  { value: 'pads:share', labelKey: 'apiTokens.scopePadsShare' },
  { value: 'search:read', labelKey: 'apiTokens.scopeSearchRead' },
  { value: 'capture:write', labelKey: 'apiTokens.scopeCaptureWrite' },
];

const scopeLabelKey = (scope: string): string =>
  SCOPES.find(entry => entry.value === scope)?.labelKey ?? scope;

export default function ApiTokens() {
  const { t, i18n } = useTranslation();
  const { toast } = useToast();
  const confirm = useConfirm();
  const id = useId();
  const [tokens, setTokens] = useState<ApiToken[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [name, setName] = useState('');
  const [selectedScopes, setSelectedScopes] = useState<ApiTokenScope[]>(['pads:read']);
  const [expiresDays, setExpiresDays] = useState('90');
  const [budgetInputs, setBudgetInputs] = useState<KeyBudgetInputs>(EMPTY_BUDGET_INPUTS);
  const [requireApproval, setRequireApproval] = useState(false);
  const [allowDelegation, setAllowDelegation] = useState(false);
  const [delegateFor, setDelegateFor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  // The raw secret exists only here, between creation and dialog close.
  const [secret, setSecret] = useState('');
  const [secretVisible, setSecretVisible] = useState(false);
  // Row to focus once a revocation lands (#33): the revoked row stays
  // listed but loses its controls, so focus moves to the next row
  // (the previous one when the last row is revoked) instead of being
  // dropped on body. The state update unmounts the button, hence the
  // pending ref + effect.
  const pendingFocusRef = useRef<number | null>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    pendingFocusRef.current = null;
    const rows = listRef.current?.querySelectorAll<HTMLElement>('.api-tokens__item');
    if (rows && rows.length > 0) rows[Math.min(pending, rows.length - 1)]?.focus();
  }, [tokens]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError('');
    apiV1.listTokens({ signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setTokens(result); })
      .catch(cause => {
        if (!controller.signal.aborted) {
          setLoadError(cause instanceof Error && cause.message ? cause.message : t('apiTokens.loadFailed'));
        }
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
    // t is stable enough for this load; reloads are driven by loadAttempt.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadAttempt]);

  const formatDate = useCallback(
    (value: string) => new Date(value).toLocaleDateString(i18n.language),
    [i18n.language],
  );

  const toggleScope = (scope: ApiTokenScope) => {
    setSelectedScopes(previous =>
      previous.includes(scope) ? previous.filter(entry => entry !== scope) : [...previous, scope],
    );
  };

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !name.trim()) return;
    if (selectedScopes.length === 0) {
      setFormError(t('apiTokens.scopesRequired'));
      return;
    }
    const budgets = parseBudgetInputs(budgetInputs);
    if (!budgets) {
      setFormError(t('keyBudgets.invalid'));
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      const created = await apiV1.createToken({
        name: name.trim(),
        scopes: selectedScopes,
        expires_in_days: Number(expiresDays),
        require_approval: requireApproval,
        allow_delegation: allowDelegation,
        ...setBudgetValues(budgets),
      });
      const { token: rawSecret, ...token } = created;
      setTokens(previous => [token, ...previous]);
      setName('');
      setRequireApproval(false);
      setAllowDelegation(false);
      setBudgetInputs(EMPTY_BUDGET_INPUTS);
      setSecret(rawSecret);
      setSecretVisible(false);
      toast({ message: t('apiTokens.created'), tone: 'success' });
    } catch (cause) {
      setFormError(cause instanceof Error && cause.message ? cause.message : t('apiTokens.createFailed'));
    } finally {
      setBusy(false);
    }
  };

  const closeSecret = () => {
    setSecret('');
    setSecretVisible(false);
  };

  const copySecret = async () => {
    try {
      await navigator.clipboard.writeText(secret);
      toast({ message: t('apiTokens.copied'), tone: 'success' });
    } catch {
      toast({ message: t('apiTokens.copyFailed'), tone: 'error' });
    }
  };

  const revoke = async (token: ApiToken) => {
    const confirmed = await confirm({
      title: t('apiTokens.revokeTitle', { name: token.name }),
      message: t('apiTokens.revokeMessage'),
      confirmLabel: t('apiTokens.revokeConfirm'),
      danger: true,
    });
    if (!confirmed) return;
    setBusy(true);
    try {
      await apiV1.revokeToken(token.id);
      const at = tokens.findIndex(row => row.id === token.id);
      pendingFocusRef.current = at >= 0 && at < tokens.length - 1
        ? at + 1
        : Math.max(0, at - 1);
      const now = new Date().toISOString();
      setTokens(previous => {
        // #275: delegates die with their mandant (cascade).
        const dead = new Set([token.id]);
        let grew = true;
        while (grew) {
          grew = false;
          for (const row of previous) {
            if (row.delegated_from_id && dead.has(row.delegated_from_id)
                && !dead.has(row.id)) {
              dead.add(row.id); grew = true;
            }
          }
        }
        return previous.map(row => dead.has(row.id) && !row.revoked_at
          ? { ...row, revoked_at: now } : row);
      });
      toast({ message: t('apiTokens.revokedMessage', { name: token.name }), tone: 'success' });
    } catch (cause) {
      toast({
        message: cause instanceof Error && cause.message ? cause.message : t('apiTokens.revokeFailed'),
        tone: 'error',
      });
    } finally {
      setBusy(false);
    }
  };

  const toggleApproval = async (token: ApiToken, requireApproval: boolean) => {
    try {
      const updated = await apiV1.updateTokenApproval(token.id, requireApproval);
      setTokens(previous => previous.map(row => row.id === token.id ? updated : row));
      toast({
        message: t(requireApproval ? 'agentApprovals.enabledMessage' : 'agentApprovals.disabledMessage'),
        tone: 'success',
      });
    } catch (cause) {
      toast({
        message: cause instanceof Error && cause.message ? cause.message : t('agentApprovals.toggleFailed'),
        tone: 'error',
      });
    }
  };

  const toggleDelegation = async (token: ApiToken, allow: boolean) => {
    try {
      const updated = await apiV1.updateTokenDelegation(token.id, allow);
      setTokens(previous => previous.map(row => row.id === token.id ? updated : row));
      if (!allow) setDelegateFor(null);
      toast({
        message: t(allow ? 'agentDelegation.enabledMessage' : 'agentDelegation.disabledMessage'),
        tone: 'success',
      });
    } catch (cause) {
      toast({
        message: cause instanceof Error && cause.message ? cause.message : t('agentDelegation.toggleFailed'),
        tone: 'error',
      });
    }
  };

  const createDelegate = async (
    token: ApiToken,
    request: { name: string; expiresDays: number; scopes: string[] },
  ) => {
    setBusy(true);
    try {
      const created = await apiV1.delegateToken(token.id, {
        name: request.name,
        scopes: request.scopes,
        expires_in_days: request.expiresDays,
      });
      const { token: rawSecret, ...delegate } = created;
      setTokens(previous => [delegate, ...previous]);
      setDelegateFor(null);
      setSecret(rawSecret);
      setSecretVisible(false);
      toast({ message: t('agentDelegation.created'), tone: 'success' });
    } finally {
      setBusy(false);
    }
  };

  const saveBudgets = async (token: ApiToken, values: KeyBudgetValues) => {
    const updated = await apiV1.updateTokenBudgets(token.id, values);
    setTokens(previous => previous.map(row => row.id === token.id ? updated : row));
    toast({ message: t('keyBudgets.saved'), tone: 'success' });
  };

  /* ── keyboard navigation between rows (#33) ──
     Every row was Tab-only (several controls per row) and arrows
     were inert. Up/Down walk the rows, Home/End go to the ends,
     no wrap-around. Focus only: Enter/Space keep activating the
     focused control, Tab from a focused row reaches its actions.
     Arrows inside form fields and selects stay theirs. */
  const onListKeyDown = (event: React.KeyboardEvent<HTMLUListElement>) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement;
    if (target.closest('.ap-select, input, textarea, select, [contenteditable="true"]')) return;
    const current = target.closest<HTMLElement>('.api-tokens__item');
    if (!current) return;
    const rows = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>('.api-tokens__item'),
    );
    const at = rows.indexOf(current);
    if (at < 0) return;
    const next = event.key === 'Home'
      ? rows[0]
      : event.key === 'End'
        ? rows.at(-1)
        : rows[at + (event.key === 'ArrowDown' ? 1 : -1)];
    event.preventDefault();
    next?.focus();
  };

  const statusOf = (token: ApiToken): { label: string; tone: 'danger' | 'warning' | 'success' } => {
    if (token.revoked_at) return { label: t('apiTokens.revoked'), tone: 'danger' };
    if (new Date(token.expires_at).getTime() <= Date.now()) return { label: t('apiTokens.expired'), tone: 'warning' };
    return { label: t('apiTokens.active'), tone: 'success' };
  };

  return (
    <section className="api-tokens" aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`} className="settings-dialog__section-title">{t('apiTokens.title')}</h3>
      <p className="api-tokens__intro">{t('apiTokens.intro')}</p>

      {loading ? (
        <p role="status">{t('apiTokens.loading')}</p>
      ) : loadError ? (
        <div>
          <p role="alert">{loadError}</p>
          <Button variant="ghost" onClick={() => setLoadAttempt(attempt => attempt + 1)}>
            {t('apiTokens.reload')}
          </Button>
        </div>
      ) : (
        <>
          <form onSubmit={create} className="api-tokens__form">
            <Input
              id={`${id}-name`}
              label={t('apiTokens.nameLabel')}
              value={name}
              onChange={event => setName(event.target.value)}
              maxLength={120}
              required
              placeholder={t('apiTokens.namePlaceholder')}
              disabled={busy}
            />
            <fieldset className="api-tokens__scopes" disabled={busy}>
              <legend>{t('apiTokens.scopesLabel')}</legend>
              {SCOPES.map(scope => (
                <label key={scope.value} className="api-tokens__scope">
                  <input
                    type="checkbox"
                    checked={selectedScopes.includes(scope.value)}
                    onChange={() => toggleScope(scope.value)}
                  />
                  <span>{t(scope.labelKey)} <code>{scope.value}</code></span>
                </label>
              ))}
            </fieldset>
            <Select
              id={`${id}-expiry`}
              label={t('apiTokens.expiryLabel')}
              value={expiresDays}
              onChange={setExpiresDays}
              disabled={busy}
              options={[
                { value: '7', label: t('apiTokens.expiryDays', { count: 7 }) },
                { value: '30', label: t('apiTokens.expiryDays', { count: 30 }) },
                { value: '90', label: t('apiTokens.expiryDays', { count: 90 }) },
                { value: '365', label: t('apiTokens.expiryOneYear') },
              ]}
            />
            <KeyBudgetFields
              idPrefix={`${id}-budget`}
              inputs={budgetInputs}
              onChange={setBudgetInputs}
              disabled={busy}
            />
            <label className="api-tokens__scope">
              <input
                type="checkbox"
                checked={requireApproval}
                onChange={event => setRequireApproval(event.target.checked)}
              />
              <span>{t('agentApprovals.requireApproval')}</span>
            </label>
            <p className="api-tokens__intro">{t('agentApprovals.requireApprovalHint')}</p>
            <label className="api-tokens__scope">
              <input
                type="checkbox"
                checked={allowDelegation}
                onChange={event => setAllowDelegation(event.target.checked)}
              />
              <span>{t('agentDelegation.allowDelegation')}</span>
            </label>
            <p className="api-tokens__intro">{t('agentDelegation.allowDelegationHint')}</p>
            {formError && <p role="alert">{formError}</p>}
            <Button type="submit" loading={busy} disabled={!name.trim() || busy}>
              {busy ? t('apiTokens.creating') : t('apiTokens.create')}
            </Button>
          </form>

          <h4 className="api-tokens__list-title">{t('apiTokens.yourTokens')}</h4>
          {tokens.length === 0 ? (
            <EmptyState title={t('apiTokens.emptyTitle')} description={t('apiTokens.emptyDescription')} />
          ) : (
            <ul ref={listRef} className="api-tokens__list" onKeyDown={onListKeyDown}>
              {tokens.map(token => {
                const status = statusOf(token);
                return (
                  // tabIndex -1: reachable with the arrow keys above, no
                  // extra Tab stop. Tab from a focused row reaches its actions.
                  <li key={token.id} className="api-tokens__item" tabIndex={-1}
                    style={token.delegation_depth
                      ? { marginLeft: `${Math.min(token.delegation_depth, 3) * 1.25}rem` }
                      : undefined}>
                    <div className="api-tokens__item-head">
                      <strong>{token.name}</strong>
                      {token.delegated_from_id && (
                        <DelegationChainLine
                          parentName={tokens.find(row => row.id === token.delegated_from_id)?.name ?? token.delegated_from_id}
                          depth={token.delegation_depth ?? 1}
                        />
                      )}
                      <code>alcove_at_{token.token_prefix}_…</code>
                      <Badge tone={status.tone}>{status.label}</Badge>
                    </div>
                    <div className="api-tokens__badges">
                      {token.scopes.map(scope => (
                        <Badge key={scope} tone="accent">{t(scopeLabelKey(scope))}</Badge>
                      ))}
                    </div>
                    <p className="api-tokens__meta">
                      {token.created_at && <>{t('apiTokens.createdOn', { date: formatDate(token.created_at) })} · </>}
                      {token.last_used_at
                        ? t('apiTokens.lastUsedOn', { date: formatDate(token.last_used_at) })
                        : t('apiTokens.neverUsed')}
                      {' · '}
                      {t('apiTokens.expiresOn', { date: formatDate(token.expires_at) })}
                    </p>
                    {!token.revoked_at && status.tone !== 'warning' && (
                      <>
                        <KeyBudgetGauge usage={token} />
                        <KeyBudgetEditor
                          usage={token}
                          disabled={busy}
                          onSave={values => saveBudgets(token, values)}
                        />
                      </>
                    )}
                    {!token.revoked_at && status.tone !== 'warning' && (
                      <label className="api-tokens__scope">
                        <input
                          type="checkbox"
                          checked={Boolean(token.require_approval)}
                          disabled={busy}
                          onChange={event => void toggleApproval(token, event.target.checked)}
                        />
                        <span>{t('agentApprovals.requireApproval')}</span>
                      </label>
                    )}
                    {!token.revoked_at && status.tone !== 'warning' && (
                      <label className="api-tokens__scope">
                        <input
                          type="checkbox"
                          checked={Boolean(token.allow_delegation)}
                          disabled={busy}
                          onChange={event => void toggleDelegation(token, event.target.checked)}
                        />
                        <span>{t('agentDelegation.allowDelegation')}</span>
                      </label>
                    )}
                    {!token.revoked_at && status.tone !== 'warning'
                      && token.allow_delegation && delegateFor !== token.id && (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busy}
                        onClick={() => setDelegateFor(token.id)}
                      >
                        {t('agentDelegation.delegate')}
                      </Button>
                    )}
                    {!token.revoked_at && delegateFor === token.id && (
                      <DelegateForm
                        scopeChoices={token.scopes.map(scope => ({
                          value: scope,
                          label: `${t(scopeLabelKey(scope))} (${scope})`,
                        }))}
                        initialScopes={[...token.scopes]}
                        busy={busy}
                        onSubmit={request => createDelegate(token, request)}
                        onCancel={() => setDelegateFor(null)}
                      />
                    )}
                    {!token.revoked_at && status.tone !== 'warning' && (
                      <Button
                        variant="danger"
                        size="sm"
                        disabled={busy}
                        onClick={() => void revoke(token)}
                        aria-label={t('apiTokens.revoke', { name: token.name })}
                      >
                        {t('apiTokens.revoke', { name: token.name })}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}

      <Dialog
        open={Boolean(secret)}
        onClose={closeSecret}
        title={t('apiTokens.secretTitle')}
        description={t('apiTokens.secretWarning')}
        footer={(
          <Button onClick={closeSecret}>{t('apiTokens.savedSecret')}</Button>
        )}
      >
        <Input
          id={`${id}-secret`}
          label={t('apiTokens.secretLabel')}
          type={secretVisible ? 'text' : 'password'}
          value={secret}
          readOnly
          autoComplete="off"
          spellCheck={false}
        />
        <div className="api-tokens__secret-actions">
          <Button variant="ghost" aria-pressed={secretVisible} onClick={() => setSecretVisible(value => !value)}>
            {secretVisible ? t('apiTokens.hideSecret') : t('apiTokens.showSecret')}
          </Button>
          <Button variant="ghost" onClick={() => void copySecret()}>
            {t('apiTokens.copySecret')}
          </Button>
        </div>
      </Dialog>
    </section>
  );
}
