"""Live dashboard for receive.py output.

Run:  .venv/bin/python dashboard.py        then open http://localhost:8000
      (keep receive.py running in another terminal; page refreshes every 5 s)
Test: .venv/bin/python dashboard.py --test
Options: --port 8000  --data <folder with raw_*.csv>
Condition comparison: every <data>/run_*/run.json (finished runs) and <data>/run.json (the run being
recorded now) is one condition: {"label": "문 닫고 환풍기", "shower_end": "2026-11-15T14:23:14"}.
"""
import bisect, csv, json, sys
from datetime import datetime
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).parent


class Tail:
    """Reads only newly appended, complete lines of data/raw_*.csv on each update()."""

    def __init__(self, folder):
        self.folder, self.pos, self.rows = Path(folder), {}, []  # row: [unix, board, slot, CO2, T, RH]

    def update(self):
        for p in sorted(self.folder.glob("raw_*.csv")):
            start = self.pos.get(p, 0)
            with open(p, "rb") as f:
                f.seek(start)
                chunk = f.read()
            end = chunk.rfind(b"\n") + 1  # receive.py may be mid-write: skip partial last line
            if not end:
                continue
            self.pos[p] = start + end
            lines = chunk[:end].decode().splitlines()
            for r in csv.reader(lines[1:] if start == 0 else lines):  # drop header
                self.rows.append([float(r[1]), r[2], r[3], float(r[4]), float(r[5]), float(r[6])])
        self.rows.sort(key=lambda r: r[0])  # nearly sorted already; cheap

    def since(self, t):
        self.update()
        return self.rows[bisect.bisect_right([r[0] for r in self.rows], t):]


def corrected(rows, off):
    """Subtract per-sensor offsets (offsets.json, same as process.py) from [unix, board, slot, CO2, T, RH] rows."""
    out = []
    for u, b, s, *v in rows:
        o = off.get(f"{b}/{s}", {})
        out.append([u, b, s, *(x - o.get(k, 0.0) for x, k in zip(v, ("CO2", "T", "RH")))])
    return out


def runs(data):
    """-> {name: (folder, label, shower_end unix)}; "current" = the run in <data> itself."""
    out = {}
    for p in sorted(data.glob("run_*/run.json")) + [data / "run.json"]:
        if p.exists():
            r = json.loads(p.read_text())
            out["current" if p.parent == data else p.parent.name] = (
                p.parent, r["label"], datetime.fromisoformat(r["shower_end"]).timestamp())
    return out


def serve(port, data):
    tail = Tail(data)

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(HERE), **k)

        def send_json(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                self.path = "/dashboard.html"
            off_path = HERE / "offsets.json"  # re-read: a new calibration applies without a restart
            off = json.loads(off_path.read_text()) if off_path.exists() else {}
            if u.path == "/api/rows":
                return self.send_json({"rows": corrected(tail.since(float(q.get("since", ["0"])[0])), off)})
            if u.path == "/api/runs":
                return self.send_json([{"name": n, "label": lab, "shower_end": t} for n, (_, lab, t) in runs(data).items()])
            if u.path == "/api/run":
                found = runs(data).get(q.get("name", [""])[0])  # only names from the listing: no path from the URL
                if not found:
                    return self.send_error(404)
                return self.send_json({"rows": corrected(tail.since(0) if found[0] == data else Tail(found[0]).since(0), off)})
            return super().do_GET()

        def log_message(self, *a):
            pass

    # 127.0.0.1 only: the server can read the whole project folder
    print(f"dashboard -> http://localhost:{port}   (data: {data})")
    HTTPServer(("127.0.0.1", port), H).serve_forever()


def test():
    import tempfile
    d = Path(tempfile.mkdtemp())
    p = d / "raw_1.csv"
    p.write_text("time,unix,board,slot,CO2,T,RH\nx,100,FoV-1,lo,600,23.5,45\nx,110,FoV-1,hi,6")
    t = Tail(d)
    assert [r[0] for r in t.since(0)] == [100.0]  # partial line not read yet
    with open(p, "a") as f:
        f.write("10,24.0,44\nx,120,FoV-2,lo,700,22,50\n")
    assert t.since(100) == [[110.0, "FoV-1", "hi", 610.0, 24.0, 44.0], [120.0, "FoV-2", "lo", 700.0, 22.0, 50.0]]
    (d / "raw_0.csv").write_text("time,unix,board,slot,CO2,T,RH\nx,50,FoV-3,lo,500,21,40\n")
    assert [r[0] for r in t.since(0)] == [50.0, 100.0, 110.0, 120.0]  # new file merged in time order
    (d / "run_a").mkdir()
    (d / "run_a" / "run.json").write_text('{"label": "문 닫음", "shower_end": "2026-11-15T13:46:35"}')
    (d / "run.json").write_text('{"label": "측정 중", "shower_end": "2026-11-15T14:58:42"}')
    r = runs(d)
    assert list(r) == ["run_a", "current"] and r["run_a"][1] == "문 닫음" and r["current"][0] == d
    assert r["run_a"][2] == datetime(2026, 11, 15, 13, 46, 35).timestamp()
    rows = [[1.0, "FoV-4", "lo", 500.0, 25.0, 82.0], [1.0, "FoV-1", "lo", 500.0, 25.0, 82.0]]
    c = corrected(rows, {"FoV-4/lo": {"T": -0.6, "RH": 3.0}})
    assert c[0][3:] == [500.0, 25.6, 79.0] and c[1] == rows[1]  # FoV-4 reads RH 3 % high; FoV-1 has no offset
    print("test ok")


if __name__ == "__main__":
    a = sys.argv
    if "--test" in a:
        test()
    else:
        serve(int(a[a.index("--port") + 1]) if "--port" in a else 8000,
              Path(a[a.index("--data") + 1]) if "--data" in a else HERE / "data")
