"""Study Climate live fog in Blender (T / RH / CO2 from receive.py, updated every 5 s, smooth in between).

Run:   /Applications/Blender.app/Contents/MacOS/Blender --python blender_live.py
       (keep receive.py running; controls: 3D view sidebar (N) > Study Climate)
Check: Blender -b --python blender_live.py -- --data <folder> --check out.png
       (render one frame mid-transition, verify the VDB, quit)
Other: -- --data <folder with raw_*.csv>   (default: data/)

Fog colour = IDW of the latest reading per sensor (same interp() as process.py).
Fog density = thick near working sensors, thin far away (less trustworthy there).
Colour range = current sensor min..max, widened to MIN_SPAN (auto; tune after real data).
Smoothness: the VDB holds the previous field "a" and the new field "b"; the shader mixes them
with factor SC_f, which the timer moves 0 -> 1 over UPDATE_S. Files are rewritten only on updates.
"""
import json, sys, time
from pathlib import Path

import blf
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
import openvdb as vdb


def _here():
    p = Path(__file__).resolve().parent
    if (p / "config.json").exists():
        return p
    return Path(bpy.path.abspath(bpy.context.space_data.text.filepath)).parent  # run from Text editor


HERE = _here()
sys.path.insert(0, str(HERE))
from dashboard import Tail  # noqa: E402  (stdlib only)
from process import barriers, dist, interp, sensors  # noqa: E402  (numpy only)

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def arg(name, default=None):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


DATA = Path(arg("--data", HERE / "data"))
CACHE = HERE / "out" / ("live_check" if "--check" in ARGS else "live")  # check never touches a running instance
UPDATE_S = 5.0      # = board send period
TICK_S = 1 / 20     # animation step
FOG_M = 0.1         # voxel size (m)
STALE_S = 30        # sensor older than this (vs newest reading) is left out
MIN_SPAN = {"T": 0.5, "RH": 2.0, "CO2": 50.0}  # auto mode: smallest span; revisit after real data
FIXED = {"T": (20.0, 30.0), "RH": (30.0, 70.0), "CO2": (400.0, 2000.0)}  # fixed mode: shows change over time
COL = {"CO2": 3, "T": 4, "RH": 5}               # column in Tail rows
VARS = {"T": ("온도", "°C", 1), "RH": ("습도", "%RH", 1), "CO2": ("CO₂", "ppm", 0)}
MAPS = {  # sRGB stops, low -> high
    "T": ["#3b4cc0", "#8a8a8a", "#b40426"],    # cool-to-warm ends, dimmer grey middle (emissive fog on black)
    # sequential on a dark background: low recedes into the dark, high glows bright
    "RH": ["#0b2a55", "#2a78d6", "#8fc2ff"],   # blue
    "CO2": ["#3a1505", "#c04a1a", "#ff9a5c"],  # orange
}

cfg = json.loads((HERE / "config.json").read_text())
IDS, LABELS, P = sensors(cfg)
DIMS = [int(round(cfg["room"][a] / FOG_M)) + 1 for a in "xyz"]
_X, _Y, _Z = np.meshgrid(*[np.arange(n) * FOG_M for n in DIMS], indexing="ij")  # [x][y][z] = VDB order
Q = np.stack([_X.ravel(), _Y.ravel(), _Z.ravel()], 1)
DIST = dist(Q, P, barriers(cfg))  # voxel -> sensor (m), over the partition rather than through it


