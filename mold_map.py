"""Where will mold grow first? Mold index on every bathroom surface + a cleaning order.

Each wall, floor, ceiling and both faces of the glass partition is sampled on a grid (GRID m).
At each surface point:
  air    = the four sensors' one-day curves (mold.extend_day: measured 0-29 min, then extrapolated),
           blended by barrier-aware IDW (process.dist / interp, the same as the room field)
  surface= the same vapour on a surface DT_SURF °C colder than the air, DT_CORNER more within CORNER m
           of a second room plane (corners and edges are colder: thermal bridge)        [assumption]
  splash = inside the shower enclosure below SPLASH_TOP the surface is wet with liquid water
           (RH 100 %) until the air there drops below RHcrit                              [assumption]
  mold   = mold.py VTT model, one shower a day, WEEKS weeks, very sensitive surface (soap scum, silicone)
Then the hottest cells (CELL m) are picked with spacing MIN_GAP m and named, worst first.

Run:  .venv/bin/python mold_map.py      -> docs/report_2026-11-15/mold_map_data.js (+ mold_map_scan.js)
Test: .venv/bin/python mold_map.py --test
"""
import base64, json, sys
from pathlib import Path

import numpy as np

from mold import extend_day, rh_crit, growth_per_day, surface_rh, C_MAT
from process import barriers, dist

HERE = Path(__file__).parent
OUT = HERE / "docs/report_2026-11-15"
GRID, CELL, MIN_GAP = 0.04, 0.30, 0.45
DT_SURF, DT_CORNER, CORNER = 2.0, 1.0, 0.15
SPLASH_TOP, STEP_MIN, WEEKS = 1.9, 10, 8
BASE_T, BASE_RH = 24.5, 62.0


def faces(cfg):
    """Room planes + both sides of each barrier panel -> list of dicts with a grid of points (u, v axes)."""
    X, Y, Z = cfg["room"]["x"], cfg["room"]["y"], cfg["room"]["z"]
    out = [  # name, fixed axis, value, (u axis, u max), (v axis, v max), inward normal sign
        ("바닥", 2, 0.0, (0, X), (1, Y), +1), ("천장", 2, Z, (0, X), (1, Y), -1),
        ("샤워부스 안쪽 벽", 0, 0.0, (1, Y), (2, Z), +1), ("변기 쪽 벽", 0, X, (1, Y), (2, Z), -1),
        ("문 쪽 벽", 1, 0.0, (0, X), (2, Z), +1), ("세면대·샤워기 쪽 벽", 1, Y, (0, X), (2, Z), -1),
    ]
    for f in cfg.get("fixtures", {}).values():
        if f.get("barrier"):
            lo, hi = np.array(f["lo"]), np.array(f["hi"])
            c = (lo[0] + hi[0]) / 2
            out += [("유리 가림막 (샤워부스 쪽)", 0, c - 0.006, (1, Y), (2, hi[2]), -1),
                    ("유리 가림막 (세면대 쪽)", 0, c + 0.006, (1, Y), (2, hi[2]), +1)]
    res = []
    for name, ax, val, (ua, umax), (va, vmax), sign in out:
        us = np.arange(GRID / 2, umax, GRID)
        vs = np.arange(GRID / 2, vmax, GRID)
        U, V = np.meshgrid(us, vs, indexing="ij")
        P = np.zeros((U.size, 3))
        P[:, ax], P[:, ua], P[:, va] = val, U.ravel(), V.ravel()
        res.append(dict(name=name, axis=ax, value=val, u=ua, v=va, umax=umax, vmax=vmax, sign=sign,
                        nu=len(us), nv=len(vs), P=P))
    return res


def corner_dist(P, room):
    """Distance from each point to the nearest room plane it is not on (0 m = edge/corner)."""
    d = np.stack([P[:, 0], room["x"] - P[:, 0], P[:, 1], room["y"] - P[:, 1], P[:, 2], room["z"] - P[:, 2]], 1)
    d.sort(1)
    return d[:, 1]  # smallest is the own plane (~0); the next one is the nearest other plane


def day_curves(report, cond_key):
    """Per sensor: one day of air T and RH at STEP_MIN steps -> (S x K) each."""
    run = next(r for r in report["runs"] if r["key"] == cond_key)
    Ts, RHs = [], []
    for li in range(len(report["locations"])):
        _, T, RH, _ = extend_day(run["minutes"], run["t"][li], run["rh"][li], BASE_T, BASE_RH)
        Ts.append(T[::STEP_MIN])
        RHs.append(RH[::STEP_MIN])
    return np.array(Ts), np.array(RHs)


