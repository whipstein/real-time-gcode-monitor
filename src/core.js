/* Playback core: G-code parser + motion planner. Pure JS, no DOM, so it runs in node for tests.
 *
 * parseGcode(text, opts) -> Job
 *   Job.moves        number of moves (move i goes from point i to point i+1)
 *   Job.pts          Float32Array, (moves+1)*3 xyz
 *   Job.flags        Uint8Array   FL_* bits per move
 *   Job.feat         Uint8Array   feature id per move (see FEATURES)
 *   Job.layer        Uint32Array  layer index per move
 *   Job.tool         Uint8Array   tool / filament index per move
 *   Job.fcmd         Float32Array commanded feedrate (mm/s)
 *   Job.len          Float32Array path length (mm; E length for E-only moves)
 *   Job.de           Float32Array extruder delta (mm of filament)
 *   Job.acc          Float32Array acceleration in force for the move (mm/s^2)
 *   Job.wait         Float32Array fixed duration for dwell pseudo-moves (s)
 *   Job.line         Uint32Array  1-based source line number
 *   Job.hnom         Float32Array nominal line height from the slicer's HEIGHT tag in force (0 = none)
 *   Job.beadW/beadH  Float32Array actual line width / height of each extrusion (mm), from the G-code
 *   Job.layers       [{z, h, first}]   first = first move index of the layer
 *   Job.events       [{move, kind, label}]
 *   Job.m73          [{move, p}]        Orca/Bambu progress markers (percent of time)
 *   Job.config       {key: value}       slicer config found in comments
 *   Job.estimate     seconds | 0        slicer's own total estimate from the header
 *   Job.machine      resolved machine limits used by the planner
 *
 * planJob(job, {align}) adds timing:
 *   Job.t0   Float64Array start time per move (aligned to the slicer estimate when available)
 *   Job.dur  Float32Array duration per move (aligned)
 *   Job.vi / vp / vf / ac  trapezoid (entry, peak, exit, accel) in planner time
 *   Job.total total time, Job.plannerTotal raw planner total, Job.aligned bool
 */
