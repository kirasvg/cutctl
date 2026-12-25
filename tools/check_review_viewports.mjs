// Run against a local Studio review server with rendered media. Requires Node 22+ and Chrome.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdtemp, mkdir, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';

const [url, out, mode] = process.argv.slice(2);
if (!url || !out || !/^http:\/\/127\.0\.0\.1:\d+\/?$/.test(url) || (mode && mode !== '--timeline')) {
  throw new Error('Usage: node tools/check_review_viewports.mjs http://127.0.0.1:PORT/ NEW_DIR [--timeline]');
}
await mkdir(out);
const profile = await mkdtemp(join(tmpdir(), 'studio-review-chrome-'));
const chrome = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const child = spawn(chrome, ['--headless', '--no-first-run', '--disable-background-networking',
  '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank'],
  {stdio: ['ignore', 'ignore', 'pipe']});
let diagnostics = '';
child.stderr.on('data', chunk => { diagnostics = (diagnostics + chunk).slice(-8000); });
const closed = new Promise(resolve => child.once('close', resolve));
child.once('error', error => { diagnostics += error.message; });

async function until(fn, why, check = () => {}) {
  for (let i = 0; i < 120; i++) {
    check();
    const result = await fn();
    if (result) return result;
    await delay(100);
  }
  throw new Error(why);
}

