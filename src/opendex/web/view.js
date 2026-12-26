// SPDX-License-Identifier: GPL-3.0-or-later
// Draws materials, models and HDRIs, both for the small previews (thumb) and the big viewer (show).
import * as THREE from 'three';
import { OrbitControls } from './three/controls/OrbitControls.js';
import { RoomEnvironment } from './three/environments/RoomEnvironment.js';
import { EXRLoader } from './three/loaders/EXRLoader.js';
import { HDRLoader } from './three/loaders/HDRLoader.js';
import { TGALoader } from './three/loaders/TGALoader.js';

const say = (what, data = {}) => {
  console.log('AS:' + JSON.stringify({ what, ...data }));
  if (parent !== window) parent.postMessage({ what, ...data }, location.origin);     // (the phone app's screens)
};
const canvas = document.getElementById('c');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'low-power', preserveDrawingBuffer: true });
renderer.toneMapping = THREE.NeutralToneMapping;
const pmrem = new THREE.PMREMGenerator(renderer);
const studio = pmrem.fromScene(new RoomEnvironment(), 0.03).texture;
canvas.addEventListener('webglcontextlost', () => say('lost'));

let current = null;                       // what's on screen: {scene, camera, spec}
const plain = s => (s || '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
const extOf = u => u.split('?')[0].split('.').pop().toLowerCase();

function newScene() {
  const scene = new THREE.Scene();
  scene.environment = studio;
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(-3, 4, 3);
  scene.add(sun);
  return scene;
}

function dispose(root) {
  root?.traverse?.(o => {
    o.geometry?.dispose();
    for (const m of [].concat(o.material || [])) {
      for (const v of Object.values(m)) if (v?.isTexture && v !== studio) v.dispose();
      m.dispose();
    }
  });
  if (root?.background?.isTexture) root.background.dispose();
}

async function loadTexture(url, colour) {
  const ext = extOf(url);
  const loader = ext === 'exr' ? new EXRLoader() : ext === 'hdr' ? new HDRLoader() : new THREE.TextureLoader();
  const t = await loader.loadAsync(url);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  if (colour && ext !== 'exr' && ext !== 'hdr') t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

// one picture with occlusion, roughness and metal in red, green and blue, out of maps that
// store them some other way. from: {r|g|b: [texture, channel 0-3, invert]}
function compose(from) {
  const parts = Object.entries(from).filter(([, v]) => v[0]?.image && !v[0].isDataTexture);
  if (!parts.length) return null;
  const w = Math.min(2048, Math.max(...parts.map(p => p[1][0].image.width)));
  const h = Math.min(2048, Math.max(...parts.map(p => p[1][0].image.height)));
  const c = new OffscreenCanvas(w, h), g = c.getContext('2d', { willReadFrequently: true });
  const out = new ImageData(w, h);
  for (let i = 0; i < out.data.length; i += 4) { out.data[i] = 255; out.data[i + 1] = 180; out.data[i + 3] = 255; }
  for (const [to, [tex, ch, invert]] of parts) {
    g.clearRect(0, 0, w, h);
    g.drawImage(tex.image, 0, 0, w, h);
    const d = g.getImageData(0, 0, w, h).data, o = 'rgb'.indexOf(to);
    for (let i = 0; i < d.length; i += 4) out.data[i + o] = invert ? 255 - d[i + ch] : d[i + ch];
  }
  g.putImageData(out, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  return t;
}

async function makeMaterial(maps, side = THREE.FrontSide) {
  const t = {};
  await Promise.all(Object.entries(maps).map(async ([kind, url]) => {
    try { t[kind] = await loadTexture(url, kind === 'color' || kind === 'emission' || kind === 'sheen'); }
    catch { /* a broken file: draw the material without it */ }
  }));
  if (!Object.keys(t).length) throw new Error('none of its files can be read');
  const m = new THREE.MeshPhysicalMaterial({ side, roughness: 0.6, metalness: 0 });
  if (t.color) m.map = t.color;
  const normal = t.normal || t.normal_dx;
  if (normal) {
    m.normalMap = normal;
    if (!t.normal) m.normalScale.y = -1;
  } else if (t.bump || t.height) {
    m.bumpMap = t.bump || t.height;
    m.bumpScale = 2;
  }
  const packed = t.arm || t.metalrough || t.ao_rough;
  const rough = t.roughness || packed;
  const metal = t.metallic || t.arm || t.metalrough;
  const ao = t.ao || t.arm || t.ao_rough;
  let mixed = null;
  if (t.rma) mixed = compose({ g: [t.rma, 0], b: [t.rma, 1], r: [t.rma, 2] });
  else if (t.maskmap) mixed = compose({ b: [t.maskmap, 0], r: [t.maskmap, 1], g: [t.maskmap, 3, true] });
  else if (t.metalsmooth) mixed = compose({ b: [t.metalsmooth, 0], g: [t.metalsmooth, 3, true] });
  else if (t.gloss && !rough) mixed = compose({ g: [t.gloss, 0, true] });
  if (rough || (mixed && !metal)) { m.roughnessMap = rough || mixed; m.roughness = 1; }
  else if (mixed) { m.roughnessMap = mixed; m.roughness = 1; }
  if (metal || t.rma || t.maskmap || t.metalsmooth) { m.metalnessMap = metal || mixed; m.metalness = 1; }
  if (ao || t.rma || t.maskmap) m.aoMap = ao || mixed;
  if (t.opacity) { m.alphaMap = t.opacity; m.alphaTest = 0.4; m.side = THREE.DoubleSide; }
  if (t.emission) { m.emissiveMap = t.emission; m.emissive.set(0xffffff); }
  return m;
}

function repeatAll(m, x, y) {
  for (const v of new Set(Object.values(m))) if (v?.isTexture) { v.repeat.set(x, y); v.needsUpdate = true; }
}

async function materialScene(maps, how) {
  const scene = newScene();
  const m = await makeMaterial(maps);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 200);
  if (how === 'tiled') {
    repeatAll(m, 12, 12);
    const plane = new THREE.Mesh(new THREE.PlaneGeometry(12, 12), m);
    plane.rotation.x = -Math.PI / 2;
    scene.add(plane);
    camera.position.set(0, 1.7, 5.2);
  } else {
    repeatAll(m, 2, 1);
    const ball = new THREE.Mesh(new THREE.SphereGeometry(1, 96, 64), m);
    ball.rotation.y = -0.6;
    scene.add(ball);
    camera.position.set(0, 0.35, 4.05);
  }
  camera.lookAt(0, 0, 0);
  return { scene, camera, target: new THREE.Vector3() };
}

// ---- models ------------------------------------------------------------------------------

const LOADERS = {
  fbx: async m => new (await import('./three/loaders/FBXLoader.js')).FBXLoader(m),
  obj: async m => new (await import('./three/loaders/OBJLoader.js')).OBJLoader(m),
  stl: async m => new (await import('./three/loaders/STLLoader.js')).STLLoader(m),
  ply: async m => new (await import('./three/loaders/PLYLoader.js')).PLYLoader(m),
  dae: async m => new (await import('./three/loaders/ColladaLoader.js')).ColladaLoader(m),
  gltf: async m => {
    const { GLTFLoader } = await import('./three/loaders/GLTFLoader.js');
    const { DRACOLoader } = await import('./three/loaders/DRACOLoader.js');
    return new GLTFLoader(m).setDRACOLoader(new DRACOLoader(m).setDecoderPath('./three/libs/draco/gltf/'));
  },
  usd: async m => new (await import('./three/loaders/USDLoader.js')).USDLoader(m),
};
LOADERS.glb = LOADERS.gltf;
LOADERS.usda = LOADERS.usdc = LOADERS.usdz = LOADERS.usd;

// Points a model at its textures by file name, wherever the file says they are.
function resolver(spec) {
  const byStem = {};
  for (const [name, url] of Object.entries(spec.files || {})) if (!/\.(bin|mtl)$/.test(name)) byStem[name.replace(/\.[^.]+$/, '')] ??= url;
  return url => {
    if (/^(blob|data):/.test(url) || url.includes('/web/') || url === spec.model || url === spec.mtl) return url;
    let name = url.split(/[\\/]/).pop();
    try { name = decodeURIComponent(name); } catch { /* a stray % */ }
    name = name.split(/[\\/]/).pop().split('?')[0].toLowerCase();
    return spec.files?.[name] || byStem[name.replace(/\.[^.]+$/, '')] || url;
  };
}

function standard(m) {          // the older material kinds don't react to the studio light
  if (!m.isMeshPhongMaterial && !m.isMeshLambertMaterial) return m;
  const s = new THREE.MeshStandardMaterial({
    name: m.name, color: m.color, map: m.map, normalMap: m.normalMap, bumpMap: m.bumpMap, aoMap: m.aoMap,
    alphaMap: m.alphaMap, emissive: m.emissive, emissiveMap: m.emissiveMap, opacity: m.opacity,
    transparent: m.transparent, side: THREE.DoubleSide, vertexColors: m.vertexColors, roughness: 0.65,
  });
  if (m.map) { s.color.set(0xffffff); m.map.colorSpace = THREE.SRGBColorSpace; }
  if (s.opacity < 0.05) { s.opacity = 1; s.transparent = false; }     // many files say "invisible" by mistake
  return s;
}

// same rules as match_set() in library.py
function matchSet(name, sets, alone) {
  const m = plain(name);
  let best = null, score = 0;
  for (const s of sets) {
    const n = plain(s.name);
    if (!n || !m) continue;
    const p = n === m ? 3 : m.length > 2 && n.endsWith(m) ? 2
      : m.length > 3 && n.length > 3 && (m.includes(n) || n.includes(m)) ? 1 : 0;
    if (p > score) { best = s; score = p; }
  }
  return best || (alone && sets.length === 1 ? sets[0] : null);
}

async function modelScene(spec) {
  const manager = new THREE.LoadingManager();
  manager.setURLModifier(resolver(spec));
  manager.addHandler(/\.tga$/i, new TGALoader(manager));
  manager.addHandler(/\.exr$/i, new EXRLoader(manager));
  let started = 0, ended = 0;
  const start = manager.itemStart, end = manager.itemEnd;
  manager.itemStart = u => { started++; start(u); };
  manager.itemEnd = u => { ended++; end(u); };

  if (!LOADERS[spec.ext]) throw new Error(`no preview for .${spec.ext} files`);
  const loader = await LOADERS[spec.ext](manager);
  if (spec.ext === 'obj' && spec.mtl) {
    try {
      const { MTLLoader } = await import('./three/loaders/MTLLoader.js');
      const mtl = await new MTLLoader(manager).loadAsync(spec.mtl);
      mtl.preload();
      loader.setMaterials(mtl);
    } catch { /* fine without */ }
  }
  let root = await loader.loadAsync(spec.model);
  if (root.scene) root = root.scene;
  if (root.isBufferGeometry) {
    if (!root.attributes.normal) root.computeVertexNormals();
    const mesh = new THREE.Mesh(root, new THREE.MeshStandardMaterial({
      color: root.attributes.color ? 0xffffff : 0xb9bcc0, roughness: 0.6,
      vertexColors: !!root.attributes.color, side: THREE.DoubleSide }));
    if (spec.ext === 'stl' || spec.ext === 'ply') mesh.rotation.x = -Math.PI / 2;
    root = new THREE.Group().add(mesh);
  }
  for (let i = 0; i < 300 && ended < started; i++) await new Promise(r => setTimeout(r, 50));

  const meshes = [], materials = new Map();
  root.traverse(o => {
    if (o.isLight) o.visible = false;
    if (o.isMesh || o.isPoints || o.isLine) meshes.push(o);
  });
  if (!meshes.length) throw new Error('there is nothing to see in this file');
  for (const o of meshes) if (o.isMesh) for (const m of [].concat(o.material)) materials.set(m, null);
  const alone = materials.size === 1;
  const withUvs = new Set();
  for (const o of meshes) if (o.isMesh && o.geometry.attributes.uv) for (const m of [].concat(o.material)) withUvs.add(m);
  let triangles = 0;
  for (const m of [...materials.keys()]) {
    const s = standard(m);
    for (const [k, v] of Object.entries(s)) if (v?.isTexture && !v.image) s[k] = null;   // didn't load
    let set = null;
    if (!s.map && !s.vertexColors && withUvs.has(m)) set = matchSet(m.name, spec.sets || [], alone);
    if (set) {
      try {
        const full = await makeMaterial(set.maps, THREE.DoubleSide);
        full.name = m.name;
        for (const v of new Set(Object.values(full))) if (v?.isTexture && spec.ext.startsWith('gl')) { v.flipY = false; v.needsUpdate = true; }
        materials.set(m, full);
        continue;
      } catch { /* keep its own */ }
    }
    materials.set(m, s);
  }
  for (const o of meshes) {
    if (!o.isMesh) continue;
    o.frustumCulled = false;
    o.material = Array.isArray(o.material) ? o.material.map(m => materials.get(m)) : materials.get(o.material);
    const g = o.geometry;
    if (!g.attributes.normal) g.computeVertexNormals();
    triangles += (g.index ? g.index.count : g.attributes.position?.count || 0) / 3;
  }

  const scene = newScene();
  scene.add(root);
  scene.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(root, true);
  if (box.isEmpty() || !isFinite(box.min.x + box.max.x)) throw new Error('there is nothing to see in this file');
  const ball = box.getBoundingSphere(new THREE.Sphere());
  const size = box.getSize(new THREE.Vector3());
  const holder = new THREE.Group();
  const k = 1 / (ball.radius || 1);
  scene.add(holder.add(root));
  holder.scale.setScalar(k);
  holder.position.copy(ball.center).multiplyScalar(-k);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 100);
  // flat things (a leaf, a sign) are looked at from the front, not from the edge
  const thin = size.x < 0.15 * Math.max(size.y, size.z);
  camera.position.set(thin ? 3.3 : 2, 1.35, thin ? 1.6 : 3.1).setLength(3.95);
  camera.lookAt(0, 0, 0);
  // come closer until the model fills the picture
  scene.updateMatrixWorld(true);
  camera.updateMatrixWorld(true);
  const c = new THREE.Vector3(), half = Math.tan(THREE.MathUtils.degToRad(15)) * 0.94;
  let need = 0;
  for (let i = 0; i < 8; i++) {
    c.set(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z)
      .sub(ball.center).multiplyScalar(k).applyMatrix4(camera.matrixWorldInverse);
    need = Math.max(need, Math.max(Math.abs(c.x), Math.abs(c.y)) / half + c.z + 3.95);
  }
  camera.position.setLength(Math.max(0.5, need));
  return { scene, camera, target: new THREE.Vector3(), triangles: Math.round(triangles),
    textured: [...materials.values()].some(m => m.map) };
}

async function hdriScene(url, inside) {
  const tex = await loadTexture(url, true);
  tex.mapping = THREE.EquirectangularReflectionMapping;
  tex.wrapS = tex.wrapT = THREE.ClampToEdgeWrapping;
  const scene = new THREE.Scene();
  if (inside) {
    scene.background = tex;
    const camera = new THREE.PerspectiveCamera(70, 1, 0.01, 100);
    camera.position.set(0, 0, 0.01);
    return { scene, camera, target: new THREE.Vector3(), inside };
  }
  tex.mapping = THREE.UVMapping;
  scene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 1), new THREE.MeshBasicMaterial({ map: tex })));
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 2);
  camera.position.z = 1;
  return { scene, camera, target: new THREE.Vector3() };
}

