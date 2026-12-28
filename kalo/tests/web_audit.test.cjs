const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function harness() {
  const ids = new Map(), timers = new Map(), calls = [];
  let nextTimer = 0;
  class Element {
    constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.events = {}; this.value = ''; this.disabled = false; this.classList = {add(){}, remove(){}, toggle(){}}; }
    setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'id') ids.set(v, this); }
    getAttribute(k) { return this.attrs[k]; }
    appendChild(child) { this.children.push(child); return child; }
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); }
    get firstChild() { return this.children[0]; }
    addEventListener(type, fn) { this.events[type] = fn; }
    dispatchEvent(event) { return this.events[event.type]?.(event); }
    focus() {}
  }
  const window = { location: {hash:''}, addEventListener(){}, sessionStorage: {setItem(){}, removeItem(){}, getItem(){return null;}} };
  const context = {
    window, document: { readyState: 'loading', addEventListener(){}, getElementById: id => ids.get(id) || null,
      createElement: tag => new Element(tag), createTextNode: text => ({textContent: text}), querySelectorAll: () => [] },
    navigator: {}, console, URL, Blob, FormData, Intl, Date, Event,
    setTimeout: (fn, delay) => { const id = ++nextTimer; timers.set(id, {fn, delay}); return id; },
    clearTimeout: id => timers.delete(id), setInterval: () => ++nextTimer, clearInterval(){},
    fetch: async (url, options) => { calls.push({url, options}); return {ok: true, status: 200, text: async () => JSON.stringify(context.response || {id:'t', state:'running'})}; }
  };
  let source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
  source = source.replace('  if (document.readyState === "loading") {', '  window.audit = {appState, renderDecisionCard, renderCollectingAssist, renderCurrentTask, runnerLink, syncPolling, clearPolling, setTask, startDictateTaskRecording, stopRecording, init};\n  if (document.readyState === "loading") {');
  vm.runInNewContext(source, context);
  function find(node, predicate) { if (predicate(node)) return node; for (const child of node.children || []) { const found = find(child, predicate); if (found) return found; } }
  async function fireTimer() { const entry = timers.entries().next().value; assert.ok(entry); timers.delete(entry[0]); await entry[1].fn(); }
  return { ...window.audit, context, ids, timers, calls, Element, find, fireTimer };
}
const flush = () => new Promise(resolve => setImmediate(resolve));

for (const hours of [null, 0.5, 240]) {
  test(`Start preserves untouched deadline ${hours}`, async () => {
    const h = harness();
    const task = {id:'t', state:'decided', mode:'direct', hours_left:hours};
    h.appState.task = task;
    const card = h.renderDecisionCard(task);
    const start = h.find(card, n => n.textContent === 'Start');
    start.events.click({currentTarget:start});
    await flush();
    assert.equal(h.calls.length, 1);
    assert.equal(h.calls[0].url, '/tasks/t/start');
  });
}

test('Explicit slider movement saves deadline before starting', async () => {
  const h = harness();
  const task = {id:'t', state:'decided', mode:'direct', hours_left:null};
  h.appState.task = task;
  const card = h.renderDecisionCard(task);
  const slider = h.ids.get('live-deadline-slider');
  slider.value = '24';
  slider.events.input();
  h.context.response = {...task, hours_left:24};
  h.find(card, n => n.textContent === 'Start').events.click({});
  await flush();
  assert.equal(h.calls[0].url, '/tasks/t/deadline');
  assert.equal(JSON.parse(h.calls[0].options.body).hours_left, 24);
  assert.equal(h.calls[1].url, '/tasks/t/start');
});

test('Busy click leaves Start usable', () => {
  const h = harness();
  const card = h.renderDecisionCard({id:'t', state:'decided', mode:'direct', hours_left:1});
  const start = h.find(card, n => n.textContent === 'Start');
  h.appState.busy = true;
  start.events.click({currentTarget:start});
  assert.equal(start.disabled, false);
  assert.equal(h.calls.length, 0);
});

test('Assist selection and reason survive same-state render', () => {
  const h = harness();
  const task = {id:'t', state:'collecting', mode:'assist', prompt:{options:['Use a cache']}};
  const first = h.renderCollectingAssist(task);
  h.find(first, n => n.textContent === 'Use a cache').events.click();
  const reason = h.ids.get('assist-reason-text');
  reason.value = 'Preserve this reason';
  reason.events.input({target:reason});
  h.renderCollectingAssist(task);
  assert.equal(h.ids.get('assist-reason-text').value, 'Preserve this reason');
  assert.equal(h.appState.assistOptionId, 'opt_0');
});

