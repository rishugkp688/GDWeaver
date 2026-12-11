"""Build ARCANE ASCENT, a low-poly 3D platformer with magic spells, with the godot_sdk
authoring API.

    python examples/arcane_ascent/build.py /path/to/new_folder

One level: the Sky Isles at golden hour. A young mage climbs from a meadow island over
rising stones, a ruined isle, a sky lake, windy cliffs, a moving platform and an updraft to
an old tower, and spirals up it to the Dawn Crystal. Three spells, learned on the way:
Firebolt (lights braziers, burns slimes and sentinels), Frost (freezes the lake into ice
rafts and enemies into blocks) and Wind Dash (an air dash across the widest chasm). Double
jump, coyote time, crumbling stones, gems to collect, checkpoints, hearts, a main menu,
settings, pause and a summit screen with your time.

The islands, rocks, clouds and crystals are generated with numpy (islands.py) and saved as
ordinary Godot meshes; the gameplay is native GDScript in gd/. The build checks the layout
itself: every gap on the route must be jumpable with the moves the player has at that
point. Test hooks: `-- --autopilot` (plays itself along a route of markers), `--god`,
`--checkpoint=N`, `--capture=<dir>` (screenshots, needs a window).
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

import godot_sdk as gd
from godot_sdk import geometry as geo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import islands as isl  # noqa: E402

GD = HERE / "gd"
TAU = math.tau
ACCENT = "#a78bfa"
GOLD = "#ffd166"
TEXT = "#f5f3ff"

# --- palette: flat-shaded ShaderMaterials, saved once and shared ----------------------------
# name: (albedo, roughness, emission, emission energy, rim)
PALETTE = {
    "terrain": ("#ffffff", 0.95), "white": ("#ffffff", 0.9), "stone": ("#9a96a6", 0.95),
    "stone_dark": ("#5f5a6e", 0.95), "stone_light": ("#c9c3cf", 0.9), "moss": ("#6f9a4a", 1.0),
    "wood": ("#7a5234", 0.9), "wood_dark": ("#4e3322", 0.9), "bark": ("#5d4030", 1.0),
    "pine": ("#2f6b4a", 1.0), "leaf": ("#6aa84f", 1.0), "roof": ("#6b3f7a", 0.9),
    "gold": ("#e8b94a", 0.4, "#f0b030", 0.3), "metal": ("#4a4a55", 0.5),
    "robe": ("#4b3a9c", 0.9, None, 0.0, 0.25), "robe_dark": ("#2f2566", 0.9), "skin": ("#f1c9a5", 0.8),
    "hat": ("#3b2d82", 0.9, None, 0.0, 0.25), "eye": ("#1a1420", 0.5), "scarf": ("#e0533d", 0.9),
    "boot": ("#3a2a22", 0.9), "staff": ("#8a5a32", 0.8), "cloud": ("#ffffff", 1.0, "#ffe9f2", 0.18),
    "ice": ("#bfeaff", 0.15, "#7fd3ff", 0.25, 0.5), "slime": ("#ffffff", 0.35, None, 0.0, 0.6),
    "slime_eye": ("#ffffff", 0.5), "pupil": ("#141018", 0.5), "sentinel": ("#8d86a3", 0.9),
    "coal": ("#2a1d1a", 1.0, "#ff5a1a", 0.6), "book": ("#ffffff", 0.7), "paper": ("#f3ead2", 0.9),
    "heart": ("#ff4d6a", 0.5, "#ff2a4a", 0.6, 0.4), "sign": ("#8a6a44", 0.9),
    "sand": ("#e2d3a0", 1.0), "flower": ("#ffffff", 0.9),
}
M: dict = {}          # name -> saved material
SH: dict = {}         # name -> saved shader


def C(color: str, a: float | None = None):
    c = gd.Color(color)
    return c if a is None else gd.Color(c.r, c.g, c.b, a)


def rgba(r, g, b, a=1.0):
    return gd.Color(r, g, b, a)


def read(name: str) -> str:
    return (GD / name).read_text()


# --- mesh and body helpers ------------------------------------------------------------------

def part(parent, name, mesh, pos=(0, 0, 0), rot=(0, 0, 0), scale=None, shadow=True):
    kw = dict(name=name, mesh=mesh, position=pos, rotation=rot)
    if scale is not None:
        kw["scale"] = scale
    if not shadow:
        kw["cast_shadow"] = 0
    return parent.add(gd.MeshInstance3D(**kw))


def box(parent, name, size, pos, m, rot=(0, 0, 0), **kw):
    return part(parent, name, gd.BoxMesh(size=size, material=M[m]), pos, rot, **kw)


def cyl(parent, name, r, h, pos, m, rot=(0, 0, 0), seg=8, top=None, **kw):
    mesh = gd.CylinderMesh(top_radius=r if top is None else top, bottom_radius=r, height=h,
                           radial_segments=seg, rings=1, material=M[m])
    return part(parent, name, mesh, pos, rot, **kw)


def ball(parent, name, r, pos, m, seg=8, rings=5, **kw):
    mesh = gd.SphereMesh(radius=r, height=r * 2, radial_segments=seg, rings=rings, material=M[m])
    return part(parent, name, mesh, pos, **kw)


def col(body, shape, pos=(0, 0, 0), rot=(0, 0, 0), name=None):
    kw = dict(shape=shape, position=pos, rotation=rot)
    if name:
        kw["name"] = name
    return body.add(gd.CollisionShape3D(**kw))


def tri_mesh(verts, colors, m="terrain"):
    return geo.array_mesh(verts, None, normals="flat", colors=colors, material=M[m])


def faces(verts) -> gd.ConcavePolygonShape3D:
    return gd.ConcavePolygonShape3D(data=gd.PackedVector3Array(np.asarray(verts, dtype=np.float32)))


# --- UI helpers (as in HOLLOW CREEK) --------------------------------------------------------

def ui(parent, node, unique=False, **props):
    n = parent.add(node)
    if unique:
        n.unique_name_in_owner = True
    for k, v in props.items():
        setattr(n, k, v)
    return n


def label(parent, text, size=20, color=None, unique_name=None, align=0, outline=0, font=None, **props):
    lb = gd.Label(name=unique_name or props.pop("name", "Label"), text=text, horizontal_alignment=align)
    n = ui(parent, lb, unique=unique_name is not None, **props)
    n.add_theme_font_size_override("font_size", size)
    if color is not None:
        n.add_theme_color_override("font_color", color)
    if outline:
        n.add_theme_constant_override("outline_size", outline)
        n.add_theme_color_override("font_outline_color", rgba(0.05, 0.02, 0.12, 0.8))
    if font is not None:
        n.add_theme_font_override("font", font)
    return n


def button(parent, text, unique_name, width=340, height=56, align=0):
    b = ui(parent, gd.Button(name=unique_name, text=text, alignment=align), unique=True)
    b.custom_minimum_size = (width, height)
    return b


def full(node):
    node.set_anchors_and_offsets_preset(gd.Control.PRESET_FULL_RECT)
    return node


def vbox(parent, name, sep=10, unique=False, align=0):
    v = ui(parent, gd.VBoxContainer(name=name, alignment=align), unique=unique)
    v.add_theme_constant_override("separation", sep)
    return v


def hbox(parent, name, sep=10, unique=False, align=0):
    h = ui(parent, gd.HBoxContainer(name=name, alignment=align), unique=unique)
    h.add_theme_constant_override("separation", sep)
    return h


def sbf(bg, radius=4, margins=(20, 12, 20, 12), border=None, widths=(0, 0, 0, 0), shadow=0, draw_center=True):
    sb = gd.StyleBoxFlat(bg_color=bg, draw_center=draw_center,
                         corner_radius_top_left=radius, corner_radius_top_right=radius,
                         corner_radius_bottom_left=radius, corner_radius_bottom_right=radius,
                         content_margin_left=margins[0], content_margin_top=margins[1],
                         content_margin_right=margins[2], content_margin_bottom=margins[3])
    if border is not None:
        sb.border_color = border
        sb.border_width_left, sb.border_width_top, sb.border_width_right, sb.border_width_bottom = widths
    if shadow:
        sb.shadow_color = rgba(0.02, 0.0, 0.08, 0.5)
        sb.shadow_size = shadow
    return sb


# --- the level layout -----------------------------------------------------------------------
# Islands: name -> (centre x, top y, centre z, radius x, radius z, depth, wobble, kind)
# kind: "main" (walkable island), "stone" (stepping stone), "rise:<key>:<delay>" (a stepping
# stone that rises when <key> opens), "basin" (under the lake, visual only).
WATER_Y = 3.0
LAKE = (0.0, -70.0, 7.0, 12.5)            # x, z, rx, rz
TOWER = (0.0, 18.0, -149.0, 3.2, 13.0)     # x, base y, z, radius, height
SPIRAL_R = 5.6
SPIRAL_STEP = 1.3
SPIRAL_COUNT = 9
SPIRAL_ANGLE = math.radians(52)
CRUMBLE = {3, 5, 7}
MOVER = dict(home=(0.0, 4.0, -103.0), offset=(0.0, 0.0, -6.0), period=4.0, size=(3.6, 0.6, 3.6))

ISLANDS = {
    "Meadow": (0, 0.0, 0, 13, 12, 14, 0.06, "main"),
    "Stone1": (0, 0.5, -17, 2.6, 2.6, 4, 0.05, "rise:gate1:0.0"),
    "Stone2": (4.5, 1.2, -23.5, 2.4, 2.4, 4, 0.05, "rise:gate1:0.25"),
    "Stone3": (1, 2.0, -30, 2.4, 2.4, 4, 0.05, "rise:gate1:0.5"),
    "Stone4": (-3.5, 2.8, -36, 2.6, 2.6, 4, 0.05, "rise:gate1:0.75"),
    "Ruins": (0, 3.5, -49, 10, 9, 12, 0.05, "main"),
    "Basin": (LAKE[0], WATER_Y - 0.7, LAKE[1], LAKE[2], LAKE[3], 9, 0.03, "basin"),
    "Cliffs": (0, 3.5, -91, 9, 8.5, 12, 0.05, "main"),
    "Vent": (0, 5.5, -126.5, 6, 6, 9, 0.05, "main"),
    "Sanctum": (0, 18.0, -146, 11, 10, 16, 0.05, "main"),
}
FLOES = [(0.0, z) for z in (-62.5, -68.0, -73.5, -79.0)]
UPDRAFT = (0.0, 5.5, -131.0, 1.7, 15.0)     # x, base y, z, radius, lift height


def spiral_platforms():
    """(x, top y, z, yaw) of the stones that spiral up the tower, bottom first."""
    tx, ty, tz = TOWER[0], TOWER[1], TOWER[2]
    out = []
    for k in range(SPIRAL_COUNT):
        a = k * SPIRAL_ANGLE
        out.append((tx + math.sin(a) * SPIRAL_R, ty + SPIRAL_STEP * (k + 1), tz + math.cos(a) * SPIRAL_R, a))
    return out


# Physics of the mage (must match player.gd): used to check that every gap is jumpable.
RUN, JUMP, DJUMP, G, FALL_MULT, AIR_ACCEL = 7.5, 10.5, 9.5, 28.0, 1.3, 32.0
# A dash: 0.18 s at 20 m/s, then air control slows it back to running speed.
DASH_BONUS = 0.18 * (20.0 - RUN) + (20.0 - RUN) ** 2 / (2 * AIR_ACCEL)


def reach(rise: float, double: bool, dash: bool) -> float:
    """Horizontal distance covered by a running jump that lands `rise` metres higher."""
    t_up = JUMP / G
    h = JUMP * JUMP / (2 * G)
    t = t_up
    if double:
        t += DJUMP / G
        h += DJUMP * DJUMP / (2 * G)
    drop = h - rise
    if drop < 0:
        return 0.0
    t += math.sqrt(2 * drop / (G * FALL_MULT))
    return t * RUN + (DASH_BONUS if dash else 0.0)


# --- the build ------------------------------------------------------------------------------

def build(path: str | Path, godot: str | None = None) -> Path:
    rng = np.random.default_rng(11)
    with gd.open_project(path, create=True, name="Arcane Ascent", godot=godot) as project:
        project.scripts.create("res://scripts/game_state.gd", read("game_state.gd"))
        project.settings["autoload/Game"] = "*res://scripts/game_state.gd"
        project.restart()       # scripts below use the Game autoload
        _settings(project)
        _materials(project)
        fonts = _theme(project)
        project.scripts.create("res://scripts/flash.gd", read("flash.gd"))
        _fx(project)
        _spells(project)
        _player(project)
        _enemies(project)
        _props(project)
        outlines = _world(project, rng)
        _ui_scenes(project, fonts)
        _level(project, outlines)
        _menu(project, fonts)
    return Path(path)


def key(code: int):
    return gd.InputEventKey(physical_keycode=code)


def mouse(button_index: int):
    return gd.InputEventMouseButton(button_index=button_index)


def joy_button(i: int):
    return gd.InputEventJoypadButton(button_index=i)


def joy_axis(axis: int, value: float):
    return gd.InputEventJoypadMotion(axis=axis, axis_value=value)


def _settings(project) -> None:
    actions = {
        "move_forward": [key(gd.KEY_W), key(gd.KEY_UP), joy_axis(1, -1.0)],
        "move_back": [key(gd.KEY_S), key(gd.KEY_DOWN), joy_axis(1, 1.0)],
        "move_left": [key(gd.KEY_A), key(gd.KEY_LEFT), joy_axis(0, -1.0)],
        "move_right": [key(gd.KEY_D), key(gd.KEY_RIGHT), joy_axis(0, 1.0)],
        "look_left": [joy_axis(2, -1.0)], "look_right": [joy_axis(2, 1.0)],
        "look_up": [joy_axis(3, -1.0)], "look_down": [joy_axis(3, 1.0)],
        "jump": [key(gd.KEY_SPACE), joy_button(0)],
        "cast_fire": [mouse(gd.MOUSE_BUTTON_LEFT), key(gd.KEY_J), joy_axis(5, 1.0)],
        "cast_frost": [mouse(gd.MOUSE_BUTTON_RIGHT), key(gd.KEY_K), joy_axis(4, 1.0)],
        "dash": [key(gd.KEY_SHIFT), key(gd.KEY_L), joy_button(1)],
        "pause": [key(gd.KEY_ESCAPE), key(gd.KEY_P), joy_button(6)],
    }
    project.settings.update({
        "application/config/description": "A low-poly magic platformer. Climb the Sky Isles to the Dawn Crystal.",
        "display/window/size/viewport_width": 1280,
        "display/window/size/viewport_height": 720,
        "display/window/size/window_width_override": 1600,
        "display/window/size/window_height_override": 900,
        "display/window/stretch/mode": "canvas_items",
        "display/window/stretch/aspect": "expand",
        "physics/3d/physics_engine": "Jolt Physics",
        "physics/common/physics_ticks_per_second": 120,
        "rendering/anti_aliasing/quality/msaa_3d": 2,
        "layer_names/3d_physics/layer_1": "world",
        "layer_names/3d_physics/layer_2": "player",
        "layer_names/3d_physics/layer_3": "enemies",
        "layer_names/3d_physics/layer_4": "water",
        **{f"input/{name}": {"deadzone": 0.25 if name.startswith(("move", "look")) else 0.5, "events": events}
           for name, events in actions.items()},
    })


def _materials(project) -> None:
    for name in ("flat", "glow", "water", "wind", "waterfall"):
        project.save(gd.Shader(code=read(f"{name}.gdshader")), f"res://shaders/{name}.gdshader")
        SH[name] = project.load(f"res://shaders/{name}.gdshader")
    for name, spec in PALETTE.items():
        m = gd.ShaderMaterial(shader=SH["flat"])
        m.set_shader_parameter("albedo", C(spec[0]))
        m.set_shader_parameter("roughness", spec[1])
        if len(spec) > 2 and spec[2]:
            m.set_shader_parameter("emission", C(spec[2]))
            m.set_shader_parameter("emission_energy", spec[3])
        if len(spec) > 4:
            m.set_shader_parameter("rim", spec[4])
        M[name] = project.load(project.save(m, f"res://materials/{name}.tres"))
    for name, color, energy in (("glow_fire", "#ff7a2a", 3.0), ("glow_frost", "#8fe3ff", 2.6),
                                ("glow_orb", "#c06bff", 3.0), ("glow_gem", "#ff5fd2", 1.6),
                                ("glow_rune", "#7fe8ff", 2.4), ("glow_gold", "#ffe27a", 2.6),
                                ("glow_wind", "#9dffc2", 2.4), ("glow_white", "#ffffff", 1.0),
                                ("glow_window", "#ffc46b", 1.8)):
        m = gd.ShaderMaterial(shader=SH["glow"])
        m.set_shader_parameter("color", C(color))
        m.set_shader_parameter("energy", energy)
        M[name] = project.load(project.save(m, f"res://materials/{name}.tres"))
    water = gd.ShaderMaterial(shader=SH["water"])
    water.set_shader_parameter("radii", gd.Vector2(LAKE[2], LAKE[3]))
    M["water"] = project.load(project.save(water, "res://materials/water.tres"))
    M["wind"] = project.load(project.save(gd.ShaderMaterial(shader=SH["wind"]), "res://materials/wind.tres"))
    M["waterfall"] = project.load(project.save(gd.ShaderMaterial(shader=SH["waterfall"]),
                                               "res://materials/waterfall.tres"))
    shadow = gd.StandardMaterial3D(albedo_color=rgba(0.05, 0.02, 0.12, 0.45), shading_mode=0,
                                   transparency=gd.BaseMaterial3D.TRANSPARENCY_ALPHA)
    M["shadow"] = project.load(project.save(shadow, "res://materials/blob_shadow.tres"))
    particle = gd.StandardMaterial3D(shading_mode=0, vertex_color_use_as_albedo=True)
    M["particle"] = project.load(project.save(particle, "res://materials/particle.tres"))
    ice_glass = gd.StandardMaterial3D(albedo_color=rgba(0.7, 0.92, 1.0, 0.55), roughness=0.05, metallic=0.2,
                                      transparency=gd.BaseMaterial3D.TRANSPARENCY_ALPHA, rim_enabled=True)
    M["ice_glass"] = project.load(project.save(ice_glass, "res://materials/ice_glass.tres"))
    project.save(gd.Shader(code=BLUR), "res://shaders/blur.gdshader")
    project.save(gd.Shader(code=VIGNETTE), "res://shaders/vignette.gdshader")


VIGNETTE = """shader_type canvas_item;
// Soft violet screen edges.
uniform vec4 color : source_color = vec4(0.05, 0.0, 0.12, 1.0);
uniform float intensity = 0.5;
uniform float inner = 0.4;

