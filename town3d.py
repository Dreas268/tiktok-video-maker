"""
3D blocky town for the mystery series. Runs inside Blender's Python (pip package `bpy`).

    python town3d.py shots.json out_dir

shots.json:
{
  "town": "Bell Hollow", "time": "dusk" | "night" | "day", "seed": 7,
  "store_name": "HOLLOW HARDWARE",
  "characters": {"mara": {"skin": "#c68e64", "hair": "#6b3a1e", "hair_style": "messy",
                          "shirt": "#7a9a2e", "pants": "#3b4a6b", "shoes": "#222222"}},
  "shots": [{"id": "s00", "type": "closeup", "character": "mara", "expression": "shocked",
             "prop_text": "MISSING|ELI, 34|LAST SEEN TONIGHT"}]
}
shot types: wide_street, aerial, house, town_hall, store, hill_house, closeup, medium, two_shot, poster
expressions: neutral, shocked, scared, worried, angry, happy, sad, suspicious, blink
"""
import json
import math
import os
import random
import sys

import bpy
from mathutils import Vector
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, "fonts", "Anton-Regular.ttf")
TEX_DIR = os.path.join(os.environ.get("WORK_DIR", os.path.join(HERE, "work")), "tex")
RES_X, RES_Y = int(os.environ.get("RES_X", 864)), int(os.environ.get("RES_Y", 1536))
SAMPLES = int(os.environ.get("SAMPLES", 24))
U = 0.4                      # one "stud" in metres

# ------------------------------------------------------------------ helpers
def hex_rgb(h, a=1.0):
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return (*lin, a)


_mats = {}


def mat(name, color="#808080", rough=0.7, emit=None, strength=0.0, metal=0.0):
    key = (name, color, rough, emit, strength)
    if key in _mats:
        return _mats[key]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = hex_rgb(color)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = hex_rgb(emit)
        b.inputs["Emission Strength"].default_value = strength
    _mats[key] = m
    return m


