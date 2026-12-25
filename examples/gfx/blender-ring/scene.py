"""A gold ring turning in place, for `studio gfx examples/gfx/blender-ring/scene.py --out ring.mov`."""
import math

import bpy

scene = bpy.context.scene
scene.frame_start, scene.frame_end, scene.render.fps = 1, 50, 25
bpy.ops.mesh.primitive_torus_add(major_radius=1, minor_radius=.22, major_segments=96, minor_segments=32)
ring = bpy.context.object
bpy.ops.object.shade_smooth()
gold = bpy.data.materials.new("gold")
gold.use_nodes = True
b = gold.node_tree.nodes["Principled BSDF"]
b.inputs["Base Color"].default_value = (.92, .55, .12, 1)
b.inputs["Metallic"].default_value = 1
b.inputs["Roughness"].default_value = .22
ring.data.materials.append(gold)
for frame, turn in ((1, 0), (51, math.pi)):      # half a turn looks the same as a whole one: it loops
    ring.rotation_euler = (math.radians(62), 0, turn)
    ring.keyframe_insert("rotation_euler", frame=frame)
for x, y, z, power in ((3, -3, 4, 500), (-4, -2, 1, 220), (0, 4, 2, 260)):
    bpy.ops.object.light_add(type="AREA", location=(x, y, z))
    light = bpy.context.object
    light.data.energy, light.data.size = power, 3
    light.rotation_euler = (-light.location).to_track_quat("-Z", "Y").to_euler()
scene.world = bpy.data.worlds.new("w")
bpy.ops.object.camera_add(location=(0, -5, 0), rotation=(math.radians(90), 0, 0))
scene.camera = bpy.context.object
