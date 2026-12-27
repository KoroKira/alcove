import { useIsPhone } from '../hooks/useIsPhone';
import React, { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../api/client';
import './McpConnections.scss';
import { Select } from './primitives';
import {
  EMPTY_BUDGET_INPUTS, KeyBudgetEditor, KeyBudgetFields, KeyBudgetGauge,
  parseBudgetInputs, setBudgetValues, type KeyBudgetInputs, type KeyBudgetUsage, type KeyBudgetValues,
} from './KeyBudgets';
import { DelegateForm, DelegationChainLine } from './AgentDelegation';

interface McpKey extends KeyBudgetUsage {
  public_id: string;
  name: string;
  scopes: string[];
  expires_at: string | null;
  revoked_at: string | null;
  workspace_id?: string | null;
  require_approval?: boolean;
  // #275 delegation mandate link.
  allow_delegation?: boolean;
  delegation_depth?: number;
  delegated_from_public_id?: string | null;
}

interface WorkspaceOption {
  id: string;
  name: string;
  role: string;
}

interface McpConnectionResponse {
  endpoint: string;
  oauth?: { enabled?: boolean };
}

interface McpKeysResponse {
  keys?: McpKey[];
}

interface McpCreateKeyResponse {
  token: string;
  key: McpKey;
}

async function withFallback<T>(promise: Promise<T>, fallback: string): Promise<T> {
  try {
    return await promise;
  } catch (cause) {
    if (cause instanceof ApiError && typeof cause.detail === 'string') throw new Error(cause.detail);
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
    throw new Error(fallback);
  }
}

export default function McpConnections() {
  const { t, i18n } = useTranslation();
  const id = useId();
  const isPhone = useIsPhone();
  const [endpoint, setEndpoint] = useState('');
  const [oauthReady, setOauthReady] = useState(false);
  const [keys, setKeys] = useState<McpKey[]>([]);
  const [loading, setLoading] = useState(true);
  const [ready, setReady] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [name, setName] = useState('');
  const [allowWrite, setAllowWrite] = useState(false);
  const [requireApproval, setRequireApproval] = useState(false);
  const [allowDelegation, setAllowDelegation] = useState(false);
  const [delegateFor, setDelegateFor] = useState<string | null>(null);
  const [expiresDays, setExpiresDays] = useState('90');
  const [workspaces, setWorkspaces] = useState<WorkspaceOption[]>([]);
  const [workspaceId, setWorkspaceId] = useState('');
  const [budgetInputs, setBudgetInputs] = useState<KeyBudgetInputs>(EMPTY_BUDGET_INPUTS);
  const [token, setToken] = useState('');
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const tokenRef = useRef<HTMLInputElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  const cancelRevokeRef = useRef<HTMLButtonElement>(null);
  const connectionsTitleRef = useRef<HTMLHeadingElement>(null);
  const revokeButtons = useRef(new Map<string, HTMLButtonElement>());

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setReady(false);
    setError('');
    Promise.all([
      withFallback(api.get<McpConnectionResponse>('/api/mcp/connection', { signal: controller.signal }), t('mcpConnections.connectionUnavailable')),
      withFallback(api.get<McpKeysResponse>('/api/mcp/keys', { signal: controller.signal }), t('mcpConnections.loadFailed')),
      // Workspace binding options (#62 strict): best-effort, an
      // unavailable list only hides the selector, never the keys.
      api.get<{ workspaces?: WorkspaceOption[] }>('/api/workspaces', { signal: controller.signal })
        .catch(() => ({ workspaces: [] as WorkspaceOption[] })),
    ]).then(([connection, result, workspaceResult]) => {
      if (controller.signal.aborted) return;
      setEndpoint(connection.endpoint);
      setOauthReady(connection.oauth?.enabled === true);
      setKeys(Array.isArray(result.keys) ? result.keys : []);
      setWorkspaces(Array.isArray(workspaceResult.workspaces) ? workspaceResult.workspaces : []);
      setReady(true);
      if (loadAttempt > 0) window.setTimeout(() => nameRef.current?.focus(), 0);
    }).catch(cause => {
      if (!controller.signal.aborted) setError(cause.message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [loadAttempt]);

  useEffect(() => {
    if (confirmRevoke) cancelRevokeRef.current?.focus();
  }, [confirmRevoke]);

  const cancelRevoke = () => {
    const publicId = confirmRevoke;
    setConfirmRevoke(null);
    window.setTimeout(() => { if (publicId) revokeButtons.current.get(publicId)?.focus(); }, 0);
  };

  const acknowledgeToken = () => {
    setToken('');
    setVisible(false);
    setMessage(t('mcpConnections.tokenAcknowledged'));
    window.setTimeout(() => nameRef.current?.focus(), 0);
  };

  const copy = async (value: string, successMessage: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setMessage(successMessage);
      setError('');
    } catch {
      setError(t('mcpConnections.copyFailed'));
    }
  };

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !name.trim()) return;
    const budgets = parseBudgetInputs(budgetInputs);
    if (!budgets) { setError(t('keyBudgets.invalid')); return; }
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await withFallback(api.post<McpCreateKeyResponse>('/api/mcp/keys', {
        body: {
          name: name.trim(), allow_write: allowWrite, expires_days: Number(expiresDays),
          require_approval: requireApproval,
          allow_delegation: allowDelegation,
          // #62 strict: bind the key to one workspace when picked;
          // absent = unbound legacy behaviour.
          ...(workspaceId ? { workspace_id: workspaceId } : {}),
          // #262: omitted ceiling = unlimited.
          ...setBudgetValues(budgets),
        },
      }), t('mcpConnections.createFailedRetry'));
      setToken(result.token); setVisible(false);
      setKeys(previous => [result.key, ...previous]);
      setName(''); setAllowWrite(false); setRequireApproval(false); setAllowDelegation(false); setBudgetInputs(EMPTY_BUDGET_INPUTS);
      setMessage(t('mcpConnections.created'));
      window.setTimeout(() => tokenRef.current?.focus(), 0);
    } catch (cause) { setError(cause instanceof Error ? cause.message : t('mcpConnections.createFailed')); }
    finally { setBusy(false); }
  };

  const revoke = async (key: McpKey) => {
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await withFallback(
        api.post<{ cascade_count?: number }>(`/api/mcp/keys/${encodeURIComponent(key.public_id)}/revoke`),
        t('mcpConnections.revokeFailed'));
      const now = new Date().toISOString();
      setKeys(previous => {
        // #275: descendants of the revoked key die with it.
        const dead = new Set([key.public_id]);
        let grew = true;
        while (grew) {
          grew = false;
          for (const row of previous) {
            if (row.delegated_from_public_id && dead.has(row.delegated_from_public_id)
                && !dead.has(row.public_id)) {
              dead.add(row.public_id); grew = true;
            }
          }
        }
        return previous.map(row => dead.has(row.public_id) && !row.revoked_at
          ? { ...row, revoked_at: now } : row);
      });
      const cascadeCount = result.cascade_count ?? 0;
      connectionsTitleRef.current?.focus();
      setConfirmRevoke(null);
      setMessage(cascadeCount
        ? `${t('mcpConnections.revokedMessage', { name: key.name })} ${t('agentDelegation.delegatesCount', { count: cascadeCount })}`
        : t('mcpConnections.revokedMessage', { name: key.name }));
    } catch (cause) { setError(cause instanceof Error ? cause.message : t('mcpConnections.revokeFailed')); }
    finally { setBusy(false); }
  };

  const toggleApproval = async (key: McpKey, requireApproval: boolean) => {
    try {
      const result = await withFallback(
        api.patch<{ key: McpKey }>(`/api/mcp/keys/${encodeURIComponent(key.public_id)}/approval`, { body: { require_approval: requireApproval } }),
        t('agentApprovals.toggleFailed'),
      );
      setKeys(previous => previous.map(row => row.public_id === key.public_id ? result.key : row));
      setMessage(t(requireApproval ? 'agentApprovals.enabledMessage' : 'agentApprovals.disabledMessage'));
      setError('');
    } catch (cause) { setError(cause instanceof Error ? cause.message : t('agentApprovals.toggleFailed')); }
  };

  const toggleDelegation = async (key: McpKey, allow: boolean) => {
    try {
      const result = await withFallback(
        api.patch<{ key: McpKey }>(`/api/mcp/keys/${encodeURIComponent(key.public_id)}/delegation`, { body: { allow_delegation: allow } }),
        t('agentDelegation.toggleFailed'),
      );
      setKeys(previous => previous.map(row => row.public_id === key.public_id
        ? { ...result.key, delegated_from_public_id: row.delegated_from_public_id ?? null } : row));
      if (!allow) setDelegateFor(null);
      setMessage(t(allow ? 'agentDelegation.enabledMessage' : 'agentDelegation.disabledMessage'));
      setError('');
    } catch (cause) { setError(cause instanceof Error ? cause.message : t('agentDelegation.toggleFailed')); }
  };

  const createDelegate = async (
    key: McpKey,
    request: { name: string; expiresDays: number; scopes: string[] },
  ) => {
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await withFallback(
        api.post<McpCreateKeyResponse>(
          `/api/mcp/keys/${encodeURIComponent(key.public_id)}/delegate`,
          { body: {
            name: request.name,
            expires_days: request.expiresDays,
            scopes: request.scopes.includes('write') ? ['read', 'write'] : ['read'],
          } }),
        t('agentDelegation.createFailed'),
      );
      setKeys(previous => [result.key, ...previous]);
      setDelegateFor(null);
      setToken(result.token); setVisible(false);
      setMessage(t('agentDelegation.created'));
      window.setTimeout(() => tokenRef.current?.focus(), 0);
    } finally { setBusy(false); }
  };

  const saveBudgets = async (key: McpKey, values: KeyBudgetValues) => {
    const result = await withFallback(
      api.patch<{ key: McpKey }>(`/api/mcp/keys/${encodeURIComponent(key.public_id)}/budgets`, { body: values }),
      t('keyBudgets.saveFailed'),
    );
    setKeys(previous => previous.map(row => row.public_id === key.public_id ? result.key : row));
    setMessage(t('keyBudgets.saved'));
    setError('');
  };

  return <section className="mcp-connections" aria-labelledby={`${id}-title`}>
    <h3 id={`${id}-title`}>{t('mcpConnections.title')}</h3>
    <p>{t('mcpConnections.intro')}</p>
    {loading ? <p role="status">{t('mcpConnections.loading')}</p> : !ready ? <button type="button" onClick={() => setLoadAttempt(attempt => attempt + 1)}>{t('mcpConnections.reload')}</button> : <>
      {endpoint && <>
        <label htmlFor={`${id}-endpoint`}>{t('mcpConnections.endpointLabel')}</label>
        <div className="mcp-connections__row mcp-connections__endpoint">
          {isPhone
            ? <output id={`${id}-endpoint`}>{endpoint}</output>
            : <input id={`${id}-endpoint`} value={endpoint} readOnly />}
          <button type="button" onClick={() => void copy(endpoint, t('mcpConnections.urlCopied'))}>{t('contextMenu.copyUrl')}</button>
        </div>
        <p>{oauthReady ? t('mcpConnections.oauthHint') : t('mcpConnections.keyHint')} <a href="https://github.com/KoroKira/alcove/blob/main/docs/MCP.md" target="_blank" rel="noreferrer">{t('mcpConnections.guideLink')}</a></p>
      </>}
      <form onSubmit={create}>
        <fieldset disabled={busy || Boolean(token)}>
          <legend>{t('mcpConnections.newKey')}</legend>
          <label htmlFor={`${id}-name`}>{t('mcpConnections.nameLabel')}</label>
          <input ref={nameRef} id={`${id}-name`} value={name} onChange={e => setName(e.target.value)} maxLength={120} required placeholder={t('mcpConnections.namePlaceholder')} />
          <label htmlFor={`${id}-expiry`}>{t('mcpConnections.expiryLabel')}</label>
          <Select id={`${id}-expiry`} value={expiresDays} onChange={setExpiresDays} options={[
            { value: '7', label: t('mcpConnections.expiryDays', { count: 7 }) },
            { value: '30', label: t('mcpConnections.expiryDays', { count: 30 }) },
            { value: '90', label: t('mcpConnections.expiryDays', { count: 90 }) },
            { value: '365', label: t('mcpConnections.expiryOneYear') },
          ]} />
          {workspaces.length > 0 && <>
            <label htmlFor={`${id}-workspace`}>{t('mcpConnections.workspaceLabel')}</label>
            <Select id={`${id}-workspace`} value={workspaceId} onChange={setWorkspaceId} options={[
              { value: '', label: t('mcpConnections.workspaceAll') },
              ...workspaces.map(ws => ({ value: ws.id, label: ws.name })),
            ]} />
            <p>{t('mcpConnections.workspaceHint')}</p>
          </>}
          <KeyBudgetFields idPrefix={`${id}-budget`} inputs={budgetInputs} onChange={setBudgetInputs} disabled={busy} />
          <p>{t('mcpConnections.readIncluded')}</p>
          <label className="mcp-connections__checkbox"><input type="checkbox" checked={allowWrite} onChange={e => setAllowWrite(e.target.checked)} />{t('mcpConnections.allowWrite')}</label>
          <label className="mcp-connections__checkbox"><input type="checkbox" checked={requireApproval} onChange={e => setRequireApproval(e.target.checked)} />{t('agentApprovals.requireApproval')}</label>
          <p>{t('agentApprovals.requireApprovalHint')}</p>
          <label className="mcp-connections__checkbox"><input type="checkbox" checked={allowDelegation} onChange={e => setAllowDelegation(e.target.checked)} />{t('agentDelegation.allowDelegation')}</label>
          <p>{t('agentDelegation.allowDelegationHint')}</p>
          <button type="submit" disabled={!name.trim() || busy || Boolean(token)}>{busy ? t('mcpConnections.busy') : t('mcpConnections.createKey')}</button>
        </fieldset>
      </form>
      {token && <div className="mcp-connections__secret">
        <label htmlFor={`${id}-token`}>{t('mcpConnections.tokenLabel')}</label>
        <input ref={tokenRef} id={`${id}-token`} type={visible ? 'text' : 'password'} value={token} readOnly autoComplete="off" spellCheck={false} />
        <div className="mcp-connections__row">
          <button type="button" aria-pressed={visible} onClick={() => setVisible(value => !value)}>{visible ? t('mcpConnections.hideKey') : t('mcpConnections.showKey')}</button>
          <button type="button" onClick={() => void copy(token, t('mcpConnections.keyCopied'))}>{t('mcpConnections.copyKey')}</button>
          <button type="button" onClick={acknowledgeToken}>{t('mcpConnections.savedKey')}</button>
        </div>
        <p>{t('mcpConnections.tokenWarning')}</p>
      </div>}
      <h4 ref={connectionsTitleRef} tabIndex={-1}>{t('mcpConnections.yourConnections')}</h4>
      {keys.length === 0 && <p>{t('mcpConnections.noKeys')}</p>}
      <ul>{keys.map(key => <li key={key.public_id} style={key.delegation_depth ? { marginLeft: `${Math.min(key.delegation_depth, 3) * 1.25}rem` } : undefined}>
        <strong>{key.name}</strong>
        {key.delegated_from_public_id && <DelegationChainLine
          parentName={keys.find(row => row.public_id === key.delegated_from_public_id)?.name ?? key.delegated_from_public_id}
          depth={key.delegation_depth ?? 1} />} — {key.scopes.includes('write') ? t('mcpConnections.scopeWrite') : t('mcpConnections.scopeReadOnly')}
        {key.workspace_id && <span> {t('mcpConnections.boundWorkspace', {
          name: workspaces.find(ws => ws.id === key.workspace_id)?.name ?? key.workspace_id,
        })}</span>}
        <span> {key.revoked_at ? t('mcpConnections.revoked') : key.expires_at ? t('mcpConnections.expiresOn', { date: new Date(key.expires_at).toLocaleDateString(i18n.language) }) : t('mcpConnections.noExpiry')}</span>
        {!key.revoked_at && key.scopes.includes('write') && (
          <label className="mcp-connections__checkbox">
            <input type="checkbox" checked={Boolean(key.require_approval)} disabled={busy}
              onChange={e => void toggleApproval(key, e.target.checked)} />
            {t('agentApprovals.requireApproval')}
          </label>
        )}
        {!key.revoked_at && (
          <label className="mcp-connections__checkbox">
            <input type="checkbox" checked={Boolean(key.allow_delegation)} disabled={busy}
              onChange={e => void toggleDelegation(key, e.target.checked)} />
            {t('agentDelegation.allowDelegation')}
          </label>
        )}
        {!key.revoked_at && key.allow_delegation && delegateFor !== key.public_id && (
          <button type="button" disabled={busy || Boolean(token)}
            onClick={() => setDelegateFor(key.public_id)}>
            {t('agentDelegation.delegate')}
          </button>
        )}
        {!key.revoked_at && delegateFor === key.public_id && (
          <DelegateForm
            scopeChoices={key.scopes.includes('write')
              ? [{ value: 'write', label: t('agentDelegation.delegateWrite') }]
              : []}
            initialScopes={key.scopes.includes('write') ? ['write'] : []}
            requireScope={false}
            busy={busy}
            onSubmit={request => createDelegate(key, request)}
            onCancel={() => setDelegateFor(null)}
          />
        )}
        {!key.revoked_at && <>
          <KeyBudgetGauge usage={key} />
          <KeyBudgetEditor usage={key} disabled={busy} onSave={values => saveBudgets(key, values)} />
        </>}
        {!key.revoked_at && (confirmRevoke === key.public_id ? <div className="mcp-connections__row" role="group" aria-label={t('mcpConnections.revoke', { name: key.name })} onKeyDown={event => {
          if (event.key === 'Escape' && !busy) {
            event.preventDefault(); event.stopPropagation(); cancelRevoke();
          }
        }}>
          <span>{t('mcpConnections.revokeWarning', { name: key.name })}</span>
          <button type="button" disabled={busy} onClick={() => void revoke(key)}>{t('mcpConnections.confirmRevoke', { name: key.name })}</button>
          <button ref={cancelRevokeRef} type="button" disabled={busy} onClick={cancelRevoke}>{t('sidebar.bulkCancel')}</button>
        </div> : <button ref={button => {
          if (button) revokeButtons.current.set(key.public_id, button);
          else revokeButtons.current.delete(key.public_id);
        }} type="button" disabled={busy} onClick={() => setConfirmRevoke(key.public_id)}>{t('mcpConnections.revoke', { name: key.name })}</button>)}
      </li>)}</ul>
    </>}
    {error && <p role="alert">{error}</p>}
    {message && <p role="status" aria-live="polite">{message}</p>}
  </section>;
}