def mold_days(Tsurf, RHsurf, days, cls="vs"):
    """Vectorised mold.simulate over points: (K x N) one-day surface curves repeated -> M at the end of each day."""
    N = Tsurf.shape[1]
    M, dry_h = np.zeros(N), np.zeros(N)
    crit = rh_crit(Tsurf)
    out = np.zeros((days, N))
    for d in range(days):
        for k in range(Tsurf.shape[0]):
            wet = RHsurf[k] >= crit[k]
            g = growth_per_day(Tsurf[k], RHsurf[k], M, cls) * STEP_MIN / 1440
            rate = np.where(dry_h <= 6, -0.00133, np.where(dry_h <= 24, 0.0, -0.000667))
            M = np.where(wet, M + g, np.maximum(0, M + C_MAT * rate * STEP_MIN / 60))
            dry_h = np.where(wet, 0.0, dry_h + STEP_MIN / 60)
        out[d] = M
    return out


def surface_mold(cfg, report, cond_key, P, dT, splash):
    """Air at the points (IDW of sensor day curves), surface RH, splash override -> (days x N) mold index."""
    from process import sensors
    _, _, S = sensors(cfg)
    Ts, RHs = day_curves(report, cond_key)
    w = 1 / np.maximum(dist(P, S, barriers(cfg)), 1e-9) ** cfg["idw_power"]
    w /= w.sum(1, keepdims=True)
    Ta, RHa = Ts.T @ w.T, RHs.T @ w.T  # (K x N)
    Tsf = Ta - dT
    RHsf = surface_rh(Ta, RHa, dT)
    air_wet = RHa >= rh_crit(Ta)
    first_dry = np.where(air_wet.all(0), Ta.shape[0], np.argmin(air_wet, 0))  # first step the air is under RHcrit
    k = np.arange(Ta.shape[0])[:, None]
    RHsf = np.where(splash & (k < first_dry), 100.0, RHsf)
    return mold_days(Tsf, RHsf, WEEKS * 7), (first_dry * STEP_MIN)


def describe(face, p, room, cfg):
    """Human name for a spot: surface + where on it."""
    x, y, z = p
    inside = x < 0.9
    bits = [face["name"]]
    if face["axis"] == 2:
        bits.append("샤워부스 위" if inside and face["name"] == "천장" else ("샤워부스 바닥" if inside else ""))
        near = [n for n, dd in (("문 쪽", y), ("세면대 쪽", room["y"] - y), ("샤워부스 벽", x), ("변기 쪽", room["x"] - x)) if dd < CORNER * 1.5]
        if near:
            bits.append("모서리 (" + "·".join(near) + ")")
        if face["name"] == "바닥" and x > 1.9:
            bits.append("변기 주변")
    else:
        if face["axis"] == 1:
            bits.append("샤워부스 안" if inside else ("세면대 옆" if face["name"].startswith("세면대") and 1.0 < x < 2.05 else ""))
        bits.append("천장 바로 아래" if z > room["z"] - 0.35 else ("바닥 줄눈 근처" if z < 0.3 else f"높이 {z:.1f} m"))
        if face["axis"] == 1 and x < CORNER * 1.5:
            bits.append("샤워부스 쪽 구석")
        elif face["axis"] == 1 and room["x"] - x < CORNER * 1.5:
            bits.append("변기 쪽 구석")
        elif face["axis"] == 0 and y < CORNER * 1.5:
            bits.append("문 쪽 구석")
        elif face["axis"] == 0 and room["y"] - y < CORNER * 1.5:
            bits.append("세면대 쪽 구석")
    return " · ".join(b for b in bits if b)


LEVELS = [(3, "눈에 보임", "지금 청소"), (1, "자라는 중", "이번 주 청소"), (0.3, "주의", "환기 신경 쓰기"), (0, "괜찮음", "")]


def level(M):
    return next((i, lab, act) for i, (th, lab, act) in enumerate(LEVELS) if M >= th)


