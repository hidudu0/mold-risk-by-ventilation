"""Study Climate 시연 대시보드 서버. Python 표준 라이브러리만 쓴다 (python3 3.9+).

실행 (이 폴더에서):
  python3 serve.py                 receive.py가 쓰는 ../../data 의 가장 새 raw_*.csv
  python3 serve.py --data sample   FoV_project/sample (지난 1시간 가짜 기록, 지난 값이라 '끊김'으로 보임)
  python3 serve.py --simulate      센서 없이 리허설: 샤워처럼 습도가 올랐다 내려가는 가짜 실시간 값
  python3 serve.py --test          자체 검사
옵션: --port 8080  --data <폴더>  --scan <.glb 폴더, 기본 ../../scan>
브라우저: http://localhost:8080

API: GET /api/state (최신 값 + 15분 기록 + 방 평균), GET/POST /api/config (config.json), GET /scan/<파일>.glb
"""
import argparse, csv, json, math, os, random, sys, tempfile, threading, time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
FOV = HERE.parent.parent  # 저장소 루트 (data/, scan/)
CONFIG = HERE / "config.json"
HEADER = ["time", "unix", "board", "slot", "CO2", "T", "RH"]  # same as receive.py
STALE_S = 20         # sensor silent longer than this -> 끊김
HISTORY_S = 15 * 60  # sparkline window


def num(s):
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class Newest:
    """Follows the newest raw_*.csv of a folder. Reads only new complete lines (receive.py may be mid-write)."""

    def __init__(self, folder):
        self.folder, self.path, self.pos = Path(folder), None, 0
        self.latest, self.rows = {}, []  # latest: "FoV-1/lo" -> [unix, CO2, T, RH]; rows: (sid, row) of last HISTORY_S
        self.lock = threading.Lock()

    def update(self):
        files = sorted(self.folder.glob("raw_*.csv"), key=lambda p: p.stat().st_mtime)
        if not files:
            return
        if files[-1] != self.path:  # receive.py (re)started -> new file, start over
            self.path, self.pos, self.latest, self.rows = files[-1], 0, {}, []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            chunk = f.read()
        end = chunk.rfind(b"\n") + 1
        if not end:
            return
        lines = chunk[:end].decode(errors="replace").splitlines()
        if self.pos == 0:
            lines = lines[1:]  # header
        self.pos += end
        try:  # 현장 보정: config.json "offsets": {"FoV-1": {"CO2": .., "T": .., "RH": ..}} 를 원값에 더한다
            offs = json.loads(CONFIG.read_text(encoding="utf-8")).get("offsets", {})
        except (OSError, ValueError):
            offs = {}
        for r in csv.reader(lines):
            if len(r) < 7 or num(r[1]) is None:
                continue
            o = offs.get(r[2], {})
            v = [num(r[4]), num(r[5]), num(r[6])]
            v = [x if x is None else x + o.get(k, 0) for x, k in zip(v, ("CO2", "T", "RH"))]
            sid, row = f"{r[2]}/{r[3]}", [num(r[1]), *v]
            self.latest[sid] = row
            self.rows.append((sid, row))
        newest = max(r[0] for r in self.latest.values()) if self.latest else 0
        self.rows = [x for x in self.rows if x[1][0] >= newest - HISTORY_S]

    def state(self):
        with self.lock:  # ThreadingHTTPServer: one reader at a time
            self.update()
            now = time.time()
            hist = {}
            for sid, r in self.rows:
                hist.setdefault(sid, []).append([r[0], r[3]])  # [unix, RH] for sparklines
            return {"now": now, "file": self.path.name if self.path else None, "stale_s": STALE_S,
                    "history_s": HISTORY_S, "history": hist, "room": room(self.latest.values(), now),
                    "sensors": {sid: dict(zip(("t", "CO2", "T", "RH"), r)) for sid, r in self.latest.items()}}


def dewpoint(T, RH):
    """Magnus formula, same constants as FoV_project/process.py. °C"""
    g = math.log(RH / 100) + 17.62 * T / (243.12 + T)
    return 243.12 * g / (17.62 - g)


def abs_humidity(T, RH):
    """g water per m3 air = vapour pressure (Magnus, hPa) * 216.7 / T(K)   (216.7 = 100 Pa/hPa / 461.5 J/kgK * 1000 g/kg)"""
    e = RH / 100 * 6.112 * math.exp(17.62 * T / (243.12 + T))
    return 216.7 * e / (273.15 + T)


