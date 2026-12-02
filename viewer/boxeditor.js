// Morphing-box editor: shows the volumetric B-spline boxes of a case with
// their control-point lattices, lets the user edit them and stores them as
// cases/<case>/boxes.json (tools/boxes.py turns that into dynamicMeshDict).
import * as THREE from 'three';

const FACES = ['uMin', 'uMax', 'vMin', 'vMax', 'wMin', 'wMax'];
const COL_FREE = new THREE.Color('#3987e5');
const COL_FIXED = new THREE.Color('#898781');
const COL_PART = new THREE.Color('#eb6834');

// Clamped uniform knots and the lattice of a box, as tools/boxes.py
export function knots(n, p) {
  const inner = n - p - 1;
  return [...Array(p + 1).fill(0), ...Array.from({ length: inner }, (_, k) => (k + 1) / (inner + 1)), ...Array(p + 1).fill(1)];
}

export function lattice(b) {
  return {
    name: b.name, n: b.nCPs, degree: b.degree,
    axes: [0, 1, 2].map((a) => Array.from({ length: b.nCPs[a] },
      (_, i) => b.lower[a] + (b.upper[a] - b.lower[a]) * i / (b.nCPs[a] - 1))),
    knots: [0, 1, 2].map((a) => knots(b.nCPs[a], b.degree[a])),
  };
}

// How OpenFOAM treats a control point: 'fixed', 'partial' (some directions
// confined) or 'free'
function cpState(b, i, j, k) {
  const [nu, nv, nw] = b.nCPs, s = b.confineSlices;
  const onBoundary = i === 0 || j === 0 || k === 0 || i === nu - 1 || j === nv - 1 || k === nw - 1;
  if (b.confineBoundaryControlPoints && onBoundary) return 'fixed';
  if (i < s.uMin || i >= nu - s.uMax || j < s.vMin || j >= nv - s.vMax || k < s.wMin || k >= nw - s.wMax) return 'fixed';
  const nConf = b.confineMovement.filter(Boolean).length;
  if (nConf === 3) return 'fixed';
  return nConf ? 'partial' : 'free';
}

// Displacement bounds per control point and axis, as design_bounds() in
// tools/paint_to_bounds.py: box maxDisplacement, paint (weights * paintMax,
// weights may be null) and regions, strictest wins. Relative to the initial
// position, case units; lo === hi === 0 means fixed. OpenFOAM's own
// confinement (outer layer, slices, directions) also counts as fixed here.
const FIXED_BELOW = 0.05;   // as tools/paint_to_bounds.py
export function designBounds(b, weights, paintMax) {
  const [nu, nv, nw] = b.nCPs;
  const n = nu * nv * nw;
  const lo = new Float64Array(3 * n), hi = new Float64Array(3 * n);
  for (let cp = 0; cp < n; cp++) {
    const i = cp % nu, j = Math.floor(cp / nu) % nv, k = Math.floor(cp / (nu * nv));
    const l = [-Infinity, -Infinity, -Infinity], h = [Infinity, Infinity, Infinity];
    if (b.maxDisplacement != null) for (let a = 0; a < 3; a++) { l[a] = -b.maxDisplacement; h[a] = b.maxDisplacement; }
    if (weights) {
      const w = weights[cp] < FIXED_BELOW ? 0 : weights[cp];
      for (let a = 0; a < 3; a++) { l[a] = Math.max(l[a], -w * paintMax); h[a] = Math.min(h[a], w * paintMax); }
    }
    for (const r of b.regions || []) {
      if (i < r.i[0] || i > r.i[1] || j < r.j[0] || j > r.j[1] || k < r.k[0] || k > r.k[1]) continue;
      for (let a = 0; a < 3; a++) {
        if (r.mode === 'fixed') { l[a] = 0; h[a] = 0; continue; }
        if (r.lower[a] != null) l[a] = Math.max(l[a], r.lower[a]);
        if (r.upper[a] != null) h[a] = Math.min(h[a], r.upper[a]);
      }
    }
    const st = cpState(b, i, j, k);
    for (let a = 0; a < 3; a++) {
      if (st === 'fixed' || b.confineMovement[a] || h[a] - l[a] <= 0) { l[a] = 0; h[a] = 0; }
      lo[3 * cp + a] = l[a]; hi[3 * cp + a] = h[a];
    }
  }
  return { lo, hi };
}

