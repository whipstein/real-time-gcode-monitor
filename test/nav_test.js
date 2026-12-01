// Mouse navigation, set the way OrcaSlicer's Preferences -> Control has it: Left, Middle and Right Mouse Drag are each None, Pan
// or Rotate (OrcaSlicer starts with Rotate, Pan, Pan), the rotate button pans while Shift/Ctrl/Cmd is held, and "Reverse
// direction of zoom with mouse wheel" flips the wheel.
const assert = require('assert');
const fs = require('fs');
const C = require('../src/core.js');
const map = (left, middle, right) => ({ left, middle, right });

// OrcaSlicer's defaults
assert.deepStrictEqual(C.DRAG_DEFAULTS, map('rotate', 'pan', 'pan'));
for (const none of [undefined, null, {}, 'x', 7, []]) assert.deepStrictEqual(C.dragMap(none), map('rotate', 'pan', 'pan'), 'no setting means OrcaSlicer\'s defaults: ' + JSON.stringify(none));
assert.strictEqual(C.navMode(0, false), 'rotate', 'left rotates');
assert.strictEqual(C.navMode(1, false), 'pan', 'middle pans');
assert.strictEqual(C.navMode(2, false), 'pan', 'right pans');
assert.strictEqual(C.navMode(0, true), 'pan', 'Shift/Ctrl/Cmd + left pans');
assert.strictEqual(C.navMode(1, true), 'pan');
assert.strictEqual(C.navMode(2, true), 'pan', 'a modifier does not turn a pan button into anything else');

// every setting of every button: None does nothing, Pan pans, Rotate rotates (and pans with a modifier)
for (const [b, key] of [[0, 'left'], [1, 'middle'], [2, 'right']]) {
  for (const act of ['none', 'pan', 'rotate']) {
    const m = map('pan', 'pan', 'pan'); m[key] = act;
    for (const mod of [false, true]) {
      const want = act === 'none' ? null : act === 'pan' ? 'pan' : mod ? 'pan' : 'rotate';
      assert.strictEqual(C.navMode(b, mod, m), want, key + ' = ' + act + (mod ? ' with a modifier' : ''));
    }
  }
}
// the buttons do not affect each other
assert.deepStrictEqual([0, 1, 2].map(b => C.navMode(b, false, map('pan', 'rotate', 'none'))), ['pan', 'rotate', null]);
assert.deepStrictEqual([0, 1, 2].map(b => C.navMode(b, false, map('none', 'none', 'rotate'))), [null, null, 'rotate']);
for (const m of [undefined, map('rotate', 'pan', 'pan'), map('none', 'none', 'none')]) for (const b of [3, 4, -1, undefined, null]) assert.strictEqual(C.navMode(b, false, m), null, 'other buttons do nothing: ' + b);

// a partly saved or damaged setting falls back, button by button
assert.deepStrictEqual(C.dragMap({ left: 'pan' }), map('pan', 'pan', 'pan'));
assert.deepStrictEqual(C.dragMap({ left: 'zoom', middle: 'rotate', right: 3 }), map('rotate', 'rotate', 'pan'));
// it is a copy: changing what comes back changes nothing else
const copy = C.dragMap(); copy.left = 'none';
assert.strictEqual(C.dragMap().left, 'rotate'); assert.strictEqual(C.DRAG_DEFAULTS.left, 'rotate');

// the older single "swap pan and rotate" switch still works until the three are set
assert.deepStrictEqual(C.dragMap(null, true), map('pan', 'pan', 'rotate'));
assert.deepStrictEqual(C.dragMap({}, true), map('pan', 'pan', 'rotate'));
assert.deepStrictEqual(C.dragMap(undefined, false), map('rotate', 'pan', 'pan'));
assert.deepStrictEqual(C.dragMap({ left: 'rotate' }, true), map('rotate', 'pan', 'pan'), 'once a button is set, the old switch is ignored');
assert.strictEqual(C.navMode(0, false, true), 'pan'); assert.strictEqual(C.navMode(2, false, true), 'rotate'); assert.strictEqual(C.navMode(2, true, true), 'pan');
assert.strictEqual(C.navMode(0, false, false), 'rotate');

// the wheel: scrolling away from you (negative deltaY) zooms in; reversing flips it; lines and pages count for more; one event is capped
assert.ok(C.wheelZoomFactor(-100, 0, false) < 1, 'forward zooms in');
assert.ok(C.wheelZoomFactor(100, 0, false) > 1, 'back zooms out');
assert.ok(C.wheelZoomFactor(-100, 0, true) > 1 && C.wheelZoomFactor(100, 0, true) < 1, 'reversed');
assert.ok(Math.abs(C.wheelZoomFactor(100, 0, false) * C.wheelZoomFactor(100, 0, true) - 1) < 1e-12, 'reversing gives the opposite step');
assert.ok(Math.abs(C.wheelZoomFactor(3, 1, false) - C.wheelZoomFactor(99, 0, false)) < 1e-12, 'a line is 33 pixels');
assert.strictEqual(C.wheelZoomFactor(1e6, 0, false), C.wheelZoomFactor(400, 0, false), 'capped');
assert.strictEqual(C.wheelZoomFactor(undefined, 0, false), 1); assert.strictEqual(C.wheelZoomFactor(NaN, 0, true), 1);

// the page really uses it, with what is saved, on every press and every wheel event
const app = fs.readFileSync(__dirname + '/../src/app.js', 'utf8');
const page = fs.readFileSync(__dirname + '/../src/page.html', 'utf8');
const plug = fs.readFileSync(__dirname + '/../src/plugin.py', 'utf8');
assert.ok(/C\.navMode\(e\.button,[^;]*C\.dragMap\(prefs\.drag, prefs\.swapMouse\)\)/.test(app), 'the camera controls use C.navMode with the saved mapping');
assert.ok(/C\.wheelZoomFactor\(e\.deltaY, e\.deltaMode, !!prefs\.reverseWheel\)/.test(app), 'the wheel uses the saved direction');
assert.ok(!/const panBtn = e\.button === 2/.test(app) && !/'dolly'|"dolly"/.test(app + fs.readFileSync(__dirname + '/../src/core.js', 'utf8')), 'no fixed mapping, no drag-zoom left over');
for (const id of ['dragLeft', 'dragMiddle', 'dragRight']) {
  const sel = (page.match(new RegExp('<select id="' + id + '">(.*?)</select>')) || [])[1] || '';
  assert.deepStrictEqual([...sel.matchAll(/value="(\w+)"/g)].map(m => m[1]), ['none', 'pan', 'rotate'], id + ' offers what OrcaSlicer offers');
}
assert.ok(/id="vMouse"/.test(page) && /id="wheelRevChk"/.test(page) && !/id="swapChk"/.test(page), 'the corner button, the wheel checkbox, and no old swap checkbox');
assert.ok(/\$\('dragLeft'\)\.onchange/.test(app) && /\$\('dragMiddle'\)\.onchange/.test(app) && /\$\('dragRight'\)\.onchange/.test(app) && /\$\('wheelRevChk'\)\.onchange/.test(app), 'each option sets its preference');
assert.ok(/drag: \{\}, reverseWheel: false/.test(app) && /"drag": \{\}, "reverseWheel": False/.test(plug), 'the page and the plugin both keep the two preferences');
console.log('navigation: ok');