test('Runner links accept only HTTP protocols', () => {
  const h = harness();
  assert.equal(h.runnerLink({runner_url:'javascript:alert(1)'}), null);
  const link = h.runnerLink({runner_url:'http://localhost:3000/world?quest=q1'});
  assert.equal(link.attrs.rel, 'noopener noreferrer');
});

test('Awaiting approval has no Just do it button', () => {
  const h = harness();
  const root = new h.Element('div'); h.ids.set('current-task-root', root);
  h.appState.task = {id:'t', state:'awaiting_approval', high_risk:true};
  h.renderCurrentTask();
  assert.equal(h.find(root, n => n.textContent === 'Just do it'), undefined);
});

test('Polling stays single-flight and leaves unchanged DOM intact', async () => {
  const h = harness();
  const root = new h.Element('div'); root.appendChild({textContent:'sentinel'}); h.ids.set('current-task-root', root);
  h.appState.task = {id:'t', state:'running'};
  let finish;
  h.context.fetch = () => { h.calls.push({}); return new Promise(resolve => { finish = resolve; }); };
  h.syncPolling();
  const polling = h.fireTimer();
  assert.equal(h.timers.size, 0);
  assert.equal(h.calls.length, 1);
  finish({ok:true, text:async () => JSON.stringify({id:'t', state:'running'})});
  await polling;
  assert.equal(root.children[0].textContent, 'sentinel');
  assert.equal(h.timers.size, 1);
});

test('Polling backs off on transient errors and stops on missing task', async () => {
  const h = harness(); h.appState.task = {id:'t', state:'running'};
  h.context.fetch = async () => ({ok:false, status:500, text:async () => '{}'});
  h.syncPolling(); await h.fireTimer();
  assert.equal([...h.timers.values()][0].delay, 3000);
  h.context.fetch = async () => ({ok:false, status:404, text:async () => '{}'});
  await h.fireTimer();
  assert.equal(h.timers.size, 0);
});

function recordingHarness() {
  const h = harness();
  h.context.navigator.mediaDevices = {getUserMedia:async () => ({getTracks:() => [{stop(){}}]})};
  class Recorder {
    static isTypeSupported(type) { return type === 'audio/mp4'; }
    constructor(stream, options) { this.mimeType = options?.mimeType || 'audio/mp4'; this.state = 'inactive'; this.events = {}; }
    addEventListener(type, fn) { this.events[type] = fn; }
    start() { this.state = 'recording'; }
    stop() { this.state = 'inactive'; this.events.dataavailable({data:new Blob(['audio'], {type:this.mimeType})}); return this.events.stop(); }
  }
  h.context.MediaRecorder = Recorder;
  return h;
}

test('Cancelled dictation never uploads', async () => {
  const h = recordingHarness();
  h.startDictateTaskRecording(new h.Element('button'), new h.Element('span'), new h.Element('textarea'));
  await flush(); h.stopRecording(true); await flush();
  assert.equal(h.calls.length, 0);
});

test('MP4 dictation uses matching filename', async () => {
  const h = recordingHarness(); h.context.response = {ok:true, no_speech:true};
  h.startDictateTaskRecording(new h.Element('button'), new h.Element('span'), new h.Element('textarea'));
  await flush(); h.stopRecording(false); await flush();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].options.body.get('file').name, 'task.mp4');
});

test('First boot establishes identity before other fetches', async () => {
  const h = harness();
  let finishHealth;
  h.context.fetch = async url => {
    h.calls.push({url});
    if (url === '/health') return new Promise(resolve => {finishHealth = resolve;});
    return {ok:true, text:async () => JSON.stringify({skills:[], language:'en-IN', languages:[]})};
  };
  const boot = h.init();
  await flush();
  assert.deepEqual(h.calls.map(call => call.url), ['/health']);
  finishHealth({ok:true, text:async () => JSON.stringify({runner:'demo'})});
  await boot;
  assert.deepEqual(h.calls.map(call => call.url), ['/health', '/language', '/skills']);
});

test('Cancelled in-flight dictation response cannot replace task text', async () => {
  const h = recordingHarness();
  const textarea = new h.Element('textarea'); textarea.value = 'Keep this task';
  let finish;
  h.context.fetch = () => new Promise(resolve => { finish = resolve; });
  h.startDictateTaskRecording(new h.Element('button'), new h.Element('span'), textarea);
  await flush(); h.stopRecording(false); await flush();
  h.stopRecording(true);
  finish({ok:true, text:async () => JSON.stringify({ok:true, task_text:'Old dictation'})});
  await flush();
  assert.equal(textarea.value, 'Keep this task');
});
