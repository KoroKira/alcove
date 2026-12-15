// Alcove Capture — minimal MV3 popup.
//
// Sends the current tab (URL + title + selection when present) to
// POST {instance}/api/v1/capture with a scoped `capture:write` API token.
// The token and instance URL live in chrome.storage.local and are only
// ever sent to the configured instance. Host permission for that origin
// is requested on save (optional_host_permissions), so the extension
// holds no broad host access by default and the fetch is not CORS-bound.

const $ = (id) => document.getElementById(id);
let tab = null;

function setStatus(message, kind = '') {
  const el = $('status');
  el.textContent = message;
  el.className = kind;
}

function normalizeInstance(raw) {
  const value = (raw || '').trim().replace(/\/+$/, '');
  if (!value) return '';
  const withScheme = /^https?:\/\//i.test(value) ? value : `https://${value}`;
  try {
    return new URL(withScheme).origin;
  } catch {
    return '';
  }
}

async function loadSettings() {
  const stored = await chrome.storage.local.get(['instance', 'token']);
  if (stored.instance) $('instance').value = stored.instance;
  if (stored.token) $('token').value = stored.token;
  return stored;
}

async function saveSettings() {
  const instance = normalizeInstance($('instance').value);
  const token = $('token').value.trim();
  if (!instance) {
    setStatus('URL d’instance invalide.', 'error');
    return null;
  }
  // Ask for host access to exactly this origin, at save time (user gesture).
  const granted = await chrome.permissions.request({ origins: [`${instance}/*`] });
  if (!granted) {
    setStatus('Permission refusée pour cette instance : la capture ne pourra pas partir.', 'error');
    return null;
  }
  await chrome.storage.local.set({ instance, token });
  $('instance').value = instance;
  setStatus('Instance enregistrée.', 'ok');
  return { instance, token };
}

async function currentTab() {
  const [active] = await chrome.tabs.query({ active: true, currentWindow: true });
  return active || null;
}

async function pageSelection(tabId) {
  try {
    const [result] = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => String(window.getSelection() || ''),
    });
    return (result && result.result ? result.result : '').trim();
  } catch {
    // chrome:// pages, the Web Store, PDF viewer…: no selection, URL only.
    return '';
  }
}

async function capture() {
  const button = $('capture');
  button.disabled = true;
  try {
    let { instance, token } = await loadSettings();
    instance = normalizeInstance($('instance').value) || instance;
    token = $('token').value.trim() || token;
    if (!instance || !token) {
      $('settings').open = true;
      setStatus('Configure d’abord ton instance et un token capture:write.', 'error');
      return;
    }
    if (!tab || !/^https?:\/\//i.test(tab.url || '')) {
      setStatus('Cette page ne peut pas être capturée (URL non http/https).', 'error');
      return;
    }
    const text = $('text').value.trim();
    setStatus(text ? 'Capture de la sélection…' : 'Capture de la page…');
    const response = await fetch(`${instance}/api/v1/capture`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
        // Same tab + same text re-clicked = replay, not a duplicate pad.
        'Idempotency-Key': `extension-${tab.id}-${tab.url.length}-${text.length}`,
      },
      body: JSON.stringify({
        url: tab.url,
        title: tab.title || undefined,
        text: text || undefined,
      }),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = payload && payload.detail;
      const message = (detail && detail.message) || `Échec (${response.status})`;
      throw new Error(
        response.status === 401 || response.status === 403
          ? `${message} — vérifie le token et son scope capture:write.`
          : message,
      );
    }
    setStatus(`Capturé : ${payload.pad.display_name}`, 'ok');
  } catch (error) {
    setStatus(error instanceof Error ? error.message : 'Échec de la capture.', 'error');
  } finally {
    button.disabled = false;
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  const stored = await loadSettings();
  if (!stored.instance || !stored.token) $('settings').open = true;
  tab = await currentTab();
  $('page-title').textContent = tab ? tab.title || tab.url || '' : '';
  if (tab && tab.id != null) {
    const selection = await pageSelection(tab.id);
    if (selection) {
      $('text').value = selection.slice(0, 200000);
      $('hint').textContent = 'Sélection détectée : elle sera conservée telle quelle.';
    }
  }
  $('capture').addEventListener('click', capture);
  $('save-settings').addEventListener('click', saveSettings);
});
