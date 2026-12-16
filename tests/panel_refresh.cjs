// Run with: node --test tests/panel_refresh.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');

const html = fs.readFileSync('webui/jev-router-panel.html', 'utf8');
const script = html
  .match(/<script type="module">([\s\S]*?)<\/script>/)[1]
  .replace(/import\s*\{[^}]*\}\s*from\s*'[^']*';/, '');

const tick = () => new Promise(r => setImmediate(r));

function makeEl(tag) {
  const n = {
    tagName: String(tag || 'div').toUpperCase(),
    className: '', children: [], _text: '', _history: [], attrs: {},
    hidden: false, checked: false, value: '', title: '', type: '',
    tabIndex: -1, rows: 0, maxLength: 0, placeholder: '',
  };
  const classList = {
    contains(c) { return n.className.split(/\s+/).filter(Boolean).includes(c); },
    add(c) { if (!classList.contains(c)) n.className = (n.className + ' ' + c).trim(); },
    remove(c) { n.className = n.className.split(/\s+/).filter(x => x && x !== c).join(' '); },
    toggle(c, force) {
      const want = force === undefined ? !classList.contains(c) : !!force;
      if (want) classList.add(c); else classList.remove(c);
      return want;
    },
  };
  n.classList = classList;
  Object.defineProperty(n, 'textContent', {
    get() { return n._text; },
    set(v) {
      n._text = v === null || v === undefined ? '' : String(v);
      n._history.push(n._text);
      n.children = [];
    },
  });
  Object.defineProperty(n, 'childNodes', { get() { return n.children; } });
  n.appendChild = c => { n.children.push(c); return c; };
  n.setAttribute = (k, v) => { n.attrs[k] = String(v); };
  n.getAttribute = k => (k in n.attrs ? n.attrs[k] : null);
  n.querySelector = sel => findIn(n, sel);
  return n;
}

function matches(node, sel) {
  if (!sel.startsWith('.')) return false;
  return sel.slice(1).split('.').every(p => node.classList.contains(p));
}
function findIn(node, sel) {
  for (const c of node.children || []) {
    if (matches(c, sel)) return c;
    const d = findIn(c, sel);
    if (d) return d;
  }
  return null;
}
function findAttr(node, key, val) {
  if (node.attrs && node.attrs[key] === val) return node;
  for (const c of node.children || []) {
    const d = findAttr(c, key, val);
    if (d) return d;
  }
  return null;
}

const SELECTORS = [
  '.jev-recent', '.jev-breaker', '.jev-chips', '.jev-tuning', '.jev-tune-status',
  '.jev-autofeed', '.jev-wire', '.jev-status', '.jev-presets-list',
  '.jev-preset-status', '.jev-chips-toggle', '.jev-auto-toggle',
  '.jev-collapse-btn', '.jev-presets-body', '.jev-tune-apply',
  '.jev-autotune-chip', '.jev-refresh',
];

function baseTuning(extra) {
  return Object.assign({
    ok: true, revision: 'r1', auto_tune: false,
    current: { light: [], medium: [], heavy: [] }, suggested: {},
    stats: {}, pinned_bands: {}, provider_states: [], unwired: [], wire_state: null,
  }, extra || {});
}

