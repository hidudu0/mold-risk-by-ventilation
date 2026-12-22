"""Clean a Polycam room scan for Study Climate.

Run:  /Applications/Blender.app/Contents/MacOS/Blender -b --python scan_fix.py -- <in.glb> [out.glb]
      (default out: scan/room_clean.glb next to this file)

Steps (all measured from the scan itself, so a re-scan just needs a re-run):
  1. level: rotate so the floor normal is +Z
  2. square: rotate about Z so walls face +-X / +-Y, long side along X
  3. find planes: floor, ceiling, 4 walls = biggest area peaks of facing surfaces
  4. crop: drop everything outside the room box (what LiDAR saw through the glass wall, noise)
  5. clean: delete small loose pieces (< MIN_ISLAND m2) floating around
  6. move: room corner (x_min wall, y_min wall, floor) -> 0,0,0
  7. fill: plain floor / wall / ceiling panels just behind the scan so holes don't show through
Prints the measured room size as JSON (for config.json "room").
"""
import json, math, os, sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

ARGS = sys.argv[sys.argv.index("--") + 1:]
SRC = Path(ARGS[0])
OUT = Path(ARGS[1]) if len(ARGS) > 1 else Path(__file__).resolve().parent / "scan" / "room_clean.glb"
MARGIN = 0.06       # keep wall/floor surfaces that sit a few cm outside the fitted plane
MIN_ISLAND = 0.01   # m2; smaller disconnected pieces are scan specks (0.1 also ate real wall patches)
FILL_GAP = 0.03     # fill panels sit this far outside the room surfaces
FILL = {"floor": "#5d5f62", "wall": "#3d3f42", "ceiling": "#c9c9c6"}  # sRGB, close to the photos
if os.environ.get("FILL"):  # 예: FILL=floor:#d9d4ca,wall:#d6cbb5,ceiling:#eeeeea (현장 영상에서 고른 색)
    FILL.update(kv.split(":") for kv in os.environ["FILL"].split(","))


def meshes():
    return [o for o in bpy.context.scene.objects if o.type == "MESH"]


def faces():
    """Area-weighted face data of all meshes (world space; transforms are baked below)."""
    N, C, A = [], [], []
    for o in meshes():
        p = o.data.polygons
        n, c, a = np.empty(len(p) * 3), np.empty(len(p) * 3), np.empty(len(p))
        p.foreach_get("normal", n); p.foreach_get("center", c); p.foreach_get("area", a)
        N.append(n.reshape(-1, 3)); C.append(c.reshape(-1, 3)); A.append(a)
    return np.concatenate(N), np.concatenate(C), np.concatenate(A)


def apply(M):
    for o in meshes():
        o.data.transform(M)
        o.data.update()


def peak(vals, w, step=0.02):
    """Position of the biggest area peak, refined by the weighted median within +-5 cm."""
    h, e = np.histogram(vals, bins=np.arange(vals.min() - step, vals.max() + 2 * step, step), weights=w)
    c = (e[h.argmax()] + e[h.argmax() + 1]) / 2
    m = np.abs(vals - c) < 0.05
    order = np.argsort(vals[m])
    cw = np.cumsum(w[m][order])
    return float(vals[m][order][np.searchsorted(cw, cw[-1] / 2)])


# ---- load, bake transforms ----
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)
bpy.ops.import_scene.gltf(filepath=str(SRC))
for o in meshes():
    o.data.transform(o.matrix_world)
    o.parent = None
    o.matrix_world = Matrix.Identity(4)
for o in [o for o in bpy.context.scene.objects if o.type != "MESH"]:
    bpy.data.objects.remove(o)

# ---- 1. level ----
N, C, A = faces()
m = N[:, 2] > 0.9
up = Vector((N[m] * A[m, None]).sum(0)).normalized()
tilt = math.degrees(up.angle(Vector((0, 0, 1))))
apply(up.rotation_difference(Vector((0, 0, 1))).to_matrix().to_4x4())

# ---- 2. square ----
N, C, A = faces()
v = np.abs(N[:, 2]) < 0.2
h, e = np.histogram(np.degrees(np.arctan2(N[v, 1], N[v, 0])) % 90, bins=180, range=(0, 90), weights=A[v])
yaw = (e[h.argmax()] + e[h.argmax() + 1]) / 2
apply(Matrix.Rotation(math.radians(-yaw), 4, "Z"))
N, C, A = faces()
if np.ptp(C[:, 1]) > np.ptp(C[:, 0]):  # long side along X
    apply(Matrix.Rotation(math.radians(90), 4, "Z"))
    yaw += 90
    N, C, A = faces()