def hotspots(fcs, Mend, room, cfg, top=8):
    """Rank CELL x CELL cells by their 75th-percentile mold index, at most 2 per surface and MIN_GAP apart, worst first."""
    cells = []
    for fi, f in enumerate(fcs):
        m = Mend[fi].reshape(f["nu"], f["nv"])
        n = max(1, int(round(CELL / GRID)))
        for i in range(0, f["nu"], max(1, n // 2)):
            for j in range(0, f["nv"], max(1, n // 2)):
                blk = m[i:i + n, j:j + n]
                if blk.size < n * n / 2:
                    continue
                P = f["P"].reshape(f["nu"], f["nv"], 3)[i:i + n, j:j + n].reshape(-1, 3)
                cells.append((float(np.percentile(blk, 75)), fi, P.mean(0)))
    cells.sort(key=lambda c: -c[0])
    picked = []
    for score, fi, c in cells:
        if score < 0.05 or len(picked) >= top:
            break
        if sum(q["face"] == fi for q in picked) < 2 and all(np.linalg.norm(c - q["p"]) >= MIN_GAP for q in picked):  # spread over surfaces
            picked.append({"M": score, "face": fi, "p": c})
    return [{"rank": k + 1, "M": round(h["M"], 2), "level": level(h["M"])[0],
             "name": describe(fcs[h["face"]], h["p"], room, cfg), "p": [round(float(v), 3) for v in h["p"]]}
            for k, h in enumerate(picked)]


def build():
    cfg = json.loads((HERE / "config.json").read_text())
    report = json.loads((HERE / "data/report_2026-11-15/report_data.json").read_text())
    room = cfg["room"]
    fcs = faces(cfg)
    P = np.concatenate([f["P"] for f in fcs])
    cut = np.cumsum([0] + [len(f["P"]) for f in fcs])
    dT = DT_SURF + DT_CORNER * (corner_dist(P, room) < CORNER)
    inside = P[:, 0] < 0.9
    inside |= np.isin(np.repeat(np.arange(len(fcs)), np.diff(cut)), [i for i, f in enumerate(fcs) if "샤워부스 쪽" in f["name"]])
    splash = inside & (P[:, 2] < SPLASH_TOP)
    data = {"room": room, "grid": GRID, "weeks": WEEKS, "levels": [[t, l, a] for t, l, a in LEVELS],
            "assume": {"dT": DT_SURF, "dT_corner": DT_CORNER, "corner_m": CORNER, "splash_top": SPLASH_TOP},
            "sensors": [{"label": b["label"], "p": [b["x"], b["y"], b["heights"]["lo"]]} for b in cfg["boards"].values()],
            "fixtures": cfg.get("fixtures", {}),
            "faces": [{k: f[k] for k in ("name", "axis", "value", "u", "v", "umax", "vmax", "sign", "nu", "nv")} for f in fcs],
            "conds": []}
    for r in report["runs"]:
        M, wet_min = surface_mold(cfg, report, r["key"], P, dT, splash)
        Mend = [M[-1, cut[i]:cut[i + 1]] for i in range(len(fcs))]
        spots = hotspots(fcs, Mend, room, cfg)
        data["conds"].append({"key": r["key"], "label": r["label"],
                              "M": [[round(float(v), 2) for v in m] for m in Mend],
                              "spots": spots,
                              "area": {lab: round(float((M[-1] >= th).mean() * 100), 1) for th, lab, _ in LEVELS[:3]}})
        print(f"{r['label']}: max M {M[-1].max():.2f}, area >=1: {(M[-1] >= 1).mean() * 100:.0f}%")
        for s in spots:
            print(f"   {s['rank']}. M {s['M']:.2f}  {s['name']}")
    (OUT / "mold_map_data.js").write_text("window.MOLDMAP = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n")
    scan = HERE / cfg["scan"]
    (OUT / "mold_map_scan.js").write_text('window.SCAN_B64 = "' + base64.b64encode(scan.read_bytes()).decode() + '";\n')
    print("->", OUT / "mold_map_data.js", "+ mold_map_scan.js")


def test():
    cfg = json.loads((HERE / "config.json").read_text())
    fcs = faces(cfg)
    room = cfg["room"]
    assert len(fcs) == 8 and all(f["P"].shape[0] == f["nu"] * f["nv"] for f in fcs)
    floor = fcs[0]["P"]
    assert np.allclose(floor[:, 2], 0) and floor[:, 0].max() < room["x"]
    cd = corner_dist(np.array([[0.02, 0.5, 0.0], [1.2, 0.7, 0.0]]), room)
    assert cd[0] < 0.03 and cd[1] > 0.5  # floor point by the shower wall vs floor centre
    # vectorised mold == scalar mold.simulate on a constant wet day / a dry day
    from mold import simulate
    T, RH = np.full((144, 2), 25.0), np.stack([np.full(144, 95.0), np.full(144, 60.0)], 1)
    Mv = mold_days(T, RH, 3)
    Ms = simulate(np.full(3 * 1440, 25.0), np.full(3 * 1440, 95.0), 1.0)
    assert abs(Mv[-1, 0] - Ms[-1]) / Ms[-1] < 0.02 and Mv[-1, 1] == 0, (Mv[-1], Ms[-1])
    assert level(3.2)[1] == "눈에 보임" and level(0.1)[1] == "괜찮음"
    print("test ok")


if __name__ == "__main__":
    test() if "--test" in sys.argv else build()
