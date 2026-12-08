"""Run inside a factory-startup Blender session using only declarative geometry."""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def material(name, spec):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*spec["color"], 1)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = mat.diffuse_color
    bsdf.inputs["Metallic"].default_value = spec["metallic"]
    bsdf.inputs["Roughness"].default_value = spec["roughness"]
    return mat


def piece(spec, mat):
    at, size = spec["at"], spec["size"]
    kind = spec["kind"]
    if kind == "box":
        bpy.ops.mesh.primitive_cube_add(size=1, location=at)
    elif kind == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=.5, depth=1, location=at)
    elif kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=.5, location=at)
    elif kind == "text":
        bpy.ops.object.text_add(location=at)
    else:
        raise ValueError("forme inconnue")
    obj = bpy.context.object
    obj.name = spec["name"]
    obj.rotation_euler = tuple(math.radians(a) for a in spec["rotation"])
    obj.data.materials.append(mat)
    if kind == "text":
        obj.rotation_euler.x += math.pi / 2
        obj.data.body = spec["text"]
        obj.data.size = size[0]
        obj.data.align_x = "CENTER"
    else:
        obj.scale = size
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        if kind == "box" and spec["bevel"]:
            bevel = obj.modifiers.new("Bords", "BEVEL")
            bevel.width, bevel.segments = spec["bevel"], 3
            obj.modifiers.new("Normales", "WEIGHTED_NORMAL")
        if kind == "sphere":
            for face in obj.data.polygons:
                face.use_smooth = True
    return obj


def aim(obj, target):
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()


def build(folder):
    spec = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    materials = {name: material(name, values) for name, values in spec["materials"].items()}
    texture = folder / "texture.png"
    if texture.exists():
        mat = materials[spec["texture_material"]]
        node = mat.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.load(str(texture))
        mat.node_tree.links.new(node.outputs["Color"], mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"])

    objects = [piece(part, materials[part["material"]]) for part in spec["parts"]]
    bpy.context.view_layer.update()
    corners = [obj.matrix_world @ Vector(v) for obj in objects for v in obj.bound_box]
    lo, hi = (Vector(tuple(fn(v[i] for v in corners) for i in range(3))) for fn in (min, max))
    center = (lo + hi) / 2
    span = max((hi - lo).length, .1)
    root = bpy.data.objects.new(spec["title"], None)
    asset = bpy.data.collections.new("Objet Mia")
    scene.collection.children.link(asset)
    asset.objects.link(root)
    for obj in objects:
        collections = tuple(obj.users_collection)
        asset.objects.link(obj)
        for collection in collections:
            collection.objects.unlink(obj)
        obj.parent = root
        obj.location -= Vector((center.x, center.y, lo.z))
    target = Vector((0, 0, center.z - lo.z))

    bpy.ops.mesh.primitive_plane_add(size=span * 80, location=(0, 0, -.001))
    bpy.context.object.data.materials.append(material("Studio", {"color": (.03, .11, .12), "metallic": 0, "roughness": .8}))
    bpy.ops.object.camera_add(location=target + span * Vector((.75, -1.5, .55)))
    camera = bpy.context.object
    aim(camera, target)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = span * 1.26
    camera.data.clip_end = max(100, span * 8)
    scene.camera = camera
    for offset, color, power in [
        ((-.7, -1, 1.2), (1, .88, .72), 45),
        ((1, -.5, .6), (.62, .83, 1), 24),
        ((.4, 1, 1), (.72, .91, 1), 62),
    ]:
        bpy.ops.object.light_add(type="AREA", location=target + span * Vector(offset))
        light = bpy.context.object
        light.data.energy = power * span ** 2
        light.data.size = span * .8
        light.data.color = color
        aim(light, target)

    bpy.ops.file.pack_all()
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x, scene.render.resolution_y = 960, 760
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = "//apercu.png"
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_perspective = "CAMERA"
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / "scene.blend"))
    bpy.ops.render.render(write_still=True)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        if obj.type == "FONT":
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            bpy.ops.object.convert(target="MESH")
            bpy.ops.object.select_all(action="DESELECT")
    root.scale = (.1, .1, .1)
    for obj in asset.objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(folder / "objet.glb"), export_format="GLB",
                             use_selection=True, export_apply=True)


build(Path(sys.argv[sys.argv.index("--") + 1]).resolve())