void fragment() {
	vec2 uv = UV - 0.5;
	uv.x *= 1.3;
	COLOR = vec4(color.rgb, smoothstep(inner, 1.05, length(uv) * 1.6) * intensity);
}
"""

BLUR = """shader_type canvas_item;
// Frosted backdrop for menus over the game: blurred, darkened, tinted screen.
uniform sampler2D screen_tex : hint_screen_texture, filter_linear_mipmap;
uniform float lod = 3.0;
uniform vec4 tint : source_color = vec4(0.06, 0.03, 0.14, 0.55);

void fragment() {
	vec3 c = textureLod(screen_tex, SCREEN_UV, lod).rgb;
	COLOR = vec4(mix(c, tint.rgb, tint.a), 1.0);
}
"""


def _theme(project) -> dict:
    body_font = project.load(project.save(gd.FontVariation(variation_embolden=0.35), "res://ui/font_body.tres"))
    title_font = project.load(project.save(gd.FontVariation(variation_embolden=1.2, spacing_glyph=3),
                                           "res://ui/font_title.tres"))
    t = gd.Theme(default_font=body_font, default_font_size=20)
    accent, gold = C(ACCENT), C(GOLD)
    dark = rgba(0.09, 0.06, 0.18, 0.86)
    t.set_stylebox("normal", "Button", sbf(dark, 10, (26, 12, 26, 12), rgba(1, 1, 1, 0.16), (2, 2, 2, 2)))
    t.set_stylebox("hover", "Button", sbf(C(ACCENT, 0.95), 10, (32, 12, 20, 12), C(GOLD), (2, 2, 2, 2)))
    t.set_stylebox("pressed", "Button", sbf(C("#6d4fd1"), 10, (32, 12, 20, 12), C(GOLD), (2, 2, 2, 2)))
    t.set_stylebox("hover_pressed", "Button", sbf(C("#6d4fd1"), 10, (32, 12, 20, 12), C(GOLD), (2, 2, 2, 2)))
    t.set_stylebox("focus", "Button", sbf(rgba(0, 0, 0, 0), 10, (0, 0, 0, 0), C(GOLD, 0.85), (2, 2, 2, 2),
                                          draw_center=False))
    t.set_stylebox("disabled", "Button", sbf(rgba(0.09, 0.06, 0.18, 0.5), 10, (26, 12, 26, 12)))
    for name, color in [("font_color", C(TEXT)), ("font_hover_color", C("#1b1035")),
                        ("font_pressed_color", C("#ffffff")), ("font_focus_color", C("#ffffff")),
                        ("font_hover_pressed_color", C("#ffffff")), ("font_disabled_color", rgba(1, 1, 1, 0.3))]:
        t.set_color(name, "Button", color)
    t.set_font_size("font_size", "Button", 22)
    empty = gd.StyleBoxEmpty()
    for st in ["normal", "hover", "pressed", "hover_pressed"]:
        t.set_stylebox(st, "CheckButton", empty)
    t.set_stylebox("focus", "CheckButton", sbf(rgba(0, 0, 0, 0), 4, (0, 0, 0, 0), C(GOLD, 0.6), (0, 0, 0, 2),
                                               draw_center=False))
    t.set_stylebox("panel", "PanelContainer", sbf(rgba(0.07, 0.045, 0.15, 0.92), 14, (34, 28, 34, 28),
                                                  C(ACCENT, 0.35), (2, 2, 2, 2), shadow=22))
    t.set_type_variation("HudPanel", "PanelContainer")
    t.set_stylebox("panel", "HudPanel", sbf(rgba(0.06, 0.03, 0.14, 0.55), 12, (16, 10, 16, 10),
                                            rgba(1, 1, 1, 0.12), (1, 1, 1, 1)))
    t.set_type_variation("KeyLabel", "Label")
    t.set_stylebox("normal", "KeyLabel", sbf(rgba(1, 1, 1, 0.07), 6, (10, 3, 10, 3), C(GOLD, 0.6), (1, 1, 1, 2)))
    t.set_color("font_color", "KeyLabel", gold)
    t.set_font_size("font_size", "KeyLabel", 16)
    t.set_color("font_color", "Label", C(TEXT))
    t.set_stylebox("slider", "HSlider", sbf(rgba(1, 1, 1, 0.14), 4, (0, 3, 0, 3)))
    t.set_stylebox("grabber_area", "HSlider", sbf(accent, 4, (0, 3, 0, 3)))
    t.set_stylebox("grabber_area_highlight", "HSlider", sbf(C("#c4b5fd"), 4, (0, 3, 0, 3)))
    t.set_stylebox("background", "ProgressBar", sbf(rgba(0.03, 0.01, 0.08, 0.6), 6, (0, 0, 0, 0),
                                                    rgba(1, 1, 1, 0.15), (1, 1, 1, 1)))
    t.set_stylebox("fill", "ProgressBar", sbf(accent, 6, (0, 0, 0, 0)))
    t.set_stylebox("separator", "HSeparator", sbf(rgba(1, 1, 1, 0.12), 0, (0, 1, 0, 1)))
    t.set_constant("separation", "HSeparator", 18)
    project.save(t, "res://ui/theme.tres")
    project.settings["gui/theme/custom"] = "res://ui/theme.tres"
    return {"body": body_font, "title": title_font}


# --- effects, spells ------------------------------------------------------------------------

def _particles(name, amount, lifetime, size, vel, color, spread=180.0, direction=(0, 1, 0),
               gravity=(0, -6, 0), sphere=0.0, scale=(0.5, 1.2), one_shot=True, mesh=None):
    p = gd.CPUParticles3D(name=name, amount=amount, lifetime=lifetime, one_shot=one_shot,
                          explosiveness=1.0 if one_shot else 0.0, emitting=not one_shot,
                          mesh=mesh or gd.BoxMesh(size=(size, size, size), material=M["particle"]),
                          direction=direction, spread=spread, initial_velocity_min=vel[0],
                          initial_velocity_max=vel[1], gravity=gravity, scale_amount_min=scale[0],
                          scale_amount_max=scale[1], color=C(color), cast_shadow=0,
                          angular_velocity_min=-360.0, angular_velocity_max=360.0)
    fade = gd.Curve()
    fade.add_point(gd.Vector2(0, 1))
    fade.add_point(gd.Vector2(1, 0))
    p.scale_amount_curve = fade
    if sphere:
        p.emission_shape = gd.CPUParticles3D.EMISSION_SHAPE_SPHERE
        p.emission_sphere_radius = sphere
    return p


def _fx(project) -> None:
    fx_gd = project.scripts.create("res://scripts/fx.gd", read("fx.gd"))

    def one_shot(path, name, lifetime, *nodes):
        root = gd.Node3D(name=name)
        root.script = fx_gd
        root.vars.lifetime = lifetime
        for n in nodes:
            root.add(n)
        project.new_scene(path, root=root).save()

    def flash_light(color, energy=3.0, rng_=5.0):
        return gd.OmniLight3D(name="Flash", light_color=C(color), light_energy=energy, omni_range=rng_)

    one_shot("res://scenes/fx/impact_fire.tscn", "ImpactFire", 0.9,
             _particles("Sparks", 18, 0.45, 0.09, (3.0, 7.0), "#ffb347", gravity=(0, -9, 0)),
             _particles("Embers", 10, 0.7, 0.16, (0.5, 2.0), "#ff5a1a", gravity=(0, 2, 0), sphere=0.3),
             flash_light("#ff8a3d"))
    one_shot("res://scenes/fx/impact_frost.tscn", "ImpactFrost", 1.0,
             _particles("Shards", 16, 0.6, 0.12, (2.0, 5.0), "#d8f6ff", gravity=(0, -12, 0)),
             _particles("Mist", 10, 0.8, 0.22, (0.3, 1.2), "#8fe3ff", gravity=(0, 0.5, 0), sphere=0.4),
             flash_light("#8fe3ff", 2.0))
    one_shot("res://scenes/fx/impact_orb.tscn", "ImpactOrb", 0.8,
             _particles("Burst", 14, 0.5, 0.12, (2.0, 4.5), "#d08bff", gravity=(0, -4, 0)),
             flash_light("#c06bff", 2.5))
    one_shot("res://scenes/fx/puff.tscn", "Puff", 0.8,
             _particles("Ring", 14, 0.5, 0.2, (2.5, 3.5), "#ffffff", spread=90.0, direction=(0, 0.2, 0),
                        gravity=(0, 0, 0), scale=(0.6, 1.0)))
    one_shot("res://scenes/fx/poof.tscn", "Poof", 1.4,
             _particles("Chunks", 22, 0.9, 0.2, (3.0, 6.5), "#7ad65a", gravity=(0, -14, 0), sphere=0.3),
             _particles("Smoke", 12, 1.0, 0.35, (0.5, 1.5), "#ffffff", gravity=(0, 1.5, 0), sphere=0.5),
             flash_light("#ffffff", 1.5))
    star = gd.PrismMesh(size=(0.18, 0.18, 0.04), material=M["particle"])
    one_shot("res://scenes/fx/sparkle.tscn", "Sparkle", 1.0,
             _particles("Stars", 18, 0.7, 0.1, (2.0, 4.5), "#ffffff", gravity=(0, -3, 0), mesh=star),
             flash_light("#ffffff", 2.0, 4.0))


def _spells(project) -> None:
    bolt_gd = project.scripts.create("res://scripts/bolt.gd", read("bolt.gd"))
    bolt = gd.Node3D(name="Bolt")
    bolt.script = bolt_gd
    core = bolt.add(gd.MeshInstance3D(name="Core", cast_shadow=0, mesh=geo.array_mesh(
        isl.crystal(None, 5, 0.55, 0.16), None, normals="flat", material=M["glow_white"])))
    core.rotation = (math.pi / 2, 0, 0)
    bolt.add(gd.OmniLight3D(name="Light", light_energy=2.2, omni_range=5.0))
    bolt.add(_particles("Trail", 36, 0.35, 0.12, (0.2, 0.8), "#ffffff", gravity=(0, 0.5, 0), one_shot=False,
                        sphere=0.08)).local_coords = False
    project.new_scene("res://scenes/spells/bolt.tscn", root=bolt).save()

    project.scripts.create("res://scripts/orb.gd", read("orb.gd"))
    orb = gd.Node3D(name="Orb")
    orb.script = project.load("res://scripts/orb.gd")
    orb.add(gd.MeshInstance3D(name="Core", cast_shadow=0, mesh=geo.array_mesh(
        isl.blob(np.random.default_rng(3), 1, 0.15), None, normals="flat", material=M["glow_orb"]),
        scale=(0.28, 0.28, 0.28)))
    orb.add(gd.OmniLight3D(name="Light", light_color=C("#c06bff"), light_energy=2.0, omni_range=4.0))
    orb.add(_particles("Trail", 20, 0.4, 0.1, (0.1, 0.5), "#d08bff", gravity=(0, 0, 0), one_shot=False,
                       sphere=0.15)).local_coords = False
    project.new_scene("res://scenes/spells/orb.tscn", root=orb).save()

    floe = gd.StaticBody3D(name="IceFloe", collision_layer=1, collision_mask=0)
    floe.script = project.scripts.create("res://scripts/ice_floe.gd", read("ice_floe.gd"))
    col(floe, gd.CylinderShape3D(radius=1.5, height=0.5))
    mesh = floe.add(gd.Node3D(name="Mesh"))
    cyl(mesh, "Slab", 1.5, 0.5, (0, 0, 0), "ice", seg=6)
    cyl(mesh, "Top", 1.25, 0.08, (0, 0.27, 0), "stone_light", seg=6, shadow=False)
    for k in range(4):
        a = k * TAU / 4 + 0.4
        part(mesh, f"Spike{k}", gd.CylinderMesh(top_radius=0.0, bottom_radius=0.16, height=0.5, radial_segments=4,
                                                 material=M["ice"]),
             (math.cos(a) * 1.3, 0.2, math.sin(a) * 1.3), (0.4 * math.sin(a), 0, -0.4 * math.cos(a)))
    project.new_scene("res://scenes/spells/ice_floe.tscn", root=floe).save()


# --- the mage -------------------------------------------------------------------------------

def _player(project) -> None:
    p = gd.CharacterBody3D(name="Player", collision_layer=2, collision_mask=1 | 4, floor_snap_length=0.35,
                           floor_max_angle=math.radians(50))
    p.script = project.scripts.create("res://scripts/player.gd", read("player.gd"))
    col(p, gd.CapsuleShape3D(radius=0.35, height=1.5), (0, 0.75, 0), name="Shape")
    model = p.add(gd.Node3D(name="Model"))
    body = model.add(gd.Node3D(name="Body"))
    # Robe, belt, chest, scarf.
    cyl(body, "Robe", 0.2, 0.85, (0, 0.47, 0), "robe", seg=8, top=0.2)
    part(body, "RobeSkirt", gd.CylinderMesh(top_radius=0.22, bottom_radius=0.42, height=0.62, radial_segments=8,
                                            rings=1, material=M["robe"]), (0, 0.31, 0))
    cyl(body, "Hem", 0.43, 0.07, (0, 0.03, 0), "gold", seg=8)
    cyl(body, "Belt", 0.25, 0.08, (0, 0.62, 0), "gold", seg=8)
    cyl(body, "Chest", 0.24, 0.32, (0, 0.8, 0), "robe_dark", seg=8, top=0.2)
    part(body, "Scarf", gd.TorusMesh(inner_radius=0.12, outer_radius=0.22, rings=8, ring_segments=6,
                                     material=M["scarf"]), (0, 0.97, 0))
    box(body, "ScarfTail", (0.1, 0.35, 0.04), (0.1, 0.82, 0.2), "scarf", rot=(0.3, 0, 0.15))
    for side, x in (("L", -1), ("R", 1)):
        box(body, f"Boot{side}", (0.14, 0.1, 0.24), (x * 0.12, 0.05, -0.08), "boot")
        arm = body.add(gd.Node3D(name=f"Arm{side}", position=(x * 0.27, 0.9, 0), rotation=(0, 0, x * 0.35)))
        cyl(arm, "Sleeve", 0.09, 0.38, (0, -0.17, 0), "robe", seg=6, top=0.07)
        ball(arm, "Hand", 0.07, (0, -0.38, 0), "skin", seg=6, rings=4)
    # Head and pointed hat.
    ball(body, "Head", 0.23, (0, 1.2, 0), "skin", seg=10, rings=6)
    for side, x in (("L", -0.08), ("R", 0.08)):
        box(body, f"Eye{side}", (0.05, 0.08, 0.02), (x, 1.22, -0.215), "eye", shadow=False)
    box(body, "Nose", (0.05, 0.05, 0.05), (0, 1.17, -0.235), "skin")
    hat = body.add(gd.Node3D(name="Hat", position=(0, 1.33, 0)))
    cyl(hat, "Brim", 0.4, 0.05, (0, 0, 0), "hat", seg=10)
    cyl(hat, "Band", 0.23, 0.08, (0, 0.06, 0), "gold", seg=10)
    cone = hat.add(gd.Node3D(name="Cone", rotation=(0.18, 0, 0)))
    part(cone, "Lower", gd.CylinderMesh(top_radius=0.13, bottom_radius=0.23, height=0.32, radial_segments=10,
                                        rings=1, material=M["hat"]), (0, 0.2, 0))
    part(cone, "Upper", gd.CylinderMesh(top_radius=0.0, bottom_radius=0.13, height=0.38, radial_segments=10,
                                        rings=1, material=M["hat"]), (0, 0.55, 0.06), (0.35, 0, 0))
    ball(cone, "Star", 0.05, (0, 0.74, 0.18), "glow_gold", seg=5, rings=3, shadow=False)
    # Staff in the right hand, with the orb that changes colour with the spell.
    staff = body.add(gd.Node3D(name="Staff", position=(0.36, 0.55, -0.12)))
    cyl(staff, "Shaft", 0.035, 1.5, (0, 0.35, 0), "staff", seg=6)
    part(staff, "Claw", gd.CylinderMesh(top_radius=0.12, bottom_radius=0.04, height=0.14, radial_segments=5,
                                        rings=1, material=M["gold"]), (0, 1.12, 0))
    part(staff, "Orb", geo.array_mesh(isl.crystal(None, 6, 0.32, 0.12), None, normals="flat",
                                      material=M["glow_white"]), (0, 1.27, 0), shadow=False)
    staff.add(gd.OmniLight3D(name="OrbLight", position=(0, 1.3, 0), light_energy=1.4, omni_range=3.5))
    # Camera rig (top level at runtime), blob shadow, floor ray.
    rig = p.add(gd.Node3D(name="CameraRig", position=(0, 1.4, 0)))
    pitch = rig.add(gd.Node3D(name="Pitch", rotation=(-0.32, 0, 0)))
    arm = pitch.add(gd.SpringArm3D(name="Arm", spring_length=6.5, collision_mask=1, margin=0.3, position=(0.65, 0.15, 0),
                                   shape=gd.SphereShape3D(radius=0.25)))
    arm.add(gd.Camera3D(name="Camera", fov=70.0, near=0.1, far=900.0, current=True))
    p.add(gd.MeshInstance3D(name="BlobShadow", cast_shadow=0, mesh=gd.CylinderMesh(
        top_radius=0.42, bottom_radius=0.42, height=0.02, radial_segments=16, rings=1, material=M["shadow"])))
    p.add(gd.RayCast3D(name="FloorRay", target_position=(0, -60, 0), collision_mask=1, position=(0, 0.3, 0)))
    project.new_scene("res://scenes/player.tscn", root=p).save()


# --- enemies --------------------------------------------------------------------------------

def _enemies(project) -> None:
    slime = gd.CharacterBody3D(name="Slime", collision_layer=4, collision_mask=1 | 4, floor_snap_length=0.2)
    slime.script = project.scripts.create("res://scripts/slime.gd", read("slime.gd"))
    col(slime, gd.SphereShape3D(radius=0.5), (0, 0.5, 0))
    model = slime.add(gd.Node3D(name="Model"))
    part(model, "Body", geo.array_mesh(isl.blob(np.random.default_rng(5), 1, 0.08, (0.6, 0.48, 0.6)) + [0, 0.46, 0],
                                       None, normals="flat", material=M["slime"]))
    for side, x in (("L", -0.17), ("R", 0.17)):
        ball(model, f"Eye{side}", 0.11, (x, 0.62, -0.47), "slime_eye", seg=6, rings=4, shadow=False)
        ball(model, f"Pupil{side}", 0.055, (x * 1.05, 0.62, -0.56), "pupil", seg=5, rings=3, shadow=False)
    ice = slime.add(gd.Node3D(name="Ice"))
    box(ice, "Block", (1.35, 1.2, 1.35), (0, 0.55, 0), "ice_glass", shadow=False)
    hurt = slime.add(gd.Area3D(name="Hurt", collision_layer=0, collision_mask=2, monitorable=False))
    col(hurt, gd.SphereShape3D(radius=0.72), (0, 0.5, 0))
    project.new_scene("res://scenes/enemies/slime.tscn", root=slime).save()

    sen = gd.StaticBody3D(name="Sentinel", collision_layer=4, collision_mask=0)
    sen.script = project.scripts.create("res://scripts/sentinel.gd", read("sentinel.gd"))
    col(sen, gd.BoxShape3D(size=(1.1, 2.5, 1.1)), (0, 1.25, 0))
    cyl(sen, "Base", 0.7, 0.4, (0, 0.2, 0), "stone_dark", seg=8)
    cyl(sen, "Body", 0.42, 1.2, (0, 0.95, 0), "sentinel", seg=6, top=0.34)
    for k in range(3):
        a = k * TAU / 3
        box(sen, f"Rune{k}", (0.12, 0.5, 0.04), (math.sin(a) * 0.4, 0.95, math.cos(a) * 0.4), "glow_orb",
            rot=(0, a, 0), shadow=False)
    head = sen.add(gd.Node3D(name="Head", position=(0, 1.95, 0)))
    box(head, "Block", (0.8, 0.7, 0.8), (0, 0, 0), "sentinel", rot=(0, 0, 0))
    box(head, "Brow", (0.86, 0.12, 0.3), (0, 0.3, -0.3), "stone_dark")
    box(head, "Crown", (0.5, 0.2, 0.5), (0, 0.45, 0), "stone_dark", rot=(0, math.pi / 4, 0))
    ball(head, "Eye", 0.17, (0, 0.02, -0.38), "glow_orb", seg=8, rings=5, shadow=False)
    head.add(gd.Marker3D(name="Muzzle", position=(0, 0.02, -0.7)))
    head.add(gd.OmniLight3D(name="EyeLight", position=(0, 0, -0.7), light_color=C("#c06bff"), light_energy=1.2,
                            omni_range=3.0))
    ice = sen.add(gd.Node3D(name="Ice"))
    box(ice, "Block", (1.1, 1.0, 1.1), (0, 1.95, 0), "ice_glass", shadow=False)
    project.new_scene("res://scenes/enemies/sentinel.tscn", root=sen).save()


# --- props: braziers, checkpoints, pickups --------------------------------------------------

def _props(project) -> None:
    br = gd.StaticBody3D(name="Brazier", collision_layer=1, collision_mask=0)
    br.script = project.scripts.create("res://scripts/brazier.gd", read("brazier.gd"))
    col(br, gd.CylinderShape3D(radius=0.5, height=1.45), (0, 0.72, 0))
    cyl(br, "Foot", 0.5, 0.2, (0, 0.1, 0), "stone_dark", seg=8)
    cyl(br, "Pillar", 0.26, 0.9, (0, 0.6, 0), "stone", seg=8, top=0.22)
    part(br, "Bowl", gd.CylinderMesh(top_radius=0.6, bottom_radius=0.3, height=0.35, radial_segments=8, rings=1,
                                     material=M["gold"]), (0, 1.2, 0))
    cyl(br, "Coals", 0.5, 0.06, (0, 1.36, 0), "coal", seg=8)
    flame = br.add(gd.Node3D(name="Flame", position=(0, 1.45, 0)))
    tongue = gd.PrismMesh(size=(0.3, 0.45, 0.3), material=M["particle"])
    fire = flame.add(_particles("Fire", 28, 0.7, 0.22, (1.0, 2.2), "#ff8a2a", spread=15.0, gravity=(0, 1.5, 0),
                                one_shot=False, sphere=0.25, scale=(0.6, 1.3), mesh=tongue))
    fire.angular_velocity_min = 0.0
    fire.angular_velocity_max = 0.0
    fire.color_ramp = gd.Gradient(offsets=gd.PackedFloat32Array([0.0, 0.5, 1.0]),
                                  colors=gd.PackedColorArray([C("#fff1a0"), C("#ff7a1a"), C("#a0201a")]))
    flame.add(_particles("Sparks", 10, 1.2, 0.06, (1.5, 3.5), "#ffd27a", spread=25.0, gravity=(0, 0.5, 0),
                         one_shot=False, sphere=0.3))
    flame.add(gd.OmniLight3D(name="Light", position=(0, 0.6, 0), light_color=C("#ff9a40"), light_energy=3.0,
                             omni_range=8.0, shadow_enabled=False))
    project.new_scene("res://scenes/props/brazier.tscn", root=br).save()

    cp = gd.Area3D(name="Checkpoint", collision_layer=0, collision_mask=2, monitorable=False)
    cp.script = project.scripts.create("res://scripts/checkpoint.gd", read("checkpoint.gd"))
    col(cp, gd.CylinderShape3D(radius=1.8, height=3.0), (0, 1.5, 0))
    base = cp.add(gd.StaticBody3D(name="Base", collision_layer=1, collision_mask=0))
    col(base, gd.CylinderShape3D(radius=0.55, height=0.5), (0, 0.25, 0))
    cyl(base, "Plinth", 0.62, 0.25, (0, 0.12, 0), "stone_dark", seg=6)
    cyl(base, "Step", 0.45, 0.25, (0, 0.37, 0), "stone", seg=6)
    rune = cp.add(gd.Node3D(name="Rune", position=(0, 1.55, 0)))
    part(rune, "Crystal", geo.array_mesh(isl.crystal(None, 4, 1.0, 0.3), None, normals="flat",
                                         material=M["glow_rune"]), shadow=False)
    for k in range(3):
        a = k * TAU / 3
        part(rune, f"Shard{k}", geo.array_mesh(isl.crystal(None, 4, 0.3, 0.08), None, normals="flat",
                                               material=M["glow_rune"]),
             (math.sin(a) * 0.55, -0.1, math.cos(a) * 0.55), shadow=False)
    cp.add(gd.OmniLight3D(name="Light", position=(0, 1.6, 0), light_color=C("#7fe8ff"), light_energy=2.0,
                          omni_range=6.0))
    cp.add(gd.Marker3D(name="Spawn", position=(1.6, 0.1, 0)))
    project.new_scene("res://scenes/props/checkpoint.tscn", root=cp).save()

    pickup_gd = project.scripts.create("res://scripts/pickup.gd", read("pickup.gd"))

    def pickup(name, kind, radius, build_model, light=None):
        a = gd.Area3D(name=name, collision_layer=0, collision_mask=2, monitorable=False)
        a.script = pickup_gd
        a.vars.kind = kind
        col(a, gd.SphereShape3D(radius=radius), (0, 0.6, 0))
        model = a.add(gd.Node3D(name="Model"))
        pivot = model.add(gd.Node3D(name="Pivot", position=(0, 0.6, 0)))
        build_model(pivot)
        if light:
            a.add(gd.OmniLight3D(name="Glow", position=(0, 0.8, 0), light_color=C(light[0]), light_energy=light[1],
                                 omni_range=light[2]))
        project.new_scene(f"res://scenes/props/{name.lower()}.tscn", root=a).save()

    gem_mesh = geo.array_mesh(isl.crystal(None, 6, 0.6, 0.22), None, normals="flat", material=M["glow_gem"])
    pickup("Gem", "gem", 0.75, lambda m: part(m, "Crystal", gem_mesh, shadow=False))

    def heart(m):
        for side, x in (("L", -0.13), ("R", 0.13)):
            ball(m, f"Lobe{side}", 0.17, (x, 0.08, 0), "heart", seg=8, rings=5)
        part(m, "Point", gd.PrismMesh(size=(0.48, 0.34, 0.3), material=M["heart"]), (0, -0.12, 0), (0, 0, math.pi))
    pickup("Heart", "heart", 0.8, heart, ("#ff4d6a", 1.0, 3.0))

    def tome(color, glow):
        def build(m):
            box(m, "Cover", (0.62, 0.12, 0.8), (0, 0, 0), color, rot=(0, 0, 0.0))
            box(m, "Pages", (0.56, 0.1, 0.74), (0.02, 0, 0), "paper")
            box(m, "Rune", (0.22, 0.02, 0.22), (0, 0.07, 0), glow, rot=(0, math.pi / 4, 0), shadow=False)
            box(m, "Spine", (0.08, 0.14, 0.82), (-0.3, 0, 0), "gold")
            m.rotation = (0.9, 0, 0.2)
            m.position = (0, 0.9, 0)
        return build

    pickup("TomeFrost", "tome_frost", 1.1, tome("ice", "glow_frost"), ("#7fdcff", 2.5, 6.0))
    pickup("TomeWind", "tome_wind", 1.1, tome("moss", "glow_wind"), ("#9dffc2", 2.5, 6.0))

    def crystal(m):
        part(m, "Crystal", geo.array_mesh(isl.crystal(None, 6, 2.2, 0.6), None, normals="flat",
                                          material=M["glow_gold"]), (0, 1.0, 0), shadow=False)
        for k in range(5):
            a = k * TAU / 5
            part(m, f"Shard{k}", geo.array_mesh(isl.crystal(None, 5, 0.6, 0.15), None, normals="flat",
                                                material=M["glow_gold"]),
                 (math.sin(a) * 1.2, 0.8 + 0.3 * math.sin(a * 2), math.cos(a) * 1.2), (0.3, a, 0.2), shadow=False)
    pickup("Crystal", "crystal", 1.6, crystal, ("#ffe27a", 4.0, 14.0))


# --- the world --------------------------------------------------------------------------------

def _island_body(parent, name, spec, rng, scripts):
    x, y, z, rx, rz, depth, wobble, kind = spec
    top = isl.SAND if kind == "basin" else isl.GRASS
    v, c, ol = isl.island(rx, rz, depth, rng, sides=max(8, int((rx + rz) * 0.9)), top=top, wobble=wobble)
    if kind.startswith("rise"):
        _, key_, delay = kind.split(":")
        body = parent.add(gd.AnimatableBody3D(name=name, position=(x, y, z), collision_layer=1, collision_mask=0,
                                               sync_to_physics=False))
        body.script = scripts["rising"]
        body.vars.key = key_
        body.vars.delay = float(delay)
    else:
        body = parent.add(gd.StaticBody3D(name=name, position=(x, y, z), collision_layer=1, collision_mask=0))
    part(body, "Mesh", tri_mesh(v, c))
    if kind != "basin":
        col(body, faces(v), name="Shape")
    return body, ol


def _world(project, rng) -> dict:
    scripts = {n: project.scripts.create(f"res://scripts/{n}.gd", read(f"{n}.gd"))
               for n in ("rising", "mover", "crumble", "water", "updraft")}
    world = gd.Node3D(name="World")
    _environment(world)
    land = world.add(gd.Node3D(name="Islands"))
    outlines = {}
    for name, spec in ISLANDS.items():
        _, ol = _island_body(land, name, spec, rng, scripts)
        outlines[name] = ol
    _check_layout(outlines)
    _lake(world, scripts)
    _mover_and_vent(world, scripts)
    _tower(world, scripts)
    _decor(project, world, outlines, rng)
    _distant(world, rng)
    _clouds(world, rng)
    _things(project, world)
    project.new_scene("res://scenes/world.tscn", root=world).save()
    return outlines


def _environment(world) -> None:
    sky = gd.ProceduralSkyMaterial(sky_top_color=C("#5b6fd6"), sky_horizon_color=C("#ffc6a8"),
                                   sky_curve=0.12, ground_horizon_color=C("#ffd6c2"), ground_bottom_color=C("#8a8fd6"),
                                   ground_curve=0.05, sun_angle_max=20.0, sun_curve=0.08, sky_energy_multiplier=1.0)
    env = gd.Environment(background_mode=gd.Environment.BG_SKY, sky=gd.Sky(sky_material=sky),
                         ambient_light_source=gd.Environment.AMBIENT_SOURCE_SKY, ambient_light_energy=0.9,
                         tonemap_mode=gd.Environment.TONE_MAPPER_FILMIC, tonemap_exposure=1.0, tonemap_white=6.0,
                         glow_enabled=True, glow_intensity=0.55, glow_bloom=0.06, glow_hdr_threshold=0.9,
                         fog_enabled=True, fog_light_color=C("#e9c6d8"), fog_density=0.0024,
                         fog_aerial_perspective=0.4, fog_sky_affect=0.0,
                         ssao_enabled=True, ssao_radius=1.2, ssao_intensity=1.4,
                         adjustment_enabled=True, adjustment_saturation=1.12)
    world.add(gd.WorldEnvironment(name="Environment", environment=env))
    world.add(gd.DirectionalLight3D(name="Sun", rotation_degrees=(-32, -150, 0), light_color=C("#ffe2c2"),
                                    light_energy=1.35, shadow_enabled=True, directional_shadow_max_distance=90.0,
                                    shadow_blur=1.5))
    world.add(gd.DirectionalLight3D(name="Fill", rotation_degrees=(-50, 40, 0), light_color=C("#a9b4ff"),
                                    light_energy=0.25, shadow_enabled=False))


def _gap(ol_a, a, ol_b, b) -> float:
    """Edge-to-edge distance between two islands along the line joining their centres."""
    ax, _, az = a[:3]
    bx, _, bz = b[:3]
    d = math.hypot(bx - ax, bz - az)
    ux, uz = (bx - ax) / d, (bz - az) / d
    ra = ol_a.radius_frac(np.array([ux * 10]), np.array([uz * 10]))[0]
    rb = ol_b.radius_frac(np.array([-ux * 10]), np.array([-uz * 10]))[0]
    return d - 10 / ra - 10 / rb


def _check_layout(outlines) -> None:
    """Every gap on the route must be crossable with the moves available there. The build
    fails, rather than shipping an impossible level, if a layout change breaks this."""
    def isle(n):
        return outlines[n], ISLANDS[n]

    hops = [("Meadow", "Stone1"), ("Stone1", "Stone2"), ("Stone2", "Stone3"), ("Stone3", "Stone4"),
            ("Stone4", "Ruins")]
    for a, b in hops:
        g = _gap(*isle(a), *isle(b))
        rise = ISLANDS[b][1] - ISLANDS[a][1]
        assert 1.0 < g < reach(rise, False, False) * 0.8, (a, b, g, reach(rise, False, False))
    # The lake must need ice: wider than a double jump with a dash.
    lake = abs(ISLANDS["Cliffs"][2] - ISLANDS["Ruins"][2]) - ISLANDS["Cliffs"][4] - ISLANDS["Ruins"][4]
    assert lake > reach(0, True, True) * 1.4, lake
    # Floes 1.5 m in radius, single jumps between them.
    zs = [ISLANDS["Ruins"][2] - ISLANDS["Ruins"][4]] + [z for _, z in FLOES] + [ISLANDS["Cliffs"][2] + ISLANDS["Cliffs"][4]]
    radii = [0.0] + [1.5] * len(FLOES) + [0.0]
    for k in range(len(zs) - 1):
        g = abs(zs[k + 1] - zs[k]) - radii[k] - radii[k + 1]
        assert g < reach(0.3, False, False) * 0.75, (zs[k], zs[k + 1], g)
    # The chasm after the moving platform needs the dash (but is easy with it).
    far = MOVER["home"][2] + MOVER["offset"][2] - MOVER["size"][2] / 2
    vent = ISLANDS["Vent"]
    chasm = far - (vent[2] + vent[4])
    rise = vent[1] - (MOVER["home"][1] + 0.3)
    assert reach(rise, True, False) * 1.1 < chasm < reach(rise, True, True) * 0.8, \
        (chasm, reach(rise, True, False), reach(rise, True, True))
    # Cliffs to the moving platform's near end: a single jump.
    near = MOVER["home"][2] + MOVER["size"][2] / 2
    g = (ISLANDS["Cliffs"][2] - ISLANDS["Cliffs"][4]) - near
    assert g < reach(0.8, False, False) * 0.75, g
    # The tower spiral: one jump each.
    sp = spiral_platforms()
    for (x0, y0, z0, _), (x1, y1, z1, _) in zip(sp, sp[1:]):
        g = math.hypot(x1 - x0, z1 - z0) - 2.3
        assert g < reach(y1 - y0, False, False) * 0.75, g


def _lake(world, scripts) -> None:
    lx, lz, rx, rz = LAKE
    lake = world.add(gd.Node3D(name="Lake", position=(lx, 0, lz)))
    water = lake.add(gd.StaticBody3D(name="Water", position=(0, WATER_Y, 0), collision_layer=8, collision_mask=0))
    water.script = scripts["water"]
    a = np.linspace(0, TAU, 24, endpoint=False)
    ring = np.stack([np.cos(a) * (rx + 0.3), np.zeros_like(a), np.sin(a) * (rz + 0.3)], 1)
    prism = np.concatenate([ring, ring - [0, 0.2, 0]]).astype(np.float32)
    col(water, gd.ConvexPolygonShape3D(points=gd.PackedVector3Array(prism)), name="Surface")
    part(water, "Mesh", geo.array_mesh(isl.disc(rx + 0.3, rz + 0.3, 28, 5), None, normals="flat",
                                       material=M["water"]), shadow=False)
    splash = water.add(gd.Area3D(name="Splash", collision_layer=0, collision_mask=2, monitorable=False))
    deep = np.concatenate([ring - [0, 0.05, 0], ring - [0, 3.0, 0]]).astype(np.float32)
    col(splash, gd.ConvexPolygonShape3D(points=gd.PackedVector3Array(deep)))
    # Waterfalls over the basin's sides, into the clouds.
    for k, (x, zz, yaw) in enumerate(((rx - 0.2, 2.0, math.pi / 2), (-(rx - 0.2), -3.0, -math.pi / 2),
                                      (rx * 0.6, rz * 0.82, 0.4))):
        fall = lake.add(gd.MeshInstance3D(name=f"Waterfall{k}", cast_shadow=0, mesh=gd.QuadMesh(
            size=(2.2, 28.0), material=M["waterfall"]), position=(x, WATER_Y - 14.0, zz), rotation=(0, yaw, 0)))
        del fall
        mist = lake.add(_particles(f"Mist{k}", 14, 1.6, 0.4, (0.3, 1.0), "#e8f8ff", gravity=(0, -2, 0),
                                   one_shot=False, sphere=0.8))
        mist.position = (x, WATER_Y - 0.4, zz)


def _mover_and_vent(world, scripts) -> None:
    mv = world.add(gd.AnimatableBody3D(name="MovingPlatform", position=MOVER["home"], collision_layer=1,
                                       collision_mask=0))
    mv.script = scripts["mover"]
    mv.vars.offset = gd.Vector3(*MOVER["offset"])
    mv.vars.period = MOVER["period"]
    sx, sy, sz = MOVER["size"]
    col(mv, gd.BoxShape3D(size=MOVER["size"]))
    box(mv, "Slab", MOVER["size"], (0, 0, 0), "stone")
    box(mv, "Moss", (sx - 0.2, 0.08, sz - 0.2), (0, sy / 2 + 0.02, 0), "moss")
    part(mv, "Under", geo.array_mesh(isl.blob(np.random.default_rng(9), 1, 0.2, (1.6, 1.5, 1.6)) - [0, 1.2, 0], None,
                                     normals="flat", material=M["stone_dark"]))
    for k in range(4):
        a = k * TAU / 4 + TAU / 8
        box(mv, f"Rune{k}", (0.5, 0.04, 0.12), (math.cos(a) * 1.3, sy / 2 + 0.05, math.sin(a) * 1.3), "glow_wind",
            rot=(0, -a, 0), shadow=False)

    ux, uy, uz, ur, uh = UPDRAFT
    vent = world.add(gd.Area3D(name="Updraft", position=(ux, uy, uz), collision_layer=0, collision_mask=2,
                               monitorable=False))
    vent.script = scripts["updraft"]
    vent.vars.lift_top = uh
    col(vent, gd.CylinderShape3D(radius=ur, height=uh + 4.0), (0, (uh + 4.0) / 2, 0))
    part(vent, "Column", gd.CylinderMesh(top_radius=ur, bottom_radius=ur * 0.8, height=uh + 2.0, radial_segments=14,
                                         rings=1, cap_top=False, cap_bottom=False, material=M["wind"]),
         (0, (uh + 2.0) / 2, 0), shadow=False)
    for k in range(8):
        a = k * TAU / 8
        box(vent, f"Ring{k}", (0.8, 0.3, 0.4), (math.sin(a) * (ur + 0.2), 0.12, math.cos(a) * (ur + 0.2)),
            "stone_light", rot=(0, a, 0))
    cyl(vent, "Grate", ur, 0.06, (0, 0.04, 0), "metal", seg=12)
    leaves = vent.add(_particles("Leaves", 30, 2.2, 0.12, (5.0, 8.0), "#c8ffd8", spread=8.0, gravity=(0, 0, 0),
                                 one_shot=False, sphere=ur * 0.8))
    leaves.position = (0, 0.3, 0)


def _tower(world, scripts) -> None:
    tx, ty, tz, tr, th = TOWER
    tower = world.add(gd.StaticBody3D(name="Tower", position=(tx, ty, tz), collision_layer=1, collision_mask=0))
    col(tower, gd.CylinderShape3D(radius=tr, height=th), (0, th / 2, 0))
    cyl(tower, "Trunk", tr, th, (0, th / 2, 0), "stone_light", seg=8)
    cyl(tower, "Plinth", tr + 0.6, 1.0, (0, 0.5, 0), "stone", seg=8)
    cyl(tower, "Cap", tr + 0.35, 0.5, (0, th - 0.25, 0), "stone", seg=8)
    for k, y in enumerate((th * 0.35, th * 0.7)):
        cyl(tower, f"Band{k}", tr + 0.08, 0.35, (0, y, 0), "stone_dark", seg=8)
        cyl(tower, f"Glow{k}", tr + 0.1, 0.08, (0, y, 0), "glow_rune", seg=8, shadow=False)
    for k in range(6):
        a = k * TAU / 6 + 0.3
        y = 3.0 + (k % 3) * 3.5
        box(tower, f"Window{k}", (0.6, 1.1, 0.15), (math.sin(a) * tr, y, math.cos(a) * tr), "glow_window",
            rot=(0, a, 0), shadow=False)
    box(tower, "Door", (1.4, 2.4, 0.2), (0, 1.2, tr), "wood_dark")
    # Small posts on the top, clear of where the last spiral stone lands.
    last_a = (SPIRAL_COUNT - 1) * SPIRAL_ANGLE
    for k in range(4):
        a = last_a + TAU / 8 + k * TAU / 4
        cyl(tower, f"Post{k}", 0.2, 0.9, (math.sin(a) * (tr - 0.2), th + 0.45, math.cos(a) * (tr - 0.2)), "stone",
            seg=6)
        col(tower, gd.CylinderShape3D(radius=0.2, height=0.9), (math.sin(a) * (tr - 0.2), th + 0.45,
                                                                 math.cos(a) * (tr - 0.2)))
    # The spiral of stones; some crumble when stood on.
    stones = world.add(gd.Node3D(name="Spiral"))
    rng = np.random.default_rng(21)
    for k, (x, y, z, a) in enumerate(spiral_platforms()):
        if k in CRUMBLE:
            st = stones.add(gd.AnimatableBody3D(name=f"Stone{k}", position=(x, y, z), rotation=(0, a, 0),
                                                collision_layer=1, collision_mask=0, sync_to_physics=False))
            st.script = scripts["crumble"]
            m = "stone_dark"
        else:
            st = stones.add(gd.StaticBody3D(name=f"Stone{k}", position=(x, y, z), rotation=(0, a, 0),
                                            collision_layer=1, collision_mask=0))
            m = "stone"
        mesh = st.add(gd.Node3D(name="Mesh"))
        lift = y - ty
        if lift < 3.0:
            # Low stones are solid pillars down to the ground, so nobody gets wedged under one.
            col(st, gd.BoxShape3D(size=(2.4, lift, 2.2)), (0, -lift / 2, 0))
            box(mesh, "Slab", (2.4, lift, 2.2), (0, -lift / 2, 0), m)
        else:
            col(st, gd.BoxShape3D(size=(2.4, 0.5, 2.2)), (0, -0.25, 0))
            box(mesh, "Slab", (2.4, 0.5, 2.2), (0, -0.25, 0), m)
            part(mesh, "Under", geo.array_mesh(isl.blob(rng, 1, 0.25, (1.1, 0.9, 1.0)) - [0, 0.9, 0], None,
                                               normals="flat", material=M["stone_dark"]))
        if k in CRUMBLE:
            box(mesh, "Crack", (1.8, 0.03, 0.1), (0.1, 0.01, 0.2), "coal", rot=(0, 0.6, 0), shadow=False)
        else:
            box(mesh, "Moss", (2.0, 0.06, 1.8), (0, 0.02, 0), "moss")


def _decor(project, world, outlines, rng) -> None:
    """Trees, rocks, grass and flowers on the islands, kept off the walking routes."""
    routes = {
        "Meadow": [((0, 8), (0, -12)), ((-4.5, -8.5), (4.5, -8.5))],
        "Ruins": [((-3.5, -39), (0, -58)), ((-2, -43), (4, -51)), ((0, -49), (-6, -53))],
        "Cliffs": [((0, -82), (0, -100)), ((-2, -87), (3, -93))],
        "Vent": [((0, -121), (0, -133)), ((2, -124), (0, -128))],
        "Sanctum": [((0, -136), (0, -149)), ((3, -140), (0, -143))],
    }
    avoid = {"Sanctum": [(TOWER[0], TOWER[2], SPIRAL_R + 2.0)], "Vent": [(UPDRAFT[0], UPDRAFT[2], 3.0)]}
    density = {"Meadow": 22, "Ruins": 12, "Cliffs": 12, "Vent": 4, "Sanctum": 10}
    pines, rounds, rocks, grass, flowers = [], [], [], [], []
    trunks = world.add(gd.StaticBody3D(name="TreeTrunks", collision_layer=1, collision_mask=0))
    for name, n in density.items():
        x0, y0, z0 = ISLANDS[name][0], ISLANDS[name][1], ISLANDS[name][2]
        ol = outlines[name]
        segs = [((ax - x0, az - z0), (bx - x0, bz - z0)) for (ax, az), (bx, bz) in routes[name]]
        av = [(ax - x0, az - z0, r) for ax, az, r in avoid.get(name, [])]
        pts = isl.scatter(ol, n, rng, inner=0.15, outer=0.8, segments=segs, seg_clear=3.0, avoid=av)
        for k, (px, pz) in enumerate(pts):
            p = (x0 + px, y0, z0 + pz)
            (pines if rng.random() < 0.55 else rounds).append(p)
            col(trunks, gd.CylinderShape3D(radius=0.3, height=3.0), (p[0], y0 + 1.5, p[2]))
        for (px, pz) in isl.scatter(ol, n, rng, inner=0.3, outer=0.95, segments=segs, seg_clear=1.6, avoid=av):
            rocks.append((x0 + px, y0, z0 + pz))
        for (px, pz) in isl.scatter(ol, n * 5, rng, inner=0.0, outer=0.92, avoid=av):
            grass.append((x0 + px, y0, z0 + pz))
        for (px, pz) in isl.scatter(ol, n * 2, rng, inner=0.0, outer=0.85, avoid=av):
            flowers.append((x0 + px, y0, z0 + pz))
    deco = world.add(gd.Node3D(name="Decor"))

    def mm(name, mesh, pts, scale, colors=None, lift=0.0, tilt=0.0):
        pts = np.asarray(pts, dtype=float)
        n = len(pts)
        s = rng.uniform(*scale, n)
        basis = None
        if tilt:
            ax = rng.uniform(-tilt, tilt, n)
            c_, s_ = np.cos(ax), np.sin(ax)
            basis = np.zeros((n, 3, 3))
            basis[:, 0, 0] = 1
            basis[:, 1, 1], basis[:, 1, 2], basis[:, 2, 1], basis[:, 2, 2] = c_, -s_, s_, c_
        xf = geo.transforms(pts + [0, lift, 0], yaw=rng.uniform(0, TAU, n), scale=s, basis=basis)
        deco.add(gd.MultiMeshInstance3D(name=name, multimesh=geo.multimesh(mesh, xf, colors=colors)))

    def jitter(base, n, amount=0.08):
        return np.clip(np.asarray(base) * (1 + rng.uniform(-amount, amount, (n, 3))), 0, 1)

    # Pine: a trunk and three stacked cones, merged into one mesh.
    def cone(r, h, y, seg=7):
        a = np.linspace(0, TAU, seg, endpoint=False)
        ring = np.stack([np.cos(a) * r, np.full(seg, y), np.sin(a) * r], 1)
        t = np.concatenate([isl._fan(np.array([0, y + h, 0]), ring), isl._fan(np.array([0, y, 0]), ring)])
        return isl.orient(t, t.mean(1) - [0, y + h * 0.3, 0]).reshape(-1, 3)

    def trunk(r, h):
        a = np.linspace(0, TAU, 5, endpoint=False)
        lo = np.stack([np.cos(a) * r, np.zeros(5), np.sin(a) * r], 1)
        t = isl._ring_tris(lo, lo * [0.7, 0, 0.7] + [0, h, 0])
        c = t.mean(1)
        return isl.orient(t, c * [1, 0, 1]).reshape(-1, 3)

    def merged(parts):
        v = np.concatenate([p for p, _ in parts])
        c = np.concatenate([np.tile(col_, (len(p), 1)) for p, col_ in parts])
        return geo.array_mesh(v, None, normals="flat", colors=c, material=M["terrain"])

    white = (1.0, 1.0, 1.0)
    pine = merged([(trunk(0.22, 1.4), (0.42, 0.29, 0.2)), (cone(1.4, 1.8, 1.0), white),
                   (cone(1.1, 1.6, 2.1), white), (cone(0.75, 1.4, 3.1), white)])
    blob = isl.blob(np.random.default_rng(2), 1, 0.18)
    round_tree = merged([(trunk(0.2, 1.6), (0.42, 0.29, 0.2)), (blob * [1.3, 1.1, 1.3] + [0, 2.4, 0], white),
                         (blob * [0.8, 0.7, 0.8] + [0.6, 3.2, 0.3], white)])
    if pines:
        mm("Pines", pine, pines, (0.8, 1.3), jitter((0.25, 0.52, 0.36), len(pines)), lift=-0.1)
    if rounds:
        mm("RoundTrees", round_tree, rounds, (0.8, 1.2), jitter((0.45, 0.68, 0.3), len(rounds), 0.15), lift=-0.1)
    rock = geo.array_mesh(isl.blob(np.random.default_rng(4), 1, 0.3, (1.0, 0.6, 0.9)), None, normals="flat",
                          material=M["terrain"])
    mm("Rocks", rock, rocks, (0.25, 0.7), jitter((0.6, 0.57, 0.62), len(rocks)), lift=0.05)
    tuft = merged([(cone(0.07, 0.45, 0.0, 3) @ np.diag([1, 1, 1]) + [dx, 0, dz], white)
                   for dx, dz in ((0, 0), (0.1, 0.05), (-0.08, 0.08), (0.03, -0.1))])
    mm("Grass", tuft, grass, (0.7, 1.4), jitter((0.45, 0.72, 0.3), len(grass), 0.15), tilt=0.2)
    petal_colors = np.array([(1.0, 0.85, 0.3), (1.0, 0.55, 0.75), (0.75, 0.6, 1.0), (1.0, 1.0, 1.0)])
    flower = merged([(trunk(0.015, 0.25), (0.3, 0.55, 0.25)),
                     (isl.blob(np.random.default_rng(6), 0, 0.1) * 0.09 + [0, 0.28, 0], white)])
    mm("Flowers", flower, flowers, (0.8, 1.4), petal_colors[rng.integers(0, 4, len(flowers))])

    # Ruins on the ruined isle: broken columns and an arch.
    ruins = world.add(gd.StaticBody3D(name="Ruins", collision_layer=1, collision_mask=0))
    rx0, ry0, rz0 = ISLANDS["Ruins"][:3]
    for k, (x, z, h) in enumerate(((-7, -46, 3.2), (-6.5, -51.5, 1.6), (6.5, -45, 2.4), (7, -52, 3.6),
                                   (5.5, -55.5, 1.2))):
        cyl(ruins, f"Column{k}", 0.5, h, (x, ry0 + h / 2, z), "stone_light", seg=8)
        cyl(ruins, f"ColumnBase{k}", 0.68, 0.3, (x, ry0 + 0.15, z), "stone", seg=8)
        col(ruins, gd.CylinderShape3D(radius=0.55, height=h), (x, ry0 + h / 2, z))
        if h > 2:
            cyl(ruins, f"Capital{k}", 0.65, 0.25, (x, ry0 + h + 0.12, z), "stone", seg=8)
            col(ruins, gd.CylinderShape3D(radius=0.65, height=0.25), (x, ry0 + h + 0.12, z))
    for side in (-1, 1):
        box(ruins, f"ArchPost{side}", (0.8, 3.6, 0.8), (side * 2.4, ry0 + 1.8, rz0 - 7.2), "stone_light")
        col(ruins, gd.BoxShape3D(size=(0.8, 3.6, 0.8)), (side * 2.4, ry0 + 1.8, rz0 - 7.2))
    box(ruins, "ArchTop", (5.8, 0.7, 1.0), (0, ry0 + 3.95, rz0 - 7.2), "stone")
    col(ruins, gd.BoxShape3D(size=(5.8, 0.7, 1.0)), (0, ry0 + 3.95, rz0 - 7.2))
    box(ruins, "ArchRune", (1.0, 0.4, 0.05), (0, ry0 + 3.95, rz0 - 7.72), "glow_rune", shadow=False)
    cyl(ruins, "Pedestal", 0.6, 1.0, (4, ry0 + 0.5, -51), "stone_light", seg=6)
    col(ruins, gd.CylinderShape3D(radius=0.6, height=1.0), (4, ry0 + 0.5, -51))
    cyl(ruins, "Pedestal2", 0.6, 1.0, (3, ISLANDS["Cliffs"][1] + 0.5, -94), "stone_light", seg=6)
    col(ruins, gd.CylinderShape3D(radius=0.6, height=1.0), (3, ISLANDS["Cliffs"][1] + 0.5, -94))

    # Tutorial signs: floating runic text.
    signs = world.add(gd.Node3D(name="Signs"))
    for k, (text, pos) in enumerate((
            ("WASD  move    SPACE  jump\nSPACE again in the air: double jump", (0, 2.6, 3.5)),
            ("LEFT CLICK  Firebolt\nLight both braziers", (0, 3.0, -6.5)),
            ("RIGHT CLICK on the lake: Frost\nmakes ice rafts to cross on", (0, 6.0, -56)),
            ("SHIFT in the air: Wind Dash\nRide the stone, then dash the gap", (0, 6.4, -97.5)),
            ("Step into the updraft", (0, 8.2, -128.5)),
            ("Cracked stones crumble. Keep moving!", (0, 21.0, -140.5)))):
        signs.add(gd.Label3D(name=f"Sign{k}", text=text, position=pos, font_size=56, outline_size=14,
                             pixel_size=0.008, billboard=gd.BaseMaterial3D.BILLBOARD_ENABLED,
                             modulate=C("#fff6e0"), outline_modulate=rgba(0.18, 0.08, 0.3, 0.85),
                             no_depth_test=False, double_sided=True))
    del project


def _distant(world, rng) -> None:
    far = world.add(gd.Node3D(name="Distant"))
    for k, (x, y, z, r) in enumerate(((-95, 10, -40, 22), (110, -5, -110, 30), (-80, 30, -170, 18),
                                      (70, 25, 20, 16), (-30, -10, -250, 35), (140, 40, -210, 20),
                                      (-150, 5, -120, 25))):
        v, c, ol = isl.island(r, r * 0.9, r * 1.1, rng, sides=14, wobble=0.12)
        part(far, f"Isle{k}", tri_mesh(v, c), (x, y, z), shadow=False)
        trees = isl.scatter(ol, int(r * 1.2), rng, outer=0.8)
        if len(trees):
            pos = np.stack([trees[:, 0] + x, np.full(len(trees), y + 1.2), trees[:, 1] + z], 1)
            mesh = geo.array_mesh(isl.blob(rng, 0, 0.2) * [1.4, 2.0, 1.4], None, normals="flat",
                                  material=M["terrain"])
            far.add(gd.MultiMeshInstance3D(name=f"Trees{k}", cast_shadow=0, multimesh=geo.multimesh(
                mesh, geo.transforms(pos, yaw=rng.uniform(0, TAU, len(pos)), scale=rng.uniform(1.0, 2.0, len(pos))),
                colors=np.clip(np.array([0.3, 0.6, 0.4]) * rng.uniform(0.85, 1.15, (len(pos), 3)), 0, 1))))


def _clouds(world, rng) -> None:
    clouds = world.add(gd.Node3D(name="Clouds"))
    puff = geo.array_mesh(isl.blob(np.random.default_rng(8), 2, 0.12, (1.0, 0.55, 1.0)), None, normals="flat",
                          material=M["cloud"])
    # The sea of clouds far below, then a few drifting banks at mid-height away from the route.
    n = 260
    ang = rng.uniform(0, TAU, n)
    rad = np.sqrt(rng.uniform(0, 1, n)) * 260
    sea = np.stack([np.cos(ang) * rad, rng.uniform(-34, -26, n), np.sin(ang) * rad - 80], 1)
    xf = geo.transforms(sea, yaw=rng.uniform(0, TAU, n), scale=np.stack(
        [rng.uniform(10, 22, n), rng.uniform(5, 9, n), rng.uniform(10, 22, n)], 1))
    clouds.add(gd.MultiMeshInstance3D(name="CloudSea", cast_shadow=0, multimesh=geo.multimesh(
        puff, xf, colors=np.clip(rng.uniform(0.92, 1.0, (n, 1)) * [1.0, 0.97, 1.0], 0, 1))))
    banks = []
    for _ in range(16):
        side = rng.choice([-1, 1])
        cx, cy, cz = side * rng.uniform(35, 80), rng.uniform(-6, 30), rng.uniform(-180, 30)
        for _ in range(5):
            banks.append((cx + rng.uniform(-6, 6), cy + rng.uniform(-1, 1.5), cz + rng.uniform(-5, 5)))
    banks = np.array(banks)
    xf = geo.transforms(banks, yaw=rng.uniform(0, TAU, len(banks)), scale=np.stack(
        [rng.uniform(3, 7, len(banks)), rng.uniform(2, 3.5, len(banks)), rng.uniform(3, 7, len(banks))], 1))
    clouds.add(gd.MultiMeshInstance3D(name="CloudBanks", cast_shadow=0, multimesh=geo.multimesh(puff, xf)))


# Interactive things in the world: (scene, name, position, yaw, vars)
GEMS = [
    # meadow
    (-6, 0, 2), (6, 0, 1), (-8, 0, -4), (8, 0, -5), (0, 0, -1.5), (-3, 0, 6),
    # over the rising stones
    (2.3, 2.6, -20.5), (3, 3.4, -27), (-1.3, 4.2, -33), (-2, 5.2, -40),
    # ruins, two on the tall columns
    (-7, 7.4, -46), (7, 7.8, -52), (-3, 3.5, -50), (2, 3.5, -46), (0, 7.6, -56.2),
    # over the lake, along the floes
    (0, 4.6, -65.2), (0, 4.6, -70.8), (0, 4.6, -76.3),
    # cliffs
    (-5, 3.5, -90), (5, 3.5, -88), (-4, 3.5, -95.5), (0, 3.5, -92), (5.5, 3.5, -96),
    # the moving platform and the chasm (on the dash line)
    (0, 5.6, -106), (0, 6.6, -112.5), (0, 7.0, -116.5),
    # vent isle and the updraft
    (-3, 5.5, -126), (3.5, 5.5, -129), (0, 11.0, -131), (0, 15.5, -131), (0, 19.8, -131),
    # sanctum
    (-6, 18, -141), (6, 18, -142), (-8, 18, -150), (8, 18, -147), (0, 18, -138.5),
]


def _things(project, world) -> None:
    def scene(name):
        return project.load(f"res://scenes/{name}.tscn", gd.PackedScene)

    things = world.add(gd.Node3D(name="Things"))
    gems = things.add(gd.Node3D(name="Gems"))
    gem = scene("props/gem")
    for k, p in enumerate(GEMS):
        gems.add(gem.instantiate(), name=f"Gem{k}", position=p)
    # Gems above the spiral stones.
    for k, (x, y, z, _) in enumerate(spiral_platforms()):
        if k in (1, 4, 6, 8):
            gems.add(gem.instantiate(), name=f"SpiralGem{k}", position=(x, y + 0.4, z))
    hearts = things.add(gd.Node3D(name="Hearts"))
    for k, p in enumerate(((-7, 3.5, -50.5), (-6, 3.5, -93), (0, 5.5, -124.5), (-5, 18, -146))):
        hearts.add(scene("props/heart").instantiate(), name=f"Heart{k}", position=p)
    things.add(scene("props/tomefrost").instantiate(), name="TomeFrost", position=(4, 4.5, -51))
    things.add(scene("props/tomewind").instantiate(), name="TomeWind", position=(3, 4.5, -94))
    tx, ty, tz, _, th = TOWER
    things.add(scene("props/crystal").instantiate(), name="Crystal", position=(tx, ty + th, tz))

    braziers = things.add(gd.Node3D(name="Braziers"))
    for name, x in (("BrazierL", -4.5), ("BrazierR", 4.5)):
        b = braziers.add(scene("props/brazier").instantiate(), name=name, position=(x, 0, -8.5))
        b.vars.key = "gate1"

    cps = things.add(gd.Node3D(name="Checkpoints"))
    for idx, (pos, yaw, spells, keys) in enumerate((
            ((-2.5, 0, 7.5), 0.0, [], []),
            ((-3.5, 3.5, -42.5), 0.0, [], ["gate1"]),
            ((-3, 3.5, -86.5), 0.0, ["frost"], ["gate1"]),
            ((1, 5.5, -124), 0.0, ["frost", "wind"], ["gate1"]),
            ((2.5, 18, -139.5), 0.0, ["frost", "wind"], ["gate1"]))):
        cp = cps.add(scene("props/checkpoint").instantiate(), name=f"Checkpoint{idx}", position=pos,
                     rotation=(0, yaw, 0))
        cp.vars.index = idx
        cp.vars.spells = gd.PackedStringArray(spells)
        cp.vars.keys = gd.PackedStringArray(keys)

    enemies = things.add(gd.Node3D(name="Enemies"))
    slime_colors = ["#7ad65a", "#5ab8f0", "#f0b84a", "#e86ad0", "#7ad65a"]
    for k, (pos, home) in enumerate((((-7, 0, -1), 3.0), ((7, 0, -3), 3.0), ((3, 3.5, -45.5), 2.5),
                                     ((-4.5, 3.5, -91), 3.0), ((4.5, 3.5, -89), 2.5))):
        s = enemies.add(scene("enemies/slime").instantiate(), name=f"Slime{k}", position=pos)
        s.vars.home_radius = home
        s.vars.color = C(slime_colors[k])
    for k, (pos, yaw) in enumerate((((-6, 3.5, -54), 0.6), ((-7, 18, -147.5), 1.2), ((7.5, 18, -151), -1.2))):
        enemies.add(scene("enemies/sentinel").instantiate(), name=f"Sentinel{k}", position=pos, rotation=(0, yaw, 0))


# --- UI scenes --------------------------------------------------------------------------------

PROJECT: dict = {}


def _vignette(parent, name, intensity, inner=0.4):
    mat = gd.ShaderMaterial(shader=PROJECT["vignette"])
    mat.set_shader_parameter("intensity", intensity)
    mat.set_shader_parameter("inner", inner)
    return full(ui(parent, gd.ColorRect(name=name, material=mat, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))


def _blur_rect(parent):
    return full(ui(parent, gd.ColorRect(name="Backdrop", material=gd.ShaderMaterial(shader=PROJECT["blur"]))))


def _settings_panel(project, fonts):
    root = gd.PanelContainer(name="SettingsPanel")
    root.script = project.scripts.create("res://scripts/settings_panel.gd", read("settings_panel.gd"))
    root.custom_minimum_size = (600, 0)
    v = vbox(root, "VBox", 14)
    label(v, "SETTINGS", 36, C(GOLD), font=fonts["title"])
    ui(v, gd.HSeparator(name="Sep"))
    grid = ui(v, gd.GridContainer(name="Grid", columns=3))
    grid.add_theme_constant_override("h_separation", 22)
    grid.add_theme_constant_override("v_separation", 16)

    def row(text, control, value_name=None, value_text=""):
        label(grid, text, 18, C(TEXT, 0.75), custom_minimum_size=(220, 0))
        c = ui(grid, control, unique=True)
        c.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
        if value_name:
            label(grid, value_text, 18, C(GOLD), unique_name=value_name, custom_minimum_size=(60, 0))
        else:
            ui(grid, gd.Control(name=f"Pad{text.replace(' ', '')}"))
        return c

    row("Mouse sensitivity", gd.HSlider(name="Sensitivity", min_value=0.05, max_value=1.5, step=0.01, value=0.3,
                                        custom_minimum_size=(240, 24)), "SensitivityValue", "0.30")
    row("Field of view", gd.HSlider(name="Fov", min_value=55, max_value=100, step=1, value=70,
                                    custom_minimum_size=(240, 24)), "FovValue", "70°")
    row("Invert camera Y", gd.CheckButton(name="InvertY"))
    row("Fullscreen", gd.CheckButton(name="Fullscreen"))
    row("Show FPS", gd.CheckButton(name="ShowFps"))
    b = button(v, "BACK", "Back", 160, 48)
    b.size_flags_horizontal = gd.Control.SIZE_SHRINK_END
    project.new_scene("res://scenes/ui/settings_panel.tscn", root=root).save()


def _hud(project, fonts):
    icon_gd = project.scripts.create("res://scripts/icon.gd", read("icon.gd"))
    hud = gd.CanvasLayer(name="HUD", layer=1)
    hud.script = project.scripts.create("res://scripts/hud.gd", read("hud.gd"))
    root = full(hud.add(gd.Control(name="Root", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))
    root.unique_name_in_owner = True
    _vignette(root, "Vignette", 0.45, 0.45)

    def icon(parent, name, shape, color, size=34):
        n = ui(parent, gd.Control(name=name, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
        n.script = icon_gd
        n.vars.shape = shape
        n.vars.color = C(color)
        n.custom_minimum_size = (size, size)
        return n

    cross = icon(root, "Crosshair", "cross", "#ffffff", 24)
    cross.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER)

    tl = ui(root, gd.PanelContainer(name="TopLeft", theme_type_variation="HudPanel"))
    tl.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_LEFT)
    tl.offset_left, tl.offset_top = 24, 20
    tlv = vbox(tl, "VBox", 8)
    hearts = hbox(tlv, "Hearts", 4, unique=True)
    for k in range(4):
        icon(hearts, f"Heart{k}", "heart", "#ff4d6a", 36)
    mrow = hbox(tlv, "ManaRow", 8)
    label(mrow, "MANA", 13, C("#c4b5fd"))
    mana = ui(mrow, gd.ProgressBar(name="Mana", show_percentage=False, value=100, max_value=100), unique=True)
    mana.custom_minimum_size = (170, 12)
    mana.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
    mana.add_theme_stylebox_override("fill", sbf(C("#8b7bff"), 6, (0, 0, 0, 0)))

    tr = ui(root, gd.PanelContainer(name="TopRight", theme_type_variation="HudPanel"))
    tr.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_RIGHT)
    tr.offset_right, tr.offset_top = -24, 20
    trv = vbox(tr, "VBox", 2)
    grow = hbox(trv, "GemRow", 8, align=2)
    icon(grow, "GemIcon", "gem", "#ff5fd2", 30).unique_name_in_owner = True
    label(grow, "0 / 0", 28, C(TEXT), "GemCount", font=fonts["title"])
    label(trv, "0:00.00", 18, C(GOLD), "Timer", align=2)

    fps = label(root, "", 14, C(TEXT, 0.6), "FPS", outline=4)
    fps.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_LEFT)
    fps.offset_left, fps.offset_top, fps.offset_bottom = 16, -30, -10

    slots = ui(root, gd.HBoxContainer(name="Slots", alignment=1, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE),
               unique=True)
    slots.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_BOTTOM)
    slots.offset_left, slots.offset_right, slots.offset_top, slots.offset_bottom = -330, 330, -104, -24
    slots.add_theme_constant_override("separation", 14)
    for kind, keyname, spell, color in (("fire", "LMB", "FIREBOLT", "#ff8a3d"), ("frost", "RMB", "FROST", "#8fe3ff"),
                                        ("wind", "SHIFT", "WIND DASH", "#9dffc2")):
        slot = ui(slots, gd.PanelContainer(name=kind.capitalize(), theme_type_variation="HudPanel"))
        slot.add_theme_stylebox_override("panel", sbf(rgba(0.06, 0.03, 0.14, 0.6), 12, (14, 8, 14, 8),
                                                      C(color, 0.8), (0, 0, 0, 3)))
        slot.custom_minimum_size = (200, 0)
        slot.set_meta("spell_name", spell)
        sv = vbox(slot, "VBox", 0, align=1)
        label(sv, keyname, 13, C(color), align=1, name="Key")
        label(sv, spell, 20, C(TEXT), align=1, name="Name", font=fonts["title"])

    toast = ui(root, gd.VBoxContainer(name="Toast", alignment=1, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE),
               unique=True)
    toast.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_WIDE)
    toast.offset_top, toast.offset_bottom = 110, 230
    toast.add_theme_constant_override("separation", 2)
    label(toast, "", 52, C(GOLD), "ToastTitle", align=1, outline=12, font=fonts["title"])
    label(toast, "", 20, C(TEXT), "ToastSub", align=1, outline=8)

    fade = ui(hud, gd.ColorRect(name="Fade", color=rgba(0.04, 0.02, 0.1, 1), mouse_filter=gd.Control.MOUSE_FILTER_IGNORE),
              unique=True)
    full(fade)
    project.new_scene("res://scenes/ui/hud.tscn", root=hud).save()


def _pause(project, fonts):
    layer = gd.CanvasLayer(name="PauseMenu", layer=10)
    layer.script = project.scripts.create("res://scripts/pause_menu.gd", read("pause_menu.gd"))
    root = full(layer.add(gd.Control(name="Root")))
    _blur_rect(root)
    center = full(ui(root, gd.CenterContainer(name="Center")))
    v = vbox(center, "VBox", 18, align=1)
    label(v, "PAUSED", 64, C(GOLD), align=1, font=fonts["title"])
    buttons = vbox(v, "Buttons", 10, unique=True)
    for text, name in (("RESUME", "Resume"), ("SETTINGS", "SettingsButton"), ("RESTART LEVEL", "Restart"),
                       ("MAIN MENU", "Quit")):
        button(buttons, text, name, 320, 54, align=1)
    settings = project.load("res://scenes/ui/settings_panel.tscn", gd.PackedScene).instantiate()
    ui(v, settings, unique=True)
    settings.name = "Settings"
    project.new_scene("res://scenes/ui/pause_menu.tscn", root=layer).save()


def _victory(project, fonts):
    layer = gd.CanvasLayer(name="Victory", layer=9)
    layer.script = project.scripts.create("res://scripts/victory.gd", read("victory.gd"))
    root = full(layer.add(gd.Control(name="Root")))
    _vignette(root, "Vignette", 0.7, 0.2)
    center = full(ui(root, gd.CenterContainer(name="Center")))
    panel = ui(center, gd.PanelContainer(name="Panel"), unique=True)
    panel.custom_minimum_size = (600, 0)
    v = vbox(panel, "VBox", 10)
    label(v, "ASCENDED!", 72, C(GOLD), "Title", align=1, font=fonts["title"])
    label(v, "The Dawn Crystal is yours. The Sky Isles glow again.", 18, C(TEXT, 0.75), align=1)
    ui(v, gd.HSeparator(name="Sep"))
    label(v, "APPRENTICE", 30, C(ACCENT), "Rank", align=1, font=fonts["title"])
    grid = ui(v, gd.GridContainer(name="Stats", columns=2))
    grid.size_flags_horizontal = gd.Control.SIZE_SHRINK_CENTER
    grid.add_theme_constant_override("h_separation", 80)
    grid.add_theme_constant_override("v_separation", 8)
    for caption, name in (("TIME", "Time"), ("GEMS", "Gems"), ("FALLS", "Falls")):
        label(grid, caption, 17, C(TEXT, 0.6), custom_minimum_size=(160, 0))
        label(grid, "0", 22, C(TEXT), name, align=2, custom_minimum_size=(140, 0))
    ui(v, gd.HSeparator(name="Sep2"))
    label(v, "", 18, C(GOLD), "Best", align=1)
    row = hbox(v, "Buttons", 14, align=1)
    button(row, "PLAY AGAIN", "Again", 230, 54, align=1)
    button(row, "MAIN MENU", "Menu", 230, 54, align=1)
    project.new_scene("res://scenes/ui/victory.tscn", root=layer).save()


def _ui_scenes(project, fonts) -> None:
    PROJECT["vignette"] = project.load("res://shaders/vignette.gdshader")
    PROJECT["blur"] = project.load("res://shaders/blur.gdshader")
    _settings_panel(project, fonts)
    _hud(project, fonts)
    _pause(project, fonts)
    _victory(project, fonts)


# --- the level, its autopilot route, and the menu ---------------------------------------------

def _route() -> list[tuple[str, tuple, dict]]:
    """The autopilot's way through the level: (action, position, metadata)."""
    r: list[tuple[str, tuple, dict]] = [
        ("walk", (0, 0, 2), {}),
        ("walk", (0, 0, -4.5), {}),
        ("cast", (0, 0, 0), dict(spell="fire", target="World/Things/Braziers/BrazierL", until="lit", aim_y=1.4)),
        ("cast", (0, 0, 0), dict(spell="fire", target="World/Things/Braziers/BrazierR", until="lit", aim_y=1.4)),
        ("wait", (0, 0, -8.5), dict(t=2.2)),
        ("walk", (0, 0, -10.8), dict(shot="stones_risen", shot_delay=0.1)),
    ]
    for n in ("Stone1", "Stone2", "Stone3", "Stone4"):
        x, y, z = ISLANDS[n][:3]
        r.append(("jump", (x, y, z), {}))
    r += [
        ("jump", (-2.5, 3.5, -41.5), {}),
        ("walk", (-2, 3.5, -42.6), dict(cp=1)),
        ("walk", (-1, 3.5, -47), {}),
        ("cast", (0, 0, 0), dict(spell="fire", target="World/Things/Enemies/Sentinel0", until="dead", aim_y=1.9)),
        ("walk", (4, 3.5, -50.2), {}),
        ("walk", (0, 3.5, -56.6), {}),
    ]
    for _, z in FLOES:
        r.append(("cast", (0, WATER_Y, z), dict(spell="frost")))
    for k, (x, z) in enumerate(FLOES):
        r.append(("jump", (x, WATER_Y + 0.25, z), dict(dj=False, **(dict(shot="lake_ice") if k == 1 else {}))))
    cl = ISLANDS["Cliffs"]
    r += [
        ("jump", (0, cl[1], -84.5), dict(dj=False)),
        ("walk", (-1.5, cl[1], -86.4), dict(cp=2)),
        ("walk", (3, cl[1], -92.8), {}),
        ("walk", (0, cl[1], -98.8), {}),
    ]
    hx, hy, hz = MOVER["home"]
    oz = MOVER["offset"][2]
    vt = ISLANDS["Vent"]
    r += [
        ("wait_platform", (0, cl[1], -98.8), dict(platform="World/MovingPlatform", near=gd.Vector3(hx, hy, hz),
                                                  tol=0.25)),
        ("jump", (hx, hy + 0.3, hz - 0.6), dict(dj=False)),
        ("wait_platform", (0, 0, 0), dict(platform="World/MovingPlatform", near=gd.Vector3(hx, hy, hz + oz),
                                          tol=0.2, stay=True)),
        ("jump", (0, vt[1], vt[2] + vt[4] - 2.0), dict(dj=True, dash=True, shot="dash", shot_delay=0.75)),
        ("walk", (1.6, vt[1], -124), dict(cp=3)),
    ]
    ux, uy, uz, _, uh = UPDRAFT
    sc = ISLANDS["Sanctum"]
    r += [
        ("walk", (ux, uy, uz), {}),
        ("rise", (ux, uy + uh - 1.0, uz), dict(shot="updraft", shot_delay=0.8)),
        ("air", (0, sc[1], -139.5), dict(dj=True)),
        ("walk", (2.5, sc[1], -138.6), dict(cp=4)),
        ("walk", (0, sc[1], -141.2), {}),
    ]
    for k, (x, y, z, _) in enumerate(spiral_platforms()):
        r.append(("jump", (x, y, z), dict(dj=True, **(dict(shot="spiral") if k == 5 else {}))))
    tx, ty, tz, _, th = TOWER
    r.append(("jump", (tx, ty + th, tz), dict(dj=True)))
    return r