function build(spec, how) {
  if (how === 'none') return Promise.reject(new Error('no preview, ' + spec.why));
  if (spec.type === 'material') return materialScene(spec.maps, how);
  if (spec.type === 'model') return modelScene(spec);
  return hdriScene(spec.url, how === 'inside');
}

// ---- small previews ------------------------------------------------------------------------

// A model without a single visible triangle draws nothing at all.
function isEmpty(from) {
  const c = document.createElement('canvas');
  c.width = c.height = 64;
  const g = c.getContext('2d');
  g.drawImage(from, 0, 0, 64, 64);
  return !g.getImageData(0, 0, 64, 64).data.some((v, i) => i % 4 === 3 && v);
}

window.thumb = async (id, spec, size) => {
  let made = null;
  try {
    made = await build(spec, '');
    renderer.setPixelRatio(1);
    renderer.setSize(size, size, false);
    renderer.setClearColor(0, 0);
    renderer.render(made.scene, made.camera);
    if (spec.type === 'model' && isEmpty(canvas)) throw new Error('nothing to see');
    window.result = canvas.toDataURL('image/png');
    say('thumb', { id, ok: true, triangles: made.triangles || 0, textured: !!made.textured });
  } catch (e) {
    say('thumb', { id, ok: false, error: String(e?.message || e).slice(0, 300) });
  } finally {
    dispose(made?.scene);
  }
};

