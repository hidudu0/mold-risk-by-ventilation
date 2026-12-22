// Study Climate 시연 대시보드: 스캔한 방 + 센서 + 벽 표면의 결로·곰팡이 가능성 색.
// serve.py가 주는 것: /api/config (방·보드·스캔 이름), /api/state (센서 최신 값, 15분 기록, 방 평균), /scan/<이름>.glb
// 좌표: config는 방 모서리 0,0,0, x 가로, y 세로, z 위 (scan_fix.py, process.py와 같음).
//       three.js는 y가 위라서 방 (x, y, 높이) → three (x, 높이, -y). glb도 이 변환으로 저장돼 있다.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { DRACOLoader } from 'three/addons/loaders/DRACOLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { tr, lang, setLang } from './i18n.js';

const POLL_MS = 3000;        // 서버에 묻는 간격
const TWEEN_MS = 3000;       // 새 값으로 부드럽게 넘어가는 시간
const CUT = 0.12;            // dollhouse: 카메라 쪽 벽에서 이만큼 안쪽까지 잘라 방 속을 보여줌 (m)
const SHIFT = 0.09;          // 방을 화면 가운데보다 왼쪽으로 (화면 폭 비율, style.css --shift와 같게)
const SCAN_DIM = 0xb0b0b0;   // 스캔 텍스처 밝기
const MAX_S = 8;             // 셰이더에 넘기는 센서 최대 개수
// 방 평균 습도 상태. 곰팡이 기준은 경험칙: 70 % 넘게 오래 가면 주의, 80 % 넘으면 위험
const LEVELS = [[40, '건조', '#3DDC97'], [60, '적정', '#3DDC97'], [70, '습함', '#4DA3FF'],
  [80, '곰팡이 주의', '#FFB547'], [Infinity, '곰팡이 위험', '#FF5D5D']];
// 결로·곰팡이: 벽 표면 기준 (surface_model.py와 같은 판정). 표면 온도 센서가 없어 공기보다 SURF_DT만큼 차갑다고 가정
const SURF_DT = 3;           // ponytail: 고정 가정. 적외선 온도계로 잰 벽 온도가 있으면 그 차이로 바꾼다
const psat = T => 611.2 * Math.exp(17.62 * T / (243.12 + T));  // Pa, process.py와 같은 Magnus 식
const COND = [[0, '생김', '#3D7BFF'], [2, '직전', '#9CCBFF'], [Infinity, '없음', '#8A93A0']];   // 벽 온도 − 이슬점 (°C)
const MOLD = [[4, '높음', '#A47BF0'], [12, '주의', '#C9B8F0'], [Infinity, '낮음', '#8A93A0']];  // 곰팡이가 자라기 시작까지 (주)
const grade = (v, table) => table.find(([max]) => v <= max);
// 3D 색: 결로 = 투명(여유 4 °C 이상) → 진한 파랑(0 이하), 곰팡이 = 투명(12주 넘음·안 자람) → 진한 보라(1주 안)
const tCond = m => clamp((4 - m) / 4, 0, 1);
const tMold = wk => clamp(Math.log(12 / wk) / Math.log(12), 0, 1);
const MODES = {  // 버튼 → 3D 색. 범례 글자도 여기서
  cond: { table: COND, ramp: ['#BFE0FF', '#5AA0FF', '#1446E0'], bar: 'linear-gradient(90deg, transparent, #BFE0FF 20%, #5AA0FF, #1446E0)', cap: '결로 · 여유 = 벽 온도 − 이슬점', keys: ['없음 · 여유 2 °C 넘음', '직전 · 0–2 °C', '생김 · 0 이하'] },
  mold: { table: MOLD, ramp: ['#D9CCF7', '#8466C4', '#4A2A8C'], bar: 'linear-gradient(90deg, transparent, #D9CCF7 20%, #8466C4, #4A2A8C)', cap: '곰팡이 · 지금 상태가 계속되면 자라기 시작까지', keys: ['낮음 · 12주 넘게, 안 자람', '주의 · 4–12주', '높음 · 4주 안'] },
};
// VTT 곰팡이 모델 (surface_model.py vtt_dM, 가장 민감한 재질 k1 = 1): 벽이 지금 상태로 계속되면
// 곰팡이가 처음 자라기(M = 1)까지 몇 주. 표면 습도가 임계값(20 °C 넘으면 80 %) 아래면 자라지 않음 = Infinity
function moldWeeks(Ts, RHs) {
  const crit = Ts <= 20 ? -0.00267 * Ts ** 3 + 0.160 * Ts ** 2 - 3.13 * Ts + 100 : 80;
  return RHs <= crit || Ts <= 0 ? Infinity : Math.exp(-0.68 * Math.log(Ts) - 13.9 * Math.log(RHs) + 66.02);  // 168 h × exp(…) = 주
}
const when = w => w === Infinity ? '안 자람' : w < 1 ? `${Math.max(1, Math.round(w * 7))}일 뒤` : `${Math.round(w)}주 뒤`;
function wall(T, RH) {  // 공기 온도·습도 → 벽 표면 추정. e = 수증기압 (벽 앞에서도 같다고 봄)
  const e = RH / 100 * psat(T), l = Math.log(e / 611.2), Ts = T - SURF_DT;
  const Td = 243.12 * l / (17.62 - l), rhs = Math.min(100, 100 * e / psat(Ts));
  return { e, Td, Ts, margin: Ts - Td, rhs, weeks: moldWeeks(Ts, rhs) };
}

const $ = id => document.getElementById(id);
const V = (x, y, h) => new THREE.Vector3(x, h, -y);   // 방 좌표 → three 좌표
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const r2 = v => Math.round(v * 100) / 100;
const fmt = (v, d) => v == null ? '--' : v.toFixed(d);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const setText = (e, s) => { if (e._s !== s) { e._s = s; e.textContent = s; } };  // _s = 한국어 원문 (영어 화면에서는 글자가 번역돼 있어서)
const ago = s => s < 60 ? Math.round(s) + '초' : s < 3600 ? Math.round(s / 60) + '분' : s < 86400 ? Math.round(s / 3600) + '시간' : Math.round(s / 86400) + '일';
const note = msg => setText($('hudNote'), msg);
function el(tag, cls, html, parent) {
  const e = document.createElement(tag);
  e.className = cls; e.innerHTML = html; parent.appendChild(e);
  return e;
}

// ---------- 3D 기본 ----------
const renderer = new THREE.WebGLRenderer({ canvas: $('gl'), antialias: true, alpha: true });  // 투명: 배경색은 CSS
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.localClippingEnabled = true;
renderer.autoClear = false;  // 장면 두 개(실시간 방, 화장실)를 한 캔버스에 겹쳐 그린다. 지우기는 프레임 처음에 한 번
const scene = new THREE.Scene();
const FOV = 30, SETUP_FOV = 10;  // 설정 중에는 좁은 화각: 평면도처럼 보여서 클릭한 곳 = 보드 위치
const camera = new THREE.PerspectiveCamera(FOV, 1, 0.05, 400);
const controls = new OrbitControls(camera, renderer.domElement);
Object.assign(controls, { enableDamping: true, autoRotate: true, autoRotateSpeed: 0.35, enablePan: false, maxPolarAngle: Math.PI * 0.46 });
const roomGroup = new THREE.Group(), sensorGroup = new THREE.Group(), helpers = new THREE.Group();
scene.add(roomGroup, sensorGroup, helpers);

const tmpColor = new THREE.Color();

