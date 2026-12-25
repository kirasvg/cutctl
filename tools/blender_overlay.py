"""Runs inside Blender for `studio gfx`: load or build a scene, then render it with a transparent film."""
import json
import runpy
import sys

import bpy

job = json.loads(sys.argv[sys.argv.index("--") + 1])
if job["scene"].endswith(".blend"):
    bpy.ops.wm.open_mainfile(filepath=job["scene"], use_scripts=False)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    runpy.run_path(job["scene"], run_name="__main__")
scene = bpy.context.scene
if scene.camera is None:
    raise SystemExit("The scene has no camera")
r = scene.render
if job["size"]:
    r.resolution_x, r.resolution_y = job["size"]
r.resolution_percentage = 100
if job["fps"]:
    r.fps, r.fps_base = max(1, round(job["fps"])), round(job["fps"]) / job["fps"]
if job["frames"]:
    scene.frame_end = scene.frame_start + job["frames"] - 1
r.film_transparent = True
r.use_stamp = False
r.image_settings.file_format = "PNG"
r.image_settings.color_mode = "RGBA"
r.image_settings.color_depth = "16"
r.use_file_extension = True
r.filepath = job["out"]
scene.view_settings.view_transform = "Standard"      # colours land as chosen, like every other overlay
if hasattr(scene, "cycles"):
    scene.cycles.seed = 1
print("STUDIO_FPS %.6f" % (r.fps / r.fps_base))
bpy.ops.render.render(animation=True)