function createPanel(opts = {}) {
  const panel = {
    calls: [], hold: !!opts.hold, intervals: [], timeouts: [],
    docListeners: {}, nodes: {}, activeElement: null, attached: true,
  };

  const root = makeEl('div');
  root.className = 'jev-panel';
  panel.root = root;
  for (const sel of SELECTORS) panel.nodes[sel] = makeEl('div');
  root.querySelector = sel => {
    if (sel.includes(':focus')) return null;
    if (panel.nodes[sel]) return panel.nodes[sel];
    if (sel === '.jev-preset-row.edited') return findIn(panel.nodes['.jev-presets-list'], sel);
    return null;
  };

  const store = {};
  const localStorage = {
    getItem: k => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
  };

  let intervalSeq = 0;
  const setIntervalFake = (fn, ms) => {
    const rec = { id: ++intervalSeq, fn, ms, cleared: false };
    panel.intervals.push(rec);
    return rec.id;
  };
  const clearIntervalFake = id => {
    const rec = panel.intervals.find(r => r.id === id);
    if (rec) rec.cleared = true;
  };
  let timeoutSeq = 0;
  const setTimeoutFake = (fn, ms) => {
    const rec = { id: ++timeoutSeq, fn, ms, cleared: false };
    panel.timeouts.push(rec);
    return rec.id;
  };
  const clearTimeoutFake = id => {
    const rec = panel.timeouts.find(r => r.id === id);
    if (rec) rec.cleared = true;
  };

  let observer = null;
  class MutationObserverFake {
    constructor(cb) { this.cb = cb; observer = this; }
    observe() {}
    disconnect() {}
  }
  panel.fireScan = () => observer.cb();

  const document = {
    hidden: false,
    get activeElement() { return panel.activeElement; },
    set activeElement(v) { panel.activeElement = v; },
    body: { contains: n => n === root && panel.attached },
    createElement: tag => makeEl(tag),
    querySelectorAll: sel => (sel === '.jev-panel' && panel.attached ? [root] : []),
    addEventListener: (type, fn) => {
      (panel.docListeners[type] = panel.docListeners[type] || new Set()).add(fn);
    },
    removeEventListener: (type, fn) => {
      if (panel.docListeners[type]) panel.docListeners[type].delete(fn);
    },
  };
  panel.document = document;

  panel.responses = {
    stats: () => ({ ok: true, recent: [] }),
    breaker: () => ({ snapshot: [] }),
    tuning: () => baseTuning(opts.tuning),
    presets: () => ({ ok: true, presets: [] }),
    write: () => ({ ok: true, revision: 'r1' }),
  };
  panel.respond = call => {
    const p = call.path || '';
    if (p.endsWith('/routing_stats')) return panel.responses.stats(call);
    if (p.endsWith('/routing_breaker')) return panel.responses.breaker(call);
    if (p.endsWith('/routing_policy')) {
      const action = call.payload && call.payload.action;
      if (action === 'tuning') return panel.responses.tuning(call);
      return panel.responses.write(call);
    }
    if (p.endsWith('/routing_presets')) return panel.responses.presets(call);
    return { ok: true };
  };
  const callJsonApi = (path, payload) => {
    const call = { path, payload, done: false };
    const promise = new Promise(resolve => {
      call.settle = val => {
        if (call.done) return;
        call.done = true;
        resolve(val);
      };
    });
    panel.calls.push(call);
    if (!panel.hold) call.settle(panel.respond(call));
    return promise;
  };

  const fn = new Function(
    'document', 'localStorage', 'setInterval', 'clearInterval',
    'setTimeout', 'clearTimeout', 'MutationObserver', 'callJsonApi',
    script
  );
  fn(document, localStorage, setIntervalFake, clearIntervalFake,
     setTimeoutFake, clearTimeoutFake, MutationObserverFake, callJsonApi);

  return panel;
}

async function settle(panel) {
  for (let i = 0; i < 50; i++) {
    const pending = panel.calls.filter(c => !c.done);
    for (const c of pending) c.settle(panel.respond(c));
    await tick();
    if (!panel.calls.some(c => !c.done)) {
      await tick();
      if (!panel.calls.some(c => !c.done)) return;
    }
  }
  throw new Error('panel did not quiesce');
}

function fireVisibility(panel) {
  const set = panel.docListeners['visibilitychange'];
  if (set) for (const fn of [...set]) fn();
}

test('overlapping refreshes share one in-flight cycle and queue one follow-up', async () => {
  const panel = createPanel({ hold: true });
  assert.equal(panel.calls.length, 4);
  const p1 = panel.root.__jevInit.refresh();
  const p2 = panel.root.__jevInit.refresh();
  const p3 = panel.root.__jevInit.refresh();
  assert.equal(panel.calls.length, 4);
  for (const c of panel.calls.slice(0, 4)) c.settle(panel.respond(c));
  await p1; await p2; await p3;
  assert.equal(panel.calls.length, 8);
  await settle(panel);
  assert.equal(panel.calls.length, 8);
});