// 결로·곰팡이 색: 스캔 표면 픽셀마다 센서 공기 값(온도, 수증기압)을 IDW로 섞고 (process.py interp와 같은 식),
// 벽 온도 = 공기 − SURF_DT로 판정. 경계값은 COND·MOLD 표와 같다. 안전 = 옅은 초록, 주의 = 주황, 위험 = 빨강
const riskUniforms = (mode, dt) => ({  // 장면마다 하나. uMode 0 결로, 1 곰팡이, 2 공기 습도 (화장실)
  uMode: { value: mode }, uN: { value: 0 }, uDT: { value: dt }, uPow: { value: 2 }, uAmt: { value: 1 },  // uAmt = 색 세기 (화장실: 작은 창에서 옅게)
  uLo: { value: 0 }, uHi: { value: 1 }, uBands: { value: 0 }, uFill: { value: 0 }, uGray: { value: 0 },  // 화장실 습도 (uMode 2)
  uRoom: { value: new THREE.Vector3() }, uS: { value: Array.from({ length: 6 }, () => new THREE.Vector2(1, 1)) },  // 화장실 결로·곰팡이 지도 (uMode 3)
  uM0: { value: null }, uM1: { value: null }, uM2: { value: null }, uM3: { value: null }, uM4: { value: null }, uM5: { value: null },
  uP: { value: Array.from({ length: MAX_S }, () => new THREE.Vector3()) },
  uT: { value: new Array(MAX_S).fill(20) }, uE: { value: new Array(MAX_S).fill(1000) },
  uC: { value: [] },  // 실시간 방: setMode()가 MODES[mode].ramp로 채운다
});
const risk = riskUniforms(0, SURF_DT);
const RISK_GLSL = `
  #define MAX_S ${MAX_S}
  uniform int uMode, uN; uniform float uDT, uPow, uAmt;
  uniform float uLo, uHi, uBands, uFill, uGray;
  uniform vec3 uRoom; uniform vec2 uS[6]; uniform sampler2D uM0, uM1, uM2, uM3, uM4, uM5;
  uniform vec3 uP[MAX_S]; uniform float uT[MAX_S]; uniform float uE[MAX_S];
  uniform vec3 uC[3];
  varying vec3 vW;
  vec3 ramp(float t) { return t < 0.5 ? mix(uC[0], uC[1], t * 2.0) : mix(uC[1], uC[2], t * 2.0 - 1.0); }
  // 결로 지도: 가장 가까운 벽·바닥·천장 면의 칸 값 (0–1). 순서 = surf.json faces (바닥, 천장, x=0, x=끝, y=0, y=끝)
  float mapT(out float fade) {
    vec3 r = vec3(vW.x, -vW.z, vW.y);  // three → 방 좌표
    float d[6] = float[6](abs(r.z), abs(uRoom.z - r.z), abs(r.x), abs(uRoom.x - r.x), abs(r.y), abs(uRoom.y - r.y));
    int k = 0;
    for (int i = 1; i < 6; i++) if (d[i] < d[k]) k = i;
    fade = 1.0 - smoothstep(0.1, 0.22, d[k]);  // 벽에서 먼 곳(세면대·변기 몸통)은 칠하지 않음
    vec2 uv = k < 2 ? r.xy : k < 4 ? r.yz : r.xz;
    vec2 st = vec2(uv.y / uS[k].x, uv.x / uS[k].y);
    if (k == 0) return texture(uM0, st).r;
    if (k == 1) return texture(uM1, st).r;
    if (k == 2) return texture(uM2, st).r;
    if (k == 3) return texture(uM3, st).r;
    if (k == 4) return texture(uM4, st).r;
    return texture(uM5, st).r;
  }
  vec3 riskColor(vec3 base) {
    float lum = dot(base, vec3(0.299, 0.587, 0.114));
    vec3 g = mix(base, vec3(lum), uGray);  // 화장실: 스캔 색을 빼서 칠한 색이 잘 보이게
    if (uMode == 3) {
      float fade, t = mapT(fade);
      return mix(g, ramp(t) * (0.55 + 0.7 * lum), uAmt * fade * uFill);  // 곰팡이는 uFill 0 → 원래 스캔 그대로  // 결로: 습도 a와 같은 색으로 벽 전체 (진한 파랑 = 물이 맺힘)
    }
    if (uN == 0) return base;
    float sw = 0.0, sT = 0.0, sE = 0.0;
    for (int i = 0; i < MAX_S; i++) {
      if (i >= uN) break;
      float w = pow(max(distance(vW, uP[i]), 0.05), -uPow);
      sw += w; sT += w * uT[i]; sE += w * uE[i];
    }
    float Ts = sT / sw - uDT, e = sE / sw, t;
    float rh = min(100.0, 100.0 * e / (611.2 * exp(17.62 * Ts / (243.12 + Ts))));  // 벽 표면 습도 (화장실은 uDT = 0 → 공기 습도)
    if (uMode == 2) {  // 화장실 습도: 지금 네 센서의 최저~최고(uLo–uHi)에 색을 맞춤. uBands > 0이면 단계 + 흰 경계선
      t = clamp((rh - uLo) / max(uHi - uLo, 0.5), 0.0, 1.0);
      float line = 0.0;
      if (uBands > 0.0) {
        float f = t * uBands;
        line = 1.0 - smoothstep(0.0, fwidth(f) * 1.5, abs(fract(f + 0.5) - 0.5));
        t = min(floor(f), uBands - 1.0) / max(uBands - 1.0, 1.0);
      }
      return mix(mix(g, ramp(t) * (0.55 + 0.7 * lum), uAmt * uFill), vec3(1.0), line * 0.4 * uAmt);
    }
    if (uMode == 0) {
      float l = log(e / 611.2), m = Ts - 243.12 * l / (17.62 - l);  // 여유 = 벽 온도 − 이슬점
      t = clamp((4.0 - m) / 4.0, 0.0, 1.0);  // tCond()
    } else {  // moldWeeks()와 같은 식
      float crit = Ts <= 20.0 ? ((-0.00267 * Ts + 0.160) * Ts - 3.13) * Ts + 100.0 : 80.0;
      float wk = rh <= crit || Ts <= 0.0 ? 1e9 : exp(-0.68 * log(Ts) - 13.9 * log(rh) + 66.02);
      t = clamp(log(12.0 / wk) / log(12.0), 0.0, 1.0);  // tMold()
    }
    float a = uAmt * min(0.9, t * 2.5);  // t = 0이면 원래 스캔 그대로
    return mix(base, ramp(t) * (0.6 + 0.8 * lum), a);
  }
`;
function riskify(mat, u = risk) {  // MeshBasicMaterial에 위 색을 끼워 넣는다
  mat.onBeforeCompile = sh => {
    Object.assign(sh.uniforms, u);
    sh.vertexShader = 'varying vec3 vW;\n' + sh.vertexShader.replace('#include <project_vertex>',
      '#include <project_vertex>\nvW = (modelMatrix * vec4(transformed, 1.0)).xyz;');
    sh.fragmentShader = RISK_GLSL + sh.fragmentShader.replace('#include <opaque_fragment>',
      'outgoingLight = riskColor(outgoingLight);\n#include <opaque_fragment>');
  };
  return mat;
}

// ---------- 설정, 방, 스캔 ----------
let cfg = null, glbs = [], model = null, grid = null, shell = null;
const clipPlanes = Array.from({ length: 5 }, () => new THREE.Plane());
const gltf = new GLTFLoader().setDRACOLoader(new DRACOLoader().setDecoderPath('vendor/addons/libs/draco/gltf/'));

async function loadConfig() {
  const c = await (await fetch('/api/config')).json();
  glbs = c.glbs; delete c.glbs; cfg = c;
}

function unlit(m, u = risk, planes = clipPlanes) {  // 스캔 텍스처에 이미 빛이 들어 있어 조명 없이 그린다. FrontSide: 카메라 쪽 벽은 뒷면이라 안 보인다
  return riskify(new THREE.MeshBasicMaterial({ map: m.map || null, color: m.map ? SCAN_DIM : m.color.clone().multiplyScalar(0.7),
    side: THREE.FrontSide, clippingPlanes: planes }), u);
}

let scanToken = 0;
async function loadScan() {
  const token = ++scanToken;
  if (model) roomGroup.remove(model);  // ponytail: GPU 메모리 해제 안 함. 스캔을 수십 번 바꿀 때만 문제
  model = null;
  if (!cfg.scan) return note('스캔 없음 · 상자로 표시');
  note('스캔 불러오는 중…');
  try {
    const g = await gltf.loadAsync('/scan/' + encodeURIComponent(cfg.scan));
    if (token !== scanToken) return;  // 불러오는 사이 다른 스캔을 골랐음
    g.scene.traverse(o => { if (o.isMesh) o.material = unlit(o.material); });
    model = g.scene;
    roomGroup.add(model);
    note('');
  } catch (e) {
    console.warn(e);
    note(`스캔을 못 읽음 (${cfg.scan}) · 상자로 표시`);
  }
}

function readScanSize() {  // scan_fix.py가 넣은 바닥 판 = 방 바닥 전체, 벽 판 높이 = 방 높이
  const f = model && model.getObjectByName('Fill_floor'), w = model && model.getObjectByName('Fill_wall_x0');
  if (!f || !w) { if (model) note('이 스캔에는 scan_fix.py 판이 없음 · 방 크기를 직접 입력'); return false; }
  const bf = new THREE.Box3().setFromObject(f), bw = new THREE.Box3().setFromObject(w);
  cfg.room = { x: r2(bf.max.x - bf.min.x), y: r2(bf.max.z - bf.min.z), z: r2(bw.max.y - bw.min.y) };
  roomChanged();
  return true;
}

function buildRoom() {  // 방 크기가 바뀔 때마다: 외곽선, 바닥 격자(설정용), 스캔이 없을 때 쓸 상자 벽
  helpers.clear();
  const { x, y, z } = cfg.room;
  const box = new THREE.Box3Helper(new THREE.Box3(V(0, y, 0), V(x, 0, z)), 0xffffff);
  Object.assign(box.material, { transparent: true, opacity: 0.14 });
  const pts = [];
  for (let i = 0; i <= x + 1e-6; i += 0.5) pts.push(V(i, 0, 0.02), V(i, y, 0.02));
  for (let j = 0; j <= y + 1e-6; j += 0.5) pts.push(V(0, j, 0.02), V(x, j, 0.02));
  grid = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({ color: 0xFFB547, transparent: true, opacity: 0.4, depthTest: false }));
  grid.visible = setupOn;
  grid.renderOrder = 2;
  helpers.add(box, grid, pedestal(cfg.room));

  shell = new THREE.Mesh(new THREE.BoxGeometry(x, z, y), riskify(new THREE.MeshBasicMaterial({ color: 0x8a8f98, side: THREE.BackSide, clippingPlanes: clipPlanes })));
  shell.position.copy(V(x / 2, y / 2, z / 2));
  helpers.add(shell);
}

