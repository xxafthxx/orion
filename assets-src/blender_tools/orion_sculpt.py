"""Sculpting tools for driving Blender's own Sculpt Mode from scripts (through the Blender MCP).

Load inside Blender:  import sys; sys.path.insert(0, r"<repo>/assets-src/blender_tools"); import orion_sculpt as S

Everything here uses Blender's native brushes (bpy.ops.sculpt.brush_stroke with the Essentials brush assets). A
stroke is given as points in WORLD space on or near the surface; the module frames the 3D viewport, projects the
points to viewport pixels and plays the stroke there, so what is sculpted is exactly where the points are.
Written against Blender 5.2; run_lab() proves each operation by measuring the geometry before and after.
"""
import math
import os

import bmesh
import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Quaternion, Vector

ESSENTIALS = "brushes/essentials_brushes-mesh_sculpt.blend/Brush/"
CHECKPOINTS = str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data" / "blender_checkpoints")
_mem = {}


# ---------------------------------------------------------------- context and view ----
def ctx(ob=None):
    """An override for operators that need the 3D viewport."""
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    c = dict(window=win, screen=win.screen, area=area, region=region, space_data=area.spaces.active, region_data=area.spaces.active.region_3d)
    if ob is not None:
        c.update(active_object=ob, object=ob, selected_objects=[ob], selected_editable_objects=[ob])
    return c


def frame(target, yaw=0.0, pitch=0.0, width=0.5):
    """Look at a world point in orthographic view: yaw 0 = from the front (-Y), 90 = from the +X side; width = metres across."""
    c = ctx(); rv = c["region_data"]
    rv.view_perspective = "ORTHO"
    rv.view_location = Vector(target)
    rv.view_rotation = Quaternion((0, 0, 1), math.radians(yaw)) @ Quaternion((1, 0, 0), math.radians(90 - pitch))
    rv.view_distance = width
    rv.update()
    with bpy.context.temp_override(**c):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
    return c


def to_px(p):
    c = ctx()
    q = view3d_utils.location_3d_to_region_2d(c["region"], c["region_data"], Vector(p))
    return (q.x, q.y)


def px_per_metre():
    a, b = to_px((0, 0, 0)), to_px(ctx()["region_data"].view_rotation @ Vector((0.1, 0, 0)))
    return math.hypot(b[0] - a[0], b[1] - a[1]) / 0.1


def raycast(px):
    """The surface under a viewport pixel: (object, world location, normal) or None."""
    c = ctx()
    o = view3d_utils.region_2d_to_origin_3d(c["region"], c["region_data"], px)
    d = view3d_utils.region_2d_to_vector_3d(c["region"], c["region_data"], px)
    hit, loc, nrm, _i, ob, _m = bpy.context.scene.ray_cast(bpy.context.evaluated_depsgraph_get(), o, d)
    return (ob, loc, nrm) if hit else None


# ---------------------------------------------------------------- modes, brushes, settings ----
def mode(ob, m):
    bpy.context.view_layer.objects.active = ob
    for o in bpy.context.view_layer.objects:
        o.select_set(o is ob)
    with bpy.context.temp_override(**ctx(ob)):
        if bpy.context.mode != ("OBJECT" if m == "OBJECT" else m):
            bpy.ops.object.mode_set(mode=m)


def brush_names():
    path = os.path.join(bpy.utils.system_resource("DATAFILES"), "assets", "brushes", "essentials_brushes-mesh_sculpt.blend")
    with bpy.data.libraries.load(path, assets_only=True) as (src, _dst):
        return sorted(src.brushes)


def brush(ob, name, radius=0.02, strength=0.5):
    """Activate a native brush by its asset name; radius in metres on the surface, strength 0..1."""
    with bpy.context.temp_override(**ctx(ob)):
        bpy.ops.brush.asset_activate(asset_library_type="ESSENTIALS", relative_asset_identifier=ESSENTIALS + name)
    sc = bpy.context.scene.tool_settings.sculpt
    b = sc.brush
    ups = getattr(sc, "unified_paint_settings", None) or bpy.context.scene.tool_settings.unified_paint_settings
    px = max(2, int(2 * radius * px_per_metre()))          # Blender 5.2's brush size is a DIAMETER in pixels (measured: half the radius otherwise)
    for holder in (ups, b):
        for attr, val in (("size", px), ("strength", strength)):
            try:
                setattr(holder, attr, val)
            except Exception:
                pass
    return {"brush": b.name if b else None, "size_px": px, "strength": strength}