// ---- the big viewer --------------------------------------------------------------------------

const flat = document.getElementById('flat'), flatImg = document.getElementById('flatimg');
const note = document.getElementById('note'), strip = document.getElementById('strip');
let controls = null, turn = 0, views = [], at = 0;

function resize() {
  if (!document.body.classList.contains('viewer')) return;
  const w = innerWidth, h = innerHeight;
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  renderer.setSize(w, h);
  if (current?.camera.isPerspectiveCamera) {
    const c = current.camera;
    c.aspect = w / h;
    if (!current.inside) c.fov = w < h ? 2 * THREE.MathUtils.radToDeg(Math.atan(Math.tan(THREE.MathUtils.degToRad(15)) * h / w)) : 34;
    c.updateProjectionMatrix();
  }
  draw();
}
let pending = false;
function draw() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => { pending = false; if (current) renderer.render(current.scene, current.camera); });
}
addEventListener('resize', resize);

function clear() {
  controls?.dispose();
  controls = null;
  dispose(current?.scene);
  current = null;
  renderer.setClearColor(0x17191c, 1);
  renderer.clear();
}

async function look(i) {
  at = (i + views.length) % views.length;
  [...strip.children].forEach((b, n) => b.classList.toggle('on', n === at));
  const view = views[at], mine = ++turn;
  flat.hidden = view.how !== 'flat';
  canvas.style.visibility = view.how === 'flat' ? 'hidden' : 'visible';
  note.hidden = false;
  note.textContent = 'Loading…';
  clear();
  try {
    if (view.how === 'flat') {
      flatImg.src = '';
      flatImg.src = view.url;
      await flatImg.decode();
      if (mine !== turn) return;
    } else {
      const made = await build(view.spec, view.how);
      if (mine !== turn) { dispose(made.scene); return; }
      current = made;
      controls = new OrbitControls(made.camera, canvas);
      controls.target.copy(made.target);
      controls.zoomSpeed = 2;
      if (made.inside) { controls.enableZoom = controls.enablePan = false; controls.rotateSpeed = -0.4; }
      if (view.how === 'tiled') controls.maxPolarAngle = Math.PI / 2 - 0.03;
      controls.addEventListener('change', draw);
      controls.update();
      resize();
      say('shown', { triangles: made.triangles || 0, textured: !!made.textured });
    }
    note.hidden = true;
    if (view.how === 'flat') say('shown', {});
  } catch (e) {
    if (mine !== turn) return;
    flat.hidden = true;
    const why = String(e?.message || '');
    note.textContent = "This one can't be shown: " + (/^(no|there|none) /.test(why) ? why : 'the file is damaged, or an unusual kind') + '.';
    say('failed', { error: String(e?.message || e).slice(0, 300) });
  }
}