function cutNearWalls(room = cfg.room, c = camera.position, planes = clipPlanes) {  // 카메라 쪽 벽·천장 근처를 잘라낸다 (평면 위쪽만 남김: n·p + c >= 0)
  const { x, y, z } = room, OFF = 1e4;
  planes[0].normal.set(1, 0, 0); planes[0].constant = c.x < 0 ? -CUT : OFF;      // x = 0 벽
  planes[1].normal.set(-1, 0, 0); planes[1].constant = c.x > x ? x - CUT : OFF;  // x = 가로 벽
  planes[2].normal.set(0, 0, -1); planes[2].constant = c.z > 0 ? -CUT : OFF;     // y = 0 벽
  planes[3].normal.set(0, 0, 1); planes[3].constant = c.z < -y ? y - CUT : OFF;  // y = 세로 벽
  planes[4].normal.set(0, -1, 0); planes[4].constant = c.y > z ? z - CUT : OFF;  // 천장
}

// ---------- 센서 ----------
let sensors = [], sensorKey = '', pick = null, state = null, setupOn = false, mode = 'cond', used = [];
const markerGeo = new THREE.SphereGeometry(0.06, 20, 12);
const poleMat = new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.3 });

function boardNames() {  // config의 보드 + 데이터에만 있는 새 보드
  const seen = state ? Object.keys(state.sensors).map(id => id.split('/')[0]) : [];
  return [...new Set([...Object.keys(cfg.boards), ...seen])].sort();
}

function buildSensors() {
  sensorGroup.clear();
  $('labels').innerHTML = '';
  $('list').innerHTML = '<div class="cap"><span>SENSORS · 센서</span><span>RH · 15 MIN</span></div>';
  const names = boardNames(), top = Math.max(...Object.values(cfg.heights));
  sensorKey = names.join();
  sensors = [];
  for (const board of names) {
    const b = cfg.boards[board];
    if (b) sensorGroup.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([V(b.x, b.y, 0), V(b.x, b.y, top)]), poleMat));
    for (const [slot, h] of Object.entries(cfg.heights)) {
      const s = { id: `${board}/${slot}`, board, h, lowest: Math.min(...Object.values(cfg.heights)), xyz: b ? [b.x, b.y, h] : null, r: null, fresh: false };
      s.mesh = new THREE.Mesh(markerGeo, new THREE.MeshBasicMaterial({ color: 0x3a3f47 }));
      if (b) { s.mesh.position.copy(V(b.x, b.y, h)); sensorGroup.add(s.mesh); }
      s.label = el('div', 'lab', '<div><b>--</b><small></small></div>', $('labels'));
      s.row = el('div', 'srow', `<i class="dot"></i><div class="name">${esc(board)}<small>${h} m · ${b ? esc(b.label || '') : '위치 없음 · S'}</small></div>
        <canvas></canvas><div class="v"><span>--</span><small class="age">--</small></div>`, $('list'));
      Object.assign(s, { labB: s.label.querySelector('b'), labSmall: s.label.querySelector('small'), dot: s.row.querySelector('.dot'),
        canvas: s.row.querySelector('canvas'), val: s.row.querySelector('.v span'), age: s.row.querySelector('.age') });
      sensors.push(s);
    }
  }
}

// ---------- 값 전환 (tween) ----------
const tw = {};  // 키 → {a, b}: 화면 값이 a에서 b로 TWEEN_MS 동안 움직인다
let t0 = -1e9;
const ease = () => { const u = clamp((performance.now() - t0) / TWEEN_MS, 0, 1); return u * u * (3 - 2 * u); };
const val = k => { const v = tw[k]; return !v || v.b == null ? null : v.a == null ? v.b : v.a + (v.b - v.a) * ease(); };

function retarget(targets) {
  const cur = {};
  for (const k in targets) cur[k] = val(k);
  for (const k in targets) tw[k] = { a: cur[k], b: targets[k] ?? null };
  t0 = performance.now();
}

// ---------- 데이터 ----------
async function poll() {
  try {
    state = await (await fetch('/api/state')).json();
    onState();
  } catch (e) {
    setText($('hudMode'), 'OFFLINE · 서버 꺼짐');
    $('hudMode').className = 'off';
  }
  setTimeout(poll, POLL_MS);
}

function onState() {
  if (!state) return;
  if (boardNames().join() !== sensorKey) buildSensors();
  const now = Date.now() / 1000, targets = {}, have = [], fresh = [];
  for (const s of sensors) {
    s.r = state.sensors[s.id] || null;
    s.fresh = !!s.r && now - s.r.t <= state.stale_s;
    targets[s.id] = s.r && s.r.RH;
    targets[s.id + ':T'] = s.r && s.r.T;
    if (s.r && s.r.RH != null && s.r.T != null && s.xyz) (s.fresh ? fresh : have).push(s);
  }
  used = (fresh.length ? fresh : have).slice(0, MAX_S);  // 지난 파일(--data sample)이면 마지막 값으로 그린다
  for (const k of ['RH', 'T', 'CO2', 'Td', 'AH']) targets['room.' + k] = state.room[k];
  retarget(targets);

  const live = state.room.live, m = $('hudMode');
  setText(m, state.sim ? 'SIMULATION · 가짜 데이터' : live ? 'LIVE' : Object.keys(state.sensors).length ? 'STALE · 새 값 없음' : 'WAITING · 수신 대기');
  m.className = state.sim ? 'sim' : live ? 'live' : 'stale';
  setText($('hudSensors'), `SENSORS ${sensors.filter(s => s.fresh).length}/${sensors.length}`);
  setText($('hudFile'), state.file || 'NO FILE');
  drawList();
}

function drawList() {  // 센서 목록 + 3D 라벨 상태. 1초마다 (나이가 늘어나니까)
  if (!state) return;
  const now = Date.now() / 1000, span = state.history_s;
  const all = Object.values(state.history).flat().map(p => p[1]).filter(v => v != null);
  let ylo = Math.min(...all), yhi = Math.max(...all);  // 모든 센서가 같은 세로 범위 → 서로 비교 가능
  if (!(yhi - ylo >= 4)) { const c = all.length ? (ylo + yhi) / 2 : 50; ylo = c - 2; yhi = c + 2; }
  const t1 = Math.max(0, ...Object.values(state.sensors).map(r => r.t));  // 그래프 오른쪽 끝 = 가장 새 값
  for (const s of sensors) {
    const r = s.r, age = r ? now - r.t : 0, fresh = !!r && age <= state.stale_s;
    const color = !r || r.RH == null || r.T == null ? '#3a3f47' : fresh ? tint(wall(r.T, r.RH)) : '#5a606a';
    s.row.className = 'srow' + (!r ? ' none' : fresh ? '' : ' stale');
    s.label.className = 'lab' + (r && !fresh ? ' stale' : '') + (setupOn && s.board === pick ? ' pick' : '');
    s.dot.style.background = color;
    setText(s.val, r ? fmt(r.RH, 1) : '--');
    setText(s.age, !r ? '없음' : fresh ? `${fmt(r.T, 1)}°C · ${Math.round(age)}초` : '끊김 · ' + ago(age));
    setText(s.labSmall, setupOn ? (cfg.boards[s.board] || {}).label || '' : `${s.board} · ${s.h} m` + (r && !fresh ? ' · 끊김' : !r ? ' · 없음' : ''));
    spark(s.canvas, state.history[s.id] || [], t1, span, ylo, yhi, color);
  }
}

function fitCanvas(cv) {  // 화면 크기 × devicePixelRatio로 맞추고 지운다
  const w = cv.clientWidth, h = cv.clientHeight, dpr = devicePixelRatio;
  if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  return [g, w, h];
}

function spark(cv, pts, t1, span, lo, hi, color) {
  const [g, w, h] = fitCanvas(cv);
  g.fillStyle = 'rgba(255,255,255,.06)';
  g.fillRect(0, h - 1, w, 1);
  g.beginPath();
  let prev = null;
  for (const [t, v] of pts) {
    if (v == null) { prev = null; continue; }
    const X = (t - t1 + span) / span * w, Y = h - 2 - (v - lo) / (hi - lo) * (h - 4);
    if (prev != null && t - prev <= state.stale_s) g.lineTo(X, Y); else g.moveTo(X, Y);  // 끊긴 구간은 선을 끊는다
    prev = t;
  }
  g.strokeStyle = color;
  g.lineWidth = 1.4;
  g.stroke();
}

function hero() {
  const rh = val('room.RH'), lvl = rh == null ? null : LEVELS.find(([max]) => rh < max);
  setText($('rh'), fmt(rh, 1));
  setText($('td'), fmt(val('room.Td'), 1));
  setText($('ah'), fmt(val('room.AH'), 1));
  setText($('t'), fmt(val('room.T'), 1));
  setText($('co2'), fmt(val('room.CO2'), 0));
  setText($('status'), !lvl ? '--' : lvl[1] + (state && !state.room.live ? ' · 마지막 값' : ''));
  $('status').style.color = lvl ? lvl[2] : '';
  // 버튼: 센서 자리 중 가장 위험한 곳 (3D 색과 같은 값)
  const w = used.map(s => ({ s, ...wall(val(s.id + ':T'), val(s.id)) }));
  const wc = w.length ? w.reduce((p, q) => q.margin < p.margin ? q : p) : null, wm = w.length ? w.reduce((p, q) => q.weeks < p.weeks || (q.weeks === p.weeks && q.rhs > p.rhs) ? q : p) : null;
  const c = wc && grade(wc.margin, COND), m = wm && grade(wm.weeks, MOLD);
  const where = x => x ? `${x.s.board}${cfg.boards[x.s.board]?.label ? ' ' + cfg.boards[x.s.board].label : ''}` : '--';
  setText($('cond'), c ? c[1] : '--'); $('cond').style.color = c ? c[2] : '';
  setText($('mold'), m ? m[1] : '--'); $('mold').style.color = m ? m[2] : '';
  setText($('cWhere'), where(wc)); setText($('td2'), fmt(wc?.Td, 1)); setText($('ts'), fmt(wc?.Ts, 1));
  setText($('mWhere'), where(wm)); setText($('rhs'), fmt(wm?.rhs, 0));
  setText($('mWhen'), !wm ? '--' : wm.weeks === Infinity ? '계속돼도 곰팡이가 자라지 않음 (표면 습도가 임계값 아래)' : `약 ${when(wm.weeks)} 곰팡이가 자라기 시작`);
}