def image_mat(name, path, emit_strength=0.0):
    """Material from a PNG with alpha (faces, posters, signs)."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(path)
    tex.interpolation = "Linear"
    nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
    nt.links.new(tex.outputs["Alpha"], b.inputs["Alpha"])
    b.inputs["Roughness"].default_value = 0.6
    if emit_strength:
        nt.links.new(tex.outputs["Color"], b.inputs["Emission Color"])
        b.inputs["Emission Strength"].default_value = emit_strength
    try:
        m.blend_method = "HASHED"
    except Exception:  # noqa
        pass
    return m


def box(name, size, loc, material, bevel=0.0, rot=(0, 0, 0), parent=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = o.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        mod.limit_method = "NONE"
    o.data.materials.append(material)
    if parent:
        o.parent = parent
    return o


def cyl(name, r, h, loc, material, verts=12, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=r, depth=h, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.data.materials.append(material)
    return o


def blob(name, r, loc, material, subdiv=1):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdiv, radius=r, location=loc)
    o = bpy.context.active_object
    o.name = name
    o.data.materials.append(material)
    return o


def plane(name, w, h, loc, rot, material):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = (w, h, 1)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    o.data.materials.append(material)
    return o


def empty(name, loc=(0, 0, 0)):
    o = bpy.data.objects.new(name, None)
    o.location = loc
    bpy.context.collection.objects.link(o)
    return o


# ------------------------------------------------------------------ textures (PIL)
def font(size):
    return ImageFont.truetype(FONT, size)


def face_texture(expr, path):
    S = 512
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    black = (25, 20, 20, 255)
    ey, ex1, ex2, er = 230, 170, 342, 34
    brow = {"neutral": (0, 0), "shocked": (-18, 0), "scared": (-14, 10), "worried": (-6, 14),
            "angry": (6, -16), "happy": (-6, 0), "sad": (-4, 12), "suspicious": (4, -8), "blink": (0, 0)}
    lift, tilt = brow.get(expr, (0, 0))
    for cx, sgn in ((ex1, 1), (ex2, -1)):
        if expr in ("blink", "happy"):
            d.arc([cx - er, ey - er + 10, cx + er, ey + er + 10], 200 if expr == "blink" else 200, 340, fill=black, width=12)
        elif expr == "suspicious":
            d.rectangle([cx - er, ey - 6, cx + er, ey + 14], fill=black)
        else:
            rr = er + (10 if expr in ("shocked", "scared") else 0)
            d.ellipse([cx - rr * 0.8, ey - rr, cx + rr * 0.8, ey + rr], fill=black)
            d.ellipse([cx - rr * 0.35, ey - rr * 0.6, cx + rr * 0.05, ey - rr * 0.15], fill=(255, 255, 255, 255))
        by = ey - 70 + lift
        d.line([cx - 45, by + tilt * sgn, cx + 45, by - tilt * sgn], fill=black, width=14)
    my = 360
    if expr in ("shocked", "scared"):
        d.ellipse([226, my - 30, 286, my + 40], fill=black)
    elif expr == "happy":
        d.chord([196, my - 40, 316, my + 40], 0, 180, fill=black)
    elif expr in ("sad", "worried"):
        d.arc([206, my, 306, my + 60], 200, 340, fill=black, width=12)
    elif expr == "angry":
        d.line([206, my + 10, 306, my], fill=black, width=14)
    else:
        d.line([216, my, 296, my], fill=black, width=12)
    im.save(path)
    return path


def text_texture(lines, path, w=800, h=1100, bg=(245, 245, 240, 255), fg=(15, 15, 15, 255), border=True, photo=False):
    im = Image.new("RGBA", (w, h), bg)
    d = ImageDraw.Draw(im)
    if border:
        d.rectangle([12, 12, w - 12, h - 12], outline=(30, 30, 30, 255), width=6)
    y = 50
    sizes = [190, 110, 80, 60]
    for i, line in enumerate(lines[:4]):
        s = sizes[min(i, 3)]
        f = font(s)
        while f.getlength(line) > w - 80 and s > 30:
            s -= 6
            f = font(s)
        d.text(((w - f.getlength(line)) / 2, y), line, font=f, fill=fg)
        y += s + 30
        if i == 0 and photo:   # little portrait square under the headline
            px = w // 2 - 130
            d.rectangle([px, y, px + 260, y + 300], fill=(90, 120, 170, 255))
            d.rectangle([px + 70, y + 60, px + 190, y + 190], fill=(200, 160, 120, 255))
            d.rectangle([px + 60, y + 40, px + 200, y + 90], fill=(90, 60, 30, 255))
            d.rectangle([px + 40, y + 200, px + 220, y + 300], fill=(60, 90, 50, 255))
            y += 330
    im.save(path)
    return path


# ------------------------------------------------------------------ scene setup
def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _mats.clear()
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = SAMPLES
    sc.cycles.use_denoising = True
    try:
        sc.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:  # noqa
        pass
    sc.cycles.max_bounces = 4
    sc.cycles.diffuse_bounces = 2
    sc.cycles.glossy_bounces = 1
    sc.cycles.transparent_max_bounces = 8
    sc.render.resolution_x, sc.render.resolution_y = RES_X, RES_Y
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.film_transparent = False
    try:
        sc.view_settings.view_transform = "AgX"
        sc.view_settings.look = "AgX - Punchy"
    except Exception:  # noqa
        try:
            sc.view_settings.view_transform = "Filmic"
        except Exception:  # noqa
            pass
    return sc


def world(time):
    w = bpy.data.worlds.new("World")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    bg = nt.nodes["Background"]
    if time == "night":
        grad = nt.nodes.new("ShaderNodeTexGradient")
        coord = nt.nodes.new("ShaderNodeTexCoord")
        mapn = nt.nodes.new("ShaderNodeMapping")
        mapn.inputs["Rotation"].default_value = (0, math.radians(-90), 0)
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = hex_rgb("#0b1430")
        ramp.color_ramp.elements[1].color = hex_rgb("#2a3d66")
        nt.links.new(coord.outputs["Generated"], mapn.inputs["Vector"])
        nt.links.new(mapn.outputs["Vector"], grad.inputs["Vector"])
        nt.links.new(grad.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 0.6
    else:
        sky = nt.nodes.new("ShaderNodeTexSky")
        try:
            sky.sky_type = "NISHITA"
            sky.sun_elevation = math.radians(4 if time == "dusk" else 35)
            sky.sun_rotation = math.radians(200)
            sky.air_density = 1.2
            sky.dust_density = 2.0 if time == "dusk" else 1.0
        except Exception:  # noqa
            pass
        nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 0.35 if time == "dusk" else 0.6


def lights(time):
    sun = bpy.data.lights.new("sun", "SUN")
    o = bpy.data.objects.new("sun", sun)
    bpy.context.collection.objects.link(o)
    if time == "night":
        sun.energy = 0.35
        sun.color = (0.6, 0.7, 1.0)
        o.rotation_euler = (math.radians(55), 0, math.radians(30))
    elif time == "dusk":
        sun.energy = 2.2
        sun.color = (1.0, 0.62, 0.38)
        o.rotation_euler = (math.radians(76), 0, math.radians(25))
    else:
        sun.energy = 3.5
        sun.color = (1.0, 0.96, 0.9)
        o.rotation_euler = (math.radians(50), 0, math.radians(30))
    sun.angle = math.radians(3)
    fill = bpy.data.lights.new("fill", "SUN")       # soft cool fill so shadows aren't black
    fo = bpy.data.objects.new("fill", fill)
    bpy.context.collection.objects.link(fo)
    fill.energy = 0.25 if time == "night" else 0.6
    fill.color = (0.7, 0.8, 1.0)
    fill.angle = math.radians(30)
    fo.rotation_euler = (math.radians(60), 0, math.radians(-150))


# ------------------------------------------------------------------ town
HOUSE_COLORS = ["#4f6d8f", "#8a5a44", "#b9a27a", "#5c7a5a", "#7a5f86", "#c9c3b5", "#3f5f6f", "#9b4f45"]
ROOF_COLORS = ["#3a3a3f", "#5a3b2e", "#2f3a45", "#4a4a4a"]


def house(x, y, face, rng, night, name="house"):
    """face = +1: front faces +y, -1: front faces -y"""
    w, d, h = rng.uniform(8, 11), rng.uniform(7, 9), rng.uniform(5, 6.5)
    col = rng.choice(HOUSE_COLORS)
    body = box(f"{name}_body", (w, d, h), (x, y, h / 2), mat("wall" + col, col, 0.85), bevel=0.05)
    # roof: two slanted boxes
    rc = rng.choice(ROOF_COLORS)
    rm = mat("roof" + rc, rc, 0.8)
    pitch = math.radians(32)
    rl = (d / 2) / math.cos(pitch) + 0.6
    for s in (1, -1):
        box(f"{name}_roof", (w + 1.0, rl, 0.35), (x, y + s * d / 4, h + math.tan(pitch) * d / 4),
            rm, rot=(s * -pitch, 0, 0))
    gable = box(f"{name}_gable", (w - 0.2, 0.2, 0.2), (x, y, h), rm)
    gable.hide_render = True
    # windows + door on the front
    fy = y + face * (d / 2 + 0.03)
    win = mat("winlit", "#ffd27a", 0.4, "#ffc35a", 6.0) if night else mat("win", "#9fb8cc", 0.15, metal=0.2)
    frame = mat("frame", "#f2efe6", 0.6)
    for wx in (-w / 3.2, w / 3.2):
        box(f"{name}_wf", (1.9, 0.12, 1.9), (x + wx, fy, h * 0.55), frame)
        box(f"{name}_w", (1.6, 0.16, 1.6), (x + wx, fy, h * 0.55), win)
    if rng.random() < 0.7:
        box(f"{name}_w2", (1.4, 0.16, 1.2), (x + rng.choice((-1, 1)) * w / 3.2, fy, h * 0.55 + 2.4 if h > 6 else h * 0.55), win).hide_render = h <= 6
    box(f"{name}_door", (1.4, 0.15, 2.6), (x, fy, 1.3), mat("door", rng.choice(["#5b3a29", "#2e4b3c", "#7a2e2e"]), 0.6))
    # porch
    porch = mat("porch", "#7b5a3c", 0.8)
    box(f"{name}_porch", (w * 0.7, 2.6, 0.35), (x, y + face * (d / 2 + 1.3), 0.18), porch, bevel=0.03)
    for px in (-w * 0.33, w * 0.33):
        box(f"{name}_post", (0.25, 0.25, 2.8), (x + px, y + face * (d / 2 + 2.4), 1.55), frame)
    # little fence
    if rng.random() < 0.5:
        fm = mat("fence", "#f4f1ea", 0.7)
        fy2 = y + face * (d / 2 + 6.2)
        for i in range(-6, 7):
            box(f"{name}_picket", (0.18, 0.12, 1.1), (x + i * 0.75, fy2, 0.55), fm)
        box(f"{name}_rail", (9.5, 0.1, 0.15), (x, fy2, 0.75), fm)
    return body


def tree(x, y, rng, s=1.0):
    cyl("trunk", 0.25 * s, 3 * s, (x, y, 1.5 * s), mat("trunk", "#5a4330", 0.9), verts=8)
    leaf = mat("leaf" + str(rng.randint(0, 2)), rng.choice(["#6f7a2c", "#5d7a33", "#7d7d34"]), 0.9)
    for _ in range(4):
        blob("leaves", rng.uniform(1.4, 2.0) * s,
             (x + rng.uniform(-1, 1) * s, y + rng.uniform(-1, 1) * s, (3.5 + rng.uniform(0, 1.2)) * s), leaf, subdiv=1)


def pine(x, y, rng, s=1.0):
    cyl("ptrunk", 0.2 * s, 2 * s, (x, y, 1 * s), mat("trunk", "#5a4330", 0.9), verts=6)
    m = mat("pine", "#2f4a3a", 0.9)
    for i in range(3):
        bpy.ops.mesh.primitive_cone_add(vertices=8, radius1=(2.2 - i * 0.55) * s, depth=2.6 * s,
                                        location=(x, y, (2.6 + i * 1.4) * s))
        bpy.context.active_object.data.materials.append(m)


def lamp(x, y, night):
    cyl("lamppost", 0.09, 6, (x, y, 3), mat("metal", "#2b2b2b", 0.4, metal=0.6), verts=8)
    box("lamparm", (0.1, 1.2, 0.1), (x, y - 0.6 * (1 if y > 0 else -1), 5.95), mat("metal", "#2b2b2b", 0.4, metal=0.6))
    head = box("lamphead", (0.5, 0.6, 0.25), (x, y - 1.2 * (1 if y > 0 else -1), 5.85),
               mat("lamplit", "#fff2c4", 0.3, "#ffd88a", 25.0 if night else 0.5))
    if night:
        L = bpy.data.lights.new("lamplight", "POINT")
        L.energy = 220
        L.color = (1.0, 0.82, 0.55)
        L.shadow_soft_size = 0.4
        o = bpy.data.objects.new("lamplight", L)
        o.location = (x, y - 1.2 * (1 if y > 0 else -1), 5.4)
        bpy.context.collection.objects.link(o)
    return head


def build_town(cfg):
    rng = random.Random(cfg.get("seed", 7))
    night = cfg.get("time", "dusk") == "night"
    # ground, road, sidewalks
    plane("ground", 400, 400, (0, 0, 0), (0, 0, 0), mat("grass", "#55683a", 0.95))
    box("road", (220, 9, 0.06), (0, 0, 0.03), mat("asphalt", "#2a2b2e", 0.85))
    for s in (1, -1):
        box("sidewalk", (220, 3, 0.2), (0, s * 6, 0.1), mat("concrete", "#9a978f", 0.9))
        box("curb", (220, 0.3, 0.25), (0, s * 4.55, 0.12), mat("curb", "#b4b1a8", 0.8))
    for i in range(-36, 37):
        box("dash", (1.6, 0.18, 0.02), (i * 3, 0.15, 0.065), mat("paint", "#e8c547", 0.6))
        box("dash", (1.6, 0.18, 0.02), (i * 3, -0.15, 0.065), mat("paint", "#e8c547", 0.6))
    for i in range(7):   # crosswalk near the town hall
        box("zebra", (2.4, 0.7, 0.02), (40, -3.6 + i * 1.2, 0.07), mat("white", "#e9e9e6", 0.7))
    # houses both sides
    for i, x in enumerate(range(-90, 35, 14)):
        house(x, 16, -1, rng, night, f"houseN{i}")
        house(x + 6, -16, 1, rng, night, f"houseS{i}")
        tree(x + 7, 10.5, rng)
        if i % 2 == 0:
            tree(x - 1, -10.5, rng, 0.9)
        lamp(x + 3, 8.2, night)
        lamp(x - 4, -8.2, night)
    # town hall at the end of the street (facing -x toward the street)
    th = mat("townhall", "#d8c39a", 0.8)
    box("th_base", (10, 22, 9), (62, 0, 4.5), th, bevel=0.1)
    box("th_steps", (3, 12, 0.6), (56, 0, 0.3), mat("step", "#bdb6a8", 0.8))
    box("th_steps2", (2, 10, 0.6), (56.5, 0, 0.9), mat("step", "#bdb6a8", 0.8))
    for yy in (-4.5, -1.5, 1.5, 4.5):
        cyl("column", 0.5, 7, (56.8, yy, 4.6), mat("column", "#efe9dc", 0.6), verts=16)
    box("th_pediment", (3.6, 12.5, 1.4), (57, 0, 8.8), mat("column", "#efe9dc", 0.6))
    box("th_roof", (11, 23, 0.6), (62, 0, 9.3), mat("roof#3a3a3f", "#3a3a3f", 0.7))
    blob("th_dome", 2.4, (62, 0, 9.8), mat("dome", "#e6e1d6", 0.5), subdiv=3)
    for yy in (-8, -5.6, 5.6, 8):
        box("th_win", (0.15, 1.4, 2.6), (56.95, yy, 4.2),
            mat("winlit", "#ffd27a", 0.4, "#ffc35a", 6.0) if night else mat("win", "#9fb8cc", 0.15, metal=0.2))
    sign = text_texture([cfg.get("town", "Bell Hollow").upper() + " TOWN HALL"], os.path.join(TEX_DIR, "th_sign.png"),
                        w=1400, h=180, bg=(225, 215, 190, 255), fg=(70, 55, 35, 255), border=False)
    plane("th_sign", 10, 1.1, (55.1, 0, 8.8), (math.radians(90), 0, math.radians(-90)), image_mat("th_sign", sign))
    cyl("flagpole", 0.08, 12, (53, 6, 6), mat("metal", "#cfcfcf", 0.3, metal=0.8), verts=8)
    box("flag", (0.05, 2.2, 1.3), (53, 7.15, 11.2), mat("flag", "#2b3f6b", 0.7))
    if night:
        for yy in (-3, 3):
            L = bpy.data.lights.new("thl", "SPOT")
            L.energy = 900
            L.spot_size = math.radians(70)
            L.color = (1, 0.85, 0.65)
            o = bpy.data.objects.new("thl", L)
            o.location = (52, yy, 0.6)
            o.rotation_euler = (math.radians(-70), 0, math.radians(-90))
            bpy.context.collection.objects.link(o)
    # store with awning on the south side near the town hall
    store_col = "#6e3b33"
    box("store", (14, 9, 6), (40, -16, 3), mat("brick", store_col, 0.9), bevel=0.05)
    box("store_glass", (11, 0.15, 2.8), (40, -11.45, 1.9),
        mat("winlit", "#ffd27a", 0.4, "#ffc35a", 6.0) if night else mat("win", "#9fb8cc", 0.15, metal=0.2))
    for i in range(7):
        box("awning", (2, 2.4, 0.15), (34 + i * 2, -10.4, 4.0), mat("awn" + str(i % 2), ["#e8e4da", "#2f6b4a"][i % 2], 0.7),
            rot=(math.radians(-18), 0, 0))
    ss = text_texture([cfg.get("store_name", "HOLLOW HARDWARE")], os.path.join(TEX_DIR, "store_sign.png"),
                      w=1400, h=200, bg=(30, 30, 30, 255), fg=(240, 230, 200, 255), border=False)
    plane("store_sign", 10, 1.4, (40, -11.44, 5.2), (math.radians(90), 0, math.radians(180)), image_mat("store_sign", ss, 0.6 if night else 0))
    # telephone poles along north curb (poster target)
    for x in (-40, 10, 30):
        cyl("pole", 0.22, 11, (x, 5.0, 5.5), mat("pole", "#5b4634", 0.9), verts=10)
        box("crossbar", (0.2, 3, 0.2), (x, 5.0, 10.2), mat("pole", "#5b4634", 0.9))
    # hills + hill house in the distance (+y far)
    hill = mat("hill", "#3f5a3a" if not night else "#2b3a36", 0.95)
    for hx, hy, hr in ((-60, 120, 45), (10, 140, 55), (80, 125, 40), (-20, -150, 60)):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=hr, location=(hx, hy, -hr * 0.55), segments=24, ring_count=12)
        o = bpy.context.active_object
        o.scale = (1.6, 1, 1)
        o.data.materials.append(hill)
    hh = mat("hillhouse", "#c9c9d6", 0.8)
    hz = 140 - 55 * 0.55 + math.sqrt(max(0, 55 ** 2 - 5 ** 2)) - 55   # top of the hill under the house
    hz = 140 * 0 + (-55 * 0.55) + 55 - 0.6
    box("hillhouse", (6, 6, 5), (10, 135, hz + 2.5), hh)
    box("hilltower", (2.4, 2.4, 6), (12, 136, hz + 6), hh)
    box("hillroof", (6.6, 6.6, 0.4), (10, 135, hz + 5.2), mat("roof#2f3a45", "#2f3a45", 0.8))
    for wx, wz in ((8.6, hz + 2.8), (11.4, hz + 2.8), (12, hz + 7.2)):   # always lit: someone is up there
        box("hillwin", (0.9, 0.2, 1.1), (wx, 131.9 if wz < hz + 6 else 134.75, wz), mat("hillwinlit", "#ffd27a", 0.4, "#ffb347", 10.0))
    for _ in range(40):
        px, py = rng.uniform(-120, 120), rng.uniform(40, 100)
        if abs(px - 10) < 18:
            continue
        pine(px, py, rng, rng.uniform(1.2, 2.2))
    for _ in range(25):
        pine(rng.uniform(-120, 120), rng.uniform(-100, -40), rng, rng.uniform(1.2, 2.2))
    # parked cars
    for cx, cy, cc in ((-20, 3.2, "#b83a32"), (18, -3.2, "#2f5c8a"), (-55, -3.2, "#d9d4c8")):
        box("car", (4.2, 1.9, 1.0), (cx, cy, 0.75), mat("car" + cc, cc, 0.3, metal=0.4), bevel=0.2)
        box("cartop", (2.3, 1.7, 0.8), (cx - 0.2, cy, 1.55), mat("glass", "#1c2733", 0.1, metal=0.3), bevel=0.15)
        for wx in (-1.3, 1.3):
            for wy in (-0.95, 0.95):
                cyl("wheel", 0.38, 0.3, (cx + wx, cy + wy, 0.38), mat("tire", "#151515", 0.8), rot=(math.radians(90), 0, 0))


# ------------------------------------------------------------------ characters
def character(cid, look, expr, loc, facing_deg, pose="stand"):
    root = empty(f"char_{cid}", loc)
    skin = mat("skin" + look.get("skin", "#e0b48a"), look.get("skin", "#e0b48a"), 0.6)
    shirt = mat("shirt" + look.get("shirt", "#7a9a2e"), look.get("shirt", "#7a9a2e"), 0.85)
    pants = mat("pants" + look.get("pants", "#3b4a6b"), look.get("pants", "#3b4a6b"), 0.85)
    shoes = mat("shoes", look.get("shoes", "#222222"), 0.6)
    hairm = mat("hair" + look.get("hair", "#6b3a1e"), look.get("hair", "#6b3a1e"), 0.75)
    b = 0.06
    parts = []
    for sx in (-0.5, 0.5):     # legs
        parts.append(box("leg", (1 * U * 0.98, 1 * U, 2 * U), (sx * U, 0, U), pants, b))
        parts.append(box("shoe", (1 * U, 1.15 * U, 0.35 * U), (sx * U, 0.05 * U, 0.17 * U), shoes, b))
    parts.append(box("torso", (2 * U, 1 * U, 2 * U), (0, 0, 3 * U), shirt, b))
    arm_rot = {"stand": 0, "worried": 0.25, "point": 1.4}
    for sx in (-1.5, 1.5):
        rx = math.radians(-80) if (pose == "point" and sx > 0) else 0
        a = box("arm", (1 * U * 0.95, 1 * U * 0.95, 2 * U), (sx * U, 0, 3 * U), shirt, b)
        if rx:
            a.rotation_euler = (rx, 0, 0)
            a.location = (sx * U, -0.8 * U, 3.6 * U)
        parts.append(a)
        parts.append(box("hand", (0.95 * U, 0.95 * U, 0.5 * U),
                         (sx * U, -1.9 * U if rx else 0, 3.6 * U if rx else 1.75 * U), skin, b))
    head = box("head", (1.25 * U, 1.25 * U, 1.25 * U), (0, 0, 4.66 * U), skin, 0.12)
    parts.append(head)
    face_png = face_texture(expr, os.path.join(TEX_DIR, f"face_{cid}_{expr}.png"))
    parts.append(plane("face", 1.15 * U, 1.15 * U, (0, -0.63 * U - 0.005, 4.6 * U), (math.radians(90), 0, 0),
                       image_mat(f"face_{cid}_{expr}", face_png)))
    # hair
    style = look.get("hair_style", "short")
    top = 5.3 * U
    if style == "bald":
        pass
    elif style == "long":
        parts.append(box("hair", (1.4 * U, 1.4 * U, 0.45 * U), (0, 0.05 * U, top), hairm, 0.1))
        parts.append(box("hairback", (1.4 * U, 0.4 * U, 1.6 * U), (0, 0.55 * U, 4.6 * U), hairm, 0.1))
        for sx in (-0.65, 0.65):
            parts.append(box("hairside", (0.25 * U, 1.2 * U, 1.3 * U), (sx * U, 0.1 * U, 4.6 * U), hairm, 0.08))
    elif style == "curly":
        rng = random.Random(cid)
        for _ in range(14):
            parts.append(blob("curl", rng.uniform(0.3, 0.42) * U,
                              (rng.uniform(-0.6, 0.6) * U, rng.uniform(-0.4, 0.7) * U, top + rng.uniform(-0.25, 0.25) * U),
                              hairm, 1))
    elif style == "messy":
        rng = random.Random(cid)
        parts.append(box("hair", (1.4 * U, 1.4 * U, 0.4 * U), (0, 0.05 * U, top), hairm, 0.08))
        for _ in range(9):
            parts.append(box("tuft", (0.5 * U, 0.6 * U, 0.35 * U),
                             (rng.uniform(-0.55, 0.55) * U, rng.uniform(-0.6, 0.5) * U, top + 0.15 * U),
                             hairm, 0.05, rot=(rng.uniform(-0.6, 0.6), rng.uniform(-0.6, 0.6), rng.uniform(0, 3))))
    else:   # short
        parts.append(box("hair", (1.36 * U, 1.36 * U, 0.4 * U), (0, 0.05 * U, top - 0.05 * U), hairm, 0.1))
        parts.append(box("fringe", (1.36 * U, 0.25 * U, 0.3 * U), (0, -0.6 * U, top - 0.3 * U), hairm, 0.06))
    if look.get("hood"):
        parts.append(box("hood", (1.5 * U, 0.5 * U, 0.6 * U), (0, 0.55 * U, 4.05 * U), shirt, 0.15))
    for p in parts:
        p.parent = root
    root.rotation_euler = (0, 0, math.radians(facing_deg))
    return root


# ------------------------------------------------------------------ props
def poster(lines, loc, rot_z, size=(1.2, 1.65), photo=True, name="poster"):
    path = text_texture(lines, os.path.join(TEX_DIR, f"{name}.png"), photo=photo)
    return plane(name, size[0], size[1], loc, (math.radians(90), 0, math.radians(rot_z)), image_mat(name, path))


# ------------------------------------------------------------------ camera
def camera(loc, target, lens=35, dof_target=None, fstop=2.8):
    cam_d = bpy.data.cameras.new("cam")
    cam_d.lens = lens
    cam_d.sensor_width = 36
    cam = bpy.data.objects.new("cam", cam_d)
    bpy.context.collection.objects.link(cam)
    cam.location = loc
    d = Vector(target) - Vector(loc)
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    if dof_target is not None:
        cam_d.dof.use_dof = True
        cam_d.dof.focus_distance = (Vector(dof_target) - Vector(loc)).length
        cam_d.dof.aperture_fstop = fstop
    bpy.context.scene.camera = cam
    return cam


# where characters stand for character shots (in front of a north-side house, on the sidewalk)
SPOTS = {"sidewalk": ((-36, 7.2, 0.2), 0), "porch": ((-35, 10.6, 0.35), 0), "street": ((22, 1.5, 0.07), 20),
         "townhall": ((52, 2, 0.07), 270), "store": ((38, -9.5, 0.2), 180)}


def setup_shot(shot, cfg, rng):
    t = shot["type"]
    chars = cfg.get("characters", {})
    cid = shot.get("character")
    expr = shot.get("expression", "neutral")
    spot = shot.get("spot") or ("street" if t == "medium" else "sidewalk")
    if t in ("closeup", "medium") and cid in chars:
        (x, y, z), face = SPOTS.get(spot, SPOTS["sidewalk"])
        # character faces the camera (camera sits at -y of the character, i.e. character faces -y)
        character(cid, chars[cid], expr, (x, y, z), 0)
        head = Vector((x, y, z + 4.66 * U))
        jitter = rng.uniform(-0.6, 0.6)
        if t == "closeup":
            camera((x + jitter, y - 2.6, z + 4.5 * U), head + Vector((0, 0, 0.05)), lens=50, dof_target=head, fstop=1.8)
        else:
            camera((x + 1.0 + jitter, y - 4.3, z + 1.45), Vector((x, y, z + 1.15)), lens=35, dof_target=head, fstop=2.8)
    elif t == "two_shot":
        ids = [c for c in (shot.get("character"), shot.get("character2")) if c in chars][:2] or list(chars)[:2]
        x, y, z = 22, 1.5, 0.07
        if len(ids) >= 1:
            character(ids[0], chars[ids[0]], expr, (x - 0.95, y, z), 55)
        if len(ids) >= 2:
            character(ids[1], chars[ids[1]], shot.get("expression2", "neutral"), (x + 0.95, y, z), -55)
        camera((x + 0.3, y - 4.6, z + 1.75), Vector((x, y, z + 1.55)), lens=40, dof_target=Vector((x, y, 1.6)), fstop=3.2)
    elif t == "poster":
        lines = [l.strip() for l in (shot.get("prop_text") or "MISSING|LAST SEEN TONIGHT").split("|") if l.strip()]
        px = 10
        poster(lines, (px, 4.77, 2.2), 0, photo="MISSING" in lines[0].upper(), name=f"poster_{shot['id']}")
        camera((px + rng.uniform(-0.4, 0.4), 4.77 - 2.4, 2.25), Vector((px, 4.77, 2.2)), lens=45,
               dof_target=Vector((px, 4.77, 2.2)), fstop=2.2)
    elif t == "aerial":
        camera((-70, -35, 34), Vector((-10, 0, 0)), lens=28)
    elif t == "town_hall":
        camera((36, -7, 2.2), Vector((58, 0, 6)), lens=30)
    elif t == "store":
        camera((40, 9, 2.4), Vector((40, -12, 4.2)), lens=26)
    elif t == "house":
        camera((-32 + rng.uniform(-2, 2), 2.0, 1.8), Vector((-36, 16, 4)), lens=30)
    elif t == "hill_house":
        camera((10, 30, 6), Vector((10, 135, 28)), lens=75)
    else:  # wide_street
        camera((-75, rng.uniform(-1.5, 1.5), 2.0), Vector((40, 0, 3.5)), lens=32)
    # extra posters on the poles for flavour, if the story has one
    if cfg.get("poster_text") and t != "poster":
        lines = [l.strip() for l in cfg["poster_text"].split("|") if l.strip()]
        poster(lines, (10, 4.77, 2.2), 0, photo="MISSING" in lines[0].upper(), name="poster_bg")


def render_all(cfg, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(TEX_DIR, exist_ok=True)
    rng = random.Random(cfg.get("seed", 7))
    sc = reset()
    world(cfg.get("time", "dusk"))
    lights(cfg.get("time", "dusk"))
    build_town(cfg)
    base = set(bpy.data.objects.keys())
    for shot in cfg["shots"]:
        out = os.path.join(out_dir, shot["id"] + ".png")
        if os.path.exists(out):
            continue
        setup_shot(shot, cfg, rng)
        sc.render.filepath = out
        bpy.ops.render.render(write_still=True)
        print("[town3d] rendered", shot["id"], shot["type"], flush=True)
        # remove this shot's characters, props and camera
        extra = [bpy.data.objects[n] for n in bpy.data.objects.keys() if n not in base]
        for o in extra:
            bpy.data.objects.remove(o, do_unlink=True)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    with open(args[0], encoding="utf-8") as f:
        cfg = json.load(f)
    render_all(cfg, args[1])
