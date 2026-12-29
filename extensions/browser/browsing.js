// Isolated world. No background messages, page telemetry or network access.
(() => {
  if (globalThis.alcoveBrowsingInstalled || !globalThis.Highlight || !CSS.highlights) return;
  globalThis.alcoveBrowsingInstalled = true;
  const MAX_NODES = 4000, MAX_CHARS = 100000, MAX_MARKS = 60, MAX_DEPTH = 64;
  const SKIP = 'a,button,input,textarea,select,script,style,noscript,code,pre,svg,math,' +
    'iframe,[contenteditable],[role=link],[role=button],[hidden],[inert]';
  const key = 'alcove-local-match';
  let panel, sheet, generation = 0;
  const hits = new Map();

  function close() {
    panel?.remove();
    panel = null;
  }

  function reset() {
    generation++;
    close();
    hits.clear();
    CSS.highlights.delete(key);
    if (sheet) document.adoptedStyleSheets = document.adoptedStyleSheets.filter(s => s !== sheet);
    sheet = null;
    document.removeEventListener('click', click, true);
    document.removeEventListener('keydown', escape, true);
  }

  function escape(event) {
    if (event.key === 'Escape') close();
  }

  function click(event) {
    if (!event.isTrusted || event.target === panel) return;
    close();
    if (event.target.closest(SKIP)) return;
    const caret = document.caretRangeFromPoint(event.clientX, event.clientY);
    if (!caret) return;
    for (const [range, { row, instance }] of hits) {
      if (range.startContainer !== caret.startContainer ||
          caret.startOffset < range.startOffset || caret.startOffset > range.endOffset ||
          range.endContainer !== range.startContainer || range.endOffset - range.startOffset > 80 ||
          range.toString().toLowerCase() !== row.term.toLowerCase()) continue;
      panel = document.createElement('div');
      panel.style.cssText = 'all:initial;position:fixed;z-index:2147483647;width:min(280px,90vw);' +
        'background:white;color:#211d36;padding:12px;border:1px solid #534AB7;border-radius:8px;' +
        'box-sizing:border-box;font:14px/1.5 system-ui;overflow-wrap:anywhere;max-height:45vh;overflow:auto';
      panel.style.left = Math.max(0, Math.min(event.clientX, innerWidth - 288)) + 'px';
      panel.style.top = Math.min(event.clientY + 8, innerHeight * 0.54) + 'px';
      // Never place pad metadata in the host page's light DOM.
      const root = panel.attachShadow({ mode: 'closed' });
      const link = document.createElement('a');
      link.textContent = row.title || 'Alcove';
      link.href = instance + '/pad/' + row.id;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.style.color = '#534AB7';
      const excerpt = document.createElement('div');
      excerpt.textContent = row.excerpt;
      root.append(link, excerpt);
      document.body.append(panel);
      return;
    }
  }

  function scan({ rows, instance }) {
    if (!document.body || document.body.isContentEditable || !rows.length) return;
    const words = new Map(rows.map(row => [row.term.toLowerCase(), row]));
    const marks = new Highlight();
    // Count elements as well as text. Prune excluded subtrees and cap depth.
    let node = document.body.firstChild, depth = 1, remaining = MAX_CHARS;
    for (let i = 0; node && i < MAX_NODES && remaining && hits.size < MAX_MARKS; i++) {
      if (node.nodeType === 1 && depth < MAX_DEPTH && !node.matches(SKIP) && node.firstChild) {
        node = node.firstChild;
        depth++;
        continue;
      }
      if (node.nodeType === 3) {
        const length = Math.min(remaining, node.length);
        const text = node.substringData(0, length);
        remaining -= length;
        for (const match of text.matchAll(/\p{L}+/gu)) {
          const end = match.index + match[0].length;
          if (end === length && length < node.length) break;
          const row = words.get(match[0].toLowerCase());
          if (!row) continue;
          const range = new Range();
          range.setStart(node, match.index);
          range.setEnd(node, end);
          marks.add(range);
          hits.set(range, { row, instance });
          if (hits.size === MAX_MARKS) break;
        }
      }
      while (node !== document.body && !node.nextSibling) {
        node = node.parentNode;
        depth--;
      }
      node = node === document.body ? null : node.nextSibling;
    }
    if (!hits.size) return;
    sheet = new CSSStyleSheet();
    sheet.replaceSync('::highlight(' + key + '){text-decoration:underline solid #534AB7 1px}');
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
    CSS.highlights.set(key, marks);
    document.addEventListener('click', click, true);
    document.addEventListener('keydown', escape, true);
  }

  async function reload() {
    reset();
    const version = generation;
    const { browsingEnabled, browsingIndex, instance } = await chrome.storage.local.get(
      ['browsingEnabled', 'browsingIndex', 'instance']);
    if (version === generation && browsingEnabled && browsingIndex?.instance === instance &&
        browsingIndex && location.origin !== instance) scan(browsingIndex);
  }
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === 'local' && ('browsingEnabled' in changes || 'browsingIndex' in changes ||
        'instance' in changes)) reload();
  });
  addEventListener('pagehide', reset);
  addEventListener('pageshow', event => { if (event.persisted) reload(); });
  reload();
})();
