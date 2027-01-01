/* Playback page: loads G-code, plans it (core.js) and plays it back in real time with Three.js. */
(function () {
  'use strict';
  const C = window.PlaybackCore;
  const $ = (id) => document.getElementById(id);
  const host = (window.orca && typeof window.orca.postMessage === 'function') ? window.orca : null;
  const send = (msg) => { if (host) host.postMessage(msg); };
  /* the local build (build.py --local) keeps its own browser-side preferences and says so in the about line */
  const VARIANT = window.PLAYBACK_VARIANT || '';
  const PREF_KEY = 'orca-playback' + (VARIANT ? '-' + VARIANT : '') + '-prefs';

  /* ------------------------------------------------------------------ preferences */
  const DEFAULT_PREFS = { speed: 10, color: 'feature', travel: false, layerOnly: false, follow: false,
                          motion: 'auto', lines: 'fat', timing: 'aligned', head: true, gantry: true, shade: 'tube', flags: {}, pauseOnLeave: true, pip: {}, fixed: false, printerCard: true, shadow: false, boxClosed: {}, swapMouse: false, drag: {}, reverseWheel: false, aa: 'browser', soften: false, softenMode: 'off', dbgDir: '', learn: true, learnBackground: true, learnSkip: {}, timeModel: {}, pastLook: 'ghost', timeShow: 'elapsed', view: {}, viewDefault: 'iso', camView: {}, viewBy: {} };
  let prefs = Object.assign({}, DEFAULT_PREFS);
  try { Object.assign(prefs, JSON.parse(localStorage.getItem(PREF_KEY) || '{}')); } catch (e) { /* storage may be off */ }
  let prefTimer = 0;
  function savePrefs(now) {                                       // `now`: no waiting (what was learned must not be lost with a tab that is closing)
    clearTimeout(prefTimer);
    const go = () => {
      try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch (e) { /* ignore */ }
      send({ cmd: 'save_prefs', prefs });
    };
    if (now) go(); else prefTimer = setTimeout(go, 300);
  }

  /* ------------------------------------------------------------------ small UI helpers */
  function fmtTime(s, withSec) {
    if (!isFinite(s) || s < 0) s = 0;
    s = Math.floor(s);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    if (h) return h + ':' + String(m).padStart(2, '0') + ':' + String(sec).padStart(2, '0');
    return m + ':' + String(sec).padStart(2, '0');
  }
  function fmtLong(s) {
    s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return (h ? h + 'h ' : '') + (h || m ? m + 'm ' : '') + sec + 's';
  }
  /* Messages vanish after a few seconds; the problem report keeps what was said. */
  const msgLog = [];
  function logMsg(text, kind) { msgLog.push({ at: Date.now(), kind: kind || 'info', text: String(text) }); if (msgLog.length > 80) msgLog.shift(); }
  window.addEventListener('error', (e) => logMsg((e.message || 'error') + (e.filename ? ' (' + String(e.filename).split('/').pop() + ':' + e.lineno + ')' : ''), 'script error'));
  window.addEventListener('unhandledrejection', (e) => logMsg(String((e.reason && e.reason.message) || e.reason), 'script error'));
  let toastTimer = 0;
  function toast(text, isErr) {
    logMsg(text, isErr ? 'error' : 'info');
    const t = $('toast'); t.textContent = text; t.className = 'overlay show' + (isErr ? ' err' : '');
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.className = 'overlay'; }, isErr ? 25000 : 2800);
  }
  function busy(text, frac) {
    const b = $('busy');
    if (text == null) { b.style.display = 'none'; return; }
    b.style.display = 'grid'; $('busyText').textContent = text;
    $('busyBar').style.width = Math.round((frac || 0) * 100) + '%';
  }
  const nextFrame = () => new Promise((r) => setTimeout(r, 0));

  /* ------------------------------------------------------------------ colours */
  const RANGE = ['#0b2c7a', '#135985', '#1c8891', '#04d60f', '#aaf200', '#fcf903', '#f5ce0a', '#d16830', '#c2523c', '#942616'];
  const hexRGB = (h) => { h = String(h || '#888').replace('#', ''); if (h.length === 3) h = h.split('').map(c => c + c).join('');
                          const v = parseInt(h.substring(0, 6), 16); return [((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255]; };
  const RANGE_RGB = RANGE.map(hexRGB);
  const FEAT_RGB = C.FEATURES.map(f => hexRGB(f[1]));
  function rampRGB(t, out) {
    t = Math.max(0, Math.min(1, t)) * (RANGE_RGB.length - 1);
    const i = Math.min(RANGE_RGB.length - 2, Math.floor(t)), f = t - i, a = RANGE_RGB[i], b = RANGE_RGB[i + 1];
    out[0] = a[0] + (b[0] - a[0]) * f; out[1] = a[1] + (b[1] - a[1]) * f; out[2] = a[2] + (b[2] - a[2]) * f;
  }
  function cssVar(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }

  /* ------------------------------------------------------------------ three.js scene */
  const canvas = $('gl');
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: false });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.localClippingEnabled = true;          // the model shadow is cut off below the nozzle
  const scene = new THREE.Scene();
  const BASE_FOV = 35;
  const camera = new THREE.PerspectiveCamera(BASE_FOV, 1, 0.5, 5000);
  camera.up.set(0, 0, 1);
  let viewCur = null;              // the view button whose view is on screen (see viewMark)
  const camV = { on: false, own: false, slides: null, pos: null, target: null };      // the view from the printer's camera is on (see camViewEnter); where it was put; own: it is "My view", saved with the camera's lens, not the camera's own place

  function setAspect(w, h) {                                  // the picture's shape changed: the camera's view shows its whole picture in it
    camera.aspect = w / h;
    camera.fov = camV.on ? C.camViewFov(C.camViewCfg(camRaw()), w / h) : BASE_FOV;
    camera.updateProjectionMatrix();
  }
  /* Camera like OrcaSlicer's: a turntable with Z up. The buttons do what OrcaSlicer's Preferences -> Control says (set in
     Options; by default left rotates, middle and right pan, and the rotate button pans with Shift/Ctrl/Cmd); the wheel zooms.
     - Rotation turns about the middle of the screen, at the depth of the first line straight ahead
       (or the current view centre when there is none), so the picture doesn't jump.
     - The wheel zooms toward the point under the cursor, so what you point at stays put.
     - A drag ends on pointerup, pointercancel, lost capture or window blur, and the wheel never waits
       for a drag to end, so zooming can't get stuck after a release the page didn't see. */
  const controls = (() => {
    const target = new THREE.Vector3();
    const Z = new THREE.Vector3(0, 0, 1);
    let mode = null, pointerId = null, lastX = 0, lastY = 0, changed = true;
    const pivot = new THREE.Vector3(), panPerPx = { v: 0 };
    let zoomPick = null;                 // {x, y, p}: cached point under a resting cursor
    const tmp = new THREE.Vector3(), tmp2 = new THREE.Vector3(), q = new THREE.Quaternion();
    const api = { target, enabled: true, pick: null };

    function ray(clientX, clientY) {
      const r = canvas.getBoundingClientRect();
      const ndc = new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
      camera.updateMatrixWorld();          // the camera may have moved since the last frame was drawn
      const rc = new THREE.Raycaster(); rc.setFromCamera(ndc, camera); return rc.ray;
    }
    // point on the view ray at the depth of the current target (the plane through it facing the camera)
    function onTargetPlane(rr) {
      const n = camera.getWorldDirection(tmp2);
      const denom = rr.direction.dot(n);
      const d = Math.abs(denom) > 1e-6 ? target.clone().sub(rr.origin).dot(n) / denom : target.distanceTo(camera.position);
      return rr.origin.clone().addScaledVector(rr.direction, Math.max(d, 1));
    }
    function pickAt(clientX, clientY) {
      const rr = ray(clientX, clientY);
      const hit = api.pick ? api.pick(rr) : null;
      return { hit, point: hit || null, rr };
    }
    /* The view direction is kept as two angles about the target: azimuth theta (around Z) and polar
       angle phi (0 = straight down from above). The camera's axes are built from them directly,
       never with lookAt, so straight overhead is an ordinary view: theta still says which way is up
       on screen, and the picture can't flip or flicker at the pole. */
    let theta = -2.1, phi = 0.9;
    const basis = new THREE.Matrix4(), bx = new THREE.Vector3(), by = new THREE.Vector3(), bz = new THREE.Vector3();
    function orient() {
      const st = Math.sin(theta), ct = Math.cos(theta), sp = Math.sin(phi), cp = Math.cos(phi);
      const d = Math.max(1e-6, camera.position.distanceTo(target));
      bz.set(sp * ct, sp * st, cp);                       // from the target toward the camera
      bx.set(-st, ct, 0);                                  // screen right
      by.set(-cp * ct, -cp * st, sp);                      // screen up
      camera.position.copy(target).addScaledVector(bz, d);
      basis.makeBasis(bx, by, bz); camera.quaternion.setFromRotationMatrix(basis);
      camera.updateMatrix(); changed = true;
    }
    // read the angles back after the camera was placed from outside (view buttons, tests)
    function fromCamera() {
      const v = tmp.copy(camera.position).sub(target), d = v.length();
      if (d < 1e-9) return;
      phi = Math.acos(Math.max(-1, Math.min(1, v.z / d)));
      if (Math.sin(phi) > 1e-6) theta = Math.atan2(v.y, v.x);   // at the pole keep the last azimuth
      orient();
    }
    function rotate(dx, dy) {
      const h = canvas.clientHeight || 1;
      // like OrcaSlicer: drag right swings the camera left around the print, drag down raises it (looks down more)
      theta -= 2 * Math.PI * dx / h;
      phi = Math.max(0, Math.min(Math.PI, phi - 2 * Math.PI * dy / h));
      orient();
    }
    function pan(dx, dy) {
      const right = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0);
      const up = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
      const move = right.multiplyScalar(-dx * panPerPx.v).add(up.multiplyScalar(dy * panPerPx.v));
      camera.position.add(move); target.add(move); changed = true;
    }
    function zoomAbout(p, f) {
      const dist = camera.position.distanceTo(p);
      if (f < 1 && dist * f < 0.6) f = 0.6 / Math.max(dist, 1e-6);          // don't go through what you point at
      if (f > 1 && dist * f > 4000) f = 4000 / Math.max(dist, 1e-6);
      if (Math.abs(f - 1) < 1e-6) return;
      camera.position.sub(p).multiplyScalar(f).add(p);
      target.sub(p).multiplyScalar(f).add(p);
      changed = true;
    }
    function zoomPoint(clientX, clientY) {
      if (zoomPick && Math.abs(zoomPick.x - clientX) < 3 && Math.abs(zoomPick.y - clientY) < 3) return zoomPick.p;
      const { point, rr } = pickAt(clientX, clientY);
      const p = point || onTargetPlane(rr);
      zoomPick = { x: clientX, y: clientY, p: p.clone() };
      return zoomPick.p;
    }
    function depthPerPx(p) {
      const d = Math.max(0.5, camera.position.distanceTo(p));
      return 2 * d * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) / (canvas.clientHeight || 1);
    }
    function end() {
      if (pointerId != null) { try { canvas.releasePointerCapture(pointerId); } catch (e) { /* already released */ } }
      mode = null; pointerId = null; canvas.style.cursor = '';
    }
    // touch: one finger rotates, two fingers pinch-zoom and pan
    const touches = new Map(); let pinch = null;

    canvas.addEventListener('pointerdown', (e) => {
      if (!api.enabled) return;
      canvas.focus({ preventScroll: true });
      if (e.pointerType === 'touch') {
        touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (touches.size === 2) {
          const [a, b] = [...touches.values()];
          const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
          const p = zoomPoint(mx, my);
          pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), mx, my, p }; panPerPx.v = depthPerPx(p); mode = null;
          return;
        }
      }
      end();
      mode = C.navMode(e.button, e.shiftKey || e.ctrlKey || e.metaKey, C.dragMap(prefs.drag, prefs.swapMouse));     // each button as OrcaSlicer's Preferences -> Control has it
      if (!mode) return;
      pointerId = e.pointerId; lastX = e.clientX; lastY = e.clientY;
      try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* not capturable */ }
      if (mode === 'rotate') {
        // OrcaSlicer-style turntable about the middle of the screen: the first line straight ahead
        // of the camera, or the current view centre when nothing is there. It sits on the view
        // axis, so making it the target doesn't move the picture.
        const r = canvas.getBoundingClientRect();
        const { point } = pickAt(r.left + r.width / 2, r.top + r.height / 2);
        if (point) target.copy(point);
        pivot.copy(target);
        canvas.style.cursor = 'grabbing';
      } else {
        const { point, rr } = pickAt(e.clientX, e.clientY);
        const p = point || onTargetPlane(rr);
        pivot.copy(p); panPerPx.v = depthPerPx(p);
        canvas.style.cursor = 'move';
      }
      e.preventDefault();
    });
    canvas.addEventListener('pointermove', (e) => {
      if (e.pointerType === 'touch' && touches.has(e.pointerId)) {
        touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (pinch && touches.size === 2) {
          const [a, b] = [...touches.values()];
          const d = Math.hypot(a.x - b.x, a.y - b.y), mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
          pan(mx - pinch.mx, my - pinch.my);
          if (d > 1 && pinch.d > 1) zoomAbout(pinch.p, pinch.d / d);
          if (api.moved && (mx !== pinch.mx || my !== pinch.my || d !== pinch.d)) api.moved();
          pinch.d = d; pinch.mx = mx; pinch.my = my; panPerPx.v = depthPerPx(pinch.p);
          return;
        }
      }
      if (!mode || e.pointerId !== pointerId) return;
      if (e.buttons === 0 && e.pointerType === 'mouse') { end(); return; }   // the button came up where we couldn't see it
      const dx = e.clientX - lastX, dy = e.clientY - lastY; lastX = e.clientX; lastY = e.clientY;
      if (mode === 'rotate') rotate(dx, dy);
      else if (mode === 'pan') pan(dx, dy);
      zoomPick = null;
      if (api.moved && (dx || dy)) api.moved();                // the user moved the view: it is no longer the view a button set
    });
    const up = (e) => {
      if (e.pointerType === 'touch') { touches.delete(e.pointerId); if (touches.size < 2) pinch = null; }
      if (e.pointerId === pointerId) end();
    };
    canvas.addEventListener('pointerup', up);
    canvas.addEventListener('pointercancel', up);
    canvas.addEventListener('lostpointercapture', (e) => { if (e.pointerId === pointerId) end(); });
    window.addEventListener('blur', () => { end(); touches.clear(); pinch = null; });
    canvas.addEventListener('contextmenu', (e) => e.preventDefault());
    canvas.addEventListener('wheel', (e) => {
      if (!api.enabled) { e.preventDefault(); return; }
      e.preventDefault();
      zoomAbout(zoomPoint(e.clientX, e.clientY), C.wheelZoomFactor(e.deltaY, e.deltaMode, !!prefs.reverseWheel));
      if (api.moved && e.deltaY) api.moved();
    }, { passive: false });
    canvas.addEventListener('pointerleave', () => { zoomPick = null; });

    api.update = () => {
      const c = changed; changed = false;
      if (c) {
        // keep the near plane in step with how close we are, so zooming in doesn't clip the print
        const near = Math.min(5, Math.max(0.02, camera.position.distanceTo(target) / 400));
        if (Math.abs(near - camera.near) / camera.near > 0.2) { camera.near = near; camera.updateProjectionMatrix(); }
      }
      return c;
    };
    api.sync = () => { fromCamera(); zoomPick = null; changed = true; };
    api.panPx = (dx, dy, p) => { const before = target.clone(); panPerPx.v = depthPerPx(p); pan(dx, dy); zoomPick = null; return target.clone().sub(before); };      // the scene moves by dx, dy pixels on screen; -> how far the camera moved
    api.isDragging = () => mode != null;
    api._pivot = () => pivot.clone();
    return api;
  })();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 0.9));
  const sun = new THREE.DirectionalLight(0xffffff, 0.6); sun.position.set(-1, -2, 3); scene.add(sun);

  const bedGroup = new THREE.Group(); scene.add(bedGroup);    // bed + everything printed on it
  const headGroup = new THREE.Group(); scene.add(headGroup);  // nozzle
  const gantry = new THREE.Group(); scene.add(gantry);
  let bedMesh = null;

  function buildHead() {
    const metal = new THREE.MeshLambertMaterial({ color: 0xc8ccd2 });
    // translucent hot-end body so it never hides the line being printed
    const block = new THREE.MeshLambertMaterial({ color: 0x59616b, transparent: true, opacity: 0.38, depthWrite: false });
    const cone = new THREE.Mesh(new THREE.ConeGeometry(1.4, 3.5, 24), metal);
    cone.rotation.x = -Math.PI / 2; cone.position.z = 1.75;        // tip at z = 0
    const body = new THREE.Mesh(new THREE.BoxGeometry(9, 9, 7), block);
    body.position.z = 3.5 + 3.5;
    const tip = new THREE.Mesh(new THREE.SphereGeometry(0.45, 16, 12), new THREE.MeshBasicMaterial({ color: 0xff5a1f }));
    headGroup.add(cone, body, tip);
    headGroup.userData.body = body;
  }
  buildHead();
  const beamMat = new THREE.MeshLambertMaterial({ color: 0x5b626b, transparent: true, opacity: 0.28, depthWrite: false });
  const beam = new THREE.Mesh(new THREE.BoxGeometry(1, 4, 4), beamMat);
  gantry.add(beam);

  function bedTexture(w, h) {
    const px = 4, cw = Math.min(2048, Math.ceil(w * px)), ch = Math.min(2048, Math.ceil(h * px));
    const c = document.createElement('canvas'); c.width = cw; c.height = ch;
    const g = c.getContext('2d');
    g.fillStyle = '#2b2f35'; g.fillRect(0, 0, cw, ch);
    const sx = cw / w, sy = ch / h;
    for (let mm = 0; mm <= Math.max(w, h); mm += 10) {
      const major = mm % 50 === 0;
      g.strokeStyle = major ? 'rgba(255,255,255,.22)' : 'rgba(255,255,255,.09)';
      g.lineWidth = major ? 2 : 1;
      if (mm <= w) { g.beginPath(); g.moveTo(mm * sx, 0); g.lineTo(mm * sx, ch); g.stroke(); }
      if (mm <= h) { g.beginPath(); g.moveTo(0, ch - mm * sy); g.lineTo(cw, ch - mm * sy); g.stroke(); }
    }
    const tex = new THREE.CanvasTexture(c);
    tex.anisotropy = 4;
    return tex;
  }
  function buildBed(bed) {
    if (bedMesh) { const u = bedMesh.userData; bedGroup.remove(bedMesh); bedMesh.traverse(o => { if (o.geometry) o.geometry.dispose(); if (o.material) o.material.dispose(); });
                   u.top.map.dispose(); u.top.dispose(); u.under.dispose(); }          // (both plate looks: only one of them is on the plate)
    const w = bed.x1 - bed.x0, h = bed.y1 - bed.y0;
    const shape = new THREE.Shape(bed.poly.map(p => new THREE.Vector2(p[0], p[1])));
    const geo = new THREE.ShapeGeometry(shape);
    // UVs across the bounding box so the grid texture lines up with bed millimetres
    const pos = geo.attributes.position, uv = new Float32Array(pos.count * 2);
    for (let i = 0; i < pos.count; i++) { uv[i * 2] = (pos.getX(i) - bed.x0) / w; uv[i * 2 + 1] = (pos.getY(i) - bed.y0) / h; }
    geo.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
    const mat = new THREE.MeshBasicMaterial({ map: bedTexture(w, h) });
    const plate = new THREE.Mesh(geo, mat);
    plate.position.z = -0.05;
    const slab = new THREE.Mesh(new THREE.BoxGeometry(w + 6, h + 6, 4), new THREE.MeshLambertMaterial({ color: 0x1a1d21 }));
    slab.position.set(bed.x0 + w / 2, bed.y0 + h / 2, -2.1);
    const edge = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.ShapeGeometry(shape)),
                                        new THREE.LineBasicMaterial({ color: 0x8a939c }));
    edge.position.z = 0.01;
    bedMesh = new THREE.Group(); bedMesh.add(slab, plate, edge);
    // Seen from below, the solid bed would hide the whole print. There the plate turns to see-through glass, its grid still faintly
    // on it, and the slab under it goes, so the bottom of the print shows through (bedUnder). Both sides drawn: from below it is the back.
    bedMesh.userData = { plate, slab, top: mat, under: new THREE.MeshBasicMaterial({ map: mat.map, transparent: true, opacity: BED_UNDER_ALPHA, depthWrite: false, side: THREE.DoubleSide }) };
    bedGroup.add(bedMesh);
    beam.scale.set(w + 40, 1, 1);
  }
  const BED_UNDER_ALPHA = 0.25;                                 // how much of the plate is left when looking up through it
  const bedLocal = new THREE.Vector3();
  function bedUnder() {                                         // before each picture: is the camera under the plate? (true: it is see-through)
    if (!bedMesh) return false;
    const b = bedMesh.userData;
    bedLocal.copy(camera.position); bedGroup.worldToLocal(bedLocal);
    const under = bedLocal.z < b.plate.position.z;
    b.plate.material = under ? b.under : b.top; b.slab.visible = !under;
    return under;
  }

  /* ------------------------------------------------------------------ path buffers */
  const R = {                    // render state built per job
    segMove: null,              // Uint32Array: extrusion segment -> move index
    extPrefix: null,            // Uint32Array(moves+1): extrusion segments completed before move k
    travelPrefix: null,         // Uint32Array(moves+1): travel segments before move k
    pos: null, col: null,       // Float32Array 6 per segment
    main: null,                 // object rendering every segment, progressively revealed
    layerObj: null, layerObjLayer: -1,
    shell: null,                // the shell's segments (shellSegments): outer and overhang walls, top and bottom surfaces
    sup: null,                  // the support segments (supports, their interface and transition)
    past: null, pastDirty: true, pastShown: 0,
    pastSup: null, pastSupShown: 0,   // the supports already printed, under the layer shown (All Layers off, with the shadow)
    ahead: null, aheadShown: 0, // the supports still to be printed, as a ghost (with the shadow)
    partial: null,              // the segment being printed right now
    travel: null,
    shadow: null,               // faint ghost of the model itself (its real mesh): only what is above the nozzle is drawn
    shadowMat: null, shadowPlane: null, shadowTotal: 0, shadowClip: 0, shadowShown: false,
    modelState: null,           // the model for the shadow: null (not asked), 'asking', 'ok' or 'failed'
    modelKey: '', modelCorners: null, modelTool: 0, modelWhy: '',     // modelWhy: why there is none, when it failed
  };
  let lineMat = null, lineMatPartial = null, lineMatGhost = null, thinMat = null, thinMatGhost = null;
  let lineMatFade = null, lineMatDepth = null, thinMatFade = null, thinMatDepth = null;   // the layers under the one being printed, see-through (All Layers' Opacity)
  const fatMats = () => (lineMat ? [lineMat, lineMatPartial, lineMatGhost, lineMatFade, lineMatDepth] : []);
  function lineWidth() { return Math.max(0.2, (job && job.machine.nozzle) ? job.machine.nozzle * 1.05 : 0.42); }

  function makeLines(pos, col, count, bead, ghost) {            // ghost: see-through, as the model's shadow is
    if (prefs.lines === 'thin') {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.BufferAttribute(col, 3));
      g.setDrawRange(0, count * 2);
      const o = new THREE.LineSegments(g, ghost ? thinMatGhost : thinMat); o.frustumCulled = false;
      o.userData.thin = true; return o;
    }
    const g = new THREE.LineSegmentsGeometry();
    g.setPositions(pos); g.setColors(col);
    g.setAttribute('instanceBead', new THREE.InstancedBufferAttribute(bead, 2));
    g.instanceCount = count;
    const o = new THREE.LineSegments2(g, ghost ? lineMatGhost : lineMat); o.frustumCulled = false;
    return o;
  }
  function setCount(o, count) {
    if (!o) return;
    if (o.userData.thin) o.geometry.setDrawRange(0, count * 2);
    else o.geometry.instanceCount = count;
  }
  function disposeObj(o) { if (!o) return; bedGroup.remove(o); o.geometry.dispose(); }

  /* LineMaterial already finds, per pixel, how far the view ray passes from the line's axis
     (WORLD_UNITS mode). That is exactly a cylinder: turn the distance into a surface normal and
     light it, so extrusions read as round beads instead of flat ribbons. */
  const shadeUniform = { value: 1 };
  const softenUniform = { value: 0 };                  // 0 off; 1 lines narrower than a few pixels get flat, steady shading; 2 the same by how thick they look from here
  const pixelScaleUniform = { value: 0 };              // the world size of one screen pixel at a distance of 1
  /* Each segment carries its own cross-section (instanceBead = width, height in mm): the bead is an
     ellipse-ish tube, wide across and as tall as the line really is. The quad is sized by the
     ellipse's extent across the view, and the fragment test and the lighting normal use the same
     ellipse, so scarf ramps and Z-contoured lines show their real thickness from the side.
     Every end is a full round cap and the fragment shader finds, exactly, where the view ray meets the capsule that gives, so where a line
     runs on into the next move the two surfaces meet as they would in the print: a curve of short moves is one smooth tube, a sharp
     corner a round one, a tiny loop a smooth blob. */
  const BEAD_VS_PARS = `
    attribute vec2 instanceBead;
    varying vec2 vBead;
    varying vec3 vUp;
    varying vec3 vSide;
    float beadRadius( vec3 dir ) {
      float a = 0.5 * vBead.x * dot( dir, vSide ), b = 0.5 * vBead.y * dot( dir, vUp );
      return max( sqrt( a * a + b * b ), 1e-4 );
    }`;
  const BEAD_FS_PARS = `
    uniform mat4 projMat;
    uniform float softenAmt;
    uniform float pixelScale;
    varying vec2 vBead;
    varying vec3 vUp;`;
  function shadedLineMaterial() {
    const m = new THREE.LineMaterial({ vertexColors: true, worldUnits: true, linewidth: 0.42 });
    m.onBeforeCompile = (shader) => {
      shader.uniforms.shadeMode = shadeUniform;
      shader.uniforms.softenAmt = softenUniform;
      shader.uniforms.pixelScale = pixelScaleUniform;
      shader.uniforms.projMat = { value: camera.projectionMatrix };       // the camera's own matrix, so a change of its near plane carries over
      const vs = shader.vertexShader;
      shader.vertexShader = vs
        .replace('attribute vec3 instanceEnd;', 'attribute vec3 instanceEnd;' + BEAD_VS_PARS)
        .replace('if ( position.x < 0.0 ) offset *= - 1.0;\n\n\t\t\t\tfloat forwardOffset', `if ( position.x < 0.0 ) offset *= - 1.0;
          vBead = instanceBead;
          vUp = normalize( ( modelViewMatrix * vec4( 0.0, 0.0, 1.0, 0.0 ) ).xyz );
          vSide = cross( vUp, worldDir );
          vSide = length( vSide ) > 1e-4 ? normalize( vSide ) : normalize( cross( worldDir, vec3( 1.0, 0.0, 0.0 ) ) );
          float beadR = beadRadius( offset );
          float beadCap = 0.5 * vBead.x;

\t\t\t\tfloat forwardOffset`)
        .replace('start.xyz += - worldDir * linewidth * 0.5;', 'start.xyz += - worldDir * beadCap;')
        .replace('end.xyz += worldDir * linewidth * 0.5;', 'end.xyz += worldDir * beadCap;')
        .replace('offset *= linewidth * 0.5;', 'offset *= beadR;');
      if (shader.vertexShader.indexOf('offset *= beadR;') < 0 || shader.vertexShader.indexOf('float beadR') < 0 ||
          shader.vertexShader.indexOf('worldDir * beadCap;') < 0)
        console.warn('Playback: line shader layout changed; per-line widths are off');
      shader.fragmentShader = shader.fragmentShader
        .replace('uniform float opacity;', 'uniform float opacity;\nuniform float shadeMode;' + BEAD_FS_PARS)
        .replace('vec3 p1 = worldStart + lineDir * params.x;', `
        // The bead is a swept oblate ellipsoid: the segment's line, thickened by an ellipsoid ra across and along, rb up. Stretching
        // the up direction by ra/rb turns it into a plain capsule (cylinder + two spheres) of radius ra, and the view ray meets that
        // exactly. The hit gives the pixel's own depth, its lighting normal and whether it is covered at all, so joins, corners and
        // caps are the true union of the segments' surfaces and need no special cases.
        vec3 beadHitN = vec3( 0.0, 0.0, 1.0 ), beadHitP = vec3( 0.0 ); float beadThick = 1e3;
        {
          // Everything is measured from this pixel's own spot on the quad (a point on the line's side of the bead), not from the camera:
          // the camera is 100s of mm away and the bead under a mm across, so sums of the camera-based numbers cancel to nothing and a
          // pixel in ten would miss its own line.
          float ra = max( 0.5 * vBead.x, 1e-3 ), rb = max( 0.5 * vBead.y, 1e-3 ), sc = ra / rb;
          vec3 U = normalize( vUp );
          vec3 ro = worldPos.xyz;
          vec3 rdv = normalize( ro );
          vec3 pa = worldStart - ro, pb = worldEnd - ro;
          pa += ( sc - 1.0 ) * dot( pa, U ) * U;
          pb += ( sc - 1.0 ) * dot( pb, U ) * U;
          vec3 rd = rdv + ( sc - 1.0 ) * dot( rdv, U ) * U;
          rd /= length( rd );
          vec3 ba = pb - pa, oa = - pa;
          float baba = dot( ba, ba ), bard = dot( ba, rd ), baoa = dot( ba, oa ), rdoa = dot( rd, oa ), oaoa = dot( oa, oa );
          float qa = baba - bard * bard, qb = baba * rdoa - baoa * bard, qc = baba * oaoa - baoa * baoa - ra * ra * baba;
          float hh = qb * qb - qa * qc;
          bool hit = false; float tHit = 0.0; vec3 nS = vec3( 0.0, 0.0, 1.0 );
          if ( baba > 1e-12 && qa > 1e-12 && hh >= 0.0 ) {
            float t0 = ( - qb - sqrt( hh ) ) / qa;
            float yy = baoa + t0 * bard;
            if ( yy > 0.0 && yy < baba ) { hit = true; tHit = t0; nS = ( oa + t0 * rd - ba * yy / baba ) / ra; }
            else {
              vec3 oc = yy <= 0.0 ? oa : - pb;
              float b2 = dot( rd, oc ), c2 = dot( oc, oc ) - ra * ra, h2 = b2 * b2 - c2;
              if ( h2 > 0.0 ) { hit = true; tHit = - b2 - sqrt( h2 ); nS = ( oc + tHit * rd ) / ra; }
            }
          } else if ( baba <= 1e-12 ) {                   // a point: a spheroid
            vec3 oc = oa; float b2 = dot( rd, oc ), c2 = dot( oc, oc ) - ra * ra, h2 = b2 * b2 - c2;
            if ( h2 > 0.0 ) { hit = true; tHit = - b2 - sqrt( h2 ); nS = ( oc + tHit * rd ) / ra; }
          }
          if ( ! hit ) discard;
          {
            // How thick the bead looks from here: its cross-section is an ellipse (ra across, rb up), and what shows is its width
            // perpendicular to the view. A wall seen from the side shows the bead's height (0.2 mm: a pixel or so), a floor seen from
            // above its width, and the line's width alone says nothing about the first.
            vec3 ld = normalize( worldEnd - worldStart );
            vec3 sd = cross( rdv, ld ); float sl = length( sd );
            vec3 sideV = cross( U, ld ); sideV = length( sideV ) > 1e-4 ? normalize( sideV ) : vec3( 1.0, 0.0, 0.0 );
            if ( sl > 1e-4 ) { sd /= sl; float ta = ra * dot( sd, sideV ), tb = rb * dot( sd, U ); beadThick = 2.0 * sqrt( ta * ta + tb * tb ); }
            else beadThick = 2.0 * max( ra, rb );
          }
          vec3 hS = tHit * rd;
          beadHitP = ro + hS + ( 1.0 / sc - 1.0 ) * dot( hS, U ) * U;
          beadHitN = normalize( nS + ( sc - 1.0 ) * dot( nS, U ) * U );
        }
        vec3 p1 = worldStart + lineDir * params.x;`)
        .replace('float norm = len / linewidth;', 'float norm = 0.0;')
        .replace('#include <color_fragment>', `#include <color_fragment>
        #ifdef WORLD_UNITS
          if ( shadeMode > 0.5 ) {
            vec3 toCam = - normalize( beadHitP );
            vec3 N = beadHitN;
            // A line narrower than a few pixels is lit once per pixel, so the shine and the shading across it flicker and beat against
            // the pixel grid (moire). Softening swaps its normal for the average over its width and drops the shine, by how thin it is:
            // by its width (mode 1), or by how thick it looks from here, which also calms the layer lines of a wall (mode 2).
            float soft = 0.0;
            if ( softenAmt > 0.5 ) {
              float pw = max( pixelScale * abs( beadHitP.z ), 1e-6 );
              soft = 1.0 - smoothstep( 1.5, 4.0, ( softenAmt > 1.5 ? beadThick : vBead.x ) / pw );
              N = normalize( mix( N, normalize( normalize( vUp ) + toCam ), soft ) );
            }
            vec3 L = normalize( vec3( -0.35, 0.6, 0.72 ) );
            float diff = max( dot( N, L ), 0.0 );
            float spec = pow( max( dot( N, normalize( L + toCam ) ), 0.0 ), 36.0 ) * 0.22 * ( 1.0 - soft );
            diffuseColor.rgb = diffuseColor.rgb * ( 0.34 + 0.76 * diff ) + spec;
          }
          {
            vec4 clipP = projMat * vec4( beadHitP, 1.0 );
            gl_FragDepth = clamp( 0.5 * clipP.z / clipP.w + 0.5, 0.0, 1.0 );
          }
        #endif`);
      if (shader.fragmentShader.indexOf('gl_FragDepth') < 0) console.warn('Playback: line shader layout changed; line depth is off');
      if (shader.fragmentShader.indexOf('beadHitN = vec3') < 0) console.warn('Playback: line shader layout changed; line ends are off');
    };
    return m;
  }

  function ensureMaterials() {
    if (!lineMat) {
      lineMat = shadedLineMaterial(); lineMatPartial = shadedLineMaterial(); lineMatGhost = shadedLineMaterial();
      thinMat = new THREE.LineBasicMaterial({ vertexColors: true });
      /* The see-through supports (the ghost): drawn as the faded layers are (below), first only into the depth buffer (each has a twin for it,
         see setLines) and then in colour where they are the nearest, each pixel once. Before, every line was blended in: dense supports (Matt's
         tree supports, 133,569 lines still to come) piled up to nearly solid however low the Ghost's Opacity was, so the slider seemed to do
         nothing. Their stencil value (2) is not the faded layers' (1), so neither turns the other away: each is drawn in one go, and a pixel the
         other marked passes. (Not with bit masks: three.js clears the stencil with the last mask used, so a bit another mask kept out stayed set
         into the next frame, and the faded layers turned themselves away everywhere.) */
      for (const m of [lineMatGhost, thinMatGhost = new THREE.LineBasicMaterial({ vertexColors: true })]) {
        m.transparent = true; m.opacity = ghostLineAlpha(); m.depthWrite = false;
        m.stencilWrite = true; m.stencilRef = 2; m.stencilFunc = THREE.NotEqualStencilFunc; m.stencilZPass = THREE.ReplaceStencilOp;
      }
      // the faded layers: drawn first only into the depth buffer, then in colour, see-through, where they are the nearest (see layersOpacity)
      lineMatFade = shadedLineMaterial(); thinMatFade = new THREE.LineBasicMaterial({ vertexColors: true });
      for (const m of [lineMatFade, thinMatFade]) {
        m.transparent = true; m.depthWrite = false;
        // Each pixel takes its colour once: where two lines meet, their rounded ends lie at the very same depth, and both would be blended
        // in (bright specks at every joint). The first to land marks the pixel in the stencil buffer and the second is turned away.
        m.stencilWrite = true; m.stencilRef = 1; m.stencilFunc = THREE.NotEqualStencilFunc; m.stencilZPass = THREE.ReplaceStencilOp;
      }
      lineMatDepth = shadedLineMaterial(); thinMatDepth = new THREE.LineBasicMaterial();
      for (const m of [lineMatDepth, thinMatDepth]) { m.transparent = true; m.colorWrite = false; }      // (transparent: drawn after everything solid)
    }
    for (const m of fatMats()) m.linewidth = lineWidth();
    resize();
  }

  function buildPaths() {
    const n = job.moves, F = job.flags, P = job.pts;
    let segs = 0, travels = 0;
    for (let k = 0; k < n; k++) { if (F[k] & C.FL_SKIP) continue; if (F[k] & C.FL_EXTRUDE) segs++; else if (F[k] & C.FL_TRAVEL) travels++; }
    const segMove = new Uint32Array(segs), extPrefix = new Uint32Array(n + 1), travelPrefix = new Uint32Array(n + 1);
    const pos = new Float32Array(segs * 6), tpos = new Float32Array(Math.max(1, travels) * 6);
    const bead = new Float32Array(Math.max(1, segs) * 2);
    // "Actual cross-section": each line as wide and tall as the G-code makes it, its centre half its
    // height below the nozzle (where the plastic is). "Uniform": one width, centred on the path.
    const real = prefs.lines !== 'uniform', lw = lineWidth();
    let s = 0, tr = 0;
    for (let k = 0; k < n; k++) {
      extPrefix[k] = s; travelPrefix[k] = tr;
      if (F[k] & C.FL_SKIP) continue;               // blocks the printer won't run are not drawn
      if (F[k] & C.FL_EXTRUDE) {
        segMove[s] = k;
        pos.set(P.subarray(k * 3, k * 3 + 6), s * 6);
        if (real && job.beadW[k] > 0) {
          bead[s * 2] = job.beadW[k]; bead[s * 2 + 1] = job.beadH[k];
          pos[s * 6 + 2] -= job.beadH[k] / 2; pos[s * 6 + 5] -= job.beadH[k] / 2;
        } else { bead[s * 2] = lw; bead[s * 2 + 1] = lw; }
        s++;
      } else if (F[k] & C.FL_TRAVEL) {
        tpos.set(P.subarray(k * 3, k * 3 + 6), tr * 6);
        tr++;
      }
    }
    extPrefix[n] = s; travelPrefix[n] = tr;
    R.segMove = segMove; R.extPrefix = extPrefix; R.travelPrefix = travelPrefix; R.pos = pos; R.bead = bead; R.built = job;
    R.col = new Float32Array(segs * 6);
    R.shell = C.shellSegments(job, segMove);
    R.sup = C.featureSegments(job, segMove, C.SUPPORT_FEATURES);
    computeColors();
    rebuildObjects(); syncShadow();
    // travel lines
    if (R.travel) disposeObj(R.travel);
    const tg = new THREE.BufferGeometry(); tg.setAttribute('position', new THREE.BufferAttribute(tpos, 3)); tg.setDrawRange(0, 0);
    R.travel = new THREE.LineSegments(tg, new THREE.LineBasicMaterial({ color: 0x4fa3ff, transparent: true, opacity: 0.55 }));
    R.travel.frustumCulled = false;
    bedGroup.add(R.travel);
  }

  /* ------------------------------------------------------------------ model shadow */
  /* A faint ghost of the model itself, like OrcaSlicer's own: the real mesh as OrcaSlicer holds it, smooth, in the colour of the
     filament. It is not rebuilt from the toolpaths (that would show layers): the plugin finds the model among the parts OrcaSlicer
     has open, the tab sending the size and place of the print so it can tell which one this print is, and sends its triangles.
     Only what is still to be printed is drawn: a clipping plane follows the nozzle up, and the printed part below it shows in
     colour; with All Layers off all of it is drawn. */
  const GHOST_LINE_ALPHA = 0.16, SHADOW_CREASE = 40;       // creases sharper than this (degrees) stay sharp
  /* The Opacity slider under the Ghost button: the opacity of the ghost, from 0 (not there at all) to 1 (solid); 0.22 to begin with,
     how it always looked. (Build 101 kept it the other way round, as how see-through in percent: such a setting is read over.) */
  const GHOST_OPACITY = 0.22;
  const ghostOpacity = () => {
    let v = prefs.ghostOpacity;
    if (v === undefined && prefs.ghostFade !== undefined) v = (100 - +prefs.ghostFade) / 100;
    v = +v; if (!isFinite(v)) v = GHOST_OPACITY;
    return Math.round(Math.min(1, Math.max(0, v)) * 100) / 100;
  };
  const shadowAlpha = () => ghostOpacity();
  /* It sets the ghosted lines as well, keeping their look at the default 0.22: between 0 and 0.22 and between 0.22 and 1 each goes
     evenly from nothing, through how it always looked, to solid. The see-through lines (the supports): an opacity of 0 to 0.16 to 1.
     The faded lines of the layers already printed: how far towards the background their colour leans, 1 (all the way: not shown) to
     0.72 to 0 (the filament's own colour). */
  const between = (a0, a1, b) => { const o = ghostOpacity(); return o <= GHOST_OPACITY ? a0 + (a1 - a0) * o / GHOST_OPACITY : a1 + (b - a1) * (o - GHOST_OPACITY) / (1 - GHOST_OPACITY); };
  const ghostLineAlpha = () => between(0, GHOST_LINE_ALPHA, 1);
  const ghostLineFade = () => between(1, 0.72, 0);
  let fadeTimer = 0;
  function applyGhostFade(wait) {
    if (R.shadowMat) R.shadowMat.opacity = shadowAlpha();
    for (const m of [lineMatGhost, thinMatGhost]) if (m) m.opacity = ghostLineAlpha();
    dirty = true;
    clearTimeout(fadeTimer);                             // the faded lines have their colour mixed in: drawn again once the slider rests a moment
    if (R.past && R.past.userData.fade !== undefined && R.past.userData.fade !== ghostLineFade())
      fadeTimer = setTimeout(() => { fadeTimer = 0; if (!job || !R.past || R.past.userData.fade === ghostLineFade()) return; R.pastDirty = true; updateScene(true); }, wait || 0);
  }
  let modelSeq = 0, modelIn = null;
  function shadowRGB(rgb) {        // the filament's colour, nudged away from the background when it would vanish into it (black on dark, white on light)
    const bg = scene.background, bgl = bg && typeof bg.r === 'number' ? bg.r * 0.299 + bg.g * 0.587 + bg.b * 0.114 : 0;
    const l = rgb[0] * 0.299 + rgb[1] * 0.587 + rgb[2] * 0.114;
    if (Math.abs(l - bgl) >= 0.25) return rgb;
    const to = bgl < 0.5 ? [0.82, 0.85, 0.88] : [0.18, 0.2, 0.23];
    return [rgb[0] * 0.45 + to[0] * 0.55, rgb[1] * 0.45 + to[1] * 0.55, rgb[2] * 0.45 + to[2] * 0.55];
  }
  function resetShadow() {         // a new print: whatever was known about the old one's model goes
    disposeObj(R.shadow); if (R.shadowMat) R.shadowMat.dispose();
    R.shadow = null; R.shadowMat = null; R.shadowPlane = null; R.shadowShown = false; R.shadowTotal = 0; R.shadowClip = 0;
    R.modelState = null; R.modelKey = ''; R.modelCorners = null; R.modelTool = 0; R.modelAlts = 0; modelIn = null; R.modelWhy = '';
    syncShadow();
  }
  function modelFailed(why) {
    R.modelState = 'failed'; R.modelWhy = why;
    toast('Model shadow: ' + why, true);
    syncShadow();                  // no model to show: the Ghost button greys out
  }
  function ensureShadow() {        // ask OrcaSlicer for the model, once per print (switching the option off and on tries again after a failure)
    if (away) return;              // not while the tab is out of view: it is asked for when the tab is back
    if (R.shadow || R.modelState === 'asking' || R.modelState === 'failed' || !job || !R.segMove || R.built !== job) return;      // (R.built: the tables are this job's)
    if (R.modelState === 'ok') { makeShadowObject(); return; }
    if (!host) { modelFailed('the model comes from the OrcaSlicer plugin, which this page is not running in.'); return; }
    const sh = C.frameSegments(job, R.segMove), b = C.shellBounds(job, R.segMove, sh, 0.2);        // measured by the walls: the surfaces lie inside them
    if (!b) { modelFailed('this print has no outer walls to match a model to.'); return; }
    let alts = [];               // other sizes the model may have: the shell without a piece printed apart from it (a prime tower, say)
    try { alts = C.targetAlternatives(C.shellClusters(job, R.segMove, sh, 0.2), lineWidth(), 24, b.wall); } catch (e) { alts = []; }
    R.modelState = 'asking'; R.modelKey = 'm' + (++modelSeq); R.modelTool = Math.max(0, b.tool);
    R.modelAsk = { key: R.modelKey, cid: R.cid || '', bed: [job.bed.x1 - job.bed.x0, job.bed.y1 - job.bed.y0],
                   target: { dims: b.dims, center: b.center, top: b.top, bottom: b.min[2], wall: b.wall > 0 ? b.wall : undefined, line: lineWidth() } };
    R.modelAlts = alts.length;
    send(Object.assign({ cmd: 'get_model', alts: alts }, R.modelAsk));
  }
  function onModelEnd(msg) {
    const inc = modelIn; modelIn = null;
    if (!inc || msg.key !== inc.key || inc.key !== R.modelKey) return;                  // a reply for a print that is gone
    if (inc.got !== inc.parts.length) { modelFailed('the model did not arrive in full. Switch the option off and on to try again.'); return; }
    try {
      const bytes = new Uint8Array((inc.nv + inc.nt) * 12);
      let off = 0;
      for (const part of inc.parts) { const bin = atob(part); for (let i = 0; i < bin.length; i++) bytes[off + i] = bin.charCodeAt(i); off += bin.length; }
      if (off !== bytes.length) throw new Error('wrong size');
      const V = new Float32Array(bytes.buffer, 0, inc.nv * 3), T = new Uint32Array(bytes.buffer, inc.nv * 12, inc.nt * 3);
      for (let i = 0; i < T.length; i++) if (T[i] >= inc.nv) throw new Error('bad triangle');
      R.modelCorners = C.meshCorners(V, T, SHADOW_CREASE);
    } catch (e) { modelFailed('the model could not be read (' + e.message + ').'); return; }
    R.modelState = 'ok';
    makeShadowObject(); updateScene(true);
  }
  function makeShadowObject() {    // from the model's mesh, which is kept, so a new theme only has to recolour it
    if (!R.modelCorners || !job) return;
    disposeObj(R.shadow); if (R.shadowMat) R.shadowMat.dispose();
    const cols = String(job.config.filament_colour || job.config.extruder_colour || '').split(/[;,]/).map((s) => s.trim()).filter(Boolean);
    const rgb = shadowRGB(hexRGB(cols[R.modelTool] || '#9aa3ab'));
    R.shadowPlane = new THREE.Plane(new THREE.Vector3(0, 0, 1), 1e6);
    R.shadowMat = new THREE.MeshLambertMaterial({ color: new THREE.Color(rgb[0], rgb[1], rgb[2]), transparent: true, opacity: shadowAlpha(),
                                                  side: THREE.FrontSide, depthWrite: false, clippingPlanes: [R.shadowPlane] });
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(R.modelCorners.positions, 3));
    g.setAttribute('normal', new THREE.BufferAttribute(R.modelCorners.normals, 3, true));
    R.shadow = new THREE.Mesh(g, R.shadowMat); R.shadow.frustumCulled = false;
    bedGroup.add(R.shadow);
    R.shadowTotal = R.modelCorners.count;
  }

  function rebuildObjects() {
    ensureMaterials();
    if (R.mainDepth) bedGroup.remove(R.mainDepth);         // (its geometry is R.main's, freed with it)
    disposeObj(R.main); disposeObj(R.layerObj); disposeObj(R.partial); disposeObj(R.past); disposeObj(R.pastSup); disposeObj(R.ahead);
    R.main = makeLines(R.pos, R.col, 0, R.bead); bedGroup.add(R.main);
    R.mainDepth = R.main.userData.thin ? new THREE.LineSegments(R.main.geometry, thinMatDepth) : new THREE.LineSegments2(R.main.geometry, lineMatDepth);
    R.mainDepth.frustumCulled = false; R.mainDepth.visible = false; R.mainDepth.renderOrder = 1; bedGroup.add(R.mainDepth);
    R.layerObj = null; R.layerObjLayer = -1; R.past = null; R.pastSup = null; R.ahead = null; R.pastDirty = true;
    const pg = new THREE.LineSegmentsGeometry();
    pg.setPositions(new Float32Array(6)); pg.setColors(new Float32Array(6));
    pg.setAttribute('instanceBead', new THREE.InstancedBufferAttribute(new Float32Array(2), 2));
    R.partial = prefs.lines === 'thin'
      ? (() => { const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(6), 3));
                 g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(6), 3)); const o = new THREE.LineSegments(g, thinMat); o.userData.thin = true; o.frustumCulled = false; return o; })()
      : (() => { const o = new THREE.LineSegments2(pg, lineMatPartial); o.frustumCulled = false; return o; })();
    bedGroup.add(R.partial);
    lastShown = -1;
  }

  /* What's under the cursor, for the camera: the nearest visible line the view ray passes through
     (within its own width, plus a few pixels so thin lines are easy to hit). Returns the world point
     under the cursor at that line's depth, or null. A plain loop over the drawn segments: ~10 ms per million. */
  controls.pick = (rr) => {
    if (!job || !R.pos || !R.segMove.length) return null;
    const off = bedGroup.position;
    const ox = rr.origin.x - off.x, oy = rr.origin.y - off.y, oz = rr.origin.z - off.z;
    const dx = rr.direction.x, dy = rr.direction.y, dz = rr.direction.z;
    const pxAng = 2 * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) / (canvas.clientHeight || 1);
    const done = R.extPrefix[Math.min(curMove, job.moves)] || 0;
    let a = 0, b = done;
    if ((prefs.layerOnly || layersOpacity() <= 0) && R.layerObj) a = R.layerObj.userData.base;      // (the layers below not shown)
    const pos = R.pos, bead = R.bead, thin = prefs.lines === 'thin', lw = lineWidth();
    let bestT = Infinity, bx = 0, by = 0, bz = 0;
    for (let s = a; s < b; s++) {
      const i = s * 6;
      const ax = pos[i], ay = pos[i + 1], az = pos[i + 2];
      const ux = pos[i + 3] - ax, uy = pos[i + 4] - ay, uz = pos[i + 5] - az;
      // closest points between the ray o + t d and the segment a + u v, v in [0, 1]
      const wx = ox - ax, wy = oy - ay, wz = oz - az;
      const uu = ux * ux + uy * uy + uz * uz, ud = ux * dx + uy * dy + uz * dz;
      const uw = ux * wx + uy * wy + uz * wz, dw = dx * wx + dy * wy + dz * wz;
      const den = uu - ud * ud;
      let v = den > 1e-12 ? (uw - ud * dw) / den : 0;
      v = v < 0 ? 0 : v > 1 ? 1 : v;
      const px = ax + ux * v, py = ay + uy * v, pz = az + uz * v;
      let t = (px - ox) * dx + (py - oy) * dy + (pz - oz) * dz;
      if (t <= 0 || t >= bestT) continue;
      const ex = ox + dx * t - px, ey = oy + dy * t - py, ez = oz + dz * t - pz;
      const rb = thin ? 0.05 : (bead ? Math.max(bead[s * 2], bead[s * 2 + 1]) : lw) * 0.5;
      const r = rb + t * pxAng * 4, e2 = ex * ex + ey * ey + ez * ez;
      if (e2 > r * r) continue;
      // the spot on the view ray closest to that line (under the cursor, at the line's depth), pulled
      // onto the line itself when the ray only passed near it, so zooming in ends on the plastic
      const k = e2 > rb * rb ? rb / Math.sqrt(e2) : 1;
      bestT = t; bx = px + ex * k; by = py + ey * k; bz = pz + ez * k;
    }
    return bestT < Infinity ? new THREE.Vector3(bx + off.x, by + off.y, bz + off.z) : null;
  };

  /* colour by the selected mode; also fills the legend */
  let colorRange = null;
  function percentile(vals, p) {
    if (!vals.length) return 0;
    const a = Float32Array.from(vals).sort(); return a[Math.min(a.length - 1, Math.max(0, Math.floor(p * (a.length - 1))))];
  }
  function computeColors() {
    const mode = prefs.color, segs = R.segMove.length, col = R.col, rgb = [0, 0, 0];
    const filArea = Math.PI * Math.pow(job.machine.filamentDiameter / 2, 2);
    const filColors = String(job.config.filament_colour || job.config.extruder_colour || '').split(/[;,]/).map(s => s.trim()).filter(Boolean);
    const filRGB = filColors.map(hexRGB);
    let value = null, unit = '';
    if (mode === 'speed') { value = (k) => job.vp[k]; unit = 'mm/s'; }
    else if (mode === 'fcmd') { value = (k) => job.fcmd[k]; unit = 'mm/s'; }
    else if (mode === 'flow') { value = (k) => job.plannerDur[k] > 0 ? job.de[k] * filArea / job.plannerDur[k] : 0; unit = 'mm³/s'; }
    else if (mode === 'layertime') { value = (k) => { const L = job.layers[job.layer[k]]; return L ? L.t1 - L.t0 : 0; }; unit = 's'; }
    else if (mode === 'beadh') { value = (k) => job.beadH[k]; unit = 'mm'; }
    else if (mode === 'beadw') { value = (k) => job.beadW[k]; unit = 'mm'; }
    colorRange = null;
    if (value) {
      const sample = []; const stride = Math.max(1, Math.floor(segs / 20000));
      for (let s = 0; s < segs; s += stride) sample.push(value(R.segMove[s]));
      let lo = percentile(sample, 0.01), hi = percentile(sample, 0.99);
      if (mode === 'beadh') {
        // thinned lines (scarf ramps, Z contouring) are a small share of a print: scale from 0 so they stand out
        lo = 0; hi = Math.max(percentile(sample, 0.995), 0.05);
      } else if (mode === 'beadw' && hi - lo < 0.02) {
        const mid = percentile(sample, 0.5); lo = mid * 0.75; hi = mid * 1.25;
      }
      if (hi - lo < 1e-6) { hi = lo + 1; }
      colorRange = { lo, hi, unit };
      for (let s = 0; s < segs; s++) {
        rampRGB((value(R.segMove[s]) - lo) / (hi - lo), rgb);
        col[s * 6] = col[s * 6 + 3] = rgb[0]; col[s * 6 + 1] = col[s * 6 + 4] = rgb[1]; col[s * 6 + 2] = col[s * 6 + 5] = rgb[2];
      }
    } else {
      for (let s = 0; s < segs; s++) {
        const k = R.segMove[s];
        const c = mode === 'filament' ? (filRGB[job.tool[k]] || FEAT_RGB[0]) : FEAT_RGB[featVisible[job.feat[k]] === false ? 0 : job.feat[k]];
        col[s * 6] = col[s * 6 + 3] = c[0]; col[s * 6 + 1] = col[s * 6 + 4] = c[1]; col[s * 6 + 2] = col[s * 6 + 5] = c[2];
      }
    }
    applyShade();
    renderLegend(filColors);
    R.pastDirty = true;
  }
  function applyShade() {
    shadeUniform.value = (prefs.shade === 'tube' || prefs.shade === 'layers') ? 1 : 0;
    const col = R.col, segs = R.segMove.length;
    if (prefs.shade === 'layers') {
      // alternate layers slightly brighter / darker so individual layers are easy to count
      for (let s = 0; s < segs; s++) {
        const f = (job.layer[R.segMove[s]] & 1) ? 0.84 : 1.06;
        for (let q = 0; q < 6; q++) col[s * 6 + q] = Math.min(1, col[s * 6 + q] * f);
      }
    } else if (prefs.shade === 'height') {
      const z0 = job.bed.model.minZ, z1 = Math.max(z0 + 1e-3, job.bed.model.maxZ), P = job.pts;
      for (let s = 0; s < segs; s++) {
        const z = P[R.segMove[s] * 3 + 5];
        const f = 0.45 + 0.6 * Math.max(0, Math.min(1, (z - z0) / (z1 - z0)));
        for (let q = 0; q < 6; q++) col[s * 6 + q] = Math.min(1, col[s * 6 + q] * f);
      }
    }
    dirty = true;
  }
  const featVisible = {};

  function renderLegend(filColors) {
    const el = $('legend'); const mode = prefs.color;
    let html = '';
    if (mode === 'feature') {
      const used = new Set(); for (let s = 0; s < R.segMove.length; s += 7) used.add(job.feat[R.segMove[s]]);
      html = '<h4>Line type</h4>' + C.FEATURES.map((f, i) => used.has(i)
        ? '<div class="row"><span class="sw" style="background:' + f[1] + '"></span>' + f[0] + '</div>' : '').join('');
    } else if (mode === 'filament') {
      const used = new Set(); for (let s = 0; s < R.segMove.length; s += 7) used.add(job.tool[R.segMove[s]]);
      html = '<h4>Filament</h4>' + [...used].sort((a, b) => a - b).map(t =>
        '<div class="row"><span class="sw" style="background:' + (filColors[t] || '#9aa3ab') + '"></span>Filament ' + (t + 1) + '</div>').join('');
    } else if (colorRange) {
      const title = { speed: 'Actual speed (peak)', fcmd: 'Set speed', flow: 'Volumetric flow', layertime: 'Layer time',
                      beadh: 'Line height', beadw: 'Line width' }[mode];
      const f = (v) => (colorRange.unit === 'mm' ? v.toFixed(2) : v >= 100 ? Math.round(v) : v.toFixed(1)) + ' ' + colorRange.unit;
      html = '<h4>' + title + '</h4><div class="grad" style="background:linear-gradient(90deg,' + RANGE.join(',') + ')"></div>' +
             '<div class="ends"><span>' + f(colorRange.lo) + '</span><span>' + f(colorRange.hi) + '</span></div>';
    }
    el.innerHTML = html; el.hidden = !html || !job;
  }

  /* ------------------------------------------------------------------ playback state */
  let job = null, gcodeText = null, lineStarts = null, currentMeta = {};
  let simT = 0, playing = false, lastFrame = 0, lastShown = -1, dirty = true;
  let curMove = 0;
  let hudTimer = 0;
  const bedCenter = new THREE.Vector3();

  function bedSlinger() { return C.bedSlides(prefs.motion, prefs.fixed, job && job.bed.bedSlinger); }

  function nozzleAt(t) {
    const k = C.moveAt(job, t);
    const st = C.stateIn(job, k, t);
    const P = job.pts, a = k * 3;
    return { k, frac: st.frac, v: st.v,
             x: P[a] + (P[a + 3] - P[a]) * st.frac, y: P[a + 1] + (P[a + 4] - P[a + 1]) * st.frac, z: P[a + 2] + (P[a + 5] - P[a + 2]) * st.frac };
  }

  /* All Layers off with the model's shadow: the layers already printed are drawn as the shell they made (outer and overhang walls, top and bottom
     surfaces), from the printed lines themselves, in place of the raw model, in their colours or ghosted (faded into the background, in the
     filament's colour). One object holds all of the shell, and it is revealed up to the layer being printed.
     The supports are drawn apart from the shell, since the model has none: the ones already printed, under the layer being printed (in the
     colours of the view with "Lines in colour", otherwise as a see-through ghost, as the model's shadow is), and the ones still to be printed,
     as the same ghost, wherever the shadow is on. */
  const PAST_LOOKS = ['ghost', 'colour', 'mesh'];
  const pastLook = () => (PAST_LOOKS.indexOf(prefs.pastLook) >= 0 ? prefs.pastLook : 'ghost');
  function pastWanted() {                                // are the printed layers shown as lines? (not with the old look, and not without a shell to draw)
    return !!(prefs.layerOnly && prefs.shadow && pastLook() !== 'mesh' && R.shell && R.shell.count > 0 && R.built === job);
  }
  function pastSupWanted() { return !!(prefs.layerOnly && prefs.shadow && R.built === job && R.sup && R.sup.count > 0); }
  function aheadWanted() { return !!(prefs.shadow && R.built === job && R.sup && R.sup.count > 0); }
  function dropStale() {
    if (!R.pastDirty) return;
    disposeObj(R.past); R.past = null; disposeObj(R.pastSup); R.pastSup = null; disposeObj(R.ahead); R.ahead = null; R.pastDirty = false;
  }
  /* The lines of a set of segments, in print order or reversed (so that the last ones can be drawn as a prefix, which is all a line object
     can reveal). How they look: 'colour' (the colours of the view), 'fade' (the filament's colour faded into the background, opaque) or
     'glass' (the filament's colour as the model's shadow has it, and see-through like it). */
  function setLines(set, look, reverse) {
    const n = set.count; if (!n) return null;
    const pos = new Float32Array(n * 6), col = new Float32Array(n * 6), bead = new Float32Array(n * 2);
    const bgc = hexRGB(cssVar('--bg', '#1e2023'));         // (in the space the line colours are in, which the scene's own colour is not)
    const cols = String(job.config.filament_colour || job.config.extruder_colour || '').split(/[;,]/).map((t) => t.trim()).filter(Boolean);
    const tint = cols.map((c) => shadowRGB(hexRGB(c))), neutral = shadowRGB(hexRGB('#9aa3ab'));
    const FADE = ghostLineFade();                        // how much of the background a faded line takes (the Opacity slider)
    let o = reverse ? n - 1 : 0; const step = reverse ? -1 : 1;
    for (let i = 0; i < set.keep.length; i++) {
      if (!set.keep[i]) continue;
      pos.set(R.pos.subarray(i * 6, i * 6 + 6), o * 6); bead[o * 2] = R.bead[i * 2]; bead[o * 2 + 1] = R.bead[i * 2 + 1];
      if (look === 'colour') col.set(R.col.subarray(i * 6, i * 6 + 6), o * 6);
      else {
        const c = tint[job.tool[R.segMove[i]]] || tint[0] || neutral, f = look === 'fade' ? FADE : 0;
        for (let q = 0; q < 3; q++) { const v = c[q] * (1 - f) + bgc[q] * f; col[o * 6 + q] = col[o * 6 + 3 + q] = v; }
      }
      o += step;
    }
    const obj = makeLines(pos, col, 0, bead, look === 'glass'); obj.visible = false; bedGroup.add(obj);
    if (look === 'glass') {                              // its depth first (a child: shown and hidden with it, drawing as many lines, as it shares the geometry)
      const depth = obj.userData.thin ? new THREE.LineSegments(obj.geometry, thinMatDepth) : new THREE.LineSegments2(obj.geometry, lineMatDepth);
      depth.frustumCulled = false; depth.renderOrder = 1; obj.renderOrder = 2; obj.add(depth); obj.userData.depth = depth;
    }
    obj.userData.c0 = Array.from(col.subarray(0, 3)); if (look === 'fade') obj.userData.fade = FADE;
    return obj;
  }
  function ensurePast() {
    dropStale();
    if (R.past) return;
    R.past = setLines(R.shell, pastLook() === 'ghost' ? 'fade' : 'colour', false);
    R.pastC0 = R.past ? R.past.userData.c0 : null;
  }
  function ensurePastSup() { dropStale(); if (!R.pastSup) R.pastSup = setLines(R.sup, pastLook() === 'colour' ? 'colour' : 'glass', false); }
  function ensureAhead() { dropStale(); if (!R.ahead) R.ahead = setLines(R.sup, 'glass', true); }

  function setLayerOnlyObject(layerIdx) {
    if (R.layerObjLayer === layerIdx && R.layerObj) return;
    disposeObj(R.layerObj); R.layerObj = null; R.layerObjLayer = layerIdx;
    const L = job.layers[layerIdx]; if (!L) return;
    const a = R.extPrefix[L.first], b = R.extPrefix[layerIdx + 1 < job.layers.length ? job.layers[layerIdx + 1].first : job.moves];
    const pos = R.pos.slice(a * 6, b * 6), col = R.col.slice(a * 6, b * 6), bead = R.bead.slice(a * 2, Math.max(a + 1, b) * 2);
    R.layerObj = makeLines(pos, col, 0, bead); R.layerObj.userData.base = a;
    bedGroup.add(R.layerObj);
  }

  /* "All Layers" (the button; off, only the layer being printed is drawn, as "Layer only" was) and the Opacity slider under it: how solid the
     layers under the one being printed are, from 1 (solid, as always) to 0 (not there, the layer being printed alone). The layer being printed
     stays solid. Below 1 the layers under it are drawn twice: first only into the depth buffer, then in colour where they are the nearest, so
     they look like one see-through part (you see its outside) and not like every line inside it piled up. */
  const layersOpacity = () => {
    const v = prefs.layersOpacity == null ? NaN : +prefs.layersOpacity;
    return isFinite(v) ? Math.round(Math.min(1, Math.max(0, v)) * 100) / 100 : 1;
  };
  function mainLook(below) {                             // R.main solid, or see-through (0 < below < 1)
    const faded = below > 0 && below < 1, thin = R.main.userData.thin;
    R.main.material = faded ? (thin ? thinMatFade : lineMatFade) : (thin ? thinMat : lineMat);
    R.main.renderOrder = faded ? 2 : 0;                  // (after its depth, which is drawn after everything solid)
    if (faded) R.main.material.opacity = below;
    R.mainDepth.visible = faded && R.main.visible;
  }

  const tmpCol = [0, 0, 0];
  function updateScene(force) {
    if (!job) return;
    const nz = nozzleAt(simT);
    curMove = nz.k;
    const F = job.flags;
    const done = R.extPrefix[nz.k];           // segments fully printed before this move
    const layerIdx = job.layer[nz.k];

    const below = prefs.layerOnly ? 0 : layersOpacity();     // how solid the layers under the one being printed are
    if (below < 1) {
      // the layer being printed on its own, solid; the ones below it see-through over their own depth, or (Layer only, or an opacity of 0) not there
      setLayerOnlyObject(layerIdx);
      if (R.layerObj) { R.layerObj.visible = true; setCount(R.layerObj, Math.max(0, done - R.layerObj.userData.base)); }
      R.main.visible = below > 0; lastShown = -1;
      if (below > 0) setCount(R.main, R.layerObj ? R.layerObj.userData.base : done);
    } else {
      R.main.visible = true; if (R.layerObj) R.layerObj.visible = false;
      if (done !== lastShown || force) { setCount(R.main, done); lastShown = done; }
    }
    mainLook(below);
    // the layers already printed, as their shell lines, under the layer shown
    R.pastShown = 0;
    if (pastWanted() && R.layerObj) {
      ensurePast();
      if (R.past) { R.pastShown = R.shell.before[R.layerObj.userData.base]; setCount(R.past, R.pastShown); R.past.visible = R.pastShown > 0 && !(R.past.userData.fade >= 1); }   // (faded all the way: not there)
    } else if (R.past) R.past.visible = false;
    // the supports already printed, under the layer shown
    R.pastSupShown = 0;
    if (pastSupWanted() && R.layerObj) {
      ensurePastSup();
      if (R.pastSup) { R.pastSupShown = R.sup.before[R.layerObj.userData.base]; setCount(R.pastSup, R.pastSupShown); R.pastSup.visible = R.pastSupShown > 0; }
    } else if (R.pastSup) R.pastSup.visible = false;
    // the supports still to come (the layers after the one being printed), ghosted, with the shadow: the model's shape has none
    R.aheadShown = 0;
    if (aheadWanted()) {
      ensureAhead();
      if (R.ahead) {
        const nl = layerIdx + 1, bnd = R.extPrefix[nl < job.layers.length ? job.layers[nl].first : job.moves];
        R.aheadShown = R.sup.count - R.sup.before[bnd];
        setCount(R.ahead, R.aheadShown); R.ahead.visible = R.aheadShown > 0;
      }
    } else if (R.ahead) R.ahead.visible = false;

    // the segment being extruded right now, drawn up to the nozzle
    if ((F[nz.k] & C.FL_EXTRUDE) && nz.frac > 0) {
      const P = job.pts, a = nz.k * 3, s = done;
      const thin = R.partial.userData.thin;
      const dz = thin ? 0 : R.pos[s * 6 + 2] - P[a + 2];      // same bead offset as the finished line
      const p = new Float32Array([P[a], P[a + 1], P[a + 2] + dz, nz.x, nz.y, nz.z + dz]);
      const c = R.col.slice(s * 6, s * 6 + 6);
      if (thin) {
        R.partial.geometry.attributes.position.array.set(p); R.partial.geometry.attributes.position.needsUpdate = true;
        R.partial.geometry.attributes.color.array.set(c); R.partial.geometry.attributes.color.needsUpdate = true;
      } else {
        R.partial.geometry.setPositions(p); R.partial.geometry.setColors(c);
        const bd = R.partial.geometry.attributes.instanceBead;
        bd.array[0] = R.bead[s * 2]; bd.array[1] = R.bead[s * 2 + 1]; bd.needsUpdate = true;
      }
      R.partial.visible = true;
    } else R.partial.visible = false;

    // travel moves of the current layer up to now
    R.travel.visible = prefs.travel;
    if (prefs.travel) {
      const L = job.layers[layerIdx];
      const a = R.travelPrefix[L ? L.first : 0], b = R.travelPrefix[nz.k + ((F[nz.k] & C.FL_TRAVEL) && nz.frac >= 1 ? 1 : 0)];
      R.travel.geometry.setDrawRange(a * 2, Math.max(0, b - a) * 2);
    }

    // the shadow of the model: what is above the nozzle, still to be printed (all of it while only one layer is shown)
    if (prefs.shadow) {
      ensureShadow();
      if (R.shadow) {
        // the plane keeps what is at or above this height: the top of the layer being printed (the nozzle's own height is no guide:
        // the start G-code may lift it, and the end G-code parks it high). Nothing is cut off during the start G-code.
        const cur = job.layers[layerIdx];
        R.shadowClip = (prefs.layerOnly && !pastWanted()) || !cur || cur.start ? -1e6 : cur.z - 0.001;      // (only layer shown and no printed lines to stand for the model below: the whole model)
        R.shadowPlane.constant = -R.shadowClip;
        R.shadow.visible = true; R.shadowShown = true;
      }
    } else if (R.shadow && R.shadowShown) { R.shadow.visible = false; R.shadowShown = false; }

    // nozzle, bed and gantry
    const slinger = bedSlinger();
    const cy = (job.bed.y0 + job.bed.y1) / 2;
    if (slinger) {
      bedGroup.position.set(0, cy - nz.y, 0);
      headGroup.position.set(nz.x, cy, nz.z);
      gantry.position.set((job.bed.x0 + job.bed.x1) / 2, cy, nz.z + 12);
    } else {
      bedGroup.position.set(0, 0, 0);
      headGroup.position.set(nz.x, nz.y, nz.z);
      gantry.position.set((job.bed.x0 + job.bed.x1) / 2, nz.y, nz.z + 12);
    }
    if (camV.on && camV.slides !== slinger) camViewSync();            // the bed started or stopped sliding: the lens is placed for that
    if (prefs.follow && !prefs.fixed) {
      const target = headGroup.position.clone();
      const delta = target.sub(controls.target).multiplyScalar(0.18);
      controls.target.add(delta); camera.position.add(delta);
    }
    hudState = nz;
    dirty = true;
  }

  /* The filament change card: while the playback is inside an AMS filament change (cut, unload, load, flush, wipe, back to the
     print) it says which colours are being swapped, what is going on now, and how far through the change the printer is. */
  const CHG_COLORS = ['', '#d9534f', '#e0913a', '#4aa3df', '#c7a26b', '#8f9aa3', '#6fbf73', '#9b7fd4'];
  let chgShown = null;
  function filColor(i) {
    const c = String((job && job.config.filament_colour) || '').split(/[;,]/)[i];
    return c && /^#?[0-9a-f]{3,8}$/i.test(c.trim()) ? (c.trim()[0] === '#' ? c.trim() : '#' + c.trim()) : '#9aa3ab';
  }
  /* The printer's own stage (stg_cur) while it prints, changes, unloads or loads filament. Following a print live, the replay can wait at
     the end of a change (at the start of a print: loading the first filament) while the printer has gone on to something else, cleaning
     the nozzle say: the card then goes, as the printer is no longer changing filament. */
  const CHG_STAGES = [-1, 0, 255, 4, 22, 24];
  function printerElsewhere() {
    const st = live.on && live.link === 'online' && liveFresh() ? live.st : null;
    return !!st && typeof st.stage === 'number' && !CHG_STAGES.includes(st.stage);
  }
  function updateChangeCard(ph) {
    const el = $('chg');
    const c = ph && job && !printerElsewhere() && !live.blank ? C.changeAt(job, simT) : null;
    if (!c) { if (chgShown !== null) { el.hidden = true; chgShown = null; } return; }
    if (chgShown !== c) {                              // a new change: its colours and the bar of its phases
      chgShown = c; el.hidden = false;
      $('cgFrom').style.background = filColor(c.from); $('cgTo').style.background = filColor(c.to);
      $('cgTitle').textContent = c.kind === 'nozzle' ? 'Switching nozzle \u00b7 ' + c.sides[0] + ' \u2192 ' + c.sides[1] + ' (filament ' + (c.from + 1) + ' \u2192 ' + (c.to + 1) + ')'
                                                    : 'Changing filament \u00b7 ' + (c.from + 1) + ' \u2192 ' + (c.to + 1);
      const tot = Math.max(1e-6, c.t1 - c.t0);
      $('cgBar').innerHTML = c.segs.map((g) => '<i style="width:' + ((g.t1 - g.t0) / tot * 100).toFixed(3) + '%;background:' + CHG_COLORS[g.ph] + '" title="' + C.CHANGE_PHASES[g.ph] + '"></i>').join('');
    }
    const tot = Math.max(1e-6, c.t1 - c.t0);
    $('cgPhase').textContent = C.CHANGE_PHASES[ph];
    $('cgFill').style.width = Math.max(0, Math.min(100, (simT - c.t0) / tot * 100)).toFixed(1) + '%';
    $('cgLeft').textContent = fmtLong(Math.max(0, c.t1 - simT)) + ' left';
  }

  let hudState = null;
  function updateHud() {
    if (!job || !hudState) return;
    const nz = hudState, k = nz.k, L = job.layer[k], layer = job.layers[L];
    const startOffset = job.layers[0] && job.layers[0].start ? 1 : 0;
    const layerCount = job.layers.length - startOffset;
    const left = prefs.timeShow === 'remaining';              // the large timer: the time passed, or the time left
    // while the printer gets ready the clock waits, and the time left is the printing's: what it will be when layer 1 begins
    const setup = live.on && live.setup, timeLeft = Math.max(0, job.total - (setup ? Math.max(simT, C.setupEnd(job)) : simT));
    $('hTime').textContent = fmtTime(left ? timeLeft : simT);
    $('hOf').textContent = left ? 'left of' : '/';
    $('hTotal').textContent = fmtTime(job.total);
    $('hRemainLbl').textContent = left ? 'Elapsed' : 'Remaining';        // (the row below shows the other one)
    $('hRemain').textContent = fmtLong(left ? Math.max(0, simT) : timeLeft) + (setup && !left ? ' after setup' : '');
    $('hRemain').title = $('hTimer').title = setup ? 'The printer is getting ready. How long that takes varies, so the clock waits: the time left is the printing itself, and it starts counting when layer 1 begins' : '';
    if (!setup) $('hTimer').title = 'Click to switch between the time passed and the time left';
    if (layer && layer.start) $('hLayer').innerHTML = '<span class="of">start G-code</span>';
    else $('hLayer').innerHTML = '<b>' + (L + 1 - startOffset) + '</b><span class="of"> / ' + layerCount + '</span>';      // the layer big, the total beside it
    const lp = layer ? (simT - layer.t0) / Math.max(1e-6, layer.t1 - layer.t0) : 0;
    $('hLayerBar').style.width = Math.round(Math.max(0, Math.min(1, lp)) * 100) + '%';
    $('hZ').textContent = nz.z.toFixed(2) + ' mm' + (layer && layer.h ? '  ·  h ' + layer.h.toFixed(2) : '');
    const F = job.flags[k];
    let kind;
    if (F & C.FL_DWELL) kind = '<span class="muted">Waiting</span>';
    else if (F & C.FL_EONLY) kind = '<span class="muted">' + (job.de[k] < 0 ? 'Retract' : (job.feat[k] === 18 ? 'Flush / purge' : 'Unretract / prime')) + '</span>';
    else if (F & C.FL_TRAVEL) kind = '<span class="muted">Travel</span>';
    else { const f = C.FEATURES[job.feat[k]]; kind = '<span class="dot" style="background:' + f[1] + '"></span>' + f[0]; }
    const ph = job.phase ? job.phase[k] : 0;
    if (ph) kind = '<span class="dot" style="background:' + CHG_COLORS[ph] + '"></span>' + C.CHANGE_PHASES[ph];     // what the filament change is doing
    $('hFeat').innerHTML = kind;
    updateChangeCard(ph);
    const slow = job.aligned && job.plannerDur[k] > 0 ? 1 : 1;
    $('hSpeed').textContent = Math.round(nz.v * slow) + ' mm/s';
    $('hSpeedSet').textContent = (F & C.FL_DWELL) ? '' : 'of ' + Math.round(job.fcmd[k]) + ' set';
    const filArea = Math.PI * Math.pow(job.machine.filamentDiameter / 2, 2);
    const flow = (F & C.FL_EXTRUDE) && job.len[k] > 0 ? nz.v * job.de[k] / job.len[k] * filArea : 0;
    $('hFlow').textContent = (F & C.FL_EXTRUDE) ? flow.toFixed(1) + ' mm³/s' : '–';
    $('hBead').textContent = (F & C.FL_EXTRUDE) && job.beadW[k] > 0 ? job.beadW[k].toFixed(2) + ' × ' + job.beadH[k].toFixed(2) + ' mm' : '–';
    $('hAcc').textContent = (F & C.FL_DWELL) ? '–' : Math.round(job.ac[k]) + ' mm/s²';
    const fc = String(job.config.filament_colour || '').split(/[;,]/)[job.tool[k]];
    $('hTool').innerHTML = (fc ? '<span class="dot" style="background:' + fc.trim() + '"></span>' : '') + (job.tool[k] + 1);
    const srcTxt = sourceLine(job.line[k]); $('hSrc').textContent = srcTxt; if ($('hSrc').title !== srcTxt) $('hSrc').title = srcTxt;          // (the box has a fixed width: a long line is cut off, the whole of it is the tooltip)
    if (codeOpen) {
      const cur = job.line[k];
      if (cur !== codeLastCur) { codeLastCur = cur; codeFollowTo(!playing); renderCode(); }
    }
    // bottom bar
    $('cTime').textContent = fmtTime(simT); $('cTotal').textContent = fmtTime(job.total);
    $('cPct').textContent = Math.floor(simT / Math.max(1e-9, job.total) * 100) + '%';
    if (document.activeElement !== $('layerIn')) $('layerIn').value = Math.max(1, L + 1 - startOffset);
    drawTimeline();
  }

  function ensureLineStarts() {
    if (!lineStarts && gcodeText) {
      // index line starts once, lazily
      const starts = [0]; let i = -1;
      while ((i = gcodeText.indexOf('\n', i + 1)) >= 0) starts.push(i + 1);
      if (starts[starts.length - 1] >= gcodeText.length) starts.pop();     // no empty last line
      lineStarts = Uint32Array.from(starts);
    }
    return lineStarts;
  }
  function lineText(no, max) {
    if (!gcodeText || !no || !ensureLineStarts() || no > lineStarts.length) return '';
    const a = lineStarts[no - 1], b = no < lineStarts.length ? lineStarts[no] - 1 : gcodeText.length;
    return gcodeText.substring(a, Math.min(b, a + (max || 200))).replace(/\r$/, '');
  }
  function sourceLine(no) { return no ? no + ':  ' + lineText(no, 160).trim() : ''; }

  /* ------------------------------------------------------------------ G-code panel
     A virtual list: only the rows in view exist, so a million-line file scrolls as easily as a
     short one. While following, it glides to keep the running line centred; scrolling by hand
     pauses following until "Follow" is pressed again. Clicking a line seeks to it. */
  const ROW = 18, MAX_SCROLL_H = 1.2e7;
  const codeScroll = $('codeScroll'), codeRows = $('codeRows'), codeSpacer = $('codeSpacer');
  let codeOpen = false, codeFollow = true, codeTarget = null, codeLastCur = -1, flashLine = 0, flashUntil = 0;
  function codeCount() { return ensureLineStarts() ? lineStarts.length : 0; }
  function codeGeom() {
    const n = codeCount(), view = codeScroll.clientHeight || 288;
    const realH = n * ROW, H = Math.min(realH, MAX_SCROLL_H), vis = Math.floor(view / ROW);
    return { n, view, H, scaled: realH > MAX_SCROLL_H, vis };
  }
  function firstLineAt(top, g) {      // 0-based index of the first row shown for a scrollTop
    if (!g.scaled) return Math.floor(top / ROW);
    return Math.round(top / Math.max(1, g.H - g.view) * Math.max(0, g.n - g.vis));
  }
  function scrollTopFor(first, g) {
    first = Math.max(0, Math.min(Math.max(0, g.n - g.vis), first));
    if (!g.scaled) return first * ROW;
    return first / Math.max(1, g.n - g.vis) * Math.max(1, g.H - g.view);
  }
  const escHtml = (t) => t.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  function highlight(t) {
    let code = t, comment = '';
    const c = t.indexOf(';'); if (c >= 0) { code = t.substring(0, c); comment = t.substring(c); }
    let html = escHtml(code).replace(/^(\s*)([GMT]\d+(?:\.\d+)?)/i, (m, sp, cmd) =>
      sp + '<span class="' + (/^[mt]/i.test(cmd) ? 'km' : 'k') + '">' + cmd + '</span>');
    html = html.replace(/(\s)([XYZEFIJRSP])(?=[-\d.])/g, '$1<span class="a">$2</span>');
    if (comment) html += '<span class="c">' + escHtml(comment) + '</span>';
    return html;
  }
  function renderCode() {
    if (!codeOpen || !job) return;
    const g = codeGeom();
    codeSpacer.style.height = g.H + 'px';
    const top = codeScroll.scrollTop, first = firstLineAt(top, g);
    const offset = g.scaled ? top : first * ROW;
    const cur = job.line[curMove] || 0;
    let html = '';
    for (let i = first; i < Math.min(g.n, first + g.vis + 3); i++) {
      const no = i + 1;
      html += '<div class="ln' + (no === cur ? ' cur' : no < cur ? ' past' : '') + (no === flashLine && performance.now() < flashUntil ? ' flash' : '') + '" data-line="' + no + '"><span class="no">' + no +
              '</span><span class="tx">' + highlight(lineText(no, 220)) + '</span></div>';
    }
    codeRows.style.transform = 'translateY(' + offset + 'px)';
    codeRows.innerHTML = html;
    $('codeInfo').textContent = 'Line ' + (cur || '–') + ' of ' + g.n.toLocaleString();
  }
  /* Following keeps the running line pinned to the middle row. While playing it moves straight
     there (an eased glide falls behind at high speeds and the highlight drifts out of view);
     the glide is only used for one-off jumps, such as pressing Follow. */
  function codeFollowTo(animate) {
    if (!codeOpen || !codeFollow || !job) return;
    const g = codeGeom(), cur = (job.line[curMove] || 1) - 1;
    const target = scrollTopFor(cur - Math.floor((g.vis - 1) / 2), g);
    if (!animate || playing || Math.abs(target - codeScroll.scrollTop) > g.view * 40) { setCodeScroll(target); codeTarget = null; }
    else codeTarget = target;
  }
  function setCodeScroll(v) { codeScroll.scrollTop = v; renderCode(); }
  function stepCodeScroll() {      // called every animation frame: ease towards the target
    if (codeTarget == null || !codeOpen) return;
    const cur = codeScroll.scrollTop, d = codeTarget - cur;
    if (Math.abs(d) < 0.6) { setCodeScroll(codeTarget); codeTarget = null; return; }
    setCodeScroll(cur + d * 0.22);
  }
  function setFollow(on) {
    codeFollow = on; $('codeFollow').classList.toggle('on', on);
    $('codeFollow').textContent = on ? 'Following' : 'Follow';
    if (on) codeFollowTo(true);
  }
  function setCodeOpen(open) {
    codeOpen = open && !!job;
    $('codePanel').classList.toggle('open', codeOpen); $('hud').classList.toggle('codeOpen', codeOpen);
    $('codePanel').setAttribute('aria-hidden', String(!codeOpen));
    $('codeToggle').setAttribute('aria-expanded', String(codeOpen));
    if (codeOpen) { renderCode(); setFollow(true); codeFollowTo(false); }
  }
  $('codeToggle').onclick = () => setCodeOpen(!codeOpen);
  $('codeFollow').onclick = () => setFollow(true);
  codeScroll.addEventListener('scroll', renderCode);
  // only real user input stops following (programmatic scrolls must not)
  const userScrolled = () => { if (codeFollow) setFollow(false); codeTarget = null; };
  codeScroll.addEventListener('wheel', userScrolled, { passive: true });
  codeScroll.addEventListener('touchstart', userScrolled, { passive: true });
  codeScroll.addEventListener('pointerdown', (e) => { if (e.target === codeScroll) userScrolled(); });   // scrollbar drag
  codeScroll.addEventListener('keydown', (e) => {
    if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End'].includes(e.key)) { e.stopPropagation(); userScrolled(); }
  });
  codeRows.addEventListener('click', (e) => {
    const row = e.target.closest('.ln'); if (!row || !job) return;
    const no = parseInt(row.dataset.line, 10);
    // the first move at or after this line; comments and settings jump to the move that follows
    const L = job.line; let lo = 0, hi = job.moves - 1;
    if (!(hi >= 0)) return;
    if (no > L[hi]) { seek(job.total); }
    else {
      while (lo < hi) { const mid = (lo + hi) >> 1; if (L[mid] < no) lo = mid + 1; else hi = mid; }
      seek(job.t0[lo] + (job.dur[lo] > 0 ? Math.min(1e-4, job.dur[lo] / 2) : 0));
    }
    flashLine = no; flashUntil = performance.now() + 600;
    renderCode();
  });

  /* ------------------------------------------------------------------ timeline */
  const tlc = $('tlc'), tg = tlc.getContext('2d');
  let tlHover = -1;
  function drawTimeline() {
    const dpr = window.devicePixelRatio || 1, w = tlc.clientWidth, h = tlc.clientHeight;
    if (tlc.width !== Math.round(w * dpr) || tlc.height !== Math.round(h * dpr)) { tlc.width = Math.round(w * dpr); tlc.height = Math.round(h * dpr); }
    tg.setTransform(dpr, 0, 0, dpr, 0, 0);
    tg.clearRect(0, 0, w, h);
    const fg = cssVar('--fg', '#ddd'), accent = cssVar('--accent', '#009688');
    const trackY = 14, trackH = 12;
    tg.fillStyle = 'rgba(127,137,142,.18)';
    roundRect(tg, 0, trackY, w, trackH, 6); tg.fill();
    if (!job) return;
    const X = (t) => (t / Math.max(1e-9, job.total)) * w;
    // layer bands: alternating shades, so long layers read as long
    for (let i = 0; i < job.layers.length; i++) {
      const L = job.layers[i]; const x0 = X(L.t0), x1 = X(L.t1);
      if (i % 2) { tg.fillStyle = 'rgba(127,137,142,.12)'; tg.fillRect(x0, trackY, Math.max(0.5, x1 - x0), trackH); }
    }
    tg.save(); roundRect(tg, 0, trackY, w, trackH, 6); tg.clip();
    tg.fillStyle = accent; tg.globalAlpha = 0.85; tg.fillRect(0, trackY, X(simT), trackH); tg.globalAlpha = 1;
    // filament changes: a band along the lower half of the track from the colour that goes to the colour that comes, at least 4 px wide
    for (const c of job.changes || []) {
      const x0 = X(c.t0), x1 = Math.max(x0 + 4, X(c.t1));
      const g = tg.createLinearGradient(x0, 0, x1, 0); g.addColorStop(0, filColor(c.from)); g.addColorStop(1, filColor(c.to));
      tg.fillStyle = g; tg.fillRect(x0, trackY + trackH * 0.45, x1 - x0, trackH * 0.55);
      tg.strokeStyle = 'rgba(0,0,0,.45)'; tg.lineWidth = 1; tg.strokeRect(x0 + 0.5, trackY + trackH * 0.45 + 0.5, x1 - x0 - 1, trackH * 0.55 - 1);
    }
    tg.restore();
    // layer ticks
    const n = job.layers.length, every = n > 400 ? 50 : n > 150 ? 20 : n > 50 ? 10 : 5;
    tg.fillStyle = fg; tg.globalAlpha = 0.35;
    const startOffset = job.layers[0] && job.layers[0].start ? 1 : 0;
    for (let i = startOffset; i < n; i++) {
      const num = i + 1 - startOffset;
      if (num % every) continue;
      const x = X(job.layers[i].t0); tg.fillRect(x, trackY + trackH, 1, 4);
    }
    tg.globalAlpha = 1;
    // events
    const filColors = String(job.config.filament_colour || '').split(/[;,]/);
    for (const ev of job.events) {
      const t = ev.move < job.moves ? job.t0[ev.move] : job.total, x = X(t);
      tg.fillStyle = ev.kind === 'pause' ? '#d9534f' : ev.kind === 'heat' ? '#e0913a' : (filColors[ev.tool] || '#7fb2ff').trim();
      tg.beginPath(); tg.moveTo(x, trackY - 1); tg.lineTo(x - 5, trackY - 9); tg.lineTo(x + 5, trackY - 9); tg.closePath(); tg.fill();
      tg.strokeStyle = 'rgba(0,0,0,.4)'; tg.lineWidth = 1; tg.stroke();
    }
    // playhead
    const px = X(simT);
    tg.fillStyle = fg; tg.fillRect(Math.round(px) - 1, trackY - 3, 2, trackH + 6);
    if (tlHover >= 0) { tg.fillStyle = fg; tg.globalAlpha = .4; tg.fillRect(Math.round(tlHover), trackY, 1, trackH); tg.globalAlpha = 1; }
  }
  function roundRect(g, x, y, w, h, r) {
    g.beginPath(); g.moveTo(x + r, y); g.lineTo(x + w - r, y); g.quadraticCurveTo(x + w, y, x + w, y + r);
    g.lineTo(x + w, y + h - r); g.quadraticCurveTo(x + w, y + h, x + w - r, y + h); g.lineTo(x + r, y + h);
    g.quadraticCurveTo(x, y + h, x, y + h - r); g.lineTo(x, y + r); g.quadraticCurveTo(x, y, x + r, y); g.closePath();
  }
  function timeAtX(clientX) {
    const r = tlc.getBoundingClientRect();
    return Math.max(0, Math.min(1, (clientX - r.left) / r.width)) * (job ? job.total : 0);
  }
  let dragging = false;
  $('tl').addEventListener('pointerdown', (e) => { if (!job) return; dragging = true; $('tl').setPointerCapture(e.pointerId); seek(timeAtX(e.clientX)); });
  $('tl').addEventListener('pointermove', (e) => {
    if (!job) return;
    const r = tlc.getBoundingClientRect(); tlHover = e.clientX - r.left;
    const t = timeAtX(e.clientX);
    if (dragging) seek(t);
    const k = C.moveAt(job, t), L = job.layer[k], so = job.layers[0] && job.layers[0].start ? 1 : 0;
    const ev = job.events.find(ev => Math.abs(((ev.move < job.moves ? job.t0[ev.move] : job.total) - t) / job.total * r.width) < 6);
    const tip = $('tip'); tip.style.display = 'block'; tip.style.left = Math.max(60, Math.min(r.width - 60, tlHover)) + 'px';
    const chg = job.phase && job.phase[k] ? C.CHANGE_PHASES[job.phase[k]] : '';
    tip.textContent = fmtTime(t) + '  ·  ' + (job.layers[L] && job.layers[L].start ? 'start' : 'layer ' + (L + 1 - so)) + (ev ? '  ·  ' + ev.label : '') + (chg ? '  ·  ' + chg : '');
    drawTimeline();
  });
  $('tl').addEventListener('pointerup', () => { dragging = false; });
  $('tl').addEventListener('pointerleave', () => { tlHover = -1; $('tip').style.display = 'none'; drawTimeline(); });

  /* ------------------------------------------------------------------ transport */
  function seek(t) {
    if (!job) return;
    if (live.on) liveSet(false);           // scrubbing, stepping and jumping are the user taking over
    simT = Math.max(0, Math.min(job.total, t));
    updateScene(true); updateHud();
  }
  /* Why playback stopped when it was not the pause button (a stop the user did not ask for is the thing to look for when it "pauses by
     itself"): the Problem report and the debug recording list them. Stops by the transport (pause, the step and jump buttons, keys) say nothing. */
  const stops = [];
  function noteStop(what) {
    stops.push({ at: Date.now(), t: simT, what: what }); if (stops.length > 20) stops.shift();
    if (dbg.on) dbgWrite({ k: 'ev', t: dbgT(), what: 'stop', why: what });
  }
  function setPlaying(p, why) {                    // why: given by what stops playback on its own
    if (!job) p = false;
    if (p && live.on) liveSet(false);      // play while Live: carry on from here at the chosen speed
    if (p && simT >= job.total - 1e-6) simT = 0;
    if (!p && playing && why) noteStop(why);
    playing = p; lastFrame = performance.now();
    $('playIco').innerHTML = p ? '<rect x="6.5" y="5" width="4" height="14" rx="1"/><rect x="13.5" y="5" width="4" height="14" rx="1"/>'
                               : '<path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.4-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z"/>';
  }
  function stepMove(dir) {
    if (!job) return; setPlaying(false);
    let k = C.moveAt(job, simT);
    if (dir > 0) { k++; while (k < job.moves - 1 && job.dur[k] <= 0) k++; seek(k < job.moves ? job.t0[k] + job.dur[k] : job.total); }
    else { const atStart = simT - job.t0[k] < 1e-6; k = atStart ? k - 1 : k; while (k > 0 && job.dur[k] <= 0) k--; seek(Math.max(0, job.t0[Math.max(0, k)])); }
  }
  function stepLayer(dir) {
    if (!job) return;
    // layer steps land on the end of a layer, so the layer is shown complete
    const L = job.layer[C.moveAt(job, simT)];
    const endOf = (i) => Math.max(job.layers[i].t0, job.layers[i].t1 - 1e-4);
    if (dir > 0) {
      if (simT < endOf(L) - 1e-3) seek(endOf(L));
      else seek(L + 1 < job.layers.length ? endOf(L + 1) : job.total);
    } else seek(L > 0 ? endOf(L - 1) : 0);
  }
  function gotoLayer(num) {
    if (!job) return;
    const so = job.layers[0] && job.layers[0].start ? 1 : 0;
    const i = Math.max(0, Math.min(job.layers.length - 1, num - 1 + so));
    seek(job.layers[i].t1 - 1e-6);
  }
  $('play').onclick = () => setPlaying(!playing);
  $('bStart').onclick = () => { setPlaying(false); seek(0); };
  $('bEnd').onclick = () => { setPlaying(false); seek(job ? job.total : 0); };
  $('bPrevM').onclick = () => stepMove(-1);
  $('bNextM').onclick = () => stepMove(1);
  $('bPrevL').onclick = () => stepLayer(-1);
  $('bNextL').onclick = () => stepLayer(1);
  $('layerIn').addEventListener('change', () => gotoLayer(parseInt($('layerIn').value, 10) || 1));
  /* Playback speed: presets, or any multiplier typed into the custom box (0.01× – 10000×). */
  const presetSpeeds = () => [...$('speedSel').options].map(o => parseFloat(o.value)).filter(v => isFinite(v));
  const fmtSpeed = (v) => (Math.round(v * 1000) / 1000) + '×';
  function showSpeed() {
    const isPreset = presetSpeeds().some(v => Math.abs(v - prefs.speed) < 1e-9);
    $('speedSel').value = isPreset ? String(presetSpeeds().find(v => Math.abs(v - prefs.speed) < 1e-9)) : 'custom';
    $('speedCustomWrap').hidden = isPreset;
    if (!isPreset && document.activeElement !== $('speedCustom')) $('speedCustom').value = prefs.speed;
  }
  function setSpeed(v, announce) {
    if (!isFinite(v) || v <= 0) return;
    prefs.speed = Math.min(10000, Math.max(0.01, v)); savePrefs(); showSpeed();
    if (announce) toast('Playback ' + fmtSpeed(prefs.speed));
  }
  $('speedSel').onchange = () => {
    if ($('speedSel').value === 'custom') {
      $('speedCustomWrap').hidden = false; $('speedCustom').value = prefs.speed; $('speedCustom').focus(); $('speedCustom').select();
    } else setSpeed(parseFloat($('speedSel').value));
  };
  $('speedCustom').addEventListener('change', () => setSpeed(parseFloat($('speedCustom').value)));
  $('speedCustom').addEventListener('keydown', (e) => { if (e.key === 'Enter') { setSpeed(parseFloat($('speedCustom').value)); $('speedCustom').blur(); } });
  function bumpSpeed(dir) {
    // the next preset above (or below) the current speed, custom values included
    const opts = presetSpeeds().sort((p, q) => p - q);
    const next = dir > 0 ? opts.find(v => v > prefs.speed + 1e-9) : [...opts].reverse().find(v => v < prefs.speed - 1e-9);
    if (next != null) setSpeed(next, true);
  }

  document.addEventListener('keydown', (e) => {
    if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT')) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (X.open || live.dlgOpen) return;
    switch (e.key) {
      case 'e': case 'E': if (job) { e.preventDefault(); openExport(); } break;
      case 'v': case 'V': if (host) { e.preventDefault(); pipShow(!pip.on); } break;
      case ' ': e.preventDefault(); setPlaying(!playing); break;
      case 'ArrowRight': e.preventDefault(); stepMove(1); break;
      case 'ArrowLeft': e.preventDefault(); stepMove(-1); break;
      case 'ArrowUp': e.preventDefault(); stepLayer(1); break;
      case 'ArrowDown': e.preventDefault(); stepLayer(-1); break;
      case 'Home': setPlaying(false); seek(0); break;
      case 'End': setPlaying(false); seek(job ? job.total : 0); break;
      case '+': case '=': bumpSpeed(1); break;
      case '-': case '_': bumpSpeed(-1); break;
      case 't': case 'T': toggle('travel', $('tTravel')); break;
      case 'l': case 'L': setAllLayers(!!prefs.layerOnly); break;
      case 'f': case 'F': cameraMode('follow'); break;
      case 'x': case 'X': cameraMode('fixed'); break;
      case 'g': case 'G': setCodeOpen(!codeOpen); break;
      case 'c': case 'C': if (job) frame('cam'); break;
    }
  });

  /* ------------------------------------------------------------------ options */
  function toggle(key, btn) { prefs[key] = !prefs[key]; btn.classList.toggle('on', prefs[key]); savePrefs(); updateScene(true); }
  function syncOptionUI() {
    $('tTravel').classList.toggle('on', prefs.travel); syncLayers();
    syncCamMode();
    $('colorSel').value = prefs.color; $('motionSel').value = prefs.motion; $('lineSel').value = prefs.lines;
    $('timingSel').value = prefs.timing; showSpeed(); $('learnChk').checked = prefs.learn !== false; $('bgLearnChk').checked = prefs.learnBackground !== false; $('bgLearnChk').disabled = prefs.learn === false; renderLearn();
    $('pauseLeaveChk').checked = prefs.pauseOnLeave !== false; $('prnChk').checked = prefs.printerCard !== false;
    $('dbgDir').value = typeof prefs.dbgDir === 'string' ? prefs.dbgDir : '';
    syncMouse(); syncBoxes(); $('headChk').checked = prefs.head !== false; $('gantryChk').checked = prefs.gantry !== false; syncShadow(); $('pastSel').value = pastLook();
    $('timeShowSel').value = prefs.timeShow === 'remaining' ? 'remaining' : 'elapsed';
    $('viewSel').value = startView(); $('viewSel').disabled = !savedView(); $('viewClear').disabled = !savedView(); if (viewCur === 'custom' && !savedView()) viewMark(null);
    $('vMine').title = savedView() ? 'Your saved view (Shift-click saves the current view as your own)' : 'Your own view: set the camera the way you want, then Shift-click here to save it';
    $('shadeSel').value = prefs.shade || 'tube';
    $('aaSel').value = aaMode(); $('softSel').value = softenMode(); $('aaNote').textContent = aaCaption();
    headGroup.visible = prefs.head !== false; gantry.visible = prefs.gantry !== false;
    syncCamUI();
  }
  $('optBtn').onclick = (e) => { e.stopPropagation(); $('optPanel').hidden = !$('optPanel').hidden; $('optBtn').classList.toggle('on', !$('optPanel').hidden); };
  document.addEventListener('pointerdown', (e) => {
    if (!$('optPanel').hidden && !$('optPanel').contains(e.target) && e.target !== $('optBtn') && !$('optBtn').contains(e.target)) {
      $('optPanel').hidden = true; $('optBtn').classList.remove('on');
    }
  });
  (function about() {
    const info = window.PLAYBACK_ABOUT; if (!info) return;
    $('verText').textContent = 'Real-time G-code Monitor' + (VARIANT ? ' ' + VARIANT.charAt(0).toUpperCase() + VARIANT.slice(1) : '') + ' v' + info.version + (window.PLAYBACK_BUILD ? ' \u00b7 build ' + window.PLAYBACK_BUILD : '');
    const esc = (t) => String(t).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
    $('changelog').innerHTML = info.entries.map(e => '<h5>v' + esc(e.version) + ' <span>' + esc(e.date || '') + '</span></h5><ul>' +
      e.changes.map(c => '<li>' + esc(c) + '</li>').join('') + '</ul>').join('');
    $('logLink').onclick = (ev) => { ev.preventDefault(); $('changelog').hidden = !$('changelog').hidden; };
  })();
  /* Print options found in this G-code (Bambu conditional blocks). Changing one re-reads the file
     with the new choice and keeps the playback position. */
  function renderFlags() {
    const box = $('flagList');
    const found = job && job.flagsFound ? job.flagsFound : [];
    box.hidden = !found.length;
    if (!found.length) { box.innerHTML = ''; return; }
    const esc = (t) => String(t).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    box.innerHTML = '<div class="flagHead">Print options in this G-code</div>' + found.map(f =>
      '<label class="check" title="' + esc(f.name) + '"><input type="checkbox" data-flag="' + esc(f.name) + '"' + (f.value ? ' checked' : '') + '> ' +
      esc(f.label) + (f.count > 1 ? ' <span class="muted">×' + f.count + '</span>' : '') + '</label>').join('') +
      '<div class="flagNote">Choose them as you will when sending the print. Heating time is not counted.</div>';
    box.querySelectorAll('input[data-flag]').forEach(inp => inp.onchange = () => {
      prefs.flags = Object.assign({}, prefs.flags, { [inp.dataset.flag]: inp.checked }); savePrefs();
      reparse();
    });
  }
  async function reparse() {
    if (!job || !gcodeText) return;
    const frac = simT / Math.max(1e-9, job.total), wasPlaying = playing, before = job.total;
    await loadText(gcodeText, Object.assign({}, currentMeta, { keepFrac: frac, keepView: true }));
    if (job) toast('Print time ' + (job.total < before ? '−' : '+') + fmtLong(Math.abs(job.total - before)) + ' → ' + fmtLong(job.total));
    if (wasPlaying) setPlaying(true);
  }
  $('learnChk').onchange = () => { prefs.learn = $('learnChk').checked; savePrefs(); if (!prefs.learn) learnFlush('switched off'); $('bgLearnChk').disabled = !prefs.learn; liveLearningSay(); retimeJob(); renderLearn(); bgKick(2000); };
  $('bgLearnChk').onchange = () => { prefs.learnBackground = $('bgLearnChk').checked; savePrefs(); bgKick(2000); };
  let learnSure = 0;
  $('learnReset').onclick = () => {
    if (!learnSure) { learnSure = setTimeout(() => { learnSure = 0; $('learnReset').textContent = 'Forget what was learned'; }, 4000); $('learnReset').textContent = 'Click again to forget'; return; }
    clearTimeout(learnSure); learnSure = 0; $('learnReset').textContent = 'Forget what was learned';
    const st = timeStore(); for (const k of Object.keys(st.models)) if (ownKey(k)) delete st.models[k];
    if (st.pace) for (const k of Object.keys(st.pace)) if (ownKey(k)) delete st.pace[k];
    savePrefs(); retimeJob(); renderLearn(); toast('Learned timing forgotten for ' + printerName());
  };
  $('pauseLeaveChk').onchange = () => { prefs.pauseOnLeave = $('pauseLeaveChk').checked; savePrefs(); };
  $('dbgChk').onchange = () => { if ($('dbgChk').checked) dbgStart(); else dbgStop(); };
  $('dbgSave').onclick = (e) => { e.preventDefault(); dbgSave(false); };
  $('dbgDir').onchange = () => { prefs.dbgDir = $('dbgDir').value.trim().replace(/^(["'])(.*)\1$/, '$2').trim(); $('dbgDir').value = prefs.dbgDir; savePrefs(); };       // a path pasted with quotes is still the path
  $('prnChk').onchange = () => { prefs.printerCard = $('prnChk').checked; savePrefs(); renderPrinter(); };
  $('headChk').onchange = () => { prefs.head = $('headChk').checked; headGroup.visible = prefs.head; savePrefs(); dirty = true; };
  $('gantryChk').onchange = () => { prefs.gantry = $('gantryChk').checked; gantry.visible = prefs.gantry; savePrefs(); dirty = true; };
  /* The mouse, as OrcaSlicer's Preferences -> Control has it: what a drag with each button does, and which way the wheel zooms.
     The options and the button at the corner of the view say the same. */
  const DRAG_WORD = { none: 'does nothing', pan: 'pans', rotate: 'rotates' };
  function syncMouse() {
    const m = C.dragMap(prefs.drag, prefs.swapMouse), d = C.DRAG_DEFAULTS;
    $('dragLeft').value = m.left; $('dragMiddle').value = m.middle; $('dragRight').value = m.right;
    $('wheelRevChk').checked = !!prefs.reverseWheel;
    $('vMouse').classList.toggle('on', m.left !== d.left || m.middle !== d.middle || m.right !== d.right);
    $('vMouse').title = 'Mouse: the left button ' + DRAG_WORD[m.left] + ', the middle button ' + DRAG_WORD[m.middle] + ', the right button ' + DRAG_WORD[m.right]
      + '. Click to swap the left and right buttons. Set all three in Options, to match OrcaSlicer\u2019s Preferences \u2192 Control.';
  }
  function setDrag(button, action) {
    const m = C.dragMap(prefs.drag, prefs.swapMouse); m[button] = action;
    prefs.drag = m; prefs.swapMouse = false; savePrefs(); syncMouse();
  }
  $('dragLeft').onchange = () => setDrag('left', $('dragLeft').value);
  $('dragMiddle').onchange = () => setDrag('middle', $('dragMiddle').value);
  $('dragRight').onchange = () => setDrag('right', $('dragRight').value);
  $('wheelRevChk').onchange = () => { prefs.reverseWheel = $('wheelRevChk').checked; savePrefs(); syncMouse(); };
  $('vMouse').onclick = () => { const m = C.dragMap(prefs.drag, prefs.swapMouse); setDrag('left', m.right); setDrag('right', m.left); };
  $('pastSel').onchange = () => { prefs.pastLook = $('pastSel').value; savePrefs(); R.pastDirty = true; if (job) updateScene(true); syncShadow(); };
  /* The ghost of the model (the shadow): the option in Options and the Ghost button in the Model box turn it on and off, and always show
     the same. The Opacity slider under the button sets its opacity (and the ghosted lines'); it is greyed out while there is no ghost to see. */
  /* The button is greyed out when there is no model to show: no print open, the page is not running in OrcaSlicer (the model comes from
     the plugin), or the model was asked for and none was found. Until it is asked for (the ghost off), whether there is one is not known,
     so the button stays usable. After a failure the option in Options, switched off and on, looks again. */
  function linesGhosted() {                             // with the shadow on: are some lines drawn as a ghost (supports, or the printed shell with All Layers off)?
    return !!(prefs.shadow && job && R.built === job && ((R.sup && R.sup.count > 0) || (prefs.layerOnly && pastLook() === 'ghost' && R.shell && R.shell.count > 0)));
  }
  function syncShadow() {
    const on = !!prefs.shadow, g = $('vGhost');
    const none = !host ? 'the model comes from the OrcaSlicer plugin, which this page is not running in'
               : !job ? 'no print is open'
               : R.modelState === 'failed' ? (R.modelWhy || 'OrcaSlicer has no model for this print').replace(/\.$/, '') : '';
    $('shadowChk').checked = on;
    g.disabled = !!none;
    g.classList.toggle('on', on && !none); g.setAttribute('aria-pressed', on && !none ? 'true' : 'false');
    g.title = none ? 'No model to show: ' + none + (R.modelState === 'failed' ? '. To look again, switch \u201cShow a shadow of the whole model\u201d in Options off and on' : '')
      : (on ? 'The ghost of the model is shown: click to hide it' : 'The ghost of the model is hidden: click to show it')
        + ' (the same as \u201cShow a shadow of the whole model\u201d in Options)';
    const f = ghostOpacity(), sl = $('ghostFade');
    sl.value = f; if (document.activeElement !== $('ghostFadeV')) $('ghostFadeV').value = f.toFixed(2);   // (not while it is being typed in)
    sl.disabled = !on || (!!none && !linesGhosted()); $('ghostFadeV').disabled = sl.disabled; $('ghostFadeL').classList.toggle('off', sl.disabled);   // it fades the ghosted lines too, model or not
    applyGhostFade();
  }
  function setShadow(on) {
    prefs.shadow = !!on; savePrefs();
    if (prefs.shadow && R.modelState === 'failed') R.modelState = null;      // asked for again: try to get the model once more
    syncShadow();
    updateScene(true);
  }
  $('shadowChk').onchange = () => setShadow($('shadowChk').checked);
  $('vGhost').onclick = () => setShadow(!prefs.shadow);
  function setGhostOpacity(v, wait) {
    prefs.ghostOpacity = v; delete prefs.ghostFade;
    const o = ghostOpacity(); $('ghostFade').value = o; $('ghostFadeV').value = o.toFixed(2);
    applyGhostFade(wait);
    savePrefs();
  }
  $('ghostFade').oninput = () => setGhostOpacity(+$('ghostFade').value, 120);
  /* The value beside each "Opacity" can be typed in: Enter (or clicking away) sets it, Escape leaves it as it was. 0 to 1, as the slider; "45%"
     is taken as 0.45, and a number out of range is brought inside it. Anything that is not a number puts the value back. */
  function typedValue(box, get, set) {
    box.onfocus = () => box.select();
    const commit = () => {                               // (said here, not left to the browser's change event: a value the page set meanwhile hides it)
      const t = box.value.trim().replace(',', '.');
      if (t === get().toFixed(2)) return;
      let v = parseFloat(t);
      if (/%$/.test(t)) v /= 100;
      if (!isFinite(v)) { box.value = get().toFixed(2); return; }
      set(v, 0);
    };
    box.onkeydown = (e) => {
      if (e.key === 'Enter') { e.preventDefault(); commit(); box.blur(); }
      else if (e.key === 'Escape') { box.value = get().toFixed(2); box.blur(); }
    };
    box.onblur = commit;
  }
  typedValue($('ghostFadeV'), ghostOpacity, setGhostOpacity);
  /* The boxes of buttons at the right of the view fold away with a click on their heading, and open again the same way; remembered */
  const BOX_NAMES = { gCamera: 'Camera', gMouse: 'Mouse', gModel: 'Model' };
  function syncBoxes() {
    const closed = prefs.boxClosed || {};
    for (const id in BOX_NAMES) {
      const shut = !!closed[id], h = $(id + 'H');
      $(id).classList.toggle('closed', shut); h.setAttribute('aria-expanded', shut ? 'false' : 'true');
      h.title = (shut ? 'Open the ' : 'Fold away the ') + BOX_NAMES[id] + ' box';
    }
  }
  for (const id in BOX_NAMES) $(id + 'H').onclick = () => {
    prefs.boxClosed = Object.assign({}, prefs.boxClosed, { [id]: !(prefs.boxClosed || {})[id] }); savePrefs(); syncBoxes();
  };
  $('shadeSel').onchange = () => { prefs.shade = $('shadeSel').value; savePrefs(); recolor(); };
  $('aaSel').onchange = () => { prefs.aa = $('aaSel').value; savePrefs(); $('aaNote').textContent = aaCaption(); aaChanged(); };
  $('softSel').onchange = () => { const m = $('softSel').value; prefs.softenMode = m; prefs.soften = m !== 'off'; savePrefs(); aaChanged(); };
  $('tTravel').onclick = () => toggle('travel', $('tTravel'));
  /* "All Layers" (lit: every layer printed so far; out: only the layer being printed, the old "Layer only", which is what the setting still
     keeps) and the Opacity slider under it, for the layers under the one being printed; greyed out while All Layers is off. */
  function syncLayers() {
    const all = !prefs.layerOnly, b = $('tLayer');
    b.classList.toggle('on', all); b.setAttribute('aria-pressed', all ? 'true' : 'false');
    b.title = all ? 'All the layers printed so far are shown: click to show only the layer being printed (L)' : 'Only the layer being printed is shown: click to show all the layers printed so far (L)';
    const o = layersOpacity(), sl = $('layersFade');
    sl.value = o; if (document.activeElement !== $('layersFadeV')) $('layersFadeV').value = o.toFixed(2);
    sl.disabled = !all; $('layersFadeV').disabled = !all; $('layersFadeL').classList.toggle('off', !all);
  }
  function setAllLayers(on) { prefs.layerOnly = !on; savePrefs(); syncLayers(); updateScene(true); syncShadow(); }
  $('tLayer').onclick = () => setAllLayers(!!prefs.layerOnly);
  function setLayersOpacity(v) {
    prefs.layersOpacity = v;
    const o = layersOpacity(); $('layersFade').value = o; $('layersFadeV').value = o.toFixed(2);
    if (job) updateScene(true);
    savePrefs();
  }
  $('layersFade').oninput = () => setLayersOpacity(+$('layersFade').value);
  typedValue($('layersFadeV'), layersOpacity, setLayersOpacity);
  /* Camera, picked from one drop-down: "Follow" glides the camera along with the nozzle; "Fixed" keeps the camera, the bed and the print
     still and lets only the nozzle move (a bed-slinger's bed then stops sliding); "Free" (neither) leaves the camera where you put it and
     the printer's own motion shows. Kept as the two settings they always were (Fixed wins should both be set). F and X still switch
     Follow and Fixed on and off. Switching must not make the print jump on screen. */
  const camModeOf = () => (prefs.fixed ? 'fixed' : prefs.follow ? 'follow' : 'free');
  function syncCamMode() {
    const sel = $('camMode'), m = camModeOf();
    sel.value = m; sel.title = 'Camera: ' + sel.options[sel.selectedIndex].title;
  }
  function setCamMode(mode) {
    const before = bedGroup.position.y;                          // where the bed sits in the scene right now
    prefs.follow = mode === 'follow'; prefs.fixed = mode === 'fixed';
    syncCamMode();
    savePrefs(); updateScene(true);
    const shift = bedGroup.position.y - before;                  // the bed stopped (or started) sliding: carry the camera with it
    if (shift) { controls.target.y += shift; camera.position.y += shift; controls.sync(); controls.update(); dirty = true; }
  }
  function cameraMode(key) { setCamMode(camModeOf() === key ? 'free' : key); }      // the F and X keys
  $('camMode').onchange = () => setCamMode($('camMode').value);
  function recolor() {
    if (!job) return;
    computeColors();
    if (R.main.userData.thin) R.main.geometry.attributes.color.needsUpdate = true; else R.main.geometry.setColors(R.col);
    R.layerObjLayer = -1; updateScene(true);
  }
  $('colorSel').onchange = () => { prefs.color = $('colorSel').value; savePrefs(); recolor(); };
  $('motionSel').onchange = () => { prefs.motion = $('motionSel').value; savePrefs(); updateScene(true); };
  $('lineSel').onchange = () => { prefs.lines = $('lineSel').value; savePrefs(); if (job) { buildPaths(); updateScene(true); } };
  $('timingSel').onchange = () => {
    prefs.timing = $('timingSel').value; savePrefs();
    if (!job) return;
    const frac = simT / job.total;
    C.applyTiming(job, prefs.timing === 'aligned');
    C.applyLearned(job, learnedFor(job, live.on ? live.st : null)); if (live.on) C.liveRebase(live.trk);
    simT = frac * job.total; describeTiming();
    if (prefs.color === 'layertime') { computeColors(); if (R.main.userData.thin) R.main.geometry.attributes.color.needsUpdate = true; else R.main.geometry.setColors(R.col); }
    updateScene(true); updateHud();
  };

  /* ------------------------------------------------------------------ camera */
  /* "My view": the camera as the user left it, kept with the preferences and used to open a print in place of the isometric view when
     chosen. It is kept relative to the print (which way the camera looks from, how far in terms of the print's size, and where the target
     lies against the print's middle, in print sizes), so it frames a bigger or smaller print the same way. One set from the Cam view is
     kept with the camera's lens (cam), which sees wider than the other views: without it the same place would show less of the print. */
  const pipShiftW = new THREE.Vector3();             // how far the camera was moved to make room for the camera picture (world units)
  const frameOf = () => {
    const m = job.bed.model, size = Math.max(m.maxX - m.minX, m.maxY - m.minY, m.maxZ - m.minZ, 20), yOff = bedSlinger() ? bedGroup.position.y : 0;
    return { cx: (m.minX + m.maxX) / 2, cy: (m.minY + m.maxY) / 2 + yOff, cz: (m.minZ + m.maxZ) / 2, size, d: size * 1.7 + 18 };
  };
  const finite3 = (a) => Array.isArray(a) && a.length === 3 && a.every((v) => typeof v === 'number' && isFinite(v));
  function savedView() {
    const v = prefs.view;
    return v && finite3(v.dir) && finite3(v.off) && typeof v.k === 'number' && isFinite(v.k) && v.k > 0.001 && v.k < 1000 && Math.hypot(v.dir[0], v.dir[1], v.dir[2]) > 1e-6 ? v : null;
  }
  const startView = () => (prefs.viewDefault === 'custom' && savedView() ? 'custom' : 'iso');
  function viewSave() {
    if (!job) { toast('Load a print first, then set the view you want.', true); return; }
    const f = frameOf(), t = controls.target.clone().sub(pipShiftW), v = camera.position.clone().sub(controls.target), dist = v.length();      // (without the room made for the camera picture)
    if (dist < 1e-6) return;
    const r = (x) => Math.round(x * 1e5) / 1e5, first = !savedView();
    prefs.view = { dir: v.divideScalar(dist).toArray().map(r), k: r(dist / f.d), off: [r((t.x - f.cx) / f.size), r((t.y - f.cy) / f.size), r((t.z - f.cz) / f.size)] };
    if (camV.on) { prefs.view.cam = true; camV.own = true; camV.pos = camV.target = null; }      // (from here on it is Mine: it stays put when the bed starts or stops sliding)
    if (first) prefs.viewDefault = 'custom';
    savePrefs(); viewMark('custom'); syncOptionUI();
    toast(first ? 'View saved. New prints will open in it (Options → New prints open in).' : 'View saved.');
  }
  function viewClear() { prefs.view = {}; prefs.viewDefault = 'iso'; savePrefs(); syncOptionUI(); toast('Saved view forgotten: new prints open in the isometric view.'); }
  /* Which view button's view is on screen: 'iso', 'top', 'front', 'custom' (Mine) or 'cam', or null once the user has turned, panned or zoomed
     it (viewCur, kept near the camera's own state). Only that button is lit. (Follow and the room made for the camera picture move the view along
     without changing it.) */
  function viewMark(v) {
    viewCur = v || null;
    const lit = { vIso: 'iso', vTop: 'top', vFront: 'front', vMine: 'custom', vCam: 'cam' };
    for (const id in lit) $(id).classList.toggle('on', viewCur === lit[id]);
  }
  controls.moved = () => { viewAfter = null; if (viewCur) viewMark(null); };      // (the view moved by hand is not taken away by a print still on its way)
  function frame(view) {
    if (!job) return;
    if (view === 'cam') return camViewEnter();
    camViewLeave();
    viewMark(view === 'top' || view === 'front' ? view : view === 'custom' && savedView() ? 'custom' : view === 'bed' ? null : 'iso');
    const m = job.bed.model, bed = job.bed, f = frameOf();
    const yOff = bedSlinger() ? bedGroup.position.y : 0;
    const target = new THREE.Vector3(f.cx, f.cy, f.cz);
    const d = f.d;
    let dir;
    if (view === 'top') dir = new THREE.Vector3(0, -1e-5, 1);          // straight down, front of the bed at the bottom
    else if (view === 'front') dir = new THREE.Vector3(0, -1, 0.12);
    else if (view === 'bed') { const s = Math.max(bed.x1 - bed.x0, bed.y1 - bed.y0); target.set((bed.x0 + bed.x1) / 2, (bed.y0 + bed.y1) / 2 + yOff, 0); dir = new THREE.Vector3(-0.55, -1, 0.8); return place(target, dir.normalize().multiplyScalar(s * 1.6)); }
    else if (view === 'custom' && savedView()) {
      const v = savedView(); target.add(new THREE.Vector3(v.off[0], v.off[1], v.off[2]).multiplyScalar(f.size));
      let far = v.k * d;
      if (v.cam && camViewOk()) { camV.on = camV.own = true; camV.slides = bedSlinger(); setAspect(...stageSize()); }      // (set from the Cam view: with the camera's lens)
      else if (v.cam) { const [w, h] = stageSize(), half = Math.PI / 360; far *= Math.tan(C.camViewFov(C.camViewCfg(camRaw()), w / h) * half) / Math.tan(BASE_FOV * half); }      // (a plate the camera is not made for: the usual lens, from as far as shows the print as big)
      return place(target, new THREE.Vector3(v.dir[0], v.dir[1], v.dir[2]).normalize().multiplyScalar(far));
    }
    else dir = new THREE.Vector3(-0.6, -1, 0.75);
    place(target, dir.normalize().multiplyScalar(d));
  }
  function place(target, offset) {
    pipShiftW.set(0, 0, 0);
    controls.target.copy(target); camera.position.copy(target).add(offset); camera.updateProjectionMatrix(); controls.sync(); controls.update(); dirty = true;
    pipAvoid();
  }
  /* The view from the printer's camera (the Cam button): a view like the others (Iso, Top, Front), put where the printer's camera is, looking where it
     looks, with its field of view, so the replay is seen from the same place and at the same angle as the camera's picture. It is the camera of an A1 on
     the Pivot Pro post by default (core.js, CAM_VIEW) and can be set in Options. The camera is part of the printer's frame: with the bed sliding under the
     nozzle (the A1) it stays where it is while the bed moves, as in the real picture. After that the view can be turned, panned and zoomed as any other;
     it keeps the lens's field of view until another view is picked. */
  const camViewOk = () => !!job && C.camViewApplies(job.bed);
  /* each printer has its own camera, so its own Cam view settings (prefs.camViewBy, by printer); the settings kept before there could be several
     printers (prefs.camView) are the first printer's */
  function camRaw() {
    const by = prefs.camViewBy && typeof prefs.camViewBy === 'object' ? prefs.camViewBy : {}, id = printerId();
    if (by[id] && typeof by[id] === 'object') return by[id];
    return id === 'p1' && prefs.camView && typeof prefs.camView === 'object' ? prefs.camView : {};
  }
  function camPut(cfg) {
    const by = prefs.camViewBy && typeof prefs.camViewBy === 'object' ? Object.assign({}, prefs.camViewBy) : {};
    by[printerId()] = cfg; prefs.camViewBy = by;
  }
  const stageSize = () => { const r = canvas.getBoundingClientRect(); return [Math.max(1, r.width), Math.max(1, r.height)]; };      // (as resize() has it)
  function camViewPlace() {
    if (!camViewOk()) return;
    const slides = bedSlinger(), pose = C.camViewPose(job.bed, C.camViewCfg(camRaw()), slides);
    pipShiftW.set(0, 0, 0); camV.slides = slides;
    camera.position.fromArray(pose.pos); controls.target.fromArray(pose.target);
    setAspect(...stageSize());
    controls.sync(); controls.update(); camV.pos = camera.position.clone(); camV.target = controls.target.clone(); dirty = true;
    pipAvoid();                                          // (room for the camera picture, as the other views make it)
  }
  const camViewUntouched = () => !!(camV.on && camV.pos && camera.position.clone().sub(pipShiftW).distanceTo(camV.pos) < 1e-6 && controls.target.clone().sub(pipShiftW).distanceTo(camV.target) < 1e-6);      // still where it was put (not counting the room made for the camera picture)
  function camViewSync() { if (camViewUntouched()) camViewPlace(); else camV.slides = bedSlinger(); }      // (a view that has been moved is left where it is, as the other views are)
  function camViewEnter() {
    if (!camViewOk()) { toast("The camera view is made for the A1's 256 mm plate."); return; }
    camV.on = true; camV.own = false; viewMark('cam');
    camViewPlace();
  }
  function camViewReset() {                            // the camera's settings (or the printer) changed: the Cam view goes where the camera is now; "My view" stays where it is and only takes the lens
    if (!camV.on) return;
    if (camV.own) { setAspect(...stageSize()); dirty = true; } else camViewPlace();
  }
  function camViewLeave() {
    if (!camV.on) return;
    camV.on = camV.own = false; camV.pos = camV.target = null;
    setAspect(...stageSize()); dirty = true;
  }
  const CAM_FIELDS = [['cvFov', 'fov'], ['cvLensX', 'lensX'], ['cvFront', 'front'], ['cvH', 'h'], ['cvHead', 'head'], ['cvPitch', 'pitch']];
  function syncCamUI() {
    const cfg = C.camViewCfg(camRaw());
    for (const [id, k] of CAM_FIELDS) if (document.activeElement !== $(id)) $(id).value = String(Math.round(cfg[k] * 100) / 100);
    const opts = [...$('cvAspect').options].map((o) => +o.value);
    $('cvAspect').value = String(opts.reduce((b, v) => (Math.abs(v - cfg.aspect) < Math.abs(b - cfg.aspect) ? v : b), opts[0]));
  }
  function camSet(key, value) {                        // one of the camera's settings changed (a number outside what is sensible is not taken)
    const next = Object.assign({}, camRaw());
    if (typeof value === 'number' && isFinite(value)) next[key] = value; else return;
    const cfg = C.camViewCfg(next); if (cfg[key] !== value) return;
    camPut(cfg); savePrefs(); camViewReset();
  }
  for (const [id, k] of CAM_FIELDS) {
    $(id).oninput = () => camSet(k, parseFloat($(id).value));
    $(id).onchange = () => { camSet(k, parseFloat($(id).value)); syncCamUI(); };
  }
  $('cvAspect').onchange = () => { camSet('aspect', parseFloat($('cvAspect').value)); syncCamUI(); };
  $('cvReset').onclick = () => { camPut({}); savePrefs(); syncCamUI(); camViewReset(); };
  /* The camera picture covers part of the view. With the print in its middle it hides a corner of it, so the print is moved over (the camera
     is panned, nothing else changes) just far enough to be clear of the picture, and back when the picture goes. Worked out when the picture
     comes up, when it is moved or resized and when a view is chosen; not while the view is being turned or zoomed. */
  function printBox() {                                // the print's bounding box on screen, in the canvas's pixels
    const m = job.bed.model, r = canvas.getBoundingClientRect(), off = bedGroup.position, v = new THREE.Vector3();
    camera.updateMatrixWorld();
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const x of [m.minX, m.maxX]) for (const y of [m.minY, m.maxY]) for (const z of [m.minZ, m.maxZ]) {
      v.set(x, y, z).add(off).project(camera);
      if (!(v.z < 1)) continue;                        // behind the camera
      const px = (v.x + 1) / 2 * r.width, py = (1 - v.y) / 2 * r.height;
      x0 = Math.min(x0, px); y0 = Math.min(y0, py); x1 = Math.max(x1, px); y1 = Math.max(y1, py);
    }
    return x0 < x1 && y0 < y1 ? [x0, y0, x1, y1] : null;
  }
  const rectArea = (a) => Math.max(0, a[2] - a[0]) * Math.max(0, a[3] - a[1]);
  const rectCut = (a, b) => rectArea([Math.max(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.min(a[3], b[3])]);
  const PIP_ROOM = 14;                                 // px kept between the print and the picture
  function pipRelease() {                              // the print goes back to where it was
    if (pipShiftW.lengthSq() === 0) return;
    camera.position.sub(pipShiftW); controls.target.sub(pipShiftW); pipShiftW.set(0, 0, 0);
    controls.sync(); controls.update(); dirty = true;
  }
  const pipUp = () => !!(pip.on && !pipEl.hidden);
  function pipBox() {                                  // the picture on the stage, with the room kept around it (px)
    const cr = canvas.getBoundingClientRect(), pr = pipEl.getBoundingClientRect();
    return [pr.left - cr.left - PIP_ROOM, pr.top - cr.top - PIP_ROOM, pr.right - cr.left + PIP_ROOM, pr.bottom - cr.top + PIP_ROOM];
  }
  function pipCut() { const B = job && pipUp() ? printBox() : null; return B ? rectCut(B, pipBox()) : 0; }      // how much of the print the picture covers (px²)
  /* keepCut: the print stays where it is unless the picture now covers more of it than that (the picture changed its shape for another camera:
     a view put back exactly as it was left is not moved for that alone) */
  function pipAvoid(keepCut) {
    if (typeof keepCut === 'number' && pipCut() <= keepCut + 1) return;
    pipRelease();
    if (!job || !pip.on || pipEl.hidden) return;
    const cr = canvas.getBoundingClientRect(), W = cr.width, H = cr.height;
    if (!(W > 0 && H > 0)) return;
    const B = printBox(); if (!B) return;
    const P = pipBox();
    if (rectCut(B, P) <= 0) return;                    // clear of it already
    const obst = ['hud', 'viewbtns', 'prn'].map((id) => $(id)).filter((e) => e && !e.hidden && e.offsetParent !== null).map((e) => {
      const q = e.getBoundingClientRect(); return [q.left - cr.left - 8, q.top - cr.top - 8, q.right - cr.left + 8, q.bottom - cr.top + 8]; });
    const base = Math.max(1, rectArea(B));
    const score = (dx, dy) => {                        // how bad it is to have the print here: under the picture or off the screen most, under the other panels a little
      const b = [B[0] + dx, B[1] + dy, B[2] + dx, B[3] + dy];
      return 100 * rectCut(b, P) / base + 100 * (rectArea(b) - rectCut(b, [0, 0, W, H])) / base + 15 * obst.reduce((t, o) => t + rectCut(b, o), 0) / base + 20 * (Math.abs(dx) + 1.6 * Math.abs(dy)) / Math.max(W, H);
    };
    let best = [0, 0], bestS = score(0, 0);
    for (const c of [[P[0] - B[2], 0], [P[2] - B[0], 0], [0, P[1] - B[3]], [0, P[3] - B[1]]]) { const sc = score(c[0], c[1]); if (sc < bestS - 1e-9) { bestS = sc; best = c; } }      // (up and down count for more than sideways: the print is moved over)
    if (!best[0] && !best[1]) return;
    const f = frameOf(), move = controls.panPx(best[0], best[1], new THREE.Vector3(f.cx, f.cy, f.cz).add(bedGroup.position));
    pipShiftW.copy(move); controls.update(); dirty = true;
  }
  $('vIso').onclick = () => frame('iso'); $('vTop').onclick = () => frame('top');
  $('vCam').onclick = () => frame('cam');
  $('vFront').onclick = () => frame('front'); $('vFit').onclick = () => frame(startView());
  $('vMine').onclick = (e) => { if (e.shiftKey) viewSave(); else if (savedView()) frame('custom'); else toast('No saved view yet: set the camera the way you want, then Shift-click Mine (or use Options) to save it.'); };
  $('viewSave').onclick = viewSave; $('viewClear').onclick = viewClear;
  $('viewSel').onchange = () => { prefs.viewDefault = $('viewSel').value === 'custom' && savedView() ? 'custom' : 'iso'; savePrefs(); syncOptionUI(); };
  $('timeShowSel').onchange = () => { prefs.timeShow = $('timeShowSel').value === 'remaining' ? 'remaining' : 'elapsed'; savePrefs(); updateHud(); };
  $('hTimer').onclick = () => { prefs.timeShow = prefs.timeShow === 'remaining' ? 'elapsed' : 'remaining'; savePrefs(); syncOptionUI(); updateHud(); };


  /* ------------------------------------------------------------------ the top bar's text
     What the top bar says on its left (the file, how it was timed, what the printer is doing) is cut off with an ellipsis when there is not
     room for it all: the buttons on its right always keep theirs. Pointing at a piece that is cut off shows all of it; a click keeps it up, to
     copy from, until the next click or Esc. The (i) button, there while anything is cut off, shows all of it at once. (A title a piece has of
     its own is shown under it.) */
  (function topTip() {
    const tip = $('topTip'), more = $('topMore'), L = $('topL'), items = ['file', 'timingBadge', 'liveBadge'].map($);
    let owner = null, pinned = false, raf = 0;
    const cut = (el) => el.scrollWidth > el.clientWidth + 1;
    const truncated = (el) => (el.id === 'file' ? [$('fileName'), $('fileInfo')].some(cut) : cut(el));
    const anyCut = () => items.some((el) => !el.hidden && truncated(el)) || L.scrollWidth > L.clientWidth + 1;
    function takeTitle(el) { if (el.title) { el.dataset.tipTitle = el.title; el.removeAttribute('title'); } }
    function giveTitle(el) { if (el.dataset.tipTitle !== undefined) { if (!el.title) el.title = el.dataset.tipTitle; delete el.dataset.tipTitle; } }
    const add = (tag, cls, text) => { const d = document.createElement(tag); if (cls) d.className = cls; d.textContent = text; tip.appendChild(d); };
    function fill(el) {
      tip.textContent = '';
      if (el === more) {                                                        // everything the bar says
        add('b', '', $('fileName').textContent); add('div', 'tipSub', $('fileInfo').textContent);
        for (const e of [$('timingBadge'), $('liveBadge')]) if (!e.hidden && e.textContent) { add('div', 'tipRow', e.textContent); const t = e.title || e.dataset.tipTitle; if (t) add('div', 'tipSub', t); }
        return;
      }
      add('b', '', el.id === 'file' ? $('fileName').textContent : el.textContent);
      const sub = [el.id === 'file' ? $('fileInfo').textContent : '', el.dataset.tipTitle || ''].filter(Boolean).join('\n');
      if (sub) add('div', 'tipSub', sub);
    }
    function place(el) {
      const r = el.getBoundingClientRect(); tip.hidden = false;
      tip.style.left = '8px';                                    // (measured from the edge: where it was before would squeeze it)
      tip.style.left = Math.max(8, Math.min(r.left, window.innerWidth - tip.offsetWidth - 8)) + 'px'; tip.style.top = (r.bottom + 6) + 'px';
    }
    function hide() { if (owner) { giveTitle(owner); owner.setAttribute && owner.removeAttribute('aria-expanded'); } owner = null; pinned = false; tip.hidden = true; more.setAttribute('aria-expanded', 'false'); }
    function show(el, pin) {
      if (owner && owner !== el) hide();
      owner = el; if (el !== more) takeTitle(el);
      fill(el); place(el); if (pin) pinned = true;
      if (el === more) more.setAttribute('aria-expanded', 'true');
    }
    for (const el of items) {
      el.addEventListener('pointerenter', () => { if (!pinned && truncated(el)) show(el, false); });
      el.addEventListener('pointerleave', () => { if (!pinned && owner === el) hide(); });
      el.addEventListener('click', () => { if (pinned && owner === el) hide(); else if (truncated(el)) show(el, true); });
    }
    more.addEventListener('click', () => { if (owner === more) hide(); else show(more, true); });
    document.addEventListener('pointerdown', (e) => { if (pinned && !tip.contains(e.target) && !(owner && owner.contains(e.target))) hide(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && owner) hide(); });
    const refresh = () => {
      raf = 0; const c = anyCut(); more.classList.toggle('idle', !c);
      if (!owner) return;
      if (!pinned && owner !== more && !truncated(owner)) { hide(); return; }
      if (owner === more && !c) { hide(); return; }
      if (owner !== more) takeTitle(owner);
      fill(owner); place(owner);
    };
    const soon = () => { if (!raf) raf = setTimeout(refresh, 40); };            // (a timer, not a frame: a page nobody is looking at asks for no frames)
    new ResizeObserver(soon).observe(L);
    new MutationObserver(soon).observe(L, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['title', 'hidden'] });
    window.addEventListener('resize', soon);
    soon();
  })();

  /* ------------------------------------------------------------------ anti-aliasing
     The browser's own multisampling (antialias: true) only smooths what the rasteriser decides: the straight edges of each line's
     quad. The round ends and joins of the beads are decided per pixel in the fragment shader (hit or discard), so they come out hard
     whatever the browser does. The cure is more samples per pixel, which is what these modes are:
       browser  the picture goes straight to the screen, as it always did
       off      drawn once per pixel, no smoothing at all
       msaa4    4x multisample target: smooths long straight edges, not the round ends
       ss2      drawn at twice the width and height and averaged: every edge, every end
       still    cheap (msaa4) while anything moves; once the view is still it is refined with 8 slightly shifted ss2 passes (32 samples) */
  const AA_MODES = ['browser', 'off', 'msaa4', 'ss2', 'still'];
  const AA_REFINE = 8, AA_IDLE_MS = 140, AA_MAX_PIXELS = 24e6;
  const AA_JITTER = (() => {
    const halton = (i, b) => { let f = 1, r = 0; while (i > 0) { f /= b; r += f * (i % b); i = Math.floor(i / b); } return r; };
    const j = [[0, 0]];
    for (let i = 1; i < AA_REFINE; i++) j.push([(halton(i, 2) - 0.5) * 0.5, (halton(i, 3) - 0.5) * 0.5]);
    return j;
  })();
  const AA = { targets: new Map(), acc: null, accHalf: false, step: AA_REFINE, calmAt: 0, draws: 0, refined: 0, refines: 0, scale: 1, w: 0, h: 0, shown: 'browser',
               samples: -1, attrAA: null, maxSamples: 0, webgl2: !!renderer.capabilities.isWebGL2 };
  const aaV2 = new THREE.Vector2();
  const aaQuadScene = new THREE.Scene(), aaQuadCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
  const AA_VS = 'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4( position.xy, 0.0, 1.0 ); }';
  const AA_FS = 'uniform sampler2D tex; uniform float alpha; varying vec2 vUv; void main() { gl_FragColor = vec4( texture2D( tex, vUv ).rgb, alpha ); }';
  const aaMatBase = { vertexShader: AA_VS, fragmentShader: AA_FS, depthTest: false, depthWrite: false };
  const aaBlitMat = new THREE.ShaderMaterial(Object.assign({ uniforms: { tex: { value: null }, alpha: { value: 1 } }, blending: THREE.NoBlending }, aaMatBase));
  const aaMixMat = new THREE.ShaderMaterial(Object.assign({ uniforms: { tex: { value: null }, alpha: { value: 1 } }, transparent: true, blending: THREE.NormalBlending }, aaMatBase));
  const aaQuad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), aaBlitMat);
  aaQuad.frustumCulled = false; aaQuadScene.add(aaQuad);
  (function aaProbe() {                                          // what the screen itself gives: tells whether 'browser' has any smoothing at all
    try {
      const gl = renderer.getContext();
      renderer.setRenderTarget(null);
      AA.samples = +gl.getParameter(gl.SAMPLES);
      const at = gl.getContextAttributes && gl.getContextAttributes();
      AA.attrAA = at ? !!at.antialias : null;
      AA.maxSamples = AA.webgl2 ? +gl.getParameter(gl.MAX_SAMPLES) : 0;
    } catch (e) { /* the report just says unknown */ }
  })();
  const aaMode = () => (AA_MODES.indexOf(prefs.aa) >= 0 ? prefs.aa : 'browser');
  // off / width / view. Build 31 kept only an on-off 'soften', which carries over as 'width'.
  const softenMode = () => (prefs.softenMode === 'width' || prefs.softenMode === 'view' ? prefs.softenMode : (prefs.soften ? 'width' : 'off'));
  function aaScaleFor(w, h, want) {                              // never ask for a target the GPU cannot hold
    const mx = renderer.capabilities.maxTextureSize || 4096;
    let s = want;
    while (s > 1 && (w * s > mx || h * s > mx || w * h * s * s > AA_MAX_PIXELS)) s--;
    return s;
  }
  function aaTarget(samples, scale, w, h) {
    const key = samples + 'x' + scale;
    let rt = AA.targets.get(key);
    if (!rt) {
      rt = new THREE.WebGLRenderTarget(w * scale, h * scale, { samples, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: true, stencilBuffer: true });
      // three gives a target's own depth buffer 16 bits, and the bed grid and the lines on it then fight over every pixel. A depth
      // texture is 24 bits, like the screen's. It holds a stencil too (the faded layers under All Layers use it, see ensureMaterials):
      // the multisampled buffer it is copied from has one, and a copy between a depth-and-stencil buffer and a depth-only texture fails,
      // leaving the picture black.
      rt.depthTexture = new THREE.DepthTexture(w * scale, h * scale, THREE.UnsignedInt248Type);
      rt.depthTexture.format = THREE.DepthStencilFormat;
      AA.targets.set(key, rt);
    } else if (rt.width !== w * scale || rt.height !== h * scale) rt.setSize(w * scale, h * scale);
    return rt;
  }
  function aaAccumulator(w, h) {
    if (!AA.acc) {
      const ext = renderer.extensions;
      AA.accHalf = !!(AA.webgl2 && (ext.has('EXT_color_buffer_float') || ext.has('EXT_color_buffer_half_float')));
      AA.acc = new THREE.WebGLRenderTarget(w, h, { type: AA.accHalf ? THREE.HalfFloatType : THREE.UnsignedByteType, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter, depthBuffer: false, stencilBuffer: false });
    } else if (AA.acc.width !== w || AA.acc.height !== h) AA.acc.setSize(w, h);
    return AA.acc;
  }
  function aaKeep(keys, keepAcc) {                               // give the GPU memory back for whatever the mode in use does not need
    for (const [k, rt] of AA.targets) if (keys.indexOf(k) < 0) { rt.dispose(); AA.targets.delete(k); }
    if (AA.acc && !keepAcc) { AA.acc.dispose(); AA.acc = null; }
  }
  function aaQuadTo(target, mat, tex, alpha) {                   // a full-screen copy of a texture, into a target (null: the screen)
    mat.uniforms.tex.value = tex; mat.uniforms.alpha.value = alpha;
    aaQuad.material = mat;
    const ac = renderer.autoClear; renderer.autoClear = false;   // blending onto what is already there
    try { renderer.setRenderTarget(target); renderer.render(aaQuadScene, aaQuadCam); } finally { renderer.autoClear = ac; renderer.setRenderTarget(null); }
  }
  function aaSceneTo(rt) {
    renderer.setRenderTarget(rt);
    try { renderer.render(scene, camera); } finally { renderer.setRenderTarget(null); }
    AA.draws++;
  }
  function aaRefineStep(w, h) {                                  // one more shifted pass, averaged into what is there
    const s = aaScaleFor(w, h, 2), rt = aaTarget(0, s, w, h), acc = aaAccumulator(w, h), k = AA.step, j = AA_JITTER[k];
    camera.setViewOffset(w, h, j[0], j[1], w, h);
    try { aaSceneTo(rt); } finally { camera.clearViewOffset(); }
    if (k === 0) aaQuadTo(acc, aaBlitMat, rt.texture, 1);
    else aaQuadTo(acc, aaMixMat, rt.texture, 1 / (k + 1));
    aaQuadTo(null, aaBlitMat, acc.texture, 1);
    AA.step = k + 1; AA.refined = AA.step; AA.refines++; AA.scale = s;
  }
  function drawScene(q) {                                        // every picture of the 3D view is made here; q: 1 a frame being exported, 2 a saved picture
    const mode = aaMode();
    bedUnder();
    softenUniform.value = { off: 0, width: 1, view: 2 }[softenMode()];
    renderer.getDrawingBufferSize(aaV2);
    const w = Math.max(1, Math.round(aaV2.x)), h = Math.max(1, Math.round(aaV2.y));
    pixelScaleUniform.value = 2 / (camera.projectionMatrix.elements[5] * h);
    AA.w = w; AA.h = h; AA.shown = mode; AA.refined = 0;
    if (mode === 'browser') {
      if (AA.targets.size || AA.acc) aaKeep([]);
      AA.step = AA_REFINE; AA.draws++;
      renderer.render(scene, camera);
      return;
    }
    const ms = AA.webgl2 ? Math.min(4, renderer.capabilities.maxSamples || 4) : 0;
    if (mode === 'ss2' || (mode === 'still' && q === 1)) {
      const s = aaScaleFor(w, h, 2), rt = aaTarget(0, s, w, h);
      AA.scale = s; AA.step = AA_REFINE;
      aaSceneTo(rt); aaQuadTo(null, aaBlitMat, rt.texture, 1);
      aaKeep(['0x' + s], mode === 'still');
      return;
    }
    const rt = aaTarget(mode === 'off' ? 0 : ms, 1, w, h);
    AA.scale = 1; AA.step = AA_REFINE;
    aaSceneTo(rt); aaQuadTo(null, aaBlitMat, rt.texture, 1);
    aaKeep(mode === 'still' ? [(ms) + 'x1', '0x' + aaScaleFor(w, h, 2)] : [(mode === 'off' ? 0 : ms) + 'x1'], mode === 'still');
    if (mode === 'still') {
      AA.step = 0; AA.calmAt = performance.now() + AA_IDLE_MS;
      if (q === 2) while (AA.step < AA_REFINE) aaRefineStep(w, h);   // a saved picture is never left half-refined
    }
  }
  function aaIdle(now) {                                         // called each frame while nothing else changed
    if (AA.step >= AA_REFINE || aaMode() !== 'still' || now < AA.calmAt) return;
    renderer.getDrawingBufferSize(aaV2);
    aaRefineStep(Math.max(1, Math.round(aaV2.x)), Math.max(1, Math.round(aaV2.y)));
  }
  function aaChanged() {                                         // the mode or the softening was changed: draw again from scratch
    AA.step = AA_REFINE; dirty = true;                           // drawn again from scratch; drawScene makes what the mode needs and drops the rest
  }
  function aaCaption() {
    const m = aaMode(), scr = AA.samples < 0 ? 'unknown multisampling' : AA.samples > 1 ? AA.samples + '× multisampling' : 'no multisampling';
    const base = 'This view’s screen has ' + scr + (AA.webgl2 ? '' : ' (WebGL 1)') + '. ';
    const why = {
      browser: AA.samples > 1 ? 'Round line ends are decided in the shader, so they stay hard; pick Supersample to smooth them.' : 'With none, “Browser default” and “Off” look the same.',
      off: 'Nothing is smoothed: sharpest and fastest.',
      msaa4: 'Smooths the long straight edges of lines, not their round ends.',
      ss2: 'Draws at twice the width and height and averages: smooth everywhere, about 4× the work.',
      still: 'Cheap while the picture moves; once still it sharpens over a moment to 32 samples per pixel.'
    }[m];
    return base + why;
  }

  function resize() {
    const r = canvas.getBoundingClientRect();
    const w = Math.max(1, r.width), h = Math.max(1, r.height);
    renderer.setSize(w, h, false);
    setAspect(w, h);
    for (const m of fatMats()) m.resolution.set(w, h);
    AA.step = AA_REFINE; dirty = true; drawTimeline();
    fitLegend();
  }
  new ResizeObserver(resize).observe($('stage'));
  /* The legend (bottom right) stops short of the boxes of buttons above it (top right) and scrolls instead of running into them in a
     short window. Never more than 60% of the view, as before. When there is hardly any room under the boxes, it goes beside them
     (to their left) instead. */
  function fitLegend() {
    const st = $('stage').getBoundingClientRect(), vb = $('viewbtns'), lg = $('legend'), cap = st.height * 0.6;
    const b = vb.hidden ? null : vb.getBoundingClientRect(), room = b ? st.bottom - 10 - (b.bottom + 8) : cap;
    const beside = !!b && room < 90;
    lg.style.right = beside ? Math.ceil(st.right - b.left + 8) + 'px' : '';
    lg.style.maxHeight = Math.floor(Math.max(40, beside ? cap : Math.min(cap, room))) + 'px';
  }
  new ResizeObserver(fitLegend).observe($('viewbtns'));

  function applyTheme() {
    const bg = cssVar('--bg', '#1e2023');
    scene.background = new THREE.Color(bg);
    R.pastDirty = true;                                                       // (ghosted lines fade into this background)
    if (R.shadow) { makeShadowObject(); if (job) updateScene(true); } else if (job && (R.past || R.pastSup || R.ahead)) updateScene(true);       // recoloured for the new theme
    dirty = true;
  }

  /* ------------------------------------------------------------------ main loop */
  /* Out of view, this tab does nothing at all. Leaving the Playback tab (OrcaSlicer hides the tab's web view, which the page sees
     as visibilitychange; see below for the other signals) pauses playback, stops drawing (no animation frame is asked for), stops
     the camera's timer and tells the plugin, which shuts down its connections to the printer (Live and the camera) and posts
     nothing more. Coming back starts all of that again. What arrives meanwhile is kept for the return: a print that was sent is
     shown then, a newer slice is looked for then. */
  let lastLoop = 0, rafId = 0, awayAt = 0, pendingSent = null;
  let leaveTimer = 0, leaveSimT = null, blurAt = 0, inputAt = 0, leaveGraceMs = 4000;
  function startLoop() { if (!rafId) rafId = requestAnimationFrame(loop); }
  function stopLoop() { if (rafId) cancelAnimationFrame(rafId); rafId = 0; }
  /* OrcaSlicer hides a tab's panel without telling the web view inside it (on Windows the page stays
     "visible" and keeps animating), so visibilitychange alone never fires there. Clicking another tab
     does take keyboard focus away from the page, though: a window blur is treated as leaving, and the
     next focus or pointer movement inside the page as coming back. */
  let away = false;
  /* On the Mac, OrcaSlicer's web view does say it is hidden: another OrcaSlicer tab, a minimised window, or one covered by others (Matt's
     problem reports: "away (hidden)", "in view (shown)"). There a window that is in sight but not the focus is not away: with two OrcaSlicer
     windows side by side, one following each printer, the one not clicked in last went idle after a few seconds and dropped its Live. */
  let focusLeaves = !/Macintosh|Mac OS X/.test(navigator.userAgent);
  /* The focus alone going elsewhere is not yet leaving: a pop-up menu, a dialog, a notification or a click in another part of the window
     takes it for a moment and gives it back, and treating each of those as leaving paused the playback "at random" (and shut down the
     connection to the printer and the camera each time). A loss of focus is acted on only if the focus has not come back, and the page has not
     been used, within a few seconds; playback is then paused where it was when the focus went. The page being hidden is acted on at once. */
  function blurSoon() {
    if (away || leaveTimer) return;
    blurAt = performance.now(); leaveSimT = playing && job && !live.on ? simT : null;
    if (leaveGraceMs <= 0) { onLeave('focus lost'); return; }
    leaveTimer = setTimeout(() => {
      leaveTimer = 0;
      if (away || (document.hasFocus() && !document.hidden)) return;
      if (leaveSimT !== null && playing && job && prefs.pauseOnLeave !== false && simT > leaveSimT) { simT = leaveSimT; updateScene(true); updateHud(); }          // (paused where it was when the focus went)
      onLeave('focus lost');
    }, leaveGraceMs);
  }
  function blurCancel() {
    if (!leaveTimer) return;
    clearTimeout(leaveTimer); leaveTimer = 0; leaveSimT = null;
    noteStop('the focus went elsewhere for ' + ((performance.now() - blurAt) / 1000).toFixed(1) + ' s and came back: ignored');
  }
  /* what the clock goes on from when the printer is out of sight (the tab left, or another printer picked): where it is now and the rate it runs at; null when
     the printer is not printing normally or has not been heard from */
  function coastFrom() {
    const running = live.on && live.st && live.st.state === 'running';
    if (running && live.win && live.rate > 0 && live.link === 'online' && liveFresh()) return { t: simT, rate: live.rate };
    if (running && live.coasted && live.coastRate > 0 && live.coastedS < COAST_CHAIN_S) return { t: simT, rate: live.coastRate };       // away again before any report since coming back: the clock was put where the printer probably is, and it goes on from there
    return null;
  }
  function coastOn(t, rate, s) {                             // back after s seconds: the clock goes where the printer probably is by now, until its first report says
    simT = C.liveCoast(live.trk, t, s, rate, job.total);
    live.win = null; live.rate = 0; live.coasted = true; live.coastRate = rate; live.coastedS += s; updateScene(true); updateHud();
    return simT;
  }
  function onLeave(why) {
    if (away) return;
    if (leaveTimer) { clearTimeout(leaveTimer); leaveTimer = 0; leaveSimT = null; }
    away = true; awayAt = performance.now();
    // printing normally and heard from: the printer will go on while the tab is away, and the clock is put where it probably is on return
    live.coast = coastFrom();
    learnFlush('away');                                        // before the recording's away note: nothing is written after it while the tab is out of view
    if (dbg.on) dbgWrite({ k: 'ev', t: dbgT(), what: 'away', why: why || '' });
    if (playing && prefs.pauseOnLeave !== false) setPlaying(false, 'you left the tab (' + (why || 'unknown') + ')');
    stopLoop();
    clearInterval(pip.timer); pip.timer = 0; camStreamStop(); vidStop();
    send({ cmd: 'tab_away', why: why || '' });                     // the plugin closes its connections to the printer
    live.learnSaid = undefined;
  }
  function onReturn(why) {
    if (!away) return;
    away = false;
    const now = performance.now();
    let coasted;
    if (live.on && live.coast && job) {                            // the printer went on printing: the clock moves on by the time away, at the pace it has had over the last minutes; the first report says which layer and percent it is in
      coasted = coastOn(live.coast.t, live.coast.rate, (now - awayAt) / 1000);
    }
    live.coast = null;
    if (dbg.on) dbgWrite({ k: 'ev', t: dbgT(), what: 'back', why: why || '', gap: dbgR((now - awayAt) / 1000), coast: coasted === undefined ? undefined : dbgR(coasted) });
    if (dbg.pendingFinish) setTimeout(dbgFinish, 500);
    if (playing && prefs.pauseOnLeave === false && job) {          // playback that goes on while away: the clock catches up by the time spent
      simT = Math.min(job.total, simT + (now - awayAt) / 1000 * prefs.speed);
      updateScene(true); updateHud();
    }
    lastLoop = 0; lastFrame = now; dirty = true;
    startLoop();
    send({ cmd: 'tab_back', why: why || '' });
    send({ cmd: 'check_latest' });
    bgKick();
    if (live.on) {                                                 // Live and the camera were shut down while away: start them again
      live.link = 'connecting'; live.at = now; live.badgeAt = 0;
      send({ cmd: 'live_start', debug: dbg.on }); renderLiveBadge();
    }
    if (pip.on && pip.held === 'focus' && camLimited() && !camFocused()) pipTimerStart();      // (in sight again, but still not the window in use: the camera stays paused)
    else if (pip.on) {
      pip.paused = false; pip.got = false; pip.lastAt = now;
      pipMessage('Reconnecting to the camera\u2026'); pipTimerStart();
      camStart();
    }
    if (pendingSent) { const sent = pendingSent; pendingSent = null; onPrintSent(sent, true); }
  }
  /* OrcaSlicer hides a tab's panel without always telling the web view inside it, so there are several signals for "gone" (the page
     is hidden, unloaded, or loses the keyboard focus to something outside it) and several for "back" (shown again, focused again,
     or the pointer, a key or the wheel used in it). */
  document.addEventListener('visibilitychange', () => { if (document.hidden) onLeave('hidden'); else onReturn('shown'); });
  window.addEventListener('pagehide', () => onLeave('pagehide'));
  window.addEventListener('blur', () => { if (focusLeaves && !document.hasFocus()) blurSoon(); });
  window.addEventListener('focus', () => { blurCancel(); if (away) onReturn('focus'); });
  const comeBack = (why) => () => { inputAt = performance.now(); blurCancel(); if (away && !document.hidden) onReturn(why); };
  document.addEventListener('pointermove', comeBack('pointer'), { passive: true });
  document.addEventListener('pointerdown', comeBack('pointer'), true);
  document.addEventListener('keydown', comeBack('key'), true);
  document.addEventListener('wheel', comeBack('wheel'), { passive: true, capture: true });

  /* ------------------------------------------------------------------ live follow */
  /* The plugin streams the printer's status ({state, layer, total, percent}); core.js turns it into a
     window of playback time and the clock stays inside it: free-running while the printer prints,
     waiting at the end of the printer's layer, frozen while it is paused or silent. Anything the user
     does to the transport (play, step, scrub, jump) switches Live off. */
  const COAST_CHAIN_S = 1800;       // away again before the printer has reported since the last return: the clock goes on from where it was put, for up to this many seconds in all
  const live = { on: false, link: 'off', detail: '', crowd: '', st: null, at: 0, win: null, rate: 0, matches: true,
                 badgeAt: 0, settings: null, dlgOpen: false, wantGo: false, pickKey: '', noMatch: null, misfit: null, searching: null, pickAt: 0, pickStamp: '', repickWant: false, repickN: 0, retryAt: 0, retryN: 0,
                 okBy: {}, trk: C.liveTracker(), trkJob: null, lastState: '', printId: null, idleSeen: false, flushAt: 0, coast: null, coasted: false, coastRate: 0, coastedS: 0, clk: [], clkAt: 0, mult: [], errs: [], evSeen: 0, alarm: null, dismissed: '' };
  const LIVE_STALE_MS = 9000;                    // the plugin sends something at least every 2 s
  // (a resting feed, the printer not printing, has let go of it: its last report stands until the next look)
  const liveFresh = (now) => !!live.st && (live.link === 'resting' || (now || performance.now()) - live.at < LIVE_STALE_MS);
  const liveUp = () => live.link === 'online' || live.link === 'resting';

  /* The clock's rate while the printer prints: the printer's own speed (its speed mode, as a percentage of the Standard speed the
     G-code's times are for), corrected by what everything it reports says about how fast it really goes (the tracker in core.js). */
  function liveRateNow() { return live.rate * live.trk.k; }
  /* What the printer card shows of it, as multiples of the G-code's own times (the slicer's, at Standard speed): the speed mode; what the learned
     timing says of the printing itself at that mode (from the earlier prints: there from the moment the print is timed); and the replay's
     rate, which is both of those times this print's pace (live.trk.k). Without learned timing the second is 1 and these are what they always were. */
  const learnedPace = () => (job && job.learned && job.learned.pace > 0 ? job.learned.pace : 1);
  const modeMult = () => live.rate * (job && job.speedBase > 0 ? job.speedBase : 1);
  const replayMult = () => modeMult() * learnedPace() * live.trk.k;
  /* What the replay-speed card shows besides the tracker's own numbers: the replay's speed multiplier over the last ten minutes, and how far the replay
     was from the printer each time the layer or percent moved on (the printer was at a known place then; the clock's history says where the replay was). */
  const MON_KEEP_S = 600;
  function liveTrackerReset() { learnFlush('tracker reset'); if (dbg.on) dbgWrite({ k: 'ev', t: dbgT(), what: 'tracker reset' }); const diag = live.trk && live.trk.tm && live.trk.tm.diag; live.trk = C.liveTracker(); if (diag) live.trk.tm.diag = diag; live.lastState = ''; live.flushAt = performance.now(); live.clk = []; live.mult = []; live.errs = []; live.evSeen = 0; }
  /* Another printer is picked: what was found about how this one prints (the pace, the trace, how far off the replay was) is kept with its print, and
     goes on from there when it is picked again, as after leaving the tab. It belongs to the print it was measured on: with another one it starts anew. */
  function trackerKeep() {
    if (!live.on || !job || live.trkJob !== job || !live.trk.reports) return null;
    return { job, trk: live.trk, clk: live.clk, mult: live.mult, errs: live.errs, evSeen: live.evSeen, at: performance.now(), coast: coastFrom(), coastedS: live.coastedS };
  }
  function trackerBack(m) {
    if (!m || m.job !== job || !live.on) return;
    live.trk = m.trk; live.trkJob = job; live.clk = m.clk; live.mult = m.mult; live.errs = m.errs; live.evSeen = m.evSeen;
    C.liveRebase(live.trk);                                  // (the print may have been timed again meanwhile)
    if (dbg.on) dbgWrite({ k: 'ev', t: dbgT(), what: 'tracker back', pace: live.trk.k, slow: live.trk.slow });
    if (m.coast) { live.coastedS = m.coastedS; coastOn(simT, m.coast.rate, (performance.now() - m.at) / 1000); }      // (from where it was left, in the print as it is timed now)
  }
  function liveMonitorNote(st) {
    const wall = live.at / 1000, ev = live.trk.event;
    if (ev.seq !== live.evSeen) {
      live.evSeen = ev.seq;
      const e = C.replayError(live.clk, ev.w, ev.p, live.rate * live.trk.k);
      if (e !== null) {
        live.errs.push({ at: wall, err: e }); if (live.errs.length > 60) live.errs.shift();
        if (dbg.on) { dbg.errs++; dbgWrite({ k: 'err', t: dbgT(), w: dbgR(ev.w - dbg.base), p: dbgR(ev.p), err: dbgR(e), seq: ev.seq }); }
      }
    }
    if (st.state === 'running' && live.rate > 0) {
      live.mult.push({ w: wall, v: replayMult(), nom: modeMult() });
      let drop = 0; while (drop < live.mult.length - 1 && live.mult[drop].w < wall - MON_KEEP_S) drop++;
      if (drop) live.mult.splice(0, drop);
    }
  }
  /* ---- debug recording (Options \u2192 Record Live debug data) -------------------------------------------------------------------------
     Writes down what the live clock works from and what it does, so that a print where it went wrong can be sent for study with its G-code:
     the reports of the printer with the moment each arrived (and, from the plugin, what each message from the printer held and when), the clock
     about twice a second, what the tracker believed after each report, how far off the replay was at each layer or percent change, and when the
     tab was away. One JSON record to a line, kept in memory; Save writes them as one file (compressed when the web view can). It only writes
     when a report arrives or the view draws a frame, so nothing runs while the tab is not in view. */
  const DBG_MAX = 40e6;                                   // characters kept: about fifteen hours of printing
  const dbg = { on: false, lines: [], size: 0, base: 0, reps: 0, clocks: 0, errs: 0, lastClk: -1, dirty: false, capped: false, saved: '', max: DBG_MAX,
                raw: null, finishFor: '', pendingFinish: false, busy: false };
  const dbgR = (v) => Math.round(v * 1000) / 1000;
  const dbgR6 = (v) => Math.round(v * 1e6) / 1e6;                // the moment a report arrived: the tracker works from differences of these, so they are kept to the microsecond
  const dbgT = () => dbgR(performance.now() / 1000 - dbg.base);
  function dbgWrite(rec) {
    if (!dbg.on) return;
    const text = JSON.stringify(rec);
    if (dbg.size + text.length + 1 > dbg.max) {
      dbg.on = false; dbg.capped = true;
      if (live.on) send({ cmd: 'live_debug', on: false });
      toast('The debug recording reached its size limit and stopped. Save it (Options \u2192 Record Live debug data).', true);
      dbgRender(); return;
    }
    dbg.size += text.length + 1; dbg.lines.push(text); dbg.dirty = true;
  }
  function dbgJob() {
    const fp = C.jobFingerprint(job);
    dbgWrite(Object.assign({ k: 'job', t: dbgT(), name: $('fileName').textContent, cid: R.cid || '', timing: prefs.timing,
                             textLen: gcodeText ? gcodeText.length : 0, textHash: gcodeText ? C.fnvHash(gcodeText) : '', learned: job.learned ? { key: job.learned.key, prints: job.learned.prints, total: Math.round(job.total * 10) / 10, base: Math.round(job.learned.baseTotal * 10) / 10 } : null }, fp));
  }
  async function dbgStart() {
    if (dbg.lines.length && dbg.dirty) await dbgSave(true);        // a new recording never throws away one that was not saved
    dbg.lines = []; dbg.size = 0; dbg.reps = dbg.clocks = dbg.errs = 0; dbg.lastClk = -1; dbg.dirty = false; dbg.capped = false; dbg.saved = '';
    dbg.finishFor = ''; dbg.pendingFinish = false; dbg.raw = null;
    dbg.base = performance.now() / 1000; dbg.on = true;
    dbgWrite({ k: 'hdr', format: 'rgp-live-debug', v: 1, build: $('verText').textContent, ua: navigator.userAgent, epoch: Date.now(), at: new Date().toString(),
               timing: prefs.timing, flags: prefs.flags || {}, live: { on: live.on, link: live.link } });
    if (job) dbgJob();
    if (live.on) {
      send({ cmd: 'live_debug', on: true });
      liveTrackerReset(); live.trkJob = job; if (live.st) liveRecompute();      // the tracker starts again with the recording, so that the log holds everything it was told
    }
    dbgRender(); renderLiveBadge();
  }
  function dbgStop() {
    if (!dbg.on) return;
    dbgWrite({ k: 'ev', t: dbgT(), what: 'recording stopped' });
    dbg.on = false;
    if (live.on) send({ cmd: 'live_debug', on: false });
    dbgRender(); renderLiveBadge();
  }
  function dbgRep(observed) {
    const raw = dbg.raw; dbg.raw = null;
    if (!dbg.on || !live.st) return;
    dbg.reps++;
    const trk = live.trk, ln = trk.line, st = Object.assign({}, live.st); delete st.cmd;
    dbgWrite({ k: 'rep', w: dbgR6(live.at / 1000 - dbg.base), t: dbgT(), e: Date.now(), obs: observed, st, raw: raw && raw.length ? raw : undefined,
               win: live.win ? [dbgR(live.win.lo), dbgR(live.win.hi)] : null, rate: live.rate, ok: live.matches, c: dbgR(simT),
               trk: { k: Math.round(trk.k * 1e6) / 1e6, n: trk.anchors.length, made: trk.anchorsMade, cad: dbgR(trk.cadence), ev: trk.event.seq,
                      ln: { seen: ln.seen, n: ln.n, trusted: ln.trusted, lead: dbgR(ln.lead), used: ln.used, good: ln.good, bad: ln.bad, why: ln.why } } });
    const done = st.state === 'finished' || st.state === 'failed', key = (st.task || '') + '|' + (st.job || '');
    if (done && dbg.reps >= 20 && dbg.finishFor !== key) { dbg.finishFor = key; setTimeout(dbgFinish, 4000); }      // the print is over: save, once, after the last reports
  }
  async function dbgFinish() {
    if (!dbg.on) return;
    if (away) { dbg.pendingFinish = true; return; }                  // not in view: nothing runs; it is saved when the tab is back
    dbg.pendingFinish = false;
    if (await dbgSave(true)) dbgStop();
  }
  function dbgRender() {
    $('dbgChk').checked = dbg.on;
    const has = dbg.lines.length > 0;
    $('dbgText').textContent = !has ? 'Not recording.' : (dbg.on ? 'Recording: ' : dbg.capped ? 'Stopped at the size limit: ' : 'Stopped: ') + dbg.reps + ' reports, ' + dbg.clocks +
      ' clock samples, ' + (dbg.size / 1e6).toFixed(1) + ' MB' + (dbg.saved ? ' \u00b7 ' + dbg.saved : dbg.dirty ? ' \u00b7 not saved yet' : '');
    $('dbgSave').hidden = !has;
    $('rRec').style.visibility = dbg.on ? 'visible' : 'hidden';
  }
  async function dbgSave(auto) {
    const lines = dbg.lines, n = lines.length;
    if (!n || dbg.busy) return false;
    dbg.busy = true;
    try {
      if (host) { askReport(); for (let i = 0; i < 20 && rep.plugin == null; i++) await new Promise((r) => setTimeout(r, 100)); }       // the plugin's side of the problem report goes in too
      const tail = { k: 'end', t: dbgT(), reps: dbg.reps, clocks: dbg.clocks, errs: dbg.errs, capped: dbg.capped, report: reportText() };
      const parts = lines.slice(0, n).map((l) => l + '\n'); parts.push(JSON.stringify(tail) + '\n');
      let blob = new Blob(parts, { type: 'application/x-ndjson' });
      const d = new Date(), pad = (v) => String(v).padStart(2, '0');
      const label = ($('fileName').textContent || 'print').replace(/\.(gcode|3mf)$/i, '').replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 40) || 'print';
      let name = 'rgp-debug-' + label + '-' + d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '-' + pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds()) + '.jsonl';
      if (typeof CompressionStream === 'function') {
        try { blob = await new Response(blob.stream().pipeThrough(new CompressionStream('gzip'))).blob(); name += '.gz'; } catch (e) { /* saved as it is */ }
      }
      const where = await deliver(blob, name, null, typeof prefs.dbgDir === 'string' ? prefs.dbgDir.trim() : '');       // the folder chosen in Options (the plugin falls back to its exports folder if it cannot use it)
      if (dbg.lines === lines) { dbg.saved = where; dbg.dirty = lines.length > n; }
      toast((auto ? 'Debug recording saved. ' : '') + where);
      dbgRender();
      return true;
    } catch (err) {
      toast('Could not save the debug recording: ' + (err && err.message || err), true);
      return false;
    } finally { dbg.busy = false; }
  }
  function liveRecompute() {
    live.win = null; live.rate = 0; live.setup = false;
    let observed = false;
    liveModeCheck();
    if (job && live.st && live.st.state !== 'unknown') {
      const r = C.liveWindow(job, live.st);
      live.win = r.win; live.rate = r.rate; live.matches = r.matches; live.setup = !!r.setup;
      if (live.coasted && live.win) { live.coasted = false; live.coastRate = 0; live.coastedS = 0; simT = Math.min(live.win.hi, Math.max(live.win.lo, simT)); updateScene(true); }       // the first report after the clock was moved on: the printer is in this window, not past it
      // learn from the report, once: where the printer is, how fast it really goes, whether its line number can be trusted. Only stretches in
      // which it printed normally teach anything, and another file starts from nothing (another speed mode is dealt with by the tracker)
      if (live.trkJob !== job) { live.trkJob = job; liveTrackerReset(); }
      if (!live.trk.reports) paceStart();
      const st = live.st, steady = st.state === 'running' && [-1, 0, 255].includes(st.stage) && live.matches;
      C.liveObserve(live.trk, job, st, live.win, live.at / 1000, C.liveSpeed(st, job), steady);
      observed = true;
      livePrintCheck(st);
      liveLearnCheck(st);
      liveLearningSay();
      liveMonitorNote(st);
    }
    dbgRep(observed);
    renderLiveBadge();
  }
  function liveText() {
    const st = live.st;
    if (live.link === 'permission') return { text: 'Live · waiting for your answer to OrcaSlicer\u2019s permission prompt (choose Yes)', cls: 'warn' };
    // (unreachable before "connecting": a printer that has not answered once was shown as connecting for ever, the reason hidden)
    if (live.link === 'offline' || (live.link === 'connecting' && live.detail)) return { text: 'Live · printer unreachable, retrying', cls: 'bad' };
    if (live.link === 'connecting' || !st) return { text: 'Live · connecting…', cls: '' };
    if (!liveFresh()) return { text: 'Live · no data from the printer', cls: 'bad' };
    const where = (st.layer >= 1 ? 'layer ' + st.layer + (st.total > 0 ? ' / ' + st.total : '') : '') +
                  (st.percent >= 0 ? (st.layer >= 1 ? ' · ' : '') + st.percent + '%' : '');
    const word = { running: live.setup ? 'setting up' + (st.stage_text ? ' (' + st.stage_text + ')' : '') : where, paused: 'paused' + (where ? ' · ' + where : ''), prepare: 'preparing', finished: 'print finished',
                   idle: 'printer idle', failed: 'print stopped', unknown: 'waiting for status' }[st.state] || '';
    let text = 'Live' + (word ? ' · ' + word : ''), cls = '';
    if (live.link === 'resting') text += ' \u00b7 not connected, looked at every ' + restEvery();
    if (dbg.on) text += ' · REC';
    if (st.state === 'running' && st.speed_pct > 0 && live.rate > 0) text += ' \u00b7 ' + (st.speed_name || 'speed') + ' \u00d7' + replayMult().toFixed(2);      // (as the card's Replay at)
    if (live.alarm) { text += ' \u00b7 ERROR' + (live.alarm.brief ? ': ' + live.alarm.brief : live.alarm.codes[0] ? ' ' + live.alarm.codes[0] : ''); cls = 'bad'; }
    if (live.blank && (live.blank.looking || live.blank.loading || live.searching)) {
      cls = live.alarm ? 'bad' : '';
      text += live.blank.loading ? ' \u00b7 loading the printer\u2019s print\u2026' : ' \u00b7 looking for the printer\u2019s print' + (st.total > 0 ? ' (' + st.total + ' layers)' : '') + '\u2026';
    } else if (live.blank) {
      cls = live.alarm ? 'bad' : 'warn';
      text += ' \u00b7 this print\u2019s G-code is not here' + (live.retryAt > 0 ? ': looking again shortly\u2026' : ': nothing is shown');
    } else if (job && !live.matches) {
      cls = live.alarm ? 'bad' : 'warn';
      if (live.searching) {
        cls = live.alarm ? 'bad' : '';
        text += ' \u00b7 looking for the printer\u2019s print' + (st.total > 0 ? ' (' + st.total + ' layers)' : '') + ' in its plate file and on the printer\u2026';
        return { text, cls };
      }
      text += live.noMatch
        ? ' \u00b7 no saved slice is the printer\u2019s job' + (st.job ? ' \u2018' + st.job + '\u2019' : '') + ' (' + st.total + ' layers)'
          + (live.retryAt > 0 ? ': not on the printer yet, looking again shortly\u2026' : ': open the file you sent')
        : ' \u00b7 the loaded G-code has ' + C.layerCount(job) + ' layers, the printer ' + st.total + ': load the slice that is printing';
    } else if (job && live.misfit && live.misfit.stamp === loadedStamp) {
      cls = live.alarm ? 'bad' : 'warn';
      text += ' \u00b7 its time does not fit the printer\u2019s' + (st.percent >= 0 && st.remaining_min >= 0 ? ' (' + st.percent + '%, ' + Math.round(st.remaining_min) + ' min left)' : '')
        + ': this may not be the print that is running';
    }
    return { text, cls };
  }
  /* The printer's own status, in a card at the top right of the view beside the view buttons (while Live is on and the
     printer is talking): what it is doing, the nozzle and bed temperatures against their targets, and the fans. Its place
     and size are fixed in the page's CSS, so nothing about the layer details can move or resize it. It is hidden when the
     data is old, so it never shows numbers that are no longer true. */
  function fmtTemp(v, target) {
    if (typeof v !== 'number') return '\u2013';
    return Math.round(v) + (typeof target === 'number' && target > 0 ? ' / ' + Math.round(target) : '') + ' \u00b0C';
  }
  /* The "Replay speed" part of the card: the printer's speed mode, what the tracker has learned on top of it, the multiple of real time the
     replay is running at, how far it was from the printer the last few times the printer crossed a known place, and a trace of the multiple
     over the last ten minutes. Like the rest of the card it only writes text and the trace's points: nothing here moves or resizes anything. */
  const SPARK_W = 216, SPARK_H = 30;
  function renderReplay(st) {
    const trk = live.trk, k = trk.k, ln = trk.line, run = st.state === 'running' && live.rate > 0, has = st.speed_pct > 0;
    const setv = (id, text, tip, cls) => { const e = $(id); e.textContent = text; e.title = tip || ''; e.classList.toggle('heat', cls === 'heat'); e.classList.toggle('warn', cls === 'warn'); };
    setv('rMode', has ? '\u00d7' + (st.speed_pct / 100).toFixed(2) + ' ' + (st.speed_name || '') : 'not reported',
         has ? 'The printer\u2019s speed mode' + (st.speed_name ? ' (' + st.speed_name + ')' : '') + ': ' + st.speed_pct + '% of the speed the G-code\u2019s times were made for' : 'The printer does not report its speed mode, so the replay starts from \u00d71');
    const learned = trk.anchors.length >= 2, lp = learnedPace(), tot = lp * k, L = job && job.learned, x3 = (v) => '\u00d7' + v.toFixed(3);
    setv('rLearn', x3(tot), 'The printer really prints ' + x3(tot) + ' as fast as its speed mode says (\u00d71: the mode\u2019s speed is right):' +
         '\n\u2022 ' + (L ? 'learned timing, from ' + L.prints + ' earlier print' + (L.prints === 1 ? '' : 's') + ': ' + x3(lp) + ' for the printing (the start and filament changes are timed apart)' : 'no learned timing for this print: the slicer\u2019s times') +
         '\n\u2022 this print: ' + x3(k) + (learned ? ', from ' + trk.anchors.length + ' places the printer was seen crossing (' + trk.anchorsMade + ' so far)'
                                           : trk.seed !== 1 ? ', where this printer\u2019s earlier prints settled, until this one has crossed a few layers or percents'
                                           : ', nothing measured yet: needs a few layer or percent changes while the printer prints normally'), Math.abs(tot - 1) > 0.02 ? 'heat' : '');
    setv('rEff', run ? x3(replayMult()) : st.state === 'paused' ? 'paused' : '\u2013',
         'The multiple of the G-code\u2019s own times the replay runs at: the speed mode times the learned pace' + (run ? ' (\u00d7' + modeMult().toFixed(2) + ' \u00d7 ' + tot.toFixed(3) + ')' : ''));
    const er = C.liveErrors(live.errs, 10);
    const sg = (v) => (v > 0 ? '+' : v < 0 ? '\u2212' : '') + Math.abs(v).toFixed(1);
    setv('rErr', er ? sg(er.last) + ' s \u00b7 rms ' + er.rms.toFixed(1) : '\u2013',
         er ? 'How far the replay was from the printer when the printer last crossed a layer or percent boundary: ' + sg(er.last) + ' s (negative: the replay was behind; positive: it was ahead and waited for the printer).\nOver the last ' + er.n + ': mean ' + sg(er.mean) + ' s, rms ' + er.rms.toFixed(1) + ' s.'
            : 'Appears after the printer next crosses a layer or percent boundary while printing normally: the replay\u2019s distance from the printer at that moment',
         er && er.rms > 5 ? 'warn' : '');
    const noLine = !(st.line > 0);                       // the latest report has none (the printer does not send it, or has stopped)
    setv('rLine', noLine ? 'not reported' : ln.trusted ? 'trusted \u00b7 ' + (ln.lead >= 0 ? '+' : '\u2212') + Math.abs(ln.lead).toFixed(1) + ' s' : 'not trusted',
         noLine ? 'The printer does not send the G-code line it is on' : ln.trusted ? 'The printer\u2019s G-code line number follows this file; it leads the printer\u2019s position by about ' + ln.lead.toFixed(1) + ' s (allowed for)' :
         'The printer sends a G-code line number, but it does not follow this file closely enough to steer by' + (ln.why ? ' (' + ln.why + ')' : ''));
    // the trace: the multiple the clock ran at, the newest at the right edge; the dashed line is the speed mode's own
    const h = live.mult, now = live.at / 1000;
    let pts = '', base = SPARK_H / 2;
    if (h.length >= 2) {
      const span = Math.max(60, Math.min(MON_KEEP_S, now - h[0].w)), nom = modeMult() || h[h.length - 1].nom;
      let lo = nom, hi = nom;
      for (const q of h) { if (q.v < lo) lo = q.v; if (q.v > hi) hi = q.v; if (q.nom < lo) lo = q.nom; if (q.nom > hi) hi = q.nom; }
      const mid = (lo + hi) / 2, half = Math.max((hi - lo) / 2, 0.06 * mid);          // never zoomed in further than \u00b16%: noise would look like drift
      const yOf = (v) => (3 + (SPARK_H - 6) * (1 - (v - (mid - half)) / (2 * half))).toFixed(1);
      const step = Math.max(1, Math.floor(h.length / 240)), out = [], at = (i) => (SPARK_W * (1 - (now - h[i].w) / span)).toFixed(1) + ',' + yOf(h[i].v);
      for (let i = 0; i < h.length - 1; i += step) out.push(at(i));
      out.push(at(h.length - 1));                          // the newest report is always the point at the right edge
      pts = out.join(' '); base = +yOf(nom);
      $('rSpark').setAttribute('aria-label', 'Replay speed multiplier over the last ' + Math.round(span / 60 * 10) / 10 + ' minutes, from \u00d7' + (mid - half).toFixed(2) + ' to \u00d7' + (mid + half).toFixed(2));
      $('rSparkT').textContent = 'The replay\u2019s speed multiplier over the last ' + (span >= 90 ? Math.round(span / 60) + ' minutes' : Math.round(span) + ' seconds') + ', from \u00d7' + (mid - half).toFixed(2) + ' (bottom) to \u00d7' + (mid + half).toFixed(2) + ' (top); the dashed line is the speed mode\u2019s own, \u00d7' + nom.toFixed(2);
    } else {
      $('rSparkT').textContent = 'The replay\u2019s speed multiplier over the last ten minutes appears here once the printer is printing';
    }
    $('rPoly').setAttribute('points', pts);
    $('rBase').setAttribute('y1', base.toFixed(1)); $('rBase').setAttribute('y2', base.toFixed(1));
  }
  function renderPrinter() {
    const el = $('prn'), st = live.st;
    if (!(live.on && liveUp() && st && liveFresh() && prefs.printerCard !== false)) { el.hidden = true; return; }
    el.hidden = false;                       // its place and size are fixed in the page's CSS: nothing here moves or resizes it
    const stage = st.stage_text || '';
    const word = { running: stage || 'Printing', prepare: stage ? 'Preparing \u00b7 ' + stage : 'Preparing', finished: 'Finished', idle: 'Idle',
                   failed: 'Print stopped', unknown: 'Waiting for status',
                   paused: /paused/i.test(stage) ? stage : 'Paused' + (stage ? ' \u00b7 ' + stage : '') }[st.state] || '';
    const bad = st.error > 0;
    const said = C.errorWords(st, word);                               // (an error in words: its number means nothing to anybody)
    $('pState').textContent = said.text; $('pState').title = said.tip;          // a long status is cut to the card's width; the tooltip has all of it
    $('pState').classList.toggle('warn', bad);
    $('pBed').textContent = fmtTemp(st.bed, st.bed_target);
    const heating = (v, t) => typeof v === 'number' && typeof t === 'number' && t > 0 && Math.abs(v - t) > 5;     // still warming up or cooling
    // the nozzles: a two-nozzle printer's left and right, the one printing in bold; one nozzle: its temperature, and a dash on the second row
    const two = st.nozzles && typeof st.nozzles === 'object';
    const noz = (id, label, v, active, tip) => {
      const t = v && typeof v[0] === 'number' ? v : null;
      $(id + 'L').textContent = label; $(id + 'L').classList.toggle('act', !!active);
      $(id).textContent = t ? fmtTemp(t[0], t[1]) : '\u2013'; $(id).classList.toggle('heat', !!t && heating(t[0], t[1]));
      $(id).title = $(id + 'L').title = tip;
    };
    if (two) {
      const act = st.nozzle_active || '';
      noz('pNozzle', 'Left nozzle', st.nozzles.left, act === 'left', 'Left nozzle' + (act === 'left' ? ': printing' : act ? ': idle' : ''));
      noz('pNozzle2', 'Right nozzle', st.nozzles.right, act === 'right', 'Right nozzle' + (act === 'right' ? ': printing' : act ? ': idle' : ''));
    } else {
      noz('pNozzle', 'Nozzle', [st.nozzle, st.nozzle_target], false, 'Nozzle');
      noz('pNozzle2', 'Right nozzle', null, false, 'This printer has one nozzle');
    }
    $('pBed').classList.toggle('heat', heating(st.bed, st.bed_target));
    // the chamber: a dash for a printer without a sensor (A1, P1); the row is there for every printer, so the card keeps its shape
    const ch = typeof st.chamber === 'number';
    $('pChamber').textContent = fmtTemp(st.chamber, st.chamber_target);
    $('pChamber').title = ch ? 'Chamber: ' + Math.round(st.chamber) + ' \u00b0C' + (st.chamber_target > 0 ? ', heating to ' + Math.round(st.chamber_target) + ' \u00b0C' : '') : 'This printer reports no chamber temperature';
    $('pChamber').classList.toggle('heat', ch && heating(st.chamber, st.chamber_target));
    // a row for each fan; the tooltip has the number the printer actually sent (0 to 255, or 16 steps when it reports no exact one), to check a reading against the printer
    // the same three rows for every printer (the card never changes shape); a fan the model does not have shows a dash and says so
    const absent = new Set(st.fans_absent || []);
    const fan = (id, key, v, raw, what) => {
      const gone = absent.has(key), ok = !gone && typeof v === 'number';
      $(id).textContent = ok ? v + '%' : '\u2013';
      $(id).title = gone ? 'This printer has no ' + what.toLowerCase() : ok ? what + ': ' + v + '%' + (raw != null ? ' (the printer sent ' + raw + ' of ' + (st.fan_scale || 15) + ')' : '') : '';
    };
    // the names the printer's own screen gives them (the X2D's change with its air duct mode: heating or cooling)
    const L = st.fan_labels || {}, mode = L.mode ? ' (' + L.mode + ' mode)' : '';
    const name = (id, key, dflt) => { const t = L[key] || dflt; $(id + 'L').textContent = t; $(id + 'L').title = t + mode; return t + mode; };
    fan('pFanPart', 'part', st.fan_part, st.fan_part_raw, name('pFanPart', 'part', 'Part fan'));
    fan('pFanAux', 'aux', st.fan_aux, st.fan_aux_raw, name('pFanAux', 'aux', 'Aux fan'));
    fan('pFanChamber', 'chamber', st.fan_chamber, st.fan_chamber_raw, name('pFanChamber', 'chamber', 'Chamber fan'));
    // a second aux fan (the X2D's right one): a dash for a printer that reports none (the row is there for every printer: the card keeps its shape)
    if (typeof st.fan_right !== 'number' && !/^Right/.test(L.right || '')) absent.add('right');
    fan('pFanRight', 'right', st.fan_right, null, name('pFanRight', 'right', '2nd aux fan'));
    renderReplay(st);
    renderLearnSkip();
  }
  /* The big error overlay. It stays up while the printer reports the error; Dismiss hides it for that error only (the badge keeps saying
     ERROR), and a different error brings it back. It is only drawn while Live is on and the status is fresh. */
  function renderAlarm() {
    const el = $('alarm');
    const a = live.on && liveUp() && live.st && liveFresh() ? C.liveAlarm(live.st) : null;
    live.alarm = a;
    if (!a) { live.dismissed = ''; el.hidden = true; return; }
    if (a.key === live.dismissed) { el.hidden = true; return; }
    el.hidden = false; el.classList.toggle('stopped', a.stopped);
    $('aHead').textContent = a.title;
    $('aLines').textContent = a.lines.join('\n');
    $('aWhy').textContent = a.why.join('\n\n');
    $('aWhy').hidden = !a.why.length;
    $('aCodes').textContent = (a.codes.length > 1 ? 'Codes ' : 'Code ') + a.codes.join(', ');
    $('aCodes').hidden = !a.codes.length;
  }
  $('aDismiss').addEventListener('click', () => { if (live.alarm) live.dismissed = live.alarm.key; renderAlarm(); renderLiveBadge(); });
  /* why Live cannot reach the printer, in words: what the plugin's connection said, and for a printer that does not answer, the likely
     reason (an A1 or P1 answers only a few connections on the LAN: every OrcaSlicer window, Bambu Studio and Bambu Handy takes one). When
     the plugin could count the connections open to the printer from this computer, it says whose they are instead (live.crowd). */
  /* a printer that is not printing is let go of (the plugin closes its connection, so OrcaSlicer and the others find a place) */
  const restEvery = () => { const s = +live.every || 120; return s >= 120 ? Math.round(s / 60) + ' min' : s + ' s'; };
  function restWhy() {
    return 'The printer is not printing, so Live has let go of it: its connection is closed, to leave its few places to OrcaSlicer and the others. ' +
      'Live looks again every ' + restEvery() + ', and at once when a print is sent from OrcaSlicer. What you see is its last report.';
  }
  function liveWhy() {
    const d = live.detail || '';
    return 'The printer could not be reached: ' + d + '.' + (live.crowd ? ' ' + live.crowd : /did not answer|refused the connection|timed out|no data/i.test(d)
      ? ' An A1 or P1 answers only a few connections at a time, and each OrcaSlicer window, Bambu Studio and Bambu Handy takes one: close one of them and Live connects by itself.' : '');
  }
  function renderLiveBadge() {
    renderAlarm();
    renderPrinter();
    const b = $('liveBadge');
    if (!live.on) { b.hidden = true; return; }
    const t = liveText();
    b.hidden = false; b.className = 'badge ' + t.cls; b.textContent = t.text;
    const notes = C.liveNotices(live.st);
    b.title = (live.detail ? liveWhy() + '\n' : '') + (live.link === 'resting' ? restWhy() + '\n' : '') + (live.st && live.st.job ? 'Printer job: ' + live.st.job + '\n' : '') + (notes.length ? 'Printer messages (not errors: the print goes on): ' + notes.join('\n') + '\n' : '') + (live.alarm ? 'Error: ' + live.alarm.why.concat(live.alarm.codes).join('\n') + '\n' : '') + (live.st ? C.trackInfo(live.trk) : '') + (dbg.on ? '\nRecording debug data: ' + dbg.reps + ' reports, ' + (dbg.size / 1e6).toFixed(1) + ' MB' : '');
    dbgRender();
  }
  function liveSet(on) {
    if (on === live.on) return;
    if (on && !job) { toast('Load the G-code that is printing first (Latest slice).', true); return; }
    live.on = on; live.link = on ? 'connecting' : 'off'; live.detail = ''; live.crowd = ''; live.st = null; live.win = null; live.setup = false; live.coasted = false; live.coastRate = 0; live.coastedS = 0; live.at = performance.now();
    live.pickKey = ''; live.noMatch = null; live.misfit = null; live.searching = null; live.repickWant = false; live.repickN = 0; live.retryAt = 0; live.retryN = 0;
    if (live.blank) liveBlank(null);
    if (dbg.on) dbgWrite({ k: 'live', t: dbgT(), on: on });
    liveTrackerReset(); live.trkJob = job; live.alarm = null; live.dismissed = '';
    if (!on) retimeJob();
    $('liveBtn').classList.toggle('on', on);
    if (on) { setPlaying(false, 'Live was switched on'); lastFrame = performance.now(); }
    send(on ? { cmd: 'live_start', debug: dbg.on } : { cmd: 'live_stop' });
    live.learnSaid = undefined; liveLearningSay();
    renderLiveBadge();
  }
  function liveFrame(now) {
    const dt = Math.min(0.25, (now - lastFrame) / 1000); lastFrame = now;
    const t0 = simT;
    if (live.win) simT = C.liveClock(live.trk, simT, dt, performance.now() / 1000, live.win, live.link === 'online' && liveFresh(now) ? liveRateNow() : 0);     // the same clock the reports are stamped with
    const wallNow = performance.now() / 1000;
    if (live.win && wallNow - live.clkAt >= 0.1) { live.clkAt = wallNow; live.clk.push([wallNow, simT]); if (live.clk.length > 1300) live.clk.splice(0, live.clk.length - 1200); }
    if (dbg.on && live.win && wallNow - dbg.lastClk >= 0.5) {
      dbg.lastClk = wallNow; dbg.clocks++;
      dbgWrite({ k: 'c', t: dbgR(wallNow - dbg.base), c: dbgR(simT), lo: dbgR(live.win.lo), hi: dbgR(live.win.hi), r: Math.round(liveRateNow() * 1e4) / 1e4 });
    }
    if (simT !== t0) updateScene(Math.abs(simT - t0) > 3);
    if (now - hudTimer > 90) { hudTimer = now; updateHud(); }
    if (now - live.badgeAt > 1000) { live.badgeAt = now; renderLiveBadge(); }   // "no data" appears with time, not with a message
  }
  /* The G-code on screen has to be the one the printer is printing, not whatever was sliced last (another project may
     have been sliced since). When the printer's job changes, the plugin looks through the saved slices for the one
     with the printer's layer count (then name, then "was sent", then newest) and sends it. */
  const LIVE_PICK_RETRIES = 6;
  function liveMaybePick() {
    const st = live.st;
    if (!live.on || !st || !host) return;
    if (!['running', 'paused', 'prepare', 'finished'].includes(st.state)) return;
    if (!(st.total > 0) && !st.job) return;
    const key = (st.job || '') + '|' + (st.file || '') + '|' + (st.total > 0 ? st.total : 0) + '|' + (st.task || '');
    /* Several saved slices can have the printer's layer count (the plates of one project often do). The printer's percent and minutes
       left tell them apart, but not at the very start, when it has not reported them yet: look once more when it has (at most 3 times,
       and only while the tab still shows what the last look chose). */
    const again = key === live.pickKey && live.repickWant && live.repickN < 3 && st.state === 'running' && st.percent >= 1 && st.remaining_min >= 0
      && loadedStamp === live.pickStamp && performance.now() - live.pickAt > 20000;
    /* A print sent from Bambu Studio, Bambu Handy or Bambu's cloud never reached OrcaSlicer: its G-code is read from the printer's own copy,
       which some printers write only some seconds after the print has started. The plugin says when to look again (a few times). */
    const retry = key === live.pickKey && live.retryAt > 0 && performance.now() >= live.retryAt;
    if (key === live.pickKey && !again && !retry) return;
    if (again) live.repickN++; else if (!retry) live.repickN = 0;
    if (retry) live.retryN++; else if (key !== live.pickKey) live.retryN = 0;
    live.retryAt = 0;
    live.pickKey = key; live.pickAt = performance.now();
    /* nothing is shown for a print until the plugin has said which G-code it is: not the print that was on screen, nor the last one sent
       (a print already found for this printer, and still on screen, stays: switching back to a printer) */
    const ok = live.okBy[printerId()];
    if (ok && ok.key === key && ok.stamp && ok.stamp === loadedStamp) { if (live.blank) liveBlank(null); }      // (back to a print found before)
    else if (!(again || retry)) liveBlank({ looking: true });
    send({ cmd: 'live_pick', job: st.job || '', file: st.file || '', state: st.state || '', total: st.total > 0 ? st.total : 0, have: loadedStamp || '', for: printerId(),
           pct: st.percent >= 0 ? st.percent : -1, remain: st.remaining_min >= 0 ? st.remaining_min : -1, speed: st.speed_pct > 0 ? st.speed_pct / 100 : 0,
           origin: st.origin || '', started: st.started > 0 ? st.started : st.rec_at > 0 ? st.rec_at / 1000 : 0 });     // (when the print started: was it the one OrcaSlicer sent?)
  }
  /* A print was just sent (or started) from OrcaSlicer: the preview is that slice, whatever was on screen before and whether or not
     it looks like the same model (the same project sliced again with other settings is a different G-code). */
  function onPrintSent(msg, later) {
    if (!host || !msg.id) return;
    if (prefs.shadow && !later) send({ cmd: 'save_model', id: msg.id });     // its model is kept with it, whatever is opened in OrcaSlicer afterwards
    if (away) { pendingSent = msg; return; }                                  // shown when the tab is back: nothing is loaded in the background
    /* with two printers busy, a print sent to the one the tab does not follow is not shown: it is that printer's (OrcaSlicer says which
       printer a print went to by its serial number) */
    const s = live.settings || {}, dev = String(msg.dev || '').trim().toUpperCase(), mine = String(s.serial || '').trim().toUpperCase();
    if (dev && mine && dev !== mine) {
      const other = (Array.isArray(s.printers) ? s.printers : []).find((p) => String(p.serial || '').trim().toUpperCase() === dev);
      if (other) held.delete(other.id);                                       // (its print kept here is no longer what it was last sent)
      toast('Print sent to ' + (other ? other.name : 'another printer') + ': the tab follows ' + printerName() + (other ? '. Pick ' + other.name + ' next to Live to watch it.' : '.'));
      return;
    }
    live.pickKey = '';                                                         // (Live looks again at what the printer it follows is printing)
    if (job && R.cid === msg.id) toast('Print sent: this is the slice on screen');
    else {
      toast('Print sent: showing ' + (msg.name || 'its slice') + (msg.when ? ' (sliced ' + msg.when + ')' : ''));
      send({ cmd: 'load_capture', id: msg.id, quiet: true, for: printerId() });
    }
  }
  /* The printer's print is not here: no saved slice is it (the ones with its layer count are other prints: their time is not the printer's),
     and its file could not be read. Nothing is shown rather than another print's model; the printer's card, the camera and the badge stay.
     It ends with a print that is found, with a file opened by hand, and when Live is switched off. */
  function liveBlank(msg) {
    live.blank = msg || null;
    $('unknown').hidden = !live.blank;
    if (live.blank) {
      const what = (live.st && live.st.job ? '“' + live.st.job + '”' : 'The printer’s print') + (live.st && live.st.total > 0 ? ' (' + live.st.total + ' layers)' : '');
      $('unknownHead').textContent = msg.looking ? 'Looking for this print’s G-code…' : msg.loading ? 'Loading this print’s G-code…' : 'This print’s G-code is not here';
      $('unknownWhy').textContent = msg.looking ? what + ': checking which saved slice it is, in its plate file and on the printer. A large file can take a few minutes to read from the printer.'
        : msg.loading ? what + ': ' + (msg.name || 'its slice') + '.'
        : what + ': ' + (msg.reason || 'no saved slice is this print') + '.';
      $('hud').hidden = true; $('legend').hidden = true; $('chg').hidden = true;
      chgShown = null;                                   // (the change card comes back with the print, however soon: it is shown afresh)
    } else if (job) { $('hud').hidden = false; $('legend').hidden = false; }
    dirty = true; renderLiveBadge(); liveLearningSay();      // (learning stops while nothing is shown, and starts again with the print)
  }
  function onLivePick(msg) {
    if (!live.on) return;
    if (msg.searching) { live.searching = msg; renderLiveBadge(); return; }     // still looking: not "no saved slice" yet
    live.searching = null;
    if (!msg.found) liveBlank(msg);
    else {
      live.okBy[printerId()] = { key: live.pickKey, stamp: msg.stamp };     // the plugin says this G-code is the print
      if (msg.same || msg.stamp === loadedStamp) { if (live.blank) liveBlank(null); }
      else liveBlank({ loading: true, name: msg.name });                     // (it is on its way: shown when it is here)
    }
    live.noMatch = msg.found ? null : msg;
    live.retryAt = !msg.found && msg.retry > 0 && live.retryN < LIVE_PICK_RETRIES ? performance.now() + msg.retry * 1000 : 0;
    live.misfit = msg.found && msg.misfit ? msg : null;                  // the slice has the printer's layer count but not its time: the badge says so
    live.repickWant = !!(msg.found && ((msg.alike > 1 && !msg.timed) || msg.recheck)); live.pickStamp = msg.found ? msg.stamp : '';
    if (msg.found && !msg.same) toast('Showing the print that is on your printer: ' + (msg.name || 'sliced G-code'));
    renderLiveBadge();
  }
  function onLiveStatus(msg) {
    if (!live.on) return;                        // a straggler from a feed that was just switched off
    live.link = msg.link || 'online'; live.at = performance.now();
    if (live.link === 'offline') { live.detail = String(msg.detail || 'no reason given'); live.crowd = String(msg.crowd || ''); }   // (kept through the next try, until the printer answers)
    if (live.link === 'resting') live.every = +msg.every || 0;
    if (live.link === 'online' || live.link === 'resting') {     // (resting: the last report before Live let go of the printer)
      live.detail = ''; live.crowd = '';
      // a print that starts after one that ended is a new print, even with the same name and the same layers: look again
      const before = live.st && live.st.state;
      if (['finished', 'idle', 'failed'].includes(before) && ['prepare', 'running'].includes(msg.state)) live.pickKey = '';
      const raw = msg.dbg; delete msg.dbg;                  // what the plugin's debug recording adds: not part of the status
      live.st = msg; dbg.raw = raw || null; liveRecompute(); dbg.raw = null; liveMaybePick();
    } else {
      if (dbg.on) dbgWrite({ k: 'link', t: dbgT(), link: live.link, detail: msg.detail || '' });
      renderLiveBadge();
    }
  }
  function onLiveError(msg) {
    if ($('liveDlg').hidden === false) $('lErr').textContent = msg.message || 'Something went wrong';
    else toast(msg.message || 'Live: something went wrong', true);
    if (msg.fatal) liveSet(false);
  }
  function onLiveSettings(msg) {
    const was = live.settings ? printerId() : null;
    live.settings = msg;
    renderPrinters(); heldPrune();
    if (was !== null && printerId() !== was) onPrinterChanged(was);
    else if (was === null) live.pfx = printerId();
    if (msg.need) { openLiveDialog(pip.on ? 'camera' : 'live'); return; }
    if (live.dlgOpen && live.wantGo && msg.host && msg.serial && msg.has_code) {
      const after = live.after;
      live.wantGo = false; closeLiveDialog();
      if (after === 'live') liveSet(true);
      else if (after === 'camera') { if (pip.on) camStart(); else pipShow(true); }
    }
  }
  /* ------------------------------------------------------------------ problem report */
  const rep = { open: false, plugin: null, asked: 0 };
  const clock = (t) => { const d = new Date(t); return [d.getHours(), d.getMinutes(), d.getSeconds()].map((v) => String(v).padStart(2, '0')).join(':'); };
  const jsonLine = (v) => { try { return JSON.stringify(v, (k, x) => (typeof x === 'number' ? Math.round(x * 1000) / 1000 : x)); } catch (e) { return String(v); } };
  function reportText() {
    const L = [];
    L.push($('verText').textContent + ' \u00b7 ' + new Date().toString());
    L.push('web view: ' + navigator.userAgent);
    L.push('');
    L.push('== This tab');
    L.push('debug recording: ' + (dbg.lines.length ? (dbg.on ? 'on' : 'stopped') + ', ' + dbg.reps + ' reports, ' + dbg.clocks + ' clock samples, ' + dbg.errs + ' errors, ' + (dbg.size / 1e6).toFixed(1) + ' MB' + (dbg.capped ? ' (size limit)' : '') + (dbg.saved ? ', ' + dbg.saved : dbg.dirty ? ', not saved' : '') : 'off') + (prefs.dbgDir ? ' · folder set: ' + prefs.dbgDir : ''));
    L.push('playback stops (not by the transport): ' + (stops.length ? stops.slice(-8).map((x) => clock(x.at) + ' at ' + fmtTime(x.t) + ': ' + x.what).join('; ') : 'none since the tab was opened'));
    if (live.st) L.push('printer status: state ' + live.st.state + ', layer ' + live.st.layer + ' / ' + live.st.total + ', ' + live.st.percent + '%, ' + live.st.remaining_min + ' min left (as the printer says), stage ' + live.st.stage + ', print_error ' + (live.st.error > 0 ? (live.st.error_text || live.st.error) : 'none') +
                        ', HMS ' + ((live.st.hms || []).map((h) => h.code + ' (level ' + h.level + ')').join(', ') || 'none') +
                        (Object.keys(live.st.explain || {}).length ? ', explained: ' + Object.entries(live.st.explain).map((x) => x[0] + ' \u201c' + x[1] + '\u201d').join(', ') : '') + (live.st.fault ? ', fault: ' + live.st.fault : ''));
    if (live.st) L.push('printer\u2019s job: \u201c' + (live.st.job || '') + '\u201d, file \u201c' + (live.st.file || '') + '\u201d' + (live.st.origin ? ', a ' + live.st.origin + ' print' : '') +
                        (live.noMatch ? '; no slice found: ' + (live.noMatch.reason || '') + (live.retryAt > 0 ? ' (looking again, try ' + (live.retryN + 1) + ' of ' + LIVE_PICK_RETRIES + ')' : live.retryN ? ' (looked again ' + live.retryN + ' time(s))' : '') + (live.blank ? '; nothing is shown (no other print in its place)' : '') : ''));
    if (live.settings && Array.isArray(live.settings.printers)) L.push('printer: ' + printerName() + ' (' + printerId() + '), ' + live.settings.printers.length + ' saved; learned timing and the Cam view are kept for each');
    L.push('in view: ' + (away ? 'NO (away since ' + clock(Date.now() - (performance.now() - awayAt)) + ')' : 'yes') + '; Live ' + (live.on ? 'on (' + live.link + (live.detail ? ': ' + live.detail : '') + (live.crowd ? '; ' + live.crowd : '') + ')' : 'off') + '; camera ' + (pip.on ? 'on' + (pip.held ? ' (stopped: ' + 'another window in use' + ')' : '') + (camKind() ? ', ' + camKind() : '') : 'off'));
    if (pip.on || cs.records) L.push('camera stream: ' + (cs.ctl ? 'reading' : 'not reading') + ', ' + cs.records + ' pictures, ' + (cs.bytes / 1e6).toFixed(1) + ' MB' + (cs.failed ? '; failed: ' + cs.failed + ' (pictures over messages, a few)' : ''));
    if (pip.on || vid.fed || vid.errors) L.push('camera: ' + ($('pipMsg').textContent ? 'says \u201c' + $('pipMsg').textContent + '\u201d; ' : '') + (vid.fed || vid.errors || vid.unsupported ?
        'video ' + (vid.codec || '?') + ', WebCodecs ' + (typeof VideoDecoder !== 'undefined' ? 'yes' : 'NO') + ' (secure context ' + window.isSecureContext + '), ' + vid.fed + ' fed, ' + vid.drawn + ' drawn, ' + vid.dropped + ' dropped, ' +
        vid.errors + ' errors' + (vid.last ? ' (last: ' + vid.last + ')' : '') + ', ' + $('pipVid').width + 'x' + $('pipVid').height : 'pictures'));
    L.push('G-code from the plugin: ' + gx.server + ' over the local server, ' + gx.messages + ' over messages' + (gx.fell ? '; the local server could not be read ' + gx.fell + (gx.fell === 1 ? ' time' : ' times') + ', last: ' + gx.why : '') + (gx.other ? '; ' + gx.other + ' not shown: asked for a printer that was no longer followed' : ''));
    L.push('background learning: ' + (bgOn() ? 'on' : 'off') + (bgl.mode ? ', replays run ' + (bgl.mode === 'worker' ? 'in a worker' : 'on the page') : '') + '; asked ' + bgl.asked + ' times, last: ' + (bgl.busy ? 'replaying one now' : bgl.last || 'not asked yet') +
           (bgl.log.length ? bgl.log.map((x) => '\n  ' + x).join('') : ''));
    L.push('learned timing: ' + (prefs.learn === false ? 'off' : 'on') + (job ? '; this print is timed ' + (job.learned ? 'with the model ' + job.learned.key + ' (' + job.learned.prints + ' prints): ' + fmtLong(job.total) + ', the ' + (job.aligned ? 'slicer' : 'plan') + ' says ' + fmtLong(job.learned.baseTotal) : 'with the ' + (job.aligned ? 'slicer\u2019s' : 'planner\u2019s') + ' times: ' + fmtLong(job.total)) : ''));
    try {
      const st = timeStore();
      for (const k of Object.keys(st.models).sort()) {
        const e = st.models[k], m = C.tmTheta(st, k);
        L.push('  ' + k + ': ' + e.prints + ' prints, ' + e.rows + ' stretches, ' + (e.eps.start || 0) + ' starts, ' + (e.eps.change || 0) + ' changes, weight ' + e.n.toFixed(0) + (e.e0 != null ? ', over the recent prints: plan ' + (e.e0 * 100).toFixed(1) + '% off, model ' + (e.e1 * 100).toFixed(1) + '%' : '') +
               (m ? '; ' + C.TM_NAMES.map((nm, i) => nm + ' ' + (i === C.TM_L1_B ? (m.theta[i] >= 0 ? '+' : '') : m.theta[i] < 20 && !C.TM_FIXED.includes(i) ? '\u00d7' : '') + m.theta[i].toFixed(3)).join(', ') : '; not enough yet'));
      }
      const tm = live.trk && live.trk.tm; if (tm && (tm.rows.length || tm.eps.length)) L.push('  not yet folded in: ' + tm.rows.length + ' stretches, ' + tm.eps.length + ' start/change timings');
      const dg = tm && tm.diag;
      if (dg) {
        const sg = Object.keys(dg.stages).sort((x, y) => x - y).map((k) => 'stage ' + k + ' \u00d7' + dg.stages[k]).join(', ');
        L.push('  filament changes since the tab was opened: ' + dg.begun + ' begun (the printer said stage 4), ' + dg.unique + ' known exactly, ' + dg.guessed + ' picked from several, ' + dg.ambiguous + ' could not be told, ' + dg.noPlan + ' not in the plan here; ' +
               dg.timed + ' timed, ' + dg.short + ' too short, ' + dg.long + ' too long, ' + dg.lost + ' lost. Reports while printing: ' + (sg || 'none'));
      }
    } catch (e) { L.push('  (the model could not be read: ' + e.message + ')'); }
    if (live.on) L.push('live clock: ' + (live.st ? C.trackInfo(live.trk) : 'no status from the printer yet') + (live.st && live.st.line > 0 ? '; printer line ' + live.st.line : '') + (live.win ? '; window ' + live.win.lo.toFixed(1) + '..' + live.win.hi.toFixed(1) + ' s, clock ' + simT.toFixed(1) + ' s' : ''));
    if (live.on && live.st) {
      const st = live.st, k = live.trk.k, er = C.liveErrors(live.errs, 10), sg = (v) => (v > 0 ? '+' : '') + v.toFixed(1), h = live.mult;
      let mm = '';
      if (h.length) { let lo = Infinity, hi = -Infinity; for (const q of h) { lo = Math.min(lo, q.v); hi = Math.max(hi, q.v); } mm = '; multiplier over the last ' + Math.max(1, Math.round((live.at / 1000 - h[0].w) / 60)) + ' min: x' + lo.toFixed(3) + '..x' + hi.toFixed(3) + ' in ' + h.length + ' reports'; }
      L.push('replay speed: ' + (st.speed_pct > 0 ? 'mode x' + (st.speed_pct / 100).toFixed(2) + (st.speed_name ? ' (' + st.speed_name + ')' : '') : 'mode not reported') + ', learned x' + (learnedPace() * k).toFixed(3) + (job && job.learned || live.trk.seed !== 1 ? ' (learned timing x' + learnedPace().toFixed(3) + ', this print x' + k.toFixed(3) + ', started at x' + live.trk.seed.toFixed(3) + ')' : '') + ', ' +
             (st.state === 'running' && live.rate > 0 ? 'running at x' + replayMult().toFixed(3) : 'not running') + mm +
             (er ? '; distance from the printer at the last ' + er.n + ' layer/percent changes (s; - behind, + ahead): ' + live.errs.slice(-10).map((q) => sg(q.err)).join(', ') + '; rms ' + er.rms.toFixed(1) : '; no layer or percent change measured yet'));
    }
    L.push(job ? 'print on screen: ' + ($('fileName').textContent || '?') + ', ' + job.layers.length + ' layers, bed ' + (job.bed.x1 - job.bed.x0) + ' x ' + (job.bed.y1 - job.bed.y0) +
                 ', slice id ' + (R.cid || 'none (not a saved slice)') + (loadedStamp ? ', stamp ' + loadedStamp : '') : 'print on screen: nothing');
    if (held.size) L.push('prints kept for the other printers (shown again without reading them when picked): ' +
                          [...held].map(([id, h]) => id + ' ' + (h.meta.name || '?') + (h.stamp ? ' (stamp ' + h.stamp + ')' : '')).join(', '));
    L.push('anti-aliasing: ' + aaMode() + '; soften ' + softenMode() + '; screen multisampling ' + AA.samples + ' (requested ' + AA.attrAA + ', up to ' + AA.maxSamples + '); ' +
           (AA.webgl2 ? 'WebGL 2' : 'WebGL 1') + '; target ' + AA.w + 'x' + AA.h + ' at ' + AA.scale + 'x; refine ' + AA.refined + '/' + AA_REFINE + '; accumulation ' + (AA.acc ? (AA.accHalf ? 'half float' : '8 bit') : 'none'));
    L.push('layers shown: ' + (prefs.layerOnly ? 'only the layer being printed (All Layers off)' : 'all of them, the ones under the layer being printed at an opacity of ' + layersOpacity().toFixed(2)));
    L.push('printed layers with All Layers off (with the shadow): ' + ({ ghost: 'ghosted lines', colour: 'lines in colour', mesh: 'the model' }[pastLook()]) + (job && prefs.layerOnly && prefs.shadow ? (pastWanted() ? ', ' + R.pastShown + ' of ' + R.shell.count + ' shell segments shown' : ', not used here (' + (pastLook() === 'mesh' ? 'the model is chosen' : 'no shell lines in this print') + ')') : ''));
    L.push('supports with All Layers off (with the shadow): ' + (job && prefs.layerOnly && prefs.shadow ? (pastSupWanted() ? R.pastSupShown + ' of ' + R.sup.count + ' support segments shown, ' + (pastLook() === 'colour' ? 'in colour' : 'see-through') : 'none in this print') : 'not used here') +
           '; still to come, see-through in the shadow: ' + (job && prefs.shadow ? (aheadWanted() ? R.aheadShown + ' of ' + R.sup.count + ' support segments' : 'none in this print') : 'off (no shadow)'));
    L.push('large timer: ' + (prefs.timeShow === 'remaining' ? 'time left' : 'time passed') + '; saved view: ' + (savedView() ? 'yes (' + (startView() === 'custom' ? 'new prints open in it' : 'new prints open in the isometric view') + (savedView().cam ? ', with the camera\u2019s lens' : '') + ')' : 'none') + (pipShiftW.lengthSq() > 0 ? '; the print was moved over for the camera picture' : ''));
    L.push('model shadow: option ' + (prefs.shadow ? 'on' : 'off') + ', state ' + (R.modelState || 'not asked') + (R.shadowTotal ? ', ' + R.shadowTotal + ' triangles drawn' : ''));
    if (R.modelAsk) L.push('what the plugin was asked for: ' + jsonLine(R.modelAsk) + (R.modelAlts ? ' and ' + R.modelAlts + ' other size(s), the shell without its separate pieces' : ''));
    if (job && R.segMove) {
      try {
        const rng = (a, b) => a.toFixed(1) + '..' + b.toFixed(1);
        L.push('the print\'s lines by kind (mm; x, y, z ranges; the shell is ' + C.SHELL_FEATURES.join(', ') + '):');
        for (const r of C.featureStats(job, R.segMove)) L.push('  ' + r.name + ': ' + r.segs + ' lines, ' + Math.round(r.len) + ' mm, x ' + rng(r.min[0], r.max[0]) + ' y ' + rng(r.min[1], r.max[1]) + ' z ' + rng(r.min[2], r.max[2]));
        const pieces = C.shellClusters(job, R.segMove, C.frameSegments(job, R.segMove), 0.2);
        L.push('the outer walls in ' + pieces.length + ' separate piece(s), longest first:');
        pieces.slice(0, 12).forEach((c, i) => L.push('  ' + (i + 1) + ': ' + c.dims.map((d) => d.toFixed(1)).join(' x ') + ' mm, x ' + rng(c.min[0], c.max[0]) + ' y ' + rng(c.min[1], c.max[1]) + ', ' + Math.round(c.len) + ' mm of line'));
        if (pieces.length > 12) L.push('  ... and ' + (pieces.length - 12) + ' more');
      } catch (e) { L.push('(the lines could not be measured: ' + e.message + ')'); }
    }
    L.push('');
    L.push('== What this tab said (newest last; messages and script errors)');
    const recent = msgLog.slice(-40);
    if (!recent.length) L.push('(nothing yet)');
    for (const m of recent) L.push(clock(m.at) + (m.kind === 'info' ? '  ' : '  [' + m.kind + '] ') + m.text);
    L.push('');
    L.push('== The plugin');
    L.push(rep.plugin == null ? (host ? '(asking the plugin\u2026 press Refresh if this stays)' : '(this page is not running in the OrcaSlicer plugin)') : rep.plugin);
    return L.join('\n');
  }
  function renderReport() { if (rep.open) { const t = $('repText'); t.value = reportText(); } }
  function askReport() { rep.plugin = null; rep.asked = Date.now(); renderReport(); if (host) send({ cmd: 'report_get' }); }
  function onReport(msg) { rep.plugin = String(msg.text || '(the plugin sent nothing)'); renderReport(); }
  function openReport() {
    closeLiveDialog(); rep.open = true; $('repDlg').hidden = false; askReport();
    setTimeout(() => { if (rep.open && rep.plugin == null && host) { rep.plugin = '(the plugin did not answer: OrcaSlicer may be busy or the plugin may need reloading)'; renderReport(); } }, 4000);
    $('repText').focus();
  }
  function closeReport() { rep.open = false; $('repDlg').hidden = true; }
  $('repLink').onclick = (e) => { e.preventDefault(); $('optPanel').hidden = true; openReport(); };
  $('toast').addEventListener('click', () => { if ($('toast').classList.contains('err')) openReport(); });
  $('repClose').onclick = closeReport;
  $('repRefresh').onclick = askReport;
  $('repCopy').onclick = async () => {
    const ta = $('repText'), btn = $('repCopy'); let ok = false;
    try { await navigator.clipboard.writeText(ta.value); ok = true; } catch (e) {
      ta.focus(); ta.select();
      try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
    }
    if (!ok) { ta.focus(); ta.select(); }
    btn.textContent = ok ? 'Copied' : 'Press Cmd/Ctrl+C';
    setTimeout(() => { btn.textContent = 'Copy'; }, 2200);
  };
  $('repDlg').addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); closeReport(); } e.stopPropagation(); });

  /* ---- the printers: the picker next to Live, and what changes with the printer */
  function renderPrinters() {
    const s = live.settings || {}, list = Array.isArray(s.printers) ? s.printers : [], sel = $('prnSel');
    sel.textContent = '';
    for (const p of list) { const o = document.createElement('option'); o.value = p.id; o.textContent = p.name || p.id; sel.appendChild(o); }
    const add = document.createElement('option'); add.value = '__add'; add.textContent = 'Add a printer\u2026'; sel.appendChild(add);
    sel.value = list.some((p) => p.id === s.id) ? s.id : '__add';
    sel.hidden = !host || list.length < 1;
    sel.title = 'The printer Live and the camera follow' + (s.name ? ': ' + s.name : '');
    // the printer card: a button for each printer in place of its heading (two printers or more), the one followed outlined
    const btns = $('prnBtns'), many = !!host && list.length > 1;
    btns.textContent = '';
    if (many) for (const p of list) {
      const b = document.createElement('button'); b.type = 'button'; b.dataset.id = p.id; b.textContent = p.name || p.id;
      const on = p.id === s.id;
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.title = on ? 'Following ' + (p.name || p.id) : 'Follow ' + (p.name || p.id) + ': its print, Live and its camera';
      b.onclick = () => printerPick(p.id);
      btns.appendChild(b);
    }
    btns.hidden = !many; $('prnLabel').hidden = many;
  }
  function printerPick(id) {               // a printer's button on the card: follow it (as picking it next to Live does)
    const s = live.settings || {};
    if (!id || id === s.id) return;
    for (const b of $('prnBtns').children) { const on = b.dataset.id === id; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false'); }      // (outlined at once; the plugin's answer confirms it)
    $('prnSel').value = id;
    send({ cmd: 'live_select', id });
  }
  /* Each printer keeps its own print and its own view. Leaving a printer, its print (already read and planned) is kept here, with the moment
     shown, and its view (prefs.viewBy, kept relative to the print as "My view" is). Picking it again puts that print back as it was, without
     asking the plugin for it and reading it again; Live then only checks it is still what the printer prints (the plugin answers "the same"
     and sends nothing). A few printers' prints at most are kept (they take memory); one sent something new meanwhile is forgotten. */
  const held = new Map(), HELD_MAX = 2;
  /* a G-code the plugin sends for a printer other than the one now followed (asked for before another was picked): not shown. What was kept
     for that printer is let go, as it was sent something newer; it is asked for again when that printer is picked */
  function forOther(pid) {
    if (!pid || pid === printerId()) return false;
    held.delete(pid); gx.other++;
    return true;
  }
  let viewAfter = null, switchGen = 0;                   // the view of the printer just picked, for the first print shown on it; which switch is the latest
  const r6 = (x) => Math.round(x * 1e6) / 1e6;
  /* The view on screen (null: nothing to keep): relative to the print, for a print of another size, and exactly (x): where the camera stood and
     looked in the printer's frame, without the room made for the camera picture, with that room (shift), and the bed it was on. A printer
     picked again is seen exactly as it was left: the bed of an A1 slides with the print, and Live moves the print on while the printer is
     not shown, so a view kept relative to the print would come back somewhere else. */
  const bedKey = () => (job ? [job.bed.x0, job.bed.x1, job.bed.y0, job.bed.y1].map((n) => Math.round(n * 100) / 100).join(',') : '');
  function viewNow() {
    if (!job) return null;
    const f = frameOf(), t = controls.target.clone().sub(pipShiftW), v = camera.position.clone().sub(controls.target), dist = v.length();
    if (!(dist > 1e-6)) return null;
    return { v: viewCur || null, cam: !!camV.on, own: !!camV.own, dir: v.divideScalar(dist).toArray().map(r6), k: r6(dist / f.d),
             off: [r6((t.x - f.cx) / f.size), r6((t.y - f.cy) / f.size), r6((t.z - f.cz) / f.size)],
             x: { pos: camera.position.clone().sub(pipShiftW).toArray().map(r6), target: t.toArray().map(r6), shift: pipShiftW.toArray().map(r6), pip: pipUp(), bed: bedKey() } };
  }
  const exactOf = (v) => (v && v.x && typeof v.x === 'object' && finite3(v.x.pos) && finite3(v.x.target) && finite3(v.x.shift) && v.x.bed === bedKey()
                          && Math.hypot(v.x.pos[0] - v.x.target[0], v.x.pos[1] - v.x.target[1], v.x.pos[2] - v.x.target[2]) > 1e-6 ? v.x : null);
  function placeExact(x) {                               // the camera where a kept view had it, with the room it made for the camera picture
    pipShiftW.set(0, 0, 0);
    controls.target.fromArray(x.target); camera.position.fromArray(x.pos);
    const up = pipUp();
    if (up && x.pip) { pipShiftW.fromArray(x.shift); controls.target.add(pipShiftW); camera.position.add(pipShiftW); }      // (the picture was up then and is now: exactly as it was)
    camera.updateProjectionMatrix(); controls.sync(); controls.update(); dirty = true;
    if (up && !x.pip) pipAvoid();                        // (the picture is up now and was not then: room is made for it, as when it is turned on)
  }
  function viewApply(v) {                                // put a view kept with viewNow (a named view as that view, else where it was)
    if (!job || !v || typeof v !== 'object') return;
    const x = exactOf(v);
    if (v.v && v.v !== 'cam' && !x) { frame(v.v); return; }
    if (v.cam && camViewOk()) { camViewEnter(); if (v.v === 'cam') return; camV.own = !!v.own; }
    else camViewLeave();
    if (x) { viewMark(v.v || null); placeExact(x); return; }      // (on the same bed: exactly as it was, with its lens; its view button still lit)
    if (!(finite3(v.dir) && finite3(v.off) && v.k > 0.01 && v.k < 100 && Math.hypot(v.dir[0], v.dir[1], v.dir[2]) > 1e-6)) { if (!camV.on) frame(startView()); return; }
    const f = frameOf(), target = new THREE.Vector3(f.cx + v.off[0] * f.size, f.cy + v.off[1] * f.size, f.cz + v.off[2] * f.size);
    viewMark(null);
    place(target, new THREE.Vector3(v.dir[0], v.dir[1], v.dir[2]).normalize().multiplyScalar(v.k * f.d));
  }
  function heldKeep(id, mon) {                           // the print on screen is this printer's: keep it for when it is picked again
    if (!job || !id) return;
    const meta = Object.assign({}, currentMeta); delete meta.keepTime; delete meta.keepFrac; delete meta.keepView;
    held.delete(id); held.set(id, { job, text: gcodeText, meta, stamp: loadedStamp, t: simT, mon });
    while (held.size > HELD_MAX) held.delete(held.keys().next().value);      // (the one left longest ago goes)
  }
  function heldPrune() {                                 // printers that were removed
    const ids = new Set(((live.settings && live.settings.printers) || []).map((p) => p.id));
    for (const id of [...held.keys()]) if (!ids.has(id)) held.delete(id);
  }
  /* another printer: what was learned on the old one goes to the old one; Live and the camera follow the new one; the print is timed with what the
     new one has taught, and the Cam view is where its camera is */
  async function onPrinterChanged(old) {
    const wasLive = live.on, wasCam = pip.on, id = printerId(), gen = ++switchGen, mon = trackerKeep();
    live.pfx = old; learnFlush('printer changed');
    live.pfx = id;
    if (wasLive) { live.on = false; $('liveBtn').classList.remove('on'); live.link = 'off'; }      // (the plugin has stopped the old printer's feeds)
    if (wasCam) send({ cmd: 'camera_stop' });
    const left = viewNow();
    if (left) { prefs.viewBy = Object.assign({}, prefs.viewBy && typeof prefs.viewBy === 'object' ? prefs.viewBy : {}, { [old]: left }); savePrefs(); }
    const back = held.get(id), mine = prefs.viewBy && prefs.viewBy[id];
    heldKeep(old, mon); held.delete(id);
    live.pickKey = '';
    if (back) {                                          // its print is still here: back on screen as it was left, nothing read again
      if (incoming) { if (incoming.ctl) incoming.ctl.abort(); incoming = null; }      // (a G-code still coming was for the printer left)
      setPlaying(false, 'another printer was picked');
      viewAfter = mine ? { id, v: mine } : null;
      const ok = await showJob(back.job, back.text, Object.assign({}, back.meta, { keepTime: back.t, keepView: true }));
      if (gen !== switchGen) return;                     // (another printer was picked meanwhile)
      if (ok && job === back.job) loadedStamp = back.stamp;
      /* it may have been sent another print since (from OrcaSlicer while the tab was away, say): the plugin sends that one, and nothing when
         the print kept is still the last it was sent */
      send({ cmd: 'load_current', have: back.stamp || '', for: id });
    } else {
      send({ cmd: 'load_current', for: id });          // what the new printer was last sent (Live then checks it against what it prints)
      viewAfter = mine ? { id, v: mine } : null;         // its view, for its print when it comes; the print on screen meanwhile is shown in it too
      if (mine) viewApply(mine);
    }
    retimeJob(); renderLearn(); syncCamUI();
    if (camV.on && !mine) { if (camViewOk()) camViewReset(); else frame(startView()); }      // (where the new printer's camera is)
    const s = live.settings;
    if (wasLive && s.host && s.serial && s.has_code) { liveSet(true); if (back) trackerBack(back.mon); }
    if (wasCam && s.host && s.has_code) camStart();
    renderLiveBadge();
    toast('Following ' + printerName());
  }
  $('prnSel').onchange = () => {
    const v = $('prnSel').value;
    if (v === '__add') { renderPrinters(); openLiveDialog('none', true); return; }
    send({ cmd: 'live_select', id: v });
  };
  function openLiveDialog(after, adding) {
    const all = live.settings || {}, s = adding ? {} : all;
    live.adding = !!adding;
    live.after = typeof after === 'string' ? after : 'live';          // what to do once the settings are saved
    $('lGo').textContent = { live: 'Save and go live', camera: 'Save and show the camera', none: 'Save' }[live.after] || 'Save';
    $('lHost').value = s.host || ''; $('lSerial').value = s.serial || ''; $('lCode').value = ''; $('lName').value = s.name || '';
    $('liveTitle').textContent = adding ? 'Add a printer' : (all.printers && all.printers.length > 1 ? 'Printer: ' + (s.name || '') : 'Follow the print on your printer');
    $('lRemove').hidden = adding || !s.id || !(all.printers && all.printers.length > 0); $('lRemove').textContent = 'Remove'; live.removeSure = false;
    $('lAdd').hidden = !!adding || !s.id;
    $('lCode').placeholder = s.has_code ? 'saved: leave empty to keep it' : '8 characters, on the printer\u2019s screen';
    $('lErr').textContent = ''; live.wantGo = false; live.dlgOpen = true; $('liveDlg').hidden = false;
    setTimeout(() => $(s.host ? 'lCode' : 'lHost').focus(), 30);
  }
  function closeLiveDialog() { live.dlgOpen = false; live.wantGo = false; $('liveDlg').hidden = true; }
  $('lClose').onclick = $('lCancel').onclick = closeLiveDialog;
  $('liveDlg').addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); closeLiveDialog(); }
    else if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); $('lGo').click(); }
    e.stopPropagation();
  });
  $('lGo').onclick = () => {
    $('lErr').textContent = ''; live.wantGo = true;
    send({ cmd: 'live_settings_save', id: live.adding ? 'new' : (live.settings && live.settings.id) || '', name: $('lName').value.trim(),
           host: $('lHost').value.trim(), serial: $('lSerial').value.trim(), code: $('lCode').value.trim() });
  };
  $('lAdd').onclick = () => openLiveDialog(live.after === 'none' ? 'none' : live.after, true);
  $('lRemove').onclick = () => {
    if (!live.removeSure) { live.removeSure = true; $('lRemove').textContent = 'Click again to remove'; return; }
    live.removeSure = false; send({ cmd: 'live_remove', id: live.settings && live.settings.id }); closeLiveDialog();
  };
  $('liveBtn').onclick = () => {
    if (live.on) { liveSet(false); return; }
    const s = live.settings;
    if (!s || !s.host || !s.serial || !s.has_code) openLiveDialog(); else liveSet(true);
  };
  $('liveCfg').onclick = () => openLiveDialog('none');
  $('liveBtn').hidden = !host; $('liveCfg').hidden = !host;      // Live needs the plugin: not in the standalone page

  /* ------------------------------------------------------------------ camera picture-in-picture */
  /* The plugin reads the printer's camera and sends pictures ({cmd:'camera_frame', data: base64 JPEG}); the newest one is shown
     in a box over the 3D view that can be dragged and resized (its place is remembered). No pictures are asked for while
     the tab is hidden. */
  const pip = { on: false, ratio: 16 / 9, got: false, paused: false, lastAt: 0, timer: 0, kinds: {}, held: null, rested: false, blurAt: 0 };
  const pipEl = $('pip');
  const clearSelection = () => { const sel = window.getSelection && window.getSelection(); if (sel && sel.rangeCount) sel.removeAllRanges(); };
  $('stage').addEventListener('pointerdown', (e) => {
    if (!(e.target && e.target.closest && e.target.closest('#hud, #prn, #pip, input, textarea, select'))) clearSelection();
  }, true);
  document.addEventListener('selectstart', (e) => { if (document.documentElement.classList.contains('dragging')) e.preventDefault(); });
  function pipSave() { prefs.pip = { x: pipEl.offsetLeft, y: pipEl.offsetTop, w: pipEl.offsetWidth }; savePrefs(); pipAvoid(); }
  function pipPlace() {
    const stage = $('stage'), sw = stage.clientWidth || 800, sh = stage.clientHeight || 500, saved = prefs.pip || {};
    const w = Math.max(180, Math.min(saved.w || 320, sw * 0.9));
    pipEl.style.width = w + 'px';
    const h = pipEl.offsetHeight || (w / pip.ratio + 24);
    const x = Math.max(0, Math.min(saved.x != null ? saved.x : sw - w - 14, sw - w));
    const y = Math.max(0, Math.min(saved.y != null ? saved.y : sh - h - 14, sh - h));
    pipEl.style.left = x + 'px'; pipEl.style.top = y + 'px';
  }
  const pipMessage = (text) => { $('pipMsg').textContent = text || ''; };
  function pipTimerStart() {
    clearInterval(pip.timer);
    pip.timer = setInterval(() => {
      if (pip.on && pip.got && !pip.paused && !pip.held && performance.now() - pip.lastAt > 8000) pipMessage('No picture from the camera for a while\u2026');
      camCheck();
    }, 1000);
  }
  /* Video cameras (X1, H2, P2, X2 series) and the printer's network. Matt, 28 Dec: twice in two days his X2D's network locked up, for
     OrcaSlicer, Home Assistant and the plugin alike, while this window streamed its camera all print long (since build 115 a window in sight
     but not in use keeps going). Such a camera now streams only while this window is the one in use: a few seconds after the focus goes
     elsewhere it stops, and it comes back with the focus. While the window is in use it runs as long as the box is open (build 118 also
     stopped it after 5 minutes unless the box was used; Matt did not want that: "I don't want the camera to shut off unless I switch
     windows"). The printer card and Live are not limited (one small connection). Cameras that send pictures (A1, P1) are not limited either. */
  const CAM_FOCUS_MS = 4000;
  const camFocused = () => document.hasFocus() && !document.hidden;
  const camKind = () => pip.kinds[printerId()] || '';          // (known once the printer's camera has been online: kept per printer)
  const camLimited = () => camKind() === 'rtsp';
  function camStart() {                                        // every start of the camera: a hold ends
    pip.held = null; pip.rested = false; pip.blurAt = 0;
    send({ cmd: 'camera_start' });
  }
  function camHold(why) {                                      // (why: 'focus', the only one)
    pip.held = why; pip.blurAt = 0;
    camStreamStop(); cs.url = ''; pip.got = false;
    if (vid.dec) vidStop();
    send({ cmd: 'camera_stop' });                              // the plugin closes its connection to the camera
    pipNotice('The camera is paused while you use another window, to spare the printer\u2019s network. It comes back when you click in this window.', 'Watch now');
  }
  function camResume() {
    pip.got = false; pip.lastAt = performance.now();
    pipMessage('Connecting to the camera\u2026');
    camStart();
  }
  function camCheck() {                                        // each second while the box is open, and when the focus comes back
    if (!pip.on || away || pip.rested) return;
    const now = performance.now();
    if (pip.held) { if (pip.held === 'focus' && camFocused()) camResume(); return; }
    if (!camLimited()) return;
    if (camFocused()) pip.blurAt = 0;
    else if (!pip.blurAt) pip.blurAt = now;
    else if (now - pip.blurAt >= CAM_FOCUS_MS - 100) camHold('focus');      // (checked once a second: a tick early rather than one late)
  }
  window.addEventListener('focus', () => camCheck());
  window.addEventListener('blur', () => { if (pip.on && !pip.held && !pip.blurAt) pip.blurAt = performance.now(); });      // (from when the focus went)
  function pipShow(on) {
    if (on === pip.on) return;
    if (on && !host) return;
    if (on) {
      const s = live.settings;
      if (!s || !s.host || !s.has_code) { openLiveDialog('camera'); return; }      // needs the printer's address and access code
      pip.on = true; pip.got = false; pip.paused = false; pip.lastAt = performance.now();
      pipEl.hidden = false; $('pipImg').removeAttribute('src'); pipMessage('Connecting to the camera\u2026'); pipPlace(); pipAvoid();
      $('camBtn').classList.add('on');
      camStart();
      pipTimerStart();
    } else {
      pip.on = false; pipEl.hidden = true; $('camBtn').classList.remove('on'); pipRelease(); vidStop(); $('pipVid').hidden = true; camStreamStop(); cs.url = '';
      clearInterval(pip.timer); send({ cmd: 'camera_stop' });
    }
  }
  function onCameraFrame(msg) {
    if (!pip.on || away) return;                              // out of view the plugin has shut the camera down; a picture still on its way is dropped
    if (vid.dec) vidStop();
    $('pipVid').hidden = true;
    $('pipImg').src = 'data:image/jpeg;base64,' + msg.data;
    pip.got = true; pip.lastAt = performance.now(); pipMessage('');
  }
  $('pipImg').addEventListener('load', () => {
    const img = $('pipImg');
    if (img.naturalWidth && img.naturalHeight) {
      const r = img.naturalWidth / img.naturalHeight;
      if (Math.abs(r - pip.ratio) > 0.01) { const was = pipCut(); pip.ratio = r; $('pipView').style.aspectRatio = String(r); pipPlace(); pipAvoid(was); }      // (another camera's shape: the print moves only if more of it is under the picture)
    }
  });
  /* Cameras of the X1, H2, P2 and X2 series send H.264 video ({cmd: 'camera_video', codec, frames: [{k: key picture, t: seconds, d: base64
     Annex B}]}): the web view decodes it (WebCodecs) and the pictures are drawn as they come. Decoding starts at a key picture; when the
     decoder falls behind or fails, what is queued is dropped and it starts again at the next key picture. */
  const vid = { dec: null, codec: '', wantKey: true, drawn: 0, fed: 0, dropped: 0, errors: 0, unsupported: false, last: '' };
  function vidStop() { const d = vid.dec; vid.dec = null; vid.wantKey = true; if (d) { try { d.close(); } catch (e) { /* closed already */ } } }
  function vidDecoder(codec) {
    if (vid.dec && vid.codec === codec && vid.dec.state === 'configured') return vid.dec;
    vidStop();
    const cv = $('pipVid'), ctx = cv.getContext('2d');
    const dec = new VideoDecoder({
      output: (frame) => {
        try {
          if (dec !== vid.dec || !pip.on) return;
          const w = frame.displayWidth, h = frame.displayHeight;
          if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
          ctx.drawImage(frame, 0, 0, w, h);
          vid.drawn++;
          if (w && h && Math.abs(w / h - pip.ratio) > 0.01) { const was = pipCut(); pip.ratio = w / h; $('pipView').style.aspectRatio = String(pip.ratio); pipPlace(); pipAvoid(was); }
          if (!pip.got || cv.hidden) { cv.hidden = false; $('pipImg').removeAttribute('src'); }
          pip.got = true; pip.lastAt = performance.now(); pipMessage('');
        } finally { frame.close(); }
      },
      error: (e) => { vid.errors++; vid.last = String(e && e.message || e); if (dec === vid.dec) { vid.dec = null; vid.wantKey = true; } },
    });
    dec.configure({ codec: codec, optimizeForLatency: true });
    vid.dec = dec; vid.codec = codec; vid.wantKey = true;
    return dec;
  }
  function onCameraVideo(msg) {
    if (!pip.on || away || !Array.isArray(msg.frames)) return;
    if (typeof VideoDecoder === 'undefined') {
      if (!vid.unsupported) { vid.unsupported = true; pipMessage('This printer\u2019s camera sends video, and this view cannot decode video (no WebCodecs in this web view).'); }
      return;
    }
    let dec;
    try { dec = vidDecoder(String(msg.codec || 'avc1.42E01E')); } catch (e) { vid.errors++; vid.last = String(e && e.message || e); pipMessage('The camera\u2019s video cannot be decoded here (' + vid.last + ').'); return; }
    for (const f of msg.frames) {
      let bytes;
      try { const bin = atob(f.d); bytes = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i); } catch (e) { continue; }
      if (f.only) vid.wantKey = true;                     // (a key picture on its own, from the sparse fallback: each one starts afresh)
      if (!vidFeed(dec, !!f.k, +f.t || 0, bytes)) return;
    }
    if (!pip.got) pipMessage('Connected, decoding the camera\u2019s video\u2026');
  }
  function vidFeed(dec, key, t, bytes) {
    if (dec.decodeQueueSize > 20) { vid.wantKey = true; vid.dropped++; }          // too far behind: start again at the next key picture
    if (vid.wantKey && !key) { vid.dropped++; return true; }
    try {
      dec.decode(new EncodedVideoChunk({ type: key ? 'key' : 'delta', timestamp: Math.round(t * 1e6), data: bytes }));
      vid.wantKey = false; vid.fed++; return true;
    } catch (e) { vid.errors++; vid.last = String(e && e.message || e); vidStop(); return false; }
  }
  /* The camera's pictures come over a stream from the plugin (a server on this computer), not as messages: a message is a script OrcaSlicer runs,
     and a camera's worth of them filled its memory. Records: kind (J: a JPEG picture, V: an H.264 picture), data size (4 bytes), header size
     (2 bytes), a JSON header, the data. When the stream cannot be read the plugin is told, and sends a few pictures the old way. */
  const cs = { url: '', ctl: null, bytes: 0, records: 0, failed: '', lastUrl: '' };
  function camStreamStop() { const c = cs.ctl; cs.ctl = null; if (c) { try { c.abort(); } catch (e) { /* done already */ } } }
  async function camStreamRead(url) {
    camStreamStop();
    const ctl = new AbortController(); cs.ctl = ctl; cs.url = url;
    let buf = new Uint8Array(0);
    try {
      const r = await fetch(url, { signal: ctl.signal, cache: 'no-store' });
      if (!r.ok || !r.body) throw new Error('HTTP ' + r.status);
      const rd = r.body.getReader();
      while (true) {
        const { value, done } = await rd.read();
        if (done || ctl !== cs.ctl) break;
        cs.bytes += value.length;
        if (buf.length) { const b = new Uint8Array(buf.length + value.length); b.set(buf); b.set(value, buf.length); buf = b; } else buf = value;
        let at = 0;
        while (buf.length - at >= 7) {
          const dv = new DataView(buf.buffer, buf.byteOffset + at), size = dv.getUint32(1), hsize = dv.getUint16(5);
          if (buf.length - at < 7 + hsize + size) break;
          const kind = String.fromCharCode(buf[at]);
          let head = {};
          try { head = JSON.parse(new TextDecoder().decode(buf.subarray(at + 7, at + 7 + hsize))); } catch (e) { /* a header that is not JSON: none */ }
          const data = buf.slice(at + 7 + hsize, at + 7 + hsize + size);
          at += 7 + hsize + size; cs.records++;
          camRecord(kind, head, data);
        }
        if (at) buf = buf.slice(at);
      }
    } catch (e) {
      if (ctl !== cs.ctl || ctl.signal.aborted) return;            // stopped on purpose
      cs.failed = String(e && e.message || e);
      send({ cmd: 'camera_stream_failed', why: cs.failed });
      if (pip.on && !pip.got) pipMessage('The camera\u2019s picture stream could not be read here (' + cs.failed + '); a picture now and then instead.');
      return;
    }
    if (ctl === cs.ctl) { cs.ctl = null; if (pip.on && !away && cs.url === url) setTimeout(() => { if (pip.on && !away && !cs.ctl && cs.url === url) camStreamRead(url); }, 1000); }      // the stream ended: read it again
  }
  function camRecord(kind, head, data) {
    if (!pip.on || away) return;
    if (kind === 'V') {
      if (typeof VideoDecoder === 'undefined') { onCameraVideo({ codec: head.c, frames: [] }); return; }
      let dec;
      try { dec = vidDecoder(String(head.c || 'avc1.42E01E')); } catch (e) { vid.errors++; vid.last = String(e && e.message || e); return; }
      vidFeed(dec, !!head.k, +head.t || 0, data);
      if (!pip.got) pipMessage('Connected, decoding the camera\u2019s video\u2026');
    } else if (kind === 'J') {
      if (vid.dec) vidStop();
      $('pipVid').hidden = true;
      const img = $('pipImg'), old = img.dataset.blob;
      const u = URL.createObjectURL(new Blob([data], { type: 'image/jpeg' }));
      img.dataset.blob = u; img.src = u;
      if (old) setTimeout(() => URL.revokeObjectURL(old), 2000);
      pip.got = true; pip.lastAt = performance.now(); pipMessage('');
    }
  }
  function onCameraStream(msg) {
    if (!msg.url) { cs.failed = msg.why || 'no stream'; return; }      // the plugin could not start it: it sends a few pictures the old way
    cs.failed = ''; cs.lastUrl = msg.url;
    if (pip.on && !away) camStreamRead(msg.url);
  }
  function onCameraStatus(msg) {
    if (!pip.on || msg.link === 'off') return;
    if (msg.link === 'resting') { pipRest(); return; }
    if (pip.held) return;                                         // (a message still on its way from the camera just stopped)
    if (msg.link === 'online') {
      pip.rested = false;
      if (msg.kind) pip.kinds[printerId()] = msg.kind;
      if (!pip.got) pipMessage('Connected, waiting for the first picture\u2026');
      return;
    }
    pip.got = false;
    pipMessage({ connecting: 'Connecting to the camera\u2026', offline: 'The camera is unreachable, trying again\u2026',
                 permission: 'Waiting for your answer to OrcaSlicer\u2019s permission prompt (choose Yes)' }[msg.link] || '');
  }
  /* the plugin stopped the camera: the printer is not printing (Live let go of it). The box stays, saying so; it comes back by itself
     when a print starts, or now with the button (it then runs a few minutes) */
  function pipRest() {
    camStreamStop(); cs.url = ''; pip.got = false; pip.rested = true; pip.held = null;
    if (vid.dec) vidStop();
    pipNotice('The printer is not printing: the camera is off, to leave the printer\u2019s connections free. It comes back when a print starts.', 'Look now');
  }
  function pipNotice(text, label) {                            // the camera is off on purpose: why, and a button to start it now
    const m = $('pipMsg'); m.textContent = '';
    const d = document.createElement('div');
    d.textContent = text;
    const b = document.createElement('button'); b.id = 'pipWake'; b.textContent = label;
    b.addEventListener('click', camResume);
    d.appendChild(document.createElement('br')); d.appendChild(b); m.appendChild(d);
  }
  function onCameraError(msg) {
    if (!pip.on) { toast(msg.message || 'Camera: something went wrong', true); return; }
    pip.got = false; pipMessage(msg.message || 'Something went wrong with the camera.');      // the box stays up so the reason can be read
  }
  (function pipDrag() {
    let mode = null, sx = 0, sy = 0, ox = 0, oy = 0, ow = 0;
    const down = (m) => (e) => {
      if (e.button || (m === 'move' && e.target.closest('button'))) return;
      mode = m; sx = e.clientX; sy = e.clientY; ox = pipEl.offsetLeft; oy = pipEl.offsetTop; ow = pipEl.offsetWidth;
      document.documentElement.classList.add('dragging'); clearSelection();       // a drag must not start selecting text
      e.currentTarget.setPointerCapture(e.pointerId); e.preventDefault();
    };
    const move = (e) => {
      if (!mode) return;
      const stage = $('stage'), sw = stage.clientWidth, sh = stage.clientHeight, dx = e.clientX - sx, dy = e.clientY - sy;
      if (mode === 'move') {
        pipEl.style.left = Math.max(0, Math.min(ox + dx, sw - pipEl.offsetWidth)) + 'px';
        pipEl.style.top = Math.max(0, Math.min(oy + dy, sh - pipEl.offsetHeight)) + 'px';
      } else {
        pipEl.style.width = Math.max(180, Math.min(ow + dx, sw - ox, (sh - oy - 24) * pip.ratio)) + 'px';
      }
    };
    const up = () => { document.documentElement.classList.remove('dragging'); if (mode) { mode = null; pipSave(); } };
    for (const [el, m] of [[pipEl.querySelector('.pbar') || $('pipView'), 'move'], [$('pipGrip'), 'size']]) {
      el.addEventListener('pointerdown', down(m)); el.addEventListener('pointermove', move);
      el.addEventListener('mousedown', (e) => { if (!e.target.closest || !e.target.closest('button')) e.preventDefault(); });   // some engines select on mousedown whatever pointerdown did
      el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up); el.addEventListener('lostpointercapture', up);
    }
  })();
  window.addEventListener('resize', () => { if (pip.on) pipPlace(); });
  window.addEventListener('blur', () => document.documentElement.classList.remove('dragging'));      // a drag that ended unseen must not leave selecting switched off
  $('camBtn').onclick = () => pipShow(!pip.on);
  $('pipClose').onclick = () => pipShow(false);
  if (window.PLAYBACK_BUILD) {                                    // a local build: its number, always in sight, so an update can be checked at a glance
    $('buildTag').textContent = 'Local build ' + window.PLAYBACK_BUILD; $('buildTag').hidden = false;
    $('buildTag').title = 'The number of this local build. If it is not the number of your latest build, OrcaSlicer is still running an older copy: update it and reload the plugin.';
  }
  $('camBtn').hidden = !host;                                    // the camera needs the plugin: not in the standalone page

  function loop(now) {
    rafId = 0;
    if (away) return;
    if (document.hidden) { onLeave('hidden'); return; }          // hidden, and nobody said so: stop drawing
    rafId = requestAnimationFrame(loop);
    if (lastLoop && now - lastLoop > 1500 && (document.hidden || (focusLeaves && !document.hasFocus())) && !(inputAt > lastLoop)) {       // (a page that was used in the meantime was in view: a slow frame, not a hidden tab)
      // no frames were drawn for a while and the view is not the focus: it was hidden without being told. If playback keeps going
      // while away, catch the clock up by the time spent away so the print has progressed when you come back.
      if (playing && prefs.pauseOnLeave === false && job) {
        simT = Math.min(job.total, simT + (now - lastLoop) / 1000 * prefs.speed);
        lastFrame = now; updateScene(true); updateHud();
      }
      onLeave('stalled'); onReturn('stalled');
    }
    lastLoop = now;
    if (codeOpen && job && (playing || live.on)) {
      const cur = job.line[curMove];
      if (cur !== codeLastCur) { codeLastCur = cur; codeFollowTo(false); renderCode(); }
    }
    stepCodeScroll();
    if (live.on && job) liveFrame(now);
    else if (playing && job) {
      const dt = Math.min(0.25, (now - lastFrame) / 1000); lastFrame = now;
      simT += dt * prefs.speed;
      if (simT >= job.total) { simT = job.total; setPlaying(false, 'reached the end of the print'); }
      updateScene(false);
      if (now - hudTimer > 90) { hudTimer = now; updateHud(); }
    }
    if (controls.update()) dirty = true;
    if (prefs.follow && job) dirty = true;
    if (dirty) { drawScene(false); dirty = false; }
    else aaIdle(now);
  }

  /* ------------------------------------------------------------------ loading */
  async function loadText(text, meta) {
    meta = meta || {};
    setPlaying(false, 'a print was loaded' + (meta.name ? ' (' + meta.name + ')' : ''));
    busy('Reading G-code…', 0); await nextFrame();
    let parsed;
    try {
      parsed = C.parseGcode(text, { flags: prefs.flags || {}, progress: (f) => { $('busyBar').style.width = Math.round(f * 85) + '%'; } });
      busy('Planning motion…', 0.88); await nextFrame();
      C.planJob(parsed, { align: prefs.timing === 'aligned' });
      C.applyLearned(parsed, learnedFor(parsed, live.on ? live.st : null));        // timed as the printer has been found to take, when it has been watched enough
    } catch (err) {
      busy(null); toast('Could not read this G-code: ' + err.message, true); console.error(err); return false;
    }
    if (parsed.moves < 2) { busy(null); toast('No moves found in this file.', true); return false; }
    if (forOther(meta.pid)) { busy(null); return false; }                 // another printer was picked while it was read
    return showJob(parsed, text, meta);
  }
  /* put a read print on screen: one just read (loadText), or one kept from before (a printer picked again, see onPrinterChanged) */
  async function showJob(parsed, text, meta) {
    // a new G-code replacing one on screen (a re-slice) keeps the view and the time, unless the
    // new print is somewhere else on the bed or shorter than the moment being shown
    const prev = job ? { t: simT, model: job.bed.model } : null;
    learnFlush('new G-code');
    job = parsed; gcodeText = text; lineStarts = null; codeLastCur = -1; currentMeta = meta; chgShown = null; $('chg').hidden = true;
    R.built = null;                                // the tables (R.segMove ...) are still the old print's until buildPaths has run: no model is asked for meanwhile
    resetShadow();
    R.cid = (meta && meta.cid) || '';              // the saved slice this G-code came from: its model is kept with it
    if (codeOpen) { codeScroll.scrollTop = 0; }
    if (live.blank && (!meta.stamp || meta.stamp === live.pickStamp)) liveBlank(null);      // (the print found, or a file opened by hand: not another one)
    busy('Building paths…', 0.95); await nextFrame();
    for (const k in featVisible) delete featVisible[k];
    buildBed(job.bed);
    buildPaths();
    $('empty').style.display = 'none';
    $('hud').hidden = false; $('viewbtns').hidden = false; $('legend').hidden = false; $('expBtn').disabled = false; syncShadow();
    $('fileName').textContent = meta.name || 'G-code';
    const so = job.layers[0] && job.layers[0].start ? 1 : 0;
    $('fileInfo').textContent = (job.layers.length - so) + ' layers · ' + (job.moves / 1000).toFixed(job.moves > 1e5 ? 0 : 1) + 'k moves' +
      (meta.when ? ' · ' + meta.when : '');
    $('layerIn').max = job.layers.length - so;
    describeTiming();
    if (R.segMove.length > 1200000 && prefs.lines !== 'thin')
      setTimeout(() => toast('Large print (' + Math.round(R.segMove.length / 1e5) / 10 + 'M lines). If playback stutters, use Options → Line style → Thin lines.'), 400);
    let keepView = !!meta.keepView;
    if (meta.keepFrac != null) simT = meta.keepFrac * job.total;
    else if (meta.keepTime != null) simT = Math.min(meta.keepTime, job.total);
    else if (prev) {
      simT = prev.t <= job.total ? prev.t : 0;
      const a = prev.model, b = job.bed.model;
      keepView = keepView || (a.minX <= b.maxX && b.minX <= a.maxX && a.minY <= b.maxY && b.minY <= a.maxY);
    } else simT = 0;
    const pv = viewAfter && viewAfter.id === printerId() ? viewAfter.v : null; viewAfter = null;      // the first print shown after a printer was picked: that printer's view
    if (pv) { /* (put once the scene is placed, below) */ }
    else if (camV.on && !camViewOk()) frame(startView());
    else if (camV.on && !camV.own) { if (camViewUntouched()) camViewPlace(); }               // (the camera's view stays while prints change, unless the plate is not the A1's)
    else if (!keepView) frame(startView());
    renderFlags();
    updateScene(true); updateHud();
    if (pv) viewApply(pv);
    if (dbg.on) dbgJob();
    if (live.on) liveRecompute();
    busy(null);
    return true;
  }
  /* ------------------------------------------------------------------ learned timing
     What Live sees the printer do (how long each stretch of print takes, how long it takes to start, to change filament) is learned between
     prints (core.js, "learned timing") and kept with the preferences. A job is timed with the model of its timing (slicer-synced or planner)
     and of the printer's speed mode, once it has seen enough; otherwise the plan's own times stand. */
  const LEVELS = { 1: 'Silent', 2: 'Standard', 3: 'Sport', 4: 'Ludicrous' };
  function timeStore() {
    const t = prefs.timeModel;
    if (!t || typeof t !== 'object' || !t.models || typeof t.models !== 'object') prefs.timeModel = C.tmStore();
    const m = prefs.timeModel.models;
    for (const k of Object.keys(m)) if (k.indexOf(':') < 0) { if (!m['p1:' + k]) m['p1:' + k] = m[k]; delete m[k]; }      // learned before there could be several printers: the first one's
    C.tmUpgradeStore(prefs.timeModel);                       // learned before the first layer had its own terms (build 89): kept, with those two added
    return prefs.timeModel;
  }
  /* the printer Live and the camera use (the plugin keeps the list; 'p1' when none is saved, or outside OrcaSlicer). Each learns its own timing:
     its models' keys start with its id */
  function printerId() {
    try { return live && live.settings && /^p\d{1,3}$/.test(String(live.settings.id || '')) ? live.settings.id : 'p1'; } catch (e) { return 'p1'; }      // (before the Live state exists)
  }
  function printerName() {
    try { return (live && live.settings && live.settings.name) || 'this printer'; } catch (e) { return 'this printer'; }
  }
  const ownKey = (k) => k.indexOf(printerId() + ':') === 0;
  function learnedFor(j, st) {
    if (prefs.learn === false || !j || !j.baseDur) return null;
    const base = printerId() + ':' + (j.aligned ? 'a' : 'p'), on = st && st.speed_pct > 0, lvl = on ? C.tmLevel(st) : 2;
    return C.tmModelFor(timeStore(), base, lvl, on ? C.tmFactor(st) : 1);
  }
  /* ---- the pace a print starts from (core.js, paceSeed): where this printer's earlier prints settled, against the times the print is timed with. Its key is
     the learned timing's (printer:timing|mode), or the slicer's or planner's own times at that mode ('|plan') */
  function paceKey(j, st) {
    if (!j || !j.baseDur || prefs.learn === false) return '';
    if (j.learned && j.learned.key) return j.learned.key;
    return printerId() + ':' + (j.aligned ? 'a' : 'p') + '|' + (st && st.speed_pct > 0 ? C.tmLevel(st) : 2) + '|plan';
  }
  /* a tracker that has not heard from the printer yet: it starts from there */
  function paceStart() {
    const trk = live.trk; if (!trk || trk.reports) return;
    const key = paceKey(job, live.st), seed = C.paceSeed(timeStore(), key);
    trk.paceKey = key; trk.paced = 0;
    if (seed) { trk.k = trk.slow = trk.seed = seed; }
  }
  /* what the print followed has shown of its pace goes to its key (at its end, when the tab leaves, every so often: core.js paceFold counts a print once) */
  function paceKeep() {
    const pfx = live.pfx || printerId();
    const trk = live.trk, pid = (trk && trk.pacePid) || printKey();      // (the print it was first kept for: at a print's end the next one may already be the printer's)
    if (!trk || !pid || prefs.learn === false || learnSkipped(pfx) || (live.misfit && live.misfit.stamp === loadedStamp)) return false;
    if (!C.paceFold(timeStore(), trk, Date.now(), pid)) return false;
    trk.pacePid = pid; return true;
  }
  /* the print is timed another way now (another speed mode, learned timing on or off): the pace measured so far belongs to the old way */
  function paceRekey() {
    const trk = live.trk, key = paceKey(job, live.st);
    if (!trk || !trk.reports || key === trk.paceKey) return;
    if (paceKeep()) savePrefs();
    trk.paceKey = key; trk.paced = 0;
  }
  /* time the job on screen again (another model, another speed mode, the option switched), staying at the same place in the print */
  function retimeJob() {
    if (!job || !job.baseDur) return;
    const m = learnedFor(job, live.on ? live.st : null);
    simT = C.keepPlace(job, simT, () => { if (!C.applyLearned(job, m)) C.applyLearned(job, null); });
    if (live.on) { C.liveRebase(live.trk); paceRekey(); }
    if (prefs.color === 'layertime') { computeColors(); if (R.main.userData.thin) R.main.geometry.attributes.color.needsUpdate = true; else R.main.geometry.setColors(R.col); }
    describeTiming(); updateScene(true); updateHud();
  }
  /* the printer reports another speed mode: the model for it (or the Standard one) times the print */
  function liveModeCheck() {
    if (!job || !job.baseDur || !live.st || live.st.state === 'unknown' || !(live.st.speed_pct > 0)) return;
    const m = learnedFor(job, live.st);
    if ((m ? m.key : '') !== (job.learned ? job.learned.key : '')) retimeJob();
  }
  /* what the tracker has collected goes into the model: when the print ends, when the tab leaves, in between for a long print */
  function learnFlush(why) {
    const paced = paceKeep(), tm = live.trk && live.trk.tm;
    if (!tm || (!tm.rows.length && !tm.eps.length)) { if (paced) savePrefs(true); return; }
    const pfx = live.pfx || printerId();                // (the printer these were seen on, even when another has just been picked)
    const rows = tm.rows.splice(0).concat(tm.eps.splice(0)).map((r) => (r && r.key && r.key.indexOf(':') < 0 ? Object.assign({}, r, { key: pfx + ':' + r.key }) : r));
    live.flushAt = performance.now();
    if (prefs.learn === false) return;
    if (learnSkipped(pfx)) { logMsg('Learned timing: ' + rows.length + ' stretches not learned (' + why + '): you chose not to learn from this print'); return; }
    if (live.misfit && live.misfit.stamp === loadedStamp) { logMsg('Learned timing: ' + rows.length + ' stretches not learned (' + why + '): the slice on screen does not fit what the printer reports'); return; }
    try { learnUndoKeep(pfx, printKey(), rows); C.tmFold(timeStore(), rows, Date.now(), why === 'print ended', printKey()); } catch (e) { logMsg('Learned timing: ' + e.message, 'script error'); return; }
    if (dbg.on) dbgWrite({ k: 'ev', t: dbgT(), what: 'learned', why: why, rows: rows.length });
    logMsg('Learned timing: ' + rows.length + ' stretches (' + why + ')');
    savePrefs(true); renderLearn();
  }
  /* which print this is: the printer's job (its task, or its name and layer count) and when it was first seen. Another job, or the printer seen idle in between,
     is another print; leaving the tab and coming back is not. The model counts a print once, however many times its stretches are folded in. */
  /* tell the plugin whether the tab learns from the print it follows live: its recording of those reports is then not learned from again */
  function liveLearningSay() {
    const on = !!(live.on && job && job.baseDur && live.st && live.matches && !live.blank && prefs.learn !== false && !(live.misfit && live.misfit.stamp === loadedStamp)
                  && !learnSkipped());
    if (on !== live.learnSaid) { live.learnSaid = on; send({ cmd: 'live_learning', on: on }); }
  }
  /* ---- not learning from one print: an object failed, the print was stopped and started again, anything that makes its times not the
     printer's usual. The button on the printer card (Don't learn from this print) takes back what was learned from it so far, drops what was
     still to be learned, learns nothing more from it, and has the plugin skip its recording in the background learning (nor keep it to check the
     timing against). Pressed again, the rest of the print is learned from; what was taken back stays out. Kept per printer (prefs.learnSkip:
     the print's key), so leaving the tab or reloading the plugin keeps it. */
  const printKey = () => (live.printId ? live.printId.base + '@' + live.printId.at : '');      // which print (as the model counts prints)
  const skipBy = () => (prefs.learnSkip && typeof prefs.learnSkip === 'object' ? prefs.learnSkip : {});
  function learnSkipped(pfx) { const k = printKey(); return !!k && skipBy()[pfx || printerId()] === k; }
  /* before a print's first stretches go into a model entry, that entry as it was: what the print taught can be taken back exactly (the model
     forgets older prints a little with each new one, so its stretches cannot just be subtracted). One print per printer: the one followed */
  function learnUndoKeep(pfx, pid, rows) {
    if (!pid) return;
    const store = timeStore(), u = store.undo && typeof store.undo === 'object' ? store.undo : (store.undo = {});
    if (!u[pfx] || u[pfx].pid !== pid || typeof u[pfx].models !== 'object') u[pfx] = { pid: pid, models: {} };
    for (const r of rows) if (r && r.key && !Object.prototype.hasOwnProperty.call(u[pfx].models, r.key))
      u[pfx].models[r.key] = store.models[r.key] ? JSON.parse(JSON.stringify(store.models[r.key])) : null;
  }
  function learnSkipSet(on) {
    const pfx = printerId(), pid = printKey();
    if (!pid) return;
    const by = Object.assign({}, skipBy());
    if (!on) {
      delete by[pfx]; prefs.learnSkip = by; savePrefs(true); renderLearnSkip(); liveLearningSay();
      toast('Learning from the rest of this print. What was taken back stays out.'); return;
    }
    by[pfx] = pid; prefs.learnSkip = by;
    const tm = live.trk && live.trk.tm, dropped = tm ? tm.rows.length + tm.eps.length : 0;
    if (tm) { tm.rows.length = 0; tm.eps.length = 0; }                        // (not yet learned: dropped)
    const store = timeStore(), u = store.undo && store.undo[pfx];
    let back = 0, stuck = 0;
    if (u && u.pid === pid) {
      for (const key of Object.keys(u.models)) {
        const cur = store.models[key];
        if (cur && cur.pid && cur.pid !== pid) { stuck++; continue; }        // (another print was learned into it since: not taken back, that print's learning would go too)
        if (u.models[key]) store.models[key] = u.models[key]; else delete store.models[key];
        back++;
      }
      delete store.undo[pfx];
    }
    const paceBack = C.paceUndo(store, pfx, pid);
    send({ cmd: 'learn_ignore', printer: pfx });
    logMsg('Learned timing: not learning from this print (' + printerName() + '); ' + back + ' model entr' + (back === 1 ? 'y' : 'ies') + ' put back as they were before it, '
           + dropped + ' stretches dropped' + (paceBack ? '; its pace taken back from where prints start' : '') + (stuck ? '; ' + stuck + ' entr' + (stuck === 1 ? 'y' : 'ies') + ' learned another print since, left as they are' : ''));
    savePrefs(true); retimeJob(); renderLearn(); renderLearnSkip(); liveLearningSay();
    toast('Not learning from this print' + (back ? ': what it taught so far is taken back.' : '.') + ' Its recording is not learned from either.');
  }
  function renderLearnSkip() {
    const b = $('learnSkip'); if (!b) return;
    const skipped = learnSkipped(), can = !!(live.on && job && job.baseDur && printKey() && prefs.learn !== false);
    b.disabled = !can && !skipped;
    b.classList.toggle('on', skipped); b.setAttribute('aria-pressed', skipped ? 'true' : 'false');
    b.textContent = skipped ? 'Not learning from this print' : 'Don\u2019t learn from this print';
    b.title = skipped ? 'This print is not learned from (live, nor from its recording in the background). Press to learn from the rest of it.'
      : can ? 'An object failed, or something else made this print\u2019s times unusual? Press so it teaches the learned timing nothing: what it taught so far is taken back.'
      : prefs.learn === false ? 'Learned timing is off (Options)' : 'Follow a print with Live to choose whether it is learned from';
  }
  $('learnSkip').onclick = () => learnSkipSet(!learnSkipped());
  /* ---- background learning: prints the plugin recorded while the tab was closed or followed another printer. One at a time, when the tab
     is open: the recording and its slice are read from the plugin's local server, replayed in a worker (the G-code is parsed there, not on
     the page), and the stretches go into that printer's learned timing */
  const bgl = { busy: false, timer: 0, log: [], mode: '', last: '', asked: 0 };
  const bgOn = () => prefs.learn !== false && prefs.learnBackground !== false;
  function bgKick(ms) {
    clearTimeout(bgl.timer); bgl.timer = 0;
    if (!host || !bgOn()) return;
    bgl.timer = setTimeout(bgAsk, ms == null ? 20000 : ms);
  }
  function bgAsk() {
    bgl.timer = 0;
    if (!bgOn()) return;
    if (bgl.busy || document.hidden || away) { bgKick(60000); return; }
    bgl.asked++; send({ cmd: 'rec_next' });
  }
  async function bgFetch(url) {
    const r = await fetch(url, { cache: 'no-store' });
    if (!r.ok) throw new Error('the plugin\u2019s local server said ' + r.status);
    return await r.text();
  }
  function bgRun(g, r, opts) {
    const here = () => new Promise((resolve, reject) => setTimeout(() => { try { bgl.mode = 'page'; resolve(C.learnFromRecording(g, r, opts)); } catch (e) { reject(e); } }, 0));
    let w = null, url = '';
    try {
      const src = ($('coreJs') || {}).textContent || '';
      if (!src || typeof Worker === 'undefined') return here();
      url = URL.createObjectURL(new Blob(['var window = self;\n' + src + '\n;self.onmessage = function (e) { try { self.postMessage({ ok: true, out: self.PlaybackCore.learnFromRecording(e.data.g, e.data.r, e.data.o) }); } catch (err) { self.postMessage({ ok: false, why: String(err && err.message || err) }); } };'], { type: 'text/javascript' }));
      w = new Worker(url);
    } catch (e) { if (url) URL.revokeObjectURL(url); return here(); }
    return new Promise((resolve, reject) => {
      const end = () => { clearTimeout(timer); try { w.terminate(); } catch (e) { /* gone */ } URL.revokeObjectURL(url); };
      const timer = setTimeout(() => { end(); reject(new Error('the replay took too long')); }, 600000);
      w.onmessage = (e) => { end(); bgl.mode = 'worker'; if (e.data && e.data.ok) resolve(e.data.out); else reject(new Error((e.data && e.data.why) || 'the replay failed')); };
      w.onerror = (e) => { end(); if (e && e.preventDefault) e.preventDefault(); here().then(resolve, reject); };      // (a web view that runs no worker from a blob: on the page, then)
      w.postMessage({ g: g, r: r, o: opts });
    });
  }
  async function onRecItem(msg) {
    if (bgl.busy) return;
    bgl.busy = true;
    const t0 = performance.now();
    let ok = false, why = '', rows = 0;
    try {
      const texts = await Promise.all([bgFetch(msg.gcode), bgFetch(msg.reports)]);
      const out = await bgRun(texts[0], texts[1], { align: prefs.timing === 'aligned', flags: prefs.flags || {}, fields: msg.fields, prefix: msg.printer || 'p1' });
      if (out.unfit > out.fit) why = 'the slice has ' + out.layers + ' layers, the printer reported another count';
      else if (!out.rows.length) why = out.skipped ? 'learned live in the tab' : 'nothing in it could be timed';
      else if (!bgOn()) why = 'switched off meanwhile';
      else {
        C.tmFold(timeStore(), out.rows, Date.now(), true, (msg.task || ((msg.job || '') + '|' + (msg.total || 0))) + '@' + Math.round((msg.start || 0) * 1000));
        rows = out.rows.length; ok = true;
        savePrefs(true); renderLearn(); retimeJob();
      }
    } catch (e) { why = String(e && e.message || e).slice(0, 160); }
    const line = (msg.pname || msg.printer) + ' \u201c' + (msg.job || msg.name || 'print') + '\u201d: ' + (ok ? rows + ' stretches learned' : 'not learned (' + why + ')') + ' in ' + ((performance.now() - t0) / 1000).toFixed(1) + ' s';
    bgl.log.push(line); bgl.log = bgl.log.slice(-8);
    logMsg('Background learning: ' + line);
    send({ cmd: 'rec_done', id: msg.id, ok: ok, why: why, rows: rows, gcode: msg.gcode, reports: msg.reports });
    bgl.busy = false;
    bgKick(3000);
  }
  function onRecNone(msg) {
    bgl.last = msg.why || (msg.open ? msg.open + ' print(s) being recorded' : 'nothing waiting');
    if (msg.why !== 'off') bgKick(600000);           // (a print that ends while the tab is open is learned from ten minutes later at most)
  }
  function livePrintCheck(st) {
    if (st.state === 'running' || st.state === 'paused' || st.state === 'prepare') {
      const base = st.task || ((st.job || '') + '|' + (st.total || 0));
      if (!live.printId || live.printId.base !== base || live.idleSeen) live.printId = { base: base, at: st.rec_at > 0 ? st.rec_at : Date.now() };   // (rec_at: when the plugin's recording of it started, so a background replay of it counts the same print)
      live.idleSeen = false;
    } else if (st.state === 'idle' || st.state === 'finished' || st.state === 'failed') live.idleSeen = true;
  }
  function liveLearnCheck(st) {
    const tm = live.trk.tm, was = live.lastState; live.lastState = st.state;
    if (!tm) return;
    if (was === 'running' && (st.state === 'finished' || st.state === 'idle' || st.state === 'failed')) learnFlush('print ended');
    else if (tm.rows.length + tm.eps.length >= 150 || (tm.rows.length + tm.eps.length > 0 && performance.now() - live.flushAt > 600000)) learnFlush('periodic');
  }
  function renderLearn() {
    const note = $('learnNote'); if (!note) return;
    const store = timeStore(), keys = Object.keys(store.models).filter((k) => ownKey(k) && store.models[k] && store.models[k].prints > 0).sort();
    $('learnReset').disabled = !keys.length;
    const many = live.settings && Array.isArray(live.settings.printers) && live.settings.printers.length > 1;
    if (!keys.length) { note.textContent = 'Nothing learned yet' + (many ? ' for ' + printerName() : '') + ': with Live on, each print teaches how long this printer really takes.'; return; }
    note.textContent = (many ? printerName() + ':\n' : '') + keys.map((k) => {
      const e = store.models[k], lvl = k.split('|')[1], used = e.n >= C.TM_MIN_N;
      return (LEVELS[lvl] || 'Speed ' + lvl) + (k.split(':')[1][0] === 'p' ? ' (planner)' : '') + ': ' + e.prints + ' print' + (e.prints === 1 ? '' : 's') + ', ' + e.rows + ' stretches, ' + (e.eps.start || 0) + ' starts, ' + (e.eps.change || 0) + ' filament changes' +
             (e.e0 != null && e.e1 != null ? '; over the recent prints the plan was ' + Math.round(e.e0 * 100) + '% off its stretches, the model ' + Math.round(e.e1 * 100) + '%' : '') + (used ? '' : ' (not enough of its own yet: the other speed modes\u2019 learning times it, with the lines at its speed)');
    }).join('\n');
  }
  function describeTiming() {
    const b = $('timingBadge'); b.hidden = false;
    if (job.learned) {
      b.className = 'badge ok'; b.textContent = 'Learned from your printer \u00b7 ' + fmtLong(job.total);
      const lv = (k) => LEVELS[String(k).split('|')[1]] || 'another speed mode';
      b.title = 'Timed with what Live has seen this printer do over ' + job.learned.prints + ' print' + (job.learned.prints === 1 ? '' : 's') + ' (each kind of line, layer changes, the start, filament changes). ' +
                (job.learned.from ? 'Not enough learned in ' + lv(job.learned.key) + ' yet: what ' + lv(job.learned.from) + ' taught, with the lines at ' + lv(job.learned.key) + ' speed (waits, changes and the start take as long). ' : '') +
                (job.aligned ? 'The slicer\u2019s estimate is ' : 'The motion planner alone says ') + fmtLong(job.learned.baseTotal) + '.';
      return;
    }
    if (job.aligned) {
      const adjusted = Math.abs(job.total - job.estimate) > 1;
      b.className = 'badge ok'; b.textContent = (adjusted ? 'Synced to slicer, adjusted for print options · ' : 'Synced to slicer · ') + fmtLong(job.total);
      b.title = 'Total time matches the slicer estimate (' + fmtLong(job.estimate) + '); the motion planner fills in the timing between its progress markers. Planner alone: ' + fmtLong(job.plannerTotal) + '.';
    } else {
      b.className = 'badge'; b.textContent = 'Planner estimate · ' + fmtLong(job.total);
      b.title = job.estimate ? 'Slicer estimate: ' + fmtLong(job.estimate) + '. Choose "match slicer estimate" to sync to it.'
                             : 'No slicer estimate in this file; times come from the built-in motion planner.';
    }
  }

  /* --- files: .gcode and .gcode.3mf (zip) */
  async function readZipGcodes(buf) {
    const dv = new DataView(buf), u8 = new Uint8Array(buf);
    let eocd = -1;
    for (let i = u8.length - 22; i >= Math.max(0, u8.length - 65557); i--) if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    if (eocd < 0) throw new Error('not a zip / 3MF file');
    const count = dv.getUint16(eocd + 10, true); let p = dv.getUint32(eocd + 16, true);
    const td = new TextDecoder(); const out = [];
    for (let i = 0; i < count; i++) {
      if (dv.getUint32(p, true) !== 0x02014b50) break;
      const method = dv.getUint16(p + 10, true), csize = dv.getUint32(p + 20, true);
      const nlen = dv.getUint16(p + 28, true), xlen = dv.getUint16(p + 30, true), clen = dv.getUint16(p + 32, true);
      const lho = dv.getUint32(p + 42, true);
      const name = td.decode(u8.subarray(p + 46, p + 46 + nlen));
      p += 46 + nlen + xlen + clen;
      if (!/\.gcode$/i.test(name)) continue;
      const lnl = dv.getUint16(lho + 26, true), lxl = dv.getUint16(lho + 28, true);
      const data = u8.subarray(lho + 30 + lnl + lxl, lho + 30 + lnl + lxl + csize);
      out.push({ name, method, data });
    }
    return out;
  }
  async function inflate(entry) {
    if (entry.method === 0) return new TextDecoder().decode(entry.data);
    if (entry.method !== 8) throw new Error('unsupported compression in 3MF');
    if (typeof DecompressionStream === 'undefined') throw new Error('this viewer cannot unzip 3MF files; export plain G-code instead');
    const stream = new Blob([entry.data]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
    return await new Response(stream).text();
  }
  let pendingPlates = null;
  async function openFile(file) {
    try {
      busy('Opening ' + file.name + '…', 0.02); await nextFrame();
      if (/\.3mf$/i.test(file.name)) {
        const entries = await readZipGcodes(await file.arrayBuffer());
        if (!entries.length) { busy(null); toast('This 3MF has no sliced G-code. Use a .gcode.3mf exported after slicing.', true); return; }
        pendingPlates = { file: file.name, entries };
        const sel = $('plateSel');
        sel.innerHTML = entries.map((e, i) => '<option value="' + i + '">' + (/plate_(\d+)/i.exec(e.name) ? 'Plate ' + /plate_(\d+)/i.exec(e.name)[1] : e.name) + '</option>').join('');
        sel.hidden = entries.length < 2;
        await loadPlate(0);
      } else {
        $('plateSel').hidden = true; pendingPlates = null;
        if (await loadText(await file.text(), { name: file.name, when: 'opened file' })) loadedStamp = null;
      }
    } catch (err) { busy(null); toast(err.message, true); }
  }
  async function loadPlate(i) {
    const e = pendingPlates.entries[i];
    busy('Unpacking ' + e.name + '…', 0.05); await nextFrame();
    await loadText(await inflate(e), { name: pendingPlates.file + (pendingPlates.entries.length > 1 ? ' · plate ' + (i + 1) : ''), when: 'opened file' });
  }
  $('plateSel').onchange = () => { if (pendingPlates) loadPlate(parseInt($('plateSel').value, 10)); };
  $('btnOpen').onclick = $('eOpen').onclick = () => $('file-in').click();
  $('file-in').onchange = () => { const f = $('file-in').files[0]; if (f) openFile(f); $('file-in').value = ''; };
  let dragDepth = 0;
  window.addEventListener('dragenter', (e) => { e.preventDefault(); dragDepth++; $('drop').style.display = 'grid'; });
  window.addEventListener('dragleave', (e) => { e.preventDefault(); if (--dragDepth <= 0) { dragDepth = 0; $('drop').style.display = 'none'; } });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    e.preventDefault(); dragDepth = 0; $('drop').style.display = 'none';
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (f) openFile(f);
  });

  /* --- from the plugin: the latest slice. It is read from the plugin's local server (an address with a key only this tab is told);
     every message is a script OrcaSlicer's web view keeps, so a large print sent as messages stayed in its memory. When the address
     cannot be read the plugin is asked to send it the old way, in chunks over messages. */
  let incoming = null;
  const gx = { server: 0, messages: 0, fell: 0, why: '', other: 0 };            // how the G-code came (problem report)
  const GCODE_STALL_MS = 20000;                                        // no data for this long: the read is given up, and it comes by messages
  async function gcodeRead(msg) {
    if (incoming && incoming.ctl) incoming.ctl.abort();
    const ctl = new AbortController();
    const inc = incoming = { id: msg.id, name: msg.name, size: msg.size, when: msg.when, stamp: msg.stamp, cid: msg.cid || '', pid: msg.pid || '', ctl: ctl };
    busy('Receiving ' + (msg.name || 'G-code') + '…', 0.02);
    let timer = 0, stalled = false, text = null, why = '';
    const arm = () => { clearTimeout(timer); timer = setTimeout(() => { stalled = true; ctl.abort(); }, GCODE_STALL_MS); };
    try {
      arm();
      const r = await fetch(msg.url, { signal: ctl.signal, cache: 'no-store' });
      if (!r.ok) throw new Error('the plugin’s local server said ' + r.status);
      const parts = []; let got = 0;
      const rd = r.body && r.body.getReader ? r.body.getReader() : null;
      if (rd) {
        for (;;) {
          const c = await rd.read(); if (c.done) break;
          parts.push(c.value); got += c.value.length; arm();
          if (incoming === inc && msg.size > 0) $('busyBar').style.width = Math.round(Math.min(1, got / msg.size) * 40) + '%';
        }
      } else { const all = new Uint8Array(await r.arrayBuffer()); parts.push(all); got = all.length; }
      if (msg.size >= 0 && got !== msg.size) throw new Error('only ' + got + ' of ' + msg.size + ' bytes arrived');
      text = await new Blob(parts).text();                            // (UTF-8; a broken byte becomes �, as the plugin's reading did)
    } catch (e) { why = stalled ? 'nothing arrived for ' + GCODE_STALL_MS / 1000 + ' s' : String(e && e.message || e).slice(0, 160); }
    clearTimeout(timer);
    if (incoming !== inc) return;                                      // a newer G-code is on its way
    inc.ctl = null;
    if (text == null) {
      gx.fell++; gx.why = why;
      logMsg('The G-code could not be read from the plugin’s local server (' + why + '); it comes over messages instead.', 'warn');
      inc.waiting = true;                                              // (incoming stays set: nothing else is asked for meanwhile)
      send({ cmd: 'gcode_fallback', id: msg.id, why: why });
      return;
    }
    incoming = null; gx.server++;
    $('plateSel').hidden = true; pendingPlates = null;
    loadText(text, { name: inc.name, when: inc.when, cid: inc.cid, pid: inc.pid, stamp: inc.stamp || '' }).then((ok) => { if (ok) loadedStamp = inc.stamp || null; });
  }
  function requestLatest(quiet) {
    if (!host) { toast('Latest slice is only available inside OrcaSlicer.', true); return; }
    busy('Fetching the latest slice…', 0.02);
    send({ cmd: 'load_latest', quiet: !!quiet, auto: !!quiet });          // by itself (quiet): the print that was sent; the button: the newest slice
  }
  /* What is shown is the print last sent to the printer (see onPrintSent), and it stays until another print is sent or the user
     loads something. Slicing, editing and opening other projects in OrcaSlicer change nothing here, and nothing is asked. Only an
     empty tab loads one by itself: the print that was sent, else the newest slice. */
  let loadedStamp = null, dismissedStamp = null;
  function considerLatest(latest) {
    if (!latest || !latest.stamp || away || document.hidden) return;      // nothing is fetched or read in the background
    if (job || incoming || $('busy').style.display === 'grid') return;
    if (latest.stamp === loadedStamp || latest.stamp === dismissedStamp) return;
    requestLatest(true);
  }
  $('btnLatest').onclick = $('eLatest').onclick = () => requestLatest(false);
  $('btnLatest').disabled = !host; $('eLatest').disabled = !host;

    function onHostMessage(msg) {
    if (!msg || typeof msg !== 'object') return;
    switch (msg.cmd) {
      case 'saved': onSaved(msg); break;
      case 'lib_begin': case 'lib_chunk': case 'lib_end': onLibMessage(msg); break;
      case 'status': {
        if (msg.prefs && typeof msg.prefs === 'object') { Object.assign(prefs, msg.prefs); syncOptionUI(); aaChanged(); }
        renderSetup(msg);
        considerLatest(msg.latest);
        bgKick();
        break;
      }
      case 'latest_info':
        renderSetup(msg);
        considerLatest(msg.latest);
        break;
      case 'print_sent': onPrintSent(msg); break;
      case 'slice_ready':
        // a slice changes nothing on screen (only an empty tab loads one)
        renderSetup(msg);
        considerLatest(msg.latest);
        break;
      case 'gcode_begin':
        if (forOther(msg.pid)) break;                                   // asked for the printer left: not shown on this one
        if (msg.url) { gcodeRead(msg); break; }                       // read from the local server
        if (incoming && incoming.ctl) incoming.ctl.abort();
        incoming = { id: msg.id, name: msg.name, size: msg.size, when: msg.when, stamp: msg.stamp, cid: msg.cid || '', pid: msg.pid || '', parts: new Array(msg.chunks), got: 0 };
        busy('Receiving ' + (msg.name || 'G-code') + '…', 0.02);
        break;
      case 'gcode_chunk':
        if (!incoming || msg.id !== incoming.id) break;
        incoming.parts[msg.i] = msg.data; incoming.got++;
        $('busyBar').style.width = Math.round(incoming.got / incoming.parts.length * 40) + '%';
        break;
      case 'gcode_end': {
        if (!incoming || msg.id !== incoming.id) break;
        const inc = incoming; incoming = null;
        if (inc.got !== inc.parts.length) { busy(null); toast('The G-code transfer was incomplete; try again.', true); break; }
        gx.messages++;
        $('plateSel').hidden = true; pendingPlates = null;
        loadText(inc.parts.join(''), { name: inc.name, when: inc.when, cid: inc.cid, pid: inc.pid, stamp: inc.stamp || '' }).then((ok) => { if (ok) loadedStamp = inc.stamp || null; });
        break;
      }
      case 'save_wait': {                                     // the plugin is waiting for the user's answer to OrcaSlicer's permission prompt for the chosen folder: the page waits too
        const p = pendingSaves.get(msg.id); if (p && p.arm) p.arm(SAVE_WAIT_MS);
        toast('Waiting for your answer to OrcaSlicer\u2019s permission prompt for ' + (msg.folder || 'the folder') + ' (choose Yes). If you choose No, the recording stays in the plugin\u2019s exports folder.');
        break;
      }
      case 'error':
        busy(null); if (!msg.quiet) toast(msg.message || 'Something went wrong', true);
        if (incoming && incoming.waiting) incoming = null;   // (the plugin could not send it over messages either: the tab may ask again)
        if (msg.stamp) dismissedStamp = msg.stamp;     // don't retry the same failing slice on every visit
        if (msg.setup) renderSetup(msg);
        break;
      case 'toast': toast(msg.message); break;
      case 'model_begin':
        if (msg.key !== R.modelKey) break;
        modelIn = { key: msg.key, parts: new Array(msg.chunks), got: 0, nv: msg.vertices, nt: msg.triangles };
        if (msg.approx) toast('Model shadow: ' + msg.approx);
        break;
      case 'model_chunk':
        if (!modelIn || msg.key !== modelIn.key) break;
        modelIn.parts[msg.i] = msg.data; modelIn.got++;
        break;
      case 'model_end': onModelEnd(msg); break;
      case 'model_result': if (msg.key === R.modelKey && !msg.ok) { modelIn = null; modelFailed(msg.reason || 'OrcaSlicer has no model to show.'); } break;
      case 'report': onReport(msg); break;
      case 'live_status': onLiveStatus(msg); break;
      case 'live_pick_result': onLivePick(msg); break;
      case 'camera_frame': onCameraFrame(msg); break;
      case 'camera_video': onCameraVideo(msg); break;
      case 'camera_stream': onCameraStream(msg); break;
      case 'camera_status': onCameraStatus(msg); break;
      case 'camera_error': onCameraError(msg); break;
      case 'live_settings': onLiveSettings(msg); break;
      case 'live_error': onLiveError(msg); break;
      case 'rec_item': onRecItem(msg); break;
      case 'rec_none': onRecNone(msg); break;
    }
  }
  function renderSetup(msg) {
    const steps = $('setupSteps');
    if (msg.capture_enabled === false && msg.hint) {
      steps.hidden = false;
      // numbered rows built by hand: a native <ol> picks up the host page's list styles in OrcaSlicer
      steps.innerHTML = '<div class="title">' + msg.hint.title + '</div>' +
        msg.hint.steps.map((t, i) => '<div class="step"><span class="num">' + (i + 1) + '</span><span class="txt">' + t + '</span></div>').join('');
    } else steps.hidden = true;
  }
  if (host) host.onMessage(onHostMessage);

  /* ------------------------------------------------------------------ boot */
  syncOptionUI();
  applyTheme();
  if (window.matchMedia) window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyTheme);
  resize();
  send({ cmd: 'hello' });
  send({ cmd: 'live_settings_get' });
  if (document.hidden) onLeave('hidden at start'); else startLoop();
  // test hook: standalone page can be driven from the console / a harness
  /* ------------------------------------------------------------------ export: video and images
     Frames are rendered one by one at the chosen size and time step (not recorded off the screen),
     so a video has exact timing whatever the computer's speed. MP4 and WebM go through WebCodecs and
     a muxer; GIF through gifenc. "Whole window" images draw the page itself into an SVG
     foreignObject, with the 3D view and the timeline pasted in as pictures. */
  const X = { open: false, tab: 'video', running: false, cancel: false };
  const xs = (id) => $(id);
  function parseClock(str) {
    const t = String(str || '').trim(); if (!t) return NaN;
    if (/^\d+(\.\d+)?$/.test(t)) return parseFloat(t);
    const p = t.split(':').map(Number); if (p.some((v) => !isFinite(v) || v < 0)) return NaN;
    return p.reduce((a, v) => a * 60 + v, 0);
  }
  const moveTime = (k) => (k < job.moves ? job.t0[k] : job.total);
  const layerOffset = () => (job.layers[0] && job.layers[0].start ? 1 : 0);
  function exportEvents() {
    const list = [{ t: 0, label: 'Start of print' }];
    for (const ev of job.events) list.push({ t: moveTime(ev.move), label: ev.label });
    list.push({ t: job.total, label: 'End of print' });
    return list;
  }
  function fillEventSelects() {
    const ev = exportEvents();
    const html = ev.map((e, i) => '<option value="' + i + '">' + fmtTime(e.t) + ' · ' + e.label.replace(/</g, '&lt;') + '</option>').join('');
    xs('xEv0').innerHTML = html; xs('xEv1').innerHTML = html;
    xs('xEv0').value = '0'; xs('xEv1').value = String(ev.length - 1);
    X.events = ev;
  }
  // the time range [t0, t1] the dialog describes, or null with a reason
  function exportRange() {
    const mode = xs('xRange').value, so = layerOffset();
    let t0 = 0, t1 = job.total;
    if (mode === 'layer') {
      const L = job.layers[job.layer[Math.min(curMove, job.moves - 1)]]; t0 = L.t0; t1 = L.t1;
    } else if (mode === 'layers') {
      const n = job.layers.length - so;
      let a = Math.round(+xs('xL0').value), b = Math.round(+xs('xL1').value);
      if (!(a >= 1 && a <= n) || !(b >= 1 && b <= n)) return { err: 'Layers go from 1 to ' + n + '.' };
      if (b < a) [a, b] = [b, a];
      t0 = job.layers[a - 1 + so].t0; t1 = job.layers[b - 1 + so].t1;
    } else if (mode === 'events') {
      const ev = X.events || exportEvents();
      let a = ev[+xs('xEv0').value], b = ev[+xs('xEv1').value];
      if (!a || !b) return { err: 'Pick two events.' };
      t0 = Math.min(a.t, b.t); t1 = Math.max(a.t, b.t);
    } else if (mode === 'time') {
      const a = parseClock(xs('xT0').value), b = parseClock(xs('xT1').value);
      xs('xT0').classList.toggle('bad', !(a >= 0)); xs('xT1').classList.toggle('bad', !(b >= 0));
      if (!(a >= 0) || !(b >= 0)) return { err: 'Times look like 1:23 or 1:02:03.' };
      t0 = Math.min(a, b); t1 = Math.min(job.total, Math.max(a, b));
    }
    t0 = Math.max(0, Math.min(job.total, t0)); t1 = Math.max(0, Math.min(job.total, t1));
    if (t1 - t0 < 0.05) return { err: 'That range is empty.' };
    return { t0, t1 };
  }
  function viewSize() { const r = canvas.getBoundingClientRect(); return { w: Math.max(2, Math.round(r.width)), h: Math.max(2, Math.round(r.height)) }; }
  function exportSize(sel, fmt) {
    const v = viewSize(), aspect = v.w / v.h;
    let h = sel === 'window' ? Math.round(v.h * Math.min(2, window.devicePixelRatio || 1)) : +sel;
    if (fmt === 'gif' && sel === 'window') h = Math.min(h, 480);
    let w = Math.round(h * aspect);
    w -= w % 2; h -= h % 2;                       // encoders want even sizes
    return { w: Math.max(2, w), h: Math.max(2, h) };
  }
  function exportPlan() {
    const r = exportRange(); if (r.err) return r;
    const fmt = xs('xFmt').value, fps = +xs('xFps').value, sp = xs('xSpeed').value;
    const span = r.t1 - r.t0;
    const speed = sp.startsWith('fit') ? Math.max(span / +sp.slice(3), 1e-3) : +sp;
    const length = span / speed, frames = Math.max(1, Math.round(length * fps));
    const size = exportSize(xs('xSize').value, fmt);
    return Object.assign(r, { fmt, fps, speed, length, frames, size });
  }
  function updateExportSummary() {
    if (!job) return;
    const sum = xs('xSum');
    if (X.tab === 'image') {
      const what = document.querySelector('input[name=xWhat]:checked').value;
      const sc = xs('xImgSize').value, v = viewSize();
      const s = what === 'window' ? null : sc === '2160' ? { w: Math.round(2160 * v.w / v.h), h: 2160 } : { w: v.w * +sc * Math.min(2, window.devicePixelRatio || 1), h: v.h * +sc * Math.min(2, window.devicePixelRatio || 1) };
      sum.innerHTML = 'The picture on screen now, at <b>' + fmtTime(simT) + '</b> (layer ' + (job.layer[Math.min(curMove, job.moves - 1)] - layerOffset() + 1) + ')' +
        (s ? ' \u00b7 <b>' + Math.round(s.w) + '\u00d7' + Math.round(s.h) + '</b>' : ' \u00b7 the whole window, as you see it') +
        '<br>File size: <b id="xEst">estimating\u2026</b>';
      xs('xImgSize').disabled = what === 'window';
      xs('xGo').disabled = false; scheduleEstimate(null); return;
    }
    const p = exportPlan();
    if (p.err) { sum.innerHTML = '<span class="warn">' + p.err + '</span>'; xs('xGo').disabled = true; return; }
    const warn = [];
    if (p.fmt === 'gif' && p.frames > 900) warn.push('A GIF this long is very large; MP4 is much smaller.');
    if (p.frames > 36000) warn.push('That is a lot of frames; consider a higher speed.');
    if (p.fmt !== 'gif' && !X.codecs[p.fmt]) warn.push(p.fmt.toUpperCase() + ' video is not supported here.');
    const cd = p.fmt === 'gif' ? null : X.codecs[p.fmt];
    const notes = [];
    if (cd && cd.via !== 'wc') {
      // the bundled encoders manage roughly 10 frames a second at 1080p, scaling with the pixel count
      const secs = p.frames * (p.size.w * p.size.h) / (1920 * 1080) / (cd.via === 'h264' ? 10 : 8) + p.frames * 0.01;
      notes.push('Encoded by the plugin, frame by frame: takes about ' + fmtLong(Math.max(1, secs)) + '.');
    }
    sum.innerHTML = '<b>' + fmtTime(p.t0) + ' \u2192 ' + fmtTime(p.t1) + '</b> of the print at ' + (p.speed >= 10 ? Math.round(p.speed) : +p.speed.toFixed(2)) + '\u00d7 \u2192 a <b>' +
      fmtLong(p.length) + '</b> video \u00b7 ' + p.frames + ' frames \u00b7 ' + p.size.w + '\u00d7' + p.size.h +
      '<br>File size: <b id="xEst">' + (p.fmt === 'gif' ? 'estimating\u2026' : 'up to about ' + fmtBytes(videoBitrate(p) * p.length / 8)) + '</b>' +
      (notes.length ? '<br>' + notes.join(' ') : '') +
      (warn.length ? '<br><span class="warn">' + warn.join(' ') + '</span>' : '');
    xs('xGo').disabled = p.fmt !== 'gif' && !X.codecs[p.fmt];
    if (p.fmt === 'gif') scheduleEstimate(p);
  }
  // which encoders this browser has (checked once, at a common size)
  /* What can encode video here. In a browser opened from file:// or https, WebCodecs (fast, using the
     graphics card). OrcaSlicer puts its page into WebView2 with NavigateToString, which is not a
     secure context, so WebCodecs isn't there: then the bundled WebAssembly encoders take the frames,
     H.264 for MP4 (minih264) and VP8 for WebM (libvpx). Either way every frame is rendered and
     handed over one by one, so length, frame count and size are exactly what the dialog says. */
  async function probeCodecs() {
    if (X.codecs) return X.codecs;
    const c = { mp4: null, webm: null };
    if (typeof VideoEncoder === 'function') {
      const ok = async (codec) => { try { return (await VideoEncoder.isConfigSupported({ codec, width: 1280, height: 720, bitrate: 4e6, framerate: 30 })).supported; } catch (e) { return false; } };
      if (await ok('avc1.640028') || await ok('avc1.42001f')) c.mp4 = { via: 'wc', kind: 'avc' };
      if (await ok('vp09.00.10.08')) c.webm = { via: 'wc', kind: 'vp9' }; else if (await ok('vp8')) c.webm = { via: 'wc', kind: 'vp8' };
    }
    // the encoders are inline in the standalone page, and come from the plugin on request in OrcaSlicer
    if (!c.mp4 && (window.HME || host)) c.mp4 = { via: 'h264', kind: 'avc' };
    if (!c.webm && ((window.webmWasmFactory && window.WEBM_WASM_B64) || host)) c.webm = { via: 'vpx', kind: 'vp8' };
    X.codecs = c;
    for (const o of xs('xFmt').options) if (o.value !== 'gif') o.disabled = !c[o.value];
    if (xs('xFmt').selectedOptions[0].disabled) xs('xFmt').value = c.mp4 ? 'mp4' : c.webm ? 'webm' : 'gif';
    return c;
  }
  function fmtBytes(n) {
    if (!(n > 0)) return '\u2013';
    return n >= 1e9 ? (n / 1e9).toFixed(1) + ' GB' : n >= 1e6 ? (n / 1e6).toFixed(n >= 1e8 ? 0 : 1) + ' MB' : Math.max(1, Math.round(n / 1e3)) + ' kB';
  }
  const videoBitrate = (p) => Math.max(2e6, Math.min(60e6, p.size.w * p.size.h * p.fps * 0.12));
  /* GIF and picture sizes depend on the content, so encode one real frame to measure */
  let estTimer = 0, estSeq = 0;
  function scheduleEstimate(p) {
    clearTimeout(estTimer);
    const seq = ++estSeq;
    estTimer = setTimeout(async () => {
      if (X.running || !X.open) return;
      let n = 0;
      try {
        if (p) {                                   // GIF: one frame (at most 480 px tall, scaled up) x the frame count
          const { w, h } = p.size, sc = Math.min(1, 480 / h), sw = Math.max(2, Math.round(w * sc)), sh = Math.max(2, Math.round(h * sc));
          const c2 = document.createElement('canvas'); c2.width = sw; c2.height = sh;
          const g2 = c2.getContext('2d', { willReadFrequently: true });
          renderAt(simT); g2.drawImage(canvas, 0, 0, sw, sh);
          const data = g2.getImageData(0, 0, sw, sh).data, { GIFEncoder, quantize, applyPalette } = window.gifenc;
          const enc = GIFEncoder(), pal = quantize(data, 256, { format: 'rgb565' });
          enc.writeFrame(applyPalette(data, pal, 'rgb565'), sw, sh, { palette: pal }); enc.finish();
          n = enc.bytes().length / (sc * sc) * p.frames;
        } else {
          const what = document.querySelector('input[name=xWhat]:checked').value;
          n = (await captureImage(what, xs('xImgFmt').value, xs('xImgSize').value)).size;
        }
      } catch (e) { n = 0; }
      if (seq !== estSeq || !xs('xEst')) return;
      xs('xEst').textContent = n ? (p ? 'about ' : '') + fmtBytes(n) : '\u2013';
    }, 250);
  }
  function setExportTab(tab) {
    X.tab = tab;
    xs('xTabVideo').classList.toggle('on', tab === 'video'); xs('xTabImage').classList.toggle('on', tab === 'image');
    xs('xTabVideo').setAttribute('aria-selected', tab === 'video'); xs('xTabImage').setAttribute('aria-selected', tab === 'image');
    xs('xVideo').hidden = tab !== 'video'; xs('xImage').hidden = tab !== 'image';
    updateExportSummary();
  }
  function showRangeRows() {
    const m = xs('xRange').value;
    xs('xLayersRow').hidden = m !== 'layers'; xs('xEventsRow').hidden = m !== 'events'; xs('xTimeRow').hidden = m !== 'time';
    updateExportSummary();
  }
  async function openExport() {
    if (!job || X.running) return;
    setPlaying(false, 'the export dialog was opened');
    X.open = true; xs('expDlg').hidden = false; xs('xProg').hidden = true; showExportResult(null);
    const so = layerOffset(), n = job.layers.length - so, cur = job.layer[Math.min(curMove, job.moves - 1)] - so + 1;
    xs('xL0').max = xs('xL1').max = n;
    if (!xs('xL0').value) { xs('xL0').value = 1; xs('xL1').value = n; }
    if (!xs('xT0').value) { xs('xT0').value = fmtTime(simT); xs('xT1').value = fmtTime(Math.min(job.total, simT + 60)); }
    if (+xs('xL0').value > n) xs('xL0').value = 1;
    if (+xs('xL1').value > n) xs('xL1').value = n;
    fillEventSelects();
    if (!X.inited) {
      X.inited = true;
      xs('xFps').value = '30'; xs('xSize').value = '1080'; xs('xSpeed').value = 'fit30';
    }
    void cur;
    await probeCodecs();
    setExportTab(X.tab); showRangeRows();
    (X.tab === 'video' ? xs('xRange') : xs('xImgFmt')).focus();
  }
  function closeExport() {
    if (X.running) { X.cancel = true; return; }
    X.open = false; xs('expDlg').hidden = true; canvas.focus({ preventScroll: true });
  }
  xs('expBtn').onclick = openExport;
  xs('xClose').onclick = closeExport; xs('xCancel').onclick = closeExport;
  xs('expDlg').addEventListener('pointerdown', (e) => { if (e.target === xs('expDlg') && !X.running) closeExport(); });
  xs('expDlg').addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); closeExport(); } e.stopPropagation(); });
  xs('xTabVideo').onclick = () => setExportTab('video'); xs('xTabImage').onclick = () => setExportTab('image');
  xs('xRange').onchange = showRangeRows;
  for (const id of ['xL0', 'xL1', 'xEv0', 'xEv1', 'xT0', 'xT1', 'xFmt', 'xSpeed', 'xSize', 'xFps', 'xImgFmt', 'xImgSize'])
    xs(id).addEventListener(id.startsWith('xT') || id.startsWith('xL') ? 'input' : 'change', updateExportSummary);
  for (const r of document.querySelectorAll('input[name=xWhat]')) r.onchange = updateExportSummary;
  xs('xFmt').addEventListener('change', () => {
    // GIFs: modest size and frame rate by default
    if (xs('xFmt').value === 'gif') { if (+xs('xFps').value > 24) xs('xFps').value = '15'; if (['1080', '1440', '2160'].includes(xs('xSize').value)) xs('xSize').value = '480'; }
    updateExportSummary();
  });
  xs('xNow').onclick = () => { xs('xT0').value = fmtTime(simT); updateExportSummary(); };

  /* --- rendering at a given size; everything is put back afterwards */
  function withRenderSize(w, h, fn) {
    const pr = renderer.getPixelRatio();
    renderer.setPixelRatio(1); renderer.setSize(w, h, false);
    setAspect(w, h);
    for (const m of fatMats()) m.resolution.set(w, h);
    try { return fn(); } finally { renderer.setPixelRatio(pr); resize(); }
  }
  async function withRenderSizeAsync(w, h, fn) {
    const pr = renderer.getPixelRatio();
    const apply = () => {
      renderer.setPixelRatio(1); renderer.setSize(w, h, false);
      setAspect(w, h);
      for (const m of fatMats()) m.resolution.set(w, h);
    };
    apply(); X.applySize = apply;
    try { return await fn(); } finally { X.applySize = null; renderer.setPixelRatio(pr); resize(); }
  }
  function renderAt(t, full) {
    simT = Math.max(0, Math.min(job.total, t));
    updateScene(true); controls.update();
    drawScene(!!full); dirty = false;
  }
  function progress(frac, text) {
    xs('xBar').style.width = Math.round(Math.max(0, Math.min(1, frac)) * 100) + '%';
    if (text != null) xs('xProgText').textContent = text;
  }
  const sleep0 = () => new Promise((r) => setTimeout(r, 0));

  async function encodeVideo(p) {
    const { w, h } = p.size, fps = p.fps, dtSim = p.speed / fps;
    const frameUs = 1e6 / fps;
    const bitrate = videoBitrate(p);
    if (p.fmt === 'gif') {
      const { GIFEncoder, quantize, applyPalette } = window.gifenc;
      const gif = GIFEncoder(), c2 = document.createElement('canvas'); c2.width = w; c2.height = h;
      const g2 = c2.getContext('2d', { willReadFrequently: true });
      const delay = Math.round(100 / fps) * 10;
      await withRenderSizeAsync(w, h, async () => {
        for (let i = 0; i < p.frames; i++) {
          if (X.cancel) throw new Error('cancelled');
          if (X.applySize) X.applySize();
          renderAt(p.t0 + i * dtSim, 1);
          g2.drawImage(canvas, 0, 0, w, h);
          const data = g2.getImageData(0, 0, w, h).data;
          const palette = quantize(data, 256, { format: 'rgb565' });
          gif.writeFrame(applyPalette(data, palette, 'rgb565'), w, h, { palette, delay });
          if (i % 2 === 0) { progress((i + 1) / p.frames, 'Frame ' + (i + 1) + ' of ' + p.frames); await sleep0(); }
        }
      });
      gif.finish();
      return new Blob([gif.bytes()], { type: 'image/gif' });
    }
    const cd = X.codecs[p.fmt];
    if (!cd) throw new Error(p.fmt.toUpperCase() + ' video is not supported here.');
    if (cd.via === 'h264' || cd.via === 'vpx') return encodeWasm(p, cd, bitrate);
    const kind = cd.kind;
    let codec, muxer, target;
    if (kind === 'avc') {
      const big = w * h > 1920 * 1088;
      const cands = big ? ['avc1.640033', 'avc1.640034', 'avc1.4d0033'] : ['avc1.640028', 'avc1.4d0028', 'avc1.42001f', 'avc1.640033'];
      for (const c of cands) {
        try { if ((await VideoEncoder.isConfigSupported({ codec: c, width: w, height: h, bitrate, framerate: fps, avc: { format: 'avc' } })).supported) { codec = c; break; } } catch (e) { /* next */ }
      }
    } else {
      for (const c of kind === 'vp8' ? ['vp8'] : ['vp09.00.40.08', 'vp09.00.31.08', 'vp09.00.10.08']) {
        try { if ((await VideoEncoder.isConfigSupported({ codec: c, width: w, height: h, bitrate, framerate: fps })).supported) { codec = c; break; } } catch (e) { /* next */ }
      }
    }
    if (!codec) throw new Error(w + '×' + h + ' is too large for this video encoder; pick a smaller size.');
    if (p.fmt === 'mp4') {
      target = new Mp4Muxer.ArrayBufferTarget();
      muxer = new Mp4Muxer.Muxer({ target, video: { codec: kind === 'avc' ? 'avc' : 'vp9', width: w, height: h, frameRate: fps }, fastStart: 'in-memory' });
    } else {
      target = new WebMMuxer.ArrayBufferTarget();
      muxer = new WebMMuxer.Muxer({ target, video: { codec: kind === 'vp8' ? 'V_VP8' : 'V_VP9', width: w, height: h, frameRate: fps } });
    }
    let encErr = null;
    const enc = new VideoEncoder({ output: (chunk, meta) => muxer.addVideoChunk(chunk, meta), error: (e) => { encErr = e; } });
    enc.configure(Object.assign({ codec, width: w, height: h, bitrate, framerate: fps, latencyMode: 'quality' }, kind === 'avc' ? { avc: { format: 'avc' } } : {}));
    try {
      await withRenderSizeAsync(w, h, async () => {
        for (let i = 0; i < p.frames; i++) {
          if (X.cancel) throw new Error('cancelled');
          if (encErr) throw encErr;
          if (X.applySize) X.applySize();
          renderAt(p.t0 + i * dtSim, 1);
          const vf = new VideoFrame(canvas, { timestamp: Math.round(i * frameUs), duration: Math.round(frameUs) });
          enc.encode(vf, { keyFrame: i % (fps * 2) === 0 }); vf.close();
          while (enc.encodeQueueSize > 6) await new Promise((r) => setTimeout(r, 2));
          if (i % 3 === 0) { progress((i + 1) / p.frames, 'Frame ' + (i + 1) + ' of ' + p.frames); await sleep0(); }
        }
      });
      progress(1, 'Finishing…');
      await enc.flush();
      if (encErr) throw encErr;
      muxer.finalize();
    } finally { if (enc.state !== 'closed') enc.close(); }
    return new Blob([target.buffer], { type: p.fmt === 'mp4' ? 'video/mp4' : 'video/webm' });
  }

  /* The bundled encoders take raw RGBA pixels: render each frame, read it back through a 2D canvas,
     hand it over. H.264 MP4 via h264-mp4-encoder (minih264 + libmp4v2), VP8 WebM via webm-wasm
     (libvpx + libwebm). Both run on the main thread, so the loop yields after every frame. */
  let encodersReady = null;
  const libLoads = new Map();
  function ensureEncoders() {
    if (window.HME && window.webmWasmFactory) return Promise.resolve();
    if (encodersReady) return encodersReady;
    if (!host) return Promise.reject(new Error('The video encoders are not available.'));
    encodersReady = new Promise((resolve, reject) => {
      const id = 'e' + Date.now().toString(36);
      const timer = setTimeout(() => { libLoads.delete(id); reject(new Error('The plugin did not send the video encoders.')); }, 60000);
      libLoads.set(id, { parts: null, got: 0, resolve: (code) => {
        clearTimeout(timer);
        try { const sc = document.createElement('script'); sc.text = code; document.head.appendChild(sc); sc.remove(); } catch (e) { reject(e); return; }
        if (window.HME && window.webmWasmFactory) resolve(); else reject(new Error('The video encoders did not load.'));
      }, reject: (e) => { clearTimeout(timer); reject(e); } });
      send({ cmd: 'load_encoders', id });
    });
    encodersReady.catch(() => { encodersReady = null; });
    return encodersReady;
  }
  function onLibMessage(msg) {
    const L = libLoads.get(msg.id); if (!L) return;
    if (msg.cmd === 'lib_begin') { L.parts = new Array(msg.chunks); L.got = 0; }
    else if (msg.cmd === 'lib_chunk' && L.parts) { L.parts[msg.i] = msg.data; L.got++; progress(L.got / L.parts.length * 0.5, 'Loading the video encoder\u2026'); }
    else if (msg.cmd === 'lib_end') {
      libLoads.delete(msg.id);
      if (msg.error || !L.parts || L.got !== L.parts.length) L.reject(new Error(msg.error || 'The video encoder arrived incomplete.'));
      else L.resolve(L.parts.join(''));
    }
  }
  let vpxModule = null;
  function loadVpx() {
    if (vpxModule) return vpxModule;
    vpxModule = new Promise((resolve, reject) => {
      try {
        const bin = Uint8Array.from(atob(window.WEBM_WASM_B64), (ch) => ch.charCodeAt(0));
        const m = window.webmWasmFactory({ noInitialRun: true, wasmBinary: bin,
          onRuntimeInitialized() { delete m.then; resolve(m); }, onAbort(e) { reject(new Error('The WebM encoder could not start: ' + e)); } });
      } catch (e) { reject(e); }
    });
    vpxModule.catch(() => { vpxModule = null; });
    return vpxModule;
  }
  async function encodeWasm(p, cd, bitrate) {
    const { w, h } = p.size, fps = p.fps, dtSim = p.speed / fps, kbps = Math.max(300, Math.round(bitrate / 1000));
    progress(0, 'Loading the video encoder\u2026');
    await ensureEncoders();
    const c2 = document.createElement('canvas'); c2.width = w; c2.height = h;
    const g2 = c2.getContext('2d', { willReadFrequently: true });
    let addFrame, finish, cleanup;
    if (cd.via === 'h264') {
      const enc = await window.HME.createH264MP4Encoder();
      // speed 0..10: 10 is ~11 fps at 1080p in WebAssembly; the bitrate keeps quality, so go fast for big frames
      enc.width = w; enc.height = h; enc.frameRate = fps; enc.kbps = kbps; enc.speed = w * h > 1280 * 720 ? 10 : 7;
      enc.groupOfPictures = Math.max(1, Math.round(fps * 2));
      enc.initialize();
      addFrame = (px) => enc.addFrameRgba(px);
      finish = () => { enc.finalize(); const out = enc.FS.readFile(enc.outputFilename); try { enc.FS.unlink(enc.outputFilename); } catch (e) { /* gone */ } return new Blob([out], { type: 'video/mp4' }); };
      cleanup = () => { try { enc.delete(); } catch (e) { /* already freed */ } };
    } else {
      const m = await loadVpx(), parts = [];
      const enc = new m.WebmEncoder(1, fps, w, h, kbps, true, false, (chunk) => parts.push(new Uint8Array(chunk)));
      const err = enc.lastError(); if (err) { enc.delete(); throw new Error('WebM encoder: ' + err); }
      addFrame = (px) => { if (!enc.addRGBAFrame(px)) throw new Error('WebM encoder: ' + enc.lastError()); };
      finish = () => { enc.finalize(); return new Blob(parts, { type: 'video/webm' }); };
      cleanup = () => { try { enc.delete(); } catch (e) { /* already freed */ } };
    }
    try {
      const t0 = performance.now();
      await withRenderSizeAsync(w, h, async () => {
        for (let i = 0; i < p.frames; i++) {
          if (X.cancel) throw new Error('cancelled');
          if (X.applySize) X.applySize();
          renderAt(p.t0 + i * dtSim, 1);
          g2.drawImage(canvas, 0, 0, w, h);
          addFrame(g2.getImageData(0, 0, w, h).data);
          const left = (performance.now() - t0) / (i + 1) * (p.frames - i - 1) / 1000;
          progress((i + 1) / p.frames, 'Frame ' + (i + 1) + ' of ' + p.frames + (i > 4 ? ' \u00b7 about ' + fmtLong(left) + ' left' : ''));
          await sleep0();
        }
      });
      progress(1, 'Finishing\u2026'); await sleep0();
      return finish();
    } finally { cleanup(); }
  }
  function canvasToBlob(c, type, q) { return new Promise((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error('Could not encode the image.'))), type, q)); }
  async function captureImage(what, fmt, scale) {
    const type = 'image/' + fmt, q = fmt === 'png' ? undefined : 0.92;
    const v = viewSize(), dpr = Math.min(2, window.devicePixelRatio || 1);
    if (what === 'render') {
      const h = scale === '2160' ? 2160 : Math.round(v.h * +scale * dpr), w = Math.round(h * v.w / v.h);
      const c2 = document.createElement('canvas'); c2.width = w; c2.height = h;
      withRenderSize(w, h, () => { renderAt(simT, 2); c2.getContext('2d').drawImage(canvas, 0, 0); });
      renderAt(simT);
      return canvasToBlob(c2, type, q);
    }
    // whole window: the page drawn by the browser inside an SVG, canvases pasted in as pictures
    renderAt(simT);
    const shots = new Map();
    for (const c of document.querySelectorAll('canvas')) { try { shots.set(c, c.toDataURL('image/png')); } catch (e) { /* skip */ } }
    const W = document.documentElement.clientWidth, H = document.documentElement.clientHeight;
    const clone = document.documentElement.cloneNode(true);
    const origAll = document.documentElement.querySelectorAll('*'), cloneAll = clone.querySelectorAll('*');
    for (let i = 0; i < origAll.length; i++) {
      const o = origAll[i], c = cloneAll[i];
      if (o.tagName === 'SCRIPT') { c.remove(); continue; }
      if (o.id === 'expDlg' || o.id === 'toast') { c.remove(); continue; }
      if (o.tagName === 'CANVAS' && shots.has(o)) {
        const img = document.createElement('img'); img.src = shots.get(o);
        img.setAttribute('style', (o.getAttribute('style') || '') + ';width:' + o.clientWidth + 'px;height:' + o.clientHeight + 'px;display:block');
        if (o.id) img.id = o.id;
        img.className = o.className; c.replaceWith(img); continue;
      }
      if (o.tagName === 'SELECT') { for (const opt of c.querySelectorAll('option')) opt.toggleAttribute('selected', opt.value === o.value); }
      else if (o.tagName === 'INPUT') { if (o.type === 'checkbox' || o.type === 'radio') c.toggleAttribute('checked', o.checked); else c.setAttribute('value', o.value); }
      if (o.scrollTop) c.setAttribute('data-scroll', o.scrollTop);
    }
    // inline the CSS variables and colours the host set on <html> (theme), and pin the page size
    clone.setAttribute('style', (document.documentElement.getAttribute('style') || '') + ';width:' + W + 'px;height:' + H + 'px');
    const xml = new XMLSerializer().serializeToString(clone);
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + W * dpr + '" height="' + H * dpr + '" viewBox="0 0 ' + W + ' ' + H + '">' +
                '<foreignObject x="0" y="0" width="' + W + '" height="' + H + '">' + xml + '</foreignObject></svg>';
    const img = new Image();
    await new Promise((res, rej) => { img.onload = res; img.onerror = () => rej(new Error('Could not draw the window.')); img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg); });
    const c2 = document.createElement('canvas'); c2.width = Math.round(W * dpr); c2.height = Math.round(H * dpr);
    const g = c2.getContext('2d'); g.fillStyle = getComputedStyle(document.body).backgroundColor || '#1e2023'; g.fillRect(0, 0, c2.width, c2.height);
    g.drawImage(img, 0, 0, c2.width, c2.height);
    return canvasToBlob(c2, type, q);
  }

  /* --- saving: the system's Save dialog when there is one (Windows/Chromium), else the plugin
     writes it into its own exports folder (OrcaSlicer on macOS/Linux), else a browser download */
  const MIME = { mp4: 'video/mp4', webm: 'video/webm', gif: 'image/gif', png: 'image/png', jpeg: 'image/jpeg', webp: 'image/webp' };
  function exportName(ext) {
    const base = String((currentMeta && currentMeta.name) || 'print').replace(/\.gcode(\.3mf)?$/i, '').replace(/[\\/:*?"<>|]+/g, '_').slice(0, 80) || 'print';
    return base + (X.tab === 'image' ? '_' + fmtTime(simT).replace(/:/g, '-') : '') + '.' + (ext === 'jpeg' ? 'jpg' : ext);
  }
  async function pickSaveTarget(name, ext) {
    if (typeof window.showSaveFilePicker !== 'function') return null;
    const accept = {}; accept[MIME[ext]] = ['.' + (ext === 'jpeg' ? 'jpg' : ext)];
    try { return await window.showSaveFilePicker({ suggestedName: name, types: [{ description: ext.toUpperCase(), accept }] }); }
    catch (e) { if (e && e.name === 'AbortError') return 'cancelled'; return null; }
  }
  const pendingSaves = new Map();
  const SAVE_WAIT_MS = 150000;       // as long as the plugin waits for the user to answer OrcaSlicer's prompts (src/plugin.py: SAVE_GATE_TRIES), and a little more
  function saveViaPlugin(name, blob, dir) {
    return new Promise(async (resolve, reject) => {
      const id = 'x' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
      const entry = { resolve, reject, timer: 0, arm: null };
      entry.arm = (ms) => { clearTimeout(entry.timer); entry.timer = setTimeout(() => { if (pendingSaves.has(id)) { pendingSaves.delete(id); reject(new Error('The plugin did not answer.')); } }, ms); };
      pendingSaves.set(id, entry);
      const buf = new Uint8Array(await blob.arrayBuffer()), CH = 384 * 1024, n = Math.max(1, Math.ceil(buf.length / CH));
      send({ cmd: 'save_begin', id, name, size: buf.length, chunks: n, dir: dir || undefined });
      for (let i = 0; i < n; i++) {
        let bin = ''; const part = buf.subarray(i * CH, (i + 1) * CH);
        for (let j = 0; j < part.length; j += 0x8000) bin += String.fromCharCode.apply(null, part.subarray(j, j + 0x8000));
        send({ cmd: 'save_chunk', id, i, data: btoa(bin) });
        if (i % 4 === 3) { progress((i + 1) / n, 'Saving…'); await sleep0(); }
      }
      send({ cmd: 'save_end', id });
      entry.arm(30000);
    });
  }
  function onSaved(msg) {
    const p = pendingSaves.get(msg.id); if (!p) return;
    pendingSaves.delete(msg.id); clearTimeout(p.timer);
    if (msg.ok) p.resolve(msg); else p.reject(new Error(msg.error || 'Could not save the file.'));
  }
  async function deliver(blob, name, handle, dir) {
    if (handle && handle !== 'cancelled') {
      const w = await handle.createWritable(); await w.write(blob); await w.close();
      return 'Saved ' + handle.name;
    }
    if (host) { const m = await saveViaPlugin(name, blob, dir); X.savedPath = m.path; return 'Saved to ' + m.path + (m.note ? ' (' + m.note + ')' : ''); }
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    return 'Downloaded ' + name;
  }

  async function runExport() {
    if (!job || X.running) return;
    const isImg = X.tab === 'image';
    const plan = isImg ? null : exportPlan();
    if (plan && plan.err) return;
    const ext = isImg ? xs('xImgFmt').value : plan.fmt;
    const name = exportName(ext);
    // ask where to save first: the Save dialog has to open straight from the click
    const handle = await pickSaveTarget(name, ext);
    if (handle === 'cancelled') return;
    X.running = true; X.cancel = false; X.savedPath = null; showExportResult(null);
    const keep = { t: simT };
    xs('xProg').hidden = false; progress(0, isImg ? 'Capturing…' : 'Rendering…');
    xs('xGo').disabled = true; xs('xCancel').textContent = 'Stop';
    for (const el of xs('expDlg').querySelectorAll('select,input,.tabs button')) el.disabled = true;
    let msg = null, isErr = false;
    try {
      const blob = isImg
        ? await captureImage(document.querySelector('input[name=xWhat]:checked').value, ext, xs('xImgSize').value)
        : await encodeVideo(plan);
      progress(1, 'Saving…');
      msg = await deliver(blob, name, handle) + ' (' + (blob.size >= 1e6 ? (blob.size / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(blob.size / 1e3)) + ' kB') + ')';
    } catch (e) {
      if (e && e.message === 'cancelled') msg = 'Export stopped.';
      else { msg = 'Export failed: ' + (e && e.message ? e.message : e); isErr = true; console.error(e); }
    } finally {
      X.running = false; X.cancel = false;
      simT = keep.t; updateScene(true); updateHud(); dirty = true;
      for (const el of xs('expDlg').querySelectorAll('select,input,.tabs button')) el.disabled = false;
      xs('xCancel').textContent = 'Cancel'; xs('xProg').hidden = true;
      updateExportSummary();
    }
    X.last = { msg, isErr };
    if (!isErr && msg !== 'Export stopped.' && !X.savedPath) { toast(msg); closeExport(); }
    else showExportResult(msg, isErr, X.savedPath);
  }
  xs('xGo').onclick = runExport;
  function showExportResult(msg, isErr, path) {
    const r = xs('xResult');
    if (!msg) { r.hidden = true; return; }
    r.hidden = false; r.className = 'result' + (isErr ? ' err' : '');
    xs('xResultText').textContent = path ? 'Saved into the plugin\u2019s exports folder (OrcaSlicer can\u2019t show a Save dialog here):' : msg;
    xs('xResultPath').hidden = !path; xs('xCopy').hidden = !path;
    if (path) xs('xResultPath').textContent = path;
  }
  xs('xCopy').onclick = async () => {
    const t = xs('xResultPath').textContent;
    let ok = false;
    try { await navigator.clipboard.writeText(t); ok = true; } catch (e) {
      const ta = document.createElement('textarea'); ta.value = t; document.body.appendChild(ta); ta.select();
      try { ok = document.execCommand('copy'); } catch (e2) { ok = false; } ta.remove();
    }
    xs('xCopy').textContent = ok ? 'Copied' : 'Select and copy';
    if (!ok) { const rg = document.createRange(); rg.selectNodeContents(xs('xResultPath')); const sel = getSelection(); sel.removeAllRanges(); sel.addRange(rg); }
    setTimeout(() => { xs('xCopy').textContent = 'Copy path'; }, 1600);
  };

  window.PlaybackApp = { _stops() { return stops.slice(); }, _leaveGrace(ms) { if (ms !== undefined) leaveGraceMs = ms; return leaveGraceMs; }, _focusLeaves(v) { if (v !== undefined) focusLeaves = !!v; return focusLeaves; }, loadText, seek, setPlaying, live, liveSet, dbg, dbgSave, onLeave, onReturn, toast, openReport, reportText, get away() { return away; },
                         get looping() { return !!rafId; }, get pendingSent() { return pendingSent; }, get job() { return job; }, get time() { return simT; },
                         setPrefs(p) { Object.assign(prefs, p); syncOptionUI(); if ('aa' in p || 'soften' in p || 'softenMode' in p) aaChanged(); if (job) { if ("lines" in p) buildPaths(); else rebuildObjects(); computeColors(); if (R.main.userData.thin) R.main.geometry.attributes.color.needsUpdate = true; else R.main.geometry.setColors(R.col); updateScene(true); updateHud(); } },
                         frame, onHostMessage, _held() { return [...held.keys()]; }, _viewNow() { return viewNow(); }, _loadedStamp(s) { if (s !== undefined) loadedStamp = s; return loadedStamp; },
                         // tests: camera state and the screen position of a bed point
                         _pick(x, y) { const r = canvas.getBoundingClientRect(); const rc = new THREE.Raycaster();
                                       camera.updateMatrixWorld(); rc.setFromCamera(new THREE.Vector2((x - r.left) / r.width * 2 - 1, -(y - r.top) / r.height * 2 + 1), camera);
                                       const h = controls.pick(rc.ray); return h ? h.sub(bedGroup.position).toArray() : null; },
                         _export: X, _runExport: runExport, _openExport: openExport,
                         _exportPlan() { return exportPlan(); },
                         _capture(what, fmt, scale) { return captureImage(what, fmt, scale); },
                         _applyTheme() { applyTheme(); },
                         _aa() { return { mode: aaMode(), shown: AA.shown, step: AA.step, refine: AA_REFINE, draws: AA.draws, refines: AA.refines, scale: AA.scale, w: AA.w, h: AA.h, samples: AA.samples, attrAA: AA.attrAA, maxSamples: AA.maxSamples, webgl2: AA.webgl2, accHalf: AA.accHalf, targets: AA.targets.size, acc: !!AA.acc, soften: softenUniform.value, softenMode: softenMode(), pixelScale: pixelScaleUniform.value, note: $('aaNote').textContent }; },
                         _draw(q) { drawScene(q); dirty = false; },
                         _view() { return { saved: savedView(), start: startView(), shift: pipShiftW.toArray(), box: job ? printBox() : null, pip: (() => { const cr = canvas.getBoundingClientRect(), pr = pipEl.getBoundingClientRect(); return [pr.left - cr.left, pr.top - cr.top, pr.right - cr.left, pr.bottom - cr.top]; })() }; },
                         _viewSave: viewSave, _viewClear: viewClear, _pipAvoid: pipAvoid,
                         _learnFlush(why) { learnFlush(why || 'test'); }, _retime() { retimeJob(); },
                         _gx() { return Object.assign({}, gx); }, _bgl() { return { busy: bgl.busy, mode: bgl.mode, last: bgl.last, log: bgl.log.slice(), asked: bgl.asked, timer: !!bgl.timer }; }, _bgKick: bgKick,
                         _pip() { return { held: pip.held, kind: camKind(), rested: pip.rested, on: pip.on }; },
                         _cs() { return { reading: !!cs.ctl, records: cs.records, bytes: cs.bytes, failed: cs.failed, url: cs.url }; },
                         _vid() { return { drawn: vid.drawn, fed: vid.fed, dropped: vid.dropped, errors: vid.errors, last: vid.last, codec: vid.codec, on: !!vid.dec, w: $('pipVid').width, h: $('pipVid').height, shown: !$('pipVid').hidden }; },
                         _viewLit() { return ['vIso', 'vTop', 'vFront', 'vMine', 'vCam'].filter((id) => $(id).classList.contains('on')); },
                         _camView() { const cr = canvas.getBoundingClientRect(); return { on: camV.on, own: camV.own, enabled: controls.enabled, fov: camera.fov, aspect: camera.aspect, slides: camV.slides, canvas: [cr.width, cr.height], btn: $('vCam').classList.contains('on'), untouched: camViewUntouched(), outline: !!document.getElementById('camFrame') }; },
                         _past() { const cnt = (o) => (o ? (o.userData.thin ? o.geometry.drawRange.count / 2 : o.geometry.instanceCount) : 0),
                                         info = (o, wanted, shown) => ({ wanted: wanted, shown: shown, built: !!o, visible: !!(o && o.visible), count: cnt(o), c0: o ? o.userData.c0 : null, glass: !!(o && o.material.transparent), alpha: o ? o.material.opacity : null, writes: !!(o && o.material.depthWrite),
                                                                                         res: o && o.material.resolution ? o.material.resolution.toArray() : null, lw: o && o.material.linewidth !== undefined ? o.material.linewidth : null,
                                                                                         order: o ? o.renderOrder : null, once: o ? (o.material.stencilWrite ? o.material.stencilRef : 0) : null,
                                                                                         depth: o && o.userData.depth ? { order: o.userData.depth.renderOrder, colour: o.userData.depth.material.colorWrite, same: o.userData.depth.geometry === o.geometry, child: o.userData.depth.parent === o } : null });
                                   return { wanted: pastWanted(), shown: R.pastShown, total: R.shell ? R.shell.count : 0, visible: !!(R.past && R.past.visible), look: pastLook(), built: !!R.past, c0: R.past ? R.pastC0 : null, count: cnt(R.past), glass: !!(R.past && R.past.material.transparent),
                                            support: R.sup ? R.sup.count : 0, main: R.main && R.main.material.resolution ? { res: R.main.material.resolution.toArray(), lw: R.main.material.linewidth } : null, sup: info(R.pastSup, pastSupWanted(), R.pastSupShown), ahead: info(R.ahead, aheadWanted(), R.aheadShown) }; },
                         _lineZ(which) { const o = which === 'ahead' ? R.ahead : which === 'sup' ? R.pastSup : R.past; if (!o) return null;      // tests: the heights of the lines shown by an object
                                         const thin = o.userData.thin, n = thin ? o.geometry.drawRange.count / 2 : o.geometry.instanceCount, a = thin ? o.geometry.attributes.position.array : o.geometry.attributes.instanceStart.data.array;
                                         let lo = Infinity, hi = -Infinity; for (let i = 0; i < n; i++) for (const q of [2, 5]) { const z = a[i * 6 + q]; if (z < lo) lo = z; if (z > hi) hi = z; }
                                         return { n, lo, hi }; },
                         _noShell(on) { if (on && !R.shellSave) { R.shellSave = R.shell; R.shell = { keep: new Uint8Array(R.segMove.length), before: new Uint32Array(R.segMove.length + 1), count: 0 }; }
                                        else if (!on && R.shellSave) { R.shell = R.shellSave; R.shellSave = null; }
                                        R.pastDirty = true; if (job) updateScene(true); },          // tests: a print with no shell lines in it
                         _layers() { const cnt = (o) => (o ? (o.userData.thin ? o.geometry.drawRange.count / 2 : o.geometry.instanceCount) : 0);      // tests: All Layers and its Opacity
                                     return { all: !prefs.layerOnly, opacity: layersOpacity(), done: job ? R.extPrefix[curMove] : 0,
                                              main: { visible: R.main.visible, count: cnt(R.main), glass: !!R.main.material.transparent, alpha: R.main.material.opacity, once: !!R.main.material.stencilWrite, order: R.main.renderOrder },
                                              depth: { visible: R.mainDepth.visible, colour: R.mainDepth.material.colorWrite, order: R.mainDepth.renderOrder, same: R.mainDepth.geometry === R.main.geometry },
                                              layer: R.layerObj ? { visible: R.layerObj.visible, count: cnt(R.layerObj), base: R.layerObj.userData.base, glass: !!R.layerObj.material.transparent } : null }; },
                         _shadow() { return { total: R.shadowTotal, clipZ: R.shadowClip, shown: R.shadowShown, built: !!R.shadow, alpha: R.shadowMat ? R.shadowMat.opacity : null, state: R.modelState, key: R.modelKey, tool: R.modelTool }; },
                         _bed() { const b = bedMesh ? bedMesh.userData : null; return b ? { under: bedGroup.worldToLocal(camera.position.clone()).z < b.plate.position.z, slab: b.slab.visible, glass: !!b.plate.material.transparent, alpha: b.plate.material.opacity, both: b.plate.material.side === THREE.DoubleSide } : null; },
                         _cam() { const d = controls.target.clone().sub(camera.position); return { pos: camera.position.toArray(), posBed: camera.position.clone().sub(bedGroup.position).toArray(), dist: d.length(), dir: d.normalize().toArray(), up: new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1).toArray(), pivot: controls._pivot().sub(bedGroup.position).toArray() }; },
                         _project(pt) { camera.updateMatrixWorld(); const v = new THREE.Vector3(pt[0], pt[1], pt[2]).add(bedGroup.position).project(camera); const r = canvas.getBoundingClientRect();
                                        return [r.left + (v.x + 1) / 2 * r.width, r.top + (1 - v.y) / 2 * r.height]; },
                         // tests: put the camera at (px,py,pz) looking at (tx,ty,tz), in bed millimetres
                         look(tx, ty, tz, px, py, pz) { controls.target.set(tx, ty, tz); camera.position.set(px, py, pz); camera.updateProjectionMatrix(); controls.sync(); controls.update(); dirty = true; } };
})();