def room(rows, now):
    """Room average of fresh sensors (all sensors if none is fresh, e.g. an old file). Td, AH from the mean T, RH."""
    rows = list(rows)
    use = [r for r in rows if now - r[0] <= STALE_S] or rows

    def mean(i):
        v = [r[i] for r in use if r[i] is not None]
        return sum(v) / len(v) if v else None

    co2, T, RH = mean(1), mean(2), mean(3)
    ok = T is not None and RH is not None and RH > 0
    return {"CO2": co2, "T": T, "RH": RH, "Td": dewpoint(T, RH) if ok else None,
            "AH": abs_humidity(T, RH) if ok else None, "n": len(use),
            "live": any(now - r[0] <= STALE_S for r in rows)}


# ---------- --simulate ----------
SIM_CYCLE = 300  # s: one "shower" every 5 minutes


def sim_rows(el, now, cfg):
    """receive.py-style rows at el seconds: a shower next to the first board -> RH spike that decays.
    The second board drops out for 40 s per cycle so the 끊김 display can be rehearsed."""
    c = el % SIM_CYCLE
    spike = 0.0 if c < 10 else 1 - math.exp(-(c - 10) / 20) if c < 70 else 0.95 * math.exp(-(c - 70) / 60)
    boards = list(cfg["boards"].items())
    src = (boards[0][1]["x"], boards[0][1]["y"], 1.5)
    stamp = datetime.fromtimestamp(now).isoformat(timespec="seconds")
    rows = []
    for i, (name, b) in enumerate(boards):
        if i == 1 and 150 <= c < 190:
            continue
        for slot, h in cfg["heights"].items():
            k = math.exp(-math.dist((b["x"], b["y"], h), src) / 1.8)  # 1 at the shower, less far away
            up = slot == "hi"
            RH = min(99.0, 46 - 2 * up + 42 * spike * k + random.gauss(0, 0.25))
            T = 23.4 + 0.8 * up + 1.5 * spike * k + random.gauss(0, 0.05)
            CO2 = 650 + 150 * math.sin(el / 900) ** 2 + random.gauss(0, 8)
            rows.append([stamp, round(now, 3), name, slot, round(CO2), round(T, 2), round(RH, 2)])
    return rows


def simulate(folder):
    """Writes a receive.py-style CSV every 5 s (10 min backfilled), so the live code path is what gets rehearsed."""
    path = folder / time.strftime("raw_sim_%Y%m%d-%H%M%S.csv")
    t0 = time.time()
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        el = -600
        while True:
            cfg = json.loads(CONFIG.read_text(encoding="utf-8"))  # re-read: setup mode may move boards
            w.writerows(sim_rows(el, t0 + el, cfg))
            f.flush()
            el += 5
            time.sleep(max(0.0, t0 + el - time.time()))


# ---------- config ----------
def check_config(c):
    """Raise ValueError/KeyError/TypeError unless the page can use c."""
    if not isinstance(c, dict) or not isinstance(c["boards"], dict):
        raise TypeError("config must be an object with boards")
    if not c["heights"]:
        raise ValueError("heights is empty")
    for v in [*(c["room"][k] for k in "xyz"), *c["heights"].values(),
              *(b[k] for b in c["boards"].values() for k in "xy")]:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"not a number: {v!r}")