test('polling pauses while hidden, skips on focused description, and refreshes on visibility', async () => {
  const panel = createPanel();
  await settle(panel);
  assert.equal(panel.calls.length, 4);
  const rec = panel.intervals[0];
  assert.ok(rec && rec.ms === 20000);

  panel.document.hidden = true;
  rec.fn();
  await tick();
  assert.equal(panel.calls.length, 4);

  fireVisibility(panel);
  await tick();
  assert.equal(panel.calls.length, 4);

  panel.document.hidden = false;
  fireVisibility(panel);
  await settle(panel);
  assert.equal(panel.calls.length, 8);

  panel.activeElement = { classList: { contains: c => c === 'jev-preset-desc-input' } };
  rec.fn();
  await tick();
  assert.equal(panel.calls.length, 8);
  panel.activeElement = null;

  rec.fn();
  await settle(panel);
  assert.equal(panel.calls.length, 12);

  const toggle = panel.nodes['.jev-auto-toggle'];
  toggle.checked = false;
  toggle.onchange();
  assert.equal(rec.cleared, true);
});

test('removing the panel stops polling and ignores late responses', async () => {
  const panel = createPanel();
  await settle(panel);
  const recent = panel.nodes['.jev-recent'];
  recent.textContent = 'canary';

  panel.hold = true;
  const p = panel.root.__jevInit.refresh();
  const inFlight = panel.calls.filter(c => !c.done);
  assert.equal(inFlight.length, 4);

  panel.attached = false;
  panel.fireScan();
  assert.equal(panel.intervals[0].cleared, true);
  assert.equal(panel.root.__jevInit, null);
  const vis = panel.docListeners['visibilitychange'];
  assert.ok(!vis || vis.size === 0);

  for (const c of inFlight) c.settle(panel.respond(c));
  await p;
  await tick();
  assert.equal(recent.textContent, 'canary');

  const count = panel.calls.length;
  panel.intervals[0].fn();
  await tick();
  assert.equal(panel.calls.length, count);
});

test('policy writes send the loaded revision and stale_revision reloads', async () => {
  const panel = createPanel({ tuning: { current: { light: ['A', 'B'], medium: [], heavy: [] } } });
  await settle(panel);
  const apply = panel.nodes['.jev-tune-apply'];
  panel.responses.write = call => {
    if (call.payload.action === 'write_band_orders') return { ok: false, error: 'stale_revision' };
    return { ok: true, revision: 'r1' };
  };
  const before = panel.calls.length;
  await apply.onclick();
  const writes = panel.calls.filter(c => c.payload && c.payload.action === 'write_band_orders');
  assert.equal(writes.length, 1);
  assert.equal(writes[0].payload.revision, 'r1');
  assert.deepEqual(writes[0].payload.band_orders.light, ['A', 'B']);
  assert.ok(panel.calls.slice(before).some(c => c.payload && c.payload.action === 'tuning'));
  assert.ok(panel.nodes['.jev-tune-status']._history.some(t => /changed elsewhere/i.test(t)));
});

test('pin and exclude writes include the loaded revision', async () => {
  const ps = [{ provider: 'p1', excluded: false, tripped: false, failing: false, ok: 1, fail: 0, last_ok: true }];
  const panel = createPanel({ tuning: { current: { light: ['A'], medium: [], heavy: [] }, provider_states: ps } });
  await settle(panel);
  const pin = findIn(panel.nodes['.jev-tuning'], '.jev-pin-btn');
  assert.ok(pin);
  const beforePin = panel.calls.length;
  await pin.onclick({ stopPropagation() {} });
  const pinWrite = panel.calls.slice(beforePin).find(c => c.payload && c.payload.action === 'set_pin');
  assert.ok(pinWrite);
  assert.equal(pinWrite.payload.revision, 'r1');
  await settle(panel);

  const chip = findIn(panel.nodes['.jev-chips'], '.jev-xchip');
  assert.ok(chip);
  const beforeChip = panel.calls.length;
  await chip.onclick();
  const chipWrite = panel.calls.slice(beforeChip).find(c => c.payload && c.payload.action === 'write');
  assert.ok(chipWrite);
  assert.equal(chipWrite.payload.revision, 'r1');
  await settle(panel);
});