// ---------- 카메라 ----------
function orbitHome() {
  const { x, y, z } = cfg.room, r = Math.hypot(x, y, z);
  camera.up.set(0, 1, 0);
  controls.target.set(x / 2, z * 0.4, -y / 2);
  camera.position.set(x / 2 + r * 1.55, z * 0.4 + r * 1.45, -y / 2 + r * 1.55);
  controls.update();
}

function topView() {  // 현장 설정: 위에서 내려다봄. 화면 오른쪽 = 방 +x, 화면 위 = 방 +y
  const { x, y, z } = cfg.room, free = innerWidth - 520;  // 왼쪽 설정 창을 뺀 폭
  const fit = Math.max(y, x * innerHeight / free) / 2 / Math.tan(camera.fov * Math.PI / 360);
  camera.up.set(0, 0, -1);
  camera.position.set(x / 2, z + fit * 1.2, -y / 2);
  camera.lookAt(x / 2, 0, -y / 2);
}

function resize() {  // 카메라 화각·위치는 매 프레임 aim()이 맞춘다 (작은 창 ↔ 큰 화면 전환 때문)
  renderer.setSize(innerWidth, innerHeight, false);
  const r = miniRect();
  Object.assign($('mini').style, { left: r.x + 'px', top: r.y + 'px', width: r.w + 'px', height: r.h + 'px' });
}
addEventListener('resize', () => { resize(); if (setupOn) topView(); });

// ---------- 현장 설정 (S) ----------
let saveTimer = 0;
function setup(on) {
  if (on) swap(false, true);  // 설정은 실시간 방이 큰 화면일 때만
  setupOn = on;
  lastSwap = performance.now();  // 설정을 닫은 뒤 20초 지나야 자동 전환
  document.body.classList.toggle('setup', on);
  $('setup').hidden = !on;
  grid.visible = on;
  controls.enabled = !on;
  camera.fov = on ? SETUP_FOV : FOV;
  if (on) { pick = pick || boardNames()[0]; fillSetup(); }
  resize();
  on ? topView() : orbitHome();
  drawList();
}

function fillSetup() {
  $('glb').innerHTML = ['<option value="">(스캔 없음 · 상자로 표시)</option>', ...glbs.map(g => `<option>${esc(g)}</option>`)].join('');
  $('glb').value = cfg.scan || '';
  for (const k of 'xyz') $('r' + k).value = cfg.room[k];
  $('hlo').value = cfg.heights.lo;
  $('boards').innerHTML = '';
  for (const name of boardNames()) {
    const b = cfg.boards[name];
    const row = el('div', 'brow' + (name === pick ? ' sel' : ''), `<button>${esc(name)}</button><input placeholder="위치 이름 (예: 창문)">
      <span class="xy">${b ? `x ${b.x.toFixed(2)} · y ${b.y.toFixed(2)} m` : '위치 없음'}</span>`, $('boards'));
    const inp = row.querySelector('input');
    inp.value = b ? b.label || '' : '';
    row.querySelector('button').onclick = () => { pick = name; fillSetup(); drawList(); };
    inp.onchange = () => { (cfg.boards[name] ||= { x: r2(cfg.room.x / 2), y: r2(cfg.room.y / 2) }).label = inp.value; changed(); };
  }
}

function changed() {  // 설정이 바뀜 → 다시 그리고 0.3초 뒤 자동 저장
  buildSensors();
  onState();
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, 300);
}

async function save() {
  const msg = $('saveMsg');
  try {
    const r = await fetch('/api/config', { method: 'POST', body: JSON.stringify(cfg) });
    msg.className = r.ok ? '' : 'err';
    msg.textContent = r.ok ? '저장됨 ' + new Date().toTimeString().slice(0, 8) : '저장 실패: ' + (await r.json()).error;
  } catch (e) {
    msg.className = 'err';
    msg.textContent = '저장 실패: 서버 꺼짐';
  }
}

function roomChanged() {
  buildRoom();
  fillSetup();
  if (setupOn) topView();
  changed();
}

const ray = new THREE.Raycaster(), floorPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
renderer.domElement.addEventListener('pointerdown', ev => {  // 설정 중: 바닥 클릭 = 고른 보드 위치
  if (!setupOn || !pick) return;
  ray.setFromCamera(new THREE.Vector2(ev.clientX / innerWidth * 2 - 1, 1 - ev.clientY / innerHeight * 2), camera);
  const p = ray.ray.intersectPlane(floorPlane, new THREE.Vector3());
  if (!p) return;
  const b = cfg.boards[pick] ||= { label: '' };
  b.x = r2(clamp(p.x, 0, cfg.room.x));
  b.y = r2(clamp(-p.z, 0, cfg.room.y));
  const names = boardNames();
  pick = names[(names.indexOf(pick) + 1) % names.length];  // 다음 보드로
  fillSetup();
  changed();
});

$('glb').onchange = async () => { cfg.scan = $('glb').value; await loadScan(); readScanSize() || changed(); };
$('fromScan').onclick = readScanSize;
for (const k of 'xyz') $('r' + k).onchange = () => { cfg.room[k] = +$('r' + k).value || cfg.room[k]; roomChanged(); };
$('hlo').onchange = () => {  // 보드마다 SCD41 하나 (lo). 펌웨어 hi 칸은 비어 있어 receive.py가 안 적는다
  cfg.heights.lo = +$('hlo').value || cfg.heights.lo;
  changed();
};
const RAMPS = Object.fromEntries(Object.entries(MODES).map(([k, m]) => [k, m.ramp.map(h => new THREE.Color(h))]));
function tint(w) {  // 센서 점·목록 색 = 3D 표면과 같은 색 (0 = 회색)
  const t = mode === 'cond' ? tCond(w.margin) : tMold(w.weeks), [c0, c1, c2] = RAMPS[mode];
  if (t === 0) return '#8A93A0';
  return '#' + (t < 0.5 ? tmpColor.lerpColors(c0, c1, t * 2) : tmpColor.lerpColors(c1, c2, t * 2 - 1)).getHexString();
}
function setMode(m) {  // 결로 / 곰팡이 버튼: 3D 색, 범례, 설명 줄을 바꾼다
  mode = m;
  risk.uMode.value = m === 'cond' ? 0 : 1;
  for (const b of document.querySelectorAll('[data-mode]')) b.setAttribute('aria-pressed', b.dataset.mode === m);
  $('pCond').hidden = m !== 'cond'; $('pMold').hidden = m !== 'mold';
  risk.uC.value = RAMPS[m];
  $('lgBar').style.background = MODES[m].bar;
  setText($('lgCap'), MODES[m].cap);
  MODES[m].keys.forEach((k, i) => setText($('lg' + i), k));
  drawList();
}
for (const b of document.querySelectorAll('[data-mode]')) b.onclick = () => setMode(b.dataset.mode);
$('moreBtn').onclick = () => { const open = $('pMore').hidden; $('pMore').hidden = !open; $('moreBtn').setAttribute('aria-pressed', open); };
$('close').onclick = () => setup(false);
$('setupBtn').onclick = () => setup(!setupOn);
addEventListener('keydown', ev => {  // ev.code: 한글 입력 상태에서도 S/R/F가 먹게
  if (ev.target.matches('input, select')) return;
  if (ev.code === 'KeyS') setup(!setupOn);
  else if (ev.code === 'KeyB' && !setupOn) swap(!bathMain);
  else if (ev.code === 'KeyF') document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
});