(function (root) {
  'use strict';

  const FL_EXTRUDE = 1, FL_TRAVEL = 2, FL_EONLY = 4, FL_DWELL = 8, FL_ARC = 16, FL_STOP = 32, FL_SKIP = 64;

  /* Bambu-style conditional blocks: `M1002 judge_flag NAME` + `M622 J1|J0` … `M623`. The printer decides
     at print time from the options chosen when sending; the viewer lets the user choose instead.
     Defaults follow the usual send-dialog choices; anything else uses the file's own M622.1 default. */
  const FLAG_INFO = {
    g29_before_print_flag: { label: 'Bed leveling', def: true },
    extrude_cali_flag: { label: 'Flow dynamics calibration', def: true },
    timelapse_record_flag: { label: 'Timelapse', def: false },
    build_plate_detect_flag: { label: 'Build plate detection', def: true },
    g39_3rd_layer_detect_flag: { label: 'Nozzle clumping detection (layer 3)' },
    g39_detection_flag: { label: 'Nozzle clumping detection' },
    g39_mass_exceed_flag: { label: 'Clumping check: mass exceeded' },
    filament_need_cali_flag: { label: 'Calibrate after filament change' },
    last_extrude_cali_success: { label: 'Last flow calibration succeeded', def: true },
  };
  function flagLabel(name) { return (FLAG_INFO[name] && FLAG_INFO[name].label) || name.replace(/_flag$/, '').replace(/_/g, ' '); }

  // Canonical features. Colours follow OrcaSlicer's preview defaults so the two views read alike.
  const FEATURES = [
    ['Other', '#9aa3ab'],
    ['Inner wall', '#ffe64d'],
    ['Outer wall', '#ff7d38'],
    ['Overhang wall', '#0000ff'],
    ['Sparse infill', '#b03029'],
    ['Internal solid infill', '#9654cc'],
    ['Top surface', '#f04040'],
    ['Bottom surface', '#669999'],
    ['Bridge', '#4d80ba'],
    ['Gap infill', '#ffffff'],
    ['Skirt', '#00876e'],
    ['Brim', '#00876e'],
    ['Support', '#00ff00'],
    ['Support interface', '#008000'],
    ['Support transition', '#004000'],
    ['Prime tower', '#b3e3ab'],
    ['Ironing', '#ff8c69'],
    ['Custom', '#5ed194'],
    ['Flush / purge', '#c7a26b'],
  ];
  const FEAT_INDEX = {};
  FEATURES.forEach((f, i) => { FEAT_INDEX[f[0].toLowerCase()] = i; });
  const FEAT_ALIASES = {
    'perimeter': 1, 'internal perimeter': 1, 'inner wall': 1,
    'external perimeter': 2, 'outer wall': 2,
    'overhang perimeter': 3, 'overhang wall': 3,
    'internal infill': 4, 'sparse infill': 4, 'infill': 4, 'fill': 4,
    'solid infill': 5, 'internal solid infill': 5,
    'top solid infill': 6, 'top surface': 6, 'top': 6,
    'bottom surface': 7, 'bottom solid infill': 7, 'bottom': 7,
    'bridge infill': 8, 'bridge': 8, 'internal bridge': 8, 'internal bridge infill': 8,
    'gap fill': 9, 'gap infill': 9, 'gapfill': 9,
    'skirt': 10, 'skirt/brim': 10, 'brim': 11,
    'support': 12, 'support material': 12,
    'support interface': 13, 'support material interface': 13,
    'support transition': 14,
    'prime tower': 15, 'wipe tower': 15,
    'ironing': 16,
    'custom': 17,
  };
  function featureId(name) {
    const k = String(name || '').trim().toLowerCase();
    if (k in FEAT_ALIASES) return FEAT_ALIASES[k];
    if (k in FEAT_INDEX) return FEAT_INDEX[k];
    if (k.indexOf('support') >= 0) return k.indexOf('interface') >= 0 ? 13 : 12;
    if (k.indexOf('wall') >= 0 || k.indexOf('perimeter') >= 0) return 1;
    if (k.indexOf('infill') >= 0) return 4;
    if (k.indexOf('tower') >= 0) return 15;
    return 0;
  }

  /* ---------------------------------------------------------------- growable typed arrays */
  function Grow(Type, cap) { this.T = Type; this.a = new Type(cap); this.n = 0; }
  Grow.prototype.ensure = function (n) {
    if (n <= this.a.length) return;
    let c = this.a.length * 2; while (c < n) c *= 2;
    const b = new this.T(c); b.set(this.a); this.a = b;
  };
  Grow.prototype.out = function (n) { return this.a.slice(0, n); };

  /* ---------------------------------------------------------------- helpers */
  function num(v, d) { const x = parseFloat(v); return isFinite(x) ? x : d; }
  function first(v, d) {           // "500,200" -> 500 ; "[500, 200]" -> 500
    if (v == null) return d;
    const s = String(v).replace(/[\[\]"']/g, '').split(/[,;]/)[0];
    return num(s, d);
  }
  function parseDuration(s) {      // "1d 2h 3m 4s" / "2h3m" / "45s"
    if (!s) return 0;
    let t = 0, hit = false; const re = /(\d+(?:\.\d+)?)\s*([dhms])/gi; let m;
    while ((m = re.exec(s))) { hit = true; t += parseFloat(m[1]) * ({ d: 86400, h: 3600, m: 60, s: 1 })[m[2].toLowerCase()]; }
    return hit ? t : 0;
  }

  /* ---------------------------------------------------------------- parser */
  function parseGcode(text, opts) {
    opts = opts || {};
    const progress = opts.progress || null;
    const est = Math.max(1024, (text.length / 30) | 0);
    const P = new Grow(Float32Array, (est + 1) * 3);
    const G = {
      flags: new Grow(Uint8Array, est), feat: new Grow(Uint8Array, est), layer: new Grow(Uint32Array, est),
      tool: new Grow(Uint8Array, est), fcmd: new Grow(Float32Array, est), len: new Grow(Float32Array, est),
      de: new Grow(Float32Array, est), acc: new Grow(Float32Array, est), wait: new Grow(Float32Array, est),
      line: new Grow(Uint32Array, est), hn: new Grow(Float32Array, est),
    };
    let n = 0;                                   // move count
    const config = {}; const layers = []; const events = []; const m73 = [];
    let estimate = 0, estimateSilent = 0;

    // machine state
    let x = 0, y = 0, z = 0, e = 0;              // logical (G92-adjusted) coordinates
    let ox = 0, oy = 0, oz = 0;                   // G92 offsets for xyz
    let absXYZ = true, absE = true, fmm = 3000 / 60; // feed in mm/s
    let accPrint = 0, accTravel = 0, accRetract = 0;  // filled from config after the scan
    let curFeat = 0, curTool = 0, curLayer = 0, curH = 0;
    // Slicer layer markers, when present, are the truth; otherwise layers are inferred from Z.
    let haveLayerComments = /^;\s*(LAYER_CHANGE|CHANGE_LAYER)\s*$/m.test(text.length > 4e6 ? text.substring(0, 4e6) : text);
    let lastExtrudeZ = -1e9, lastExtrudeMove = 0;
    if (haveLayerComments) layers.push({ z: 0, h: 0, first: 0, start: true });   // start G-code, before layer 1
    let pendingStop = false;                     // a blocking command happened since the last move
    /* Bambu AMS filament changes: `M620 S<n>A` … `M621 S<n>A` wraps one. The printer's own cut, unload and load happen inside the
       `T<n>` of it and have no moves in the file, so two zero-length waits are put there (their length is filled in from the
       machine_unload/load_filament_time of the config block, which sits at the end of the file). */
    const changes = [];
    let openChange = null;
    function closeChange() { if (openChange) { openChange.end = n; changes.push(openChange); openChange = null; } }
    // conditional blocks
    const flagChoices = opts.flags || {};
    const flagsFound = {};                       // name -> { name, label, value, fileDefault, count }
    const blockStack = [];                       // true = this block runs
    let judged = true, nextDefault = null, skipping = false, saved = null, g29Window = false, skippedMoves = 0;
    const isBambu = text.indexOf('M1002 ') >= 0 || text.indexOf('M622 ') >= 0;
    function judge(name) {
      let def = nextDefault != null ? nextDefault : (FLAG_INFO[name] && FLAG_INFO[name].def != null ? FLAG_INFO[name].def : true);
      if (FLAG_INFO[name] && FLAG_INFO[name].def != null) def = FLAG_INFO[name].def;
      const value = name in flagChoices ? !!flagChoices[name] : def;
      const f = flagsFound[name] || (flagsFound[name] = { name, label: flagLabel(name), value, fileDefault: def, count: 0 });
      f.count++;
      nextDefault = null; judged = value;
    }
    function updateSkipping() {
      const now = blockStack.some(b => !b);
      if (now && !skipping) {
        // entering a block the printer will not run: remember the real machine state
        saved = { x, y, z, e, ox, oy, oz, absXYZ, absE, fmm, accPrint, accTravel, accRetract, curFeat, curTool,
                  px: cur[0], py: cur[1], pz: cur[2] };
        pendingStop = true;
      } else if (!now && skipping && saved) {
        // leaving it: put the head back where it really is (a zero-time, undrawn hop)
        const hx = cur[0], hy = cur[1], hz = cur[2];
        if (hx !== saved.px || hy !== saved.py || hz !== saved.pz) {
          const L = Math.hypot(saved.px - hx, saved.py - hy, saved.pz - hz);
          skipping = true; push(saved.px, saved.py, saved.pz, FL_TRAVEL, 0, fmm, L, 0, lineNo);
        }
        ({ x, y, z, e, ox, oy, oz, absXYZ, absE, fmm, accPrint, accTravel, accRetract, curFeat, curTool } = saved);
        saved = null; pendingStop = true;
      }
      skipping = now;
    }
    function addEvent(ev) { if (!skipping) events.push(ev); }
    const machineCmd = {};                       // limits set by M201/M203/M205/SET_VELOCITY_LIMIT

    P.ensure(3); P.a[0] = 0; P.a[1] = 0; P.a[2] = 0;
    /* Where the head is, in double precision. The points array is Float32 (4 microns off at X=64..128 mm, 8 at 128..256), so a move
       measured against it from a point that is not exactly representable (X98.72) came out a few microns long: an unretract (`G1 E1`)
       after a travel there counted as an extrusion of "length" 0.000003, and was drawn as a disc as wide as three nozzles. */
    const cur = [0, 0, 0];
    let started = false;                         // first real XY position seen

    function push(nx, ny, nz, flags, dE, fcmd, length, waitS, lineNo) {
      if (n + 1 >= G.flags.a.length) for (const k in G) G[k].ensure(n + 2);
      P.ensure((n + 2) * 3);
      const p = (n + 1) * 3; P.a[p] = nx; P.a[p + 1] = ny; P.a[p + 2] = nz;
      cur[0] = nx; cur[1] = ny; cur[2] = nz;
      if (pendingStop) { flags |= FL_STOP; pendingStop = false; }
      if (skipping) { flags |= FL_SKIP; skippedMoves++; }
      G.flags.a[n] = flags; G.feat.a[n] = curFeat; G.layer.a[n] = curLayer < 0 ? 0 : curLayer;
      G.tool.a[n] = curTool; G.fcmd.a[n] = fcmd; G.len.a[n] = length; G.de.a[n] = dE;
      G.acc.a[n] = (flags & FL_EXTRUDE) ? accPrint : (flags & FL_EONLY) ? (accRetract || accPrint) : (accTravel || accPrint);
      G.wait.a[n] = waitS; G.line.a[n] = lineNo; G.hn.a[n] = curH;
      n++;
    }
    function startLayer(zv, hv) {
      curLayer = layers.length;
      layers.push({ z: zv, h: hv || 0, first: n });
    }
    function phys(i) { return cur[i]; }

    function linearMove(tx, ty, tz, dE, lineNo, arcFlag) {
      const cx = phys(0), cy = phys(1), cz = phys(2);
      const dx = tx - cx, dy = ty - cy, dz = tz - cz;
      const L = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (L < 1e-6) {
        if (Math.abs(dE) > 1e-7) push(cx, cy, cz, FL_EONLY, dE, fmm, Math.abs(dE), 0, lineNo);
        return;
      }
      let fl = (dE > 1e-7 && (dx * dx + dy * dy) > 1e-12) ? FL_EXTRUDE : FL_TRAVEL;
      if (arcFlag) fl |= FL_ARC;
      if (fl & FL_EXTRUDE) {
        // a layer is wherever extrusion happens at a new height, when the slicer gave us no markers
        if (!skipping) {
          if (!haveLayerComments && tz > lastExtrudeZ + 0.015) { startLayer(tz, layers.length ? tz - lastExtrudeZ : tz); }
          lastExtrudeZ = Math.max(lastExtrudeZ, tz); lastExtrudeMove = n + 1;
        }
      }
      push(tx, ty, tz, fl, dE, fmm, L, 0, lineNo);
    }

    let i = 0, lineNo = 0; const len = text.length;
    let nextReport = 200000;
    const word = { G: NaN, M: NaN, X: NaN, Y: NaN, Z: NaN, E: NaN, F: NaN, I: NaN, J: NaN, R: NaN, P: NaN, S: NaN, T: NaN, L: NaN };

    while (i < len) {
      let j = text.indexOf('\n', i); if (j < 0) j = len;
      lineNo++;
      let line = text.substring(i, j);
      i = j + 1;
      if (progress && i > nextReport) { nextReport += 200000; progress(i / len); }

      // ---- comments
      let c = line.indexOf(';');
      let comment = null;
      if (c >= 0) { comment = line.substring(c + 1); line = line.substring(0, c); }
      if (comment !== null) {
        const t = comment.trim();
        if (t.length) {
          let m;
          if ((m = /^TYPE:\s*(.+)$/.exec(t)) || (m = /^FEATURE:\s*(.+)$/.exec(t))) {
            curFeat = featureId(m[1]);
          } else if (t === 'LAYER_CHANGE' || t === 'CHANGE_LAYER') {
            if (!haveLayerComments) { haveLayerComments = true; }
            const lastL = layers[layers.length - 1];
            if (lastL && lastL.first === n) { lastL.z = phys(2); lastL.start = false; curLayer = layers.length - 1; }
            else startLayer(phys(2), 0);
          } else if ((m = /^(?:Z|Z_HEIGHT):\s*([\d.]+)/.exec(t))) {
            if (layers.length && haveLayerComments) layers[layers.length - 1].z = parseFloat(m[1]);
          } else if ((m = /^(?:HEIGHT|LAYER_HEIGHT):\s*([\d.]+)/.exec(t))) {
            curH = parseFloat(m[1]) || 0;
            if (layers.length && haveLayerComments) layers[layers.length - 1].h = curH;
          } else if ((m = /^estimated printing time \((normal|silent) mode\)\s*[=:]\s*(.+)$/i.exec(t))) {
            const d = parseDuration(m[2]);
            if (m[1].toLowerCase() === 'normal') { if (d) estimate = d; } else estimateSilent = d;
          } else if ((m = /^([A-Za-z][A-Za-z0-9_ ]*?)\s*[=:]\s*(.*)$/.exec(t))) {
            const key = m[1].trim().toLowerCase().replace(/\s+/g, '_');
            const val = m[2].trim();
            if (/^[a-z0-9_]+$/.test(key) && !(key in config)) config[key] = val;
            if (key === 'total_estimated_time' || key === 'estimated_printing_time_(normal_mode)' ||
                key === 'estimated_printing_time') { const d = parseDuration(val); if (d) estimate = d; }
            if (key === 'estimated_printing_time_(silent_mode)') estimateSilent = parseDuration(val);
            if (key === 'model_printing_time' && /total estimated time:\s*(.+)$/i.test(val)) {
              const d = parseDuration(/total estimated time:\s*(.+)$/i.exec(val)[1]); if (d) estimate = d;
            }
          } else if (t === 'FLUSH_START') { curFeat = 18; }
          else if (t === 'FLUSH_END') { curFeat = 17; }
        }
      }
      if (line.length === 0) continue;

      // ---- Klipper style commands
      const trimmed = line.trim();
      if (!trimmed) continue;
      const head = trimmed.charCodeAt(0);
      if (head !== 71 && head !== 77 && head !== 84 && head !== 103 && head !== 109 && head !== 116) { // not G/M/T
        const up = trimmed.toUpperCase();
        if (up.startsWith('SET_VELOCITY_LIMIT')) {
          let m;
          if ((m = /ACCEL=([\d.]+)/.exec(up))) { accPrint = accTravel = parseFloat(m[1]); }
          if ((m = /SQUARE_CORNER_VELOCITY=([\d.]+)/.exec(up))) machineCmd.scv = parseFloat(m[1]);
          if ((m = /\bVELOCITY=([\d.]+)/.exec(up))) machineCmd.vmax = parseFloat(m[1]);
        } else if (up.startsWith('PAUSE')) { addEvent({ move: n, kind: 'pause', label: 'Pause' }); pendingStop = true; }
        continue;
      }

      // ---- words
      for (const k in word) word[k] = NaN;
      let cmdLetter = '', cmdNum = NaN;
      const L = trimmed.length; let p = 0;
      while (p < L) {
        const ch = trimmed.charCodeAt(p);
        if (ch === 32 || ch === 9) { p++; continue; }
        const letter = String.fromCharCode(ch & ~32);
        p++;
        let q = p;
        while (q < L) { const d = trimmed.charCodeAt(q); if (d === 32 || d === 9) break; q++; }
        const v = parseFloat(trimmed.substring(p, q));
        if (!cmdLetter && (letter === 'G' || letter === 'M' || letter === 'T')) { cmdLetter = letter; cmdNum = v; }
        else if (letter in word) word[letter] = v;
        p = q;
      }

      if (cmdLetter === 'G') {
        const g = cmdNum;
        if (g === 0 || g === 1 || g === 2 || g === 3) {
          if (!isNaN(word.F) && word.F > 0) fmm = word.F / 60;
          let tx = x, ty = y, tz = z, te = e;
          if (!isNaN(word.X)) tx = absXYZ ? word.X : x + word.X;
          if (!isNaN(word.Y)) ty = absXYZ ? word.Y : y + word.Y;
          if (!isNaN(word.Z)) tz = absXYZ ? word.Z : z + word.Z;
          if (!isNaN(word.E)) te = absE ? word.E : e + word.E;
          const dE = te - e;
          if (!started && (!isNaN(word.X) || !isNaN(word.Y))) {
            // jump to the first commanded position instead of drawing a travel from 0,0
            started = true;
            P.a[n * 3] = tx + ox; P.a[n * 3 + 1] = ty + oy; P.a[n * 3 + 2] = tz + oz;
            cur[0] = tx + ox; cur[1] = ty + oy; cur[2] = tz + oz;
            x = tx; y = ty; z = tz; e = te;
            continue;
          }
          if (g === 2 || g === 3) {
            arcMove(g === 2, x, y, tx, ty, z, tz, dE, word.I, word.J, word.R, lineNo);
          } else {
            linearMove(tx + ox, ty + oy, tz + oz, dE, lineNo, false);
          }
          x = tx; y = ty; z = tz; e = te;
        } else if (g === 29 && isBambu && g29Window) {
          // bed leveling: no moves in the G-code; OrcaSlicer budgets 260 s for it on Bambu printers
          push(phys(0), phys(1), phys(2), FL_DWELL, 0, 0, 0, 260, lineNo);
          pendingStop = true;
        } else if (g === 4) {
          let s = 0;
          if (!isNaN(word.P)) s = word.P / 1000; else if (!isNaN(word.S)) s = word.S;
          if (s > 0) push(phys(0), phys(1), phys(2), FL_DWELL, 0, 0, 0, s, lineNo);
          pendingStop = true;
        } else if (g === 28) {
          // homing: the head goes somewhere we can't know; teleport, it is not printing anything
          if (isNaN(word.X) && isNaN(word.Y) && isNaN(word.Z)) { x = 0; y = 0; z = 0; }
          else { if (!isNaN(word.X)) x = 0; if (!isNaN(word.Y)) y = 0; if (!isNaN(word.Z)) z = 0; }
          ox = oy = oz = 0;
          pendingStop = true;
        } else if (g === 90) { absXYZ = true; absE = true; }
        else if (g === 91) { absXYZ = false; absE = false; }
        else if (g === 92) {
          if (!isNaN(word.E)) e = word.E;
          if (!isNaN(word.X)) { ox = phys(0) - word.X; x = word.X; }
          if (!isNaN(word.Y)) { oy = phys(1) - word.Y; y = word.Y; }
          if (!isNaN(word.Z)) { oz = phys(2) - word.Z; z = word.Z; }
          if (isNaN(word.E) && isNaN(word.X) && isNaN(word.Y) && isNaN(word.Z)) e = 0;
        }
      } else if (cmdLetter === 'M') {
        const mm = cmdNum;
        if (mm === 1002) {
          const m = /judge_flag\s+([A-Za-z0-9_]+)/.exec(trimmed);
          if (m) judge(m[1]);
          else if (/judge_last_extrude_cali_success/.test(trimmed)) judge('last_extrude_cali_success');
          continue;
        }
        if (mm === 622.1) { if (!isNaN(word.S)) nextDefault = word.S >= 0.5; continue; }
        if (mm === 622) {
          const want = !isNaN(word.J) ? word.J : !isNaN(word.S) ? word.S : 1;
          // J2 (the X2D's flags have three values: off, 1 and 2, each with a block of its own): the printer runs the J1 block or the J2 one,
          // never both, and the options say only on or off. On: the J1 block is timed (the J2 one is the same steps, done another way)
          const runs = want >= 1.5 ? false : judged === (want >= 0.5);
          blockStack.push(runs && !skipping);
          if (want >= 0.5) g29Window = true;       // OrcaSlicer times G29 only inside "M622 J1" blocks
          updateSkipping();
          continue;
        }
        if (mm === 623) { blockStack.pop(); g29Window = false; updateSkipping(); continue; }
        if (mm === 82) absE = true;
        else if (mm === 83) absE = false;
        else if (mm === 204) {
          if (!isNaN(word.S)) { accPrint = word.S; accTravel = word.S; }
          if (!isNaN(word.P)) accPrint = word.P;
          if (!isNaN(word.T)) accTravel = word.T;
          if (!isNaN(word.R)) accRetract = word.R;
        } else if (mm === 201) {
          machineCmd.ax = isNaN(word.X) ? machineCmd.ax : word.X; machineCmd.ay = isNaN(word.Y) ? machineCmd.ay : word.Y;
          machineCmd.az = isNaN(word.Z) ? machineCmd.az : word.Z; machineCmd.ae = isNaN(word.E) ? machineCmd.ae : word.E;
        } else if (mm === 203) {
          machineCmd.vx = isNaN(word.X) ? machineCmd.vx : word.X; machineCmd.vy = isNaN(word.Y) ? machineCmd.vy : word.Y;
          machineCmd.vz = isNaN(word.Z) ? machineCmd.vz : word.Z; machineCmd.ve = isNaN(word.E) ? machineCmd.ve : word.E;
        } else if (mm === 205) {
          machineCmd.jx = isNaN(word.X) ? machineCmd.jx : word.X; machineCmd.jy = isNaN(word.Y) ? machineCmd.jy : word.Y;
          machineCmd.jz = isNaN(word.Z) ? machineCmd.jz : word.Z; machineCmd.je = isNaN(word.E) ? machineCmd.je : word.E;
          // M205 J is junction deviation on Marlin 2
          if (!isNaN(word.J)) machineCmd.jd = word.J;
        } else if (mm === 73) {
          if (!isNaN(word.P)) m73.push({ move: n, p: word.P });
        } else if (mm === 400) {
          // Bambu: "M400 S3" / "M400 P500" waits; plain M400 just drains the queue
          let s = 0; if (!isNaN(word.S)) s = word.S; else if (!isNaN(word.P)) s = word.P / 1000;
          if (s > 0) push(phys(0), phys(1), phys(2), FL_DWELL, 0, 0, 0, s, lineNo);
          pendingStop = true;
        } else if (mm === 109 || mm === 190 || mm === 191) {
          addEvent({ move: n, kind: 'heat', label: (mm === 190 ? 'Wait for bed ' : 'Wait for nozzle ') + (isNaN(word.S) ? '' : word.S + '°C') });
          pendingStop = true;
        } else if (mm === 600 || mm === 601 || mm === 0 || mm === 1 || mm === 25 || mm === 226) {
          addEvent({ move: n, kind: 'pause', label: mm === 600 ? 'Filament change (M600)' : 'Pause' });
          pendingStop = true;
        } else if (mm === 620 && !isNaN(word.S)) {
          // Bambu AMS: "M620 S1A" announces a filament change to slot 1
          const slot = word.S;
          if (slot < 255) {
            addEvent({ move: n, kind: 'tool', label: 'Filament change → slot ' + (slot + 1), tool: slot });
            if (!skipping) { closeChange(); openChange = { start: n, slot, from: curTool, to: slot, unload: -1, load: -1, end: n, line: lineNo }; }
          }
          pendingStop = true;
        } else if (mm === 621 && !isNaN(word.S) && word.S < 255) {
          closeChange();                             // the end of the change; the printer returns to the print after it
          pendingStop = true;
        }
      } else if (cmdLetter === 'T') {
        if (!isNaN(cmdNum) && cmdNum < 255 && cmdNum >= 0) {
          if ((cmdNum | 0) !== curTool) {
            const prev = curTool;
            if (openChange && !skipping) {           // the printer cuts and unloads the old filament, then loads the new one
              openChange.unload = n; push(phys(0), phys(1), phys(2), FL_DWELL, 0, 0, 0, 0, lineNo);
              curTool = cmdNum | 0;
              openChange.load = n; push(phys(0), phys(1), phys(2), FL_DWELL, 0, 0, 0, 0, lineNo);
              openChange.from = prev; openChange.to = curTool;
            }
            curTool = cmdNum | 0;
            const last = events[events.length - 1];
            // Bambu announces the change with M620 first; don't list the same change twice
            if (!(last && last.kind === 'tool' && last.move >= lastExtrudeMove)) addEvent({ move: n, kind: 'tool', label: 'Tool ' + prev + ' → ' + curTool, tool: curTool });
            else last.tool = curTool;
          }
          pendingStop = true;
        }
      }
    }

    function arcMove(cw, sx, sy, ex, ey, sz, ez, dE, I, J, R, lineNo) {
      let cx, cy;
      if (!isNaN(I) || !isNaN(J)) { cx = sx + (isNaN(I) ? 0 : I); cy = sy + (isNaN(J) ? 0 : J); }
      else if (!isNaN(R)) {
        const dx = ex - sx, dy = ey - sy, d = Math.hypot(dx, dy);
        if (d < 1e-9) { linearMove(ex + ox, ey + oy, ez + oz, dE, lineNo, false); return; }
        let h = Math.sqrt(Math.max(0, R * R - d * d / 4));
        if ((R < 0) !== !cw) h = -h;            // standard G-code R sign convention
        cx = sx + dx / 2 - h * dy / d; cy = sy + dy / 2 + h * dx / d;
      } else { linearMove(ex + ox, ey + oy, ez + oz, dE, lineNo, false); return; }
      const r = Math.hypot(sx - cx, sy - cy);
      let a0 = Math.atan2(sy - cy, sx - cx), a1 = Math.atan2(ey - cy, ex - cx);
      let sweep = a1 - a0;
      if (cw) { if (sweep >= -1e-9) sweep -= 2 * Math.PI; } else { if (sweep <= 1e-9) sweep += 2 * Math.PI; }
      const arcLen = Math.abs(sweep) * r;
      const segs = Math.max(1, Math.min(256, Math.ceil(Math.max(arcLen / 0.5, Math.abs(sweep) / (Math.PI / 24)))));
      for (let k = 1; k <= segs; k++) {
        const f = k / segs, a = a0 + sweep * f;
        const px = k === segs ? ex : cx + r * Math.cos(a);
        const py = k === segs ? ey : cy + r * Math.sin(a);
        linearMove(px + ox, py + oy, sz + (ez - sz) * f + oz, dE / segs, lineNo, true);
      }
    }

    if (progress) progress(1);
    if (!layers.length) layers.push({ z: 0, h: 0, first: 0 });

    while (blockStack.length) blockStack.pop();
    if (skipping) updateSkipping();
    closeChange();
    {   // the printer's own cut/unload and load: as long as the slicer books for them (machine_unload/load_filament_time, in the config block)
        const unloadS = parseFloat(config.machine_unload_filament_time) || 0, loadS = parseFloat(config.machine_load_filament_time) || 0;
        nozzleSwitches(changes, config, events);
        for (const c of changes) {
            if (c.kind === 'nozzle') {                      // a nozzle switch: no filament is cut, unloaded or loaded; the switch takes machine_tool_change_time
              if (c.load >= 0) G.wait.a[c.load] = parseFloat(config.machine_tool_change_time) || 0;
              continue;
            }
            if (c.unload >= 0) G.wait.a[c.unload] = unloadS;
            if (c.load >= 0) G.wait.a[c.load] = loadS;
        }
    }
    const job = {
      moves: n, pts: P.out((n + 1) * 3),
      flags: G.flags.out(n), feat: G.feat.out(n), layer: G.layer.out(n), tool: G.tool.out(n),
      fcmd: G.fcmd.out(n), len: G.len.out(n), de: G.de.out(n), acc: G.acc.out(n), wait: G.wait.out(n),
      line: G.line.out(n), hnom: G.hn.out(n), layers, events, m73, config, estimate, estimateSilent, lines: lineNo,
    };
    // drop empty layers produced by consecutive markers
    job.machine = resolveMachine(config, machineCmd);
    // moves were tagged with accel values known at parse time; 0 means "not set yet": fill defaults
    const m = job.machine;
    for (let k = 0; k < n; k++) {
      if (!(job.acc[k] > 0)) {
        const f = job.flags[k];
        job.acc[k] = (f & FL_EXTRUDE) ? m.accDefault : (f & FL_EONLY) ? m.accRetract : m.accTravel;
      }
    }
    job.flagsFound = Object.values(flagsFound);
    job.skippedMoves = skippedMoves;
    job.bed = resolveBed(job);
    computeBeads(job);
    markChanges(job, changes);
    return job;
  }

  /* ---------------------------------------------------------------- filament changes
     A Bambu AMS change (`M620 S<n>A` … `M621 S<n>A`) is a run of moves in the file: lift, travel to the cutter, [the
     printer cuts, unloads and loads: two waits put in by the parser], travel to the purge spot, flush, wipe. Every
     move of it and of the travel back to the print gets a phase, so the viewer can say what the printer is doing:
       PH_PREP    lift, retract, drive to the cutter (the cut itself is a stroke of the toolhead against it)
       PH_UNLOAD  the old filament is pulled back          PH_LOAD  the new filament is fed in (and the head drives to the purge spot)
       PH_FLUSH   the old colour is pushed out (the FLUSH_START..FLUSH_END extrusions)
       PH_WIPE    retract, shake the nozzle clean          PH_RETURN  the drive back to the print, up to its first extrusion
     job.changes = [{ start, end, ret, from, to, unload, load, t0, t1, segs: [{ph, t0, t1}] }] (times are filled by applyTiming). */
  const PH_NONE = 0, PH_PREP = 1, PH_UNLOAD = 2, PH_LOAD = 3, PH_FLUSH = 4, PH_WIPE = 5, PH_RETURN = 6, PH_NOZZLE = 7;
  const CHANGE_PHASES = ['', 'Cutting the filament', 'Unloading the old filament', 'Loading the new filament', 'Flushing the old colour out',
                         'Wiping the nozzle', 'Returning to the print', 'Switching nozzles'];
  const FEAT_FLUSH = 18;
  function markChanges(job, changes) {
    const n = job.moves, F = job.flags, phase = new Uint8Array(n);
    job.phase = phase;
    // the block at the start of a print only loads the first filament (nothing is swapped or flushed): not a change
    job.changes = changes = changes.filter((c) => {
      c.flushA = c.flushB = -1;
      for (let k = c.start; k < c.end; k++) if (job.feat[k] === FEAT_FLUSH && (F[k] & FL_EONLY) && !(F[k] & FL_SKIP)) { if (c.flushA < 0) c.flushA = k; c.flushB = k; }
      return c.unload >= 0 || c.flushA >= 0;
    });
    for (const c of changes) {
      const fa = c.flushA, fb = c.flushB;
      let ret = c.end, left = 400;
      while (ret < n && left-- > 0 && !((F[ret] & FL_EXTRUDE) && !(F[ret] & FL_SKIP))) ret++;
      c.ret = ret;
      for (let k = c.start; k < c.end; k++) {
        let ph;
        if (c.kind === 'nozzle') ph = PH_NOZZLE;
        else if (c.unload >= 0 && k < c.unload) ph = PH_PREP;
        else if (k === c.unload) ph = PH_UNLOAD;
        else if (c.load >= 0 && k >= c.load && (fa < 0 || k < fa)) ph = PH_LOAD;
        else if (fa >= 0 && k < fa) ph = c.unload >= 0 ? PH_LOAD : PH_PREP;
        else if (fa >= 0 && k <= fb) ph = PH_FLUSH;
        else ph = fa >= 0 || c.unload >= 0 ? PH_WIPE : PH_PREP;
        phase[k] = ph;
      }
      for (let k = c.end; k < ret; k++) phase[k] = PH_RETURN;
    }
    return job;
  }

  /* A two-nozzle printer (X2D, H2D) holds a filament in each nozzle: filament_map says which nozzle each filament prints from (1 the left,
     2 the right: the start G-code heats nozzle T{filament_map % 2}, and T0 is the right one). A tool change to the other nozzle, when that nozzle holds the filament wanted, is a nozzle switch: nothing is cut, unloaded,
     loaded or flushed. Otherwise it is a filament change (into the nozzle the new filament prints from). A nozzle that only one filament prints
     from holds it from the start; the nozzle that starts the print holds the first filament. Marks each change { kind: 'nozzle' | 'filament',
     sides: [from, to] } and relabels its event. */
  const NOZZLE_SIDES = { 1: 'left', 2: 'right' };
  function nozzleSwitches(changes, config, events) {
    const map = String(config.filament_map == null ? '' : config.filament_map).replace(/[\[\]\s"]/g, '').split(/[;,]/).map((v) => parseInt(v, 10));
    const used = new Set(map.filter((v) => v > 0));
    if (used.size < 2) return;
    const nozOf = (f) => (map[f] > 0 ? map[f] : 0), loaded = {};
    for (const nz of used) { const fs = map.map((v, i) => (v === nz ? i : -1)).filter((i) => i >= 0); if (fs.length === 1) loaded[nz] = fs[0]; }
    const real = changes.filter((c) => c.from !== c.to);
    if (real.length && nozOf(real[0].from)) loaded[nozOf(real[0].from)] = real[0].from;
    for (const c of real) {
      const a = nozOf(c.from), b = nozOf(c.to);
      c.sides = [NOZZLE_SIDES[a] || '?', NOZZLE_SIDES[b] || '?'];
      c.kind = a && b && a !== b && loaded[b] === c.to ? 'nozzle' : 'filament';
      if (b) loaded[b] = c.to;
      if (c.kind === 'nozzle') {
        const ev = events.find((e) => e.kind === 'tool' && e.move === c.start);
        if (ev) ev.label = 'Nozzle switch \u2192 ' + c.sides[1] + ' (filament ' + (c.to + 1) + ')';
      }
    }
  }
  /* times of the changes, from the move times (called by applyTiming): [t0, t1] of the whole change, and its phases in order */
  function timeChanges(job) {
    if (!job.changes || !job.changes.length) return;
    const n = job.moves, T = job.t0, D = job.dur, ph = job.phase;
    for (const c of job.changes) {
      c.t0 = c.start < n ? T[c.start] : job.total;
      c.t1 = c.ret < n ? T[c.ret] : job.total;
      const segs = [];
      for (let k = c.start; k < c.ret && k < n; k++) {
        const p = ph[k], a = T[k], b = a + D[k];
        if (!(b > a)) continue;
        const last = segs[segs.length - 1];
        if (last && last.ph === p) last.t1 = b; else segs.push({ ph: p, t0: a, t1: b });
      }
      c.segs = segs;
    }
  }
  /* the change that playback time t falls into (its [t0, t1)), or null */
  function changeAt(job, t) {
    const cs = job.changes;
    if (!cs || !cs.length) return null;
    for (let i = 0; i < cs.length; i++) if (t >= cs[i].t0 && t < cs[i].t1) return cs[i];
    return null;
  }

  /* ---------------------------------------------------------------- line cross-section
     What each extrusion actually lays down, from the G-code alone. The cross-section area is exact:
     A = filament fed × filament area ÷ path length. The line height is the gap between the nozzle
     and the surface below: the slicer's nominal height (HEIGHT tag) plus how far this move sits above
     or below the layer's Z. That is what Z contouring (z = layer Z + z_diff, E × (h + z_diff) / h) and
     scarf seams (Z and E ramping up together) change. The width then follows from OrcaSlicer's own
     rounded-rectangle model, A = h × (w − h × (1 − π/4)), so normal lines come out at the slicer's
     line width and ramps keep their width while getting thinner. */
  const BEAD_K = 1 - Math.PI / 4;
  function computeBeads(job) {
    const n = job.moves, F = job.flags, P = job.pts, L = job.layers, m = job.machine;
    const fa = Math.PI * Math.pow((m.filamentDiameter || 1.75) / 2, 2);
    const noz = m.nozzle || 0.4;
    const spiral = /^(1|true)$/i.test(String(first(job.config.spiral_mode, 0)));
    const W = new Float32Array(n), H = new Float32Array(n);
    const isExt = (k) => (F[k] & FL_EXTRUDE) && !(F[k] & FL_SKIP) && job.len[k] > 0 && job.de[k] > 0;
    const nominal = (k) => {
      const li = job.layer[k], lay = L[li] || L[0];
      let hn = job.hnom[k] || lay.h;
      if (!(hn > 0)) {
        const prev = li > 0 ? L[li - 1] : null;
        hn = prev && lay.z > prev.z ? lay.z - prev.z : (lay.z > 0 && lay.z < noz ? lay.z : noz / 2);
      }
      return hn;
    };
    const near = noz * 0.3, CELL = 1;
    for (let li = 0; li < L.length; li++) {
      const a = L[li].first, b = li + 1 < L.length ? L[li + 1].first : n;
      const lay = L[li], useZ = !spiral && lay.z > 0;
      // segments laid below the layer's Z (scarf starts, Z-contoured lines), hashed by position:
      // a later line on top of one of them (the scarf's closing overlap) rests on it, not on the layer below
      let grid = null;
      for (let k = a; k < b; k++) {
        if (!isExt(k)) continue;
        const hn = nominal(k);
        let base = useZ ? lay.z - hn : null;
        // OrcaSlicer sizes each line's flow from its end point (z and ratios at line.b), so do the same
        const zm = P[k * 3 + 5];
        if (grid && useZ) {
          const mx = P[k * 3 + 3], my = P[k * 3 + 4];
          const cx = Math.floor(mx / CELL), cy = Math.floor(my / CELL);
          for (let gx = cx - 1; gx <= cx + 1; gx++) for (let gy = cy - 1; gy <= cy + 1; gy++) {
            const list = grid.get(gx * 65536 + gy); if (!list) continue;
            for (const j of list) {
              const ax = P[j * 3], ay = P[j * 3 + 1], bx = P[j * 3 + 3], by = P[j * 3 + 4];
              const dx = bx - ax, dy = by - ay, d2 = dx * dx + dy * dy;
              const t = d2 > 0 ? Math.min(1, Math.max(0, ((mx - ax) * dx + (my - ay) * dy) / d2)) : 0;
              const ex = ax + dx * t - mx, ey = ay + dy * t - my;
              if (ex * ex + ey * ey > near * near) continue;
              const top = P[j * 3 + 2] + (P[j * 3 + 5] - P[j * 3 + 2]) * t;
              if (top < zm - 0.005 && top > base) base = top;
            }
          }
        }
        let h = useZ ? zm - base : hn;
        h = Math.min(Math.max(h, 0.005), hn * 1.5, noz * 1.5);
        const A = job.de[k] * fa / job.len[k];
        W[k] = Math.min(Math.max(A / h + h * BEAD_K, 0.05), noz * 3);
        H[k] = h;
        if (useZ && zm < lay.z - 0.01) {
          if (!grid) grid = new Map();
          const x0 = Math.floor(Math.min(P[k * 3], P[k * 3 + 3]) / CELL), x1 = Math.floor(Math.max(P[k * 3], P[k * 3 + 3]) / CELL);
          const y0 = Math.floor(Math.min(P[k * 3 + 1], P[k * 3 + 4]) / CELL), y1 = Math.floor(Math.max(P[k * 3 + 1], P[k * 3 + 4]) / CELL);
          if ((x1 - x0 + 1) * (y1 - y0 + 1) <= 64)
            for (let gx = x0; gx <= x1; gx++) for (let gy = y0; gy <= y1; gy++) {
              const key = gx * 65536 + gy; let list = grid.get(key); if (!list) grid.set(key, list = []); list.push(k);
            }
        }
      }
    }
    job.beadW = W; job.beadH = H;
  }

  /* ---------------------------------------------------------------- machine & bed */
  function resolveMachine(cfg, cmd) {
    const g = (k, d) => first(cfg[k], d);
    const flavor = String(cfg.gcode_flavor || '').toLowerCase();
    const m = {
      vx: cmd.vx || g('machine_max_speed_x', 500), vy: cmd.vy || g('machine_max_speed_y', 500),
      vz: cmd.vz || g('machine_max_speed_z', 20), ve: cmd.ve || g('machine_max_speed_e', 60),
      ax: cmd.ax || g('machine_max_acceleration_x', 20000), ay: cmd.ay || g('machine_max_acceleration_y', 20000),
      az: cmd.az || g('machine_max_acceleration_z', 500), ae: cmd.ae || g('machine_max_acceleration_e', 5000),
      jx: cmd.jx || g('machine_max_jerk_x', 9), jy: cmd.jy || g('machine_max_jerk_y', 9),
      jz: cmd.jz || g('machine_max_jerk_z', 3), je: cmd.je || g('machine_max_jerk_e', 2.5),
      accDefault: g('default_acceleration', 0) || g('machine_max_acceleration_extruding', 5000),
      accTravel: g('travel_acceleration', 0) || g('machine_max_acceleration_travel', 0) || g('default_acceleration', 0) || 5000,
      accRetract: g('machine_max_acceleration_retracting', 0) || 3000,
      flavor,
      jd: 0, mode: 'jerk',
      filamentDiameter: g('filament_diameter', 1.75),
      nozzle: g('nozzle_diameter', 0.4),
    };
    if (cmd.vmax) { m.vx = Math.min(m.vx, cmd.vmax); m.vy = Math.min(m.vy, cmd.vmax); }
    if (flavor === 'klipper' || cmd.scv) {
      const scv = cmd.scv || 5;
      m.mode = 'jd'; m.scv = scv;          // junction deviation is derived per-move from the accel
    } else if ((cmd.jd || g('machine_max_junction_deviation', 0)) > 0) {
      m.mode = 'jd'; m.jd = cmd.jd || g('machine_max_junction_deviation', 0.013);
    }
    return m;
  }

  function resolveBed(job) {
    const cfg = job.config;
    let poly = null;
    const area = cfg.printable_area || cfg.bed_shape;
    if (area) {
      const pts = String(area).replace(/[\[\]"']/g, '').split(',').map(s => s.trim().split('x').map(parseFloat))
        .filter(p => p.length === 2 && isFinite(p[0]) && isFinite(p[1]));
      if (pts.length >= 3) poly = pts;
    }
    // Bounding boxes of the extrusions: of everything (the bed when the G-code does not say its size) and of the print itself (model: what the
    // camera frames and keeps clear of the camera picture). The print's box leaves out the start G-code: an A1 draws a purge line along the
    // front edge of the bed before the print, which made the box reach the front of the bed, so the views were centred in front of the print
    // and the print was moved far over to make room for the picture (Matt, 15 Dec: only the A1's view shifted). (All of it when nothing else is drawn.)
    const P = job.pts, F = job.flags, L = job.layers || [];
    const body = L.length && L[0].start ? L.find((l) => !l.start) : null;
    const boxOf = (k0) => {
      const b = { minX: 1e9, minY: 1e9, minZ: 1e9, maxX: -1e9, maxY: -1e9, maxZ: -1e9 };
      for (let k = k0; k < job.moves; k++) {
        if (!(F[k] & FL_EXTRUDE) || (F[k] & FL_SKIP)) continue;
        for (const q of [k, k + 1]) {
          const xx = P[q * 3], yy = P[q * 3 + 1], zz = P[q * 3 + 2];
          if (xx < b.minX) b.minX = xx; if (xx > b.maxX) b.maxX = xx;
          if (yy < b.minY) b.minY = yy; if (yy > b.maxY) b.maxY = yy;
          if (zz < b.minZ) b.minZ = zz; if (zz > b.maxZ) b.maxZ = zz;
        }
      }
      return b.minX > b.maxX ? null : b;
    };
    const all = boxOf(0) || { minX: 0, minY: 0, minZ: 0, maxX: 100, maxY: 100, maxZ: 1 };
    const { minX, minY, minZ, maxX, maxY, maxZ } = (body && body.first > 0 && boxOf(body.first)) || all;
    if (!poly) {
      const pad = 10;
      poly = [[Math.floor(all.minX - pad), Math.floor(all.minY - pad)], [Math.ceil(all.maxX + pad), Math.floor(all.minY - pad)],
              [Math.ceil(all.maxX + pad), Math.ceil(all.maxY + pad)], [Math.floor(all.minX - pad), Math.ceil(all.maxY + pad)]];
    }
    let bx0 = 1e9, by0 = 1e9, bx1 = -1e9, by1 = -1e9;
    for (const p of poly) { bx0 = Math.min(bx0, p[0]); by0 = Math.min(by0, p[1]); bx1 = Math.max(bx1, p[0]); by1 = Math.max(by1, p[1]); }
    const structure = String(cfg.printer_structure || '').toLowerCase();
    return {
      poly, x0: bx0, y0: by0, x1: bx1, y1: by1, height: first(cfg.printable_height, Math.max(maxZ + 10, 100)),
      model: { minX, minY, minZ, maxX, maxY, maxZ },
      structure,
      bedSlinger: structure === 'i3',
    };
  }

  /* ---------------------------------------------------------------- planner */
  function planJob(job, opts) {
    opts = opts || {};
    const n = job.moves, P = job.pts, F = job.flags, m = job.machine;
    const vnom = new Float32Array(n), acc = new Float32Array(n);
    const ux = new Float32Array(n), uy = new Float32Array(n), uz = new Float32Array(n), ue = new Float32Array(n);
    const jl = new Float32Array(n);                 // max entry speed (junction limit)
    const safe = new Float32Array(n);               // speed allowed when starting/stopping from standstill
    const vi = new Float32Array(n), vf = new Float32Array(n), vp = new Float32Array(n);
    const dur = new Float32Array(n);
    const INF = 1e9;

    for (let k = 0; k < n; k++) {
      const L = job.len[k];
      if ((F[k] & FL_DWELL) || L <= 0) { vnom[k] = 0; continue; }
      let dx, dy, dz, de = job.de[k];
      if (F[k] & FL_EONLY) { dx = dy = dz = 0; }
      else { dx = P[k * 3 + 3] - P[k * 3]; dy = P[k * 3 + 4] - P[k * 3 + 1]; dz = P[k * 3 + 5] - P[k * 3 + 2]; }
      const inv = 1 / L;
      ux[k] = dx * inv; uy[k] = dy * inv; uz[k] = dz * inv; ue[k] = de * inv;
      let v = job.fcmd[k] > 0 ? job.fcmd[k] : 50;
      const lim = (vmax, u) => (Math.abs(u) > 1e-9 ? vmax / Math.abs(u) : INF);
      v = Math.min(v, lim(m.vx, ux[k]), lim(m.vy, uy[k]), lim(m.vz, uz[k]), lim(m.ve, ue[k]));
      let a = job.acc[k] > 0 ? job.acc[k] : 1000;
      a = Math.min(a, lim(m.ax, ux[k]), lim(m.ay, uy[k]), lim(m.az, uz[k]), lim(m.ae, ue[k]));
      vnom[k] = v; acc[k] = a;
      let s = v;
      s = Math.min(s, lim(m.jx, ux[k]), lim(m.jy, uy[k]), lim(m.jz, uz[k]), lim(m.je, ue[k]));
      safe[k] = Math.max(0, s);
    }

    // junction limits
    let prev = -1;
    for (let k = 0; k < n; k++) {
      if (vnom[k] <= 0) { prev = -1; continue; }
      if (prev < 0 || (F[k] & FL_STOP) || ((F[k] ^ F[prev]) & FL_EONLY)) { jl[k] = safe[k]; prev = k; continue; }
      const vmax = Math.min(vnom[prev], vnom[k]);
      let vj;
      if (m.mode === 'jd') {
        // junction deviation: v^2 = a * jd * sin(θ/2) / (1 - sin(θ/2)), θ the angle between directions
        const cos = -(ux[prev] * ux[k] + uy[prev] * uy[k] + uz[prev] * uz[k]);
        if (cos > 0.999999) vj = Math.min(safe[k], safe[prev]);       // full reversal
        else if (cos < -0.999999) vj = vmax;                           // straight
        else {
          const sinHalf = Math.sqrt(0.5 * (1 - cos));
          const a = Math.min(acc[prev], acc[k]);
          const jd = m.jd > 0 ? m.jd : (m.scv * m.scv * (Math.SQRT2 - 1)) / a;
          vj = Math.sqrt(a * jd * sinHalf / (1 - sinHalf));
        }
      } else {
        // classic jerk: the per-axis velocity step at the corner may not exceed the jerk limit
        vj = vmax;
        const chk = (d, j) => { const ad = Math.abs(d); if (ad > 1e-9) vj = Math.min(vj, j / ad); };
        chk(ux[prev] - ux[k], m.jx); chk(uy[prev] - uy[k], m.jy); chk(uz[prev] - uz[k], m.jz);
        chk(ue[prev] - ue[k], m.je);
        vj = Math.max(vj, Math.min(safe[prev], safe[k]));
      }
      jl[k] = Math.min(vj, vmax);
      prev = k;
    }

    // exit limit of a move: entry of the next moving move, or the standstill speed before a stop
    const exitMax = new Float32Array(n);
    for (let k = 0; k < n; k++) {
      if (vnom[k] <= 0) continue;
      const nx = k + 1;
      if (nx >= n || vnom[nx] <= 0 || (F[nx] & FL_STOP) || ((F[k] ^ F[nx]) & FL_EONLY)) exitMax[k] = safe[k];
      else exitMax[k] = INF;
    }
    // backward pass
    let nextEntry = 0;
    for (let k = n - 1; k >= 0; k--) {
      if (vnom[k] <= 0) { nextEntry = 0; continue; }
      const ex = exitMax[k] < INF ? exitMax[k] : nextEntry;
      vf[k] = ex;
      const e = Math.min(jl[k], Math.sqrt(ex * ex + 2 * acc[k] * job.len[k]));
      vi[k] = e;
      nextEntry = e;
    }
    // forward pass
    for (let k = 0; k < n; k++) {
      if (vnom[k] <= 0) continue;
      const reach = Math.sqrt(vi[k] * vi[k] + 2 * acc[k] * job.len[k]);
      if (vf[k] > reach) vf[k] = reach;
      if (k + 1 < n && vnom[k + 1] > 0 && exitMax[k] >= INF) {
        if (vi[k + 1] > vf[k]) vi[k + 1] = vf[k];
        else vf[k] = vi[k + 1];
      }
    }
    // trapezoids
    let t = 0; const t0 = new Float64Array(n);
    for (let k = 0; k < n; k++) {
      t0[k] = t;
      if (F[k] & FL_DWELL) { dur[k] = job.wait[k]; t += dur[k]; continue; }
      const L = job.len[k];
      if (vnom[k] <= 0 || L <= 0) { dur[k] = 0; continue; }
      const a = acc[k], v0 = Math.min(vi[k], vnom[k]), v1 = Math.min(vf[k], vnom[k]);
      vi[k] = v0; vf[k] = v1;
      let vpk = vnom[k];
      let da = (vpk * vpk - v0 * v0) / (2 * a), dd = (vpk * vpk - v1 * v1) / (2 * a);
      if (da + dd > L) {
        vpk = Math.sqrt(Math.max(0, (2 * a * L + v0 * v0 + v1 * v1) / 2));
        vpk = Math.max(vpk, v0, v1);
        da = Math.max(0, (vpk * vpk - v0 * v0) / (2 * a)); dd = Math.max(0, L - da);
      }
      vp[k] = vpk;
      const ta = (vpk - v0) / a, td = (vpk - v1) / a;
      const tc = Math.max(0, L - da - dd) / vpk;
      dur[k] = Math.max(1e-6, ta + tc + td);
      t += dur[k];
    }
    job.vi = vi; job.vf = vf; job.vp = vp; job.ac = acc; job.vnom = vnom;
    job.plannerT0 = t0; job.plannerDur = dur; job.plannerTotal = t;
    applyTiming(job, opts.align !== false);
    return job;
  }

  /* Map planner time onto the slicer's estimate using its M73 progress markers, piecewise linearly.
     The slicer simulates the firmware more faithfully than any viewer can, so when it left markers
     we trust its clock and only use our planner for what happens *between* the markers. */
  function applyTiming(job, align) {
    const n = job.moves, t0p = job.plannerT0, dp = job.plannerDur, F = job.flags;
    /* Each stretch between two markers is fitted on its own: its motion is scaled so the stretch
       lasts what the slicer says, while fixed waits (G4, M400 S/P, the G29 budget) keep their length.
       Markers that don't leave room for a stretch's fixed waits (the slicer books a wait a few moves
       away from where it sits in the file, e.g. the 260 s for G29 lands on the moves before it)
       are dropped, merging that stretch with the previous one, so a mismatch stays local. */
    const isFixed = (k) => (F[k] & FL_DWELL) !== 0;
    // a wait in a block the printer skips (FL_SKIP) is in the slicer's estimate or not, depending on the slicer and the block: Bambu Studio times
    // the A1's skipped bed leveling, OrcaSlicer leaves out the X2D's air purification at the end (two 3-minute waits after its last marker).
    // A stretch with room for such waits has them; one without does not, rather than taking the room from the stretches before it
    const skipWait = (k) => (F[k] & FL_DWELL) !== 0 && (F[k] & FL_SKIP) !== 0;
    // per-stretch planner motion and fixed time (tight: the stretch has no room for the skipped blocks' waits, which are then left out)
    const sums = (a, b, tight) => {
      let m = 0, f = 0, fs = 0;
      for (let k = a; k < b; k++) { if (skipWait(k)) fs += dp[k]; else if (isFixed(k)) f += dp[k]; else m += dp[k]; }
      if (tight === undefined) return [m, f + fs];
      return [m, f + (tight ? 0 : fs)];
    };
    const tightAt = (a, b, span) => { const [m, f] = sums(a, b, false); return span < f - 1e-6 || (m > 0 && span <= f + 1e-6); };
    const t0 = new Float64Array(n), dur = new Float32Array(n);
    // knots: [move index, slicer time at that move]
    let knots = null;
    if (align && job.estimate > 0 && job.m73.length >= 3 && n > 0) {
      knots = [[0, 0]];
      let lastP = -1;
      for (const mk of job.m73) {
        if (mk.p <= lastP || mk.p <= 0 || mk.p >= 100) continue;
        const k = Math.min(mk.move, n), tb = job.estimate * mk.p / 100;
        if (k <= knots[knots.length - 1][0]) continue;
        knots.push([k, tb]); lastP = mk.p;
      }
      if (knots[knots.length - 1][0] < n) knots.push([n, job.estimate]);
      else knots[knots.length - 1][1] = Math.max(knots[knots.length - 1][1], job.estimate);
      let changed = true;
      while (changed && knots.length > 2) {
        changed = false;
        for (let i = 1; i < knots.length; i++) {
          const [a, ta] = knots[i - 1], [b, tb] = knots[i];
          const [m, f] = sums(a, b, tightAt(a, b, tb - ta));
          if (b >= n && i > 1) continue;                  // (the stretch after the last marker: see below)
          if (tb - ta < f - 1e-6 || (m > 0 && tb - ta <= f + 1e-6)) {
            // not enough slicer time for this stretch's waits: the slicer booked them earlier, so
            // merge with the stretch before (drop the knot at its start); the first stretch merges forward
            knots.splice(i > 1 ? i - 1 : (knots.length > 2 ? 1 : i), 1);
            changed = true; break;
          }
        }
      }
      const fixedTotal = sums(0, n)[1], motionTotal = job.plannerTotal - fixedTotal;
      const ratio = (job.estimate - fixedTotal) / Math.max(1e-9, motionTotal);
      // wildly different totals mean the markers belong to some other clock (e.g. silent mode)
      if (knots.length < 4 || !(motionTotal > 0) || ratio < 0.3 || ratio > 3) knots = null;
    }
    if (!knots) {
      t0.set(t0p); dur.set(dp);
      job.total = job.plannerTotal; job.aligned = false;
    } else {
      let t = 0;
      for (let i = 1; i < knots.length; i++) {
        const [a, ta] = knots[i - 1], [b, tb] = knots[i];
        let span = Math.max(0, tb - ta);
        const tight = tightAt(a, b, span);
        const [m, f] = sums(a, b, tight);
        // after the last marker, waits the slicer left out of its estimate (the X2D's air purification when it is on): they take their own
        // time, after the estimate, and the moves there their planner time, instead of squeezing the stretches before
        if (b >= n && i > 1 && (span < f - 1e-6 || (m > 0 && span <= f + 1e-6))) span = f + m;
        // motion gets what is left after the waits; a stretch of waits only is scaled as a whole
        const ms = m > 0 ? Math.max(0, span - f) / m : 0;
        const fs = m > 0 ? (span >= f ? 1 : span / Math.max(f, 1e-9)) : (f > 0 ? span / f : 1);
        for (let k = a; k < b; k++) {
          t0[k] = t;
          dur[k] = dp[k] * (isFixed(k) ? fs : ms);            // (a skipped block's wait is taken out below)
          t += dur[k];
        }
      }
      job.total = t; job.aligned = true;
    }
    // blocks the printer won't run still count toward the slicer's estimate (it times every line),
    // so they are aligned like everything else and only then taken out of the clock
    if (job.skippedMoves) {
      let t = 0;
      for (let k = 0; k < n; k++) {
        if (job.flags[k] & FL_SKIP) dur[k] = 0;
        t0[k] = t; t += dur[k];
      }
      job.total = t;
    }
    job.baseT0 = t0; job.baseDur = dur; job.baseTotal = job.total; job._tm = null; job.speedBase = 1; job.learned = null;       // the plan's own times: a model (applyLearned) starts from these
    setTimes(job, t0, dur);
  }
  /* put these move times on the job: the layers' and the filament changes' times follow */
  function setTimes(job, t0, dur) {
    const n = job.moves;
    job.t0 = t0; job.dur = dur;
    for (let L = 0; L < job.layers.length; L++) {
      const a = job.layers[L].first, b = L + 1 < job.layers.length ? job.layers[L + 1].first : n;
      job.layers[L].t0 = a < n ? t0[a] : job.total;
      job.layers[L].t1 = b < n ? t0[b] : job.total;
    }
    timeChanges(job);
  }

  /* index of the move active at time t (binary search on t0) */
  function moveAt(job, t) {
    const T = job.t0; let lo = 0, hi = job.moves - 1;
    if (hi < 0) return 0;
    if (t <= T[0]) return 0;
    if (t >= T[hi]) return hi;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (T[mid] <= t) lo = mid; else hi = mid - 1; }
    return lo;
  }

  /* position along move k (0..L) and instantaneous speed, given time t inside it */
  function stateIn(job, k, t) {
    const L = job.len[k];
    const D = job.dur[k], Dp = job.plannerDur[k];
    if (!(D > 0) || !(Dp > 0) || !(L > 0) || (job.flags[k] & FL_DWELL)) return { frac: t >= job.t0[k] + D ? 1 : 0, v: 0 };
    let tau = (t - job.t0[k]) / D * Dp;                // planner-time inside the move
    if (tau < 0) tau = 0; if (tau > Dp) tau = Dp;
    const a = job.ac[k], v0 = job.vi[k], v1 = job.vf[k], vpk = job.vp[k];
    const ta = (vpk - v0) / a, td = (vpk - v1) / a, tc = Math.max(0, Dp - ta - td);
    let s, v;
    if (tau < ta) { s = v0 * tau + 0.5 * a * tau * tau; v = v0 + a * tau; }
    else if (tau < ta + tc) { const da = v0 * ta + 0.5 * a * ta * ta; s = da + vpk * (tau - ta); v = vpk; }
    else {
      const da = v0 * ta + 0.5 * a * ta * ta, dc = vpk * tc, u = tau - ta - tc;
      s = da + dc + vpk * u - 0.5 * a * u * u; v = vpk - a * u;
    }
    return { frac: Math.max(0, Math.min(1, s / L)), v: Math.max(0, v) };
  }


  /* ---- live follow ------------------------------------------------------------------
     Where is the real printer, as a stretch of playback time? It reports a layer counter (Bambu:
     the M73 L value, 1-based, 0 before layer 1) and a whole percent (the M73 P value). Each one
     pins the print to a window of the timeline. The clock runs freely inside the window and waits
     at its end for the printer to catch up, so it never gets ahead of the layer the printer is on,
     and heating, filament swaps and pauses (which the plan does not time) cannot make it drift. */
  function layerBase(job) { return job.layers[0] && job.layers[0].start ? 1 : 0; }
  function layerCount(job) { return job.layers.length - layerBase(job); }
  function markerTime(job, mk) { return mk.move < job.moves ? job.t0[mk.move] : job.total; }

  /* the time the last line that prints ends (the end G-code follows it); the print's end when nothing prints */
  function printEnd(job) {
    if (!job.flags) return job.total;                // (a job made up of times only)
    if (job._peK === undefined) {
      let k = job.moves - 1;
      while (k >= 0 && !(job.flags[k] & FL_EXTRUDE)) k--;
      job._peK = k;
    }
    const k = job._peK;
    return k >= 0 && job.t0 && job.dur ? Math.min(job.total, job.t0[k] + job.dur[k]) : job.total;
  }
  /* the window of one layer; layer 0 is everything before layer 1 (the start G-code) */
  function layerWindow(job, layer) {
    const so = layerBase(job);
    if (!(layer >= 1)) return so ? { lo: job.layers[0].t0, hi: job.layers[0].t1 } : { lo: 0, hi: job.layers[0].t0 };
    const L = job.layers[Math.min(job.layers.length - 1, Math.floor(layer) - 1 + so)];
    return { lo: L.t0, hi: L.t1 };
  }

  /* the window in which the printer shows a whole percent: from the first M73 P marker that
     reaches it to the first that reaches the next one. Null when the file has no usable markers. */
  function percentWindow(job, pct) {
    const m = job.m73;
    if (!m || m.length < 3 || !(pct >= 0)) return null;
    // A percent the file has no marker for (the file goes from 98 to 100, say, or stops at 98) is not one its markers made: the printer counts
    // for itself, and it is somewhere between the markers on either side, not at the next one (or at the very end of the print, a window of no
    // length that pinned the clock there). A window of no length (two markers on one move) reaches on to the next marker that is later.
    const p = Math.floor(pct);
    let lo = 0, hi = job.total, haveLo = p <= 0, below = -1;
    for (let i = 0; i < m.length; i++) {
      if (!haveLo && m[i].p < p) below = i;
      if (!haveLo && m[i].p >= p) { lo = m[i].p > p && below >= 0 ? markerTime(job, m[below]) : markerTime(job, m[i]); haveLo = true; }
      if (haveLo && m[i].p >= p + 1) { hi = markerTime(job, m[i]); break; }
    }
    if (!haveLo) lo = below >= 0 ? markerTime(job, m[below]) : 0;
    if (hi <= lo + 1e-6) {
      hi = job.total;
      for (const mk of m) { const t = markerTime(job, mk); if (t > lo + 1e-6) { hi = t; break; } }
    }
    return { lo: lo, hi: Math.max(lo, hi) };
  }

  /* st: { state, layer, total, percent } as the plugin reports it (state is one of
     running, paused, prepare, finished, idle, failed). Returns { win, rate, matches, setup }:
     win is the stretch of playback time to stay in (null = hold where we are), rate is 1 while the
     printer is printing and 0 while it waits, matches says the file has the printer's layer count, setup that it is getting ready.
     Setup is everything before layer 1: heating, cleaning the nozzle, loading filament, levelling. How long it takes is anyone's guess (an X2D
     heated its chamber for 26 s before one print and 311 s before another), so the clock does not run through it: it waits at the last place
     the printer is known to have reached, and the time left is that of the printing (setupEnd), until layer 1 begins. */
  const PRINT_STAGES = [-1, 0, 255, 4, 22, 24];          // printing, or in a filament change (which the plan has): in any other stage the printer is doing something the plan knows nothing of
  const liveWaits = (st) => typeof st.stage === 'number' && !PRINT_STAGES.includes(st.stage);
  function setupEnd(job) { return Math.max(0, Math.min(job.total, layerWindow(job, 0).hi)); }
  function liveWindow(job, st) {
    const layers = layerCount(job);
    const matches = !(st.total > 0) || st.total === layers;
    if (st.state === 'finished') return { win: { lo: job.total, hi: job.total }, rate: 0, matches: matches };
    if (st.state !== 'running' && st.state !== 'paused' && st.state !== 'prepare') return { win: null, rate: 0, matches: matches };
    if (st.state === 'prepare') { const lo = layerWindow(job, 0).lo; return { win: { lo: lo, hi: lo }, rate: 0, matches: matches, setup: true }; }      // (its layer and percent are still the last print's)
    const setup = matches && st.layer === 0;
    const lw = matches && st.layer >= 0 ? layerWindow(job, st.layer) : null;
    const pw = st.percent >= 0 ? percentWindow(job, st.percent) : null;
    let win = lw || pw;
    if (lw && pw) {
      const lo = Math.max(lw.lo, pw.lo), hi = Math.min(lw.hi, pw.hi);
      win = lo <= hi ? { lo: lo, hi: hi } : lw;        // the layer is exact; the percent is a whole number
    }
    // "Changing filament" (stage 4): the printer is somewhere in a filament change, which lasts a minute or more and
    // spans several percent steps, so the clock is held to the change that overlaps where the print is
    // still printing: the clock waits at the end of the last line printed. The end G-code after it (lifting the nozzle, parking, cooling down) is not
    // played before the printer says it has finished: its last layer and its last percent go on through the end G-code, so a clock a little ahead of
    // the printer would otherwise run through the end of the print (the time left at zero, the nozzle gone) while the printer is still printing
    if (win && st.state !== 'finished') {
      const pe = printEnd(job);
      if (win.lo < pe && win.hi > pe) win = { lo: win.lo, hi: pe };
    }
    if (win && st.stage === 4 && job.changes && job.changes.length) {
      for (const c of job.changes) {
        if (c.kind === 'nozzle') continue;
        const lo = Math.max(win.lo, c.t0), hi = Math.min(win.hi, c.t1);
        if (lo <= hi && c.t1 > c.t0) { win = { lo: lo, hi: hi }; break; }
      }
    }
    if (setup && win) return { win: { lo: win.lo, hi: win.lo }, rate: 0, matches: matches, setup: true };
    return { win: win, rate: st.state === 'paused' || liveWaits(st) ? 0 : liveSpeed(st, job), matches: matches, setup: false };
  }

  /* How fast the printer runs against the speed its slicer times were made for. The printer reports its speed mode (spd_lvl: Silent,
     Standard, Sport, Ludicrous) and the percentage that mode means (spd_mag: 50, 100, 124, 166); the plugin sends the one it
     could use as speed_pct (0 = not reported). The clock runs at that rate while the printer prints, then the tracker (below) corrects it
     from how fast the printer really moves through the file. */
  const LIVE_RATE_MIN = 0.25, LIVE_RATE_MAX = 4;
  function liveSpeed(st, job) {
    const p = (st && st.speed_pct > 0 ? st.speed_pct / 100 : 1) / (job && job.speedBase > 0 ? job.speedBase : 1);      // a job timed for another speed mode (learned) is already at that speed
    return Math.max(LIVE_RATE_MIN, Math.min(LIVE_RATE_MAX, p));
  }
  /* ---- the live tracker -------------------------------------------------------------
     Everything the printer reports is a clue to where it is in the file, and the tracker uses all of it:
       - the layer and the whole percent pin the print to a window (liveWindow); each time that window moves on, the printer
         has just crossed a known place in the file, at a known time (the report's, less its delay): an anchor
       - the number of the G-code line it is executing (mc_print_line_number, when it reports one) is a position of its own,
         within a second or two, once it has proved it belongs to this file
       - its speed mode says how fast it is meant to go; the anchors say how fast it really goes, and the clock runs at the
         real pace (a robust fit through the recent anchors, so a late report or a slow layer does not move it much)
     A report is old when it arrives: the printer sampled it, the network carried it, and what changed in it changed some time
     in the interval since the last one. The tracker knows the usual interval, so it puts the clock where the printer
     already is, not where it was when it said so. Pauses, heating and filament changes are not printing: nothing is learned from
     them. The window stays a hard limit: the clock is never put outside the layer and the percent the printer says it is in. */
  const TRACK_LATENCY_S = 0.3;            // the network and the printer's own delay before a report leaves
  const TRACK_KEEP_S = 300, TRACK_KEEP_N = 200;
  const TRACK_MIN_SPAN_WIN = 20, TRACK_MIN_SPAN_LINE = 8, TRACK_MIN_DT_WIN = 12, TRACK_MIN_DT_LINE = 5;
  const TRACK_K_MIN = 0.5, TRACK_K_MAX = 2;
  const TRACK_FULL_SPAN_S = 120, TRACK_FULL_ANCHORS = 4;   // the anchors' time and number that a measured pace is believed in full
  const TRACK_GAP_S = 6;                  // reports are about 1.5 s apart: a gap this long means the tab was away or the link dropped, and what changed in the meantime was not seen to happen
  const TRACK_SLOW_S = 300;               // the time constant of the slow average of the pace
  const LINE_SLACK_S = 4, LINE_TRUST_N = 3, LINE_STUCK_S = 40, LINE_FRESH_S = 5, LINE_PULL = 2.5;
  const LINE_END_LINES = 400, LEAD_MAD_S = 3;                                  // the closing lines of a file (Bambu's is about 130); how much the lead may scatter
  const LEAD_KEEP = 9, LEAD_MIN_S = -4, LEAD_MAX_S = 8, LEAD_LOOSE_S = 10;     // the lead of the line number over the layer and percent, measured at each of their changes
  /* seed: the pace to start from (paceSeed below: where this printer's earlier prints settled); x1 without one */
  function liveTracker(seed) {
    const k0 = seed >= TRACK_K_MIN && seed <= TRACK_K_MAX ? seed : 1;
    return { k: k0, slow: k0, seed: k0, paced: 0, paceKey: '', anchors: [], lastLo: null, winWall: 0, lastWall: 0, startWall: 0, cadence: 1.5, speed: 0, reports: 0, anchorsMade: 0, event: { seq: 0, w: 0, p: 0 },
             line: { seen: false, n: -1, p: 0, wall: 0, changedWall: 0, anchorWall: -1e9, good: 0, bad: 0, trusted: false, used: 0, lead: 0, offs: [], consistent: true, why: '' }, tm: tmFresh() };
  }
  /* the plan time the printer is probably at when it says it is on a G-code line: halfway through the move that line makes (the
     printer can be anywhere in it), the end of the move before it for a line that moves nothing (a comment, an M73), the start of the
     file before the first move, the end of the print for the closing lines (within LINE_END_LINES of the last move). null = the file
     has no moves to say, or the line is not in it */
  function lineTime(job, ln) {
    const L = job.line, n = job.moves;
    if (!L || !(n > 0) || !(ln > 0)) return null;
    if (ln < L[0]) return 0;
    if (ln > L[n - 1] + LINE_END_LINES) return null;
    let lo = 0, hi = n - 1;                      // the last move whose line is <= ln
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (L[mid] <= ln) lo = mid; else hi = mid - 1; }
    const end = (k) => k + 1 < n ? job.t0[k + 1] : job.total;
    if (L[lo] !== ln) return end(lo);
    let a = 0, b = lo;                           // the first move with that line (an arc is several moves on one line)
    while (a < b) { const mid = (a + b) >> 1; if (L[mid] >= ln) b = mid; else a = mid + 1; }
    return (job.t0[a] + end(lo)) / 2;
  }
  const trackAge = (trk) => TRACK_LATENCY_S + 0.5 * trk.cadence;       // how long ago the last change in a report most likely happened
  /* the printer's real speed against the nominal one, from the anchors: the median of the slopes between pairs of them (a late
     report or a layer that went slowly spoils a few pairs and moves the median very little). null = not enough to say */
  function trackSlope(trk, nominal) {
    const A = trk.anchors; if (A.length < 2) return null;
    const hasLine = A.some((x) => x.line), minSpan = hasLine ? TRACK_MIN_SPAN_LINE : TRACK_MIN_SPAN_WIN, minDt = hasLine ? TRACK_MIN_DT_LINE : TRACK_MIN_DT_WIN;
    if (A[A.length - 1].w - A[0].w < minSpan) return null;
    const sl = [];
    for (let i = 0; i < A.length; i++) for (let j = i + 1; j < A.length; j++) {
      const dw = A[j].w - A[i].w;
      if (dw >= minDt) sl.push((A[j].p - A[i].p) / dw);
    }
    if (sl.length < 1) return null;
    sl.sort((x, y) => x - y);
    const m = sl.length >> 1, med = sl.length % 2 ? sl[m] : (sl[m - 1] + sl[m]) / 2;
    return { r: med / nominal, span: A[A.length - 1].w - A[0].w };
  }
  /* One report: update what is known. wallS is when it arrived (seconds, any steady clock), win the window liveWindow made of it,
     nominal the speed the printer is meant to go at, steady whether it was printing normally. Returns true when the pace changed. */
  function liveObserve(trk, job, st, win, wallS, nominal, steady) {
    const gap = trk.reports ? wallS - trk.lastWall : 0;
    if (gap > 0.05 && gap < 6) trk.cadence = Math.max(0.3, Math.min(3, trk.cadence * 0.8 + gap * 0.2));
    trk.lastWall = wallS; trk.reports++;
    const age = trackAge(trk), ln = trk.line, tm = trk.tm || (trk.tm = tmFresh());
    tmWatch(trk, job, st, wallS, gap, steady);                            // the printer's start and its filament changes, as the learned timing sees them
    const startWall = trk.startWall;                                      // when the printer was last seen in its start G-code (0: not just now)
    trk.startWall = st && (st.state === 'running' || st.state === 'prepare') && !(st.layer >= 1) ? wallS : 0;
    // reports stopped for a while (the tab was away, the link dropped): the window may have moved on long ago, so its start is not a crossing seen just now. It would
    // be an anchor and an error reading that are wrong by however long ago the printer really crossed, and it spoils the pace for the next minutes
    if (gap > TRACK_GAP_S) { trk.anchors = []; trk.lastLo = null; tm.prevA = null; }
    if (trk.speed !== nominal) { trk.speed = nominal; trk.anchors = []; trk.lastLo = null; tm.prevA = null; }        // another speed: the old anchors are another pace
    if (!win || !(nominal > 0)) { trk.anchors = []; trk.lastLo = null; tm.prevA = null; ln.trusted = false; ln.good = 0; return false; }
    // the G-code line the printer says it is on, as a time in the plan (less the lead it has been found to have)
    const lineNow = st && st.line > 0 ? st.line : 0, tw = st && st.layer >= 0 && st.total > 0 && st.total === layerCount(job) ? layerWindow(job, st.layer) : null;
    let pRaw = null, p = null, ok = false;
    if (lineNow && steady) {
      ln.seen = true; pRaw = lineTime(job, lineNow);
      if (pRaw === null) { ln.bad++; ln.good = 0; ln.why = 'line ' + lineNow + ' is not in this file'; }
      else if (!tw) ln.why = 'no layer to check it against';
      else {
        p = pRaw - ln.lead;
        ok = p >= tw.lo - LINE_SLACK_S && p <= tw.hi + LINE_SLACK_S && !(ln.n > 0 && lineNow < ln.n);
        if (ok) { ln.good++; ln.bad = 0; } else { ln.bad++; ln.good = 0; ln.why = 'line ' + lineNow + ' is at ' + p.toFixed(0) + ' s, layer ' + st.layer + ' is ' + tw.lo.toFixed(0) + '-' + tw.hi.toFixed(0) + ' s'; }
      }
    } else if (!lineNow) { ln.trusted = false; ln.good = 0; }
    // where the window starts, and when the printer got there. Out of the start G-code into layer 1 in one report (the X2D says "layer 1" and
    // "printing" together) is a crossing too, when the report before was in the start: layer 1 began just now. It is an anchor and the start
    // of a timed stretch (the first minutes of layer 1 were never learned without it), but not an error reading: how far the clock was off
    // there is how far the start was, not the printing
    if (trk.lastLo === null) {
      trk.winWall = wallS; trk.lastLo = win.lo;
      if (steady && st.layer >= 1 && startWall > 0 && wallS - startWall <= TRACK_GAP_S) {
        trk.anchors.push({ w: wallS - age, p: win.lo, line: false }); trk.anchorsMade++;
        tmRow(trk, job, st, win.lo, wallS - age);
      }
    }
    else if (Math.abs(win.lo - trk.lastLo) > 1e-6) {
      if (steady) {
        trk.anchors.push({ w: wallS - age, p: win.lo, line: false }); trk.anchorsMade++;
        tmRow(trk, job, st, win.lo, wallS - age);                          // and a stretch of print timed, for the learned timing
        trk.event = { seq: trk.event.seq + 1, w: wallS - age, p: win.lo };       // the printer was exactly here then: the page checks its own clock against it
        // the printer has just crossed win.lo, and the line it reports is where the printer is, plus its lead: how much it leads is the difference
        if (pRaw !== null && tw && pRaw >= tw.lo - LINE_SLACK_S - LEAD_LOOSE_S && pRaw <= tw.hi + LINE_SLACK_S + LEAD_LOOSE_S) {
          ln.offs.push(pRaw - (win.lo + age * nominal * trk.k));
          if (ln.offs.length > LEAD_KEEP) ln.offs.shift();
          if (ln.offs.length >= 3) {
            const o = ln.offs.slice().sort((x, y) => x - y), med = o[o.length >> 1];
            ln.lead = Math.max(LEAD_MIN_S, Math.min(LEAD_MAX_S, med));
            // a line number that really is the printer's keeps the same distance from the layers and percents, whatever the distance is; one that wanders
            // (counted another way, or from another file) does not, and is not used
            if (ln.offs.length >= 5) {
              const dev = o.map((x) => Math.abs(x - med)).sort((x, y) => x - y), mad = dev[dev.length >> 1];
              ln.consistent = med >= LEAD_MIN_S && med <= LEAD_MAX_S && mad <= LEAD_MAD_S;
              if (!ln.consistent) { ln.trusted = false; ln.why = 'its distance from the layers and percents is ' + med.toFixed(1) + ' s and wanders by ' + mad.toFixed(1) + ' s'; }
            }
          }
        }
      }
      trk.winWall = wallS - age; trk.lastLo = win.lo;
    }
    // the line it is on
    if (pRaw !== null && tw && lineNow !== ln.n) {
      ln.changedWall = wallS;
      if (ok && wallS - ln.anchorWall >= TRACK_MIN_DT_LINE) { ln.anchorWall = wallS; ln.used++; trk.anchors.push({ w: wallS - TRACK_LATENCY_S, p: p, line: true }); trk.anchorsMade++; }
    }
    if (lineNow && steady) {
      ln.n = lineNow; ln.p = p === null ? ln.p : p; ln.wall = wallS;
      if (ln.bad >= 3) ln.trusted = false;
      else if (ln.good >= LINE_TRUST_N && ln.used >= 2 && ln.consistent) { ln.trusted = true; ln.why = ''; }
    }
    if (!steady) { trk.anchors = []; trk.lastLo = null; tm.prevA = null; ln.good = 0; ln.trusted = false; return false; }
    if (ln.trusted && wallS - ln.changedWall > LINE_STUCK_S) { ln.trusted = false; ln.good = 0; ln.why = 'the line number stopped changing'; }
    // forget the old
    const cut = wallS - TRACK_KEEP_S; let drop = 0; while (drop < trk.anchors.length && trk.anchors[drop].w < cut) drop++;
    if (trk.anchors.length - drop > TRACK_KEEP_N) drop = trk.anchors.length - TRACK_KEEP_N;
    if (drop) trk.anchors.splice(0, drop);
    const est = trackSlope(trk, nominal);
    if (!est || est.r < 0.4 || est.r > 2.5) return false;                // not a speed: a long wait, or the wrong file
    // a pace from a couple of anchors a short way apart is mostly noise (the printer's report is a second or two late at each, and a layer is not all alike): it
    // counts for as much as the anchors and the time they cover allow, the rest is the pace the clock has had over the last minutes (after a filament change
    // the anchors start again, and two of them said x2)
    const conf = Math.min(1, est.span / TRACK_FULL_SPAN_S) * Math.min(1, (trk.anchors.length - 1) / TRACK_FULL_ANCHORS), target = trk.slow + conf * (est.r - trk.slow);
    const w = Math.max(0.1, Math.min(0.35, est.span / 200)), before = trk.k;
    trk.k = Math.max(TRACK_K_MIN, Math.min(TRACK_K_MAX, trk.k + w * (target - trk.k)));
    trk.slow += Math.min(0.1, Math.max(0, Math.min(gap, TRACK_GAP_S)) / TRACK_SLOW_S) * (trk.k - trk.slow);       // the pace over the last several minutes, which a short stretch does not move
    trk.paced += Math.max(0, Math.min(gap, TRACK_GAP_S));                // how long the pace has been measured on this print (paceFold)
    return Math.abs(trk.k - before) > 1e-9;
  }
  /* ---- the pace a print starts from ----
     The tracker's pace says how much faster or slower the printer really prints than the times the print is timed with (the learned timing, or the
     slicer's). Over a print it settles, and on one printer, with one timing and speed mode, it settles in much the same place each time (the A1's kept
     prints, Jan 2027: x0.94 to x0.99 on the learned timing). So a print starts from where the earlier ones settled instead of from x1, and the printer
     card has it from the first report; what this print shows moves it from there as before. It does not make the clock itself much closer (the
     layer and percent the printer reports hold the clock in place anyway): it makes the numbers true from the start, and the guess while the tab
     is away. store.pace[key] = { k, n, at, pid, prev }, key: the learned timing's key (printer:timing|mode), '|plan' added without a model. */
  const PACE_MIN_S = 600;                 // a print teaches its pace once the tracker has measured it printing for this long
  const PACE_NEW_W = 0.3;                 // how much one more print moves the starting pace, once there are a few (the first ones count in full, then halves, thirds)
  function paceSeed(store, key) {
    const e = store && store.pace && key ? store.pace[key] : null;
    return e && e.n > 0 && e.k >= TRACK_K_MIN && e.k <= TRACK_K_MAX ? e.k : 0;
  }
  /* what the print the tracker follows taught, folded into the starting pace of its key. A print counts once: folded again (the tab folds
     at the print's end, when it leaves, and every so often during a long print), its last word replaces what it said before. Returns
     whether the store changed */
  function paceFold(store, trk, now, pid) {
    if (!store || !trk || !trk.paceKey || !(trk.paced >= PACE_MIN_S) || !(trk.slow >= TRACK_K_MIN && trk.slow <= TRACK_K_MAX)) return false;
    const all = store.pace && typeof store.pace === 'object' ? store.pace : (store.pace = {}), old = all[trk.paceKey];
    const base = old && pid && old.pid === pid && old.prev ? old.prev : old && old.n > 0 ? { k: old.k, n: old.n } : { k: 1, n: 0 };
    const w = Math.max(PACE_NEW_W, 1 / (base.n + 1));
    all[trk.paceKey] = { k: base.k + w * (trk.slow - base.k), n: base.n + 1, at: now, pid: pid || '', prev: { k: base.k, n: base.n } };
    return true;
  }
  /* "Don't learn from this print": what it taught the starting pace is taken back (as long as no other print was folded in since) */
  function paceUndo(store, pfx, pid) {
    let back = 0;
    for (const key of Object.keys((store && store.pace) || {})) {
      const e = store.pace[key];
      if (key.indexOf(pfx + ':') !== 0 || !e || !pid || e.pid !== pid || !e.prev) continue;
      if (e.prev.n > 0) store.pace[key] = { k: e.prev.k, n: e.prev.n, at: e.at, pid: '', prev: null }; else delete store.pace[key];
      back++;
    }
    return back;
  }
  /* The clock for one frame: where the printer probably is now. `rate` is the plan seconds per second to run at (the nominal speed
     times the tracker's pace; 0 when paused). With a line number it has proved good the clock is eased onto where that puts the
     printer; either way it is held inside the window. */
  function liveClock(trk, t, dt, wallS, win, rate) {
    if (!win) return t;
    const ln = trk.line;
    if (ln.trusted && rate > 0 && wallS - ln.wall < LINE_FRESH_S) {
      const target = Math.max(win.lo, Math.min(win.hi, ln.p + (wallS - ln.wall + TRACK_LATENCY_S) * rate));
      let n = t + dt * rate; n += (target - n) * Math.min(1, dt * LINE_PULL);
      return Math.max(win.lo, Math.min(win.hi, n));
    }
    // the window opened some time ago (the report that said so was late): by now the printer is at least this far into it
    const lo = rate > 0 ? Math.min(win.hi, win.lo + rate * Math.max(0, Math.min(TRACK_KEEP_S, wallS - trk.winWall))) : win.lo;
    return liveAdvance(t, dt, { lo: lo, hi: win.hi }, rate);
  }
  /* The tab was away for awayS seconds and the clock stood still while the printer went on printing. Where is the printer now? Where the clock was plus the time
     away at the printer's pace over the last several minutes (trk.slow: the pace the clock is using moves with every stretch the printer prints, a few percent
     either way, and over a quarter of an hour that is half a minute). It is a guess, and the first report after the return says which layer and percent
     the printer is in, which keeps it inside that window. rate: the clock's nominal rate when it left (the printer's speed mode; 0 = not printing,
     and the clock stays where it was). */
  function liveCoast(trk, t, awayS, rate, total) {
    if (!(rate > 0) || !(awayS > 0)) return t;
    const r = t + awayS * rate * (trk && trk.slow > 0 ? trk.slow : 1);
    return Math.max(0, total > 0 ? Math.min(total, r) : r);
  }
  /* How far the replay was from the printer: at each layer or percent change the printer is known to have been at one place at one moment
     (trk.event), and the page kept where its clock was. clockAt(hist, w) is the clock at wall time w (hist: [[wall, time], ...] in order),
     null when the history does not cover w closely (the tab was away, or Live had just started). liveErrors(errs, n) summarises the last n
     errors (replay minus printer, in plan seconds: positive = the replay is ahead): the last one, the mean and the rms. */
  function clockAt(hist, w) {
    if (!hist || hist.length < 2 || !(w >= hist[0][0]) || w > hist[hist.length - 1][0]) return null;
    let lo = 0, hi = hist.length - 1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (hist[mid][0] <= w) lo = mid; else hi = mid; }
    const a = hist[lo], b = hist[hi];
    if (b[0] - a[0] > 2) return null;                                  // a gap: frames were not being drawn
    return b[0] === a[0] ? a[1] : a[1] + (b[1] - a[1]) * (w - a[0]) / (b[0] - a[0]);
  }
  /* How far the replay was from the printer at the moment the printer crossed a known place: hist is the clock's history [[wall, clock]],
     w the (wall) time the printer crossed p, rate how fast the clock runs (print seconds per second). Negative: the replay had not got
     there yet; positive: it had, and waited at the end of the printer's layer for the printer to arrive (its wait, in print seconds);
     null when the history does not say. */
  const REACHED_S = 0.15;
  function replayError(hist, w, p, rate) {
    const c = clockAt(hist, w);
    if (c === null) return null;
    if (c < p - REACHED_S) return c - p;
    let i = hist.length - 1;
    while (i > 0 && hist[i][0] > w) i--;
    while (i > 0 && hist[i - 1][1] >= p - REACHED_S) i--;       // back to the first sample of the stretch at or past p
    if (i === 0) return null;                                    // it was there before the history begins: not known
    const t0 = hist[i][0];                                       // the clock was between the sample before and this one
    return Math.max(0, w - t0) * (rate > 0 ? rate : 1);
  }
  /* ---- learned timing --------------------------------------------------------------------------------------------------
     The plan's clock (the slicer's estimate, or the planner's) is right on average and wrong in the particulars: a printer takes
     longer than the plan over some kinds of line than others, spends a little time at each layer change, heats and levels before it
     prints, and a filament change takes what the AMS takes. Every time the Live tab watches the printer cross a place in the file (a new
     layer, a new percent) it learns how long the stretch really took, and what that stretch was made of: so many plan seconds of walls,
     of infill, of surfaces, supports, towers, travel and waits, so many layers. It also times the printer's start (the print begins ..
     the first layer) and each filament change (the printer says it is changing filament .. it prints again) as a whole. Those are the
     rows of one small linear model, kept between prints (the tab keeps it with its preferences) and refitted by ridge regression,
     with the plan itself as the prior: a model that has learned nothing is the plan.
         real seconds = sum over the kinds of line of c[kind] x plan seconds of that kind
                        + (layer change) x layers + (change: fixed) x changes + (change: motion) x plan seconds of changes
                        + (start: fixed) + (start: motion) x plan seconds of the start G-code
                        + (first layer: fixed), once, as layer 1 begins + (first layer: extra) x plan seconds of layer 1
     (the first layer's two are on top of the rest: 0 when the first layer goes as the others do. Matt's X2D was 17 s behind early in layer 1
     and caught up by its end; a model with no idea of the first layer could not learn that)
     Applied to a job, it gives each move its own predicted real duration (applyLearned): the whole timeline, and so the Live windows,
     the clock and the time shown, are then in predicted real time. Nothing learned and nothing applied reproduces the plan exactly. */
  const TM_CATS = ['Walls', 'Infill', 'Surfaces', 'Supports', 'Tower and purge', 'Other', 'Travel', 'Waits'];
  const TM_NAMES = TM_CATS.concat(['Layer change (s)', 'Filament change, fixed (s)', 'Filament change, motion', 'Start, fixed (s)', 'Start, motion', 'First layer, fixed (s)', 'First layer, extra']);
  const TM_D = TM_NAMES.length, TM_WAIT = 7, TM_LAYER = 8, TM_CHG_A = 9, TM_CHG_B = 10, TM_ST_A = 11, TM_ST_B = 12, TM_L1_A = 13, TM_L1_B = 14;
  const TM_FIXED = [TM_LAYER, TM_CHG_A, TM_ST_A, TM_L1_A];          // counted in seconds, not as a multiple of the plan
  const TM_D_OLD = 13;                                               // a model learned before the first layer had its own two (build 89 and earlier)
  const TM_FEAT_CAT = (() => {
    const by = { 'inner wall': 0, 'outer wall': 0, 'overhang wall': 0, 'gap infill': 0, 'sparse infill': 1, 'internal solid infill': 1, 'top surface': 2, 'bottom surface': 2,
                 'bridge': 2, 'ironing': 2, 'support': 3, 'support interface': 3, 'support transition': 3, 'prime tower': 4, 'flush / purge': 4,
                 'other': 5, 'skirt': 5, 'brim': 5, 'custom': 5 };
    const out = new Uint8Array(FEATURES.length).fill(5);
    for (const name in by) if (name in FEAT_INDEX) out[FEAT_INDEX[name]] = by[name];
    return out;
  })();
  const TM_PRIOR_STD = [0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 3, 30, 0.3, 60, 0.3, 20, 0.15];      // how far each coefficient is expected to be from the plan (relative for the first eight and the motion ones)
  const TM_MIN_N = 40;                          // rows (a good print has hundreds) before a model is used
  const TM_ROW_MIN_S = 4, TM_ROW_MAX_S = 900, TM_ROWS_MAX = 5000;
  const TM_FORGET = 1;                          // how much of what was learned is kept at the next print: all of it (the model grows with every print until "Forget what was learned")

  /* what the plan is made of, once per timing: the kind of each move, whether it belongs to the start G-code or to a filament change, and the
     plan seconds of each layer, change and the start that the fixed costs are spread over */
  function tmPrep(job) {
    if (job._tm && job._tm.moves === job.moves) return job._tm;
    const n = job.moves, F = job.flags, base = job.baseDur || job.dur, nl = job.layers.length, nc = job.changes ? job.changes.length : 0;
    const cat = new Int8Array(n), reg = new Int16Array(n).fill(-1), S = new Float64Array(nl), B = new Float64Array(nc);
    let Bs = 0, startEnd = 0;
    if (nl) startEnd = layerBase(job) && nl > 1 ? job.layers[1].first : job.layers[0].first;
    for (let c = 0; c < nc; c++) { const ch = job.changes[c]; if (ch.kind === 'nozzle') continue; for (let k = ch.start; k < ch.ret && k < n; k++) reg[k] = c; }      // (a nozzle switch is timed as the moves it is)
    for (let k = 0; k < n; k++) {
      const f = F[k];
      if (f & FL_SKIP) cat[k] = -1;
      else if (f & FL_DWELL) cat[k] = TM_WAIT;
      else if (f & FL_EXTRUDE) cat[k] = TM_FEAT_CAT[job.feat[k]];
      else cat[k] = 6;
      if (cat[k] < 0) continue;
      if (reg[k] === -1 && k < startEnd) reg[k] = -2;
      if (reg[k] === -1) S[job.layer[k]] += base[k];
      else if (reg[k] === -2) Bs += base[k];
      else B[reg[k]] += base[k];
    }
    // the first layer: its first move that takes time (where its fixed cost goes) and its index in job.layers
    let l1 = -1;                                                       // (the first move of layer 1 that takes time: the first may be a retraction of none)
    for (let k = startEnd; k < n && l1 < 0; k++) if (base[k] > 0 && cat[k] >= 0 && reg[k] === -1) l1 = k;
    const l1Layer = startEnd < n ? job.layer[startEnd] : -1;
    if (l1 >= 0 && job.layer[l1] !== l1Layer) l1 = -1;
    job._tm = { moves: n, cat: cat, reg: reg, S: S, B: B, Bs: Bs, startEnd: startEnd, l1: l1, l1Layer: l1Layer };
    return job._tm;
  }
  /* a place in the plan as a move and how far into it (0..1) */
  function tmPos(job, p) {
    const n = job.moves;
    if (!(n > 0) || !Number.isFinite(p)) return null;
    if (p >= job.total) return { k: n - 1, f: 1 };
    const k = moveAt(job, p), d = job.dur[k];
    return { k: k, f: d > 0 ? Math.max(0, Math.min(1, (p - job.t0[k]) / d)) : 0 };
  }
  /* the row of the model for the stretch of the plan from a to b: x[i] is how much of what coefficient i multiplies the stretch holds */
  function tmSpan(job, a, b, x) {
    const T = tmPrep(job), base = job.baseDur || job.dur, n = job.moves;
    for (let k = a.k; k <= b.k && k < n; k++) {
      const part = base[k] * Math.max(0, (k === b.k ? b.f : 1) - (k === a.k ? a.f : 0));
      if (!(part > 0) || T.cat[k] < 0) continue;
      const g = T.reg[k];
      if (g === -1) {
        x[T.cat[k]] += part; const S = T.S[job.layer[k]]; if (S > 0) x[TM_LAYER] += part / S;
        if (job.layer[k] === T.l1Layer) { x[TM_L1_B] += part; if (k === T.l1 && (k !== a.k || a.f === 0)) x[TM_L1_A] += 1; }      // (the fixed cost is at the very start of layer 1)
      }
      else if (g === -2) { x[TM_ST_B] += part; if (T.Bs > 0) x[TM_ST_A] += part / T.Bs; }
      else { x[TM_CHG_B] += part; if (T.B[g] > 0) x[TM_CHG_A] += part / T.B[g]; }
    }
    return x;
  }
  /* the plan seconds a row stands for (not the fixed costs, which are counts) */
  function tmSpanPlan(x) { let s = 0; for (let i = 0; i < TM_D; i++) if (!TM_FIXED.includes(i) && i !== TM_L1_B) s += x[i]; return s; }      // (layer 1's extra counts seconds already counted by their kind)

  /* the plan, as a model: what the coefficients are when nothing has been learned. f is the speed the model is for (the printer's speed mode as a
     multiple of the Standard speed the plan is timed at): lines go at f times the plan's pace, waits, changes and the start do not */
  function tmPrior(f) {
    f = f > 0 ? f : 1;
    const th = new Array(TM_D).fill(0);
    for (let i = 0; i < 7; i++) th[i] = 1 / f;
    th[TM_WAIT] = 1; th[TM_CHG_B] = 1; th[TM_ST_B] = 1;
    return th;
  }
  function tmPriorStd(f) { f = f > 0 ? f : 1; return TM_PRIOR_STD.map((s, i) => (i < 7 || i === TM_L1_B ? s / f : s)); }
  const tmLevel = (st) => (st && st.speed_level > 0 ? st.speed_level : ({ 50: 1, 100: 2, 124: 3, 166: 4 })[Math.round((st && st.speed_pct) || 100)] || 2);
  const tmFactor = (st) => (st && st.speed_pct > 0 ? st.speed_pct / 100 : 1);
  const tmKey = (job, st) => (job.aligned ? 'a' : 'p') + '|' + tmLevel(st);

  function tmStore() { return { v: 1, models: {} }; }
  /* an entry learned before the first layer had its terms: what it learned is kept, and the new terms start from nothing (the rows it was
     learned from were not told which seconds were layer 1's, so they say nothing about them). Done in place; anything else is left as it is */
  function tmUpgrade(e) {
    if (!e || !Array.isArray(e.A) || !Array.isArray(e.b) || e.A.length !== TM_D_OLD * TM_D_OLD || e.b.length !== TM_D_OLD) return e;
    const A = new Array(TM_D * TM_D).fill(0);
    for (let i = 0; i < TM_D_OLD; i++) for (let j = 0; j < TM_D_OLD; j++) A[i * TM_D + j] = e.A[i * TM_D_OLD + j];
    e.A = A; e.b = e.b.concat(new Array(TM_D - TM_D_OLD).fill(0));
    return e;
  }
  function tmUpgradeStore(store) { if (store && store.models && typeof store.models === 'object') for (const k of Object.keys(store.models)) tmUpgrade(store.models[k]); return store; }
  function tmEntry(f) { return { f: f, n: 0, prints: 0, rows: 0, A: new Array(TM_D * TM_D).fill(0), b: new Array(TM_D).fill(0), e0: null, e1: null, sy: 0, s0: 0, s1: 0, pid: '', at: 0, eps: { change: 0, start: 0 } }; }
  /* the coefficients of an entry: the plan's, pulled toward what the rows say (ridge regression), kept inside what can be believed */
  function tmSolve(entry, prior) {
    const d = TM_D, th0 = prior || tmPrior(entry.f), sd = tmPriorStd(entry.f), M = [], v = [];
    for (let i = 0; i < d; i++) {
      M.push([]); const p = 1 / (sd[i] * sd[i]);
      for (let j = 0; j < d; j++) M[i].push(entry.A[i * d + j] + (i === j ? p : 0));
      v.push(entry.b[i] + p * th0[i]);
    }
    // Cholesky
    const L = [];
    for (let i = 0; i < d; i++) L.push(new Array(d).fill(0));
    for (let i = 0; i < d; i++) for (let j = 0; j <= i; j++) {
      let s = M[i][j]; for (let k = 0; k < j; k++) s -= L[i][k] * L[j][k];
      if (i === j) { if (!(s > 1e-12)) return th0; L[i][i] = Math.sqrt(s); } else L[i][j] = s / L[j][j];
    }
    const y = new Array(d).fill(0), th = new Array(d).fill(0);
    for (let i = 0; i < d; i++) { let s = v[i]; for (let k = 0; k < i; k++) s -= L[i][k] * y[k]; y[i] = s / L[i][i]; }
    for (let i = d - 1; i >= 0; i--) { let s = y[i]; for (let k = i + 1; k < d; k++) s -= L[k][i] * th[k]; th[i] = s / L[i][i]; }
    for (let i = 0; i < d; i++) {
      if (!Number.isFinite(th[i])) return th0;
      if (i === TM_LAYER) th[i] = Math.max(-1, Math.min(12, th[i]));
      else if (i === TM_CHG_A || i === TM_ST_A) th[i] = Math.max(-60, Math.min(600, th[i]));
      else if (i === TM_L1_A) th[i] = Math.max(-120, Math.min(300, th[i]));
      else if (i === TM_L1_B) th[i] = Math.max(-0.5, Math.min(1, th[i]));
      else th[i] = Math.max(th0[i] * 0.3, Math.min(th0[i] * 3, th[i]));
    }
    return th;
  }
  /* the model to use for a key, or null when it has not seen enough */
  function tmTheta(store, key) {
    const e = tmUpgrade(store && store.models && store.models[key]);
    if (!e || !(e.n >= TM_MIN_N) || !Array.isArray(e.A) || e.A.length !== TM_D * TM_D || !Array.isArray(e.b) || e.b.length !== TM_D) return null;
    return { key: key, theta: tmSolve(e), f: e.f > 0 ? e.f : 1, n: e.n, prints: e.prints, entry: e };
  }
  /* The speed modes share what does not depend on speed. A model learned in one mode says how this printer's lines compare with the plan (as a
     share of the mode's speed) and what its layer changes, waits, start and filament changes cost; another mode runs the same lines faster or
     slower and the rest the same. So a mode is timed from what the others taught (the one that has seen the most), with its lines moved to its own
     speed, until it has learned enough of its own; and what it learns of its own starts from that rather than from the plan. */
  const TM_LEVEL_F = { 1: 0.5, 2: 1, 3: 1.24, 4: 1.66 };
  function tmTransfer(theta, fFrom, fTo) {
    const th = theta.slice(), r = (fFrom > 0 ? fFrom : 1) / (fTo > 0 ? fTo : 1);
    for (let i = 0; i < 7; i++) th[i] = theta[i] * r;
    th[TM_L1_B] = theta[TM_L1_B] * r;
    return th;
  }
  /* the model for a mode (base 'a' or 'p', lvl 1..4; f its speed as reported, when known): its own; or what another mode taught moved to this one's
     speed (from: that mode's key); or null when no mode has seen enough */
  function tmModelFor(store, base, lvl, f) {
    const key = base + '|' + lvl, own = tmTheta(store, key);
    let donor = null;
    for (const k of Object.keys((store && store.models) || {})) {
      if (k === key || k.split('|')[0] !== base) continue;
      const m = tmTheta(store, k);
      if (m && (!donor || m.n > donor.n)) donor = m;
    }
    if (own) {
      if (!donor || donor.n <= own.n) return Object.assign({}, own, { from: '' });
      return Object.assign({}, own, { theta: tmSolve(own.entry, tmTransfer(donor.theta, donor.f, own.f)), from: '' });
    }
    if (!donor) return null;
    const e = tmUpgrade(store.models[key]), ok = !!e && Array.isArray(e.A) && e.A.length === TM_D * TM_D && Array.isArray(e.b) && e.b.length === TM_D && e.f > 0;
    const fL = ok ? e.f : f > 0 ? f : TM_LEVEL_F[lvl] || 1, prior = tmTransfer(donor.theta, donor.f, fL);
    return { key: key, theta: ok ? tmSolve(e, prior) : prior, f: fL, n: ok ? e.n : 0, prints: donor.prints, entry: ok ? e : null, from: donor.key };
  }
  /* Fold rows ({x, y, s2, key, f, kind?}) into the store: each row is a stretch of print, its design row, how long it really took, and how
     uncertain that is (variance, s^2). The entry first forgets a little of what it had (a printer changes: a nozzle, a fan, a belt), then learns.
     Returns, for each key, what the model it had before this predicted and what the plan alone predicted, as a share of the real time. */
  function tmFold(store, rows, now, forget, pid) {
    const by = {}, out = {};
    for (const r of rows) {
      if (!r || !Array.isArray(r.x) || r.x.length !== TM_D || !(r.y > 0) || !(r.s2 > 0) || !r.key) continue;
      (by[r.key] = by[r.key] || []).push(r);
    }
    for (const key in by) {
      const rs = by[key];
      let e = tmUpgrade(store.models[key]);
      if (!e || e.f !== rs[0].f || !Array.isArray(e.A) || e.A.length !== TM_D * TM_D) e = store.models[key] = tmEntry(rs[0].f);
      const before = tmSolve(e), th0 = tmPrior(e.f);
      if (!(e.sy >= 0) || !(e.s0 >= 0) || !(e.s1 >= 0)) { e.sy = 0; e.s0 = 0; e.s1 = 0; }       // the error sums: an entry from before them starts them now
      // once for each print, however many times its rows are folded in (and the first rows ever are a print). pid says which print the rows are of
      // (the printer's job and when it was first seen); without it, `forget` says whether they are of a new one
      const newPrint = pid ? e.pid !== pid : forget !== false;
      if (pid) e.pid = pid;
      if (newPrint || !e.prints) {
        for (let i = 0; i < e.A.length; i++) e.A[i] *= TM_FORGET;
        for (let i = 0; i < TM_D; i++) e.b[i] *= TM_FORGET;
        e.n *= TM_FORGET; e.sy *= TM_FORGET; e.s0 *= TM_FORGET; e.s1 *= TM_FORGET; e.prints++;
      }
      let sy = 0, s0 = 0, s1 = 0, used = 0;
      for (const r of rs) {
        let p0 = 0, p1 = 0;
        for (let i = 0; i < TM_D; i++) { p0 += th0[i] * r.x[i]; p1 += before[i] * r.x[i]; }
        sy += r.y * r.y; s0 += (r.y - p0) * (r.y - p0); s1 += (r.y - p1) * (r.y - p1);
        const w = 1 / r.s2;
        for (let i = 0; i < TM_D; i++) {
          if (!r.x[i]) continue;
          e.b[i] += w * r.x[i] * r.y;
          for (let j = 0; j < TM_D; j++) e.A[i * TM_D + j] += w * r.x[i] * r.x[j];
        }
        if (r.kind === 'change' || r.kind === 'start') e.eps[r.kind] = (e.eps[r.kind] || 0) + 1; else used++;
        e.rows++;
      }
      e.n += used; e.at = now || 0;
      // how far off the plan and the model before this were over the recent prints, not over this fold alone (a visit to the tab folds a handful of stretches)
      e.sy += sy; e.s0 += s0; e.s1 += s1;
      if (e.sy > 0) { e.e0 = Math.sqrt(e.s0 / e.sy); e.e1 = Math.sqrt(e.s1 / e.sy); }
      out[key] = { rows: rs.length, e0: e.e0, e1: e.e1, n: e.n, f0: sy > 0 ? Math.sqrt(s0 / sy) : null, f1: sy > 0 ? Math.sqrt(s1 / sy) : null };
    }
    return out;
  }

  /* Time a job with a model: model = { theta, f } (null = the plan's own times again). Every move gets its predicted real duration: the
     kind of line it is times its coefficient, a share of the layer change, and, in the start G-code or a filament change, a share of the whole
     block's predicted time. job.baseDur / baseT0 stay as the plan made them. Returns false, leaving the job as it was, when the model
     would make the print last less than half or more than two and a half times what the plan says. */
  function applyLearned(job, model) {
    if (!job.baseDur) return false;
    const base = job.baseDur;
    if (!model) {
      if (job.dur !== base) { job.total = job.baseTotal; setTimes(job, job.baseT0, base); }
      job.speedBase = 1; job.learned = null; return true;
    }
    const n = job.moves, T = tmPrep(job), th = model.theta, f = model.f > 0 ? model.f : 1, dur = new Float32Array(n), t0 = new Float64Array(n);
    let t = 0, bt = 0, pb = 0, pr = 0;                     // (pb, pr: the printing's own time, in the plan and as learned)
    for (let k = 0; k < n; k++) {
      const b = base[k]; bt += b;
      let r = 0;
      if (b > 0 && T.cat[k] >= 0) {
        const g = T.reg[k];
        if (g === -1) {
          const S = T.S[job.layer[k]]; r = b * th[T.cat[k]] + (S > 0 ? th[TM_LAYER] * b / S : 0);
          if (job.layer[k] === T.l1Layer) r += b * th[TM_L1_B] + (k === T.l1 ? th[TM_L1_A] : 0);
        }
        else if (g === -2) r = T.Bs > 0 ? b * (th[TM_ST_A] + th[TM_ST_B] * T.Bs) / T.Bs : b * th[TM_ST_B];
        else r = T.B[g] > 0 ? b * (th[TM_CHG_A] + th[TM_CHG_B] * T.B[g]) / T.B[g] : b * th[TM_CHG_B];
        r = Math.max(r, b * 0.05);
        if (k === T.l1 && g === -1) r = Math.max(r, b * 0.05 + th[TM_L1_A]);         // (a delay at the start of layer 1 is not shortened with the move)
        if (g === -1) { pb += b; pr += r; }
      }
      t0[k] = t; dur[k] = r; t += r;
    }
    const ref = bt / f;
    if (!(t > 0.5 * ref) || !(t < 2.5 * ref) || !Number.isFinite(t)) return false;
    job.speedBase = f; job.total = t;
    setTimes(job, t0, dur);
    // pace: how fast the printing goes against the plan at this speed mode, as the model has it (the start and the filament changes left out: they are
    // waits, not speed). The printer card shows it from the moment the print is timed, before the tracker has measured anything of this print
    job.learned = { key: model.key || '', f: f, n: model.n || 0, prints: model.prints || 0, baseTotal: bt / f, total: job.total, from: model.from || '',
                    pace: pr > 0 && pb > 0 ? pb / f / pr : 1 };
    return true;
  }
  /* the plan time that corresponds to being the same fraction of the way through the same move after the job was timed again */
  function keepPlace(job, t, retime) {
    const k = moveAt(job, t), d = job.dur[k], f = d > 0 ? Math.max(0, Math.min(1, (t - job.t0[k]) / d)) : 0, atEnd = t >= job.total;
    retime();
    return atEnd ? job.total : job.t0[k] + f * job.dur[k];
  }

  const TM_STEADY_STAGES = [-1, 0, 255];
  /* diag counts what the watch saw of the printer's filament changes and its stages, for the Problem report (and survives a new tracker: the page hands it on) */
  const tmDiag = () => ({ stages: {}, begun: 0, unique: 0, guessed: 0, ambiguous: 0, timed: 0, short: 0, long: 0, noPlan: 0, lost: 0 });
  /* ---- learning from a print the tab did not show (background learning) ----
     The plugin records what each print reports (one JSON list per line, the fields it names) while the tab is closed or follows another
     printer; the tab replays a finished recording through the same tracker it uses live, against the print's G-code, and keeps the stretches
     it timed. Reports marked fg were seen by the tab live while it learned from them itself: what they give is not kept twice. */
  const REC_FIELDS = ['t', 'state', 'layer', 'total', 'percent', 'remaining_min', 'stage', 'line', 'speed_level', 'speed_pct', 'fg'];
  function recReports(text, fields) {
    const F = Array.isArray(fields) && fields.length ? fields : REC_FIELDS, out = [];
    for (const line of String(text || '').split('\n')) {
      if (!line) continue;
      let a; try { a = JSON.parse(line); } catch (e) { continue; }          // (a line cut short when OrcaSlicer was closed mid-write)
      if (!Array.isArray(a)) continue;
      const st = {};
      for (let i = 0; i < F.length && i < a.length; i++) st[F[i]] = a[i];
      if (typeof st.t === 'number' && isFinite(st.t)) out.push(st);
    }
    return out;
  }
  /* -> { rows: the stretches and episodes to fold, fit / unfit: the printing reports whose layer count is / is not the file's, skipped: the stretches the tab already learned } */
  function replayRecording(job, reports) {
    const trk = liveTracker(), rows = [];
    let fit = 0, unfit = 0, skipped = 0;
    for (const st of reports) {
      if ((st.state === 'running' || st.state === 'paused') && st.total > 0) { if (st.total === layerCount(job)) fit++; else unfit++; }
      const r = liveWindow(job, st), steady = st.state === 'running' && [-1, 0, 255].includes(st.stage);
      const n0 = trk.tm.rows.length, e0 = trk.tm.eps.length;
      liveObserve(trk, job, st, r.win, st.t, liveSpeed(st, job), steady);
      const add = trk.tm.rows.splice(n0).concat(trk.tm.eps.splice(e0));
      if (st.fg) skipped += add.length; else for (const x of add) rows.push(x);
    }
    return { rows: rows, fit: fit, unfit: unfit, skipped: skipped, reports: reports.length };
  }
  /* the whole of it, as the tab's worker runs it: the G-code planned as the tab plans it (opts.align, opts.flags), the recording replayed.
     Rows come back with the printer's id in their key. */
  function learnFromRecording(gcode, recText, opts) {
    opts = opts || {};
    const job = parseGcode(gcode, { flags: opts.flags || {} });
    planJob(job, { align: !!opts.align });
    const out = replayRecording(job, recReports(recText, opts.fields));
    out.layers = layerCount(job);
    if (opts.prefix) out.rows = out.rows.map((r) => (r && r.key && r.key.indexOf(':') < 0 ? Object.assign({}, r, { key: opts.prefix + ':' + r.key }) : r));
    return out;
  }
  function tmFresh() { return { rows: [], eps: [], prevA: null, prev: null, chg: null, start: null, seen: {}, last: -1, lastEnd: -1e9, folded: false, diag: tmDiag() }; }
  /* a stretch between two places the printer was seen to cross, in one run of normal printing */
  function tmRow(trk, job, st, p, w) {
    const tm = trk.tm, prev = tm.prevA;
    tm.prevA = { w: w, p: p };
    if (!prev || !job.baseDur || !job.layer || tm.rows.length >= TM_ROWS_MAX || !tmMatches(job, st)) return;
    const dw = w - prev.w;
    if (!(dw >= TM_ROW_MIN_S && dw <= TM_ROW_MAX_S)) return;
    const a = tmPos(job, prev.p), b = tmPos(job, p);
    if (!a || !b || b.k < a.k || (b.k === a.k && b.f <= a.f)) return;
    const x = tmSpan(job, a, b, new Array(TM_D).fill(0)), fac = tmFactor(st), span = tmSpanPlan(x) / fac;
    if (!(span > 0) || dw / span < 0.3 || dw / span > 3.5) return;          // not a speed: a wait the printer did not call one, or another file
    tm.rows.push({ x: x, y: dw, s2: 0.72 + 0.0009 * dw * dw, key: tmKey(job, st), f: fac });
  }
  const tmMatches = (job, st) => !!st && (!(st.total > 0) || st.total === layerCount(job));
  /* the filament changes of the plan that the printer may be in, from the window its layer and percent allow (a few changes in a row can fit one window) */
  function tmChangeCandidates(job, st) {
    const out = [];
    if (!job.changes || !job.changes.length) return out;
    const lw = st.layer >= 0 ? layerWindow(job, st.layer) : null, pw = st.percent >= 0 ? percentWindow(job, st.percent) : null;
    let lo = 0, hi = job.total;
    if (lw) { lo = Math.max(lo, lw.lo); hi = Math.min(hi, lw.hi); }
    if (pw) { lo = Math.max(lo, pw.lo); hi = Math.min(hi, pw.hi); }
    if (lo > hi) return out;
    for (let i = 0; i < job.changes.length; i++) {
      const c = job.changes[i];
      if (c.t1 > c.t0 && c.t0 <= hi && c.t1 >= lo) out.push(i);
    }
    return out;
  }
  /* the one filament change of the plan that the printer is in: -1 unless it is just one */
  function tmWhichChange(job, st) { const c = tmChangeCandidates(job, st); return c.length === 1 ? c[0] : -1; }
  /* Which change, and how long the plan says it is. One candidate: that one. Several: the one after the change timed last when that fits (changes come in order),
     else, when the candidates are alike (within a fifth of their mean in plan seconds), any of them stands for all: a change of that length is what was timed.
     null when it cannot be told. */
  const TM_CHANGE_ALIKE = 0.2;
  function tmPickChange(job, st, tm, T) {
    const cand = tmChangeCandidates(job, st).filter((i) => !tm.seen[i] && T.B[i] > 0);
    if (!cand.length) return { idx: -1, why: 'none' };
    if (cand.length === 1) return { idx: cand[0], plan: T.B[cand[0]], how: 'unique' };
    if (tm.last >= 0 && cand.includes(tm.last + 1)) return { idx: tm.last + 1, plan: T.B[tm.last + 1], how: 'next' };
    let mean = 0; for (const i of cand) mean += T.B[i]; mean /= cand.length;
    if (cand.every((i) => Math.abs(T.B[i] - mean) <= TM_CHANGE_ALIKE * mean)) return { idx: cand[0], plan: mean, how: 'alike' };
    return { idx: -1, why: 'ambiguous' };
  }
  /* the printer's start and its filament changes, timed from first to last report: the state and the stage say where each begins and ends. An
     age of a report cancels, being the same at both ends. */
  function tmWatch(trk, job, st, wallS, gap, steady) {
    const tm = trk.tm;
    if (!st) return;
    const state = st.state, stage = st.stage, prev = tm.prev, dg = tm.diag || (tm.diag = tmDiag());
    tm.prev = { state: state, steady: steady };
    if (state === 'running') { const sk = String(stage); dg.stages[sk] = (dg.stages[sk] || 0) + 1; }
    if (gap > TRACK_GAP_S) { tm.chg = null; tm.start = null; }
    if (!job.baseDur || !job.layer || !tmMatches(job, st)) { tm.chg = null; tm.start = null; return; }
    const key = tmKey(job, st), fac = tmFactor(st);
    // the start: from the moment the printer leaves idle for a print to the first report of normal printing in layer 1 (or later)
    if (tm.start) {
      if (state === 'running' && st.layer >= 1 && TM_STEADY_STAGES.includes(stage)) {
        const dw = wallS - tm.start.w, T = tmPrep(job);
        if (dw >= 30 && dw <= 1800 && T.startEnd > 0 && T.Bs > 0) {
          const x = tmSpan(job, { k: 0, f: 0 }, { k: T.startEnd, f: 0 }, new Array(TM_D).fill(0));
          tm.eps.push({ kind: 'start', x: x, y: dw, s2: 4.5 + 0.0009 * dw * dw + (tm.start.partial ? 64 : 0), key: key, f: fac });
        }
        tm.start = null;
      } else if (state !== 'running' && state !== 'prepare') tm.start = null;
    } else if ((state === 'running' || state === 'prepare') && !(st.layer >= 1) && gap <= TRACK_GAP_S) {
      const before = prev ? prev.state : '';
      if (before === 'idle' || before === 'finished' || before === 'failed') tm.start = { w: wallS, partial: false };
      else if (!prev && (stage === 2 || (stage > 0 && stage !== 255))) tm.start = { w: wallS, partial: true };   // the first report there is, in the start: heating the bed (an A1's first step), or any of its steps (the X2D reports each by its own number)
    }
    // a filament change: from the printer saying so (when it had been printing normally) to its printing normally again
    if (tm.chg) {
      if (state !== 'running') { tm.chg = null; dg.lost++; }
      else if (TM_STEADY_STAGES.includes(stage) && stage !== 4) {
        const dw = wallS - tm.chg.w;
        if (dw >= 5 && dw <= 900) {
          const x = new Array(TM_D).fill(0);
          x[TM_CHG_A] = 1; x[TM_CHG_B] = tm.chg.plan;
          tm.eps.push({ kind: 'change', x: x, y: dw, s2: 4.5 + 0.0009 * dw * dw, key: key, f: fac }); dg.timed++;
        } else if (dw < 5) dg.short++; else dg.long++;
        tm.seen[tm.chg.idx] = true; tm.last = tm.chg.idx; tm.lastEnd = wallS; tm.chg = null;
      }
    } else if (state === 'running' && stage === 4 && prev && prev.steady && prev.state === 'running' && wallS - tm.lastEnd > 15) {
      dg.begun++;
      const pick = tmPickChange(job, st, tm, tmPrep(job));
      if (pick.idx >= 0) { tm.chg = { w: wallS, idx: pick.idx, plan: pick.plan }; if (pick.how === 'unique') dg.unique++; else dg.guessed++; }
      else if (pick.why === 'ambiguous') dg.ambiguous++; else dg.noPlan++;
    }
  }

  /* the anchors and the stretch being timed are of another time base now (the job was timed again): start them again, keep the pace */
  function liveRebase(trk) { trk.anchors = []; trk.lastLo = null; if (trk.tm) trk.tm.prevA = null; }

  /* ---- debug recording: what the page writes about the G-code, so that a log can be checked against the file it was made with ----
     fnvHash: a short fingerprint of a string (FNV-1a, 32 bits, as eight hex digits). jobFingerprint: the plan in numbers, enough to read a log
     without the file: the layers (start and end time in the plan, and the first G-code line), the percent markers, and a coarse map from time to
     G-code line; and a hash of all of it, so two files that plan differently never look alike. */
  function fnvHash(str) {
    let h = 0x811c9dc5;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return ('00000000' + h.toString(16)).slice(-8);
  }
  function jobFingerprint(job) {
    const so = layerBase(job), n = layerCount(job), plan = [], pct = [], lines = [];
    const r3 = (v) => Math.round(v * 1000) / 1000;
    for (let i = 1; i <= n; i++) {
      const L = job.layers[i - 1 + so];
      plan.push([r3(L.t0), r3(L.t1), job.line && L.first < job.moves ? job.line[L.first] : 0]);
    }
    for (const m of job.m73 || []) pct.push([m.p, r3(markerTime(job, m))]);
    if (job.line && job.moves > 0) {
      const step = Math.max(2, job.total / 6000);                        // at most about six thousand points, whatever the length of the print
      let last = -1e9;
      for (let k = 0; k < job.moves; k++) if (job.t0[k] - last >= step) { last = job.t0[k]; lines.push([r3(job.t0[k]), job.line[k]]); }
    }
    const text = n + '|' + r3(job.total) + '|' + job.moves + '|' + plan.map((x) => x.join(',')).join(';') + '|' + pct.map((x) => x.join(',')).join(';');
    return { layers: n, total: r3(job.total), moves: job.moves, hash: fnvHash(text), plan: plan, pct: pct, lines: lines };
  }
  function liveErrors(errs, n) {
    const e = (errs || []).slice(-(n || 10)).map((x) => x.err).filter(Number.isFinite);
    if (!e.length) return null;
    return { n: e.length, last: e[e.length - 1], mean: e.reduce((a, b) => a + b, 0) / e.length, rms: Math.sqrt(e.reduce((a, b) => a + b * b, 0) / e.length) };
  }
  /* what the tracker knows, in words, for the badge's tooltip and the problem report */
  function trackInfo(trk) {
    const ln = trk.line;
    return 'pace x' + trk.k.toFixed(3) + ' (over minutes x' + trk.slow.toFixed(3) + (trk.seed !== 1 ? ', started at x' + trk.seed.toFixed(3) : '') + ') from ' + trk.anchors.length + ' anchors (' + trk.anchorsMade + ' made); report every ' + trk.cadence.toFixed(1) + ' s, ' +
           trackAge(trk).toFixed(1) + ' s old on arrival; G-code line ' + (!ln.seen ? 'not reported' : ln.trusted ? 'trusted (line ' + ln.n + ', ' + ln.used + ' used, leads by ' + ln.lead.toFixed(1) + ' s)' : 'reported but not trusted' + (ln.why ? ': ' + ln.why : ''));
  }

  const CANCELLED = ['0300-400C', '0500-400E'];         // "The task was canceled." / "Job was cancelled.": somebody stopped the print, nothing broke
  const CODE_PARTS = { '03': 'the motion and heating board', '05': 'the main board', '07': 'the AMS or the filament path', '0C': 'the camera and its checks', '12': 'the AMS lite', '18': 'the AMS HT' };
  /* What a code means: Bambu's own words, which the plugin looks up (st.explain), or which part of the printer it is about and where to look. */
  function codeMeaning(st, code) {
    const t = st && st.explain && st.explain[code];
    if (t) return t;
    const part = CODE_PARTS[String(code).slice(0, 2).toUpperCase()];
    return 'No explanation found for this code' + (part ? '; it is about ' + part : '') + '. The printer\u2019s screen or the Bambu Handy app may say more.';
  }
  /* the start of an explanation, for the badge: its first sentence, shortened at a word when it is long */
  function shortMeaning(text, max) {
    const all = String(text || ''), s = (all.match(/^.*?[.!?;](?=\s|$)/) || [all])[0].replace(/[.;]$/, '');
    if (s.length <= max) return s;
    const cut = s.slice(0, max - 1), at = cut.lastIndexOf(' ');
    return (at > max / 2 ? cut.slice(0, at) : cut).replace(/[,;:]$/, '') + '\u2026';
  }

  /* the printer card's status line: what the printer is doing (`word`), and the error it reports, short; the tooltip has all of it, with the code */
  function errorWords(st, word) {
    if (!st || !(st.error > 0)) return { text: word, tip: word };
    const code = st.error_text || '', known = st.explain && st.explain[code];
    const full = word + '\n' + codeMeaning(st, code) + '\nCode ' + (code || '0x' + (st.error >>> 0).toString(16).toUpperCase());
    if (CANCELLED.includes(code)) return { text: st.state === 'failed' || st.state === 'idle' || st.state === 'finished' ? 'Print cancelled' : word + ' \u00b7 print cancelled', tip: full };
    return { text: word + ' \u00b7 ' + (known ? shortMeaning(known, 60) : 'error ' + (code || 'without a code')), tip: full };
  }
  /* An error worth a big overlay, from the printer's status: null when there is none. The printer says so by its print_error number,
     by an HMS message of level fatal, by stopping at a stage that is a fault (filament out, cover open, temperature fault), or by
     calling the print failed. A level-2 HMS message (Bambu's "warning") is an alarm only when the printer has stopped for it: printers
     keep some of these up while they print on (the X2D's 0500-0100-0002-000B, which its own screen does not raise), and those are
     notices (liveNotices), not errors. An error still in the report after the print ended is old news. */
  function liveAlarm(st) {
    if (!st || !['running', 'paused', 'prepare', 'failed'].includes(st.state)) return null;
    const halted = st.state === 'paused' || st.state === 'failed' || !!st.fault;
    const hms = (st.hms || []).filter((h) => h.level === 1 || (h.level === 2 && halted));
    const err = st.error > 0, fault = st.fault || '', failed = st.state === 'failed';
    if (!err && !hms.length && !fault && !failed) return null;
    const title = fault ? fault : err && CANCELLED.includes(st.error_text) ? 'The print was cancelled' : failed ? 'The print failed' : 'Printer error';
    const where = [];
    if (st.layer >= 1) where.push('layer ' + st.layer + (st.total > 0 ? ' of ' + st.total : ''));
    if (st.percent >= 0) where.push(st.percent + '%');
    const lines = [];
    if (st.job) lines.push(st.job);
    if (where.length) lines.push('at ' + where.join(', '));
    if (st.state === 'paused' || fault) lines.push('The printer has paused and is waiting for you');
    else if (failed) lines.push('The printer has stopped this print');
    const codes = [], why = [];
    const say = (code) => { const t = codeMeaning(st, code); if (!why.includes(t)) why.push(t); };       // (an error often comes both ways, with the same words)
    if (err) { codes.push(st.error_text || ('0x' + (st.error >>> 0).toString(16).toUpperCase())); say(st.error_text || ''); }
    for (const h of hms) { codes.push('HMS ' + h.code); say(h.code); }
    if (failed && !codes.length && !fault) why.push('The printer did not say why.');
    const known = [st.error_text].concat(hms.map((h) => h.code)).map((c) => st.explain && st.explain[c]).find(Boolean);
    return { key: [st.state, st.error, fault, hms.map((h) => h.code).join(','), st.task || st.job || ''].join('|'),
             title: title, why: why, brief: known ? shortMeaning(known, 60) : '', lines: lines, codes: codes, stopped: failed || st.state === 'paused' || !!fault };
  }

  /* the printer's HMS messages that are no alarm (warnings while it prints on, common and info messages): ['HMS 0500-0100-0002-000B (warning)', ...] */
  function liveNotices(st) {
    if (!st || !Array.isArray(st.hms)) return [];
    const a = liveAlarm(st), shown = new Set(a ? a.codes : []), kind = { 1: 'fatal', 2: 'warning', 3: 'common', 4: 'info' };
    return st.hms.filter((h) => h && h.code && !shown.has('HMS ' + h.code)).map((h) => 'HMS ' + h.code + ' (' + (kind[h.level] || 'level ' + h.level) + ')' +
      (st.explain && st.explain[h.code] ? ': ' + st.explain[h.code] : ''));
  }
  /* one frame of the live clock: catch up quickly when behind (jump when far behind), run at
     `rate` inside the window, wait at its end, and drop back when far ahead */
  const LIVE_SNAP = 3;      // seconds of playback time beyond which the clock jumps instead of easing
  function liveAdvance(t, dt, win, rate) {
    if (!win) return t;
    if (t < win.lo) {
      const gap = win.lo - t;
      return gap > LIVE_SNAP ? win.lo : Math.min(win.lo, t + Math.max(gap * Math.min(1, dt * 4), dt));
    }
    if (t > win.hi) return t - win.hi > LIVE_SNAP ? win.hi : t;
    return Math.min(win.hi, t + dt * rate);
  }


  /* Does the scene draw the bed sliding under the nozzle (a bed-slinger such as the A1), or the nozzle moving over a
     bed that stays put? "Fixed" always keeps the bed and the print still, whatever the printer does, so the camera can
     stay still too. Otherwise the printer-motion setting decides, and "auto" follows the printer profile. */
  function bedSlides(motion, fixed, profileSlinger) {
    if (fixed) return false;
    if (motion === 'bed') return true;
    if (motion === 'head') return false;
    return !!profileSlinger;
  }

  /* The view from the printer's camera. The camera sits on a post on the screen cover of an A1 (the Pivot Pro mount): the lens is 90.6 mm right of
     the plate, in line with its front edge and 223 mm up, looks 45.75 degrees down and 31.5 degrees off the -X direction towards the rear, level,
     and takes a 4:3 picture 66 degrees wide. Those numbers are the ones that mount was designed with, and they put the plate's four corners where
     the design's own picture of the plate has them (test/cam_view_test.js: within a pixel and a half).
     The lens is part of the printer's frame, so it keeps its place against the nozzle line while the bed slides under it: `front` is how far in
     front of that line it is (the design's picture has the nozzle over bed Y = CAM_REF_Y, and the lens 1 mm in front of the bed's front edge).
     Lengths are millimetres in the bed's own X, Y, Z (X right, Y to the rear, Z up from the plate); lensX counts from the plate's left edge. */
  const CAM_VIEW = { lensX: 346.6, front: 179, h: 223, head: 31.5, pitch: 45.75, fov: 66, aspect: 4 / 3 };
  const CAM_REF_Y = 178;
  const CAM_VIEW_RANGE = { lensX: [-300, 900], front: [-300, 900], h: [20, 900], head: [-179, 179], pitch: [5, 85], fov: [15, 150], aspect: [1, 2.5] };
  function camViewCfg(over) {                    // the saved settings, each one used only when it is a sensible number; the rest are the mount's
    over = over && typeof over === 'object' ? over : {};
    const out = {};
    for (const k of Object.keys(CAM_VIEW)) {
      const v = over[k], r = CAM_VIEW_RANGE[k];
      out[k] = typeof v === 'number' && isFinite(v) && v >= r[0] && v <= r[1] ? v : CAM_VIEW[k];
    }
    return out;
  }
  function camViewApplies(bed) {                 // the mount is for the A1's 256 mm plate
    return !!bed && Math.abs((bed.x1 - bed.x0) - 256) <= 4 && Math.abs((bed.y1 - bed.y0) - 256) <= 4;
  }
  /* Where the lens is and where it looks (the point of the plate on the optical axis), in the scene's coordinates. `slides`: the bed slides in the
     scene (the nozzle line stays at the bed's middle Y), else the bed stands still and the lens is where it was for the design's picture. */
  function camViewPose(bed, cfg, slides) {
    const rad = Math.PI / 180, cx = (bed.x0 + bed.x1) / 2, cy = (bed.y0 + bed.y1) / 2;
    const pos = [cx + cfg.lensX - 128, slides ? cy - cfg.front : bed.y0 + CAM_REF_Y - cfg.front, cfg.h];
    const p = cfg.pitch * rad, h = cfg.head * rad;
    const dir = [-Math.cos(p) * Math.cos(h), Math.cos(p) * Math.sin(h), -Math.sin(p)];
    const t = pos[2] / Math.sin(p);
    return { pos, dir, target: [pos[0] + dir[0] * t, pos[1] + dir[1] * t, 0] };
  }
  /* The vertical field of view (degrees) that shows the camera's whole picture in a window of this shape: the picture fills the height when the
     window is wider than it, the width when it is narrower. */
  function camViewFov(cfg, windowAspect) {
    const tw = Math.tan(cfg.fov * Math.PI / 360), a = cfg.aspect;
    return 2 * Math.atan(tw / (windowAspect >= a ? a : Math.max(0.05, windowAspect))) * 180 / Math.PI;
  }


  /* The shell of the whole model, for the "shadow" view: the extrusion segments that make up the model's surface (outer
     walls, overhang walls, top and bottom surfaces), without the infill, supports, brim or prime tower. segMove maps each
     extrusion segment to its move. Returns { keep: 1 for a shell segment, before[s]: how many shell segments come before
     segment s (so the part still to print is count - before[done]), count }. */
  const SHELL_FEATURES = ['Outer wall', 'Overhang wall', 'Top surface', 'Bottom surface'];
  function shellSegments(job, segMove) {
    const want = new Set(SHELL_FEATURES.map((n) => FEAT_INDEX[n.toLowerCase()]));
    const total = segMove.length, keep = new Uint8Array(total), before = new Uint32Array(total + 1);
    let n = 0;
    for (let i = 0; i < total; i++) {
      before[i] = n;
      if (want.has(job.feat[segMove[i]])) { keep[i] = 1; n++; }
    }
    before[total] = n;
    return { keep: keep, before: before, count: n };
  }


  /* Any other set of features, in the same form as shellSegments: the supports (for the views that show the printed layers as lines), or
     the shell with the supports. segMove maps each extrusion segment to its move; names are feature names (FEATURES). */
  const SUPPORT_FEATURES = ['Support', 'Support interface', 'Support transition'];
  function featureSegments(job, segMove, names) {
    const want = new Set(names.map((n) => FEAT_INDEX[n.toLowerCase()]));
    const total = segMove.length, keep = new Uint8Array(total), before = new Uint32Array(total + 1);
    let n = 0;
    for (let i = 0; i < total; i++) {
      before[i] = n;
      if (want.has(job.feat[segMove[i]])) { keep[i] = 1; n++; }
    }
    before[total] = n;
    return { keep: keep, before: before, count: n };
  }


  /* The walls of the model, to measure its size by: the outer and overhang walls. They are the outline of the model; the top and
     bottom surfaces lie inside them, so a stray line the slicer tagged as a surface (a skirt loop, say) would only stretch the
     measure. A print with no outer walls is measured by its whole shell. Same form as shellSegments. */
  function frameSegments(job, segMove) {
    const want = new Set(['outer wall', 'overhang wall'].map((n) => FEAT_INDEX[n]));
    const total = segMove.length, keep = new Uint8Array(total), before = new Uint32Array(total + 1);
    let n = 0;
    for (let i = 0; i < total; i++) {
      before[i] = n;
      if (want.has(job.feat[segMove[i]])) { keep[i] = 1; n++; }
    }
    before[total] = n;
    return n > 0 ? { keep: keep, before: before, count: n } : shellSegments(job, segMove);
  }


  /* What dragging with a mouse button does in the 3D view. OrcaSlicer's Preferences -> Control has one setting for each button
     (Left Mouse Drag, Middle Mouse Drag, Right Mouse Drag), each None, Pan or Rotate; its defaults are Rotate, Pan and Pan. A
     plugin cannot read OrcaSlicer's own settings, so the tab keeps a copy that is set to match (Options). `dragMap` turns what
     was saved into the three actions; the single "swap pan and rotate" switch an earlier version had still works until the
     three are set. Whatever button rotates pans instead while Shift, Ctrl or Cmd is held. */
  const DRAG_BUTTONS = ['left', 'middle', 'right'], DRAG_ACTIONS = ['none', 'pan', 'rotate'];
  const DRAG_DEFAULTS = { left: 'rotate', middle: 'pan', right: 'pan' };
  function dragMap(drag, legacySwap) {
    const src = drag && typeof drag === 'object' ? drag : {};
    const saved = DRAG_BUTTONS.some(k => DRAG_ACTIONS.indexOf(src[k]) >= 0);
    const base = !saved && legacySwap ? { left: 'pan', middle: 'pan', right: 'rotate' } : DRAG_DEFAULTS;
    const out = {};
    for (const k of DRAG_BUTTONS) out[k] = DRAG_ACTIONS.indexOf(src[k]) >= 0 ? src[k] : base[k];
    return out;
  }
  function navMode(button, modifier, drags) {
    const map = typeof drags === 'boolean' ? dragMap(null, drags) : dragMap(drags);
    const act = button === 0 ? map.left : button === 1 ? map.middle : button === 2 ? map.right : 'none';
    if (act === 'rotate') return modifier ? 'pan' : 'rotate';
    return act === 'pan' ? 'pan' : null;
  }

  /* One wheel event's zoom: what to multiply the distance by (above 1 moves away). OrcaSlicer's "Reverse direction of zoom
     with mouse wheel" flips it. */
  function wheelZoomFactor(deltaY, deltaMode, reverse) {
    const unit = deltaMode === 1 ? 33 : deltaMode === 2 ? 400 : 1;
    const dy = Math.max(-400, Math.min(400, (+deltaY || 0) * unit));
    return Math.exp((reverse ? -dy : dy) * 0.0012);
  }

  /* The size and place of the print, from its shell lines, so the model that was sliced can be found among the model parts
     OrcaSlicer holds: x and y from the paths, z from the bottom of the lowest line to the top of the highest (the nozzle's
     height). Also the filament that printed most of the shell, for the colour of the shadow, and the width of its outer walls as
     drawn (the model's surface is half of that outside the path). `dflt` is the line height to use where the G-code gives none. */
  function shellBounds(job, segMove, sh, dflt) {
    const P = job.pts, mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity], tools = {};
    let best = -1, bestN = 0, wSum = 0, wN = 0;
    const OUTER = FEAT_INDEX['outer wall'], OVERHANG = FEAT_INDEX['overhang wall'];
    for (let s = 0; s < segMove.length; s++) {
      if (!sh.keep[s]) continue;
      const k = segMove[s], a = k * 3, h = job.beadH[k] > 0 ? job.beadH[k] : dflt;
      if ((job.feat[k] === OUTER || job.feat[k] === OVERHANG) && job.beadW[k] > 0) { wSum += job.beadW[k]; wN++; }
      for (const o of [0, 3]) {
        mn[0] = Math.min(mn[0], P[a + o]); mx[0] = Math.max(mx[0], P[a + o]);
        mn[1] = Math.min(mn[1], P[a + o + 1]); mx[1] = Math.max(mx[1], P[a + o + 1]);
        mn[2] = Math.min(mn[2], P[a + o + 2] - h); mx[2] = Math.max(mx[2], P[a + o + 2]);
      }
      const t = job.tool[k]; tools[t] = (tools[t] || 0) + 1;
      if (tools[t] > bestN) { bestN = tools[t]; best = t; }
    }
    if (!isFinite(mn[0])) return null;
    return { min: mn, max: mx, dims: [mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]], center: [(mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2], top: mx[2], tool: best, wall: wN ? wSum / wN : 0 };
  }

  /* The shell as separate pieces. Anything printed apart from the model that still counts as "shell" (a prime tower that is not
     tagged as one, a wipe or purge block, a second object) stretches the box the model is looked for by. The shell lines are
     grouped by where they are: lines whose cells (`cell` mm squares) touch are one piece. Returns the pieces, longest first:
     { min, max, dims, center, top, len (mm of line), segs }. */
  function shellClusters(job, segMove, sh, dflt, cell) {
    cell = cell > 0 ? cell : 4;
    const P = job.pts, ids = new Map(), parent = [], first = new Int32Array(segMove.length).fill(-1);
    const find = (i) => { while (parent[i] !== i) { parent[i] = parent[parent[i]]; i = parent[i]; } return i; };
    const join = (i, j) => { const a = find(i), b = find(j); if (a !== b) parent[a] = b; };
    const cellOf = (x, y) => {
      const key = (Math.floor(x / cell) + 4096) * 16384 + (Math.floor(y / cell) + 4096);
      let id = ids.get(key);
      if (id === undefined) { id = parent.length; ids.set(key, id); parent.push(id); }
      return id;
    };
    for (let s = 0; s < segMove.length; s++) {
      if (!sh.keep[s]) continue;
      const a = segMove[s] * 3, x0 = P[a], y0 = P[a + 1], x1 = P[a + 3], y1 = P[a + 4];
      const n = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / (cell / 2)));
      let prev = -1;
      for (let i = 0; i <= n; i++) {
        const c = cellOf(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n);
        if (prev >= 0) join(prev, c);
        else first[s] = c;
        prev = c;
      }
    }
    for (const [key, id] of ids) {                    // cells that touch (also diagonally) are one piece
      const ix = Math.floor(key / 16384), iy = key % 16384;
      for (const [dx, dy] of [[1, 0], [0, 1], [1, 1], [1, -1]]) {
        const o = ids.get((ix + dx) * 16384 + (iy + dy));
        if (o !== undefined) join(id, o);
      }
    }
    const pieces = new Map();
    for (let s = 0; s < segMove.length; s++) {
      if (!sh.keep[s]) continue;
      const k = segMove[s], a = k * 3, h = job.beadH[k] > 0 ? job.beadH[k] : dflt, r = find(first[s]);
      let c = pieces.get(r);
      if (!c) { c = { min: [Infinity, Infinity, Infinity], max: [-Infinity, -Infinity, -Infinity], len: 0, segs: 0 }; pieces.set(r, c); }
      for (const o of [0, 3]) {
        c.min[0] = Math.min(c.min[0], P[a + o]); c.max[0] = Math.max(c.max[0], P[a + o]);
        c.min[1] = Math.min(c.min[1], P[a + o + 1]); c.max[1] = Math.max(c.max[1], P[a + o + 1]);
        c.min[2] = Math.min(c.min[2], P[a + o + 2] - h); c.max[2] = Math.max(c.max[2], P[a + o + 2]);
      }
      c.len += Math.hypot(P[a + 3] - P[a], P[a + 4] - P[a + 1]); c.segs++;
    }
    const out = [...pieces.values()];
    for (const c of out) {
      c.dims = [c.max[0] - c.min[0], c.max[1] - c.min[1], c.max[2] - c.min[2]];
      c.center = [(c.min[0] + c.max[0]) / 2, (c.min[1] + c.max[1]) / 2]; c.top = c.max[2];
    }
    return out.sort((p, q) => q.len - p.len);
  }

  /* Other sizes the model might have, for when the shell as a whole does not match it: the shell without one or two of its
     separate pieces (the pieces come from shellClusters). Each is { dims, center, top, line, note }; the most of the shell kept
     comes first. Nothing when the shell is one piece, and no set that would drop most of the shell. */
  function targetAlternatives(pieces, line, maxAlts, wall) {
    const n = pieces ? pieces.length : 0;
    if (n < 2 || n > 40) return [];
    maxAlts = maxAlts > 0 ? maxAlts : 24;
    const total = pieces.reduce((a, c) => a + c.len, 0) || 1;
    const sets = [];
    for (let i = 0; i < n; i++) sets.push([i]);
    if (n <= 9) for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) sets.push([i, j]);
    const bounds = (list) => {
      const mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity];
      let len = 0;
      for (const c of list) { len += c.len; for (let d = 0; d < 3; d++) { mn[d] = Math.min(mn[d], c.min[d]); mx[d] = Math.max(mx[d], c.max[d]); } }
      return { mn: mn, mx: mx, len: len, id: [mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2], (mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2, mx[2]].map((v) => Math.round(v * 10)).join(',') };
    };
    const seen = new Set([bounds(pieces).id]), out = [];         // a set that leaves the box as it is is no alternative
    for (const drop of sets) {
      if (drop.length >= n) continue;
      const keep = pieces.filter((c, i) => drop.indexOf(i) < 0), k = bounds(keep), len = k.len, mn = k.mn, mx = k.mx;
      if (len / total < 0.25) continue;
      const dims = [mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]], center = [(mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2], id = k.id;
      if (seen.has(id)) continue;
      seen.add(id);
      const left = drop.map((i) => { const c = pieces[i]; return c.dims[0].toFixed(1) + ' x ' + c.dims[1].toFixed(1) + ' mm at x ' + c.min[0].toFixed(1) + '..' + c.max[0].toFixed(1) + ', y ' + c.min[1].toFixed(1) + '..' + c.max[1].toFixed(1); });
      out.push({ share: len / total, dropped: drop.length, a: { dims: dims, center: center, top: mx[2], bottom: mn[2], wall: wall > 0 ? wall : undefined, line: line,
                 note: 'without ' + (drop.length === 1 ? 'one separate piece' : drop.length + ' separate pieces') + ' of the shell (' + left.join('; ') + ')' } });
    }
    out.sort((p, q) => (p.dropped - q.dropped) || (q.share - p.share));
    return out.slice(0, maxAlts).map((o) => o.a);
  }

  /* What each kind of line covers, for the problem report: [{ name, segs, len, min, max }] for every feature that has lines. */
  function featureStats(job, segMove) {
    const rows = new Map(), P = job.pts;
    for (let s = 0; s < segMove.length; s++) {
      const k = segMove[s], f = job.feat[k], a = k * 3;
      let r = rows.get(f);
      if (!r) { r = { name: (FEATURES[f] || ['feature ' + f])[0], segs: 0, len: 0, min: [Infinity, Infinity, Infinity], max: [-Infinity, -Infinity, -Infinity] }; rows.set(f, r); }
      r.segs++; r.len += Math.hypot(P[a + 3] - P[a], P[a + 4] - P[a + 1]);
      for (const o of [0, 3]) for (let d = 0; d < 3; d++) { r.min[d] = Math.min(r.min[d], P[a + o + d]); r.max[d] = Math.max(r.max[d], P[a + o + d]); }
    }
    return [...rows.values()].sort((p, q) => q.len - p.len);
  }

  /* A mesh ready to draw, shaded smoothly where it is smooth and sharply where it is sharp. `V` holds xyz of the vertices,
     `T` the vertex indices of the triangles (counter-clockwise seen from outside). Every triangle gets its own three corners
     (positions: 9 floats a triangle) so that a corner can take a normal of its own: the average of the normals of the faces
     around that vertex that are within `creaseDeg` degrees of this triangle's face (area-weighted), so a curved surface shades
     smoothly and a box keeps its edges. Normals come back as signed bytes. */
  function meshCorners(V, T, creaseDeg) {
    const nv = V.length / 3, nt = T.length / 3;
    const raw = new Float32Array(nt * 3), unit = new Float32Array(nt * 3);       // face normals: area-weighted and unit
    for (let f = 0; f < nt; f++) {
      const a = T[f * 3] * 3, b = T[f * 3 + 1] * 3, c = T[f * 3 + 2] * 3;
      const ux = V[b] - V[a], uy = V[b + 1] - V[a + 1], uz = V[b + 2] - V[a + 2], wx = V[c] - V[a], wy = V[c + 1] - V[a + 1], wz = V[c + 2] - V[a + 2];
      const nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx, len = Math.hypot(nx, ny, nz);
      raw[f * 3] = nx / 2; raw[f * 3 + 1] = ny / 2; raw[f * 3 + 2] = nz / 2;
      if (len > 1e-12) { unit[f * 3] = nx / len; unit[f * 3 + 1] = ny / len; unit[f * 3 + 2] = nz / len; }
    }
    const start = new Uint32Array(nv + 1);                                       // the faces around each vertex
    for (let i = 0; i < nt * 3; i++) start[T[i] + 1]++;
    for (let v = 0; v < nv; v++) start[v + 1] += start[v];
    const fill = start.slice(0, nv), around = new Uint32Array(nt * 3);
    for (let f = 0; f < nt; f++) for (let k = 0; k < 3; k++) around[fill[T[f * 3 + k]]++] = f;
    const cosC = Math.cos(creaseDeg * Math.PI / 180);
    const positions = new Float32Array(nt * 9), normals = new Int8Array(nt * 9);
    for (let f = 0; f < nt; f++) {
      const fx = unit[f * 3], fy = unit[f * 3 + 1], fz = unit[f * 3 + 2];
      for (let k = 0; k < 3; k++) {
        const v = T[f * 3 + k], o = f * 9 + k * 3;
        positions[o] = V[v * 3]; positions[o + 1] = V[v * 3 + 1]; positions[o + 2] = V[v * 3 + 2];
        let sx = 0, sy = 0, sz = 0;
        for (let q = start[v]; q < start[v + 1]; q++) {
          const g = around[q];
          if (unit[g * 3] * fx + unit[g * 3 + 1] * fy + unit[g * 3 + 2] * fz >= cosC) { sx += raw[g * 3]; sy += raw[g * 3 + 1]; sz += raw[g * 3 + 2]; }
        }
        let l = Math.hypot(sx, sy, sz);
        if (l < 1e-12) { sx = fx; sy = fy; sz = fz; l = Math.hypot(sx, sy, sz); }      // nothing to average (a sliver): the face's own
        if (l < 1e-12) { sx = 0; sy = 0; sz = 1; l = 1; }                               // a face with no area at all
        normals[o] = Math.round(sx / l * 127); normals[o + 1] = Math.round(sy / l * 127); normals[o + 2] = Math.round(sz / l * 127);
      }
    }
    return { positions: positions, normals: normals, count: nt };
  }

  const api = { TM_CATS, TM_NAMES, TM_D, TM_D_OLD, TM_FIXED, TM_L1_A, TM_L1_B, tmUpgrade, tmUpgradeStore, TM_MIN_N, tmPrep, tmPos, tmSpan, tmSpanPlan, tmPrior, tmLevel, tmFactor, tmKey, tmStore, tmEntry, tmSolve, tmTheta, tmModelFor, tmTransfer, TM_LEVEL_F, tmFold, applyLearned, keepPlace, tmFresh, tmDiag, tmChangeCandidates, tmWhichChange, tmPickChange,
                CHANGE_PHASES, changeAt, parseGcode, planJob, computeBeads, applyTiming, moveAt, stateIn, FEATURES, featureId, parseDuration,
                FL_EXTRUDE, FL_TRAVEL, FL_EONLY, FL_DWELL, FL_ARC, FL_STOP, FL_SKIP, FLAG_INFO, flagLabel,
                SUPPORT_FEATURES, featureSegments, layerCount, layerWindow, percentWindow, printEnd, setupEnd, liveWindow, liveAdvance, liveNotices, errorWords, liveSpeed, liveTracker, liveObserve, liveRebase, paceSeed, paceFold, paceUndo, PACE_MIN_S, liveClock, liveCoast, lineTime, trackInfo, clockAt, replayError, liveErrors, fnvHash, jobFingerprint, liveAlarm, REC_FIELDS, recReports, replayRecording, learnFromRecording, bedSlides, CAM_VIEW, CAM_REF_Y, camViewCfg, camViewApplies, camViewPose, camViewFov, shellSegments, frameSegments, SHELL_FEATURES, shellBounds, shellClusters, targetAlternatives, featureStats, meshCorners, navMode, dragMap, wheelZoomFactor, DRAG_DEFAULTS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PlaybackCore = api;
})(typeof self !== 'undefined' ? self : this);