test('a background refresh does not replace unsaved band order edits', async () => {
  const panel = createPanel({ tuning: { current: { light: ['A', 'B'], medium: [], heavy: [] } } });
  await settle(panel);
  const up = findAttr(panel.nodes['.jev-tuning'], 'aria-label', 'move B up in light');
  assert.ok(up);
  up.onclick();
  panel.responses.tuning = () => baseTuning({
    current: { light: ['A', 'B'], medium: [], heavy: [] },
    stats: { A: { ok: 1, fail: 0 } },
  });
  await panel.root.__jevInit.refresh();
  const before = panel.calls.length;
  await panel.nodes['.jev-tune-apply'].onclick();
  const write = panel.calls.slice(before).find(c => c.payload && c.payload.action === 'write_band_orders');
  assert.ok(write);
  assert.deepEqual(write.payload.band_orders.light, ['B', 'A']);
  assert.equal(write.payload.revision, 'r1');
  await settle(panel);
});

test('policy revision change refreshes presets exactly once per cycle', async () => {
  const panel = createPanel();
  await settle(panel);
  const presetsCalls = () => panel.calls.filter(c => (c.path || '').endsWith('/routing_presets')).length;
  const before = presetsCalls();
  panel.responses.tuning = () => baseTuning({ revision: 'r2', stats: { A: { ok: 1, fail: 0 } } });
  await panel.root.__jevInit.refresh();
  assert.equal(presetsCalls() - before, 1);
});
test('refresh must not silently rebase a dirty order onto a newer policy', async () => {
  const panel = createPanel({ tuning: { current: { light: ['A','B'] } } });
  await settle(panel);
  findAttr(panel.nodes['.jev-tuning'], 'aria-label', 'move B up in light').onclick();
  panel.responses.tuning = () => baseTuning({ revision:'r2', current:{light:['C']} });
  await panel.root.__jevInit.refresh();
  await panel.nodes['.jev-tune-apply'].onclick();
  assert.equal(panel.calls.some(c => c.payload.action === 'write_band_orders' && c.payload.revision !== 'r1'), false);
});

test('missing policy shows metrics read-only and restores controls after setup', async () => {
  const panel = createPanel({tuning:{revision:null,current:{light:['A']},stats:{A:{ok:4,fail:2}}}});
  await settle(panel);
  const box = panel.nodes['.jev-tuning'];
  assert.equal(findIn(box,'.jev-band-preset')?.textContent,'A');
  assert.equal(panel.nodes['.jev-tune-apply'].disabled,true);
  panel.responses.tuning = () => baseTuning({current:{light:['A']},stats:{A:{ok:4,fail:2}}});
  await panel.root.__jevInit.refresh();
  assert.equal(panel.nodes['.jev-tune-apply'].disabled,false);
});

test('loss of revision revokes old write access without rebasing a draft',async () => {
  const panel=createPanel({tuning:{current:{light:['A','B']}}});
  await settle(panel);
  findAttr(panel.nodes['.jev-tuning'],'aria-label','move B up in light').onclick();
  panel.responses.tuning=()=>baseTuning({revision:null});
  await panel.root.__jevInit.refresh();
  await panel.nodes['.jev-tune-apply'].onclick();
  assert.equal(panel.calls.some(c=>c.payload.action==='write_band_orders'),false);
});

test('replacement policy cannot inherit a pre-outage draft', async () => {
  const p = createPanel({tuning:{current:{light:['A','B']}}});
  await settle(p);
  findAttr(p.nodes['.jev-tuning'],'aria-label','move B up in light').onclick();
  for (const revision of [null, 'replacement']) {
    p.responses.tuning = () => baseTuning({revision});
    await p.root.__jevInit.refresh();
  }
  await p.nodes['.jev-tune-apply'].onclick();
  assert.equal(p.calls.filter(c => c.payload.action === 'write_band_orders').length, 0);
});
