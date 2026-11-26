"""Mold growth on a surface from temperature and RH: the updated VTT model.

Source: Ojanen, Viitanen, Peuhkuri, Lähdesmäki, Vinha, Salminen (2010), "Mold Growth Modeling of Building
Structures Using Sensitivity Classes of Materials", Buildings XI (ASHRAE). Equations 1-5, 8-10 and Table 4.
Mold index M: 0 none, 1 microscope only, 3 first visible spots (<10 %), 4 visible 10-50 %, 6 full coverage.

Run:  .venv/bin/python mold.py            -> docs/report_2026-11-15/mold_data.json (used by the report page)
Test: .venv/bin/python mold.py --test
"""
import json, sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent

# Table 4: k1 (M<1, M>=1), Mmax coefficients A, B, C, RHmin %
CLASSES = {
    "vs": dict(name="매우 민감 (나무)", k1=(1.0, 2.0), A=1.0, B=7.0, C=2.0, rhmin=80.0),
    "s": dict(name="민감 (종이·합판)", k1=(0.578, 0.386), A=0.3, B=6.0, C=1.0, rhmin=80.0),
    "mr": dict(name="중간 (콘크리트·줄눈)", k1=(0.072, 0.097), A=0.0, B=5.0, C=1.5, rhmin=85.0),
}
# Table 6 relative decline: 0.25 = "relatively low decline" (stone-like surfaces); shortcut: one value for all
# classes, the paper only gives first-approximation classes -> change per material once a surface is known.
C_MAT = 0.25


def rh_crit(T, rhmin=80.0):
    """Eq. 1: lowest RH (%) where mold can grow at T (°C)."""
    T = np.asarray(T, float)
    return np.where(T <= 20, -0.00267 * T**3 + 0.160 * T**2 - 3.13 * T + 100.0, rhmin)