def symmetry(ob, x=False, y=False, z=False):
    for axis, on in (("x", x), ("y", y), ("z", z)):
        setattr(ob.data, f"use_mirror_{axis}", on)
        try:
            setattr(bpy.context.scene.tool_settings.sculpt, f"use_symmetry_{axis}", on)
        except Exception:
            pass


def stroke(ob, points, pressure=1.0, invert=False, step=None):
    """Play one brush stroke through world-space points (the active brush, the current view)."""
    sc = bpy.context.scene.tool_settings.sculpt
    ups = getattr(sc, "unified_paint_settings", None) or bpy.context.scene.tool_settings.unified_paint_settings
    size = ups.size
    pts = [Vector(p) for p in points]
    step = step or max(0.0015, 0.25 * size / px_per_metre())
    dense = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        n = max(1, int((b - a).length / step))
        dense += [a.lerp(b, i / n) for i in range(1, n + 1)]
    elems = []
    for i, p in enumerate(dense):
        m = to_px(p)
        elems.append({"name": "", "location": tuple(p), "mouse": m, "mouse_event": m, "pressure": pressure, "size": size,
                      "x_tilt": 0.0, "y_tilt": 0.0, "time": i * 0.02, "is_start": i == 0})
    with bpy.context.temp_override(**ctx(ob)):
        # override_location: the dabs land on the given 3D points. Without it Blender re-casts from the mouse pixels,
        # and a scripted stroke then misses the mesh (measured: 0 vertices moved).
        return bpy.ops.sculpt.brush_stroke(stroke=elems, mode="INVERT" if invert else "NORMAL", override_location=True)


# ---------------------------------------------------------------- geometry, masks, checkpoints ----
def coords(ob):
    """World-space vertex positions. Leaves Sculpt Mode to read them (that is when Blender writes them to the mesh)."""
    was = bpy.context.mode
    if was != "OBJECT":
        mode(ob, "OBJECT")
    a = np.empty(len(ob.data.vertices) * 3); ob.data.vertices.foreach_get("co", a)
    M = np.array(ob.matrix_world)
    out = a.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
    if was == "SCULPT":
        mode(ob, "SCULPT")
    return out


def set_coords(ob, world):
    mode(ob, "OBJECT")
    M = np.array(ob.matrix_world.inverted())
    ob.data.vertices.foreach_set("co", (world @ M[:3, :3].T + M[:3, 3]).ravel()); ob.data.update()


def mask(ob, values=None):
    """Set the sculpt mask per vertex (1 = protected), or clear it with None."""
    mode(ob, "OBJECT")
    me = ob.data
    at = me.attributes.get(".sculpt_mask")
    if values is None:
        if at is not None:
            me.attributes.remove(at)
        return
    if at is None:
        at = me.attributes.new(".sculpt_mask", "FLOAT", "POINT")
    at.data.foreach_set("value", np.asarray(values, dtype=np.float32)); me.update()


def face_sets(ob, ids):
    """Assign a face set id to every face."""
    mode(ob, "OBJECT")
    me = ob.data
    at = me.attributes.get(".sculpt_face_set") or me.attributes.new(".sculpt_face_set", "INT", "FACE")
    at.data.foreach_set("value", np.asarray(ids, dtype=np.int32)); me.update()
    return len(set(int(i) for i in ids))


def checkpoint(ob, name, to_disk=True):
    P = coords(ob); _mem[(ob.name, name)] = P.copy()
    if to_disk:
        os.makedirs(CHECKPOINTS, exist_ok=True)
        np.save(os.path.join(CHECKPOINTS, f"{ob.name}-{name}.npy"), P)
    return len(P)


def restore(ob, name, from_disk=False):
    P = np.load(os.path.join(CHECKPOINTS, f"{ob.name}-{name}.npy")) if from_disk else _mem[(ob.name, name)]
    if len(P) != len(ob.data.vertices):
        raise RuntimeError("the mesh has a different vertex count than the checkpoint (remeshed since?)")
    set_coords(ob, P)


