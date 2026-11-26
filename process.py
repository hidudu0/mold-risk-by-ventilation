"""Raw BLE logs -> tables + ParaView field for StudyClimate.

Run:   .venv/bin/python process.py [data/raw_*.csv ...] [--event 2026-11-10T15:00]
Calib: .venv/bin/python process.py data/raw_<colocated>.csv --calib
       (all sensors side by side ~30 min -> offsets.json, applied to every later run)
Test:  .venv/bin/python process.py --test

Settings: config.json (room size, board positions, step, grid, method, target).
Outputs in out/:
  readings.csv   one row per frame x sensor: time,frame,id,label,x,y,z,CO2,T,RH,Td   (Q1, Blender/ParaView points)
  summary.csv    per sensor: mean/min/max, latest, distance to target, LOO error, response time  (Q1, Q4, Q5, Q3)
  gradient.csv   per frame x board: dT/dz between 2.0 m and 1.1 m (°C/m)  (Q2)
  points/points_NNNN.csv   sensors per frame (ParaView opens as time series -> TableToPoints)
  field.pvd + field/field_NNNN.vti   interpolated T,RH,Td,CO2 + dist to nearest sensor (m)
                 + wet_min = minutes so far with RH >= mold.rh_wet (last frame = mold-risk map)  (slices, volume)
                 + mold_rate = VTT mold growth (index/day) if this T, RH lasted; mold_M = growth so far (mold.py)
Mold (config "mold"): summary.csv adds RH_peak, wet_min (minutes RH >= rh_wet), dry_wet_min / dry_min
  (minutes from the RH peak until RH first drops below rh_wet / rh_dry; "never" = still above when the log ends).
"""
import csv, glob, json, shutil, sys, warnings
from datetime import datetime
from pathlib import Path

import numpy as np

from mold import growth_per_day

HERE = Path(__file__).parent
VARS = ["CO2", "T", "RH", "Td"]


def dewpoint(T, RH):
    """Magnus formula (Sonntag 1990 constants), °C. Good to ~0.1 °C in room range."""
    a, b = 17.62, 243.12
    g = np.log(RH / 100) + a * T / (b + T)
    return b * g / (a - g)


def sensors(cfg):
    """-> ids ['FoV-1/lo', ...], labels, positions (S x 3) from config. A board's own "heights" overrides the global one."""
    ids, labels, pos = [], [], []
    for board, p in cfg["boards"].items():
        for slot, z in cfg["heights"].items():
            ids.append(f"{board}/{slot}")
            labels.append(p["label"])
            pos.append((p["x"], p["y"], p.get("heights", {}).get(slot, z)))
    return ids, labels, np.array(pos, float)


def load(files, ids, offsets):
    """Raw CSV rows -> list of (sensor index, unix, CO2, T, RH), calibration offsets subtracted."""
    idx = {s: i for i, s in enumerate(ids)}
    rows = []
    for f in files:
        for r in csv.DictReader(open(f)):
            sid = f'{r["board"]}/{r["slot"]}'
            if sid not in idx:
                continue  # board not in config.json
            off = offsets.get(sid, {})
            rows.append((idx[sid], float(r["unix"]),
                         *(float(r[k]) - off.get(k, 0.0) for k in ("CO2", "T", "RH"))))
    if not rows:
        sys.exit("no readings for boards in config.json")
    return rows