// How far a control point may move at most, as a fraction of ref (0..1);
// without a reference any movable point counts as 1
export function allowance(b, weights, paintMax) {
  const { lo, hi } = designBounds(b, weights, paintMax);
  const ref = paintMax || b.maxDisplacement;
  const out = new Float64Array(lo.length / 3);
  for (let cp = 0; cp < out.length; cp++) {
    let m = 0;
    for (let a = 0; a < 3; a++) m = Math.max(m, hi[3 * cp + a], -lo[3 * cp + a]);
    out[cp] = m === 0 ? 0 : ref ? Math.min(1, m / ref) : 1;
  }
  return out;
}

// A box around the painted ('allowed' >= FIXED_BELOW) part of the surface:
// the painted bounding box plus, per side, room to deform (paintMax, else a
// quarter of the painted size) and two lattice spacings, so the fixed outer
// layer stays clear of the painted part. The lattice is uniform with
// `spans` spacings across the largest painted extent. pos in display units
// (divided by s), result in case units; null if nothing is painted.
export function boxFromPaint(pos, allowed, s, spans, paintMax) {
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  let painted = 0;
  for (let v = 0; v < allowed.length; v++) {
    if (!(allowed[v] >= FIXED_BELOW)) continue;
    painted++;
    for (let a = 0; a < 3; a++) {
      lo[a] = Math.min(lo[a], pos[3 * v + a] / s); hi[a] = Math.max(hi[a], pos[3 * v + a] / s);
    }
  }
  const ext = [0, 1, 2].map((a) => hi[a] - lo[a]);
  const size = Math.max(...ext);
  if (!painted || !(size > 0)) return null;
  const h = size / spans;
  const room = paintMax || 0.25 * size;
  const r = (x) => +x.toPrecision(4);
  const box = { lower: [], upper: [], nCPs: [], painted };
  for (let a = 0; a < 3; a++) {
    const n = Math.min(40, Math.max(4, Math.round((Math.max(ext[a], h) + 2 * (room + 2 * h)) / h) + 1));
    const half = (n - 1) * h / 2, c = (lo[a] + hi[a]) / 2;   // keep the spacing h
    box.lower.push(r(c - half)); box.upper.push(r(c + half)); box.nCPs.push(n);
  }
  return box;
}

const overlaps = (a, b) => [0, 1, 2].every((x) => a.lower[x] < b.upper[x] && b.lower[x] < a.upper[x]);

