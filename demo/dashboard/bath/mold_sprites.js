const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
function mulberry(a) { return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
function mobCanvas(level, seed, k = 3) {
  const c = document.createElement("canvas"); c.width = c.height = 160 * k; const x = c.getContext("2d"); x.scale(k, k);
  const rnd = mulberry(seed), cx = 80, cy = 84, R = 52, bumps = 7 + Math.floor(rnd() * 3), ph = rnd() * 6.28;
  const r = a => R * (1 + 0.11 * Math.sin(bumps * a + ph) + 0.05 * Math.sin(3 * a + ph * 2));
  const body = ["#6b4fa8", "#8466c4", "#9f8bd6", "#b3a9cf"][level];
  x.strokeStyle = body; x.lineWidth = 2.2; x.lineCap = "round";
  for (let k = 0; k < 26; k++) {
    const a = k / 26 * 6.283 + rnd() * .1, r0 = r(a) - 2, len = 8 + rnd() * 9;
    x.beginPath(); x.moveTo(cx + r0 * Math.cos(a), cy + r0 * Math.sin(a));
    x.quadraticCurveTo(cx + (r0 + len * .6) * Math.cos(a + .08), cy + (r0 + len * .6) * Math.sin(a + .08), cx + (r0 + len) * Math.cos(a - .05), cy + (r0 + len) * Math.sin(a - .05)); x.stroke();
  }
  x.beginPath(); for (let k = 0; k <= 90; k++) { const a = k / 90 * 6.2832; x[k ? "lineTo" : "moveTo"](cx + r(a) * Math.cos(a), cy + r(a) * Math.sin(a)); }
  const gr = x.createRadialGradient(cx - 18, cy - 22, 6, cx, cy, R * 1.15); gr.addColorStop(0, "#fff8"); gr.addColorStop(.25, body); gr.addColorStop(1, body);
  x.fillStyle = gr; x.fill(); x.lineWidth = 3; x.strokeStyle = "#2b2140"; x.stroke();
  x.fillStyle = "#2b214055"; for (let k = 0; k < 5; k++) { const a = rnd() * 6.28, d = 20 + rnd() * 22; x.beginPath(); x.ellipse(cx + d * Math.cos(a), cy + d * Math.sin(a) + 6, 5 + rnd() * 3, 4 + rnd() * 3, rnd() * 3, 0, 7); x.fill(); }
  const ey = cy - 6, ex = 17, lid = [0.15, 0.35, 0.55, 0.6][level];
  for (const sx of [-1, 1]) {
    x.fillStyle = "#fff"; x.beginPath(); x.ellipse(cx + sx * ex, ey, 10, 11, 0, 0, 7); x.fill(); x.lineWidth = 2; x.strokeStyle = "#2b2140"; x.stroke();
    x.fillStyle = "#2b2140"; x.beginPath(); x.arc(cx + sx * ex - sx * 2, ey + 2, 4.5, 0, 7); x.fill();
    if (level >= 2) { x.fillStyle = body; x.fillRect(cx + sx * ex - 11, ey - 12, 22, 22 * lid); }
    if (level <= 1) { x.lineWidth = 4; x.beginPath(); x.moveTo(cx + sx * (ex + 12), ey - 16 + (level ? 2 : 0)); x.lineTo(cx + sx * (ex - 8), ey - 10); x.stroke(); }
  }
  x.fillStyle = "#2b2140";
  if (level === 0) {
    x.beginPath(); x.ellipse(cx, cy + 22, 20, 13, 0, 0, Math.PI); x.lineTo(cx - 20, cy + 22); x.fill();
    x.fillStyle = "#fff"; for (const sx of [-1, 1]) { x.beginPath(); x.moveTo(cx + sx * 13, cy + 22); x.lineTo(cx + sx * 8, cy + 22); x.lineTo(cx + sx * 10.5, cy + 31); x.fill(); }
  } else if (level === 1) {
    x.beginPath(); x.ellipse(cx, cy + 22, 13, 7, 0, 0, Math.PI); x.fill();
    x.fillStyle = "#fff"; x.beginPath(); x.moveTo(cx + 3, cy + 22); x.lineTo(cx + 9, cy + 22); x.lineTo(cx + 6, cy + 27); x.fill();
  } else {
    x.lineWidth = 2.5; x.strokeStyle = "#2b2140"; x.beginPath(); x.moveTo(cx - 8, cy + 22); x.quadraticCurveTo(cx - 4, cy + 18, cx, cy + 22); x.quadraticCurveTo(cx + 4, cy + 26, cx + 8, cy + 22); x.stroke();
  }
  return c;
}
const SPR = [0, 1, 2, 3].map(l => [0, 1, 2].map(v => mobCanvas(l, 11 + l * 7 + v * 31, 2)));
