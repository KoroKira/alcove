// Alcove web clipper popup (#66).
//
// Clips the current tab into Alcove: selection, cleaned full-page text,
// or a visible-tab screenshot, into a new pad or appended to a chosen
// destination document pad. Talks only to the configured instance with a
// scoped `capture:write` API token (never a password). Host permission
// for that origin is requested on save (optional_host_permissions), so
// the extension holds no broad host access by default.
'use strict';

const core = globalThis.AlcoveClipper;
const $ = (id) => document.getElementById(id);
let tab = null;

function setStatus(message, kind = '') {
  const el = $('status');
  el.textContent = message;
  el.className = kind;
}

function currentMode() {
  const checked = document.querySelector('input[name="mode"]:checked');
  return checked ? checked.value : 'page';
}

function setMode(mode) {
  const radio = document.querySelector(`input[name="mode"][value="${mode}"]`);
  if (radio) radio.checked = true;
  refreshModeUi();
}

function refreshModeUi() {
  const mode = currentMode();
  $('text-wrap').hidden = mode === 'page';
  $('shot-preview').hidden = mode !== 'screenshot' || !$('shot-preview').src;
  $('hint').textContent =
    mode === 'selection'
      ? 'La sélection (modifiable) sera conservée telle quelle.'
      : mode === 'screenshot'
        ? "Capture de l'onglet visible, envoyée en JPEG à ton instance."
        : 'Le texte nettoyé de la page sera capturé (repli : extraction côté serveur).';
  $('capture').textContent =
    mode === 'screenshot' ? "Capturer l'écran" : 'Clipper';
}

async function loadSettings() {
  const stored = await chrome.storage.local.get([
    'instance', 'token', 'destinationId', 'mode',
  ]);
  if (stored.instance) $('instance').value = stored.instance;
  if (stored.token) $('token').value = stored.token;
  return stored;
}

function ensureHostPermission(instance) {
  // Firefox: permissions.request() may only be called from a user
  // input handler, and any await before it (e.g. a contains() check)
  // loses that context and the request is refused outright (proven
  // on Firefox 162, real-extension test 2026-12-16). Call request()
  // synchronously in the click handler instead: when the permission
  // is already granted it resolves true without showing a prompt,
  // in Chrome and Firefox alike. Callers must invoke this before
  // their first await.
  const origins = [core.permissionPattern(instance)];
  let request;
  try {
    request = chrome.permissions.request({ origins });
  } catch {
    request = Promise.resolve(false);
  }
  // If the request could not run (no user-input context) but the
  // permission was already granted earlier, contains() still says
  // yes and the clip can proceed. A real user refusal leaves
  // contains() false, so this never overrides a "no".
  return Promise.resolve(request).then(
    async (granted) => granted
      || chrome.permissions.contains({ origins }).catch(() => false),
    async () => chrome.permissions.contains({ origins }).catch(() => false),
  );
}

async function hasHostPermission(instance) {
  try {
    return await chrome.permissions.contains({
      origins: [core.permissionPattern(instance)],
    });
  } catch {
    return false;
  }
}

function settingsFromForm(stored) {
  return {
    instance: core.normalizeInstance($('instance').value) || stored.instance || '',
    token: $('token').value.trim() || stored.token || '',
  };
}

async function saveSettings() {
  const instance = core.normalizeInstance($('instance').value);
  const token = $('token').value.trim();
  if (!instance) {
    setStatus("URL d'instance invalide.", 'error');
    return null;
  }
  // Ask for host access to exactly this origin, at save time (user gesture).
  const granted = await ensureHostPermission(instance).catch(() => false);
  if (!granted) {
    setStatus('Permission refusée pour cette instance : le clip ne pourra pas partir.', 'error');
    return null;
  }
  const previous = await chrome.storage.local.get(['instance', 'token']);
  if (previous.instance !== instance || previous.token !== token) {
    await disableBrowsing(true);
    await chrome.storage.local.remove(['destinationId', 'destinationLabel']);
    $('destination').value = '';
  }
  await chrome.storage.local.set({ instance, token });
  $('instance').value = instance;
  setStatus('Instance enregistrée.', 'ok');
  await loadDestinations({ instance, token });
  return { instance, token };
}

