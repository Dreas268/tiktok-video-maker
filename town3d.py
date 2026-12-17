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
RES_X, RES_Y = int(os.environ.get("RES_X", 1080)), int(os.environ.get("RES_Y", 1920))
SAMPLES = int(os.environ.get("SAMPLES", 32))
TIME = "dusk"
U = 0.4                      # one "stud" in metres

# ------------------------------------------------------------------ helpers
def hex_rgb(h, a=1.0):
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return (*lin, a)


_mats = {}


def mat(name, color="#808080", rough=0.7, emit=None, strength=0.0, metal=0.0, detail="noise"):
    """detail: None | noise | grass | asphalt | siding | brick | tiles | wood"""
    if name.startswith(("win", "lamp", "glass", "paint", "white")) or emit:
        detail = None
    key = (name, color, rough, emit, strength, detail)
    if key in _mats:
        return _mats[key]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    base = hex_rgb(color)
    b.inputs["Base Color"].default_value = base
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = hex_rgb(emit)
        b.inputs["Emission Strength"].default_value = strength
    if detail:
        try:
            _add_detail(nt, b, base, detail)
        except Exception as ex:  # noqa  (never let a texture break the render)
            print("[town3d] detail skipped:", detail, ex)
    _mats[key] = m
    return m


def _add_detail(nt, b, base, detail):
    L = nt.links.new
    tc = nt.nodes.new("ShaderNodeTexCoord")
    dark = tuple(c * 0.62 for c in base[:3]) + (1,)
    light = tuple(min(1, c * 1.18) for c in base[:3]) + (1,)
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = {"grass": 0.9, "asphalt": 3.0}.get(detail, 1.6)
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Roughness"].default_value = 0.6
    L(tc.outputs["Object"], noise.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = dark
    ramp.color_ramp.elements[0].position = 0.3
    ramp.color_ramp.elements[1].color = light
    ramp.color_ramp.elements[1].position = 0.7
    L(noise.outputs["Fac"], ramp.inputs["Fac"])
    mix = nt.nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    mix.inputs["Fac"].default_value = {"grass": 0.75, "asphalt": 0.5, "noise": 0.3}.get(detail, 0.35)
    mix.inputs["Color1"].default_value = base
    L(ramp.outputs["Color"], mix.inputs["Color2"])
    color_out = mix.outputs["Color"]
    height = noise.outputs["Fac"]
    strength = {"grass": 0.35, "asphalt": 0.25}.get(detail, 0.08)
    if detail in ("siding", "wood"):
        wave = nt.nodes.new("ShaderNodeTexWave")
        wave.wave_type = "BANDS"
        wave.bands_direction = "Z" if detail == "siding" else "X"
        wave.wave_profile = "SAW"
        wave.inputs["Scale"].default_value = 2.2 if detail == "siding" else 6.0
        wave.inputs["Distortion"].default_value = 0.0 if detail == "siding" else 2.0
        L(tc.outputs["Object"], wave.inputs["Vector"])
        m2 = nt.nodes.new("ShaderNodeMixRGB")
        m2.blend_type = "MULTIPLY"
        m2.inputs["Fac"].default_value = 0.25
        L(color_out, m2.inputs["Color1"])
        L(wave.outputs["Color"], m2.inputs["Color2"])
        color_out = m2.outputs["Color"]
        height = wave.outputs["Fac"]
        strength = 0.25
    if detail in ("brick", "tiles"):
        br = nt.nodes.new("ShaderNodeTexBrick")
        br.inputs["Color1"].default_value = base
        br.inputs["Color2"].default_value = light
        br.inputs["Mortar"].default_value = (0.75, 0.73, 0.7, 1) if detail == "brick" else tuple(c * 0.55 for c in base[:3]) + (1,)
        br.inputs["Scale"].default_value = 3.0 if detail == "brick" else 0.6
        br.inputs["Mortar Size"].default_value = 0.02 if detail == "brick" else 0.01
        if detail == "tiles":
            br.offset = 0.0
            br.inputs["Row Height"].default_value = 0.5
            br.inputs["Brick Width"].default_value = 0.5
        L(tc.outputs["Object"], br.inputs["Vector"])
        m3 = nt.nodes.new("ShaderNodeMixRGB")
        m3.inputs["Fac"].default_value = 0.85
        L(color_out, m3.inputs["Color1"])
        L(br.outputs["Color"], m3.inputs["Color2"])
        color_out = m3.outputs["Color"]
        height = br.outputs["Fac"]
        strength = 0.3
    L(color_out, b.inputs["Base Color"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = 0.05
    L(height, bump.inputs["Height"])
    L(bump.outputs["Normal"], b.inputs["Normal"])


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


def face_texture(expr, path, eye="#3b2414", lashes=False):
    S = 512
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    black = (28, 20, 18, 255)
    iris = tuple(int(eye.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
    ey, ex1, ex2 = 232, 168, 344
    big = expr in ("shocked", "scared")
    rw, rh = (44, 54) if big else (40, 46)
    brow = {"neutral": (0, 0), "shocked": (-26, 0), "scared": (-18, 12), "worried": (-8, 16),
            "angry": (8, -18), "happy": (-8, 0), "sad": (-4, 14), "suspicious": (6, -10), "blink": (0, 0)}
    lift, tilt = brow.get(expr, (0, 0))
    # soft cheeks
    for cx in (ex1 - 20, ex2 + 20):
        d.ellipse([cx - 34, 300, cx + 34, 330], fill=(230, 120, 110, 70))
    for cx, sgn in ((ex1, 1), (ex2, -1)):
        if expr in ("blink", "happy"):
            d.arc([cx - rw, ey - rh + 18, cx + rw, ey + rh + 18], 200, 340, fill=black, width=12)
        else:
            d.ellipse([cx - rw, ey - rh, cx + rw, ey + rh], fill=(250, 248, 242, 255), outline=black, width=6)
            ir = 22 if big else 26
            ox = 0 if expr != "suspicious" else -10 * sgn
            d.ellipse([cx - ir + ox, ey - ir + 4, cx + ir + ox, ey + ir + 4], fill=iris)
            pr = 11 if big else 13
            d.ellipse([cx - pr + ox, ey - pr + 4, cx + pr + ox, ey + pr + 4], fill=black)
            d.ellipse([cx - 14 + ox, ey - 12, cx - 3 + ox, ey - 1], fill=(255, 255, 255, 255))
            if expr in ("suspicious", "angry", "sad", "worried"):     # heavy upper lid
                lid = {"suspicious": 30, "angry": 22, "sad": 18, "worried": 12}[expr]
                d.rectangle([cx - rw - 2, ey - rh - 2, cx + rw + 2, ey - rh + lid], fill=(0, 0, 0, 0))
                d.line([cx - rw, ey - rh + lid, cx + rw, ey - rh + lid + (6 * sgn if expr == "angry" else 0)], fill=black, width=8)
            if lashes:
                d.line([cx + sgn * -rw, ey - rh + 12, cx + sgn * -(rw + 14), ey - rh], fill=black, width=7)
        by = ey - 82 + lift
        d.line([cx - 46, by + tilt * sgn, cx + 46, by - tilt * sgn], fill=black, width=15)
    my = 368
    if expr in ("shocked", "scared"):
        d.ellipse([228, my - 34, 284, my + 42], fill=black)
        d.rectangle([238, my - 30, 274, my - 18], fill=(250, 250, 250, 255))
    elif expr == "happy":
        d.chord([194, my - 44, 318, my + 44], 0, 180, fill=black)
        d.chord([214, my - 4, 298, my + 20], 0, 180, fill=(250, 250, 250, 255))
    elif expr in ("sad", "worried"):
        d.arc([206, my, 306, my + 60], 200, 340, fill=black, width=12)
    elif expr == "angry":
        d.line([206, my + 12, 306, my], fill=black, width=14)
    elif expr == "suspicious":
        d.line([216, my + 6, 296, my - 6], fill=black, width=12)
    else:
        d.arc([216, my - 30, 296, my + 10], 30, 150, fill=black, width=11)
    im.save(path)
    return path


def shirt_texture(look, path):
    """Front of the torso: collar, hoodie pocket, jacket, buttons..."""
    W_, H_ = 400, 400
    sh = tuple(int(look.get("shirt", "#777777").lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    im = Image.new("RGBA", (W_, H_), sh + (255,))
    d = ImageDraw.Draw(im)
    darker = tuple(int(c * 0.7) for c in sh) + (255,)
    outfit = look.get("outfit", "tshirt")
    inner = tuple(int(look.get("inner", "#e8e4da").lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
    if outfit == "hoodie":
        d.polygon([(120, 0), (200, 70), (280, 0)], fill=darker)
        d.line([(170, 40), (165, 170)], fill=(235, 235, 230, 255), width=8)
        d.line([(230, 40), (235, 170)], fill=(235, 235, 230, 255), width=8)
        d.rounded_rectangle([90, 230, 310, 340], 30, fill=darker)
    elif outfit == "jacket":
        d.polygon([(150, 0), (250, 0), (230, 400), (170, 400)], fill=inner)
        d.line([(150, 0), (170, 400)], fill=darker, width=10)
        d.line([(250, 0), (230, 400)], fill=darker, width=10)
        d.polygon([(110, 0), (165, 110), (150, 0)], fill=darker)
        d.polygon([(290, 0), (235, 110), (250, 0)], fill=darker)
    elif outfit == "uniform":
        d.polygon([(140, 0), (200, 60), (260, 0)], fill=darker)
        for y in range(80, 400, 70):
            d.ellipse([192, y, 208, y + 16], fill=(230, 210, 120, 255))
        d.rectangle([250, 110, 320, 170], outline=darker, width=6)
        d.polygon([(270, 120), (300, 120), (285, 150)], fill=(230, 200, 90, 255))
    elif outfit == "sweater":
        d.ellipse([140, -40, 260, 50], fill=darker)
        for y in range(120, 400, 60):
            d.line([(0, y), (400, y)], fill=darker, width=10)
    else:  # tshirt
        d.ellipse([140, -50, 260, 40], fill=darker)
    d.rectangle([0, 370, 400, 400], fill=(40, 35, 30, 255))      # belt line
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
    sc.view_settings.exposure = {"dusk": 0.3, "night": 0.6, "day": -0.15}.get(TIME, 0.2)
    return sc


def compositor(sc, time):
    """Glow around lights + soft distance fog, done after rendering (cheap)."""
    try:
        sc.view_layers[0].use_pass_mist = True
        sc.world.mist_settings.start = 45 if time == "day" else 25
        sc.world.mist_settings.depth = 230 if time == "day" else 180
        sc.world.mist_settings.falloff = "QUADRATIC"
        sc.use_nodes = True
        nt = sc.node_tree
        for n in list(nt.nodes):
            nt.nodes.remove(n)
        rl = nt.nodes.new("CompositorNodeRLayers")
        fog = nt.nodes.new("CompositorNodeMixRGB")
        fog.blend_type = "MIX"
        fog.inputs[2].default_value = {"dusk": (0.95, 0.62, 0.48, 1), "night": (0.08, 0.11, 0.2, 1),
                                       "day": (0.75, 0.82, 0.92, 1)}.get(time, (0.9, 0.6, 0.5, 1))
        mul = nt.nodes.new("CompositorNodeMath")
        mul.operation = "MULTIPLY"
        mul.inputs[1].default_value = {"day": 0.15, "dusk": 0.3, "night": 0.45}.get(time, 0.3)
        nt.links.new(rl.outputs["Mist"], mul.inputs[0])
        nt.links.new(mul.outputs[0], fog.inputs[0])
        nt.links.new(rl.outputs["Image"], fog.inputs[1])
        glare = nt.nodes.new("CompositorNodeGlare")
        glare.glare_type = "FOG_GLOW"
        glare.quality = "MEDIUM"
        glare.threshold = {"day": 3.0, "dusk": 1.6, "night": 0.8}.get(time, 1.5)
        glare.size = 8
        glare.mix = {"day": -0.85, "dusk": -0.7, "night": -0.55}.get(time, -0.7)
        nt.links.new(fog.outputs[0], glare.inputs[0])
        cb = nt.nodes.new("CompositorNodeColorBalance")     # warm highlights, cool shadows
        cb.correction_method = "LIFT_GAMMA_GAIN"
        cb.lift = (0.97, 0.99, 1.04)
        cb.gain = (1.04, 1.0, 0.95)
        nt.links.new(glare.outputs[0], cb.inputs[1])
        hs = nt.nodes.new("CompositorNodeHueSat")           # punchy toy-town colours
        try:
            hs.inputs["Saturation"].default_value = {"day": 1.35, "dusk": 1.15, "night": 1.05}.get(time, 1.15)
            hs.inputs["Value"].default_value = 1.0
        except Exception:  # noqa
            pass
        nt.links.new(cb.outputs[0], hs.inputs["Image"] if "Image" in hs.inputs else hs.inputs[1])
        bc = nt.nodes.new("CompositorNodeBrightContrast")
        try:
            bc.inputs["Contrast"].default_value = 12 if time == "day" else 6
        except Exception:  # noqa
            pass
        nt.links.new(hs.outputs[0], bc.inputs["Image"] if "Image" in bc.inputs else bc.inputs[0])
        out = nt.nodes.new("CompositorNodeComposite")
        nt.links.new(bc.outputs[0], out.inputs[0])
    except Exception as ex:  # noqa
        print("[town3d] compositor skipped:", ex)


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
        sun.energy = 4.0
        sun.color = (1.0, 0.95, 0.86)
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
HOUSE_COLORS = ["#5b86c4", "#c4664a", "#e6cf8f", "#6fae6a", "#a77cc9", "#f2ede2", "#4fa3b5", "#d9574a", "#f0a3b8"]
ROOF_COLORS = ["#3a3a3f", "#5a3b2e", "#2f3a45", "#4a4a4a"]


def house(x, y, face, rng, night, name="house"):
    """face = +1: front faces +y, -1: front faces -y"""
    w, d, h = rng.uniform(8, 11), rng.uniform(7, 9), rng.uniform(5, 6.5)
    col = rng.choice(HOUSE_COLORS)
    body = box(f"{name}_body", (w, d, h), (x, y, h / 2), mat("wall" + col, col, 0.85, detail="siding"), bevel=0.05)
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
    porch = mat("porch", "#7b5a3c", 0.8, detail="wood")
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
    plane("ground", 400, 400, (0, 0, 0), (0, 0, 0), mat("grass", "#5f9a3a" if TIME == "day" else "#55683a", 0.95, detail="grass"))
    box("road", (220, 9, 0.06), (0, 0, 0.03), mat("asphalt", "#34353a", 0.85, detail="asphalt"))
    for s in (1, -1):
        box("sidewalk", (220, 3, 0.2), (0, s * 6, 0.1), mat("concrete", "#a3a098", 0.9, detail="tiles"))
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
    for i, x in enumerate(range(-88, 35, 14)):
        for sy, yy in ((1, 7.6), (-1, -7.6)):
            box("mailpost", (0.12, 0.12, 1.1), (x + 2, yy, 0.75), mat("pole", "#5b4634", 0.9))
            box("mailbox", (0.5, 0.35, 0.35), (x + 2, yy, 1.35), mat("mailbox", rng.choice(["#2f4f7a", "#7a2f2f", "#2e2e2e"]), 0.4, metal=0.5), bevel=0.08)
        for bx in (-3.5, 3.5):
            blob("bush", rng.uniform(0.7, 1.1), (x + bx, 11.4, 0.5), mat("bush", "#3f5f2e", 0.9), subdiv=2)
            blob("bush", rng.uniform(0.7, 1.1), (x + 6 + bx, -11.4, 0.5), mat("bush", "#3f5f2e", 0.9), subdiv=2)
        if i % 3 == 0:
            cyl("hydrant", 0.22, 0.8, (x + 5, 5.0, 0.6), mat("hydrant", "#b8322a", 0.4), verts=12)
            blob("hydrantcap", 0.24, (x + 5, 5.0, 1.0), mat("hydrant", "#b8322a", 0.4), subdiv=2)
        if i % 3 == 1:
            cyl("trashcan", 0.35, 1.0, (x - 2, -5.2, 0.7), mat("trash", "#3d4a3d", 0.5, metal=0.3), verts=12)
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
    box("store", (14, 9, 6), (40, -16, 3), mat("brick", store_col, 0.9, detail="brick"), bevel=0.05)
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
    head = box("head", (1.25 * U, 1.25 * U, 1.25 * U), (0, 0, 4.66 * U), skin, 0.18)
    parts.append(head)
    parts.append(box("neck", (0.6 * U, 0.6 * U, 0.3 * U), (0, 0, 4.05 * U), skin, 0.05))
    shirt_png = shirt_texture(look, os.path.join(TEX_DIR, f"shirt_{cid}.png"))
    parts.append(plane("shirtfront", 2 * U * 0.98, 2 * U * 0.98, (0, -0.5 * U - 0.004, 3 * U), (math.radians(90), 0, 0),
                       image_mat(f"shirt_{cid}", shirt_png)))
    face_png = face_texture(expr, os.path.join(TEX_DIR, f"face_{cid}_{expr}.png"), look.get("eyes", "#3b2414"),
                            look.get("hair_style") in ("long", "curly"))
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


def area_light(name, loc, target, energy, size, color=(1, 1, 1)):
    L = bpy.data.lights.new(name, "AREA")
    L.energy = energy
    L.size = size
    L.color = color
    o = bpy.data.objects.new(name, L)
    bpy.context.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    return o


def portrait_lights(x, y, z, warm=True):
    head = (x, y, z + 4.6 * U)
    area_light("key", (x - 1.6, y - 2.2, z + 2.6), head, 180, 1.6, (1.0, 0.9, 0.8) if warm else (0.85, 0.9, 1.0))
    area_light("rim", (x + 1.4, y + 1.8, z + 2.8), head, 260, 1.0, (1.0, 0.75, 0.5) if warm else (0.6, 0.75, 1.0))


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
        portrait_lights(x, y, z, cfg.get("time") != "night")
        head = Vector((x, y, z + 4.66 * U))
        jitter = rng.uniform(-0.6, 0.6)
        if t == "closeup":
            camera((x + jitter, y - 2.6, z + 4.5 * U), head + Vector((0, 0, 0.05)), lens=50, dof_target=head, fstop=1.8)
        else:
            low = rng.random() < 0.5
            camera((x + 1.0 + jitter, y - 4.0, z + (0.6 if low else 1.45)), Vector((x, y, z + (1.5 if low else 1.15))),
                   lens=32, dof_target=head, fstop=2.8)
    elif t == "two_shot":
        ids = [c for c in (shot.get("character"), shot.get("character2")) if c in chars][:2] or list(chars)[:2]
        x, y, z = 22, 1.5, 0.07
        if len(ids) >= 1:
            character(ids[0], chars[ids[0]], expr, (x - 0.95, y, z), 55)
        if len(ids) >= 2:
            character(ids[1], chars[ids[1]], shot.get("expression2", "neutral"), (x + 0.95, y, z), -55)
        portrait_lights(x, y, z, cfg.get("time") != "night")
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
    global TIME
    TIME = cfg.get("time", "dusk")
    rng = random.Random(cfg.get("seed", 7))
    sc = reset()
    world(cfg.get("time", "dusk"))
    lights(cfg.get("time", "dusk"))
    build_town(cfg)
    compositor(sc, cfg.get("time", "dusk"))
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
