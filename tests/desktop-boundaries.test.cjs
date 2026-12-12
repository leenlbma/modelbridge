'use strict';
// These tests execute the actual entry points with a simulated Electron host.
// They exercise application policy; they do not run Electron or a macOS GUI.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const vm = require('node:vm');
const { setImmediate: nextTurn } = require('node:timers/promises');

const DESKTOP = path.join(__dirname, '..', 'desktop');
const PAGE = 'modelbridge://app/index.html';

async function mainFixture({ writeText = async () => {} } = {}) {
  const handlers = new Map(), protocols = new Map(), startupErrors = [];
  const windows = [], permissions = {}, appEvents = new Map();
  const backendCalls = [], writes = [], schemes = [];
  const electron = {
    app: {
      setName() {}, setPath() {}, setAboutPanelOptions() {},
      getPath: () => '/modelbridge-test-placeholder', getVersion: () => '0.3.2',
      requestSingleInstanceLock: () => true, whenReady: () => Promise.resolve(),
      on: (name, callback) => appEvents.set(name, callback), quit() {}
    },
    BrowserWindow: class {
      constructor(options) {
        this.options = options;
        this.events = new Map();
        this.contentEvents = new Map();
        this.webContents = {
          mainFrame: { url: PAGE },
          setWindowOpenHandler: callback => { this.openWindow = callback; },
          on: (name, callback) => this.contentEvents.set(name, callback), send() {}
        };
        windows.push(this);
      }
      on(name, callback) { this.events.set(name, callback); }
      once(name, callback) { this.events.set(name, callback); }
      loadURL(url) { this.loadedURL = url; return Promise.resolve(); }
      isDestroyed() { return false; }
      show() {}
    },
    Menu: { buildFromTemplate: value => value, setApplicationMenu() {} },
    Tray: class { on() {} setToolTip() {} setContextMenu() {} },
    nativeImage: { createFromPath: () => ({ setTemplateImage() {} }) },
    ipcMain: {
      handle: (name, callback) => handlers.set(name, callback), on() {}
    },
    protocol: {
      registerSchemesAsPrivileged: value => schemes.push(...value),
      handle: (name, callback) => protocols.set(name, callback)
    },
    dialog: {
      showErrorBox: (...args) => startupErrors.push(args),
      showMessageBox: async () => ({ response: 0 }),
      showSaveDialog: async () => ({ canceled: true })
    },
    clipboard: { writeText: text => { writes.push(text); return writeText(text); } },
    session: { defaultSession: {
      setPermissionRequestHandler: callback => { permissions.request = callback; },
      setPermissionCheckHandler: callback => { permissions.check = callback; }
    } }
  };
  class BridgeError extends Error {}
  class Backend {
    async call(...args) { backendCalls.push(args); return { configured: false }; }
  }
  class Setup {
    constructor() { this.running = false; }
    async state() { return { phase: 'unavailable' }; }
  }
  vm.runInNewContext(await fs.readFile(path.join(DESKTOP, 'main.cjs'), 'utf8'), {
    require: name => {
      if (name === 'electron') return electron;
      if (name === './backend.cjs') return { Backend, BridgeError };
      if (name === './setup.cjs') return { Setup };
      return require(name);
    },
    __dirname: DESKTOP, process: { argv: ['electron', '.'] },
    URL, Response, setInterval: () => 1, clearInterval() {}
  }, { filename: 'desktop/main.cjs' });
  await nextTurn();
  assert.deepEqual(startupErrors, []);
  assert.equal(windows.length, 1);
  const win = windows[0];
  return { handlers, protocols, permissions, schemes, win, writes, backendCalls,
    event: () => ({ sender: win.webContents, senderFrame: win.webContents.mainFrame }) };
}

test('clipboard IPC reports success only after the asynchronous write completes', async () => {
  let finish;
  const pending = new Promise(resolve => { finish = resolve; });
  const fixture = await mainFixture({ writeText: () => pending });
  let settled = false;
  const result = fixture.handlers.get('bridge:copy')(fixture.event(), 'fixture clipboard text');
  result.then(() => { settled = true; });
  await nextTurn();
  assert.equal(settled, false);
  assert.deepEqual(fixture.writes, ['fixture clipboard text']);
  finish();
  assert.equal(await result, true);
});

test('clipboard failures return false without exposing native error details', async () => {
  for (const writeText of [
    async () => { throw new Error('private native detail'); },
    () => { throw new Error('private native detail'); }
  ]) {
    const fixture = await mainFixture({ writeText });
    assert.equal(await fixture.handlers.get('bridge:copy')(fixture.event(), 'fixture'), false);
  }
});

test('clipboard IPC validates type and length before writing', async () => {
  const fixture = await mainFixture();
  const copy = fixture.handlers.get('bridge:copy');
  for (const value of [undefined, null, {}, 42, 'x'.repeat(4097)]) {
    assert.equal(await copy(fixture.event(), value), false);
  }
  assert.deepEqual(fixture.writes, []);
  assert.equal(await copy(fixture.event(), 'x'.repeat(4096)), true);
  assert.equal(fixture.writes.length, 1);
});

