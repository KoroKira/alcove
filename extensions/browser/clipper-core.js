// Alcove web clipper — pure logic shared by the popup and the unit tests
// (clipper-core.test.mjs). No chrome.* calls, no DOM access here: the
// popup injects a small collector into the page and hands the raw blocks
// to formatBlocks(), so everything below is testable in plain Node.
(function (global) {
  'use strict';

  var MAX_TEXT = 200000;
  // Server cap is 1_500_000 chars for the screenshot data URL; stay under.
  var MAX_SCREENSHOT_CHARS = 1400000;
  var MODES = ['selection', 'page', 'screenshot'];

  function normalizeInstance(raw) {
    var value = String(raw || '').trim().replace(/\/+$/, '');
    if (!value) return '';
    var withScheme = /^https?:\/\//i.test(value) ? value : 'https://' + value;
    try {
      return new URL(withScheme).origin;
    } catch (e) {
      return '';
    }
  }

  function permissionPattern(instance) {
    // Chrome match patterns cannot carry a port: http://host:18011/* is
    // invalid and permissions.request() never settles (#152). The host
    // pattern covers every port of that host, which is what we want.
    var url = new URL(instance);
    return url.protocol + '//' + url.hostname + '/*';
  }

  function cleanBlockText(text) {
    return String(text || '')
      .replace(/\u00a0/g, ' ')
      .replace(/[ \t]+/g, ' ')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  // blocks: [{tag: 'h1'|'h2'|...|'p'|'li'|'blockquote'|'pre', text}]
  // collected from the page in document order. Returns cleaned Markdown-ish
  // text: headings keep their level, list items become bullets, quotes
  // keep their marker. Consecutive duplicates (sticky headers repeated in
  // the DOM, mobile/desktop variants) collapse to one.
  function formatBlocks(blocks, maxChars) {
    var limit = maxChars || MAX_TEXT;
    var lines = [];
    var previous = '';
    (blocks || []).forEach(function (block) {
      var text = cleanBlockText(block && block.text);
      if (!text || text === previous) return;
      var tag = String((block && block.tag) || 'p').toLowerCase();
      var line;
      if (/^h[1-6]$/.test(tag)) {
        line = '#'.repeat(Number(tag[1])) + ' ' + text.replace(/\n+/g, ' ');
      } else if (tag === 'li') {
        line = '- ' + text.replace(/\n+/g, ' ');
      } else if (tag === 'blockquote') {
        line = text.split('\n').map(function (l) { return '> ' + l; }).join('\n');
      } else if (tag === 'pre') {
        line = '```\n' + text + '\n```';
      } else {
        line = text;
      }
      lines.push(line);
      previous = text;
    });
    var out = lines.join('\n\n');
    return out.length > limit ? out.slice(0, limit) : out;
  }

  // Build the POST /api/v1/capture body for one clip. Page mode with no
  // usable extracted text sends the URL alone: the server then fetches
  // and extracts (SSRF-guarded pipeline), which is the pre-#66 behavior.
  function buildPayload(input) {
    var mode = MODES.indexOf(input.mode) >= 0 ? input.mode : 'page';
    var payload = { kind: mode };
    if (input.url) payload.url = input.url;
    if (input.title) payload.title = String(input.title).slice(0, 300);
    var text = cleanBlockText(input.text);
    if (mode === 'selection') {
      if (text) payload.text = text.slice(0, MAX_TEXT);
    } else if (mode === 'page') {
      if (text.length >= 200) payload.text = text.slice(0, MAX_TEXT);
    } else if (mode === 'screenshot') {
      if (input.screenshot) payload.screenshot = input.screenshot;
      if (text) payload.text = text.slice(0, MAX_TEXT);
    }
    if (input.destinationId) payload.destination_pad_id = input.destinationId;
    return payload;
  }

  function payloadIsEmpty(payload) {
    return !payload.url && !payload.text && !payload.screenshot;
  }

  // Same clip re-clicked = replay, anything else must differ. Hash the
  // content (not lengths, which collide across pages — #152), including
  // the destination so clipping the same page into two pads works.
  function idempotencyInput(payload) {
    return [
      payload.kind || '',
      payload.url || '',
      payload.destination_pad_id || '',
      payload.text || '',
      payload.screenshot ? payload.screenshot.slice(0, 4096) + ':' + payload.screenshot.length : '',
    ].join('\n');
  }

  function screenshotNeedsShrink(dataUrl) {
    return !dataUrl || dataUrl.length > MAX_SCREENSHOT_CHARS;
  }

  function destinationLabel(destination) {
    var name = String((destination && destination.display_name) || 'Sans titre');
    return destination && destination.folder ? destination.folder + ' / ' + name : name;
  }

  var api = {
    MAX_TEXT: MAX_TEXT,
    MAX_SCREENSHOT_CHARS: MAX_SCREENSHOT_CHARS,
    MODES: MODES,
    normalizeInstance: normalizeInstance,
    permissionPattern: permissionPattern,
    cleanBlockText: cleanBlockText,
    formatBlocks: formatBlocks,
    buildPayload: buildPayload,
    payloadIsEmpty: payloadIsEmpty,
    idempotencyInput: idempotencyInput,
    screenshotNeedsShrink: screenshotNeedsShrink,
    destinationLabel: destinationLabel,
  };
  global.AlcoveClipper = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
