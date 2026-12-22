// 대시보드 '곰팡이' 버튼용 bath/mold.json. 시연 영상 S4(demo/video/s4_split/build_data.mjs)와 같은 방법:
// 팀 곰팡이 지도(surface_model/report/mold_map_data.js)는 칸마다 8주 값만 있어서, 1–55일은 VTT 성장식으로 역산 추정
//   dM/dt = r * k1(M) * k2(M), k1 = 1 (M<1) | 2 (M>=1), k2 = 1 - exp(2.3 (M - 6)), r = 칸마다 상수 (56일에 8주 값이 되게), M(0) = 0
// 영상과 다른 점: 카메라가 돌아서 벽·바닥·천장 6면 모두에 곰팡이 자리를 두고, 조건 3개 모두 만든다.
// 실행: node bath/build_mold.mjs
import fs from "node:fs";
import vm from "node:vm";

const SRC = new URL("../../../surface_model/report/mold_map_data.js", import.meta.url);
const ctx = { window: {} }; vm.runInNewContext(fs.readFileSync(SRC, "utf8"), ctx);
const D = ctx.window.MOLDMAP, DAYS = 56, MMAX = 6;

const step = 0.001, S = [0];
for (let m = step; m < MMAX - 0.01; m += step) { const mm = m - step / 2; S.push(S.at(-1) + step / ((mm < 1 ? 1 : 2) * (1 - Math.exp(2.3 * (mm - MMAX))))); }
const Sof = M => { const i = Math.min(S.length - 1, M / step), a = Math.floor(i); return S[a] + (S[Math.min(a + 1, S.length - 1)] - S[a]) * (i - a); };
const Fof = s => { let lo = 0, hi = S.length - 1; while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (S[mid] <= s) lo = mid; else hi = mid; } return (lo + (s - S[lo]) / (S[hi] - S[lo] || 1)) * step; };
const traj = Mf => { const sf = Sof(Mf); return Array.from({ length: DAYS + 1 }, (_, d) => +Fof(sf * d / DAYS).toFixed(3)); };
{ const t = traj(5.67); console.assert(Math.abs(t[56] - 5.67) < 0.01 && t.every((v, i) => !i || v >= t[i - 1]), "traj 5.67"); }

const cell = (f, k) => { const i = Math.floor(k / f.nv), j = k % f.nv, p = [0, 0, 0]; p[f.axis] = f.value; p[f.u] = (i + .5) * D.grid; p[f.v] = (j + .5) * D.grid; return p; };
function mulberry(a) { return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const R = D.room;
const blocked = ([x, y, z]) =>   // 영상과 같음: 문짝·변기·세면대·환풍기 자리에는 안 둠
  (y === 0 && x > 1.02 && x < 1.88 && z < 2.08) || (x > 1.78 && y > 0.7 && y < 1.2 && z < 0.95) ||
  (x > 0.9 && x < 1.45 && y > 1.0 && z < 0.95) || (x === 2.39 && y > 0.45 && y < 0.95 && z > 1.75);
const FACES = D.faces.map((f, i) => i).filter(i => [0, R.x, R.y, R.z].includes(D.faces[i].value) || D.faces[i].value === 0);  // 유리 가림막 제외
const face = p => FACES.find(i => Math.abs(p[D.faces[i].axis] - D.faces[i].value) < 1e-6);
const normal = fi => { const f = D.faces[fi], n = [0, 0, 0]; n[f.axis] = f.sign; return n; };  // 방 안쪽

const out = { days: DAYS, minM: 0.12, runs: {} };
for (const C of D.conds) {
  const max = traj(C.spots[0].M), cand = [];
  FACES.forEach(fi => C.M[fi].forEach((m, k) => { const p = cell(D.faces[fi], k); if (!blocked(p) && m >= 1) cand.push({ p, m, fi, w: (Math.min(m, 6) / 6) ** 3 }); }));
  const picked = C.spots.filter(s => face(s.p) != null && !blocked(s.p)).map(s => ({ p: s.p, m: s.M, fi: face(s.p) }));
  const want = C.key === "closed" ? 40 : 2, rnd = mulberry(7), total = cand.reduce((a, c) => a + c.w, 0);
  for (let tries = 0; picked.length < want && tries < 20000 && cand.length; tries++) {
    let r = rnd() * total, c = cand[0]; for (const q of cand) { r -= q.w; if (r <= 0) { c = q; break; } }
    if (picked.every(q => Math.hypot(q.p[0] - c.p[0], q.p[1] - c.p[1], q.p[2] - c.p[2]) > 0.3)) picked.push(c);
  }
  out.runs[C.key] = {
    label: C.label, max,
    mobs: picked.slice(0, want).map((c, i) => { const f = D.faces[c.fi]; return { p: c.p.map(v => +v.toFixed(3)), n: normal(c.fi), u: f.u, v: f.v, s: i % 3, Mf: c.m, M: traj(c.m) }; }),
    spots: C.spots.slice(0, 4).map(s => ({ name: s.name, Mf: s.M, M: traj(s.M) })),
  };
  console.log(C.key, "Mtop", C.spots[0].M, "mobs", out.runs[C.key].mobs.length, out.runs[C.key].mobs.slice(0, 6).map(m => m.Mf).join(" "));
}
fs.writeFileSync(new URL("./mold.json", import.meta.url), JSON.stringify(out));
