import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { once } from 'node:events';

const source = name => readFileSync(new URL(name, import.meta.url), 'utf8');

test('locales have the same keys and export uses only the saved instance', async () => {
  const script = source('browsing-popup.js').split('(async () => {')[0];
  const calls = [];
  const { messages, importIndex } = Function('fetch', 'core', 'hasHostPermission',
    script + '\nreturn {messages,importIndex}')((url, options) => {
    calls.push({url, options});
    return new Response('[]');
  }, { normalizeInstance: s => s }, () => true);
  for (const lang of ['fr','en','es']) {
    assert.deepEqual(Object.keys(messages[lang]), Object.keys(messages.en));
  }
  await importIndex('https://dummy.invalid', 'dummy');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, 'https://dummy.invalid/api/v1/browsing-index');
  assert.equal(calls[0].options.body, undefined);
  assert.equal(calls[0].options.referrerPolicy, 'no-referrer');
  assert.equal(calls[0].options.redirect, 'error');
  assert.equal(calls[0].options.credentials, 'omit');
  assert.doesNotMatch(source('browsing.js'), /fetch\(|XMLHttpRequest|sendBeacon|WebSocket/);
});

// Direct DevTools pipe: no server, dependency installation or real profile.
test('Chromium: offline scan, click, disable and heavy DOM caps', {
  skip: !process.env.CHROMIUM, timeout: 30000,
}, async t => {
  const browser = spawn(process.env.CHROMIUM,
    [...(process.env.CHROMIUM_NO_SANDBOX ? ['--no-sandbox'] : []), '--remote-debugging-pipe','--disable-background-networking','--disable-gpu','about:blank'],
    { stdio: ['ignore','ignore','inherit','pipe','pipe'] });
  t.after(() => browser.kill());
  let id = 0, pending = '', sessionId;
  const replies = new Map(), requests = [];
  browser.stdio[4].setEncoding('utf8').on('data', chunk => {
    pending += chunk;
    const frames = pending.split('\0');
    pending = frames.pop();
    for (const frame of frames) {
      const msg = JSON.parse(frame);
      if (msg.method === 'Network.requestWillBeSent') requests.push(msg.params.request.url);
      if (msg.id) {
        replies.get(msg.id)?.(msg);
        replies.delete(msg.id);
      }
    }
  });
  async function send(method, params = {}) {
    const reply = new Promise(resolve => replies.set(++id, resolve));
    browser.stdio[3].write(JSON.stringify({id, sessionId, method, params}) + '\0');
    const msg = await reply;
    assert.ifError(msg.error);
    return msg.result;
  }
  await once(browser, 'spawn');
  const {targetId} = await send('Target.createTarget', {url:'about:blank'});
  sessionId = (await send('Target.attachToTarget', {targetId, flatten:true})).sessionId;
  await send('Network.enable');
  async function run(expression) {
    const result = await send('Runtime.evaluate', {expression, awaitPromise:true, returnByValue:true});
    assert.equal(result.exceptionDetails, undefined, result.exceptionDetails?.exception?.description);
    return result.result.value;
  }
  await run(`
    let attempts = 0, changed, enabled = false;
    const fail = () => { attempts++; throw Error('network'); };
    window.fetch = navigator.sendBeacon = XMLHttpRequest.prototype.send = fail;
    const instance = 'https://dummy.invalid';
    const rows = Array.from({length:256}, (_,i) => ({
      term: i ? 'dummy'+String.fromCharCode(97+Math.floor(i/26),97+i%26) : 'Étoile',
      title:'Dummy', excerpt:'Étoile fictive', id:'00000000-0000-0000-0000-000000000000'
    }));
    window.chrome = window.chrome || {};
    chrome.storage = {local:{get:async () => ({instance, browsingEnabled:enabled,
      browsingIndex:{instance,rows}})}, onChanged:{addListener:fn => changed=fn}};
    const marks = () => Array.from(CSS.highlights.get('alcove-local-match') || []);
    const update = async flag => {
      enabled = flag;
      const start = performance.now();
      changed({browsingEnabled:{}},'local');
      await Promise.resolve();
      return {ms:performance.now()-start, marks:marks().length};
    };
    document.body.innerHTML = '<p>ÉTOILE étoiles étoile</p><a>étoile</a><code>étoile</code>' +
      '<textarea>étoile</textarea><div contenteditable>étoile</div><button>étoile</button>';
    ${source('browsing.js')}
  `);
  assert.equal(await run('marks().length'), 0);
  assert.equal((await run('update(true)')).marks, 2);
  assert.deepEqual(await run('marks().map(r=>r.toString())'), ['ÉTOILE','étoile']);
  const point = await run('(()=>{const r=marks()[0].getBoundingClientRect();return {x:r.x+6,y:r.y+5}})()');
  for (const type of ['mousePressed','mouseReleased']) {
    await send('Input.dispatchMouseEvent', {...point, type, button:'left', clickCount:1});
  }
  const dom = await send('DOM.getDocument', {depth:-1, pierce:true});
  assert.match(JSON.stringify(dom), /Étoile fictive/);
  assert.match(JSON.stringify(dom), /dummy.invalid\/pad\/00000000/);
  assert.equal(await run('document.body.innerText.includes("fictive")'), false);
  assert.equal((await run('update(false)')).marks, 0);
  assert.equal(await run('document.body.childElementCount'), 6);
  await run(`
    document.body.innerHTML = ('<span>étoile </span>' + '<span>absent </span>'.repeat(31)).repeat(937)
      + '<span>absent </span>'.repeat(16);
    void document.body.offsetHeight;
  `);
  const heavy = await run('update(true)');
  console.log({textNodes:30000, elements:30000, terms:256, ...heavy});
  assert.equal(heavy.marks, 60);
  await run(`document.body.innerHTML='<span>absent </span>'.repeat(2000)+'<span>étoile </span>'`);
  assert.equal((await run('update(true)')).marks, 0);
  assert.equal(await run('attempts'), 0);
  assert.deepEqual(requests, []);
});