// ---------- 11/15 화장실 실험: 왼쪽 위에 작게 떠서 돌다가, 누르면 큰 화면과 자리를 바꾼다 ----------
// 한 캔버스에 장면 두 개를 칸(scissor)으로 나눠 그린다 (three.js 매뉴얼 'Multiple Scenes'와 같은 방식). 배경은 투명 = 대시보드 검은 배경.
// 데이터 bath/bath.json (StudyClimate_data report_data.json에서 뽑음), 스캔 bath/bathroom_clean.glb (scan_fix.py와 같은 좌표)
const SWAP_MS = 1100;                     // 자리 바꾸는 시간
const AUTO_MS = 20000;                    // 이만큼 지나면 저절로 자리를 바꾼다 (누르면 거기서 다시 셈)
const BATH_MIN_S = 0.58, BATH_HOLD_S = 3; // 재생: 30분을 17초에, 29분에서 3초 멈춘 뒤 다음 조건 → 화장실 차례 20초에 한 조건
const tRH = rh => clamp((rh - 65) / 35, 0, 1);  // 그래프 세로축: 공기 습도 65–100 %
const cols = hs => hs.map(h => new THREE.Color(h));
// 버튼 세 개. 습도 = 센서 측정값, 결로 = 표면 모델 (bath/surf.json), 곰팡이 = 표면 모델 + VTT (bath/mold.json)
const BATH_MODES = {
  rh: { colors: cols(['#F4E4A1', '#3DB5C6', '#2B44D6']), cap: '습도 · 공기 상대습도 (센서 4개 측정값을 섞음)', note: '색 범위 = 지금 네 센서의 가장 낮은~높은 값 · 30분을 17초로 재생' },
  cond: { colors: cols(['#FFFFFF', '#6FA8FF', '#1446E0']), fill: 0.78,  // 가능성 낮음 = 흰색 → 높음 = 진한 파랑 cap: '결로 가능성 · 여유 = 벽 표면 온도 − 공기 이슬점',
    keys: ['여유 4 °C 넘음', '직전 · 2 °C', '결로 · 0 이하'], note: '0 이하면 벽에 물이 맺힘 · 표면 온도는 벽 재질로 계산한 추정 (벽 뒤 22 °C 가정) · 30분을 17초로 재생' },
  mold: { colors: cols(MODES.mold.ramp), fill: 0, cap: '곰팡이 · 하루 한 번 샤워하고 8주 (VTT 곰팡이 지수)',
    note: '8주 값 = 표면 모델 + VTT 식 · 1–7주는 8주 값에서 역산 추정' },
};
// 습도 색: a 연속 색 (기본) · b 단계 + 경계선 · c 공기 안개 입자. '색' 버튼으로 a → b → c, 주소 ?rh=b 로 시작 지정도 됨
const RH_STYLES = { a: { name: '연속', bands: 0, fill: 0.78, fog: false }, b: { name: '단계', bands: 5, fill: 0.8, fog: false }, c: { name: '안개', bands: 0, fill: 0.22, fog: true } };
let rhKey = RH_STYLES[new URLSearchParams(location.search).get('rh')] ? new URLSearchParams(location.search).get('rh') : 'a', RH_STYLE = RH_STYLES[rhKey];
function setRhStyle(k) {  // 습도 색 버튼
  rhKey = k; RH_STYLE = RH_STYLES[k];
  if (RH_STYLE.fog && !bath.fog && bath.data) bath.scene.add(bath.fog = makeFog(bath.data.room));
  setText($('bStyle'), `색 ${k} · ${RH_STYLE.name}`);
  setBathMode(bath.mode);
}
const MOLD_LV = [[3, '눈에 보임', '#FF5D5D'], [1, '자라는 중', '#FF8A4C'], [0.3, '주의', '#FFB547'], [0, '괜찮음', '#3DDC97']];  // 영상 S4와 같음
const moldLv = M => MOLD_LV.findIndex(([th]) => M >= th);
const lerpA = (a, x) => { const i = Math.min(Math.floor(x), a.length - 2), f = x - i; return a[i] + (a[i + 1] - a[i]) * f; };
const smooth01 = v => { v = clamp(v, 0, 1); return v * v * (3 - 2 * v); };
const canvasTex = c => Object.assign(new THREE.CanvasTexture(c), { colorSpace: THREE.SRGBColorSpace });
const MIN_M = 0.12;  // 이보다 낮으면 곰팡이 그림 없음 (영상과 같음)
const bath = { scene: new THREE.Scene(), camera: new THREE.PerspectiveCamera(FOV, 1, 0.05, 100), planes: Array.from({ length: 5 }, () => new THREE.Plane()),
  u: riskUniforms(2, 0), data: null, surf: null, mold: null, tex: [], mapKey: '', mode: 'rh', marks: new THREE.Group(), mobs: null, mobKey: '', modePicked: false, turns: 0, fog: null,
  ready: false, run: 0, start: 0, picked: false, sensors: [], lo: 80, hi: 95 };
bath.u.uGray.value = 0.7;
bath.controls = new OrbitControls(bath.camera, renderer.domElement);
Object.assign(bath.controls, { enableDamping: true, autoRotate: true, autoRotateSpeed: 0.8, enablePan: false, maxPolarAngle: Math.PI * 0.46, enabled: false });
let bathMain = false, swapT = -1e9, lastSwap = 0;
// 누르고 있거나 끌고 있는 동안은 자동 전환 안 함. 손 뗀 뒤(클릭·휠·키 포함) AUTO_MS 지나야 다시 바뀐다
let holding = false, lastInput = 0;
const touched = () => { lastInput = performance.now(); };
addEventListener('pointerdown', () => { holding = true; touched(); }, true);
addEventListener('pointermove', () => { if (holding) touched(); }, true);
for (const ev of ['pointerup', 'pointercancel']) addEventListener(ev, () => { holding = false; touched(); }, true);
for (const ev of ['wheel', 'keydown']) addEventListener(ev, touched, true);

function miniRect() {  // 작은 창 자리 (화면 px): 왼쪽 위, HUD 아래
  const w = Math.round(clamp(innerWidth * 0.21, 260, 420));
  return { x: 24, y: 66, w, h: Math.round(w * 0.74) };
}
// 두 방이 같은 직선으로 오가면 가운데서 겹친다 → 서로 다른 쪽으로 휘어 지나가게 (arc = 화면 비율, 가운데서 최대)
const lerpRect = (a, b, k, arcX = 0, arcY = 0) => {
  const bend = Math.sin(Math.PI * k);
  return { x: a.x + (b.x - a.x) * k + arcX * bend * innerWidth, y: a.y + (b.y - a.y) * k + arcY * bend * innerHeight,
    w: a.w + (b.w - a.w) * k, h: a.h + (b.h - a.h) * k };
};
function aim(cam, r, shift, zoom) {  // 칸 r 크기에 화각을 맞춘다. shift = 방을 왼쪽으로 미는 px, zoom = 작은 창에서 조금 크게
  cam.zoom = zoom;
  cam.aspect = r.w / r.h;
  cam.setViewOffset(r.w, r.h, Math.round(shift), 0, r.w, r.h);
  cam.updateProjectionMatrix();
}
function draw(sc, cam, r) {  // 칸 r에만 그린다. 깊이만 지워서 아래 장면 위에 떠 보이게
  const y = innerHeight - r.y - r.h;
  renderer.setViewport(r.x, y, r.w, r.h);
  renderer.setScissor(r.x, y, r.w, r.h);
  renderer.clearDepth();
  renderer.render(sc, cam);
}
function place(label, pos, cam, r, show) {  // 3D 점 → 화면 글자 위치
  tmp.copy(pos).project(cam);
  label.style.display = show && tmp.z < 1 ? '' : 'none';
  if (show) label.style.transform = `translate(${(r.x + (tmp.x + 1) / 2 * r.w).toFixed(1)}px, ${(r.y + (1 - tmp.y) / 2 * r.h).toFixed(1)}px)`;
}
const glowTex = (() => {  // 방 밑에 까는 옅은 빛: 검은 배경 위에 떠 있는 느낌
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d'), r = g.createRadialGradient(128, 128, 0, 128, 128, 128);
  r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.5, 'rgba(255,255,255,.3)'); r.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = r;
  g.fillRect(0, 0, 256, 256);
  return new THREE.CanvasTexture(c);
})();
function pedestal({ x, y }) {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(x * 1.5 + 1, y * 1.5 + 1),
    new THREE.MeshBasicMaterial({ map: glowTex, color: 0x4DA3FF, transparent: true, opacity: 0.22, depthWrite: false }));
  m.rotation.x = -Math.PI / 2;
  m.position.copy(V(x / 2, y / 2, -0.01));
  return m;
}
const rampJS = ([c0, c1, c2], t) => t < 0.5 ? tmpColor.lerpColors(c0, c1, t * 2) : tmpColor.lerpColors(c1, c2, t * 2 - 1);  // GLSL ramp()와 같음
function bathColor(rh) {  // 센서 점·목록 색: 습도 버튼이면 3D와 같은 색, 결로·곰팡이면 흰색 (지도 색과 안 섞이게)
  if (bath.mode !== 'rh') return '#E9EDF2';
  let t = clamp((rh - bath.lo) / (bath.hi - bath.lo), 0, 1);
  if (RH_STYLE.bands) t = Math.min(Math.floor(t * RH_STYLE.bands), RH_STYLE.bands - 1) / (RH_STYLE.bands - 1);
  return '#' + rampJS(BATH_MODES.rh.colors, t).getHexString();
}
function legendBar(c, bands, fromClear) {  // 범례 막대: 단계면 끊어진 색, 아니면 이어진 색
  const hex = t => '#' + rampJS(c, t).getHexString();
  if (bands) return `linear-gradient(90deg, ${Array.from({ length: bands }, (_, k) => `${hex(k / (bands - 1))} ${k / bands * 100}% ${(k + 1) / bands * 100}%`).join(', ')})`;
  return `linear-gradient(90deg, ${fromClear ? 'transparent, ' : ''}${hex(0)}${fromClear ? ' 20%' : ''}, ${hex(0.5)}, ${hex(1)})`;
}