def growth_per_day(T, RH, M=0.0, cls="vs"):
    """Eq. 2-5/8: dM/dt in 1/day while RH >= RHcrit (0 otherwise). W = SQ = 0 (non-wood surface)."""
    c = CLASSES[cls]
    T, RH = np.asarray(T, float), np.minimum(np.asarray(RH, float), 100.0)
    crit = rh_crit(T, c["rhmin"])
    ok = (RH >= crit) & (T > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        base = 1 / (7 * np.exp(-0.68 * np.log(T) - 13.9 * np.log(RH) + 66.02))
        x = (crit - RH) / (crit - 100)
        mmax = c["A"] + c["B"] * x - c["C"] * x**2
        k2 = np.maximum(1 - np.exp(2.3 * (M - mmax)), 0)
    k1 = np.where(np.asarray(M) < 1, *c["k1"])
    return np.where(ok, base * k1 * k2, 0.0)


def days_to_visible(T, RH, cls="vs"):
    """Days of constant (T, RH) until M = 1 (microscope) and M = 3 (eye). inf if never."""
    out = []
    for target in (1.0, 3.0):
        M, d = 0.0, 0.0
        while M < target and d < 3650:
            r = float(growth_per_day(T, RH, M, cls))
            if r <= 0:
                d = np.inf
                break
            M += r * 0.25
            d += 0.25
        out.append(d)
    return out


def simulate(T, RH, dt_min, cls="vs"):
    """Mold index series for surface conditions sampled every dt_min minutes (eq. 2 growth, eq. 9-10 decline)."""
    M, dry_h = 0.0, 0.0
    out = np.empty(len(T))
    dt_d = dt_min / 1440
    crit = rh_crit(T, CLASSES[cls]["rhmin"])
    for i, (t, rh) in enumerate(zip(T, RH)):
        if rh >= crit[i] and t > 0:
            M += float(growth_per_day(t, rh, M, cls)) * dt_d
            dry_h = 0.0
        else:
            rate = -0.00133 if dry_h <= 6 else (0.0 if dry_h <= 24 else -0.000667)  # eq. 9, per hour
            M = max(0.0, M + C_MAT * rate * dt_min / 60)
            dry_h += dt_min / 60
        out[i] = M
    return out


def breakeven_hours(T, RH, cls="vs"):
    """Hours per day at constant (T, RH) after which one day nets positive growth (the rest of the day dry)."""
    g = float(growth_per_day(T, RH, 0.0, cls)) / 24  # per hour
    for h in np.arange(0, 24.01, 0.01):
        if g * h > C_MAT * 0.00133 * min(24 - h, 6):
            return float(h)
    return np.inf


def es(T):
    """Saturation vapour pressure (hPa), Magnus (Sonntag 1990), same constants as process.dewpoint."""
    return 6.112 * np.exp(17.62 * T / (243.12 + T))


def surface_rh(T_air, RH_air, dT):
    """RH right at a surface dT °C colder than the air (same vapour pressure). Capped at 100 (condensation)."""
    return np.minimum(100.0, RH_air * es(T_air) / es(T_air - dT))


def extend_day(minutes, T, RH, base_T, base_RH, fit_from=10):
    """Measured 0-29 min after the shower -> one 24 h day at 1-min steps.
    After the log ends RH decays exponentially toward base_RH with the time constant fitted on minutes >= fit_from;
    T relaxes to base_T with the same time constant. shortcut: one exponential; a long tail after 30 min is
    extrapolated, so drying times past ~60 min are estimates, not measurements."""
    m, T, RH = np.asarray(minutes, float), np.asarray(T, float), np.asarray(RH, float)
    sel = (m >= fit_from) & (RH > base_RH + 0.5)
    slope = np.polyfit(m[sel], np.log(RH[sel] - base_RH), 1)[0] if sel.sum() >= 3 else -1.0
    tau = -1 / slope if slope < 0 else 24 * 60.0  # not drying at all -> one day
    t = np.arange(24 * 60, dtype=float)
    end = m[-1]
    rh = np.interp(t, m, RH)
    tt = np.interp(t, m, T)
    after = t > end
    k = np.exp(-(t[after] - end) / tau)
    rh[after] = base_RH + (RH[-1] - base_RH) * k
    tt[after] = base_T + (T[-1] - base_T) * k
    return t, tt, rh, tau


def build(report_json, out_json, base_T=24.5, base_RH=62.0, weeks=8, dTs=(0, 2), cls_list=("vs", "s", "mr")):
    """Per condition x location: drying time to RHcrit (measured or extrapolated), wet hours/day,
    and the mold index after `weeks` of one shower a day, for air and for a surface dT colder."""
    d = json.loads(Path(report_json).read_text())
    res = {"base_T": base_T, "base_RH": base_RH, "weeks": weeks, "dTs": list(dTs), "c_mat": C_MAT,
           "classes": {k: CLASSES[k]["name"] for k in cls_list}, "locations": [l["label"] for l in d["locations"]],
           "runs": []}
    for r in d["runs"]:
        run = {"key": r["key"], "label": r["label"], "loc": []}
        for li in range(len(d["locations"])):
            t, T, RH, tau = extend_day(r["minutes"], r["t"][li], r["rh"][li], base_T, base_RH)
            item = {"tau_min": round(tau, 1), "by_dT": {}}
            for dT in dTs:
                rh_s = surface_rh(T, RH, dT)
                wet = rh_s >= rh_crit(T - dT)
                below = np.flatnonzero(~wet)
                item["by_dT"][str(dT)] = {
                    "wet_h_per_day": round(wet.sum() / 60, 2),
                    "dry_min": int(below[0]) if len(below) else None,  # first minute under RHcrit
                    "rh_curve": [round(float(x), 1) for x in rh_s[:181:3]],  # 0-180 min every 3 min
                    "M": {},
                }
                Ts = np.tile(T - dT, weeks * 7)
                RHs = np.tile(rh_s, weeks * 7)
                for cls in cls_list:
                    M = simulate(Ts, RHs, 1.0, cls)
                    item["by_dT"][str(dT)]["M"][cls] = [round(float(x), 3) for x in M[1439::1440]]  # end of each day
            run["loc"].append(item)
        res["runs"].append(run)
    # T-RH map: days of constant conditions until M = 1 (very sensitive surface)
    Tg, RHg = np.arange(15, 31, 1.0), np.arange(70, 100.1, 1.0)
    res["map"] = {"T": Tg.tolist(), "RH": RHg.tolist(),
                  "days_M1": [[(lambda v: None if np.isinf(v) else round(v, 1))(days_to_visible(a, b)[0]) for b in RHg] for a in Tg],
                  "rh_crit": [round(float(x), 1) for x in rh_crit(Tg)]}
    # wet hours per day needed before daily growth beats the overnight decline (M < 1, eq. 2 vs eq. 9-10)
    res["breakeven"] = [{"RH": rh, "h": round(breakeven_hours(25.0, rh), 2)} for rh in (85, 90, 95, 100)]
    # measured trajectories (air) for the map overlay
    res["traj"] = [{"key": r["key"], "T": r["t"], "RH": r["rh"]} for r in d["runs"]]
    Path(out_json).write_text(json.dumps(res, ensure_ascii=False))
    return res


def test():
    assert abs(float(rh_crit(20.0)) - (-0.00267 * 8000 + 64 - 62.6 + 100)) < 1e-9 and float(rh_crit(25)) == 80
    # pine sapwood at 22 °C / 97 %: M = 1 in roughly 1-2 weeks (Ojanen 2010 fig. 4 order of magnitude)
    d1, d3 = days_to_visible(22, 97, "vs")
    assert 5 < d1 < 20 and d3 > d1, (d1, d3)
    assert days_to_visible(25, 79)[0] == np.inf  # below RHcrit: never
    assert days_to_visible(22, 97, "mr")[0] > 5 * d1  # resistant class much slower
    # constant wet -> grows, constant dry -> stays 0, wet then dry -> declines
    wet = simulate(np.full(14 * 24, 22.0), np.full(14 * 24, 97.0), 60.0)
    assert wet[-1] > 1
    assert simulate(np.full(100, 22.0), np.full(100, 60.0), 60.0).max() == 0
    mix = simulate(np.r_[np.full(14 * 24, 22.0), np.full(30 * 24, 22.0)], np.r_[np.full(14 * 24, 97.0), np.full(30 * 24, 60.0)], 60.0)
    assert mix[-1] < mix[14 * 24 - 1]
    assert abs(float(surface_rh(25, 80, 0)) - 80) < 1e-9 and surface_rh(25, 80, 2) > 88 and surface_rh(25, 95, 3) == 100
    t, T, RH, tau = extend_day(np.arange(30), np.full(30, 25.0), 62 + 30 * np.exp(-np.arange(30) / 20), 24.5, 62)
    assert abs(tau - 20) < 0.5 and RH[-1] < 62.1
    assert 0 < breakeven_hours(25, 95) < breakeven_hours(25, 85) < 24
    print("test ok")


if __name__ == "__main__":
    if "--test" in sys.argv:
        test()
    else:
        rep = HERE / "data/report_2026-11-15/report_data.json"
        out = HERE / "docs/report_2026-11-15/mold_data.json"
        r = build(rep, out)
        print("->", out)
        for run in r["runs"]:
            for name, it in zip(r["locations"], run["loc"]):
                s = "  ".join(f"dT{dT}: wet {v['wet_h_per_day']}h/day dry@{v['dry_min']}min M8w vs {v['M']['vs'][-1]} s {v['M']['s'][-1]} mr {v['M']['mr'][-1]}"
                              for dT, v in it["by_dT"].items())
                print(f"{run['label']:10s} {name:8s} tau {it['tau_min']:7.1f}  {s}")
