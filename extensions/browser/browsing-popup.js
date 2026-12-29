'use strict';

const browsingId = 'alcove-local';
const origins = ['https://*/*', 'http://*/*'];
const MAX_INDEX_BYTES = 512 * 1024;
const MAX_TERMS = 256;
const messages = {
  fr: {
    toggle: 'Souligner les termes de mes pads',
    hint: 'Lecture locale sur tous les sites HTTP(S). L’index reste ici jusqu’à son effacement, même après révocation d’un partage.',
    token: 'Jeton pads:read pour l’import (non conservé)',
    refresh: 'Actualiser', clear: 'Effacer', empty: 'Aucun index',
    error: 'Vérifie l’instance enregistrée, le jeton de lecture et les permissions.',
    previous: 'Dernier pad choisi',
    destinations: 'Charger les destinations avec ↻',
  },
  en: {
    toggle: 'Underline terms from my pads',
    hint: 'Local matching on all HTTP(S) sites. The index stays here until cleared, even if sharing is revoked.',
    token: 'Import token with pads:read (never saved)',
    refresh: 'Refresh', clear: 'Clear', empty: 'No index',
    error: 'Check the saved instance, read token and permissions.',
    previous: 'Last selected pad',
    destinations: 'Load destinations with ↻',
  },
  es: {
    toggle: 'Subrayar términos de mis pads',
    hint: 'Búsqueda local en todos los sitios HTTP(S). El índice permanece aquí hasta que lo borres, incluso si se revoca el acceso.',
    token: 'Token pads:read para importar (no se guarda)',
    refresh: 'Actualizar', clear: 'Borrar', empty: 'Sin índice',
    error: 'Comprueba la instancia guardada, el token de lectura y los permisos.',
    previous: 'Último pad elegido',
    destinations: 'Cargar destinos con ↻',
  },
};

async function disableBrowsing(clear) {
  await chrome.storage.local.set({ browsingEnabled: false });
  if (clear) await chrome.storage.local.remove('browsingIndex');
  if (chrome.scripting.getRegisteredContentScripts &&
      (await chrome.scripting.getRegisteredContentScripts({ ids: [browsingId] })).length) {
    await chrome.scripting.unregisterContentScripts({ ids: [browsingId] });
  }
}

async function importIndex(instance, token) {
  if (!token || !instance || core.normalizeInstance(instance) !== instance ||
      !(await hasHostPermission(instance))) throw Error();
  const url = new URL(instance);
  if (url.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
    throw Error();
  }
  const response = await fetch(instance + '/api/v1/browsing-index', {
    headers: { Authorization: 'Bearer ' + token },
    credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer',
    cache: 'no-store', signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw Error();
  const reader = response.body.getReader();
  const bytes = new Uint8Array(MAX_INDEX_BYTES);
  let length = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (length + value.length > MAX_INDEX_BYTES) {
      await reader.cancel();
      throw Error();
    }
    bytes.set(value, length);
    length += value.length;
  }
  const rows = JSON.parse(new TextDecoder().decode(bytes.subarray(0, length)));
  if (!Array.isArray(rows) || rows.length > MAX_TERMS || rows.some(row =>
    typeof row.id !== 'string' || !/^[a-f0-9-]{36}$/i.test(row.id) ||
    typeof row.term !== 'string' || !/^\p{L}{5,40}$/u.test(row.term) ||
    typeof row.title !== 'string' || row.title.length > 200 ||
    typeof row.excerpt !== 'string' || row.excerpt.length > 320)) throw Error();
  return { instance, rows, built: Date.now() };
}

(async () => {
  const t = messages[navigator.language.split('-')[0]] || messages.en;
  // Opening the popup must not fetch the capture destination list.
  const { destinationId, destinationLabel } = await chrome.storage.local.get(['destinationId', 'destinationLabel']);
  if (destinationId && $('destination').options.length === 1) {
    $('destination').add(new Option(destinationLabel || t.previous + ' · ' + destinationId.slice(0, 8), destinationId, true, true));
  }
  $('destination').title = t.destinations;
  $('refresh-destinations').title = t.destinations;
  if (!globalThis.Highlight || !chrome.scripting.registerContentScripts) return;
  $('browsing').innerHTML = `
    <label><input id="enabled" type="checkbox" disabled> ${t.toggle}</label>
    <p class="hint">${t.hint}</p>
    <label><span>${t.token}</span><input id="read-token" type="password" autocomplete="off"></label>
    <button id="refresh-index">${t.refresh}</button><button id="clear-index">${t.clear}</button>
    <p class="hint" role="status" id="index-date"></p>`;
  const toggle = $('enabled');
  const controls = [toggle, $('refresh-index'), $('clear-index')];
  async function render(error = false) {
    const { browsingEnabled, browsingIndex } = await chrome.storage.local.get(
      ['browsingEnabled', 'browsingIndex']);
    toggle.checked = !!browsingEnabled;
    $('index-date').textContent = error ? t.error : browsingIndex
      ? new Date(browsingIndex.built).toLocaleString() + ' · ' + browsingIndex.rows.length
      : t.empty;
    controls.forEach(control => { control.disabled = false; });
  }

  async function change(action) {
    controls.forEach(control => { control.disabled = true; });
    const token = $('read-token').value.trim();
    $('read-token').value = '';
    try {
      if (action === 'clear' || action === 'off') {
        await disableBrowsing(action === 'clear');
      } else {
        const enable = action === 'on';
        if (enable && !await chrome.permissions.request({ origins })) throw Error();
        const { instance, browsingIndex } = await chrome.storage.local.get(['instance', 'browsingIndex']);
        if (!instance || instance !== core.normalizeInstance($('instance').value)) throw Error();
        if (!enable || token || browsingIndex?.instance !== instance) {
          const index = await importIndex(instance, token);
          await chrome.storage.local.set({ browsingIndex: index });
        }
        if (enable) {
          if (!(await chrome.scripting.getRegisteredContentScripts({ ids: [browsingId] })).length) {
            await chrome.scripting.registerContentScripts([{
              id: browsingId, matches: origins, js: ['browsing.js'], runAt: 'document_idle',
            }]);
          }
          await chrome.storage.local.set({ browsingEnabled: true });
          const active = await currentTab();
          if (active?.id) await chrome.scripting.executeScript({
            target: { tabId: active.id }, files: ['browsing.js'],
          }).catch(() => {}); // Browser-protected tabs cannot be injected.
        }
      }
      await render();
    } catch {
      await render(true);
    }
  }
  toggle.onchange = () => change(toggle.checked ? 'on' : 'off');
  $('refresh-index').onclick = () => change('refresh');
  $('clear-index').onclick = () => change('clear');
  chrome.storage.onChanged.addListener(changes => {
    if ('instance' in changes || 'token' in changes) render();
  });
  await render();
})();