def lin(h):
    c = np.array([int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def cmap(var, t):
    """Same stops as the shader ColorRamp (linear RGB, linear interpolation)."""
    stops = np.array([lin(h) for h in MAPS[var]])
    xs = np.linspace(0, 1, len(stops))
    t = float(np.clip(t, 0, 1))
    return [*(np.interp(t, xs, stops[:, k]) for k in range(3)), 1.0]


def widen(lo, hi, span):
    if hi - lo >= span:
        return lo, hi
    mid = (lo + hi) / 2
    return mid - span / 2, mid + span / 2


class S:  # live state
    tail = Tail(DATA)
    latest = {}          # sensor id -> row [unix, board, slot, CO2, T, RH]
    var = "T"
    fixed = True         # colour range: FIXED (True) or current sensor min..max (False)
    a = b = None         # fields (N,) previous / target
    lo = [0.0, 1.0]      # [prev, target]
    hi = [0.0, 1.0]
    sens = [np.full(len(IDS), np.nan)] * 2  # sensor values prev / target
    dens = None
    t_change = 0.0
    last_poll = -1e9
    newest = 0.0
    running = True
    n_file = 0


# ---------- scene ----------
def node(nt, kind, loc, **props):
    n = nt.nodes.new(kind)
    n.location = loc
    for k, v in props.items():
        setattr(n, k, v)
    return n


def fog_material():
    m = bpy.data.materials.get("SC_Fog") or bpy.data.materials.new("SC_Fog")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    L = nt.links.new
    att = {k: node(nt, "ShaderNodeAttribute", (-900, 200 - 150 * i), attribute_name=k, name="att_" + k)
           for i, k in enumerate(("a", "b", "density"))}
    vals = {k: node(nt, "ShaderNodeValue", (-900, -350 - 90 * i), name=k, label=k)
            for i, k in enumerate(("SC_f", "SC_lo", "SC_hi", "SC_dens"))}
    vals["SC_f"].outputs[0].default_value = 1.0
    vals["SC_dens"].outputs[0].default_value = 0.7
    sub = node(nt, "ShaderNodeMath", (-650, 200), operation="SUBTRACT")   # b - a
    mul = node(nt, "ShaderNodeMath", (-480, 200), operation="MULTIPLY")   # * f
    add = node(nt, "ShaderNodeMath", (-310, 200), operation="ADD")        # + a
    L(att["b"].outputs["Fac"], sub.inputs[0]); L(att["a"].outputs["Fac"], sub.inputs[1])
    L(sub.outputs[0], mul.inputs[0]); L(vals["SC_f"].outputs[0], mul.inputs[1])
    L(mul.outputs[0], add.inputs[0]); L(att["a"].outputs["Fac"], add.inputs[1])
    mr = node(nt, "ShaderNodeMapRange", (-140, 200), name="SC_map", clamp=True)
    L(add.outputs[0], mr.inputs["Value"])
    L(vals["SC_lo"].outputs[0], mr.inputs["From Min"]); L(vals["SC_hi"].outputs[0], mr.inputs["From Max"])
    ramp = node(nt, "ShaderNodeValToRGB", (60, 200), name="SC_ramp")
    L(mr.outputs["Result"], ramp.inputs["Fac"])
    dmul = node(nt, "ShaderNodeMath", (60, -150), operation="MULTIPLY")
    L(att["density"].outputs["Fac"], dmul.inputs[0]); L(vals["SC_dens"].outputs[0], dmul.inputs[1])
    pv = node(nt, "ShaderNodeVolumePrincipled", (380, 100))
    L(ramp.outputs["Color"], pv.inputs["Color"]); L(ramp.outputs["Color"], pv.inputs["Emission Color"])
    # emission ignores density, so scale it by density: no glow where there is no fog (outside the room)
    emis = node(nt, "ShaderNodeMath", (200, -150), operation="MULTIPLY")
    emis.inputs[1].default_value = 1.5
    L(dmul.outputs[0], emis.inputs[0]); L(emis.outputs[0], pv.inputs["Emission Strength"])
    L(dmul.outputs[0], pv.inputs["Density"])
    if "Density Attribute" in pv.inputs:  # density already comes from our grid; don't multiply twice
        pv.inputs["Density Attribute"].default_value = ""
    out = node(nt, "ShaderNodeOutputMaterial", (640, 100))
    L(pv.outputs["Volume"], out.inputs["Volume"])
    return m


def sphere_material():
    m = bpy.data.materials.get("SC_Sensor") or bpy.data.materials.new("SC_Sensor")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    info = node(nt, "ShaderNodeObjectInfo", (-300, 0))
    em = node(nt, "ShaderNodeEmission", (-80, 0))
    em.inputs["Strength"].default_value = 1.0
    out = node(nt, "ShaderNodeOutputMaterial", (150, 0))
    nt.links.new(info.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    return m


def set_ramp(var):
    r = bpy.data.materials["SC_Fog"].node_tree.nodes["SC_ramp"].color_ramp
    r.interpolation = "LINEAR"
    stops = MAPS[var]
    while len(r.elements) > len(stops):
        r.elements.remove(r.elements[-1])
    while len(r.elements) < len(stops):
        r.elements.new(0.5)
    for e, x, h in zip(r.elements, np.linspace(0, 1, len(stops)), stops):
        e.position = x
        e.color = (*lin(h), 1.0)


SCAN_BRIGHT = 0.55  # scan textures already contain the room's light: show them unlit, a bit dimmed so fog stands out


def import_scan(path, col):
    """Import the cleaned scan; unlit textures; backface culling = dollhouse view (near walls/ceiling vanish)."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    for o in set(bpy.data.objects) - before:
        for c in o.users_collection:
            c.objects.unlink(o)
        col.objects.link(o)
        o.select_set(False)
        if o.type != "MESH":
            continue
        for mat in o.data.materials:
            if mat is None or mat.get("sc_unlit"):
                continue
            mat.use_backface_culling = True  # every material (Polycam's are unlit, without a Principled BSDF)
            nt = mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
            if not (bsdf and out):
                continue
            em = nt.nodes.new("ShaderNodeEmission")
            em.inputs["Strength"].default_value = SCAN_BRIGHT
            base = bsdf.inputs["Base Color"]
            if base.links:
                nt.links.new(base.links[0].from_socket, em.inputs["Color"])
            else:
                em.inputs["Color"].default_value = base.default_value
            nt.links.new(em.outputs[0], out.inputs["Surface"])
            mat.use_backface_culling = True
            mat["sc_unlit"] = True


ROOM_COLORS = {  # sRGB, unlit; walls in two shades so corners read
    "floor": "#6b6d70", "wall_x": "#505256", "wall_y": "#45474b", "ceiling": "#d0d0cc",
    "table_top": "#ecebe7", "table_side": "#9c7a55", "table_leg": "#808080",
}


def unlit(name, hexcol, strength=0.8):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    em = node(nt, "ShaderNodeEmission", (0, 0))
    em.inputs["Color"].default_value = (*lin(hexcol), 1)
    em.inputs["Strength"].default_value = strength
    out = node(nt, "ShaderNodeOutputMaterial", (200, 0))
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    m.use_backface_culling = True  # dollhouse: walls/ceiling facing away from the camera vanish
    return m


FIXTURE_LOOK = {"glass": ("#cfe3ea", 0.25), "mirror": ("#b7c1c7", 1.0)}  # sRGB, opacity


def fixture_material(kind):
    """Unlit, so it reads the same as the scan; glass is mostly see-through so the fog behind it shows."""
    hexcol, alpha = FIXTURE_LOOK[kind]
    m = unlit("SC_" + kind, hexcol)
    if alpha < 1:
        nt = m.node_tree
        em = next(n for n in nt.nodes if n.type == "EMISSION")
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        tr = node(nt, "ShaderNodeBsdfTransparent", (0, -150))
        mix = node(nt, "ShaderNodeMixShader", (100, 0))
        mix.inputs[0].default_value = alpha
        nt.links.new(tr.outputs[0], mix.inputs[1])
        nt.links.new(em.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs["Surface"])
        try:
            m.surface_render_method = "BLENDED"
        except AttributeError:  # older Blender
            m.blend_method = "BLEND"
    return m


def box(add, name, lo, hi, top_mat, side_mat):
    """Axis-aligned box, outward normals; top face gets top_mat."""
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(4, 5, 6, 7), (0, 3, 2, 1), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    me.materials.append(top_mat)
    me.materials.append(side_mat)
    for i, p in enumerate(me.polygons):
        p.material_index = 0 if i == 0 else 1
    return add(bpy.data.objects.new(name, me))


def simple_room(add, rx, ry, rz):
    """Plain planes for floor / 4 walls / ceiling (normals face into the room) + the table from config."""
    quads = {
        "floor": [(0, 0, 0), (rx, 0, 0), (rx, ry, 0), (0, ry, 0)],
        "ceiling": [(0, 0, rz), (0, ry, rz), (rx, ry, rz), (rx, 0, rz)],
        "wall_x0": [(0, 0, 0), (0, ry, 0), (0, ry, rz), (0, 0, rz)],
        "wall_x1": [(rx, 0, 0), (rx, 0, rz), (rx, ry, rz), (rx, ry, 0)],
        "wall_y0": [(0, 0, 0), (0, 0, rz), (rx, 0, rz), (rx, 0, 0)],
        "wall_y1": [(0, ry, 0), (rx, ry, 0), (rx, ry, rz), (0, ry, rz)],
    }
    for name, vs in quads.items():
        me = bpy.data.meshes.new("SC_" + name)
        me.from_pydata(vs, [], [(0, 1, 2, 3)])
        key = name[:6] if name.startswith("wall") else name
        me.materials.append(unlit("SC_" + key, ROOM_COLORS[key]))
        add(bpy.data.objects.new("SC_" + name, me))
    t = cfg.get("table")
    if not t:
        return
    top, side, leg = (unlit("SC_" + k, ROOM_COLORS[k]) for k in ("table_top", "table_side", "table_leg"))
    th, lw, inset = 0.04, 0.06, 0.12  # slab thickness, leg width, leg inset (m)
    box(add, "SC_table", (t["x0"], t["y0"], t["top"] - th), (t["x1"], t["y1"], t["top"]), top, side)
    for i, (x, y) in enumerate([(t["x0"] + inset, t["y0"] + inset), (t["x1"] - inset - lw, t["y0"] + inset),
                                (t["x1"] - inset - lw, t["y1"] - inset - lw), (t["x0"] + inset, t["y1"] - inset - lw)]):
        box(add, f"SC_table_leg{i}", (x, y, 0), (x + lw, y + lw, t["top"] - th), leg, leg)


def build_scene():
    sc = bpy.context.scene
    col = bpy.data.collections.get("StudyClimate")
    if col:  # rebuild cleanly on re-run
        for o in list(col.objects):
            bpy.data.objects.remove(o, do_unlink=True)
    else:
        col = bpy.data.collections.new("StudyClimate")
        sc.collection.children.link(col)
    if not bpy.data.filepath:  # unsaved startup scene only: drop default cube/light/camera (light washes fog white)
        for name in ("Cube", "Light", "Camera"):
            if name in bpy.data.objects:
                bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)
    rx, ry, rz = (cfg["room"][a] for a in "xyz")

    def add(obj):
        col.objects.link(obj)
        return obj

    # room placeholder (replace with Polycam glTF later): wire box
    me = bpy.data.meshes.new("SC_Room")
    v = [(x, y, z) for x in (0, rx) for y in (0, ry) for z in (0, rz)]
    e = [(0, 1), (0, 2), (0, 4), (1, 3), (1, 5), (2, 3), (2, 6), (3, 7), (4, 5), (4, 6), (5, 7), (6, 7)]
    me.from_pydata(v, e, [])
    room = add(bpy.data.objects.new("SC_Room", me))
    room.display_type = "WIRE"
    room.show_in_front = True
    scan = HERE / cfg["scan"] if cfg.get("scan") else None
    if scan and scan.exists():
        import_scan(scan, col)  # cleaned by scan_fix.py: corner at 0,0,0, Z up, metres
    else:
        simple_room(add, rx, ry, rz)
    for name, f in cfg.get("fixtures", {}).items():  # glass / mirrors LiDAR cannot see
        m = fixture_material(f["kind"])
        box(add, "SC_" + name, f["lo"], f["hi"], m, m)
    # fog volume
    vol = bpy.data.volumes.get("SC_Fog") or bpy.data.volumes.new("SC_Fog")
    fog = add(bpy.data.objects.new("SC_Fog", vol))
    if not vol.materials:
        vol.materials.append(fog_material())
    # sensor spheres
    smat = sphere_material()
    for sid, (x, y, z) in zip(IDS, P):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.08, location=(x, y, z), segments=24, ring_count=12)
        s = bpy.context.active_object
        s.name = "SC_" + sid.replace("/", "_")
        for c in s.users_collection:
            c.objects.unlink(s)
        col.objects.link(s)
        s.data.materials.append(smat)
        s.color = (0.3, 0.3, 0.3, 1)
    # camera looking at the room centre
    cam = add(bpy.data.objects.new("SC_Camera", bpy.data.cameras.new("SC_Camera")))
    cam.location = (rx + 2.6, -3.2, rz + 2.2)
    target = add(bpy.data.objects.new("SC_Target", None))
    target.location = (rx / 2, ry / 2, rz / 2 - 0.3)
    tr = cam.constraints.new("TRACK_TO")
    tr.target = target
    cam.data.lens = 28
    sc.camera = cam
    # world + EEVEE volume quality
    w = sc.world or bpy.data.worlds.new("World")
    sc.world = w
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.012, 0.012, 0.012, 1)
    bg.inputs["Strength"].default_value = 1.0
    try:
        sc.render.engine = "BLENDER_EEVEE"
    except TypeError:
        pass
    for k, v in (("volumetric_tile_size", "2"), ("volumetric_samples", 64), ("volumetric_end", 30.0)):
        try:
            setattr(sc.eevee, k, v)
        except (AttributeError, TypeError):
            pass
    sc.view_settings.view_transform = "Standard"  # keep colormap colours as designed
    set_ramp(S.var)
    return fog


# ---------- data ----------
def field(var):
    """-> (field (N,), density (N,), sensor values (S,), lo, hi) or None if no fresh sensor."""
    v = np.full(len(IDS), np.nan)
    for j, sid in enumerate(IDS):
        r = S.latest.get(sid)
        if r and S.newest - r[0] <= STALE_S:
            v[j] = r[COL[var]]
    ok = ~np.isnan(v)
    if not ok.any():
        return None  # one sensor is enough: IDW then paints the room with its value
    f = interp(P, v, Q, "idw", cfg["idw_power"], d=DIST)
    dens = np.clip(1.0 - DIST[:, ok].min(1) / 2.0, 0.15, 1.0)  # 1 at a sensor, 0.15 from 1.7 m away
    lo, hi = FIXED[var] if S.fixed else widen(float(np.nanmin(v)), float(np.nanmax(v)), MIN_SPAN[var])
    return f, dens, v, lo, hi


def write_vdb():
    CACHE.mkdir(parents=True, exist_ok=True)
    grids = []
    for name, arr in (("a", S.a), ("b", S.b), ("density", S.dens)):
        # one padding voxel: values repeat the wall value, density drops to 0 -> no colour rim outside the room
        a3 = np.pad(arr.reshape(DIMS), 1, mode="constant" if name == "density" else "edge")
        g = vdb.FloatGrid()
        g.copyFromArray(a3.astype(np.float32), ijk=(-1, -1, -1))
        g.name = name
        g.transform = vdb.createLinearTransform(voxelSize=FOG_M)
        grids.append(g)
    # Blender caches VDB contents per file path and never re-reads a rewritten file,
    # so every update gets a new name; the previous file is deleted once Blender points elsewhere.
    S.n_file += 1
    path = CACHE / f"fog_{S.n_file:06d}.vdb"
    vdb.write(str(path), grids=grids)
    vol = bpy.data.volumes["SC_Fog"]
    old = Path(vol.filepath) if vol.filepath else None
    vol.filepath = str(path)
    if old and old.parent == CACHE and old != path:
        old.unlink(missing_ok=True)
    return path


def blend_now(now):
    return min(1.0, (now - S.t_change) / UPDATE_S)


def retarget(now, jump=False):
    """New target from latest readings. jump=True: no transition (start / variable switch)."""
    r = field(S.var)
    if r is None:
        return False
    f, dens, v, lo, hi = r
    if S.b is None or jump:
        S.a, S.lo[0], S.hi[0], S.sens[0] = f, lo, hi, v
    else:  # start from what is on screen right now
        e = blend_now(now)
        S.a = S.a + (S.b - S.a) * e
        S.lo[0] += (S.lo[1] - S.lo[0]) * e
        S.hi[0] += (S.hi[1] - S.hi[0]) * e
        cur = S.sens[0] + (S.sens[1] - S.sens[0]) * e
        S.sens[0] = np.where(np.isnan(cur), v, cur)  # sensor just (re)appeared: start at its value
    S.b, S.dens, S.lo[1], S.hi[1], S.sens[1] = f, dens, lo, hi, v
    S.t_change = now - (UPDATE_S if jump else 0)
    write_vdb()
    return True


def poll():
    rows = S.tail.since(S.newest)
    for r in rows:
        S.latest[f"{r[1]}/{r[2]}"] = r
        S.newest = max(S.newest, r[0])
    return bool(rows)


def apply_frame(now):
    e = blend_now(now)
    nodes = bpy.data.materials["SC_Fog"].node_tree.nodes
    lo = S.lo[0] + (S.lo[1] - S.lo[0]) * e
    hi = S.hi[0] + (S.hi[1] - S.hi[0]) * e
    nodes["SC_f"].outputs[0].default_value = e
    nodes["SC_lo"].outputs[0].default_value = lo
    nodes["SC_hi"].outputs[0].default_value = hi
    for j, sid in enumerate(IDS):
        o = bpy.data.objects.get("SC_" + sid.replace("/", "_"))
        b = S.sens[1][j]
        if o is None:
            continue
        if np.isnan(b):
            o.color = (0.25, 0.25, 0.25, 1)  # no fresh data
            continue
        a = S.sens[0][j] if not np.isnan(S.sens[0][j]) else b
        o.color = cmap(S.var, ((a + (b - a) * e) - lo) / (hi - lo))
    S.shown = (lo, hi)


def tick():
    if not S.running:
        return 0.5
    now = time.time()
    if now - S.last_poll >= UPDATE_S:
        S.last_poll = now
        if poll():
            retarget(now)
    if S.b is not None:
        apply_frame(now)
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
    return TICK_S


def set_var(var):
    S.var = var
    set_ramp(var)
    retarget(time.time(), jump=True)


# ---------- UI ----------
class SC_OT_var(bpy.types.Operator):
    bl_idname = "sc.var"
    bl_label = "Show variable"
    var: bpy.props.StringProperty()

    def execute(self, context):
        set_var(self.var)
        return {"FINISHED"}


class SC_OT_range(bpy.types.Operator):
    bl_idname = "sc.range"
    bl_label = "Colour range mode"
    fixed: bpy.props.BoolProperty()

    def execute(self, context):
        S.fixed = self.fixed
        retarget(time.time())  # range slides smoothly to the new mode
        return {"FINISHED"}


class SC_OT_run(bpy.types.Operator):
    bl_idname = "sc.run"
    bl_label = "Start / stop"

    def execute(self, context):
        S.running = not S.running
        return {"FINISHED"}


class SC_PT_panel(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Study Climate"
    bl_label = "Study Climate"

    def draw(self, context):
        lay = self.layout
        row = lay.row(align=True)
        for k, (name, _, _) in VARS.items():
            row.operator("sc.var", text=name, depress=(S.var == k)).var = k
        lay.operator("sc.run", text="정지" if S.running else "시작", icon="PAUSE" if S.running else "PLAY")
        row = lay.row(align=True)
        row.operator("sc.range", text="범위 고정", depress=S.fixed).fixed = True
        row.operator("sc.range", text="범위 자동", depress=not S.fixed).fixed = False
        name, unit, dec = VARS[S.var]
        lo, hi = getattr(S, "shown", (None, None))
        if lo is not None:  # colour bar itself is drawn in the 3D view (bottom left)
            lay.label(text=f"{name} 색 범위  {lo:.{dec}f} – {hi:.{dec}f} {unit}")
        if S.newest:
            ago = int(time.time() - S.newest)
            lay.label(text=f"마지막 수신 {time.strftime('%H:%M:%S', time.localtime(S.newest))} ({ago}초 전)")
        else:
            lay.label(text=f"데이터 기다리는 중: {DATA}")
        col = lay.column(align=True)
        for j, (sid, label) in enumerate(zip(IDS, LABELS)):
            r = S.latest.get(sid)
            fresh = r and S.newest - r[0] <= STALE_S
            val = f"{r[COL[S.var]]:.{dec}f}" if fresh else "–"
            col.label(text=f"{label} {P[j][2]:.1f} m   {val}")


def draw_legend():
    """Colour bar + numbers, bottom left of every 3D view (sRGB stops = same colours as the fog ramp)."""
    if getattr(S, "shown", None) is None:
        return
    name, unit, dec = VARS[S.var]
    lo, hi = S.shown
    k = bpy.context.preferences.system.ui_scale  # Retina etc.
    x, y, w, h = 24 * k, 40 * k, 260 * k, 14 * k
    stops = [[int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)] + [1.0] for c in MAPS[S.var]]
    xs = [x + w * k / (len(stops) - 1) for k in range(len(stops))]
    pos, col, idx = [], [], []
    for i, (px, c) in enumerate(zip(xs, stops)):
        pos += [(px, y), (px, y + h)]
        col += [c, c]
        if i:
            b = 2 * i
            idx += [(b - 2, b - 1, b), (b - 1, b + 1, b)]
    sh = gpu.shader.from_builtin("SMOOTH_COLOR")
    batch_for_shader(sh, "TRIS", {"pos": pos, "color": col}, indices=idx).draw(sh)
    blf.size(0, 13 * k)
    blf.color(0, 0.94, 0.94, 0.92, 1)
    blf.position(0, x, y + h + 8 * k, 0)
    blf.draw(0, f"{name} ({unit})")
    for v, px in ((lo, x), ((lo + hi) / 2, x + w / 2), (hi, x + w)):
        t = f"{v:.{dec}f}"
        tw = blf.dimensions(0, t)[0]
        blf.position(0, min(max(px - tw / 2, x), x + w - tw), y - 18 * k, 0)
        blf.draw(0, t)


CLASSES = (SC_OT_var, SC_OT_range, SC_OT_run, SC_PT_panel)


def register():
    old = bpy.app.driver_namespace.get("sc_tick")
    if old and bpy.app.timers.is_registered(old):
        bpy.app.timers.unregister(old)
    for c in CLASSES:
        if hasattr(bpy.types, c.__name__):
            bpy.utils.unregister_class(getattr(bpy.types, c.__name__))
        bpy.utils.register_class(c)
    bpy.app.driver_namespace["sc_tick"] = tick
    bpy.app.timers.register(tick, first_interval=0.1, persistent=True)
    old = bpy.app.driver_namespace.get("sc_legend")
    if old:
        bpy.types.SpaceView3D.draw_handler_remove(old, "WINDOW")
    bpy.app.driver_namespace["sc_legend"] = bpy.types.SpaceView3D.draw_handler_add(draw_legend, (), "WINDOW", "POST_PIXEL")


def view_setup():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                sp.shading.type = "RENDERED"
                sp.show_region_ui = True
                sp.region_3d.view_perspective = "CAMERA"
                for r in area.regions:
                    if r.type == "UI":
                        try:
                            r.active_panel_category = "Study Climate"
                        except AttributeError:
                            pass  # read-only while Blender is still starting; retried by the timer below
    for o in bpy.context.selected_objects:
        o.select_set(False)


# ---------- check (background) ----------
def check(png):
    """Two updates, render halfway through the transition, verify the VDB contents."""
    S.fixed = False  # min-span assertion below is about auto mode
    poll()
    assert retarget(time.time(), jump=True), "need a fresh sensor in --data"
    first = S.b.copy()
    for sid in list(S.latest):  # fake a change: +1.5 °C at the first sensor with data
        S.latest[sid] = list(S.latest[sid])
    j0 = next(j for j, sid in enumerate(IDS) if sid in S.latest)  # first sensor with data
    S.latest[IDS[j0]][COL["T"]] += 1.5
    now = time.time()
    retarget(now)
    apply_frame(now + UPDATE_S / 2)
    path = Path(bpy.data.volumes["SC_Fog"].filepath)
    assert path.name == f"fog_{S.n_file:06d}.vdb" and S.n_file == 2, path  # new file per update (cache bug)
    assert len(list(CACHE.glob("fog_*.vdb"))) == 1  # previous one deleted
    grids, _ = vdb.readAll(str(path))
    names = {g.name for g in grids}
    assert names == {"a", "b", "density"}, names
    assert np.allclose(S.a, first)  # a = what was on screen (fully blended)
    assert S.b[np.argmin(DIST[:, j0])] > first[np.argmin(DIST[:, j0])]  # warmer near that sensor
    lo, hi = S.shown
    assert hi - lo >= MIN_SPAN[S.var] - 1e-9
    sc = bpy.context.scene
    sc.render.resolution_x, sc.render.resolution_y = 1280, 800
    sc.render.filepath = png
    bpy.ops.render.render(write_still=True)
    print("CHECK OK", png, f"range {lo:.2f}-{hi:.2f}")


for f in CACHE.glob("*.vdb"):  # leftovers from earlier runs
    f.unlink()
build_scene()
if "--check" in ARGS:
    check(arg("--check"))
    bpy.ops.wm.quit_blender()
else:
    register()
    view_setup()
    bpy.app.timers.register(lambda: view_setup() and None, first_interval=1.5)  # window ready by then
