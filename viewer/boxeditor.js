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
      let c = 0;
      for (let k = 0; k < nw; k++) for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
        pos.set([L.axes[0][i] * s, L.axes[1][j] * s, L.axes[2][k] * s], 3 * c);
        const st = cpState(b, i, j, k);
        (st === 'fixed' ? COL_FIXED : st === 'partial' ? COL_PART : COL_FREE).toArray(col, 3 * c);
        ijk.push([i, j, k, st]);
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
    for (const id of ['bName', 'bBoundary', 'boxAdd', 'boxDel', 'boxSave', 'boxGen', 'boxDl']) $(id).disabled = !editable;
    $('boxDel').disabled = !editable || model.boxes.length < 2;
    info();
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
  $('boxSel').addEventListener('change', (e) => { sel = +e.target.value; rebuild3D(); fillForm(); });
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
    });
    sel = model.boxes.length - 1;
    changed();
    fillForm();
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
    const [i, j, k, st] = ijk[hit.index];
    const label = { fixed: 'vast', partial: 'deels vast', free: 'beweegbaar' }[st];
    return `${box.name} (i ${i}, j ${j}, k ${k}): ${label}`;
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
    clear: () => { model = null; group.clear(); pickables = []; },
  };
}