function setBathMode(m) {  // 습도 / 결로 / 곰팡이 버튼
  const M = BATH_MODES[m];
  bath.mode = m;
  bath.mapKey = '';
  bath.u.uMode.value = m === 'rh' ? 2 : 3;
  bath.u.uC.value = M.colors;
  bath.u.uBands.value = RH_STYLE.bands;
  bath.u.uFill.value = m === 'rh' ? RH_STYLE.fill : M.fill;
  bath.u.uGray.value = m === 'mold' ? 0 : 0.7;  // 곰팡이: 원래 스캔 색 위에 캐릭터
  if (bath.fog) bath.fog.visible = m === 'rh' && RH_STYLE.fog;
  bath.marks.visible = m !== 'mold';  // 곰팡이는 8주 시간축 → 30분 센서 점은 숨김
  $('bList').hidden = m === 'mold';
  $('bSpots').hidden = m !== 'mold';
  $('bLgBar').hidden = $('bLgEnds').hidden = m === 'mold';
  $('bLgPic').hidden = m !== 'mold';
  if (m === 'mold') legendPic();
  $('bStyle').hidden = m !== 'rh';
  for (const b of document.querySelectorAll('[data-bmode]')) b.setAttribute('aria-pressed', b.dataset.bmode === m);
  setText($('bLgCap'), M.cap);
  setText($('bLgNote'), M.note);
  $('bLgBar').style.background = legendBar(M.colors, m === 'rh' ? RH_STYLE.bands : 0, false);
  if (M.keys) M.keys.forEach((k, i) => setText($('bLg' + i), k));
}
function legendPic() {  // 곰팡이 범례: 무리 크기 세 단계 (영상 S4 범례)
  const [g, w, h] = fitCanvas($('bLgPic'));
  g.font = '700 12px "Apple SD Gothic Neo", sans-serif';
  g.textBaseline = 'middle';
  [[2, 0.5, 1, '드문드문', '#3DDC97'], [1, 1.6, 3, '자라는 중', '#FF8A4C'], [0, 4, 6, '가득', '#FF5D5D']].forEach(([lv, , n, label, c], k) => {
    const x0 = 6 + k * 124, rnd = mulberry(k * 9 + 3);
    for (let j = 0; j < n; j++) { const s = 26 - j * 2.5, a = rnd() * 6.28, r = j ? 9 * Math.sqrt(rnd()) : 0; g.drawImage(SPR[lv][j % 3], x0 + 16 + Math.cos(a) * r - s / 2, h / 2 + Math.sin(a) * r * 0.7 - s / 2, s, s); }
    g.fillStyle = c; g.fillText(tr(label), x0 + 44, h / 2);
  });
}
function fillMaps(m) {  // 결로 지도: 0.1분마다 텍스처 6장을 다시 채운다. 칸 값 = 여유 (0.01 °C), 분 사이는 선형
  const q = Math.round(m * 10) / 10, key = bath.run + ':' + q;
  if (bath.mode !== 'cond' || !bath.surf || bath.mapKey === key) return;
  bath.mapKey = key;
  const R = bath.surf.runs[bath.data.runs[bath.run].key].m, i0 = Math.floor(q), i1 = Math.min(29, i0 + 1), f = q - i0;
  bath.tex.forEach((t, k) => {
    R[i0][k].forEach((a, i) => { const mg = (a + (R[i1][k][i] - a) * f) / 100; t.image.data[i] = Math.round(clamp((4 - mg) / 4, 0, 1) * 255); });  // tCond()와 같음
    t.needsUpdate = true;
  });
}
// 영상 S4의 곰팡이 캐릭터 (bath/mold_sprites.js의 SPR). 자리마다 지수가 0.8 오를 때마다 한 마리씩 늘어 최대 9마리
const SPR_TEX = typeof SPR === 'undefined' ? null : SPR.map(l => l.map(canvasTex));
function mobFrame(d, amt) {
  const on = bath.mode === 'mold' && !!bath.mold && !!SPR_TEX;
  if (bath.mobs) bath.mobs.visible = on;
  if (!on) return;
  const rk = bath.data.runs[bath.run].key;
  if (bath.mobKey !== rk) {  // 조건이 바뀌면 그림을 새로 만든다 (닫음 40자리 × 9 = 360장)
    bath.mobKey = rk;
    if (bath.mobs) bath.scene.remove(bath.mobs);
    bath.mobs = new THREE.Group();
    bath.mold.runs[rk].mobs.forEach((mb, i) => {
      for (let j = 0; j < 9; j++) {
        const rnd = mulberry(i * 131 + j * 17 + 5), sp = new THREE.Sprite(new THREE.SpriteMaterial({ transparent: true, depthWrite: false }));  // 잘라낸 벽 위 그림은 반쪽이 안 남게 통째로 숨김 (아래)
        Object.assign(sp.userData, { mb, j, a: rnd() * 6.283, r: j ? Math.sqrt(rnd()) : 0, k: 0.75 + 0.35 * rnd(), rot: (rnd() - 0.5) * 0.5, v: (i + j) % 3 });
        sp.material.rotation = sp.userData.rot;
        sp.renderOrder = 2;
        bath.mobs.add(sp);
      }
    });
    bath.scene.add(bath.mobs);
  }
  for (const sp of bath.mobs.children) {
    const { mb, j, a, r, k: rk2, v } = sp.userData, M = lerpA(mb.M, d), k = smooth01((M - MIN_M - j * 0.8) / 0.4);
    sp.visible = M >= MIN_M && k > 0;
    if (!sp.visible) continue;
    const base = 0.09 + 0.028 * Math.min(M, 6), s = base * rk2 * (0.4 + 0.6 * k) * (j ? 0.9 : 1), rad = r * (0.03 + base * 0.8);
    const p = [...mb.p];
    p[mb.u] += Math.cos(a) * rad; p[mb.v] += Math.sin(a) * rad * 0.7;
    for (let x = 0; x < 3; x++) p[x] += mb.n[x] * (0.02 + s * 0.45);
    sp.position.copy(V(...mb.p));
    if (bath.planes.some(pl => pl.distanceToPoint(sp.position) < 0)) { sp.visible = false; continue; }
    sp.position.copy(V(p[0], p[1], p[2]));
    sp.scale.setScalar(s);
    sp.material.map = SPR_TEX[moldLv(M)][v];
    sp.material.opacity = Math.min(1, 0.3 + M * 0.6) * k * amt;
  }
}
function makeFog({ x, y, z }) {  // 시안 c: 방 안 공기를 점 4000개로 채우고 습할수록 진하게
  const N = 4000, pos = new Float32Array(N * 3), g = new THREE.BufferGeometry();
  for (let i = 0; i < N; i++) pos.set([0.05 + Math.random() * (x - 0.1), 0.05 + Math.random() * (z - 0.1), -(0.05 + Math.random() * (y - 0.1))], i * 3);
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(N * 4), 4));
  return new THREE.Points(g, new THREE.PointsMaterial({ size: 0.16, map: glowTex, vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
}
function fogFrame(T, E, amt) {  // 점마다 센서 값을 IDW로 섞어 습도 → 색·투명도
  const p = bath.fog.geometry.attributes.position.array, c = bath.fog.geometry.attributes.color, P = bath.sensors.map(b => b.mesh.position);
  for (let i = 0, n = p.length / 3; i < n; i++) {
    let sw = 0, sT = 0, sE = 0;
    for (let j = 0; j < P.length; j++) {
      const w = 1 / Math.max(0.0025, (p[i * 3] - P[j].x) ** 2 + (p[i * 3 + 1] - P[j].y) ** 2 + (p[i * 3 + 2] - P[j].z) ** 2);  // 거리² → pow 2
      sw += w; sT += w * T[j]; sE += w * E[j];
    }
    const t = clamp((100 * sE / sw / psat(sT / sw) - bath.lo) / (bath.hi - bath.lo), 0, 1), col = rampJS(BATH_MODES.rh.colors, t);
    c.array.set([col.r, col.g, col.b, amt * (0.02 + 0.45 * t * t)], i * 4);
  }
  c.needsUpdate = true;
}

async function loadBath() {
  try {
    const [d, g, surf] = await Promise.all([fetch('bath/bath.json').then(r => r.json()), gltf.loadAsync('bath/bathroom_clean.glb'),
      fetch('bath/surf.json').then(r => r.json()).catch(e => console.warn('결로 지도 없음', e))]);
    bath.mold = await fetch('bath/mold.json').then(r => r.json()).catch(e => console.warn('곰팡이 8주 자료 없음', e));
    g.scene.traverse(o => { if (o.isMesh) o.material = unlit(o.material, bath.u, bath.planes); });
    bath.scene.add(g.scene, pedestal(d.room), bath.marks);
    bath.data = d;
    bath.surf = surf || null;
  } catch (e) {
    return console.warn('화장실 실험을 못 읽음 · 실시간만 보여줌', e);
  }
  const { x, y, z } = bath.data.room, r = Math.hypot(x, y, z);
  bath.controls.target.set(x / 2, z * 0.4, -y / 2);
  bath.camera.position.set(x / 2 + r * 1.8, z * 0.4 + r * 1.6, -y / 2 + r * 1.8);  // 실시간 방보다 조금 멀리: 화장실은 높이가 커서
  bath.controls.update();
  bath.u.uRoom.value.set(x, y, z);
  if (bath.surf) bath.tex = bath.surf.faces.map((f, k) => {  // 면마다 텍스처 한 장: 가로 = v칸(nv), 세로 = u칸(nu), 칸 가운데 값
    const t = new THREE.DataTexture(new Uint8Array(f.nu * f.nv), f.nv, f.nu, THREE.RedFormat, THREE.UnsignedByteType);
    Object.assign(t, { minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, unpackAlignment: 1 });
    bath.u['uM' + k].value = t;
    bath.u.uS.value[k].set(f.sv, f.su);
    return t;
  });
  else $('bModes').querySelector('[data-bmode=cond]').hidden = true;
  if (!bath.mold) $('bModes').querySelector('[data-bmode=mold]').hidden = true;
  $('bStyle').onclick = () => { const ks = Object.keys(RH_STYLES); setRhStyle(ks[(ks.indexOf(rhKey) + 1) % ks.length]); };
  for (const b of document.querySelectorAll('[data-bmode]')) b.onclick = () => { setBathMode(b.dataset.bmode); bath.modePicked = true; };
  setBathMode('rh');
  setRhStyle(rhKey);
  $('bList').innerHTML = '<div class="cap"><span>SENSORS · 화장실</span><span>RH · 샤워 후 30분</span></div>';
  for (const l of bath.data.locations) {
    const board = l.id.split('/')[0], mesh = new THREE.Mesh(markerGeo, new THREE.MeshBasicMaterial());
    mesh.position.copy(V(l.x, l.y, l.z));
    bath.marks.add(mesh, new THREE.Line(new THREE.BufferGeometry().setFromPoints([V(l.x, l.y, 0), V(l.x, l.y, l.z)]), poleMat));
    const label = el('div', 'lab', `<div><b>--</b><small>${esc(board)} · ${esc(l.label)}</small></div>`, $('bLabels'));
    const row = el('div', 'srow', `<i class="dot"></i><div class="name">${esc(l.label)}<small>${esc(board)} · 높이 ${l.z} m</small></div>
      <canvas></canvas><div class="v"><span>--</span><small class="age">--</small></div>`, $('bList'));
    bath.sensors.push({ mesh, label, labB: label.querySelector('b'), dot: row.querySelector('.dot'), canvas: row.querySelector('canvas'),
      val: row.querySelector('.v span'), sub: row.querySelector('.age') });
  }
  $('bRuns').innerHTML = bath.data.runs.map((r, i) => `<button data-run="${i}">${esc(r.label)}</button>`).join('');
  for (const b of $('bRuns').children) b.onclick = () => { bath.run = +b.dataset.run; bath.start = performance.now(); bath.picked = true; };
  bath.start = performance.now();
  bath.ready = true;
  $('mini').hidden = setupOn;
}

function swap(toBath, instant = false) {  // 큰 화면 ↔ 작은 창. 전환 중에 다시 눌러도 그 자리에서 되돌아간다
  if (toBath === bathMain || (toBath && !bath.ready)) return;
  const now = performance.now(), u = clamp((now - swapT) / SWAP_MS, 0, 1);
  bathMain = toBath;
  swapT = instant ? -1e9 : now - (1 - u) * SWAP_MS;
  lastSwap = now;
  if (toBath) bath.start = now;  // 크게 볼 때는 샤워 끝난 0분부터
  if (toBath && !bath.modePicked && bath.turns++ > 0 && bath.surf && bath.mold) {  // 고르지 않았으면 화장실 차례마다 습도 → 결로 → 곰팡이
    const ks = Object.keys(BATH_MODES);
    setBathMode(ks[(ks.indexOf(bath.mode) + 1) % ks.length]);
  }
  if (!toBath) bath.picked = bath.modePicked = false;  // 작은 창에서는 세 조건을 돌아가며 보여준다
  document.body.classList.toggle('bath', toBath);
  $('mini').classList.toggle('live', toBath);
  controls.enabled = !toBath && !setupOn;
  bath.controls.enabled = toBath;
}
$('mini').onclick = () => swap(!bathMain);

function bathFrame(now, r, k) {  // 재생 위치 → 3D 색, 센서 점·글자, 왼쪽 숫자, 그래프
  const d = bath.data;
  let s = Math.max(0, (now - bath.start) / 1000);  // rAF 시각이 performance.now()보다 조금 앞설 수 있음
  if (s > 29 * BATH_MIN_S + BATH_HOLD_S) { bath.start = now; s = 0; if (!bath.picked) bath.run = (bath.run + 1) % d.runs.length; }
  const m = Math.min(29, s / BATH_MIN_S), i0 = Math.floor(m), i1 = Math.min(29, i0 + 1), f = m - i0;
  const run = d.runs[bath.run], at = a => a[i0] + (a[i1] - a[i0]) * f, mean = at(run.rh_mean);
  const RH = run.rh.map(at), T = run.t.map(at), E = RH.map((v, i) => v / 100 * psat(T[i]));
  bath.lo = Math.min(...RH); bath.hi = Math.max(...RH);  // 색 범위 = 지금 네 센서의 최저~최고 (4 %p보다 좁으면 넓힘)
  if (bath.hi - bath.lo < 4) { const c = (bath.lo + bath.hi) / 2; bath.lo = c - 2; bath.hi = c + 2; }
  bath.u.uLo.value = bath.lo; bath.u.uHi.value = bath.hi;
  cutNearWalls(d.room, bath.camera.position, bath.planes);
  fillMaps(m);
  const day = 56 * clamp(s / (29 * BATH_MIN_S), 0, 1) ** 1.5;  // 곰팡이: 같은 재생 시간에 8주 (뒤로 갈수록 천천히)
  mobFrame(day, 0.5 + 0.5 * k);
  bath.u.uN.value = bath.sensors.length;
  bath.u.uAmt.value = 0.3 + 0.7 * k;  // 커지면서 색이 차오른다
  if (bath.fog && bath.fog.visible) fogFrame(T, E, bath.u.uAmt.value);
  bath.sensors.forEach((b, i) => {
    const rh = RH[i], c = bathColor(rh);
    bath.u.uP.value[i].copy(b.mesh.position);
    bath.u.uT.value[i] = T[i];
    bath.u.uE.value[i] = E[i];
    b.mesh.material.color.set(c);
    setText(b.labB, rh.toFixed(1) + '%');
    place(b.label, b.mesh.position, bath.camera, r, k > 0.85 && bath.mode !== 'mold');
    if (k > 0) {
      setText(b.val, rh.toFixed(1));
      setText(b.sub, T[i].toFixed(1) + '°C');
      b.dot.style.background = c;
      bathSpark(b.canvas, run.rh[i], m, c);
    }
  });
  $('bLabels').style.opacity = clamp((k - 0.85) / 0.15, 0, 1);
  const big = bath.mode === 'cond' ? lerpA(bath.surf.runs[run.key].share0, m) : bath.mode === 'mold' ? lerpA(bath.mold.runs[run.key].max, day) : mean;
  const bigS = bath.mode === 'mold' ? big.toFixed(2) : big.toFixed(bath.mode === 'cond' ? 0 : 1);
  const when = bath.mode === 'mold' ? `${Math.floor(day)}일째` : `${i0}분`, what = { rh: '습도', cond: '결로', mold: '곰팡이 지수' }[bath.mode];
  setText($('miniTop'), bathMain ? 'LIVE · 지금 이 방' : `11.15 화장실 실험 · ${run.label} · ${when}`);
  setText($('miniMain'), bathMain ? `${fmt(val('room.RH'), 1)}% · 눌러서 돌아가기` : `${what} ${bigS}${bath.mode === 'mold' ? '' : '%'} · 눌러서 크게 보기`);
  if (k === 0) return;  // 아래는 큰 화면 글자
  setText($('bCap'), bath.mode === 'mold' ? `GIST 기숙사 화장실 · 하루 한 번 샤워 · ${Math.floor(day)}일째` : `GIST 기숙사 화장실 · 2026.11.15 실험 · 샤워 끝나고 ${i0}분`);
  setText($('bRh'), bigS);
  setText($('bUnit'), bath.mode === 'mold' ? '' : '%');
  const [status, color, pane] = bathText(run, big, day);
  setText($('bStatus'), status);
  $('bStatus').style.color = color;
  if ($('bPane').dataset.v !== pane) { $('bPane').innerHTML = pane; $('bPane').dataset.v = pane; }
  if (bath.mode === 'rh') ['lo', null, 'hi'].forEach((x, i) => setText($('bLg' + i), (x ? bath[x] : (bath.lo + bath.hi) / 2).toFixed(1) + ' %'));
  for (const b of $('bRuns').children) b.setAttribute('aria-pressed', +b.dataset.run === bath.run);
  if (bath.mode === 'mold') bathSpots(run, day);
  bathChart(bath.mode === 'mold' ? day : m, big);
}
function bathSpots(run, day) {  // 곰팡이: 오른쪽 = 8주 뒤 가장 심한 곳 4곳
  const rows = bath.mold.runs[run.key].spots.map(sp => { const M = lerpA(sp.M, day), [, lab, c] = MOLD_LV[moldLv(M)];
    return `<div class="srow spot"><i class="dot" style="background:${c}"></i><div class="name">${esc(sp.name)}<small>${lab}</small></div><div class="v" style="color:${c}">${M.toFixed(1)}</div></div>`; }).join('');
  const html = `<div class="cap"><span>SPOTS · 가장 심한 곳</span><span>곰팡이 지수</span></div>${rows}`;
  if ($('bSpots').dataset.v !== html) { $('bSpots').innerHTML = html; $('bSpots').dataset.v = html; }
}

function bathText(run, v, day) {  // 상태 글자, 색, 설명 줄 (버튼마다)
  if (bath.mode === 'rh') {
    const lvl = LEVELS.find(([max]) => v < max);
    return [lvl[1], lvl[2], '방 평균 상대습도 · 세 번 샤워하고 끝난 뒤 30분씩 잼 (센서 4개, 1분 평균)'];
  }
  if (bath.mode === 'cond') {
    const c = bath.surf.runs[run.key], m = Math.min(29, Math.max(0, (performance.now() - bath.start) / 1000 / BATH_MIN_S)), s2 = lerpA(c.share2, m), lo = lerpA(c.min, m);
    const st = v >= 20 ? ['결로 생김', '#2B44D6'] : s2 >= 50 ? ['결로 직전', '#6FA8FF'] : ['여유 있음', '#3DDC97'];
    return [st[0], st[1] === '#2B44D6' ? '#5A7BFF' : st[1], `벽·바닥·천장 중 지금 결로가 생기는 넓이 (여유 0 이하) · 직전(2 °C 이하)까지 <b>${s2.toFixed(0)}%</b> · 가장 아슬아슬한 곳 여유 <b>${lo.toFixed(1)} °C</b>`];
  }
  const r = bath.mold.runs[run.key], [, lab, c] = MOLD_LV[moldLv(v)];
  return [lab, c, `${Math.floor(day)}일째 (${Math.min(8, Math.floor(day / 7) + 1)}주) · 8주 뒤 지수 <b>${r.max[56].toFixed(2)}</b> · 주의 0.3 · 자라는 중 1 · 눈에 보임 3`];
}

function bathSpark(cv, arr, m, color) {  // 이 센서의 30분 습도 (세로 65–100 %, 네 센서 같음). 지나온 부분만 색
  const [g, w, h] = fitCanvas(cv), X = i => i / 29 * w, Y = v => h - 2 - tRH(v) * (h - 4);
  const line = () => { g.beginPath(); arr.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v))); };
  g.fillStyle = 'rgba(255,255,255,.06)';
  g.fillRect(0, h - 1, w, 1);
  line(); g.strokeStyle = 'rgba(138,147,160,.35)'; g.lineWidth = 1.2; g.stroke();
  g.save(); g.beginPath(); g.rect(0, 0, X(m), h); g.clip();
  line(); g.strokeStyle = color; g.lineWidth = 1.6; g.stroke();
  g.restore();
  const i0 = Math.floor(m), v = arr[i0] + (arr[Math.min(29, i0 + 1)] - arr[i0]) * (m - i0);
  g.fillStyle = color; g.beginPath(); g.arc(X(m), Y(v), 2.5, 0, 7); g.fill();
}

