// The Fixed view: when does the scene draw the bed sliding under the nozzle?
const assert = require('assert');
const C = require('../src/core.js');

// printer motion "auto" follows the profile, "bed" and "head" force it; "Fixed" overrides all of them
for (const profile of [true, false, undefined]) {
  assert.strictEqual(C.bedSlides('auto', false, profile), !!profile, 'auto follows the printer profile');
  assert.strictEqual(C.bedSlides('bed', false, profile), true, 'bed: the bed slides');
  assert.strictEqual(C.bedSlides('head', false, profile), false, 'head: the head moves');
  for (const motion of ['auto', 'bed', 'head', undefined]) {
    assert.strictEqual(C.bedSlides(motion, true, profile), false, `Fixed keeps the bed still (motion ${motion}, profile ${profile})`);
  }
}
assert.strictEqual(C.bedSlides(undefined, false, true), true, 'no motion setting means auto');
assert.strictEqual(C.bedSlides('auto', false, null), false, 'no job yet: nothing slides');
console.log('fixed view: ok');