# ---- 3. planes ----
def plane(axis, sign, side):
    """Biggest surface facing `sign` along `axis`, on the `side` (-1 low / +1 high) of the scan centre."""
    mid = np.median(C[:, axis])
    m = (N[:, axis] * sign > 0.9) & ((C[:, axis] - mid) * side > 0)
    return peak(C[m, axis], A[m])

floor, ceil = plane(2, +1, -1), plane(2, -1, +1)
x0, x1 = plane(0, +1, -1), plane(0, -1, +1)
y0, y1 = plane(1, +1, -1), plane(1, -1, +1)
fl = (N[:, 2] > 0.9) & (np.abs(C[:, 2] - floor) < 0.1)
q = lambda a, p: float(np.percentile(C[fl, a], p))
print("PLANES", [round(v, 2) for v in (x0, x1, y0, y1)], "FLOOR_EXTENT", [round(q(a, p), 2) for a in (0, 1) for p in (0.5, 99.5)])
# 트인 공간(로비): BOUNDS=x (또는 y, xy) 축은 벽 평면 대신 바닥이 찍힌 범위로 자른다
if "x" in os.environ.get("BOUNDS", ""):
    x0, x1 = q(0, 0.5), q(0, 99.5)
if "y" in os.environ.get("BOUNDS", ""):
    y0, y1 = q(1, 0.5), q(1, 99.5)

# ---- 4. crop ----
lo = np.array([x0, y0, floor]) - MARGIN
hi = np.array([x1, y1, ceil]) + MARGIN
removed, islands = 0.0, 0
for o in meshes():
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bad = [f for f in bm.faces if not ((lo <= np.array(f.calc_center_median())) & (np.array(f.calc_center_median()) <= hi)).all()]
    removed += sum(f.calc_area() for f in bad)
    bmesh.ops.delete(bm, geom=bad, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    # small loose pieces: weld split vertices (UV seams) first so real surfaces stay connected
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.003)
    bm.faces.ensure_lookup_table()
    seen, small = set(), []
    for f0 in bm.faces:
        if f0.index in seen:
            continue
        isl, stack = [], [f0]
        seen.add(f0.index)
        while stack:
            f = stack.pop()
            isl.append(f)
            for e in f.edges:
                for g in e.link_faces:
                    if g.index not in seen:
                        seen.add(g.index)
                        stack.append(g)
        if sum(f.calc_area() for f in isl) < MIN_ISLAND:
            small += isl
    islands += len(small)
    removed += sum(f.calc_area() for f in small)
    bmesh.ops.delete(bm, geom=small, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bm.to_mesh(o.data)
    bm.free()

# ---- 6. move corner to origin ----
apply(Matrix.Translation((-x0, -y0, -floor)))

# ---- 7. fill panels (normals face into the room, like the scan) ----
rx, ry, rz = x1 - x0, y1 - y0, ceil - floor
g = FILL_GAP
quads = {  # name: (corners, kind)
    "floor": ([(0, 0, -g), (rx, 0, -g), (rx, ry, -g), (0, ry, -g)], "floor"),
    "ceiling": ([(0, 0, rz + g), (0, ry, rz + g), (rx, ry, rz + g), (rx, 0, rz + g)], "ceiling"),
    "wall_x0": ([(-g, 0, 0), (-g, ry, 0), (-g, ry, rz), (-g, 0, rz)], "wall"),
    "wall_x1": ([(rx + g, 0, 0), (rx + g, 0, rz), (rx + g, ry, rz), (rx + g, ry, 0)], "wall"),
    "wall_y0": ([(0, -g, 0), (0, -g, rz), (rx, -g, rz), (rx, -g, 0)], "wall"),
    "wall_y1": ([(0, ry + g, 0), (rx, ry + g, 0), (rx, ry + g, rz), (0, ry + g, rz)], "wall"),
}
for name, (vs, kind) in quads.items():
    me = bpy.data.meshes.new("Fill_" + name)
    me.from_pydata(vs, [], [(0, 1, 2, 3)])
    mat = bpy.data.materials.get("Fill_" + kind) or bpy.data.materials.new("Fill_" + kind)
    h = FILL[kind]
    c = [((int(h[i:i + 2], 16) / 255 + 0.055) / 1.055) ** 2.4 for i in (1, 3, 5)]
    mat.use_nodes = True
    next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (*c, 1)
    me.materials.append(mat)
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("Fill_" + name, me))

OUT.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(filepath=str(OUT), export_format="GLB", export_image_format="JPEG", export_jpeg_quality=90,
                          export_draco_mesh_compression_enable=True)
room = {"x": round(x1 - x0, 2), "y": round(y1 - y0, 2), "z": round(ceil - floor, 2)}
print("SCAN_FIX", json.dumps({"room": room, "tilt_deg": round(tilt, 2), "yaw_deg": round(yaw, 2),
                               "removed_m2": round(removed, 2), "small_pieces_faces": islands, "out": str(OUT)}))
