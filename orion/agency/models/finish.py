"""Blender, headless: turn a raw mesh into a model a web page can carry, and take its picture.

    blender -b --factory-startup -P finish.py -- <in.glb|.obj> <out.glb> <preview.png> [--tris 60000] [--material clay]
            [--color #c8ccd2] [--keep-largest] [--turn 0]

A generated mesh arrives with millions of triangles, loose crumbs, no material and whatever size the generator
liked. It leaves joined, thinned to --tris, smooth, standing on the ground, one unit tall or wide (whichever is
larger), facing +Z in the glTF, with one material. The page scales it; the page can also replace the material.
Run by orion/agency/models3d.py. Nothing here comes from speech: the arguments are numbers and names from a list.
"""
import math
import sys

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
src, out, preview = argv[0], argv[1], argv[2]


def opt(name, default):
    return argv[argv.index(name) + 1] if name in argv else default


TRIS, MATERIAL, COLOR, TURN = int(opt("--tris", 60000)), opt("--material", "clay"), opt("--color", "#c8ccd2"), float(opt("--turn", 0))
# name: (metallic, roughness, extra Principled inputs)
MATERIALS = {
    "clay": (0.0, 0.62, {}),
    "porcelain": (0.0, 0.16, {"Coat Weight": 0.6, "Coat Roughness": 0.08}),
    "plastic": (0.0, 0.34, {}),
    "rubber": (0.0, 0.9, {}),
    "steel": (1.0, 0.32, {}),
    "chrome": (1.0, 0.06, {}),
    "gold": (1.0, 0.22, {}),
    "glass": (0.0, 0.05, {"Transmission Weight": 1.0, "IOR": 1.45}),
}


def rgb(hex_colour):
    h = hex_colour.lstrip("#")
    return tuple(pow(int(h[i:i + 2], 16) / 255, 2.2) for i in (0, 2, 4)) + (1.0,)


bpy.ops.wm.read_factory_settings(use_empty=True)
if src.lower().endswith((".glb", ".gltf")):
    bpy.ops.import_scene.gltf(filepath=src)
else:
    bpy.ops.wm.obj_import(filepath=src)
sc = bpy.context.scene
meshes = [o for o in sc.objects if o.type == "MESH"]
if not meshes:
    raise SystemExit("no mesh in " + src)
for o in sc.objects:
    o.select_set(o.type == "MESH")
bpy.context.view_layer.objects.active = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.join()
obj = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
before = len(obj.data.polygons)

if "--keep-largest" in argv:                               # the crumbs a generator leaves floating round its subject
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    parts = sorted((o for o in sc.objects if o.type == "MESH"), key=lambda o: len(o.data.polygons), reverse=True)
    keep = [p for p in parts if len(p.data.polygons) >= 0.02 * len(parts[0].data.polygons)]
    for p in parts:
        if p not in keep:
            bpy.data.objects.remove(p, do_unlink=True)
    for o in sc.objects:
        o.select_set(o in keep)
    bpy.context.view_layer.objects.active = keep[0]
    if len(keep) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active

tris = sum(len(p.vertices) - 2 for p in obj.data.polygons)
if tris > TRIS:
    mod = obj.modifiers.new("thin", "DECIMATE")
    mod.ratio = TRIS / tris
    bpy.ops.object.modifier_apply(modifier=mod.name)
for p in obj.data.polygons:
    p.use_smooth = True

# Stand it on the ground, centred, one unit across its largest side. Blender is Z-up; the exporter turns it to glTF's Y-up.
if TURN:
    obj.rotation_euler[2] = math.radians(TURN)
    bpy.ops.object.transform_apply(rotation=True)
pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
size = max(hi - lo)
obj.location = Vector((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z)) / size
obj.scale = (1 / size,) * 3
bpy.ops.object.transform_apply(location=True, scale=True)
dims = (hi - lo) / size

mat = bpy.data.materials.new(MATERIAL)
mat.use_nodes = True
bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
metal, rough, extra = MATERIALS.get(MATERIAL, MATERIALS["clay"])
bsdf.inputs["Base Color"].default_value = rgb(COLOR)
bsdf.inputs["Metallic"].default_value = metal
bsdf.inputs["Roughness"].default_value = rough
for key, value in extra.items():
    if key in bsdf.inputs:
        bsdf.inputs[key].default_value = value
obj.data.materials.clear()
obj.data.materials.append(mat)
obj.name = "model"

bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_apply=True, export_yup=True, use_selection=False,
                          export_draco_mesh_compression_enable=False)

# The picture: three-quarter view, studio light, on white. For the owner and for the local model that checks it.
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
sc.collection.objects.link(cam)
sc.camera = cam
cam.data.type = "ORTHO"
cam.data.ortho_scale = 1.45
yaw, pitch = math.radians(-32), math.radians(18)
cam.location = Vector((4 * math.sin(yaw), -4 * math.cos(yaw) * math.cos(pitch), dims.z / 2 + 4 * math.sin(pitch)))
aim = Vector((0, 0, dims.z / 2)) - cam.location
cam.rotation_euler = aim.to_track_quat("-Z", "Y").to_euler()
sc.render.engine = "BLENDER_WORKBENCH"
sc.render.resolution_x = sc.render.resolution_y = 640
sc.render.image_settings.file_format = "PNG"
sc.render.film_transparent = False
sc.world = bpy.data.worlds.new("w")
sh = sc.display.shading
sh.light = "STUDIO"
sh.color_type = "SINGLE"
h = COLOR.lstrip("#")                                      # this renderer wants the colour as the eye reads it
sh.single_color = tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) if MATERIAL != "glass" else (0.8, 0.86, 0.9)
sh.show_cavity = True
sh.cavity_type = "BOTH"
sh.show_shadows = True
sh.show_specular_highlight = True
sh.background_type = "VIEWPORT"
sh.background_color = (0.93, 0.93, 0.94)
sc.render.filepath = preview
bpy.ops.render.render(write_still=True)

print("FINISHED", {"triangles_in": before, "triangles": sum(len(p.vertices) - 2 for p in obj.data.polygons),
                   "size": [round(d, 3) for d in dims]})