async function apiFetch(instance, token, path, options = {}) {
  const response = await fetch(`${instance}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...(options.headers || {}),
    },
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload && payload.detail;
    const message = (detail && detail.message) || `Échec (${response.status})`;
    const error = new Error(
      response.status === 401 || response.status === 403
        ? `${message} — vérifie le token et son scope capture:write.`
        : message,
    );
    error.status = response.status;
    throw error;
  }
  return payload;
}

async function loadDestinations(settings) {
  const select = $('destination');
  const keep = select.value;
  select.innerHTML = '<option value="">Nouveau pad</option>';
  if (!settings.instance || !settings.token) return;
  if (!(await hasHostPermission(settings.instance))) return;
  try {
    const destinations = await apiFetch(
      settings.instance, settings.token, '/api/v1/capture/destinations',
    );
    for (const destination of destinations || []) {
      const option = document.createElement('option');
      option.value = destination.id;
      option.textContent = core.destinationLabel(destination);
      select.appendChild(option);
    }
    const stored = await chrome.storage.local.get(['destinationId']);
    select.value = keep || stored.destinationId || '';
    if (select.selectedIndex < 0) select.value = '';
  } catch (error) {
    // Older instance without the destinations endpoint, or token scope
    // issue: "Nouveau pad" keeps working, say why the list is empty.
    if (error.status === 404) {
      setStatus('Instance trop ancienne pour le choix de destination : nouveau pad uniquement.', 'error');
    }
  }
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
    // chrome:// pages, the Web Store, PDF viewer…: no selection.
    return '';
  }
}

// Runs inside the page: collect readable blocks in document order from
// the main article-ish root, skipping navigation/chrome. Self-contained
// (executeScript serializes it); formatting lives in clipper-core.js.
function collectPageBlocks() {
  const clone = document.body ? document.body.cloneNode(true) : null;
  if (!clone) return [];
  clone.querySelectorAll(
    'script, style, noscript, nav, header, footer, aside, form, button, ' +
    'iframe, svg, [hidden], [aria-hidden="true"]',
  ).forEach((el) => el.remove());
  const candidates = clone.querySelectorAll('article, main, [role="main"]');
  let root = clone;
  let best = 0;
  candidates.forEach((el) => {
    const length = (el.innerText || '').trim().length;
    if (length > best) { best = length; root = el; }
  });
  const blocks = [];
  root.querySelectorAll('h1, h2, h3, h4, h5, h6, p, li, blockquote, pre')
    .forEach((el) => {
      // Skip nested matches (li > p, blockquote > p): the ancestor block
      // already carries the text.
      if (el.parentElement && el.parentElement.closest('li, blockquote')) return;
      const text = (el.innerText || '').trim();
      if (text) blocks.push({ tag: el.tagName.toLowerCase(), text });
    });
  return blocks.slice(0, 2000);
}

async function pageText(tabId) {
  try {
    const [result] = await chrome.scripting.executeScript({
      target: { tabId },
      func: collectPageBlocks,
    });
    return core.formatBlocks(result && result.result ? result.result : []);
  } catch {
    return '';
  }
}

async function shrinkScreenshot(dataUrl) {
  if (!core.screenshotNeedsShrink(dataUrl)) return dataUrl;
  const image = new Image();
  await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = reject;
    image.src = dataUrl;
  });
  for (const [maxWidth, quality] of [[1600, 0.72], [1280, 0.6], [1024, 0.5]]) {
    const scale = Math.min(1, maxWidth / image.naturalWidth);
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(image.naturalWidth * scale);
    canvas.height = Math.round(image.naturalHeight * scale);
    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
    const out = canvas.toDataURL('image/jpeg', quality);
    if (!core.screenshotNeedsShrink(out)) return out;
  }
  throw new Error("Capture d'écran trop lourde même après réduction.");
}

async function takeScreenshot() {
  // activeTab (granted by opening the popup) is what authorizes this.
  const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, {
    format: 'jpeg',
    quality: 72,
  });
  const shrunk = await shrinkScreenshot(dataUrl);
  const preview = $('shot-preview');
  preview.src = shrunk;
  preview.hidden = false;
  return shrunk;
}

async function idempotencyKey(payload) {
  const data = new TextEncoder().encode(core.idempotencyInput(payload));
  const digest = await crypto.subtle.digest('SHA-256', data);
  const hex = [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, '0')).join('');
  return `extension-${hex.slice(0, 32)}`;
}

async function capture() {
  const button = $('capture');
  button.disabled = true;
  $('open-wrap').hidden = true;
  try {
    // Start the host-permission request synchronously, inside the
    // click handler: Firefox refuses permissions.request() after any
    // await (see ensureHostPermission). The form is prefilled from
    // storage on load, so the instance is readable synchronously;
    // the stored-settings fallback below only covers an empty form.
    const formInstance = core.normalizeInstance($('instance').value);
    const permissionPromise = formInstance
      ? ensureHostPermission(formInstance).catch(() => false)
      : null;
    const stored = await loadSettings();
    const { instance, token } = settingsFromForm(stored);
    if (!instance || !token) {
      $('settings').open = true;
      setStatus("Configure d'abord ton instance et un token capture:write.", 'error');
      return;
    }
    if (!tab || !/^https?:\/\//i.test(tab.url || '')) {
      setStatus('Cette page ne peut pas être clippée (URL non http/https).', 'error');
      return;
    }
    const granted = permissionPromise && instance === formInstance
      ? await permissionPromise
      : await ensureHostPermission(instance).catch(() => false);
    if (!granted) {
      setStatus('Permission refusée pour cette instance : le clip ne pourra pas partir.', 'error');
      return;
    }
    const mode = currentMode();
    const destinationId = $('destination').value || '';
    setStatus(
      mode === 'screenshot' ? "Capture de l'écran…"
        : mode === 'page' ? 'Extraction du texte de la page…'
        : 'Capture de la sélection…',
    );
    let text = '';
    let screenshot;
    if (mode === 'selection') {
      text = $('text').value.trim();
      if (!text) {
        setStatus('Rien à clipper : sélectionne du texte ou écris une note.', 'error');
        return;
      }
    } else if (mode === 'page') {
      text = await pageText(tab.id);
    } else {
      screenshot = await takeScreenshot();
      text = $('text').value.trim();
    }
    const payload = core.buildPayload({
      mode,
      url: tab.url,
      title: tab.title || '',
      text,
      screenshot,
      destinationId,
    });
    if (core.payloadIsEmpty(payload)) {
      setStatus('Rien à clipper sur cette page.', 'error');
      return;
    }
    const result = await apiFetch(instance, token, '/api/v1/capture', {
      method: 'POST',
      headers: { 'Idempotency-Key': await idempotencyKey(payload) },
      body: JSON.stringify(payload),
    });
    const destinationLabel = $('destination').selectedOptions[0]?.textContent || '';
    await chrome.storage.local.set({ destinationId, destinationLabel, mode });
    const name = (result && result.pad && result.pad.display_name) || 'pad';
    setStatus(
      destinationId ? `Ajouté à « ${name} »` : `Clippé : ${name}`,
      'ok',
    );
    const open = $('open-instance');
    open.href = instance;
    $('open-wrap').hidden = false;
  } catch (error) {
    if (error && error.status === 404 && $('destination').value) {
      setStatus('Destination introuvable ou non modifiable : liste rechargée.', 'error');
      const stored = await loadSettings();
      await loadDestinations(settingsFromForm(stored));
    } else {
      setStatus(error instanceof Error ? error.message : 'Échec du clip.', 'error');
    }
  } finally {
    button.disabled = false;
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  const stored = await loadSettings();
  if (!stored.instance || !stored.token) $('settings').open = true;
  tab = await currentTab();
  $('page-title').textContent = tab ? tab.title || tab.url || '' : '';
  let selection = '';
  if (tab && tab.id != null) selection = await pageSelection(tab.id);
  if (selection) {
    $('text').value = selection.slice(0, core.MAX_TEXT);
    setMode('selection');
  } else {
    setMode(core.MODES.includes(stored.mode) ? stored.mode : 'page');
  }
  document.querySelectorAll('input[name="mode"]').forEach((radio) => {
    radio.addEventListener('change', refreshModeUi);
  });
  $('capture').addEventListener('click', capture);
  $('save-settings').addEventListener('click', saveSettings);
  $('refresh-destinations').addEventListener('click', async () => {
    // Same Firefox rule as capture(): request synchronously in the
    // handler, before any await.
    const formInstance = core.normalizeInstance($('instance').value);
    const permissionPromise = formInstance
      ? ensureHostPermission(formInstance).catch(() => false)
      : null;
    const fresh = await loadSettings();
    const settings = settingsFromForm(fresh);
    if (permissionPromise && settings.instance === formInstance) {
      await permissionPromise;
    } else if (settings.instance) {
      await ensureHostPermission(settings.instance).catch(() => false);
    }
    await loadDestinations(settings);
  });
});