function bathChart(x, cur) {  // 세 조건 그래프 (습도 = 방 평균, 결로 = 젖은 넓이, 곰팡이 = 가장 높은 지수 8주). 고른 조건은 밝게, 지금 = 세로선 + 점
  const runs = bath.data.runs, md = bath.mode;
  const S = md === 'cond' ? { a: r => bath.surf.runs[r.key].share0, y: v => v / 100, f: v => v.toFixed(0) + '%', ticks: [[0, '0분'], [10, '10분'], [20, '20분'], [29, '29분']], c: '#6FA8FF' }
    : md === 'mold' ? { a: r => bath.mold.runs[r.key].max, y: v => Math.min(v, 6) / 6, f: v => v.toFixed(2), ticks: [[0, '0일'], [14, '2주'], [28, '4주'], [56, '8주']], c: '#FF8A4C' }
    : { a: r => r.rh_mean, y: tRH, f: v => v.toFixed(1) + '%', ticks: [[0, '0분'], [10, '10분'], [20, '20분'], [29, '29분']], c: '#7FE3FF' };
  const n = S.a(runs[0]).length - 1, [g, w, h] = fitCanvas($('bChart')), R = w - 180, X = i => i / n * R, Y = v => 4 + (1 - S.y(v)) * (h - 22);
  g.font = '500 10px "SF Mono", Menlo, monospace';
  g.fillStyle = '#8A93A0';
  for (const [i, t] of S.ticks) g.fillText(tr(t), Math.min(X(i), R - 22), h - 3);
  const ends = runs.map((r, k) => ({ k, r, a: S.a(r), y: Y(S.a(r)[n]) })).sort((a, b) => a.y - b.y);
  ends.forEach((e, i) => { if (i) e.y = Math.max(e.y, ends[i - 1].y + 15); });  // 끝 글자가 안 겹치게
  for (const { k, r, a, y } of ends) {
    const on = k === bath.run;
    g.beginPath();
    a.forEach((v, i) => i ? g.lineTo(X(i), Y(v)) : g.moveTo(X(i), Y(v)));
    g.strokeStyle = on ? '#E9EDF2' : 'rgba(138,147,160,.4)';
    g.lineWidth = on ? 2 : 1.2;
    g.stroke();
    g.font = `${on ? 800 : 500} 12px "Apple SD Gothic Neo", sans-serif`;
    g.fillStyle = on ? '#E9EDF2' : '#8A93A0';
    g.fillText(`${tr(r.label)} ${S.f(a[n])}`, R + 12, y + 4);
  }
  g.fillStyle = S.c;
  g.fillRect(X(x), 2, 1, h - 18);
  g.beginPath(); g.arc(X(x), Y(cur), 4, 0, 7); g.fill();
}

