"""Blender, headless: a name or a few letters as a solid 3D object.

    blender -b --factory-startup -P wordmark.py -- <text file, UTF-8> <font.ttf> <out.obj> [--depth 0.18] [--bevel 0.018]

Writes a plain mesh; finish.py then gives it its size, material and picture like any other model. The text comes
from a file so that any alphabet survives the command line.
"""
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
text = open(argv[0], encoding="utf-8").read().strip()
font, out = argv[1], argv[2]


def opt(name, default):
    return float(argv[argv.index(name) + 1]) if name in argv else default


bpy.ops.wm.read_factory_settings(use_empty=True)
curve = bpy.data.curves.new("word", "FONT")
curve.body = text
curve.font = bpy.data.fonts.load(font)
curve.align_x = "CENTER"
curve.extrude = opt("--depth", 0.18) / 2
curve.bevel_depth = opt("--bevel", 0.018)
curve.bevel_resolution = 3
curve.resolution_u = 8
obj = bpy.data.objects.new("word", curve)
bpy.context.scene.collection.objects.link(obj)
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
obj.rotation_euler[0] = 1.5708                              # letters stand up, facing -Y (the front in Blender, +Z in glTF)
bpy.ops.object.convert(target="MESH")
bpy.ops.object.transform_apply(rotation=True)
if not obj.data.polygons:
    raise SystemExit("the font has none of these letters")
bpy.ops.wm.obj_export(filepath=out, export_materials=False)      # the format's own axes, which finish.py reads back
print("WORDMARK", len(obj.data.polygons), "faces")