def _level(project, outlines) -> None:
    lv = gd.Node3D(name="Level")
    lv.script = project.scripts.create("res://scripts/level.gd", read("level.gd"))
    lv.add(project.load("res://scenes/world.tscn", gd.PackedScene).instantiate(), name="World")
    lv.add(project.load("res://scenes/player.tscn", gd.PackedScene).instantiate(), name="Player", position=(0, 0.2, 6))
    ap = lv.add(gd.Node(name="Autopilot"))
    ap.script = project.scripts.create("res://scripts/autopilot.gd", read("autopilot.gd"))
    route = lv.add(gd.Node3D(name="Route"))
    with project.batch():
        for k, (act, pos, meta) in enumerate(_route()):
            m = route.add(gd.Marker3D(name=f"P{k:02d}_{act}", position=pos))
            m.set_meta("do", act)
            for name, value in meta.items():
                m.set_meta(name, value)
    for name, scene in (("HUD", "hud"), ("PauseMenu", "pause_menu"), ("Victory", "victory")):
        lv.add(project.load(f"res://scenes/ui/{scene}.tscn", gd.PackedScene).instantiate(), name=name)
    cam = lv.add(gd.Camera3D(name="FinishCamera", fov=60.0, position=(0, 40, -140)))
    cam.script = project.scripts.create("res://scripts/finish_camera.gd", read("finish_camera.gd"))
    tx, ty, tz, _, th = TOWER
    cam.vars.center = gd.Vector3(tx, ty + th + 1.0, tz)
    project.new_scene("res://scenes/level.tscn", root=lv).save()
    del outlines


