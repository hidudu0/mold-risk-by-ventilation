"""Receive SCD41 readings from every FoV-* ESP32 over BLE into one raw CSV.

Run:  .venv/bin/python receive.py          (Ctrl+C to stop)
Test: .venv/bin/python receive.py --test
Output: data/raw_<start time>.csv  columns: time,unix,board,slot,CO2,T,RH
One row per sensor reading; null readings (sensor missing) are not written.
"""
import asyncio, csv, json, sys, time
from datetime import datetime
from pathlib import Path

PREFIX = "FoV-"
TX_UUID = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
DATA = Path(__file__).parent / "data"
SLOTS = ("lo", "hi")
HEADER = ["time", "unix", "board", "slot", "CO2", "T", "RH"]


class Sink:
    """Reassembles one board's BLE chunks into JSON lines; emits one row per sensor slot."""

    def __init__(self, name, emit):
        self.name, self.emit, self.buf = name, emit, b""

    def feed(self, chunk: bytes):
        self.buf += chunk
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            try:
                msg = json.loads(line)
            except ValueError:
                print(self.name, "bad line:", line)  # dropped packet; skip
                continue
            now = time.time()
            stamp = datetime.fromtimestamp(now).isoformat(timespec="seconds")
            for slot in SLOTS:
                vals = [msg.get(f"{k}_{slot}") for k in ("CO2", "T", "RH")]
                if None not in vals:
                    self.emit([stamp, round(now, 3), self.name, slot, *vals])
            print(self.name, {k: v for k, v in msg.items() if k != "t"})


async def run(dev, name, sink, active):
    from bleak import BleakClient

    gone = asyncio.Event()
    try:
        async with BleakClient(dev, disconnected_callback=lambda _: gone.set()) as c:
            print(name, "connected")
            await c.start_notify(TX_UUID, lambda _, d: sink.feed(bytes(d)))
            await gone.wait()
        print(name, "disconnected, retrying")
    except Exception as e:
        print(name, "error:", e)
    finally:
        active.pop(dev.address, None)


async def main():
    from bleak import BleakScanner

    DATA.mkdir(exist_ok=True)
    path = DATA / time.strftime("raw_%Y%m%d-%H%M%S.csv")
    f = open(path, "w", newline="")
    w = csv.writer(f)
    w.writerow(HEADER)

    def emit(row):
        w.writerow(row)
        f.flush()  # survive Ctrl+C / crash

    print("saving ->", path)
    sinks, active = {}, {}  # active: address -> task (keeps task referenced)
    print(f"scanning for {PREFIX}* boards ...")
    while True:
        found = await BleakScanner.discover(timeout=5, return_adv=True)
        for d, adv in found.values():
            name = adv.local_name or d.name or ""  # macOS caches old d.name; advert is fresh
            if name.startswith(PREFIX) and d.address not in active:
                sink = sinks.setdefault(name, Sink(name, emit))
                active[d.address] = asyncio.create_task(run(d, name, sink, active))


def test():
    rows = []
    s = Sink("FoV-1", rows.append)
    msg = (b'{"t":1,"CO2_lo":612,"T_lo":23.41,"RH_lo":45.2,"CO2_hi":null,"T_hi":null,"RH_hi":null}\n'
           b'{"t":2,"CO2_lo":615,"T_lo":23.5,"RH_lo":45.0,"CO2_hi":700,"T_hi":24.1,"RH_hi":40.0}\n')
    for i in range(0, len(msg), 20):  # arrives in BLE-sized pieces
        s.feed(msg[i:i + 20])
    s.feed(b'{"t":3,"CO')  # partial line stays buffered
    assert [r[2:] for r in rows] == [
        ["FoV-1", "lo", 612, 23.41, 45.2],
        ["FoV-1", "lo", 615, 23.5, 45.0],
        ["FoV-1", "hi", 700, 24.1, 40.0],
    ], rows
    assert s.buf == b'{"t":3,"CO'
    print("test ok")


if __name__ == "__main__":
    test() if "--test" in sys.argv else asyncio.run(main())