def frames(rows, S, step):
    """Average readings into step-second frames. -> times (F,), {var: (F x S) with nan = no data}."""
    t0 = min(r[1] for r in rows) // step * step
    F = int((max(r[1] for r in rows) - t0) // step) + 1
    sums, cnt = np.zeros((3, F, S)), np.zeros((F, S))
    for j, u, *v in rows:
        f = int((u - t0) // step)
        sums[:, f, j] += v
        cnt[f, j] += 1
    with np.errstate(invalid="ignore"):
        co2, T, RH = sums / cnt
    keep = (cnt > 0).sum(1) >= 2  # need 2+ sensors to interpolate
    V = {"CO2": co2[keep], "T": T[keep], "RH": RH[keep], "Td": dewpoint(T[keep], RH[keep])}
    return (t0 + step * np.arange(F))[keep], V


def barriers(cfg):
    """Fixtures with "barrier": true -> [(axis 0/1, plane coordinate, top z)]. Air only gets past over the top edge.
    shortcut: assumes the panel runs wall to wall along its other horizontal axis (true for the bathroom partition);
    a panel with a side gap would also need a path around its end."""
    out = []
    for f in cfg.get("fixtures", {}).values():
        if f.get("barrier"):
            lo, hi = np.array(f["lo"], float), np.array(f["hi"], float)
            ax = int(np.argmin((hi - lo)[:2]))  # thin horizontal axis = panel normal
            out.append((ax, (lo[ax] + hi[ax]) / 2, hi[2]))
    return out


def dist(Q, P, bars=()):
    """Distance (len(Q) x len(P)). A straight line that hits a barrier below its top is replaced by the
    shortest path over the top edge (unfolded: sqrt((a + b)^2 + along^2), a/b = distance to the edge)."""
    q, p = Q[:, None], P[None]
    d = np.linalg.norm(q - p, axis=2)
    for ax, c, top in bars:
        sq, sp = q[..., ax] - c, p[..., ax] - c
        cross = sq * sp < 0
        with np.errstate(divide="ignore", invalid="ignore"):
            zc = p[..., 2] + sp / (sp - sq) * (q[..., 2] - p[..., 2])  # height where the line meets the plane
        a, b = np.hypot(sq, q[..., 2] - top), np.hypot(sp, p[..., 2] - top)
        over = np.hypot(a + b, q[..., 1 - ax] - p[..., 1 - ax])
        d = np.where(cross & (zc < top), over, d)
    return d


def interp(P, v, Q, method, power, bars=(), d=None):
    """Values v at sensor points P (nan = missing) -> estimates at points Q.
    IDW uses dist() (barrier-aware); d = precomputed dist(Q, P, bars). RBF uses straight lines (no barriers)."""
    ok = ~np.isnan(v)
    if method == "rbf" and ok.sum() >= 5:
        from scipy.interpolate import RBFInterpolator  # lazy: Blender's Python has no scipy (IDW only there)
        try:
            return RBFInterpolator(P[ok], v[ok], kernel="linear", degree=1)(Q)  # degree 1 keeps gradients
        except (np.linalg.LinAlgError, ValueError):
            pass  # degenerate layout (e.g. one height missing) -> IDW
    d = (dist(Q, P, bars) if d is None else d)[:, ok]
    w = 1 / np.maximum(d, 1e-9) ** power
    return (w * v[ok]).sum(1) / w.sum(1)


def loo_mae(P, M, method, power, bars=()):
    """Leave-one-out: hide each sensor, estimate it from the rest. -> mean |error| per sensor (S,)."""
    err = np.full(M.shape, np.nan)
    D = dist(P, P, bars)
    for f in range(len(M)):
        for j in np.flatnonzero(~np.isnan(M[f])):
            rest = M[f].copy()
            rest[j] = np.nan
            if (~np.isnan(rest)).sum() >= 2:
                err[f, j] = abs(interp(P, rest, P[j:j + 1], method, power, d=D[j:j + 1])[0] - M[f, j])
    with warnings.catch_warnings():  # a sensor with no data -> nan, not a warning
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(err, 0)


def drying(times, rh, wet, dry, step):
    """One sensor's RH series -> (peak, minutes >= wet, minutes from peak to < wet, to < dry). None = never dropped."""
    ok = ~np.isnan(rh)
    t, r = times[ok], rh[ok]
    if not len(r):
        return np.nan, np.nan, np.nan, np.nan
    p = int(r.argmax())

    def until(thr):
        if r[p] < thr:
            return 0.0
        below = np.flatnonzero(r[p:] < thr)
        return (t[p + below[0]] - t[p]) / 60 if len(below) else None

    return r[p], (r >= wet).sum() * step / 60, until(wet), until(dry)


def write_vti(path, dims, spacing, arrays):
    ext = " ".join(f"0 {n - 1}" for n in dims)
    sp = " ".join(f"{s:g}" for s in spacing)
    with open(path, "w") as f:
        f.write(f'<?xml version="1.0"?>\n<VTKFile type="ImageData" version="0.1">'
                f'<ImageData WholeExtent="{ext}" Origin="0 0 0" Spacing="{sp}">'
                f'<Piece Extent="{ext}"><PointData Scalars="T">\n')
        for k, a in arrays.items():
            f.write(f'<DataArray type="Float32" Name="{k}" format="ascii">\n')
            f.write(" ".join(f"{x:.2f}" for x in a))
            f.write("\n</DataArray>\n")
        f.write("</PointData></Piece></ImageData></VTKFile>\n")


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def r2(x):
    return "" if x is None or np.isnan(x) else round(float(x), 2)


def calibrate(files, cfg, out_path):
    """Co-located run: offset = sensor mean - median of all sensor means (per variable)."""
    ids, _, _ = sensors(cfg)
    rows = load(files, ids, {})
    off = {}
    for k, col in (("CO2", 2), ("T", 3), ("RH", 4)):
        means = {ids[j]: np.mean([r[col] for r in rows if r[0] == j]) for j in {r[0] for r in rows}}
        ref = np.median(list(means.values()))
        for sid, m in means.items():
            off.setdefault(sid, {})[k] = round(float(m - ref), 3)
    Path(out_path).write_text(json.dumps(off, indent=1))
    print("offsets ->", out_path)
    for sid, o in off.items():
        print(" ", sid, o)
    return off


def process(files, cfg, out, offsets=None, event=None):
    ids, labels, P = sensors(cfg)
    S = len(ids)
    times, V = frames(load(files, ids, offsets or {}), S, cfg["step_s"])
    F = len(times)
    out = Path(out)
    for sub in ("points", "field"):
        shutil.rmtree(out / sub, ignore_errors=True)
        (out / sub).mkdir(parents=True)
    iso = [datetime.fromtimestamp(t).isoformat(timespec="seconds") for t in times]

    # readings.csv + points per frame
    head = ["time", "frame", "id", "label", "x", "y", "z", *VARS]
    allrows = []
    for f in range(F):
        rows = [[iso[f], f, ids[j], labels[j], *P[j], *(r2(V[k][f, j]) for k in VARS)]
                for j in range(S) if not np.isnan(V["T"][f, j])]
        allrows += rows
        write_csv(out / "points" / f"points_{f:04d}.csv", head, rows)
    write_csv(out / "readings.csv", head, allrows)

    # gradient.csv (Q2): per board, hi minus lo
    grad_rows, grad_mean = [], {}
    for b, p in cfg["boards"].items():
        if f"{b}/hi" not in ids:  # one sensor per board: no gradient
            grad_mean[b] = np.nan
            continue
        lo, hi = ids.index(f"{b}/lo"), ids.index(f"{b}/hi")
        g = (V["T"][:, hi] - V["T"][:, lo]) / (P[hi, 2] - P[lo, 2])
        grad_mean[b] = np.nanmean(g) if (~np.isnan(g)).any() else np.nan
        grad_rows += [[iso[f], f, b, p["label"], r2(g[f])] for f in range(F) if not np.isnan(g[f])]
    write_csv(out / "gradient.csv", ["time", "frame", "board", "label", "dTdz_C_per_m"], grad_rows)

    # summary.csv (Q1, Q3, Q4, Q5)
    tg = cfg["target"]
    bars = barriers(cfg)
    loo = {(m, k): loo_mae(P, V[k], m, cfg["idw_power"], bars) for m in ("idw", "rbf") for k in ("T", "RH")}
    t_event = datetime.fromisoformat(event).timestamp() if event else None
    mold = cfg.get("mold", {"rh_wet": 80.0, "rh_dry": 70.0})
    step = cfg["step_s"]
    summ = []
    for j in range(S):
        T = V["T"][:, j]
        have = np.flatnonzero(~np.isnan(T))
        if not len(have):
            continue
        last = have[-1]
        resp = ""
        if t_event is not None:  # first frame after event within target ± tol
            hit = [f for f in have if times[f] >= t_event and abs(T[f] - tg["T"]) <= tg["tol_T"]]
            resp = r2((times[hit[0]] - t_event) / 60) if hit else "never"
        peak, wet_min, dry_wet, dry_dry = drying(times, V["RH"][:, j], mold["rh_wet"], mold["rh_dry"], step)
        summ.append([ids[j], labels[j], *P[j], len(have),
                     *(r2(fn(V[k][:, j])) for k in ("T", "RH", "CO2") for fn in (np.nanmean, np.nanmin, np.nanmax)),
                     r2(T[last]), r2(V["RH"][last, j]), r2(V["CO2"][last, j]),
                     r2(T[last] - tg["T"]), r2(V["RH"][last, j] - tg["RH"]),
                     r2(grad_mean[ids[j].split("/")[0]]),
                     *(r2(loo[m, k][j]) for m in ("idw", "rbf") for k in ("T", "RH")), resp,
                     r2(peak), r2(wet_min), *("never" if d is None else r2(d) for d in (dry_wet, dry_dry))])
    write_csv(out / "summary.csv",
              ["id", "label", "x", "y", "z", "frames",
               "T_mean", "T_min", "T_max", "RH_mean", "RH_min", "RH_max", "CO2_mean", "CO2_min", "CO2_max",
               "T_last", "RH_last", "CO2_last", "dT_target", "dRH_target", "dTdz_mean",
               "LOO_T_idw", "LOO_RH_idw", "LOO_T_rbf", "LOO_RH_rbf", "resp_min",
               "RH_peak", "wet_min", "dry_wet_min", "dry_min"], summ)

    # field (slices, volume): grid over the room, x fastest (VTK order)
    room, g = cfg["room"], cfg["grid_m"]
    dims = [int(round(room[a] / g)) + 1 for a in "xyz"]
    axes = [np.linspace(0, room[a], n) for a, n in zip("xyz", dims)]
    Z, Y, X = np.meshgrid(axes[2], axes[1], axes[0], indexing="ij")
    Q = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    dist_all = dist(Q, P, bars)  # path length air travels (over the partition, not through it)
    pvd = []
    wet = np.zeros(len(Q))
    grown = np.zeros(len(Q))
    for f in range(F):
        ok = ~np.isnan(V["T"][f])
        arrays = {k: interp(P, V[k][f], Q, cfg["method"], cfg["idw_power"], d=dist_all) for k in VARS}
        arrays["dist"] = dist_all[:, ok].min(1)  # far from any working sensor = less trustworthy (Q5)
        wet += (arrays["RH"] >= mold["rh_wet"]) * step / 60
        arrays["wet_min"] = wet.copy()  # minutes wet so far: the last frame is the mold-risk map
        arrays["mold_rate"] = growth_per_day(arrays["T"], arrays["RH"])  # very sensitive surface, index/day
        # shortcut: plain sum (k2 = 1, no decline) is exact only while M << 1; a full run uses mold.simulate
        grown += arrays["mold_rate"] * step / 86400
        arrays["mold_M"] = grown.copy()
        name = f"field/field_{f:04d}.vti"
        write_vti(out / name, dims, [ax[1] - ax[0] for ax in axes], arrays)
        pvd.append(f'<DataSet timestep="{times[f] - times[0]:g}" file="{name}"/>')
    (out / "field.pvd").write_text('<?xml version="1.0"?>\n<VTKFile type="Collection" version="0.1"><Collection>\n'
                                   + "\n".join(pvd) + "\n</Collection></VTKFile>\n")

    # console digest
    print(f"{F} frames ({iso[0]} .. {iso[-1]}), {len(summ)} sensors -> {out}/")
    print("LOO mean error  T: idw %.2f rbf %.2f °C   RH: idw %.2f rbf %.2f %%" % tuple(
        np.nanmean(loo[m, k]) for k in ("T", "RH") for m in ("idw", "rbf")))
    DT, DRH = 18, 19  # summary columns dT_target, dRH_target
    best = min((s for s in summ if s[0].endswith("/lo")), key=lambda s: (abs(s[DT]), abs(s[DRH])), default=None)
    if best:
        print(f"closest to target now (seated 1.1 m): {best[0]} {best[1]}  dT={best[DT]} dRH={best[DRH]}")
    print(f"mold: minutes RH >= {mold['rh_wet']:g}%, and from the RH peak until < {mold['rh_wet']:g}% / < {mold['rh_dry']:g}%")
    for s in summ:
        print(f"  {s[0]} {s[1]}: peak {s[-4]}%  wet {s[-3]} min  dry {s[-2]} / {s[-1]} min")
    print(f"  room volume wet >= 30 min: {(wet >= 30).mean() * 100:.0f}%  (field wet_min, last frame)")
    return summ


def main(argv):
    cfg = json.loads((HERE / "config.json").read_text())
    files = [a for a in argv if not a.startswith("--") and a.endswith(".csv")] or sorted(glob.glob(str(HERE / "data/raw_*.csv")))
    if not files:
        sys.exit("no data/raw_*.csv yet (run receive.py first)")
    off_path = HERE / "offsets.json"
    if "--calib" in argv:
        return calibrate(files, cfg, off_path)
    event = argv[argv.index("--event") + 1] if "--event" in argv else None
    offsets = json.loads(off_path.read_text()) if off_path.exists() else {}
    if offsets:
        print("applying", off_path.name)
    process(files, cfg, HERE / "out", offsets, event)


def test():
    import tempfile
    import xml.etree.ElementTree as ET

    assert abs(dewpoint(20.0, 50.0) - 9.26) < 0.02  # reference: Td(20 °C, 50 %) ≈ 9.3 °C
    # drying after a shower: 1-min frames
    tt = np.arange(8) * 60.0
    pk, wm, dw, dd = drying(tt, np.array([90, 95, 85, np.nan, 79, 75, 72, 71.0]), 80, 70, 60)
    assert (pk, wm, dw, dd) == (95, 3, 3, None), (pk, wm, dw, dd)  # peak at 1 min, first < 80 at 4 min, never < 70
    assert drying(tt, np.full(8, 60.0), 80, 70, 60)[1:] == (0, 0.0, 0.0)  # never wet
    # barrier: glass at x=0.9 up to z=1.85, wall to wall in y
    bar = [(0, 0.9, 1.85)]
    A, B = np.array([[0.45, 0.7, 1.1]]), np.array([[1.35, 0.7, 1.1], [1.35, 0.7, 2.7], [0.6, 0.2, 1.1], [1.35, 0.2, 1.1]])
    d = dist(A, B, bar)[0]
    assert abs(d[0] - 2 * np.hypot(0.45, 0.75)) < 1e-9  # through the glass -> up and over the top edge
    assert abs(d[1] - np.hypot(0.9, 1.6)) < 1e-9        # line meets the plane at z 1.9, above the glass -> straight
    assert abs(d[2] - np.hypot(0.15, 0.5)) < 1e-9       # same side -> straight line
    assert abs(d[3] - np.hypot(2 * np.hypot(0.45, 0.75), 0.5)) < 1e-9  # over the edge, sliding 0.5 m along it
    Pb = np.array([[0.45, 0.7, 1.1], [1.6, 0.7, 1.1]])  # shower 30 °C, outside 20 °C
    at = np.array([[1.0, 0.7, 1.1]])  # just outside the glass
    assert interp(Pb, np.array([30.0, 20.0]), at, "idw", 2, bar)[0] < interp(Pb, np.array([30.0, 20.0]), at, "idw", 2)[0] - 3
    cfg = json.loads((HERE / "config.json").read_text())
    cfg["heights"].setdefault("hi", 2.0)  # the bathroom uses one sensor per board; keep testing the 2-height gradient
    ids, _, P = sensors(cfg)
    d = Path(tempfile.mkdtemp())
    t0 = datetime(2026, 11, 10, 15, 0).timestamp()
    raw = d / "raw.csv"
    with open(raw, "w", newline="") as f:  # linear field: T = 20 + 0.5x + 1.0z, sensor FoV-2/hi reads +0.8 °C
        w = csv.writer(f)
        w.writerow(["time", "unix", "board", "slot", "CO2", "T", "RH"])
        for k in range(60):  # 10 min at 10 s
            for sid, (x, y, z) in zip(ids, P):
                b, s = sid.split("/")
                T = 20 + 0.5 * x + 1.0 * z + 0.02 * k + (0.8 if sid == "FoV-2/hi" else 0)
                w.writerow(["", t0 + 10 * k, b, s, 600 + 50 * y, round(T, 3), 50 - x])
    coloc = d / "coloc.csv"  # all sensors side by side at 22 °C, FoV-3/lo reads +0.6 °C
    with open(coloc, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "unix", "board", "slot", "CO2", "T", "RH"])
        for k in range(30):
            for sid in ids:
                w.writerow(["", t0 + 10 * k, *sid.split("/"), 500, 22.6 if sid == "FoV-3/lo" else 22.0, 45])
    off = calibrate([coloc], cfg, d / "off.json")
    assert abs(off["FoV-3/lo"]["T"] - 0.6) < 1e-6 and off["FoV-1/lo"]["T"] == 0
    # gradient + LOO on clean data
    summ = process([raw], cfg, d / "out", {"FoV-2/hi": {"T": 0.8}}, event="2026-11-10T15:00:00")
    s = {r[0]: r for r in summ}
    assert s["FoV-1/lo"][20] == 1.0, s["FoV-1/lo"][20]  # dT/dz = 1 °C/m
    assert s["FoV-1/lo"][18] == r2(20 + 0.5 * P[0][0] + 1.0 * P[0][2] + 0.02 * 56.5 - cfg["target"]["T"])  # dT_target, last frame = mean of k=54..59
    assert s["FoV-1/lo"][23] < 0.01  # RBF (linear kernel) reproduces a linear field
    assert s["FoV-4/lo"][21] > 0  # IDW has real error on it
    vti = sorted((d / "out/field").glob("*.vti"))
    assert len(vti) == 10  # 60 s frames over 10 min
    root = ET.parse(vti[0]).getroot()
    nx, ny, nz = (int(round(cfg["room"][a] / cfg["grid_m"])) + 1 for a in "xyz")
    arr = root.find(".//DataArray[@Name='T']").text.split()
    assert len(arr) == nx * ny * nz
    assert root.find(".//DataArray[@Name='mold_rate']") is not None  # RH 50 - x: below RHcrit -> rate 0
    assert root.find(".//DataArray[@Name='wet_min']") is not None and s["FoV-1/lo"][-3] == 0  # RH 50 - x: never wet
    assert len(list((d / "out/points").glob("*.csv"))) == 10
    print("test ok")


if __name__ == "__main__":
    test() if "--test" in sys.argv else main(sys.argv[1:])