export function createBoxEditor(ctx) {
  const { $, scene, nl } = ctx;
  const group = new THREE.Group();
  scene.add(group);
  let model = null;          // { boxes: [...] } in case length units
  let sel = 0;
  let dirty = false;
  let caseId = null;
  let editable = false;
  let pickables = [];        // THREE.Points per box, for hover
  let rsel = 0;              // selected region of the selected box

  const scale = () => ctx.getData().unitScale || 1;   // display units per case unit
  const unit = () => ctx.getData().unit;

  function state(msg) { $('boxState').textContent = msg; }

  // ------------------------------------------------------------ 3D
  function rebuild3D() {
    group.clear();
    pickables = [];
    if (!model) return;
    const s = scale();
    model.boxes.forEach((b, bi) => {
      const lo = new THREE.Vector3(...b.lower).multiplyScalar(s);
      const hi = new THREE.Vector3(...b.upper).multiplyScalar(s);
      const geo = new THREE.BoxGeometry(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z);
      const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geo), new THREE.LineBasicMaterial({
        color: bi === sel ? 0xf0efec : 0x898781, transparent: true, opacity: bi === sel ? 0.9 : 0.5,
      }));
      edges.position.copy(lo).add(hi).multiplyScalar(0.5);
      group.add(edges);
      if (!$('showLattice').checked) return;
      const L = lattice(b);
      const [nu, nv, nw] = b.nCPs;
      const pos = new Float32Array(nu * nv * nw * 3), col = new Float32Array(nu * nv * nw * 3);
      const ijk = [];
      const { lo: blo, hi: bhi } = designBounds(b, null, 0);
      let c = 0;
      for (let k = 0; k < nw; k++) for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
        pos.set([L.axes[0][i] * s, L.axes[1][j] * s, L.axes[2][k] * s], 3 * c);
        const ax = [0, 1, 2].map((a) => [blo[3 * c + a], bhi[3 * c + a]]);
        const nFixed = ax.filter(([l, h]) => l === 0 && h === 0).length;
        // orange: some direction fixed, or limited on one side only
        const limited = ax.some(([l, h]) => (l === 0) !== (h === 0) || Number.isFinite(l) !== Number.isFinite(h));
        const st = nFixed === 3 ? 'fixed' : nFixed || limited ? 'partial' : 'free';
        (st === 'fixed' ? COL_FIXED : st === 'partial' ? COL_PART : COL_FREE).toArray(col, 3 * c);
        ijk.push([i, j, k, st, ax]);
        c++;
      }
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.BufferAttribute(col, 3));
      const pts = new THREE.Points(g, new THREE.PointsMaterial({
        size: bi === sel ? 6 : 4, sizeAttenuation: false, vertexColors: true,
        transparent: true, opacity: bi === sel ? 1 : 0.45,
      }));
      pts.userData = { box: b, ijk };
      group.add(pts);
      pickables.push(pts);
    });
  }

  // ------------------------------------------------------------ form
  function fillForm() {
    const has = !!model;
    $('boxPanel').classList.toggle('disabled', !has);
    const selEl = $('boxSel');
    selEl.innerHTML = '';
    if (!has) return;
    model.boxes.forEach((b, i) => selEl.add(new Option(b.name, i)));
    selEl.value = sel;
    const b = model.boxes[sel];
    const s = scale();
    $('bName').value = b.name;
    for (const u of document.querySelectorAll('#boxForm .unit')) u.textContent = `(${unit()})`;
    for (const el of document.querySelectorAll('#boxForm [data-f]')) {
      const v = b[el.dataset.f][+el.dataset.a];
      if (el.type === 'checkbox') el.checked = v;
      else el.value = ['lower', 'upper'].includes(el.dataset.f) ? +(v * s).toPrecision(6) : v;
      el.disabled = !editable;
    }
    for (const el of document.querySelectorAll('#boxForm [data-s]')) {
      el.value = b.confineSlices[el.dataset.s];
      el.max = Math.floor(b.nCPs['uvw'.indexOf(el.dataset.s[0])] / 2);
      el.disabled = !editable;
    }
    $('bBoundary').checked = b.confineBoundaryControlPoints;
    $('bMaxDisp').value = b.maxDisplacement == null ? '' : +(b.maxDisplacement * s).toPrecision(6);
    $('bMaxDisp').disabled = !editable;
    fillRegion();
    for (const id of ['bName', 'bBoundary', 'boxAdd', 'boxFromPaint', 'fpSpans', 'fpReplace', 'boxDel', 'boxSave', 'boxGen', 'boxDl']) $(id).disabled = !editable;
    $('boxDel').disabled = !editable || model.boxes.length < 2;
    info();
  }

  function fillRegion() {
    const b = model.boxes[sel], s = scale();
    b.regions = b.regions || [];
    rsel = Math.min(rsel, Math.max(0, b.regions.length - 1));
    const rs = $('regSel');
    rs.innerHTML = '';
    b.regions.forEach((r, n) => rs.add(new Option(
      `${n + 1}: i ${r.i[0]}–${r.i[1]}, j ${r.j[0]}–${r.j[1]}, k ${r.k[0]}–${r.k[1]} · ${r.mode === 'fixed' ? 'vast' : 'begrensd'}`, n)));
    rs.value = rsel;
    const r = b.regions[rsel];
    $('regForm').classList.toggle('empty', !r);
    $('regAdd').disabled = !editable;
    $('regDel').disabled = !editable || !r;
    if (!r) return;
    for (const el of document.querySelectorAll('#regForm [data-r]')) {
      el.value = r[el.dataset.r][+el.dataset.e];
      el.max = b.nCPs['ijk'.indexOf(el.dataset.r)] - 1;
      el.disabled = !editable;
    }
    $('regMode').value = r.mode;
    $('regMode').disabled = !editable;
    $('regBounds').classList.toggle('off', r.mode === 'fixed');
    for (const el of document.querySelectorAll('#regForm [data-b]')) {
      const v = r[el.dataset.b][+el.dataset.a];
      el.value = v == null ? '' : +(v * s).toPrecision(6);
      el.disabled = !editable || r.mode === 'fixed';
    }
  }

  function info() {
    const b = model.boxes[sel];
    const [nu, nv, nw] = b.nCPs;
    let free = 0, fixed = 0;
    for (let k = 0; k < nw; k++) for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
      const st = cpState(b, i, j, k);
      if (st === 'fixed') fixed++; else free++;
    }
    const s = scale();
    const sp = [0, 1, 2].map((a) => nl((b.upper[a] - b.lower[a]) / (b.nCPs[a] - 1) * s, 3));
    const { inside, outside } = surfaceCoverage();
    $('boxInfo').textContent = `${nu}×${nv}×${nw} = ${nu * nv * nw} controlepunten, ${free} beweegbaar (blauw/oranje), `
      + `${fixed} vast (grijs). Afstand ${sp.join(' · ')} ${unit()}. Oppervlakpunten in deze box: ${inside[sel]}.`;
    const warn = [];
    for (let a = 0; a < model.boxes.length; a++) for (let c = a + 1; c < model.boxes.length; c++) {
      if (overlaps(model.boxes[a], model.boxes[c])) {
        warn.push(`⚠ ${model.boxes[a].name} en ${model.boxes[c].name} overlappen: OpenFOAM telt hun vervormingen op.`);
      }
    }
    if (outside) warn.push(`⚠ ${outside} oppervlakpunten liggen in geen enkele box en kunnen niet bewegen.`);
    $('boxWarn').textContent = warn.join(' ');
  }

  function surfaceCoverage() {
    const d = ctx.getData(), s = scale();
    const p = d.cycles[0].positions;
    const inside = model.boxes.map(() => 0);
    let outside = 0;
    for (let v = 0; v < d.nPoints; v++) {
      let any = false;
      model.boxes.forEach((b, bi) => {
        if ([0, 1, 2].every((a) => p[3 * v + a] / s >= b.lower[a] && p[3 * v + a] / s <= b.upper[a])) { inside[bi]++; any = true; }
      });
      if (!any) outside++;
    }
    return { inside, outside };
  }

  function changed() {
    dirty = true;
    state('Niet opgeslagen wijzigingen.');
    rebuild3D();
    info();
    ctx.onBoxesChanged();
  }

  function readField(el) {
    const b = model.boxes[sel];
    const f = el.dataset.f, a = +el.dataset.a;
    if (el.type === 'checkbox') { b[f][a] = el.checked; return true; }
    const v = Number(el.value);
    if (!Number.isFinite(v) || el.value === '') return false;
    if (f === 'lower' || f === 'upper') {
      const x = v / scale();
      const other = f === 'lower' ? b.upper[a] : b.lower[a];
      if (f === 'lower' ? x >= other : x <= other) return false;   // keep lower < upper
      b[f][a] = x;
    } else if (f === 'nCPs') {
      if (!Number.isInteger(v) || v < 2 || v > 60 || b.degree[a] > v - 1) return false;
      b.nCPs[a] = v;
      // keep fixed slices possible
      for (const face of FACES.filter((fc) => fc[0] === 'uvw'[a])) b.confineSlices[face] = Math.min(b.confineSlices[face], Math.floor(v / 2));
      for (const r of b.regions || []) { const key = 'ijk'[a]; r[key] = [Math.min(r[key][0], v - 1), Math.min(r[key][1], v - 1)]; }
    } else if (f === 'degree') {
      if (!Number.isInteger(v) || v < 1 || v > 5 || v > b.nCPs[a] - 1) return false;
      b.degree[a] = v;
    }
    return true;
  }

  for (const el of document.querySelectorAll('#boxForm [data-f]')) {
    el.addEventListener('change', () => { if (readField(el)) changed(); else fillForm(); });
  }
  for (const el of document.querySelectorAll('#boxForm [data-s]')) {
    el.addEventListener('change', () => {
      const v = Number(el.value), b = model.boxes[sel];
      if (Number.isInteger(v) && v >= 0 && v <= Math.floor(b.nCPs['uvw'.indexOf(el.dataset.s[0])] / 2)) {
        b.confineSlices[el.dataset.s] = v;
        changed();
      } else fillForm();
    });
  }
  $('bBoundary').addEventListener('change', (e) => { model.boxes[sel].confineBoundaryControlPoints = e.target.checked; changed(); });
  $('bMaxDisp').addEventListener('change', (e) => {
    const v = e.target.value === '' ? null : Number(e.target.value) / scale();
    if (v === null || (Number.isFinite(v) && v > 0)) { model.boxes[sel].maxDisplacement = v; changed(); } else fillForm();
  });

  // regions
  $('regSel').addEventListener('change', (e) => { rsel = +e.target.value; fillRegion(); });
  $('regAdd').addEventListener('click', () => {
    const b = model.boxes[sel];
    b.regions.push({ i: [0, b.nCPs[0] - 1], j: [0, b.nCPs[1] - 1], k: [0, b.nCPs[2] - 1], mode: 'fixed', lower: [null, null, null], upper: [null, null, null] });
    rsel = b.regions.length - 1;
    changed();
    fillRegion();
  });
  $('regDel').addEventListener('click', () => {
    model.boxes[sel].regions.splice(rsel, 1);
    rsel = Math.max(0, rsel - 1);
    changed();
    fillRegion();
  });
  for (const el of document.querySelectorAll('#regForm [data-r]')) {
    el.addEventListener('change', () => {
      const b = model.boxes[sel], r = b.regions[rsel];
      const a = 'ijk'.indexOf(el.dataset.r), e = +el.dataset.e, v = Number(el.value);
      const rng = [...r[el.dataset.r]];
      rng[e] = v;
      if (Number.isInteger(v) && v >= 0 && v <= b.nCPs[a] - 1 && rng[0] <= rng[1]) { r[el.dataset.r] = rng; changed(); }
      fillRegion();
    });
  }
  $('regMode').addEventListener('change', (e) => { model.boxes[sel].regions[rsel].mode = e.target.value; changed(); fillRegion(); });
  for (const el of document.querySelectorAll('#regForm [data-b]')) {
    el.addEventListener('change', () => {
      const r = model.boxes[sel].regions[rsel], key = el.dataset.b, a = +el.dataset.a;
      const v = el.value === '' ? null : Number(el.value) / scale();
      if (v === null || (Number.isFinite(v) && (key === 'lower' ? v <= 0 : v >= 0))) { r[key][a] = v; changed(); }
      fillRegion();
    });
  }
  $('bName').addEventListener('change', (e) => {
    const name = e.target.value.trim();
    if (/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(name) && !model.boxes.some((b, i) => i !== sel && b.name === name)) {
      model.boxes[sel].name = name;
      changed();
      fillForm();
    } else {
      e.target.value = model.boxes[sel].name;
      state('Naam: begin met een letter, alleen letters, cijfers en _, en uniek.');
    }
  });
  $('boxSel').addEventListener('change', (e) => { sel = +e.target.value; rsel = 0; rebuild3D(); fillForm(); });
  $('showLattice').addEventListener('change', rebuild3D);

  $('boxAdd').addEventListener('click', () => {
    // around the initial surface, with room to deform
    const d = ctx.getData(), s = scale(), p = d.cycles[0].positions;
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (let v = 0; v < d.nPoints; v++) for (let a = 0; a < 3; a++) {
      lo[a] = Math.min(lo[a], p[3 * v + a] / s); hi[a] = Math.max(hi[a], p[3 * v + a] / s);
    }
    const pad = [0, 1, 2].map((a) => 0.3 * (hi[a] - lo[a]));
    let k = model.boxes.length + 1;
    while (model.boxes.some((b) => b.name === `box${k}`)) k++;
    model.boxes.push({
      name: `box${k}`, type: 'cartesian', definition: 'axisAligned',
      lower: lo.map((x, a) => +(x - pad[a]).toPrecision(6)), upper: hi.map((x, a) => +(x + pad[a]).toPrecision(6)),
      nCPs: [8, 8, 8], degree: [3, 3, 3], confineMovement: [false, false, false],
      confineBoundaryControlPoints: true, confineSlices: Object.fromEntries(FACES.map((f) => [f, 0])),
      maxDisplacement: null, regions: [],
    });
    sel = model.boxes.length - 1;
    changed();
    fillForm();
  });
  $('boxFromPaint').addEventListener('click', () => {
    const d = ctx.getData(), spans = Number($('fpSpans').value);
    if (!Number.isInteger(spans) || spans < 2 || spans > 20) { state('Afstanden over verf: een geheel getal van 2 tot 20.'); return; }
    const f = boxFromPaint(d.cycles[0].positions, ctx.getPaint().allowed, scale(), spans, ctx.paintMax());
    if (!f) { state('Niets geverfd als toegestaan: eerst spuiten met Toegestaan.'); return; }
    const replace = $('fpReplace').checked;
    if (replace) model.boxes = [];
    let k = 1;
    while (model.boxes.some((b) => b.name === `paintBox${k}`)) k++;
    model.boxes.push({
      name: `paintBox${k}`, type: 'cartesian', definition: 'axisAligned',
      lower: f.lower, upper: f.upper, nCPs: f.nCPs, degree: [3, 3, 3], confineMovement: [false, false, false],
      confineBoundaryControlPoints: true, confineSlices: Object.fromEntries(FACES.map((fc) => [fc, 0])),
      maxDisplacement: null, regions: [],
    });
    sel = model.boxes.length - 1;
    rsel = 0;
    changed();
    fillForm();
    state(`${model.boxes[sel].name} gemaakt om ${f.painted} geverfde punten${replace ? ', bestaande boxen vervangen' : ''}. Nog niet opgeslagen.`);
  });
  $('boxDel').addEventListener('click', () => {
    if (model.boxes.length < 2) return;
    model.boxes.splice(sel, 1);
    sel = Math.max(0, sel - 1);
    changed();
    fillForm();
  });

  async function save() {
    const res = await fetch(`api/boxes/${caseId}`, {
      method: 'PUT', body: JSON.stringify(model), headers: { 'Content-Type': 'application/json' },
    });
    const msg = await res.json();
    if (!res.ok) { state(`Opslaan mislukt: ${msg.error}`); return false; }
    dirty = false;
    state(`Opgeslagen in cases/${caseId}/boxes.json. ./run.sh gebruikt deze boxen bij de volgende run.`);
    return true;
  }
  $('boxSave').addEventListener('click', save);
  $('boxGen').addEventListener('click', async () => {
    if (dirty && !(await save())) return;
    const res = await fetch(`api/boxes/${caseId}/dynamicMeshDict`, { method: 'POST' });
    const msg = await res.json();
    state(res.ok ? `Geschreven: ${msg.written}.` : `Schrijven mislukt: ${msg.error}`);
  });
  $('boxDl').addEventListener('click', async () => {
    if (dirty && !(await save())) return;
    const res = await fetch(`api/boxes/${caseId}/dynamicMeshDict`);
    if (!res.ok) { state(`Download mislukt: ${(await res.json()).error}`); return; }
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement('a'), { href: url, download: 'dynamicMeshDict' });
    a.click();
    URL.revokeObjectURL(url);
  });

  // ------------------------------------------------------------ hover: (i, j, k)
  const ray = new THREE.Raycaster();
  function hover(e, ndc) {
    if (!pickables.length) return null;
    ray.setFromCamera(ndc, ctx.camera);
    ray.params.Points.threshold = 0.012 * ctx.modelRadius();
    const hit = ray.intersectObjects(pickables, false)[0];
    if (!hit) return null;
    const { box, ijk } = hit.object.userData;
    const [i, j, k, st, ax] = ijk[hit.index];
    if (st === 'fixed') return `${box.name} (i ${i}, j ${j}, k ${k}): vast`;
    const s = scale(), f = (x) => (x > 0 ? '+' : x < 0 ? '−' : '') + nl(Math.abs(x) * s, 2);
    const txt = ax.map(([l, h], a) => {
      const c = 'xyz'[a];
      if (l === 0 && h === 0) return `${c} vast`;
      if (!Number.isFinite(l) && !Number.isFinite(h)) return `${c} vrij`;
      return `${c} ${Number.isFinite(l) ? f(l) : '−∞'} … ${Number.isFinite(h) ? f(h) : '+∞'}`;
    });
    return `${box.name} (i ${i}, j ${j}, k ${k}): ${txt.join(', ')} ${unit()}`;
  }

  // ------------------------------------------------------------ load
  async function load(id, apiAvailable) {
    caseId = id;
    model = null;
    sel = 0;
    dirty = false;
    editable = false;
    if (apiAvailable && !id.startsWith('archive/')) {
      try {
        const res = await fetch(`api/boxes/${id}`, { cache: 'no-cache' });
        const msg = await res.json();
        if (res.ok) {
          model = msg.model;
          editable = true;
          state(msg.source === 'boxes.json' ? `Boxen uit cases/${id}/boxes.json.`
            : 'Boxen uit de huidige dynamicMeshDict. Na opslaan staan ze in boxes.json.');
        } else state(`Boxen laden mislukt: ${msg.error}`);
      } catch (err) {
        state(`Boxen laden mislukt: ${err.message}`);
      }
    } else {
      state('Alleen via de viewer-server te bewerken.');
    }
    rebuild3D();
    fillForm();
  }

  return {
    load,
    hover,
    lattices: () => (model ? model.boxes.map(lattice) : null),
    boxes: () => (model ? model.boxes : null),
    clear: () => { model = null; group.clear(); pickables = []; },
  };
}