let socket;
try {
  const port = await until(async () => {
    try { return (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }, 'Chrome did not open a headless debugger', () => {
    if (child.exitCode !== null || child.signalCode || diagnostics.includes('spawn ')) {
      throw new Error('Chrome did not start: ' + (child.signalCode || child.exitCode || diagnostics));
    }
  });
  const pages = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json();
  socket = new WebSocket(pages.find(tab => tab.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once: true});
    socket.addEventListener('error', reject, {once: true});
  });
  let serial = 0;
  const waiting = new Map();
  socket.addEventListener('message', ({data}) => {
    const response = JSON.parse(data);
    const callback = waiting.get(response.id);
    if (callback) callback(response);
  });
  function call(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++serial;
      const timer = setTimeout(() => { waiting.delete(id); reject(new Error('Timeout: ' + method)); }, 10000);
      waiting.set(id, response => {
        clearTimeout(timer); waiting.delete(id);
        if (response.error) reject(new Error(response.error.message));
        else resolve(response.result);
      });
      socket.send(JSON.stringify({id, method, params}));
    });
  }
  async function evaluate(fn) {
    const result = await call('Runtime.evaluate', {expression: '(' + fn + ')()', awaitPromise: true,
      returnByValue: true});
    if (result.exceptionDetails) throw new Error(result.result.description);
    return result.result.value;
  }
  if (mode === '--timeline') {
    await call('Page.addScriptToEvaluateOnNewDocument', {
      source: `localStorage.setItem('studio.review.ui.v1', JSON.stringify({
        panelClosed:false, hidden:[], height:'normal', scrollY:64, focus:false, timelineHeight:260
      }));`
    });
  }
  const results = [];
  for (const [width, height] of [[320, 812], [375, 812], [768, 1024], [1440, 900]]) {
    const phone = width <= 600;
    const pageURL = new URL(url);
    pageURL.searchParams.set('viewport', width + 'x' + height);
    await call('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: phone});
    await call('Emulation.setTouchEmulationEnabled', {enabled: phone});
    await call('Page.navigate', {url: pageURL.href});
    await until(async () => {
      try {
        const location = await evaluate(() => document.querySelector('#video')?.readyState >= 2
          && performance.getEntriesByType('navigation')[0]?.name);
        return location === pageURL.href;
      } catch (error) {
        if (!/context/i.test(error.message)) throw error;
        return false;
      }
    }, 'Review requires a served edit with a rendered revision');
    const typography = await evaluate(async () => {
      const faces = ['400 14px "IBM Plex Sans"', '500 14px "IBM Plex Sans"', '400 14px "IBM Plex Mono"'];
      return Promise.all(faces.map(async face => (await document.fonts.load(face)).some(font => font.status === 'loaded')));
    });
    const result = await evaluate(() => {
      const el = id => document.getElementById(id) || (() => { throw new Error('Missing element #' + id); })();
      const rect = id => el(id).getBoundingClientRect().toJSON();
      const visible = id => el(id).getClientRects().length > 0;
      const doc = document.documentElement;
      return {width: innerWidth, scrollWidth: Math.max(doc.scrollWidth, document.body.scrollWidth),
        monitor: rect('monitor'), video: rect('video'), transport: rect('transport'), panel: rect('right'),
        timeline: rect('timeline'), hint: rect('selInfo'), controls: rect('tlControls'), rail: rect('tools'),
        focus: rect('focusBtn'), panelButton: rect('panelBtn'), project: visible('projectMenuBtn'),
        selects: visible('projectOptions'),
        targets: [...document.querySelectorAll('#tlControls > button,#tracksBtn,#tools button,#focusBtn,#panelBtn,#transport button,.tabs button')]
          .filter(node => node.getClientRects().length)
          .map(node => [node.id || node.dataset.act || node.dataset.tool || node.textContent, node.offsetWidth, node.offsetHeight])};
    });
    result.typography = typography;

    result.shortcuts = await evaluate(() => {
      const visible = node => node.getClientRects().length > 0;
      const composerHint = document.querySelector('#tab-notes .keyboard-hint');
      const finePointer = matchMedia('(hover: hover) and (pointer: fine)').matches;
      const help = document.querySelector('#help');
      document.querySelector('#helpBtn').click();
      const helpTable = visible(help.querySelector('table'));
      document.querySelector('#helpClose').click();
      return {finePointer, composerHint: getComputedStyle(composerHint).display !== 'none',
        helpTable};
    });
    if (phone) assert.equal(result.shortcuts.finePointer, false, 'Touch emulation must use a coarse pointer');
    assert.equal(result.shortcuts.composerHint, result.shortcuts.finePointer);
    assert.ok(result.shortcuts.helpTable, 'Help must expose shortcuts on touch and desktop');
    if (mode === '--timeline') {
      result.canvas = await evaluate(() => {
        const scrollbar = document.querySelector('#tlScroll');
        drawBase();
        const {ruler, notes, layers, lanes} = LAYOUT;
        const scrollTop = scrollbar.scrollTop;
        const glyphs = (x, y, w, h) => bctx.getImageData(x, y, w, h).data
          .filter((value, i) => i % 4 === 0 && value > 75).length;
        const notesGlyphPixels = glyphs(12, notes.y + 2, 56, notes.h - 4);
        const layerPixels = lanes.items.map(it => {
          const left = Math.max(HEAD, Math.round(fx(it.a)));
          const right = Math.min(base.width, Math.round(fx(it.b)));
          const y = layerY(layers, it);
          return {label:it.label, glyphPixels:glyphs(left + 2, y + 1, right - left - 4, LAYER_HEIGHT - 2),
            fill:[...bctx.getImageData(left + 2, y + 4, 1, 1).data].slice(0, 3)};
        });
        scrollbar.scrollTop = 12;
        drawBase();
        const scrolledNotesTop = LAYOUT.notes.y;
        scrollbar.scrollTop = 0;
        drawBase();
        return {scrollTop, notesTop:notes.y, rulerHeight:ruler.h, notesGlyphPixels, layerPixels, scrolledNotesTop};
      });
    }
    const shot = await call('Page.captureScreenshot', {format: 'png'});
    await writeFile(join(out, width + 'x' + height + '.png'), Buffer.from(shot.data, 'base64'));
    if (phone) {
      const {cssContentSize} = await call('Page.getLayoutMetrics');
      const full = await call('Page.captureScreenshot', {format: 'png', captureBeyondViewport: true,
        clip: {x: 0, y: 0, width, height: cssContentSize.height, scale: 1}});
      await writeFile(join(out, width + 'x' + height + '-full.png'), Buffer.from(full.data, 'base64'));
    }
    try {
      assert.equal(result.width, width);
      assert.equal(result.scrollWidth, width);
      assert.ok(result.video.width > 10 && result.video.height > 10);
      assert.ok(result.panelButton.x >= 0 && result.panelButton.right <= width);
      assert.ok(typography.every(Boolean), 'Plex regular, medium or mono did not load');
      assert.equal(result.selects, false); assert.equal(result.project, true);
      if (mode === '--timeline') {
        const {scrollTop, notesTop, rulerHeight, notesGlyphPixels, layerPixels, scrolledNotesTop} = result.canvas;
        assert.equal(scrollTop, 0);
        assert.equal(notesTop, rulerHeight);
        assert.equal(scrolledNotesTop, notesTop - 12);
        assert.ok(notesGlyphPixels > 20);
        assert.equal(layerPixels.length, 2, 'Use the R24 two-layer fixture');
        for (const layer of layerPixels) {
          assert.ok(layer.glyphPixels > 20, 'Missing glyph pixels for ' + layer.label);
          assert.deepEqual(layer.fill, [35, 35, 37], 'Wrong canvas fill for ' + layer.label);
        }
      }
      await call('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9});
      await call('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9});
      result.keyboard = await evaluate(() => {
        const el = id => document.getElementById(id) || (() => { throw new Error('Missing element #' + id); })();
        const failure = [];
        const visited = new Set();
        const checkFocus = () => {
          for (const node of document.querySelectorAll('button, select, input, textarea, summary, a[href], [tabindex]')) {
            const shut = node.closest('details:not([open])');
            // Chrome lays out closed <details> content but will not focus it; only its summary is reachable.
            if (shut && !(node.tagName === 'SUMMARY' && node.parentElement === shut)) continue;
            if (visited.has(node) || node.tabIndex < 0 || node.disabled || node.closest('[inert]') || !node.getClientRects().length) continue;
            visited.add(node);
            node.focus({preventScroll: true});
            const style = getComputedStyle(node);
            if (document.activeElement !== node || !node.matches(':focus-visible') || style.outlineStyle !== 'solid'
              || parseFloat(style.outlineWidth) < 2 || style.outlineColor !== 'rgb(255, 106, 61)')
              failure.push(node.id || node.getAttribute('aria-label') || node.textContent.trim());
          }
        };
        checkFocus();
        const closed = [...document.querySelectorAll('details:not([open])')].filter(d => d.getClientRects().length);
        closed.forEach(d => { d.open = true; });
        checkFocus();
        closed.forEach(d => { d.open = false; });
        el('projectMenuBtn').click();
        checkFocus();
        const projectOpen = el('editSel').offsetWidth >= 44 && el('revSel').offsetWidth >= 44
          && document.documentElement.scrollWidth === innerWidth;
        el('projectMenuBtn').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
        const projectEscape = el('projectMenuBtn').getAttribute('aria-expanded') === 'false'
          && document.activeElement === el('projectMenuBtn');
        for (const id of ['tracksBtn', 'transportMore']) {
          if (!el(id).getClientRects().length) continue;
          el(id).focus();
          el(id).click();
          checkFocus();
          el(id).dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
        }
        el('helpBtn').focus();
        el('helpBtn').click();
        checkFocus();
        const helpOpen = el('app').inert && document.activeElement === el('helpClose');
        const shortcutsVisible = Boolean(el('help').querySelector('table')?.getClientRects().length);
        el('helpClose').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
        const helpEscape = !el('app').inert && document.activeElement === el('helpBtn');
        window.scrollTo(0, 0);
        return {checked:visited.size, failure, projectOpen, projectEscape, helpOpen, helpEscape,
          shortcutsVisible};
      });
      assert.deepEqual(result.keyboard.failure, []);
      assert.ok(result.keyboard.checked > 12);
      assert.ok(['projectOpen', 'projectEscape', 'helpOpen', 'helpEscape'].every(key => result.keyboard[key]));
      assert.ok(result.keyboard.shortcutsVisible, 'Help must list shortcuts on touch and desktop (W3)');
      if (!phone) {
        assert.ok(result.monitor.right <= result.panel.left);
        results.push(result);
        continue;
      }
      assert.ok(result.monitor.bottom <= result.transport.top && result.transport.bottom <= result.panel.top
        && result.panel.bottom <= result.timeline.top);
      assert.ok(result.rail.right <= result.focus.left && result.video.top >= result.rail.bottom);
      assert.ok(result.hint.bottom <= result.controls.top);
      assert.ok(result.targets.every(([, w, h]) => w >= 44 && h >= 44), JSON.stringify(result.targets));
      const controls = await evaluate(() => {
        const el = id => document.getElementById(id) || (() => { throw new Error('Missing element #' + id); })();
        el('panelBtn').click();
        const collapsed = el('right').offsetHeight === 0;
        el('panelBtn').click();
        el('tabButton-inspect').click();
        const tab = el('tabButton-inspect').getAttribute('aria-selected') === 'true';
        el('tabButton-notes').click();
        el('focusBtn').click();
        const focus = el('timeline').offsetHeight === 0;
        el('focusBtn').click();
        window.scrollTo(0, 0);
        return [collapsed, tab, focus];
      });
      assert.ok(controls.every(Boolean), JSON.stringify(controls));
      result.phoneControls = controls;
    } catch (error) {
      result.failure = error.message;
    }
    results.push(result);
  }
  await writeFile(join(out, 'report.json'), JSON.stringify(results, null, 2) + '\n');
  assert.ok(results.every(result => !result.failure), 'Review viewport checks failed. See report.json and screenshots.');
} finally {
  socket?.close();
  if (child.exitCode === null && child.signalCode === null) child.kill();
  await closed;
  await writeFile(join(out, 'chrome.log'), diagnostics);
  await rm(profile, {recursive: true, force: true});
}