test('all privileged IPC handlers reject other windows, subframes and untrusted URLs', async () => {
  const fixture = await mainFixture();
  const contents = fixture.win.webContents;
  fixture.backendCalls.length = 0;
  for (const handler of fixture.handlers.values()) {
    for (const event of [
      { sender: {}, senderFrame: contents.mainFrame },
      { sender: contents, senderFrame: { url: PAGE } },
      { sender: contents, senderFrame: null }
    ]) {
      await assert.rejects(async () => handler(event, 'fixture'), /Unsupported sender/);
    }
    for (const url of ['https://example.invalid/', 'modelbridge://other/index.html', PAGE + '?untrusted=1']) {
      contents.mainFrame.url = url;
      await assert.rejects(async () => handler(fixture.event(), 'fixture'), /Unsupported sender/);
    }
    contents.mainFrame.url = PAGE;
  }
  assert.deepEqual(fixture.backendCalls, []);
  assert.deepEqual(fixture.writes, []);
  contents.mainFrame.url = PAGE + '#help';
  assert.equal(await fixture.handlers.get('bridge:copy')(fixture.event(), 'fixture'), true);
});

test('window policy keeps sandboxing, context isolation and navigation restrictions', async () => {
  const { win, permissions } = await mainFixture();
  const preferences = win.options.webPreferences;
  assert.equal(preferences.sandbox, true);
  assert.equal(preferences.contextIsolation, true);
  assert.equal(preferences.nodeIntegration, false);
  assert.equal(preferences.webSecurity, true);
  assert.equal(preferences.preload, path.join(DESKTOP, 'preload.cjs'));
  assert.equal(win.loadedURL, PAGE);
  assert.equal(win.openWindow({ url: 'https://example.invalid/' }).action, 'deny');
  for (const [url, expected] of [[PAGE, false], [PAGE + '#help', false], ['https://example.invalid/', true]]) {
    let prevented = false;
    win.contentEvents.get('will-navigate')({ preventDefault() { prevented = true; } }, url);
    assert.equal(prevented, expected);
  }
  let prevented = false;
  win.contentEvents.get('will-attach-webview')({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  for (const permission of ['media', 'display-capture', 'geolocation', 'notifications', 'clipboard-read']) {
    let granted;
    permissions.request(win.webContents, permission, value => { granted = value; });
    assert.equal(granted, false);
    assert.equal(permissions.check(win.webContents, permission, 'modelbridge://app'), false);
  }
});

test('custom protocol serves only bundled allowlisted assets with restrictive CSP', async () => {
  const { protocols, schemes } = await mainFixture();
  const scheme = schemes.find(value => value.scheme === 'modelbridge');
  assert.equal(scheme.privileges.standard, true);
  assert.equal(scheme.privileges.secure, true);
  assert.notEqual(scheme.privileges.bypassCSP, true);
  const handler = protocols.get('modelbridge');
  for (const asset of ['index.html', 'app.js', 'style.css', 'icon.svg']) {
    const response = await handler({ url: 'modelbridge://app/' + asset });
    assert.equal(response.status, 200);
    const directives = response.headers.get('content-security-policy').split(';').map(value => value.trim());
    for (const directive of ["script-src 'self'", "connect-src 'none'", "frame-ancestors 'none'", "base-uri 'none'", "form-action 'none'"]) {
      assert.ok(directives.includes(directive));
    }
    assert.equal(response.headers.get('cache-control'), 'no-store');
    assert.ok((await response.text()).length > 0);
  }
  for (const url of ['modelbridge://other/index.html', 'modelbridge://app/../desktop/main.cjs', 'modelbridge://app/package.json', 'modelbridge://app/__proto__']) {
    assert.equal((await handler({ url })).status, 404);
  }
});

test('sandbox preload uses only Electron and strips IPC events from renderer callbacks', async () => {
  const calls = [], listeners = new Map();
  let api;
  vm.runInNewContext(await fs.readFile(path.join(DESKTOP, 'preload.cjs'), 'utf8'), {
    require: name => {
      assert.equal(name, 'electron');
      return {
        contextBridge: { exposeInMainWorld: (name, value) => {
          assert.equal(name, 'modelBridgeDesktop'); api = value;
        } },
        ipcRenderer: {
          invoke: (name, ...args) => { calls.push([name, ...args]); return Promise.resolve(true); },
          send: (name, ...args) => calls.push([name, ...args]),
          on: (name, callback) => { listeners.set(name, callback); }
        }
      };
    },
    process: { platform: 'darwin', argv: ['--modelbridge-version=0.3.2'] }
    // Buffer, setImmediate and Node module shims intentionally are absent,
    // matching the restricted Electron 45 sandbox preload environment.
  }, { filename: 'desktop/preload.cjs' });
  assert.equal(api.platform, 'darwin');
  assert.equal(api.version, '0.3.2');
  assert.equal(api.ipcRenderer, undefined);
  assert.equal(api.require, undefined);
  assert.equal(api.send, undefined);
  assert.equal(api.invoke, undefined);
  await api.copyText('fixture');
  await api.request('/api/status');
  assert.deepEqual(calls.slice(0, 2), [['bridge:copy', 'fixture'], ['bridge:request', '/api/status', undefined]]);
  const events = [];
  api.onSetupState((...args) => events.push(args));
  api.onNavigate((...args) => events.push(args));
  const privateEvent = { sender: 'must stay in preload' };
  const state = { phase: 'ready' };
  listeners.get('bridge:setup-state')(privateEvent, state);
  listeners.get('bridge:navigate')(privateEvent, 'help');
  listeners.get('bridge:navigate')(privateEvent, 'arbitrary-action');
  assert.deepEqual(events, [[state], ['help']]);
});