test('popup starts off, imports once, stops, reuses local index and clears', async () => {
  const state = { instance: 'https://dummy.invalid' };
  const elements = { instance: {value: state.instance} };
  const byId = id => elements[id] ||= {value: ''};
  const calls = [];
  let registered = false;
  const chrome = {
    storage: {
      local: {
        get: async () => ({...state}),
        set: async patch => Object.assign(state, patch),
        remove: async key => delete state[key],
      },
      onChanged: {addListener() {}},
    },
    permissions: {request: async () => true},
    scripting: {
      getRegisteredContentScripts: async () => registered ? [{}] : [],
      registerContentScripts: async () => { registered = true; },
      unregisterContentScripts: async () => { registered = false; },
      executeScript: async () => calls.push('inject'),
    },
  };
  const popup = source('browsing-popup.js').replace('(async () => {', 'return (async () => {');
  await Function('chrome', '$', 'globalThis', 'core', 'hasHostPermission', 'fetch', 'currentTab', popup)(
    chrome, byId, { Highlight: true }, {normalizeInstance:s=>s}, () => true,
    async url => { calls.push(url); return new Response('[]'); }, async () => ({id:42}));
  const toggle = byId('enabled');
  assert.equal(toggle.checked, false);
  assert.deepEqual(calls, []);
  byId('read-token').value = 'dummy';
  toggle.checked = true;
  await toggle.onchange();
  assert.equal(registered, true);
  assert.equal(state.browsingEnabled, true);
  assert.equal(byId('read-token').value, '');
  assert.ok(state.browsingIndex.built);
  toggle.checked = false;
  await toggle.onchange();
  assert.equal(registered, false);
  assert.equal(state.browsingEnabled, false);
  toggle.checked = true;
  await toggle.onchange();
  assert.deepEqual(calls, [state.instance+'/api/v1/browsing-index','inject','inject']);
  await byId('clear-index').onclick();
  assert.equal(registered, false);
  assert.equal(state.browsingIndex, undefined);
  assert.equal(toggle.checked, false);
});
