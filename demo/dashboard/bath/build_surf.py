"""bath/surf.json: 화장실 벽·바닥·천장의 결로 여유 (벽 표면 온도 − 공기 이슬점, °C), 샤워 끝나고 0–29분.
원본 = surface_model/field3d/<run>/surface/s_NNNN.vtp 의 surf_dew_margin (표면 모델, 벽 뒤 22 °C 가정).
격자 점 값을 칸 가운데 값(네 꼭짓점 평균)으로 바꿔 면 6개에 담는다. 면 순서·축은 maps.json과 같음 (바닥, 천장, x=0, x=끝, y=0, y=끝).
Run:  python3 build_surf.py   (기초시각화 폴더 기준 경로)
"""
import json, re, sys
from pathlib import Path
import numpy as np

SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3] / "surface_model" / "field3d"
RUNS = {"closed": "shower", "fan": "fan", "openfan": "open_fan"}
FACES = [(2, 0, 0, 1), (2, 1, 0, 1), (0, 0, 1, 2), (0, 1, 1, 2), (1, 0, 0, 2), (1, 1, 0, 2)]  # (축, 0=처음/1=끝, u축, v축)


def read(p):
    s = p.read_text()
    pts = np.array(re.search(r"<Points><DataArray[^>]*>\s*([^<]*)<", s).group(1).split(), float).reshape(-1, 3)
    m = np.array(re.search(r'Name="surf_dew_margin"[^>]*>\s*([^<]*)<', s).group(1).split(), float)
    return pts, m


out = {"_note": __doc__.strip().split("\n")[0], "faces": [], "runs": {}}
pts, _ = read(SRC / "shower/surface/s_0001.vtp")
room = pts.max(0)
cells = []  # 면마다 (꼭짓점 번호 격자 nu+1 × nv+1, 칸 넓이)
for axis, end, u, v in FACES:
    on = np.where(np.abs(pts[:, axis] - room[axis] * end) < 1e-4)[0]
    us, vs = np.unique(pts[on, u].round(4)), np.unique(pts[on, v].round(4))
    grid = np.full((len(us), len(vs)), -1)
    for i in on: grid[np.searchsorted(us, pts[i, u].round(4)), np.searchsorted(vs, pts[i, v].round(4))] = i
    assert (grid >= 0).all()
    cells.append((grid, (us[1] - us[0]) * (vs[1] - vs[0])))
    out["faces"].append({"nu": len(us) - 1, "nv": len(vs) - 1, "su": float(room[u]), "sv": float(room[v])})

for key, folder in RUNS.items():
    r = {"m": [], "share0": [], "share2": [], "min": []}
    for minute in range(30):  # s_0001 = 샤워 끝난 0분 (s_0000 = 1분 전)
        _, mg = read(SRC / folder / f"surface/s_{minute + 1:04d}.vtp")
        faces, vals, w = [], [], []
        for grid, area in cells:
            c = mg[grid]
            c = (c[:-1, :-1] + c[1:, :-1] + c[:-1, 1:] + c[1:, 1:]) / 4  # 칸 가운데
            faces.append([int(round(x * 100)) for x in c.ravel()])  # 0.01 °C 정수
            vals.append(c.ravel()); w.append(np.full(c.size, area))
        vals, w = np.concatenate(vals), np.concatenate(w)
        r["m"].append(faces)
        r["share0"].append(round(float(w[vals <= 0].sum() / w.sum() * 100), 1))   # 결로 생김 (여유 0 이하)
        r["share2"].append(round(float(w[vals <= 2].sum() / w.sum() * 100), 1))   # 생김 + 직전 (2 °C 이하)
        r["min"].append(round(float(vals.min()), 2))
    out["runs"][key] = r
Path(__file__).with_name("surf.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
for k, r in out["runs"].items(): print(k, "share0", r["share0"][::5], "share2", r["share2"][::5], "min", r["min"][::5])