def serve(port, data, scan, sim):
    reader = Newest(data)

    class H(SimpleHTTPRequestHandler):
        extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                          ".js": "text/javascript", ".wasm": "application/wasm", ".glb": "model/gltf-binary"}

        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(HERE), **k)

        def end_headers(self):
            self.send_header("Cache-Control", "no-cache")  # edits at the venue show up on reload
            super().end_headers()

        def send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = unquote(urlparse(self.path).path)
            if p == "/api/state":
                return self.send_json(dict(reader.state(), sim=sim))
            if p == "/api/config":
                cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
                return self.send_json(dict(cfg, glbs=sorted(f.name for f in scan.glob("*.glb"))))
            if p.startswith("/scan/"):
                f = scan / Path(p).name  # name only: no ../ out of the scan folder
                if f.suffix != ".glb" or not f.is_file():
                    return self.send_error(404)
                self.send_response(200)
                self.send_header("Content-Type", "model/gltf-binary")
                self.send_header("Content-Length", str(f.stat().st_size))
                self.end_headers()
                with open(f, "rb") as fh:
                    self.copyfile(fh, self.wfile)
                return
            return super().do_GET()

        def do_POST(self):
            if urlparse(self.path).path == "/api/marks":  # fix.html: 스캔에서 고칠 곳 표시 -> marks.json
                body = self.rfile.read(int(self.headers["Content-Length"]))
                try:
                    json.loads(body)
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                (HERE / "marks.json").write_bytes(body)
                return self.send_json({"ok": True})
            if urlparse(self.path).path != "/api/config":
                return self.send_error(404)
            try:
                cfg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                check_config(cfg)
            except (ValueError, KeyError, TypeError) as e:
                return self.send_json({"error": str(e)}, 400)
            tmp = CONFIG.with_suffix(".tmp")
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, CONFIG)  # never a half-written config.json
            self.send_json({"ok": True})

        def log_message(self, *a):
            pass

    # 127.0.0.1 only: the server can read this whole folder
    print(f"dashboard -> http://localhost:{port}   data: {data}   scan: {scan}" + ("   (SIMULATE)" if sim else ""))
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def test():
    global CONFIG
    real, d = CONFIG, Path(tempfile.mkdtemp())
    CONFIG = d / "config.json"  # 실제 config의 offsets 없이 검사
    CONFIG.write_text('{"offsets": {"FoV-9": {"T": 1, "RH": -2}}}')
    p9 = Path(tempfile.mkdtemp())
    (p9 / "raw_9.csv").write_text("time,unix,board,slot,CO2,T,RH\nx,1,FoV-9,lo,400,20,50\nx,2,FoV-9,lo,400,,50\n")
    r9 = Newest(p9); r9.update()
    assert r9.rows[0][1] == [1.0, 400.0, 21.0, 48.0] and r9.latest["FoV-9/lo"] == [2.0, 400.0, None, 48.0]  # offset 더함, 빈 값은 그대로
    p = d / "raw_1.csv"
    p.write_text("time,unix,board,slot,CO2,T,RH\nx,100,FoV-1,lo,600,23.5,45\nx,110,FoV-1,hi,6")
    r = Newest(d)
    r.update()
    assert r.latest == {"FoV-1/lo": [100.0, 600.0, 23.5, 45.0]}  # partial last line not read yet
    with open(p, "a") as f:
        f.write("10,24.0,44\nx,120,FoV-2,lo,700,,null\n")  # finished line + one with missing values
    s = r.state()
    assert s["sensors"]["FoV-1/hi"] == {"t": 110.0, "CO2": 610.0, "T": 24.0, "RH": 44.0}
    assert s["sensors"]["FoV-2/lo"]["RH"] is None and s["room"]["n"] == 3  # all stale (old) -> all used
    assert abs(s["room"]["RH"] - 44.5) < 1e-9 and s["history"]["FoV-1/lo"] == [[100.0, 45.0]]
    time.sleep(0.01)
    (d / "raw_2.csv").write_text("time,unix,board,slot,CO2,T,RH\n")  # receive.py restarted
    assert r.state()["sensors"] == {}
    assert abs(dewpoint(20.0, 50.0) - 9.26) < 0.02           # Td(20 °C, 50 %) ≈ 9.3 °C
    assert abs(abs_humidity(20.0, 50.0) - 8.65) < 0.05       # AH(20 °C, 50 %) ≈ 8.65 g/m3
    CONFIG = real
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    check_config(cfg)
    rows = sim_rows(0, 1e9, cfg)
    n = len(cfg["heights"])
    assert len(rows) == n * len(cfg["boards"]) and len(sim_rows(160, 1e9, cfg)) == len(rows) - n  # dropout
    peak = max(r[6] for r in sim_rows(70, 1e9, cfg))
    assert peak > max(r[6] for r in rows) + 15, peak  # the shower shows up
    for bad in ({"room": {}}, dict(cfg, boards={"FoV-1": {"x": "1", "y": 2}})):
        try:
            check_config(bad)
            raise AssertionError(bad)
        except (ValueError, KeyError, TypeError):
            pass
    print("test ok")


def folder(p):
    """--data sample: a path from here, or else from FoV_project (like the old dashboard)."""
    p = Path(p).expanduser()
    return p if p.is_dir() or p.is_absolute() else FOV / p


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Study Climate 시연 대시보드 서버")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--data", default=str(FOV / "data"), help="raw_*.csv 폴더 (예: sample)")
    ap.add_argument("--scan", default=str(FOV / "scan"), help=".glb 폴더")
    ap.add_argument("--simulate", action="store_true", help="가짜 실시간 데이터")
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()
    if a.test:
        test()
        sys.exit()
    data = Path(tempfile.mkdtemp(prefix="studyclimate_sim_")) if a.simulate else folder(a.data)
    if a.simulate:
        threading.Thread(target=simulate, args=(data,), daemon=True).start()
    elif not data.is_dir():
        print(f"주의: 데이터 폴더가 아직 없음 ({data}). receive.py를 켜면 생긴다.")
    serve(a.port, data, folder(a.scan), a.simulate)