// ---------- 시작 ----------
await loadConfig();
buildRoom();
buildSensors();
setMode('cond');
setText($('lgNote'), `벽 온도는 재지 않고 공기보다 ${SURF_DT} °C 낮다고 가정한 추정`);
resize();
orbitHome();
loadScan();
loadBath();
poll();
setInterval(() => {
  const d = new Date(), p = n => String(n).padStart(2, '0');
  setText($('hudClock'), `${d.getFullYear()}.${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`);
  drawList();
}, 1000);

const tmp = new THREE.Vector3();
let last = performance.now();
renderer.setAnimationLoop(now => {
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  if (!setupOn) controls.update(dt);
  bath.controls.update(dt);
  if (bath.ready && !setupOn && !holding && now - Math.max(lastSwap, lastInput) > AUTO_MS) swap(!bathMain);
  // k: 0 = 실시간 방이 큰 화면, 1 = 화장실이 큰 화면, 그 사이 = 자리를 바꾸는 중 (cubic in-out)
  const u = clamp((now - swapT) / SWAP_MS, 0, 1), e = u < 0.5 ? 4 * u ** 3 : 1 - (2 - 2 * u) ** 3 / 2, k = bathMain ? e : 1 - e;
  const full = { x: 0, y: 0, w: innerWidth, h: innerHeight }, mini = miniRect();
  const rLive = lerpRect(full, mini, k, 0, 0.2), rBath = lerpRect(mini, full, k, 0.22, -0.04);  // 실시간은 아래로, 화장실은 오른쪽으로 휘어 지나감
  aim(camera, rLive, setupOn ? -260 : rLive.w * SHIFT * (1 - k), 1 + 0.3 * k);
  aim(bath.camera, rBath, rBath.w * SHIFT * k, 1.3 - 0.3 * k);
  $('mini').classList.toggle('moving', u < 1);
  $('labels').style.opacity = clamp((0.15 - k) / 0.15, 0, 1);
  cutNearWalls();
  shell.visible = !model;
  risk.uN.value = setupOn ? 0 : used.length;  // 설정 중에는 바닥이 잘 보이게 색을 끈다
  used.forEach((s, i) => { risk.uP.value[i].copy(s.mesh.position); risk.uT.value[i] = val(s.id + ':T'); risk.uE.value[i] = wall(val(s.id + ':T'), val(s.id)).e; });
  for (const s of sensors) {
    const v = val(s.id), T = val(s.id + ':T'), w = v == null || T == null ? null : wall(T, v);
    s.mesh.material.color.copy(!s.r || !w ? tmpColor.set(0x3a3f47) : s.fresh ? tmpColor.set(tint(w)) : tmpColor.set(0x5a606a));
    s.mesh.scale.setScalar(setupOn && s.board === pick ? 1.8 : 1);
    s.mesh.visible = !setupOn || s.h === s.lowest;
    if (!s.xyz || (setupOn && s.h !== s.lowest)) { s.label.style.display = 'none'; continue; }  // 설정 중: 보드마다 라벨 하나
    place(s.label, s.mesh.position, camera, rLive, k < 0.15);
    setText(s.labB, setupOn ? s.board : !w ? '--' : mode === 'cond' ? `여유 ${w.margin.toFixed(1)}°C` : `표면 ${w.rhs.toFixed(0)}% · ${when(w.weeks)}`);
  }
  hero();
  if (bath.ready) bathFrame(now, rBath, k);
  renderer.setScissorTest(false);
  renderer.setClearColor(0x000000, 0);
  renderer.clear();
  renderer.setScissorTest(true);
  const views = [[scene, camera, rLive]];
  if (bath.ready && !setupOn) views[k > 0.5 ? 'unshift' : 'push']([bath.scene, bath.camera, rBath]);  // 큰 쪽 먼저, 작은 쪽이 위에
  for (const [sc, cam, r] of views) draw(sc, cam, r);
});

$('langBtn').onclick = () => setLang(lang === 'en' ? 'ko' : 'en');
const langLabel = () => setText($('langBtn'), lang === 'en' ? '한국어' : 'EN');
addEventListener('langchange', () => { langLabel(); if (bath.ready) setBathMode(bath.mode); });
langLabel();
window.dash = { get state() { return state; }, val, setup, camera, controls, swap, bath, setBathMode, setLang };  // 검사·디버그용 (브라우저 콘솔에서 dash.state)
if (new URLSearchParams(location.search).has('setup')) setup(true);  // 주소 ?setup 이면 현장 설정 화면으로 시작