def _menu(project, fonts) -> None:
    menu = gd.Node3D(name="MainMenu")
    menu.script = project.scripts.create("res://scripts/main_menu.gd", read("main_menu.gd"))
    menu.add(project.load("res://scenes/world.tscn", gd.PackedScene).instantiate(), name="World")
    cam = menu.add(gd.Camera3D(name="Camera", fov=55.0, current=True, far=900.0, position=(60, 25, -20)))
    cam.script = project.scripts.create("res://scripts/menu_camera.gd", read("menu_camera.gd"))
    layer = menu.add(gd.CanvasLayer(name="UI"))
    root = full(layer.add(gd.Control(name="Root")))
    grad = gd.Gradient(offsets=gd.PackedFloat32Array([0.0, 0.4, 0.75]),
                       colors=gd.PackedColorArray([rgba(0.06, 0.03, 0.15, 0.9), rgba(0.06, 0.03, 0.15, 0.6),
                                                   rgba(0.06, 0.03, 0.15, 0.0)]))
    full(ui(root, gd.TextureRect(name="Shade", texture=gd.GradientTexture2D(gradient=grad, width=256, height=4),
                                 expand_mode=1, stretch_mode=0, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))
    _vignette(root, "Vignette", 0.55, 0.4)

    col_ = ui(root, gd.VBoxContainer(name="MenuColumn"), unique=True)
    col_.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_LEFT)
    col_.offset_left = 90
    col_.offset_top, col_.offset_bottom = -300, 300
    col_.add_theme_constant_override("separation", 0)
    label(col_, "A  LOW-POLY  SPELL  PLATFORMER", 16, C(ACCENT))
    title = label(col_, "ARCANE\nASCENT", 96, C(GOLD), font=fonts["title"], outline=18, name="Title")
    title.add_theme_constant_override("line_spacing", -20)
    label(col_, "Climb the Sky Isles. Learn three spells. Claim the Dawn Crystal.", 18, C(TEXT, 0.75))
    ui(col_, gd.Control(name="Spacer", custom_minimum_size=(0, 34)))
    buttons = vbox(col_, "Buttons", 10)
    for text, name in (("PLAY", "Play"), ("HOW TO PLAY", "HowTo"), ("SETTINGS", "SettingsButton"), ("QUIT", "Quit")):
        button(buttons, text, name, 360, 58)
    ui(col_, gd.Control(name="Spacer2", custom_minimum_size=(0, 22)))
    label(col_, "", 15, C(TEXT, 0.6), "Best")
    ver = label(root, "v1.0  ·  Godot 4.6  ·  built with GDWeaver", 13, C(TEXT, 0.4), align=2)
    ver.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_RIGHT)
    ver.offset_left, ver.offset_top, ver.offset_right, ver.offset_bottom = -420, -56, -36, -36

    host = ui(root, gd.CenterContainer(name="PanelHost", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
    host.set_anchors_and_offsets_preset(gd.Control.PRESET_RIGHT_WIDE)
    host.anchor_left = 0.42
    host.offset_left, host.offset_right = 0, -40
    how = ui(host, gd.PanelContainer(name="HowToPanel"), unique=True)
    how.custom_minimum_size = (640, 0)
    hv = vbox(how, "VBox", 12)
    label(hv, "HOW TO PLAY", 36, C(GOLD), font=fonts["title"])
    ui(hv, gd.HSeparator(name="Sep"))
    grid = ui(hv, gd.GridContainer(name="Keys", columns=2))
    grid.add_theme_constant_override("h_separation", 20)
    grid.add_theme_constant_override("v_separation", 8)
    for keys, what in (("W A S D", "Move (relative to the camera)"), ("MOUSE", "Turn the camera, aim"),
                       ("SPACE", "Jump · press again in the air to double jump"),
                       ("LEFT CLICK", "Firebolt: braziers, slimes, sentinels"),
                       ("RIGHT CLICK", "Frost: ice rafts on water, freeze enemies"),
                       ("SHIFT", "Wind Dash: once per jump"), ("ESC", "Pause")):
        k = label(grid, keys, 16, None, theme_type_variation="KeyLabel", align=1)
        k.custom_minimum_size = (170, 0)
        label(grid, what, 18, C(TEXT, 0.85))
    ui(hv, gd.HSeparator(name="Sep2"))
    label(hv, "You start with Firebolt and learn Frost and Wind Dash from tomes along the way. Spells cost mana, "
              "which refills quickly. Rune stones are checkpoints: fall, or lose all four hearts, and you return to "
              "the last one you touched. Gems are optional, but an Archmage finds them all without falling.",
          16, C(TEXT, 0.7), autowrap_mode=3, custom_minimum_size=(580, 0))
    back = button(hv, "BACK", "HowToBack", 160, 48)
    back.size_flags_horizontal = gd.Control.SIZE_SHRINK_END
    settings = project.load("res://scenes/ui/settings_panel.tscn", gd.PackedScene).instantiate()
    ui(host, settings, unique=True)
    settings.name = "Settings"
    fade = ui(root, gd.ColorRect(name="Fade", color=rgba(0.04, 0.02, 0.1, 1), mouse_filter=gd.Control.MOUSE_FILTER_IGNORE),
              unique=True)
    full(fade)
    project.new_scene("res://scenes/main_menu.tscn", root=menu).save()
    project.settings["application/run/main_scene"] = "res://scenes/main_menu.tscn"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    out = build(sys.argv[1])
    print(f"built {out}; run: godot --path {out}")