window.show = spec => {
  document.body.classList.add('viewer');
  views = [];
  if (spec.type === 'material') {
    views.push({ label: 'Ball', how: 'ball', spec }, { label: 'Tiled', how: 'tiled', spec });
    for (const p of spec.pictures) views.push({ label: p.label, how: 'flat', url: p.url, small: p.small });
  } else if (spec.type === 'model') {
    views.push({ label: '3D', how: 'model', spec });
    for (const p of spec.pictures || []) views.push({ label: p.label, how: 'flat', url: p.url, small: p.small });
  } else if (spec.type === 'hdri') {
    views.push({ label: 'Inside', how: 'inside', spec }, { label: 'Flat', how: 'pano', spec });
  } else if (spec.type === 'none') {
    views.push({ label: '', how: 'none', spec });
  } else {
    views.push({ label: 'Picture', how: 'flat', url: spec.url });
  }
  strip.replaceChildren(...views.map((v, i) => {
    const b = document.createElement('button');
    b.title = v.label;
    if (v.small) b.style.backgroundImage = `url("${v.small}")`; else b.textContent = v.label;
    b.onclick = () => look(i);
    b.tabIndex = -1;
    return b;
  }));
  strip.hidden = views.length < 2;
  look(0);
};
window.nextView = d => views.length > 1 && look(at + d);
window.hide = () => { turn++; clear(); flatImg.src = ''; };
say('ready');