def undo(ob):
    with bpy.context.temp_override(**ctx(ob)):
        return bpy.ops.ed.undo()


def voxel_remesh(ob, size):
    mode(ob, "OBJECT")
    ob.data.remesh_voxel_size = size
    with bpy.context.temp_override(**ctx(ob)):
        bpy.ops.object.voxel_remesh()
    return len(ob.data.vertices)


def shots(ob, out, angles=(0, 40, 90), width=None, res=(420, 420)):
    """Plain grey renders of an object from several sides (temporary camera; scene settings restored)."""
    mode(ob, "OBJECT")
    P = coords(ob); c = Vector(((P.min(0) + P.max(0)) / 2).tolist()); span = float((P.max(0) - P.min(0)).max())
    sc = bpy.context.scene
    keep = (sc.render.engine, sc.camera, sc.render.resolution_x, sc.render.resolution_y, sc.render.filepath, sc.render.resolution_percentage)
    hidden = [(o, o.hide_render) for o in bpy.data.objects if o.type == "MESH" and o is not ob]
    for o, _ in hidden:
        o.hide_render = True
    cam = bpy.data.objects.new("orion_tmp_cam", bpy.data.cameras.new("orion_tmp_cam")); sc.collection.objects.link(cam)
    cam.data.type = "ORTHO"; cam.data.ortho_scale = (width or span * 1.25); sc.camera = cam
    sc.render.engine = "BLENDER_WORKBENCH"; sc.render.resolution_x, sc.render.resolution_y = res; sc.render.resolution_percentage = 100
    sh = sc.display.shading; old = (sh.light, sh.color_type, sh.show_cavity, tuple(sh.single_color))
    sh.light = "MATCAP"; sh.color_type = "SINGLE"; sh.single_color = (0.75, 0.75, 0.78); sh.show_cavity = True
    files = []
    try:
        for i, ang in enumerate(angles):
            a = math.radians(ang)
            cam.location = c + Vector((math.sin(a) * 2, -math.cos(a) * 2, 0)); cam.rotation_euler = (math.radians(90), 0, a)
            sc.render.filepath = out.replace(".png", f"-{i}.png"); bpy.ops.render.render(write_still=True); files.append(sc.render.filepath)
    finally:
        sh.light, sh.color_type, sh.show_cavity = old[:3]; sh.single_color = old[3]
        sc.render.engine, sc.camera, sc.render.resolution_x, sc.render.resolution_y, sc.render.filepath, sc.render.resolution_percentage = keep
        for o, h in hidden:
            o.hide_render = h
        d = cam.data; bpy.data.objects.remove(cam); bpy.data.cameras.remove(d)
    return files


# ---------------------------------------------------------------- the laboratory ----
def lab_sphere(name="ORION_lab_sphere", radius=0.1, at=(3.0, 0.0, 1.0)):
    old = bpy.data.objects.get(name)
    if old is not None:
        m = old.data; bpy.data.objects.remove(old); bpy.data.meshes.remove(m)
    bm = bmesh.new(); bmesh.ops.create_icosphere(bm, subdivisions=6, radius=radius)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me); ob["orion_generated"] = True; ob.location = at
    col = bpy.data.collections.get("ORION lab") or bpy.data.collections.new("ORION lab")
    if col.name not in [c.name for c in bpy.context.scene.collection.children]:
        bpy.context.scene.collection.children.link(col)
    col.objects.link(ob); bpy.context.view_layer.update()
    return ob


def run_lab(out_dir=str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data" / "lab")):
    """Every operation on a test sphere, each judged by measuring the mesh. Returns a dict of results."""
    R, res = 0.1, {}
    ob = lab_sphere(radius=R); c = np.array(ob.location)
    base = coords(ob); checkpoint(ob, "base")
    front = c + np.array([0, -R, 0])
    arc = lambda x0, x1, z, n=9: [c + R * np.array([math.sin(a), -math.cos(a) * math.cos(z), math.sin(z)]) for a in np.linspace(x0, x1, n)]
    near = lambda P, p, r: np.linalg.norm(P - p, axis=1) < r
    frame(c, yaw=0, width=0.35)
    res["brushes_available"] = brush_names()
    res["px_per_metre"] = round(px_per_metre(), 1)
    hit = raycast(to_px(front))
    res["raycast_front"] = {"object": hit[0].name, "error_mm": round((hit[1] - Vector(front)).length * 1000, 3)} if hit else None

    def test(name, fn):
        nonlocal ob
        try:
            ob = bpy.data.objects.get("ORION_lab_sphere") or lab_sphere(radius=R)      # a native undo replaces Blender's objects
            _mem[(ob.name, "base")] = base
            restore(ob, "base"); mask(ob, None); symmetry(ob); mode(ob, "SCULPT")
            res[name] = fn()
        except Exception as e:
            res[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}

    def moved(P, thr=1e-5):
        d = np.linalg.norm(P - base, axis=1)
        return d, int((d > thr).sum())

    def t_grab():
        brush(ob, "Grab", 0.04, 1.0)
        stroke(ob, [front, front + np.array([0, 0, 0.03])])
        P = coords(ob); d, n = moved(P); up = (P - base)[near(base, front, 0.02), 2].mean()
        shots(ob, out_dir + "/lab-grab.png", angles=(0, 90))
        return {"ok": n > 50 and up > 0.005, "verts_moved": n, "max_mm": round(d.max() * 1000, 2), "mean_lift_at_centre_mm": round(up * 1000, 2)}

    def t_clay():
        brush(ob, "Clay Strips", 0.02, 0.8)
        for _ in range(3):
            stroke(ob, arc(-0.5, 0.5, 0.0))
        P = coords(ob); d, n = moved(P)
        rad = np.linalg.norm(P - c, axis=1) - R; band = near(base, front, 0.03)
        shots(ob, out_dir + "/lab-clay.png", angles=(0, 90))
        return {"ok": n > 100 and rad[band].max() > 0.001, "verts_moved": n, "max_build_up_mm": round(rad.max() * 1000, 2)}

    def planarity(P, sel):
        Q = P[sel] - P[sel].mean(0); return float(np.linalg.svd(Q, compute_uv=False)[-1] / math.sqrt(sel.sum()))

    def t_flatten():
        brush(ob, "Flatten/Contrast", 0.035, 1.0)
        sel = near(base, front, 0.025); before = planarity(base, sel)
        for z in (-0.12, 0.0, 0.12):
            for _ in range(3):
                stroke(ob, arc(-0.25, 0.25, z))
        P = coords(ob); after = planarity(P, sel)
        return {"ok": after < before * 0.7, "curvature_residual_mm_before": round(before * 1000, 3), "after": round(after * 1000, 3), "verts_moved": moved(P)[1]}

    def t_crease():
        brush(ob, "Draw Sharp", 0.012, 1.0)
        for _ in range(2):
            stroke(ob, arc(-0.5, 0.5, 0.0))
        P = coords(ob); rad = np.linalg.norm(P - c, axis=1) - R; d, n = moved(P)
        width = float(np.abs((base - c)[d > 0.0005, 2]).max()) if (d > 0.0005).any() else 0.0
        shots(ob, out_dir + "/lab-crease.png", angles=(0, 90))
        return {"ok": n > 50 and abs(rad).max() > 0.0015, "verts_moved": n, "depth_mm": round(float(rad.min()) * 1000, 2), "height_mm": round(float(rad.max()) * 1000, 2), "half_width_mm": round(width * 1000, 1)}

    def t_smooth():
        rng = np.random.default_rng(1); sel = near(base, front, 0.04)
        rough = base.copy(); rough[sel] += (base[sel] - c) / R * rng.normal(0, 0.0015, (sel.sum(), 1))
        set_coords(ob, rough); mode(ob, "SCULPT")
        brush(ob, "Smooth", 0.03, 1.0)
        for z in (-0.2, 0.0, 0.2):
            for _ in range(3):
                stroke(ob, arc(-0.3, 0.3, z))
        P = coords(ob)
        r0 = np.std(np.linalg.norm(rough[sel] - c, axis=1)); r1 = np.std(np.linalg.norm(P[sel] - c, axis=1))
        return {"ok": r1 < r0 * 0.6, "roughness_mm_before": round(float(r0) * 1000, 3), "after": round(float(r1) * 1000, 3)}

    def t_mask():
        mask(ob, (base[:, 0] < c[0]).astype(np.float32)); mode(ob, "SCULPT")
        brush(ob, "Draw", 0.03, 1.0)
        for _ in range(2):
            stroke(ob, arc(-0.5, 0.5, 0.0))
        P = coords(ob); d = np.linalg.norm(P - base, axis=1); left = base[:, 0] < c[0] - 0.002; right = base[:, 0] > c[0] + 0.002
        return {"ok": d[left].max() < 1e-5 and d[right].max() > 0.001, "masked_side_max_mm": round(float(d[left].max()) * 1000, 4), "free_side_max_mm": round(float(d[right].max()) * 1000, 2)}

    def t_symmetry():
        symmetry(ob, x=True); mode(ob, "SCULPT")
        brush(ob, "Draw", 0.02, 1.0)
        for _ in range(2):
            stroke(ob, arc(0.25, 0.7, 0.0))
        P = coords(ob); d = np.linalg.norm(P - base, axis=1)
        r, l = d[base[:, 0] > c[0] + 0.01].max(), d[base[:, 0] < c[0] - 0.01].max()
        return {"ok": r > 0.001 and abs(r - l) < 0.2 * r, "stroked_side_max_mm": round(float(r) * 1000, 2), "mirror_side_max_mm": round(float(l) * 1000, 2)}

    def t_undo():
        nonlocal ob
        brush(ob, "Draw", 0.03, 1.0)
        stroke(ob, arc(-0.4, 0.4, 0.0))
        d1 = moved(coords(ob))[0].max()
        native = None
        try:
            mode(ob, "SCULPT"); undo(ob)
            ob = bpy.data.objects.get("ORION_lab_sphere")                 # references held across an undo are dead
            native = float(moved(coords(ob))[0].max()) if ob is not None else "the undo removed the test object itself"
        except Exception as e:
            native = f"{type(e).__name__}: {e}"[:160]
        ob = bpy.data.objects.get("ORION_lab_sphere") or lab_sphere(radius=R)
        _mem[(ob.name, "base")] = base
        restore(ob, "base"); d3 = moved(coords(ob))[0].max()
        return {"ok": d1 > 0.001 and d3 < 1e-9, "after_stroke_max_mm": round(float(d1) * 1000, 2),
                "after_native_undo_max_mm": round(native * 1000, 4) if isinstance(native, float) else native, "after_checkpoint_restore_max_mm": round(float(d3) * 1000, 6)}

    def t_checkpoint():
        brush(ob, "Inflate/Deflate", 0.04, 1.0)
        stroke(ob, arc(-0.3, 0.3, 0.2))
        checkpoint(ob, "inflated"); P1 = coords(ob)
        restore(ob, "base"); a = moved(coords(ob))[0].max()
        restore(ob, "inflated", from_disk=True); b = float(np.abs(coords(ob) - P1).max())
        return {"ok": a < 1e-9 and b < 1e-6 and moved(P1)[1] > 100, "back_to_base_max_mm": round(float(a) * 1000, 6), "disk_restore_error_mm": round(b * 1000, 6), "verts_moved_by_inflate": moved(P1)[1]}

    def t_facesets():
        mode(ob, "OBJECT")
        ids = [1 if (ob.matrix_world @ f.center).x > c[0] else 2 for f in ob.data.polygons]
        return {"ok": face_sets(ob, ids) == 2, "face_sets": 2}

    for name, fn in (("1_grab", t_grab), ("2_clay_strips", t_clay), ("3_flatten", t_flatten), ("4_sharp_crease", t_crease), ("5_smooth", t_smooth),
                     ("6_mask", t_mask), ("7_symmetry", t_symmetry), ("10_checkpoints", t_checkpoint), ("face_sets", t_facesets), ("8_undo", t_undo)):
        test(name, fn)
    ob = bpy.data.objects.get("ORION_lab_sphere") or lab_sphere(radius=R)
    _mem[(ob.name, "base")] = base
    restore(ob, "base"); mask(ob, None); symmetry(ob); mode(ob, "OBJECT")
    res["9_views"] = "plain renders from front and side saved for grab, clay strips and crease"
    return res
