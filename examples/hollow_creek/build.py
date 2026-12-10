"""Build HOLLOW CREEK, a low-poly first-person zombie survival shooter, with the godot_sdk
authoring API.

    python examples/hollow_creek/build.py /path/to/new_folder

One level: a crossroads at sundown with a barricaded plaza, houses, a chapel and
graveyard, a barn and water tower and a gas station, ringed by a fence and pine forest.
Survive six waves of walkers, runners and brutes. Three weapons (sidearm, carbine and a
shotgun unlocked after wave 2), aim-down-sights, recoil, headshots, a once-per-wave
supply crate, ammo and medkit drops, a main menu, settings, pause and an end screen.

Every scene, material, theme and setting is created here through Godot itself; the
gameplay is native GDScript in gd/. The result is an ordinary Godot 4.6 project: open it
in the editor and press F5, or run `godot --path <folder>`. Test hooks:
`-- --autopilot` (plays itself), `--wave=N` (start at wave N), `--capture=<dir>`
(screenshots, needs a window).
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

import godot_sdk as gd

HERE = Path(__file__).resolve().parent
GD = HERE / "gd"
TAU = math.tau
FENCE = 34.0          # fence line, metres from the centre on each side
BOUND = 36.5          # invisible walls that keep the player in
ROAD_HALF = 3.5

# --- palette (flat-shaded ShaderMaterials, saved once and shared) -------------------------
# name: (albedo, roughness, emission, emission energy, metallic)
PALETTE = {
    "grass": ("#55703a", 1.0), "grass_dark": ("#46602f", 1.0), "dirt": ("#6b5236", 1.0),
    "asphalt": ("#34353a", 0.95), "road_line": ("#c9a640", 0.8), "concrete": ("#8d8a82", 0.95),
    "sandbag": ("#9c8c63", 1.0), "jersey": ("#a8a398", 0.95),
    "wood": ("#7a5434", 0.9), "wood_dark": ("#4f3622", 0.9), "plank": ("#8d6a45", 0.9),
    "house_beige": ("#b5a687", 0.95), "house_blue": ("#6f8290", 0.95), "chapel": ("#cfc5ad", 0.95),
    "roof_red": ("#6e3428", 0.9), "roof_slate": ("#3a3e48", 0.9), "barn_red": ("#8e2f25", 0.95),
    "trim": ("#d8d2c4", 0.9), "window": ("#1b2026", 0.3),
    "window_lit": ("#ffcf7a", 0.5, "#ffb347", 2.2), "door": ("#4a3222", 0.9),
    "metal": ("#5a5d62", 0.5, None, 0.0, 0.6), "metal_dark": ("#2b2d31", 0.5, None, 0.0, 0.5),
    "rust": ("#7a4a2e", 0.9), "car_red": ("#8a2f2a", 0.6), "car_blue": ("#3d5a80", 0.6),
    "car_white": ("#c9c5bc", 0.6), "car_green": ("#4f6b4a", 0.6), "car_yellow": ("#b8933a", 0.6),
    "glass": ("#1d262e", 0.15), "tire": ("#1b1b1d", 0.9), "trunk": ("#5a3e2a", 1.0),
    "pine": ("#2f4f2e", 1.0), "leaf": ("#5a7a36", 1.0), "rock": ("#76746e", 1.0),
    "mountain": ("#3a4650", 1.0), "tomb": ("#8b8a86", 0.95), "hay": ("#c9a54a", 1.0),
    "barrel_red": ("#8c2a22", 0.7), "barrel_blue": ("#2f4d70", 0.7), "crate": ("#8a6a3c", 0.9),
    "crate_green": ("#4d5a35", 0.85), "lamp_glow": ("#ffe8c0", 0.5, "#ffc477", 4.0),
    "fire": ("#ff9a3a", 0.5, "#ff6a1a", 5.0), "ember": ("#ffb060", 0.5, "#ff7a20", 6.0),
    "sign": ("#d63a2a", 0.5, "#ff3a20", 1.8), "pump": ("#b0362a", 0.6), "white": ("#e8e4dc", 0.8),
    "medkit_red": ("#c0392b", 0.7), "ammo_stripe": ("#d9b740", 0.7),
    "lamp_white": ("#ffffff", 0.5, "#ffffff", 3.0),
    # zombies: skin and shirt are tinted per instance (see zombie.gd)
    "z_skin": ("#9aa88a", 0.9), "z_shirt": ("#8c8c8c", 1.0), "z_pants": ("#3b3f4a", 1.0),
    "z_shoe": ("#24211f", 1.0), "z_hair": ("#2a2420", 1.0), "z_mouth": ("#2a1212", 1.0),
    "z_eye": ("#ff3a20", 0.5, "#ff2a10", 5.0), "z_eye_brute": ("#ffa020", 0.5, "#ff8a10", 6.0),
    "z_blood": ("#5a1010", 0.6),
    # first-person weapons and hands
    "gun_metal": ("#2a2c30", 0.45, None, 0.0, 0.6), "gun_polymer": ("#33352f", 0.8),
    "gun_olive": ("#4d5236", 0.85), "gun_wood": ("#7a4a2a", 0.7), "skin": ("#c49a7a", 0.9),
    "sleeve": ("#3e4a32", 1.0), "glove": ("#2a2a28", 0.9), "sight": ("#e0ff60", 0.5, "#c8ff40", 2.0),
}
M: dict = {}  # name -> saved ShaderMaterial


def C(color: str, a: float | None = None):
    c = gd.Color(color)
    return c if a is None else gd.Color(c.r, c.g, c.b, a)


def rgba(r: float, g: float, b: float, a: float = 1.0):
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


def ball(parent, name, r, pos, m, seg=7, rings=4, **kw):
    mesh = gd.SphereMesh(radius=r, height=r * 2, radial_segments=seg, rings=rings, material=M[m])
    return part(parent, name, mesh, pos, **kw)


def solid(parent, name, pos=(0, 0, 0), rot=(0, 0, 0)):
    return parent.add(gd.StaticBody3D(name=name, position=pos, rotation=rot))


def col_box(body, size, pos=(0, 0, 0), rot=(0, 0, 0)):
    return body.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=size), position=pos, rotation=rot))


def col_cyl(body, r, h, pos=(0, 0, 0)):
    return body.add(gd.CollisionShape3D(shape=gd.CylinderShape3D(radius=r, height=h), position=pos))


# --- UI helpers -----------------------------------------------------------------------------

def ui(parent, node, unique=False, in_container=False, **props):
    n = parent.add(node)
    if unique:
        n.unique_name_in_owner = True
    if in_container:
        n.layout_mode = 2
    for k, v in props.items():
        setattr(n, k, v)
    return n


def label(parent, text, size=20, color=None, unique_name=None, align=0, outline=0, font=None,
          in_container=True, **props):
    lb = gd.Label(name=unique_name or "Label", text=text, horizontal_alignment=align)
    n = ui(parent, lb, unique=unique_name is not None, in_container=in_container, **props)
    n.add_theme_font_size_override("font_size", size)
    if color is not None:
        n.add_theme_color_override("font_color", color)
    if outline:
        n.add_theme_constant_override("outline_size", outline)
        n.add_theme_color_override("font_outline_color", rgba(0, 0, 0, 0.75))
    if font is not None:
        n.add_theme_font_override("font", font)
    return n


def button(parent, text, unique_name, width=340, height=56, align=0):
    b = ui(parent, gd.Button(name=unique_name, text=text, alignment=align), unique=True, in_container=True)
    b.custom_minimum_size = (width, height)
    return b


def full(node):
    node.set_anchors_and_offsets_preset(gd.Control.PRESET_FULL_RECT)
    return node


def vbox(parent, name, sep=10, unique=False, in_container=True, align=0):
    v = ui(parent, gd.VBoxContainer(name=name, alignment=align), unique=unique, in_container=in_container)
    v.add_theme_constant_override("separation", sep)
    return v


def hbox(parent, name, sep=10, unique=False, in_container=True, align=0):
    h = ui(parent, gd.HBoxContainer(name=name, alignment=align), unique=unique, in_container=in_container)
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
        sb.shadow_color = rgba(0, 0, 0, 0.45)
        sb.shadow_size = shadow
    return sb


ACCENT = "#e5532d"
GOLD = "#f2c14e"
TEXT = "#ece6da"


# --- the build ------------------------------------------------------------------------------

def build(path: str | Path, godot: str | None = None) -> Path:
    rng = random.Random(7)
    with gd.open_project(path, create=True, name="Hollow Creek", godot=godot) as project:
        s = project.scripts
        s.create("res://scripts/game_state.gd", read("game_state.gd"))
        # Scripts below use the Game autoload; Godot binds autoload names at startup.
        project.settings["autoload/Game"] = "*res://scripts/game_state.gd"
        project.restart()
        _settings(project)
        _materials(project)
        fonts = _theme(project)
        _fx(project)
        _zombies(project)
        _pickups(project)
        _crate(project)
        _world(project, rng)
        _player(project)
        _ui_scenes(project, fonts)
        _game(project)
        _menu(project, fonts)
    return Path(path)


def key(code: int):
    return gd.InputEventKey(physical_keycode=code)


def mouse(button_index: int):
    return gd.InputEventMouseButton(button_index=button_index)


def _settings(project) -> None:
    actions = {
        "move_forward": [key(gd.KEY_W), key(gd.KEY_UP)],
        "move_back": [key(gd.KEY_S), key(gd.KEY_DOWN)],
        "move_left": [key(gd.KEY_A), key(gd.KEY_LEFT)],
        "move_right": [key(gd.KEY_D), key(gd.KEY_RIGHT)],
        "jump": [key(gd.KEY_SPACE)],
        "sprint": [key(gd.KEY_SHIFT)],
        "reload": [key(gd.KEY_R)],
        "interact": [key(gd.KEY_E), key(gd.KEY_F)],
        "fire": [mouse(gd.MOUSE_BUTTON_LEFT)],
        "aim": [mouse(gd.MOUSE_BUTTON_RIGHT)],
        "weapon_1": [key(gd.KEY_1)],
        "weapon_2": [key(gd.KEY_2)],
        "weapon_3": [key(gd.KEY_3)],
        "next_weapon": [mouse(gd.MOUSE_BUTTON_WHEEL_DOWN), key(gd.KEY_Q)],
        "prev_weapon": [mouse(gd.MOUSE_BUTTON_WHEEL_UP)],
        "pause": [key(gd.KEY_ESCAPE), key(gd.KEY_P)],
    }
    project.settings.update({
        "application/config/description": "A low-poly zombie survival shooter. Hold the crossroads for six waves.",
        "display/window/size/viewport_width": 1280,
        "display/window/size/viewport_height": 720,
        "display/window/size/window_width_override": 1600,
        "display/window/size/window_height_override": 900,
        "display/window/stretch/mode": "canvas_items",
        "display/window/stretch/aspect": "expand",
        "physics/common/physics_ticks_per_second": 120,
        "rendering/anti_aliasing/quality/msaa_3d": 2,
        "layer_names/3d_physics/layer_1": "world",
        "layer_names/3d_physics/layer_2": "player",
        "layer_names/3d_physics/layer_3": "zombies",
        "layer_names/3d_physics/layer_5": "player_bounds",
        **{f"input/{name}": {"deadzone": 0.5, "events": events} for name, events in actions.items()},
    })


def _materials(project) -> None:
    project.save(gd.Shader(code=read("flat.gdshader")), "res://shaders/flat.gdshader")
    flat = project.load("res://shaders/flat.gdshader")
    for name, spec in PALETTE.items():
        color, rough = spec[0], spec[1]
        emission = spec[2] if len(spec) > 2 else None
        energy = spec[3] if len(spec) > 3 else 0.0
        metallic = spec[4] if len(spec) > 4 else 0.0
        m = gd.ShaderMaterial(shader=flat)
        m.set_shader_parameter("albedo", C(color))
        m.set_shader_parameter("roughness", rough)
        if metallic:
            m.set_shader_parameter("metallic", metallic)
        if emission:
            m.set_shader_parameter("emission", C(emission))
            m.set_shader_parameter("emission_energy", energy)
        M[name] = project.load(project.save(m, f"res://materials/{name}.tres"))
    # Canvas shaders for the UI.
    project.save(gd.Shader(code=VIGNETTE), "res://shaders/vignette.gdshader")
    project.save(gd.Shader(code=BLUR), "res://shaders/blur.gdshader")


VIGNETTE = """shader_type canvas_item;
// Darkened (or blood-red) screen edges. `intensity` is driven by the HUD.
uniform vec4 color : source_color = vec4(0.0, 0.0, 0.0, 1.0);
uniform float intensity = 0.5;
uniform float inner = 0.35;

void fragment() {
	vec2 uv = UV - 0.5;
	uv.x *= 1.3;
	float d = length(uv) * 1.6;
	COLOR = vec4(color.rgb, smoothstep(inner, 1.05, d) * intensity);
}
"""

BLUR = """shader_type canvas_item;
// Frosted backdrop for menus over the game: blurred, darkened screen.
uniform sampler2D screen_tex : hint_screen_texture, filter_linear_mipmap;
uniform float lod = 3.0;
uniform vec4 tint : source_color = vec4(0.02, 0.02, 0.03, 0.6);

void fragment() {
	vec3 c = textureLod(screen_tex, SCREEN_UV, lod).rgb;
	COLOR = vec4(mix(c, tint.rgb, tint.a), 1.0);
}
"""


def _theme(project) -> dict:
    body_font = gd.FontVariation(variation_embolden=0.35)
    title_font = gd.FontVariation(variation_embolden=1.1, spacing_glyph=2)
    body_font = project.load(project.save(body_font, "res://ui/font_body.tres"))
    title_font = project.load(project.save(title_font, "res://ui/font_title.tres"))

    t = gd.Theme(default_font=body_font, default_font_size=20)
    accent, gold = C(ACCENT), C(GOLD)
    # Buttons: dark slabs with an accent edge; filled with the accent on hover.
    t.set_stylebox("normal", "Button", sbf(rgba(0.07, 0.075, 0.09, 0.82), 3, (24, 12, 24, 12),
                                           rgba(1, 1, 1, 0.14), (3, 0, 0, 0)))
    t.set_stylebox("hover", "Button", sbf(C(ACCENT, 0.95), 3, (30, 12, 18, 12), C("#ffd2a8"), (3, 0, 0, 0)))
    t.set_stylebox("pressed", "Button", sbf(C("#9a2f17"), 3, (30, 12, 18, 12), C("#ffd2a8"), (3, 0, 0, 0)))
    t.set_stylebox("hover_pressed", "Button", sbf(C("#9a2f17"), 3, (30, 12, 18, 12), C("#ffd2a8"), (3, 0, 0, 0)))
    t.set_stylebox("focus", "Button", sbf(rgba(0, 0, 0, 0), 3, (0, 0, 0, 0), C(GOLD, 0.8), (3, 0, 0, 0), draw_center=False))
    t.set_stylebox("disabled", "Button", sbf(rgba(0.07, 0.075, 0.09, 0.5), 3, (24, 12, 24, 12)))
    for name, color in [("font_color", C(TEXT)), ("font_hover_color", C("#ffffff")),
                        ("font_pressed_color", C("#ffffff")), ("font_focus_color", C("#ffffff")),
                        ("font_hover_pressed_color", C("#ffffff")), ("font_disabled_color", rgba(1, 1, 1, 0.3))]:
        t.set_color(name, "Button", color)
    t.set_font_size("font_size", "Button", 22)
    # Check buttons and option buttons keep a lighter look.
    empty = gd.StyleBoxEmpty()
    for st in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
        t.set_stylebox(st, "CheckButton", empty)
    t.set_stylebox("focus", "CheckButton", sbf(rgba(0, 0, 0, 0), 3, (0, 0, 0, 0), C(GOLD, 0.6), (0, 0, 0, 2), draw_center=False))
    for st, bg in [("normal", rgba(1, 1, 1, 0.07)), ("hover", C(ACCENT, 0.9)), ("pressed", C("#9a2f17")),
                   ("focus", rgba(0, 0, 0, 0))]:
        sb = sbf(bg, 3, (14, 6, 14, 6))
        if st == "focus":
            sb = sbf(rgba(0, 0, 0, 0), 3, (14, 6, 14, 6), C(GOLD, 0.7), (1, 1, 1, 1), draw_center=False)
        t.set_stylebox(st, "OptionButton", sb)
    t.set_font_size("font_size", "OptionButton", 18)
    t.set_stylebox("panel", "PopupMenu", sbf(rgba(0.06, 0.065, 0.08, 0.98), 4, (6, 6, 6, 6), rgba(1, 1, 1, 0.1), (1, 1, 1, 1)))
    t.set_stylebox("hover", "PopupMenu", sbf(C(ACCENT, 0.9), 2, (10, 4, 10, 4)))
    t.set_font_size("font_size", "PopupMenu", 18)
    # Panels.
    t.set_stylebox("panel", "PanelContainer", sbf(rgba(0.035, 0.04, 0.05, 0.9), 6, (32, 28, 32, 28),
                                                  rgba(1, 1, 1, 0.08), (1, 1, 1, 1), shadow=18))
    t.set_type_variation("HudPanel", "PanelContainer")
    t.set_stylebox("panel", "HudPanel", sbf(rgba(0.02, 0.02, 0.025, 0.5), 4, (18, 12, 18, 12),
                                            rgba(1, 1, 1, 0.07), (0, 0, 0, 2)))
    t.set_type_variation("KeyLabel", "Label")
    t.set_stylebox("normal", "KeyLabel", sbf(rgba(1, 1, 1, 0.06), 4, (10, 3, 10, 3), C(GOLD, 0.6), (1, 1, 1, 2)))
    t.set_color("font_color", "KeyLabel", gold)
    t.set_font_size("font_size", "KeyLabel", 16)
    t.set_color("font_color", "Label", C(TEXT))
    # Sliders and bars.
    t.set_stylebox("slider", "HSlider", sbf(rgba(1, 1, 1, 0.14), 3, (0, 3, 0, 3)))
    t.set_stylebox("grabber_area", "HSlider", sbf(accent, 3, (0, 3, 0, 3)))
    t.set_stylebox("grabber_area_highlight", "HSlider", sbf(C("#ff7a50"), 3, (0, 3, 0, 3)))
    t.set_stylebox("background", "ProgressBar", sbf(rgba(0, 0, 0, 0.5), 2, (0, 0, 0, 0)))
    t.set_stylebox("fill", "ProgressBar", sbf(accent, 2, (0, 0, 0, 0)))
    t.set_stylebox("separator", "HSeparator", sbf(rgba(1, 1, 1, 0.1), 0, (0, 1, 0, 1)))
    t.set_constant("separation", "HSeparator", 18)
    project.save(t, "res://ui/theme.tres")
    project.settings["gui/theme/custom"] = "res://ui/theme.tres"
    return {"body": body_font, "title": title_font}


# --- effects --------------------------------------------------------------------------------

def _particles(name, amount, lifetime, m, size, vel, spread=40.0, direction=(0, 0, -1),
               gravity=(0, -12, 0), sphere=0.0, scale=(0.5, 1.3)):
    std = gd.StandardMaterial3D(albedo_color=C(m[0]), roughness=0.8)
    if len(m) > 1:
        std.emission_enabled = True
        std.emission = C(m[1])
        std.emission_energy_multiplier = m[2]
    p = gd.CPUParticles3D(name=name, amount=amount, lifetime=lifetime, one_shot=True, explosiveness=1.0,
                          emitting=False, mesh=gd.BoxMesh(size=(size, size, size), material=std),
                          direction=direction, spread=spread, initial_velocity_min=vel[0],
                          initial_velocity_max=vel[1], gravity=gravity, scale_amount_min=scale[0],
                          scale_amount_max=scale[1], cast_shadow=0)
    if sphere:
        p.emission_shape = gd.CPUParticles3D.EMISSION_SHAPE_SPHERE
        p.emission_sphere_radius = sphere
    return p


def _fx(project) -> None:
    fx_gd = project.scripts.create("res://scripts/fx.gd", read("fx.gd"))
    tracer_gd = project.scripts.create("res://scripts/tracer.gd", read("tracer.gd"))

    def one_shot(path, name, lifetime, *particles):
        root = gd.Node3D(name=name)
        root.script = fx_gd
        root.vars.lifetime = lifetime
        for p in particles:
            root.add(p)
        project.new_scene(path, root=root).save()

    one_shot("res://scenes/fx/blood.tscn", "Blood", 1.0,
             _particles("Spray", 16, 0.5, ("#8a120c",), 0.05, (2.0, 5.0), 35.0, scale=(0.4, 1.0)),
             _particles("Mist", 8, 0.3, ("#a01812",), 0.08, (0.5, 1.5), 80.0, gravity=(0, -2, 0), scale=(0.4, 1.0)))
    one_shot("res://scenes/fx/impact.tscn", "Impact", 0.8,
             _particles("Dust", 10, 0.5, ("#8a7a62",), 0.08, (1.0, 3.0), 45.0, gravity=(0, -6, 0)),
             _particles("Sparks", 6, 0.18, ("#ffd27a", "#ffb040", 6.0), 0.025, (4.0, 8.0), 50.0, gravity=(0, -9, 0)))
    one_shot("res://scenes/fx/dirt.tscn", "Dirt", 1.8,
             _particles("Clods", 26, 1.1, ("#4a3726",), 0.14, (2.0, 4.5), 35.0, direction=(0, 1, 0), sphere=0.5),
             _particles("Dust", 14, 1.4, ("#7a6650",), 0.22, (0.5, 1.5), 70.0, direction=(0, 1, 0),
                        gravity=(0, -1, 0), sphere=0.6))
    tracer = gd.Node3D(name="Tracer")
    tracer.script = tracer_gd
    tracer.add(gd.MeshInstance3D(name="Streak", cast_shadow=0, mesh=gd.BoxMesh(size=(0.012, 0.012, 1.0), material=gd.StandardMaterial3D(
        shading_mode=gd.BaseMaterial3D.SHADING_MODE_UNSHADED, albedo_color=C("#ffe6a0")))))
    project.new_scene("res://scenes/fx/tracer.tscn", root=tracer).save()


# --- zombies --------------------------------------------------------------------------------

ZOMBIE_KINDS = {
    #          scale  speed  hp    dmg   range windup cool score anim  hair
    "walker": (1.00, 2.3, 60.0, 12.0, 1.6, 0.50, 1.0, 100, 1.0, True),
    "runner": (0.94, 5.2, 38.0, 9.0, 1.5, 0.30, 0.8, 120, 1.7, False),
    "brute": (1.45, 1.75, 320.0, 28.0, 2.2, 0.70, 1.4, 400, 0.8, True),
}


def _zombies(project) -> None:
    zombie_gd = project.scripts.create("res://scripts/zombie.gd", read("zombie.gd"))
    for kind, (sc, speed, hp, dmg, reach, windup, cool, score, anim, hair) in ZOMBIE_KINDS.items():
        z = gd.CharacterBody3D(name=kind.capitalize(), collision_layer=4, collision_mask=1 | 2 | 4)
        z.script = zombie_gd
        z.vars.kind = kind
        z.vars.max_health = hp
        z.vars.speed = speed
        z.vars.damage = dmg
        z.vars.attack_range = reach
        z.vars.attack_windup = windup
        z.vars.attack_cooldown = cool
        z.vars.score_value = score
        z.vars.anim_rate = anim
        z.add(gd.CollisionShape3D(name="BodyShape", shape=gd.CapsuleShape3D(radius=0.32 * sc, height=1.5 * sc),
                                  position=(0, 0.75 * sc, 0)))
        z.add(gd.CollisionShape3D(name="HeadShape", shape=gd.SphereShape3D(radius=0.22 * sc),
                                  position=(0, 1.72 * sc, -0.16 * sc)))
        z.add(gd.NavigationAgent3D(name="Agent", path_desired_distance=0.8, target_desired_distance=1.0,
                                   radius=0.45 * sc, path_max_distance=4.0))
        model = z.add(gd.Node3D(name="Model", scale=(sc, sc, sc)))
        hips = model.add(gd.Node3D(name="Hips", position=(0, 0.95, 0)))
        box(hips, "PantsHip", (0.46, 0.22, 0.26), (0, 0.02, 0), "z_pants")
        for side, x in (("L", -0.12), ("R", 0.12)):
            leg = hips.add(gd.Node3D(name=f"Leg{side}", position=(x, 0, 0)))
            box(leg, f"Pants{side}", (0.18, 0.86, 0.2), (0, -0.45, 0), "z_pants")
            box(leg, f"Foot{side}", (0.19, 0.1, 0.3), (0, -0.9, -0.05), "z_shoe")
        torso = hips.add(gd.Node3D(name="Torso", position=(0, 0.08, 0), rotation=(-0.22, 0, 0)))
        box(torso, "ShirtTorso", (0.5, 0.62, 0.28), (0, 0.31, 0), "z_shirt")
        box(torso, "SkinBelly", (0.22, 0.16, 0.02), (0.09, 0.14, -0.145), "z_skin")
        box(torso, "Wound", (0.12, 0.1, 0.02), (-0.12, 0.42, -0.146), "z_blood")
        head = torso.add(gd.Node3D(name="Head", position=(0, 0.66, 0)))
        box(head, "SkinHead", (0.3, 0.32, 0.3), (0, 0.14, 0), "z_skin")
        box(head, "SkinJaw", (0.24, 0.08, 0.24), (0, -0.04, -0.02), "z_skin", rot=(0.25, 0, 0))
        box(head, "Mouth", (0.18, 0.05, 0.02), (0, 0.03, -0.151), "z_mouth")
        eye = "z_eye_brute" if kind == "brute" else "z_eye"
        box(head, "EyeL", (0.07, 0.045, 0.02), (-0.075, 0.17, -0.152), eye, shadow=False)
        box(head, "EyeR", (0.07, 0.045, 0.02), (0.075, 0.17, -0.152), eye, shadow=False)
        if hair:
            box(head, "Hair", (0.32, 0.09, 0.32), (0, 0.32, 0.01), "z_hair")
        for side, x, tilt in (("L", -0.33, 1.35), ("R", 0.33, 1.25)):
            arm = torso.add(gd.Node3D(name=f"Arm{side}", position=(x, 0.55, 0), rotation=(tilt, 0, 0)))
            box(arm, f"Shirt{side}", (0.17, 0.3, 0.17), (0, -0.13, 0), "z_shirt")
            box(arm, f"SkinArm{side}", (0.13, 0.4, 0.13), (0, -0.47, 0), "z_skin")
            box(arm, f"SkinHand{side}", (0.14, 0.13, 0.09), (0, -0.72, 0), "z_skin")
        if kind == "brute":
            box(torso, "ShirtVest", (0.56, 0.4, 0.32), (0, 0.42, 0), "z_shirt")
            box(torso, "Wound2", (0.15, 0.12, 0.02), (0.1, 0.25, -0.15), "z_blood")
        project.new_scene(f"res://scenes/zombies/{kind}.tscn", root=z).save()


# --- pickups and the supply crate -----------------------------------------------------------

def _pickups(project) -> None:
    pickup_gd = project.scripts.create("res://scripts/pickup.gd", read("pickup.gd"))
    for kind, scene, light in (("ammo", "ammo", "#ffd27a"), ("health", "medkit", "#ff6a6a")):
        a = gd.Area3D(name=scene.capitalize(), collision_layer=0, collision_mask=2)
        a.script = pickup_gd
        a.vars.kind = kind
        a.add(gd.CollisionShape3D(shape=gd.SphereShape3D(radius=0.9), position=(0, 0.5, 0)))
        model = a.add(gd.Node3D(name="Model", position=(0, 0.45, 0)))
        if kind == "ammo":
            box(model, "Case", (0.5, 0.3, 0.3), (0, 0, 0), "crate_green")
            box(model, "Stripe", (0.52, 0.06, 0.32), (0, 0.05, 0), "ammo_stripe")
            box(model, "Handle", (0.2, 0.04, 0.06), (0, 0.17, 0), "metal_dark")
        else:
            box(model, "Case", (0.46, 0.32, 0.3), (0, 0, 0), "white")
            box(model, "CrossH", (0.22, 0.07, 0.32), (0, 0.02, 0), "medkit_red")
            box(model, "CrossV", (0.07, 0.22, 0.32), (0, 0.02, 0), "medkit_red")
        a.add(gd.OmniLight3D(name="Glow", position=(0, 0.8, 0), light_color=C(light), light_energy=1.2, omni_range=2.5))
        project.new_scene(f"res://scenes/pickups/{scene}.tscn", root=a).save()


def _crate(project) -> None:
    crate_gd = project.scripts.create("res://scripts/supply_crate.gd", read("supply_crate.gd"))
    c = gd.StaticBody3D(name="SupplyCrate")
    c.script = crate_gd
    col_box(c, (1.6, 1.0, 1.0), (0, 0.5, 0))
    box(c, "Body", (1.6, 0.8, 1.0), (0, 0.4, 0), "crate_green")
    box(c, "Lid", (1.66, 0.14, 1.06), (0, 0.85, 0), "gun_olive")
    for i, x in enumerate((-0.6, 0.6)):
        box(c, f"Band{i}", (0.1, 0.84, 1.04), (x, 0.42, 0), "metal_dark")
    box(c, "Stencil", (0.7, 0.22, 0.01), (0, 0.45, -0.505), "ammo_stripe")
    box(c, "Lamp", (0.18, 0.12, 0.18), (0.55, 0.98, 0.3), "lamp_white", shadow=False)
    c.add(gd.OmniLight3D(name="Light", position=(0.55, 1.4, 0.3), light_color=C("#5dff8a"), light_energy=1.6, omni_range=4.0))
    project.new_scene("res://scenes/supply_crate.tscn", root=c).save()


# --- the world --------------------------------------------------------------------------------

def _tree_pine(parent, name, x, z, s=1.0, collide=True):
    root = solid(parent, name, (x, 0, z)) if collide else parent.add(gd.Node3D(name=name, position=(x, 0, z)))
    cyl(root, "Trunk", 0.22 * s, 2.0 * s, (0, 1.0 * s, 0), "trunk", seg=6)
    cyl(root, "Low", 1.9 * s, 2.8 * s, (0, 2.9 * s, 0), "pine", seg=7, top=0.0)
    cyl(root, "High", 1.4 * s, 2.4 * s, (0, 4.4 * s, 0), "pine", seg=7, top=0.0, rot=(0, 0.4, 0))
    if collide:
        col_cyl(root, 0.3 * s, 3.0 * s, (0, 1.5 * s, 0))


def _tree_round(parent, name, x, z, s=1.0, collide=True):
    root = solid(parent, name, (x, 0, z)) if collide else parent.add(gd.Node3D(name=name, position=(x, 0, z)))
    cyl(root, "Trunk", 0.25 * s, 2.6 * s, (0, 1.3 * s, 0), "trunk", seg=6)
    ball(root, "Crown", 1.8 * s, (0, 3.6 * s, 0), "leaf", seg=7, rings=4)
    ball(root, "Crown2", 1.2 * s, (0.9 * s, 3.0 * s, 0.4 * s), "leaf", seg=6, rings=3)
    if collide:
        col_cyl(root, 0.3 * s, 3.0 * s, (0, 1.5 * s, 0))


def _house(nav, name, x, z, w, h, d, wall, roof, lit=(), rot=0.0):
    b = solid(nav, name, (x, 0, z), (0, rot, 0))
    col_box(b, (w, h, d), (0, h / 2, 0))
    box(b, "Walls", (w, h, d), (0, h / 2, 0), wall)
    box(b, "Base", (w + 0.2, 0.4, d + 0.2), (0, 0.2, 0), "concrete")
    rh = min(w, d) * 0.45
    part(b, "Roof", gd.PrismMesh(size=(w + 0.8, rh, d + 0.6), material=M[roof]), (0, h + rh / 2, 0))
    box(b, "Chimney", (0.7, 1.6, 0.7), (w * 0.25, h + rh * 0.6, d * 0.15), "concrete")
    box(b, "Door", (1.1, 2.1, 0.08), (0, 1.05, d / 2 + 0.04), "door")
    box(b, "DoorFrame", (1.4, 2.3, 0.05), (0, 1.15, d / 2 + 0.02), "trim")
    windows = [(-w * 0.3, d / 2), (w * 0.3, d / 2), (-w * 0.3, -d / 2), (w * 0.3, -d / 2)]
    for i, (wx, wz) in enumerate(windows):
        m = "window_lit" if i in lit else "window"
        sgn = 1 if wz > 0 else -1
        box(b, f"Win{i}", (1.2, 1.1, 0.06), (wx, h * 0.55, wz + sgn * 0.03), m)
        box(b, f"Sill{i}", (1.4, 0.1, 0.16), (wx, h * 0.55 - 0.6, wz + sgn * 0.06), "trim")
    for i, side in enumerate((-1, 1)):
        m = "window_lit" if (4 + i) in lit else "window"
        box(b, f"SideWin{i}", (0.06, 1.1, 1.2), (side * (w / 2 + 0.03), h * 0.55, 0), m)
    return b


def _car(nav, name, x, z, rot, color, flipped=False):
    """A wrecked car. Overturned cars lie on their roof: cabin crushed below, wheels up."""
    b = solid(nav, name, (x, 0, z), (0, rot, 0))
    col_box(b, (4.3, 1.5, 1.9), (0, 0.75, 0))
    body_y, cab_y, wheel_y, up = (0.83, 0.25, 1.25, -1) if flipped else (0.72, 1.32, 0.38, 1)
    box(b, "Body", (4.3, 0.75, 1.9), (0, body_y, 0), color)
    box(b, "Cabin", (2.2, 0.6, 1.72), (-0.2, cab_y, 0), color)
    box(b, "Windshield", (0.06, 0.5, 1.6), (0.92, cab_y, 0), "glass")
    box(b, "RearGlass", (0.06, 0.5, 1.6), (-1.32, cab_y, 0), "glass")
    box(b, "SideGlass", (1.9, 0.46, 1.76), (-0.2, cab_y, 0), "glass")
    box(b, "Bumper", (0.12, 0.25, 1.95), (2.18, body_y - 0.2 * up, 0), "metal")
    box(b, "BumperR", (0.12, 0.25, 1.95), (-2.18, body_y - 0.2 * up, 0), "metal")
    box(b, "LightL", (0.05, 0.14, 0.3), (2.16, body_y + 0.12 * up, -0.65), "trim")
    box(b, "LightR", (0.05, 0.14, 0.3), (2.16, body_y + 0.12 * up, 0.65), "trim")
    for i, (wx, wz) in enumerate([(1.35, 0.9), (1.35, -0.9), (-1.35, 0.9), (-1.35, -0.9)]):
        cyl(b, f"Wheel{i}", 0.38, 0.26, (wx, wheel_y, wz), "tire", rot=(math.pi / 2, 0, 0), seg=8)
    return b


def _lamp(nav, name, x, z, dx, dz, shadow=False):
    b = solid(nav, name, (x, 0, z))
    col_cyl(b, 0.12, 5.0, (0, 2.5, 0))
    cyl(b, "Pole", 0.08, 5.2, (0, 2.6, 0), "metal_dark", seg=6)
    ang = math.atan2(dx, dz)
    arm = b.add(gd.Node3D(name="Arm", position=(0, 5.1, 0), rotation=(0, ang, 0)))
    box(arm, "Bar", (0.08, 0.08, 1.4), (0, 0, 0.7), "metal_dark")
    box(arm, "Head", (0.35, 0.14, 0.6), (0, -0.08, 1.3), "metal_dark")
    box(arm, "Bulb", (0.26, 0.05, 0.45), (0, -0.17, 1.3), "lamp_glow", shadow=False)
    arm.add(gd.OmniLight3D(name="Light", position=(0, -0.5, 1.3), light_color=C("#ffc27a"),
                           light_energy=2.2, omni_range=13.0, omni_attenuation=1.4, shadow_enabled=shadow))


def _fire_barrel(nav, name, x, z, flicker_gd):
    b = solid(nav, name, (x, 0, z))
    col_cyl(b, 0.35, 1.0, (0, 0.5, 0))
    cyl(b, "Drum", 0.34, 0.95, (0, 0.475, 0), "rust", seg=10)
    cyl(b, "Rim", 0.36, 0.06, (0, 0.95, 0), "metal_dark", seg=10)
    for i in range(4):
        a = i * TAU / 4 + 0.3
        part(b, f"Flame{i}", gd.PrismMesh(size=(0.22, 0.55 - i * 0.06, 0.22), material=M["fire"]),
             (math.cos(a) * 0.12, 1.15, math.sin(a) * 0.12), (0, a, 0.15 * (1 if i % 2 else -1)), shadow=False)
    part(b, "Core", gd.PrismMesh(size=(0.3, 0.75, 0.3), material=M["fire"]), (0, 1.25, 0), shadow=False)
    light = b.add(gd.OmniLight3D(name="Fire", position=(0, 1.6, 0), light_color=C("#ff8a3a"), light_energy=2.5,
                                 omni_range=9.0, shadow_enabled=True))
    light.script = flicker_gd
    embers = b.add(gd.CPUParticles3D(name="Embers", amount=14, lifetime=1.6, position=(0, 1.2, 0),
                                     mesh=gd.BoxMesh(size=(0.04, 0.04, 0.04), material=M["ember"]),
                                     direction=(0, 1, 0), spread=25.0, initial_velocity_min=0.6,
                                     initial_velocity_max=1.4, gravity=(0.3, 0.6, 0), cast_shadow=0,
                                     emission_shape=gd.CPUParticles3D.EMISSION_SHAPE_SPHERE,
                                     emission_sphere_radius=0.2, scale_amount_min=0.4, scale_amount_max=1.0))
    return embers


def _sandbags(nav, name, cx, cz, rot, length=4.2):
    b = solid(nav, name, (cx, 0, cz), (0, rot, 0))
    col_box(b, (length, 0.8, 0.6), (0, 0.4, 0))
    bag = gd.CapsuleMesh(radius=0.22, height=0.95, radial_segments=8, rings=1, material=M["sandbag"])
    for row, y in enumerate((0.12, 0.34, 0.56)):
        n = int(length / 0.85) - row % 2
        start = -(n - 1) * 0.85 / 2
        for i in range(n):
            part(b, f"Bag{row}_{i}", bag, (start + i * 0.85, y, 0.02 * ((i + row) % 2)),
                 (0.05 * ((i * 7 + row) % 3 - 1), 0.08 * ((i * 5 + row) % 3 - 1), math.pi / 2), scale=(0.55, 1.0, 1.0))


def _jersey(nav, name, x, z, rot):
    b = solid(nav, name, (x, 0, z), (0, rot, 0))
    col_box(b, (2.8, 0.95, 0.65), (0, 0.475, 0))
    box(b, "Base", (2.8, 0.45, 0.65), (0, 0.225, 0), "jersey")
    box(b, "Top", (2.8, 0.5, 0.3), (0, 0.7, 0), "jersey")
    box(b, "Stripe", (0.5, 0.2, 0.31), (-0.8, 0.75, 0), "barrel_red")
    box(b, "Stripe2", (0.5, 0.2, 0.31), (0.8, 0.75, 0), "barrel_red")


def _multimesh(parent, name, mesh, transforms, colors=None):
    mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_3D, use_colors=colors is not None, mesh=mesh)
    mm.instance_count = len(transforms)
    for i, t in enumerate(transforms):
        mm.set_instance_transform(i, t)
        if colors is not None:
            mm.set_instance_color(i, colors[i])
    return parent.add(gd.MultiMeshInstance3D(name=name, multimesh=mm))


def _xf(x, y, z, yaw=0.0, s=(1.0, 1.0, 1.0), tilt=(0.0, 0.0)):
    basis = gd.Basis.from_euler((tilt[0], yaw, tilt[1])).scaled(s)
    return gd.Transform3D(basis, (x, y, z))


def _blocked(x, z, rects, margin=0.0):
    return any(x0 - margin <= x <= x1 + margin and z0 - margin <= z <= z1 + margin for x0, z0, x1, z1 in rects)


def _world(project, rng) -> None:
    world_gd = project.scripts.create("res://scripts/world.gd", read("world.gd"))
    flicker_gd = project.scripts.create("res://scripts/flicker.gd", FLICKER)
    world = gd.Node3D(name="World")
    world.script = world_gd

    sky = gd.ProceduralSkyMaterial(sky_top_color=C("#1c2446"), sky_horizon_color=C("#e3824e"),
                                   ground_horizon_color=C("#5e3d31"), ground_bottom_color=C("#17120f"),
                                   sky_curve=0.12, ground_curve=0.04, sun_angle_max=25.0, sun_curve=0.08)
    env = gd.Environment(background_mode=gd.Environment.BG_SKY, sky=gd.Sky(sky_material=sky),
                         ambient_light_source=gd.Environment.AMBIENT_SOURCE_SKY, ambient_light_energy=0.7,
                         tonemap_mode=gd.Environment.TONE_MAPPER_ACES, tonemap_exposure=1.05,
                         glow_enabled=True, glow_intensity=0.7, glow_bloom=0.04,
                         fog_enabled=True, fog_light_color=C("#b8735a"), fog_density=0.011, fog_sky_affect=0.25,
                         fog_aerial_perspective=0.3,
                         ssao_enabled=True, ssao_radius=1.2, ssao_intensity=1.6,
                         adjustment_enabled=True, adjustment_saturation=1.12, adjustment_contrast=1.06)
    world.add(gd.WorldEnvironment(name="Environment", environment=env))
    world.add(gd.DirectionalLight3D(name="Sun", rotation=(math.radians(-16), math.radians(-128), 0),
                                    light_color=C("#ffac6a"), light_energy=1.5, shadow_enabled=True,
                                    directional_shadow_max_distance=90.0, shadow_blur=1.5))
    world.add(gd.DirectionalLight3D(name="Moon", rotation=(math.radians(-40), math.radians(60), 0),
                                    light_color=C("#6a7fb8"), light_energy=0.25))

    nav = world.add(gd.NavigationRegion3D(name="Navigation", navigation_mesh=gd.NavigationMesh(
        agent_radius=0.5, agent_height=2.0, agent_max_climb=0.25, cell_size=0.25, cell_height=0.25,
        geometry_parsed_geometry_type=gd.NavigationMesh.PARSED_GEOMETRY_STATIC_COLLIDERS,
        geometry_collision_mask=1, filter_baking_aabb=gd.AABB(position=(-50, -2, -50), size=(100, 14, 100)))))
    decor = world.add(gd.Node3D(name="Decor"))

    # Ground, roads and the plaza.
    ground = solid(nav, "Ground", (0, -0.5, 0))
    col_box(ground, (240, 1, 240))
    box(ground, "Grass", (240, 1, 240), (0, 0, 0), "grass")
    box(decor, "RoadEW", (96, 0.05, ROAD_HALF * 2), (0, 0.0, 0), "asphalt")
    box(decor, "RoadNS", (ROAD_HALF * 2, 0.05, 96), (0, 0.003, 0), "asphalt")
    cyl(decor, "Plaza", 10.5, 0.08, (0, 0.0, 0), "concrete", seg=8)
    for i, t in enumerate(range(-46, 47, 5)):
        if abs(t) < 12:
            continue
        box(decor, f"DashEW{i}", (2.2, 0.02, 0.16), (t, 0.03, 0), "road_line")
        box(decor, f"DashNS{i}", (0.16, 0.02, 2.2), (0, 0.033, t), "road_line")
    for i, (x, z, sx, sz) in enumerate([(-14, -8, 9, 5), (16, 9, 6, 8), (-9, 22, 7, 5), (25, -8, 6, 6),
                                        (-26, -26, 8, 6), (10, -18, 5, 4), (28, 18, 5, 7)]):
        box(decor, f"Dirt{i}", (sx, 0.02, sz), (x, 0.012, z), "dirt", rot=(0, rng.uniform(-0.5, 0.5), 0))

    # The barricaded crossroads.
    for i, a in enumerate((45, 135, 225, 315)):
        r = math.radians(a)
        _sandbags(nav, f"Sandbags{i}", math.cos(r) * 7.2, math.sin(r) * 7.2, -r - math.pi / 2)
    for i, (x, z, rot) in enumerate([(-1.7, -11.5, 0), (1.7, 11.5, 0), (11.5, -1.7, math.pi / 2), (-11.5, 1.7, math.pi / 2)]):
        _jersey(nav, f"Barrier{i}", x, z, rot)
    crate = nav.add(project.load("res://scenes/supply_crate.tscn", gd.PackedScene).instantiate(),
                    name="SupplyCrate", position=(-2.4, 0, 1.6))
    crate.rotation = (0, 0.35, 0)
    _fire_barrel(nav, "FireBarrel1", -5.2, -5.0, flicker_gd)
    _fire_barrel(nav, "FireBarrel2", 5.6, 5.0, flicker_gd)

    # Buildings. Footprints (x0, z0, x1, z1) keep trees and grass out of them.
    rects = [(-ROAD_HALF - 1, -50, ROAD_HALF + 1, 50), (-50, -ROAD_HALF - 1, 50, ROAD_HALF + 1), (-11.5, -11.5, 11.5, 11.5)]

    def keep(x, z, w, d):
        rects.append((x - w / 2 - 1.5, z - d / 2 - 1.5, x + w / 2 + 1.5, z + d / 2 + 1.5))

    _house(nav, "HouseA", -20, -16, 10, 4.2, 7, "house_beige", "roof_red", lit=(1, 4)); keep(-20, -16, 10, 7)
    _house(nav, "HouseB", -7.5, -24, 7, 3.6, 6.5, "house_blue", "roof_slate", lit=(0,)); keep(-7.5, -24, 7, 6.5)
    shed = solid(nav, "Shed", (11, 0, -27), (0, 0.2, 0))
    col_box(shed, (4.5, 3.0, 4), (0, 1.5, 0))
    box(shed, "Walls", (4.5, 3.0, 4), (0, 1.5, 0), "plank")
    box(shed, "Roof", (5.2, 0.2, 4.8), (0, 3.15, 0), "rust", rot=(0.12, 0, 0))
    box(shed, "Door", (1.6, 2.2, 0.06), (0, 1.1, 2.03), "wood_dark")
    keep(11, -27, 4.5, 4)

    # Chapel with steeple, graveyard to the east.
    chapel = _house(nav, "Chapel", 20, -19, 7, 5.5, 11, "chapel", "roof_slate", lit=(0, 1, 4, 5))
    tower = solid(nav, "Steeple", (20, 0, -12.2))
    col_box(tower, (2.6, 8.5, 2.6), (0, 4.25, 0))
    box(tower, "Tower", (2.6, 8.5, 2.6), (0, 4.25, 0), "chapel")
    box(tower, "Belfry", (1.4, 1.4, 2.7), (0, 7.2, 0), "window")
    cyl(tower, "Spire", 2.0, 4.5, (0, 10.75, 0), "roof_slate", seg=4, top=0.0, rot=(0, math.pi / 4, 0))
    box(tower, "CrossV", (0.14, 1.2, 0.14), (0, 13.5, 0), "metal")
    box(tower, "CrossH", (0.7, 0.14, 0.14), (0, 13.7, 0), "metal")
    keep(20, -18, 7, 13)
    yard = nav.add(gd.Node3D(name="Graveyard"))
    n = 0
    for gx in (26.5, 29.2, 31.9):
        for gz in (-31, -27.5, -24, -20.5, -17):
            n += 1
            t = solid(yard, f"Grave{n}", (gx + rng.uniform(-0.3, 0.3), 0, gz),
                      (rng.uniform(-0.12, 0.12), rng.uniform(-0.3, 0.3), rng.uniform(-0.1, 0.1)))
            col_box(t, (0.9, 1.1, 0.3), (0, 0.55, 0))
            if n % 4 == 0:
                box(t, "Post", (0.18, 1.3, 0.18), (0, 0.65, 0), "tomb")
                box(t, "Arm", (0.75, 0.18, 0.18), (0, 0.95, 0), "tomb")
            else:
                box(t, "Stone", (0.8, 0.9, 0.22), (0, 0.45, 0), "tomb")
                cyl(t, "Top", 0.4, 0.22, (0, 0.9, 0), "tomb", rot=(math.pi / 2, 0, 0), seg=8)
            box(t, "Mound", (0.9, 0.18, 1.8), (0, 0.04, 1.1), "dirt")
    rects.append((25, -33, 34, -15))
    dead = solid(nav, "DeadTree", (24.5, 0, -28.5))
    col_cyl(dead, 0.3, 4.0, (0, 2.0, 0))
    cyl(dead, "Trunk", 0.28, 4.6, (0, 2.3, 0), "wood_dark", seg=5, top=0.12)
    cyl(dead, "Branch1", 0.1, 2.0, (0.6, 3.6, 0), "wood_dark", rot=(0, 0, -0.9), seg=5, top=0.04)
    cyl(dead, "Branch2", 0.09, 1.6, (-0.5, 3.1, 0.2), "wood_dark", rot=(0.3, 0, 1.0), seg=5, top=0.03)

    # Barn, hay and the water tower.
    barn = solid(nav, "Barn", (-20, 0, 19))
    col_box(barn, (12, 6.5, 9), (0, 3.25, 0))
    box(barn, "Walls", (12, 5.0, 9), (0, 2.5, 0), "barn_red")
    part(barn, "Roof", gd.PrismMesh(size=(9.8, 3.0, 12.6), material=M["roof_slate"]), (0, 6.5, 0), (0, math.pi / 2, 0))
    box(barn, "Gable", (12.02, 0.3, 9.02), (0, 5.0, 0), "trim")
    box(barn, "DoorL", (2.0, 3.6, 0.1), (-1.0, 1.8, -4.55), "barn_red")
    box(barn, "DoorR", (2.0, 3.6, 0.1), (1.0, 1.8, -4.55), "barn_red")
    box(barn, "DoorX1", (0.16, 4.0, 0.06), (-1.0, 1.8, -4.62), "trim", rot=(0, 0, 0.5))
    box(barn, "DoorX2", (0.16, 4.0, 0.06), (1.0, 1.8, -4.62), "trim", rot=(0, 0, -0.5))
    box(barn, "DoorFrame", (4.4, 0.2, 0.12), (0, 3.7, -4.55), "trim")
    box(barn, "Loft", (1.4, 1.2, 0.08), (0, 5.4, -4.56), "window")
    keep(-20, 19, 12, 9)
    for i, (x, z, r) in enumerate([(-12.5, 13.5, 0.2), (-12.8, 15.4, -0.1), (-12.6, 14.4, 0.05), (-27.5, 13.5, 0.7)]):
        hb = solid(nav, f"Hay{i}", (x, 0 if i != 2 else 0.95, z), (0, r, 0))
        col_box(hb, (1.1, 0.95, 1.6), (0, 0.475, 0))
        cyl(hb, "Bale", 0.5, 1.5, (0, 0.5, 0), "hay", rot=(math.pi / 2, 0, 0), seg=8)
    tower = solid(nav, "WaterTower", (-29, 0, 29))
    for i, (lx, lz) in enumerate([(-1.4, -1.4), (1.4, -1.4), (-1.4, 1.4), (1.4, 1.4)]):
        col_box(tower, (0.3, 8, 0.3), (lx, 4, lz))
        box(tower, f"Leg{i}", (0.25, 8.4, 0.25), (lx, 4.2, lz), "wood_dark", rot=(0.0, 0.0, 0.0))
    box(tower, "BraceA", (3.0, 0.15, 0.15), (0, 3.5, -1.4), "wood_dark", rot=(0, 0, 0.6))
    box(tower, "BraceB", (3.0, 0.15, 0.15), (0, 3.5, 1.4), "wood_dark", rot=(0, 0, -0.6))
    cyl(tower, "Tank", 2.4, 3.2, (0, 9.8, 0), "wood", seg=10)
    cyl(tower, "Cap", 2.7, 1.6, (0, 12.2, 0), "roof_red", seg=10, top=0.0)
    keep(-29, 29, 4, 4)

    # Gas station.
    shop = solid(nav, "GasShop", (24, 0, 26))
    col_box(shop, (9, 3.8, 6), (0, 1.9, 0))
    box(shop, "Walls", (9, 3.8, 6), (0, 1.9, 0), "white")
    box(shop, "Trim", (9.3, 0.5, 6.3), (0, 3.9, 0), "sign")
    box(shop, "Window", (5.0, 1.6, 0.06), (-1.2, 1.6, -3.03), "window_lit")
    box(shop, "Door", (1.2, 2.2, 0.06), (2.8, 1.1, -3.03), "glass")
    keep(24, 26, 9, 6)
    canopy = solid(nav, "Canopy", (17, 0, 15))
    box(canopy, "Roof", (10, 0.5, 7), (0, 4.4, 0), "white")
    box(canopy, "Band", (10.1, 0.25, 7.1), (0, 4.15, 0), "sign")
    box(canopy, "LightPanel", (6, 0.04, 2), (0, 4.13, 0), "lamp_glow", shadow=False)
    canopy.add(gd.OmniLight3D(name="Light", position=(0, 3.6, 0), light_color=C("#e6f0ff"), light_energy=1.8, omni_range=10.0))
    for i, (px, pz) in enumerate([(-4, -2.8), (4, -2.8), (-4, 2.8), (4, 2.8)]):
        col_box(canopy, (0.4, 4.2, 0.4), (px, 2.1, pz))
        box(canopy, f"Pillar{i}", (0.35, 4.2, 0.35), (px, 2.1, pz), "white")
    for i, px in enumerate((-1.8, 1.8)):
        col_box(canopy, (0.8, 1.6, 0.6), (px, 0.8, 0))
        box(canopy, f"Pump{i}", (0.8, 1.6, 0.6), (px, 0.8, 0), "pump")
        box(canopy, f"PumpFace{i}", (0.5, 0.4, 0.62), (px, 1.15, 0), "window")
        box(canopy, f"Island{i}", (1.2, 0.15, 1.0), (px, 0.075, 0), "concrete")
    keep(17, 15, 10, 7)
    sign = solid(nav, "Sign", (11.5, 0, 22))
    col_cyl(sign, 0.15, 6, (0, 3, 0))
    cyl(sign, "Pole", 0.12, 6.0, (0, 3.0, 0), "metal", seg=6)
    box(sign, "Board", (0.3, 1.8, 2.4), (0, 6.3, 0), "sign")

    # Cars, props and lamps.
    for i, (x, z, rot, color, flipped) in enumerate([
            (-13, 1.9, 0.15, "car_red", False), (14.5, -1.6, -0.12, "car_white", False),
            (1.9, 17.5, 1.45, "car_blue", False), (-1.8, -19, 1.75, "car_yellow", True),
            (26, 1.6, 0.55, "car_green", False), (-29, -1.3, -0.3, "car_blue", False),
            (14.5, 19.5, 1.6, "car_red", False)]):
        _car(nav, f"Car{i}", x, z, rot, color, flipped)
    for i, (x, z) in enumerate([(-13.5, -11.5), (27.5, 20), (-12.5, 24), (6.5, -15)]):
        stack = solid(nav, f"Crates{i}", (x, 0, z), (0, rng.uniform(0, 1.5), 0))
        col_box(stack, (2.2, 1.0, 1.1), (0, 0.5, 0))
        box(stack, "A", (1.0, 1.0, 1.0), (-0.55, 0.5, 0), "crate")
        box(stack, "B", (1.0, 1.0, 1.0), (0.55, 0.5, 0.05), "crate", rot=(0, 0.2, 0))
        box(stack, "C", (0.9, 0.9, 0.9), (-0.3, 1.45, 0), "crate_green", rot=(0, -0.3, 0))
        col_box(stack, (0.9, 0.9, 0.9), (-0.3, 1.45, 0))
    for i, (x, z) in enumerate([(8.5, 9.5), (13, -8.5), (-26, 8), (28.5, 12), (-16, -27)]):
        cluster = solid(nav, f"Barrels{i}", (x, 0, z))
        for j, (bx, bz) in enumerate([(0, 0), (0.75, 0.2), (0.3, 0.75)][: 2 + i % 2]):
            col_cyl(cluster, 0.36, 1.0, (bx, 0.5, bz))
            cyl(cluster, f"Drum{j}", 0.34, 0.95, (bx, 0.475, bz), ("barrel_red", "barrel_blue", "rust")[(i + j) % 3], seg=10)
            cyl(cluster, f"Ring{j}", 0.355, 0.06, (bx, 0.65, bz), "metal_dark", seg=10)
    for i, (x, z) in enumerate([(27.5, 21.8), (28.4, 22.4)]):
        tyres = solid(nav, f"Tyres{i}", (x, 0, z))
        col_cyl(tyres, 0.45, 0.9, (0, 0.45, 0))
        for j in range(3):
            cyl(tyres, f"Tyre{j}", 0.42, 0.26, (rng.uniform(-0.04, 0.04), 0.13 + j * 0.27, 0), "tire", seg=10)
    for i, (x, z, s) in enumerate([(-24, -31, 1.3), (-31, -18, 1.0), (8.5, 25, 0.8), (31, -2, 1.1), (-17, 8.5, 0.7)]):
        rock = solid(nav, f"Rock{i}", (x, 0, z), (0, rng.uniform(0, 3), 0))
        col_box(rock, (1.6 * s, 1.0 * s, 1.3 * s), (0, 0.4 * s, 0))
        ball(rock, "Stone", 0.9 * s, (0, 0.3 * s, 0), "rock", seg=6, rings=3, scale=(1.0, 0.7, 0.8))
    for i, (x, z, dx, dz, sh) in enumerate([
            (-15, 4.6, 0, -1, True), (15, -4.6, 0, 1, False), (-4.6, -15, 1, 0, False), (4.6, 15, -1, 0, True),
            (-28, 4.6, 0, -1, False), (28, -4.6, 0, 1, False), (4.6, -28, -1, 0, False), (-4.6, 28, 1, 0, False)]):
        _lamp(nav, f"Lamp{i}", x, z, dx, dz, sh)

    # Trees inside the fence (solid) and the forest outside it (multimesh, decoration only).
    inside = [(-29, -29, "pine"), (-12, -31, "round"), (-31, 8, "pine"), (-31, -9, "round"), (7, 31, "pine"),
              (31, -9, "round"), (31, 8, "pine"), (-8, 30, "round"), (15, -31.5, "pine"), (3, -31, "round"),
              (31.5, 31, "pine"), (-2.5, 31.5, "pine"), (13, 31, "round"), (-31.5, 21, "round"), (-24, 3.5 + 6, "pine")]
    trees = nav.add(gd.Node3D(name="Trees"))
    for i, (x, z, kind) in enumerate(inside):
        (_tree_pine if kind == "pine" else _tree_round)(trees, f"Tree{i}", x, z, rng.uniform(0.85, 1.2))

    trunks, lows, highs, crowns, cols_p, cols_r = [], [], [], [], [], []
    rounds_t = []
    for _ in range(420):
        a = rng.uniform(0, TAU)
        r = rng.uniform(FENCE + 4, 78)
        x, z = math.cos(a) * r, math.sin(a) * r
        if abs(x) < ROAD_HALF + 2.5 or abs(z) < ROAD_HALF + 2.5:
            continue
        s = rng.uniform(0.9, 1.7)
        yaw = rng.uniform(0, TAU)
        shade = rng.uniform(0.75, 1.15)
        if rng.random() < 0.8:
            trunks.append(_xf(x, 1.0 * s, z, yaw, (s, s, s)))
            lows.append(_xf(x, 2.9 * s, z, yaw, (s, s, s)))
            highs.append(_xf(x, 4.4 * s, z, yaw + 0.4, (s, s, s)))
            cols_p.append(gd.Color(shade, shade * rng.uniform(0.95, 1.08), shade, 1))
        else:
            rounds_t.append(_xf(x, 1.3 * s, z, yaw, (s, s, s)))
            crowns.append(_xf(x, 3.6 * s, z, yaw, (s, s * 0.85, s)))
            cols_r.append(gd.Color(shade * rng.uniform(0.9, 1.15), shade, shade * 0.9, 1))
    forest = decor.add(gd.Node3D(name="Forest"))
    with project.batch():
        _multimesh(forest, "PineTrunks", gd.CylinderMesh(top_radius=0.22, bottom_radius=0.22, height=2.0, radial_segments=6,
                                                         rings=1, material=M["trunk"]), trunks)
        _multimesh(forest, "PineLow", gd.CylinderMesh(top_radius=0.0, bottom_radius=1.9, height=2.8, radial_segments=7,
                                                      rings=1, material=M["pine"]), lows, cols_p)
        _multimesh(forest, "PineHigh", gd.CylinderMesh(top_radius=0.0, bottom_radius=1.4, height=2.4, radial_segments=7,
                                                       rings=1, material=M["pine"]), highs, cols_p)
        _multimesh(forest, "RoundTrunks", gd.CylinderMesh(top_radius=0.25, bottom_radius=0.25, height=2.6, radial_segments=6,
                                                          rings=1, material=M["trunk"]), rounds_t)
        _multimesh(forest, "RoundCrowns", gd.SphereMesh(radius=1.8, height=3.6, radial_segments=7, rings=4,
                                                        material=M["leaf"]), crowns, cols_r)
    # Grass tufts and pebbles.
    tufts, tuft_cols = [], []
    while len(tufts) < 900:
        x, z = rng.uniform(-60, 60), rng.uniform(-60, 60)
        if _blocked(x, z, rects):
            continue
        s = rng.uniform(0.6, 1.4)
        tufts.append(_xf(x, 0.15 * s, z, rng.uniform(0, TAU), (s, s, s), (rng.uniform(-0.2, 0.2), rng.uniform(-0.2, 0.2))))
        g = rng.uniform(0.8, 1.25)
        tuft_cols.append(gd.Color(g * rng.uniform(0.9, 1.1), g, g * 0.8, 1))
    with project.batch():
        _multimesh(decor, "GrassTufts", gd.PrismMesh(size=(0.35, 0.4, 0.12), material=M["grass_dark"]), tufts, tuft_cols)
    # Distant mountains.
    for i in range(12):
        a = i * TAU / 12 + rng.uniform(-0.15, 0.15)
        r = rng.uniform(120, 150)
        h = rng.uniform(25, 50)
        cyl(decor, f"Mountain{i}", rng.uniform(30, 45), h, (math.cos(a) * r, h / 2 - 2, math.sin(a) * r), "mountain",
            seg=rng.choice((5, 6, 7)), top=0.0, rot=(0, rng.uniform(0, 3), 0), shadow=False)

    # Fence with gaps where the roads leave, and invisible walls that only stop the player.
    fence = nav.add(gd.Node3D(name="Fence"))
    posts = []
    for side in range(4):
        for half, (t0, t1) in enumerate(((-FENCE, -5.0), (5.0, FENCE))):
            length = t1 - t0
            mid = (t0 + t1) / 2
            horizontal = side < 2
            fx = mid if horizontal else (-FENCE if side == 2 else FENCE)
            fz = (-FENCE if side == 0 else FENCE) if horizontal else mid
            seg = solid(fence, f"Fence{side}_{half}", (fx, 0, fz), (0, 0 if horizontal else math.pi / 2, 0))
            col_box(seg, (length, 1.4, 0.25), (0, 0.7, 0))
            box(seg, "RailLow", (length, 0.14, 0.08), (0, 0.45, 0), "plank")
            box(seg, "RailHigh", (length, 0.14, 0.08), (0, 1.05, 0), "plank")
            k = 0
            t = t0
            while t <= t1 + 0.01:
                px, pz = (t, fz) if horizontal else (fx, t)
                posts.append(_xf(px, 0.7, pz, rng.uniform(-0.1, 0.1), (1, 1, 1), (rng.uniform(-0.05, 0.05), 0)))
                t += 2.6
                k += 1
    with project.batch():
        _multimesh(fence, "Posts", gd.BoxMesh(size=(0.18, 1.5, 0.18), material=M["wood_dark"]), posts)
    bounds = world.add(gd.StaticBody3D(name="PlayerBounds", collision_layer=16, collision_mask=0))
    for i, (x, z, sx, sz) in enumerate([(0, -BOUND, 80, 1), (0, BOUND, 80, 1), (-BOUND, 0, 1, 80), (BOUND, 0, 1, 80)]):
        col_box(bounds, (sx, 8, sz), (x, 4, z))

    # Where zombies come from: road ends outside the fence, the graveyard and quiet corners.
    spawns = world.add(gd.Node3D(name="SpawnPoints"))
    for i, (x, z) in enumerate([(0, -44), (0, 44), (-44, 0), (44, 0), (28, -25.7), (30.5, -19), (-27, -22),
                                (31, 25), (-13, 30), (-31.5, 26), (8, -31), (-31, -15)]):
        m = spawns.add(gd.Marker3D(name=f"Spawn{i}", position=(x, 0, z)))
        m.add_to_group("spawn_points", True)

    project.new_scene("res://scenes/world.tscn", root=world).save()


FLICKER = """extends OmniLight3D
## Fire light: energy wobbles like flames.

@export var base_energy := 2.5

var t := randf() * 10.0


func _process(delta: float) -> void:
	t += delta
	light_energy = base_energy * (0.82 + 0.12 * sin(t * 13.0) * sin(t * 7.3 + 1.0) + randf() * 0.08)
"""


# --- player ---------------------------------------------------------------------------------

def _gun_pistol(hands):
    g = hands.add(gd.Node3D(name="Pistol", position=(0.24, -0.25, -0.5)))
    box(g, "Slide", (0.05, 0.055, 0.21), (0, 0.035, -0.05), "gun_metal", shadow=False)
    box(g, "Frame", (0.045, 0.03, 0.17), (0, -0.005, -0.04), "gun_polymer", shadow=False)
    box(g, "Grip", (0.044, 0.12, 0.06), (0, -0.065, 0.035), "gun_polymer", rot=(-0.25, 0, 0), shadow=False)
    box(g, "Guard", (0.01, 0.03, 0.05), (0, -0.03, -0.02), "gun_metal", shadow=False)
    box(g, "SightF", (0.008, 0.014, 0.01), (0, 0.068, -0.145), "sight", shadow=False)
    _notch(g, 0.068, 0.045, 0.014)
    _hand(g, (0, -0.075, 0.05), (0.02, -0.1, 0.24))
    _hand(g, (-0.035, -0.07, 0.02), (-0.1, -0.12, 0.22), left=True)
    g.add(gd.Marker3D(name="Muzzle", position=(0, 0.035, -0.17)))
    _flash(g, (0, 0.035, -0.19), 0.6)


def _gun_rifle(hands):
    g = hands.add(gd.Node3D(name="Rifle", position=(0.22, -0.24, -0.46), visible=False))
    box(g, "Receiver", (0.06, 0.08, 0.32), (0, 0.02, 0), "gun_metal", shadow=False)
    box(g, "Handguard", (0.068, 0.068, 0.24), (0, 0.025, -0.27), "gun_olive", shadow=False)
    cyl(g, "Barrel", 0.012, 0.2, (0, 0.03, -0.48), "gun_metal", rot=(math.pi / 2, 0, 0), seg=6, shadow=False)
    box(g, "Mag", (0.04, 0.15, 0.07), (0, -0.08, -0.07), "gun_polymer", rot=(0.18, 0, 0), shadow=False)
    box(g, "Grip", (0.04, 0.11, 0.05), (0, -0.065, 0.08), "gun_polymer", rot=(-0.3, 0, 0), shadow=False)
    box(g, "Stock", (0.05, 0.085, 0.24), (0, 0.0, 0.27), "gun_olive", shadow=False)
    box(g, "Rail", (0.03, 0.014, 0.2), (0, 0.067, -0.03), "gun_metal", shadow=False)
    _notch(g, 0.084, 0.08, 0.024)
    box(g, "SightF", (0.008, 0.035, 0.008), (0, 0.075, -0.37), "sight", shadow=False)
    _hand(g, (0, -0.08, 0.09), (0.03, -0.11, 0.3))
    _hand(g, (-0.01, -0.03, -0.26), (-0.12, -0.12, -0.05), left=True)
    g.add(gd.Marker3D(name="Muzzle", position=(0, 0.03, -0.59)))
    _flash(g, (0, 0.03, -0.62), 0.9)


def _gun_shotgun(hands):
    g = hands.add(gd.Node3D(name="Shotgun", position=(0.24, -0.26, -0.48), visible=False))
    box(g, "Receiver", (0.06, 0.075, 0.26), (0, 0.01, 0), "gun_metal", shadow=False)
    cyl(g, "Barrel", 0.017, 0.5, (0, 0.03, -0.38), "gun_metal", rot=(math.pi / 2, 0, 0), seg=7, shadow=False)
    cyl(g, "Tube", 0.015, 0.42, (0, -0.008, -0.34), "gun_metal", rot=(math.pi / 2, 0, 0), seg=7, shadow=False)
    box(g, "Pump", (0.06, 0.055, 0.17), (0, -0.008, -0.3), "gun_wood", shadow=False)
    box(g, "Stock", (0.05, 0.09, 0.27), (0, -0.015, 0.25), "gun_wood", rot=(0.1, 0, 0), shadow=False)
    box(g, "Bead", (0.01, 0.012, 0.01), (0, 0.054, -0.62), "sight", shadow=False)
    box(g, "Rib", (0.012, 0.008, 0.5), (0, 0.05, -0.38), "gun_metal", shadow=False)
    _hand(g, (0, -0.07, 0.08), (0.03, -0.1, 0.3))
    _hand(g, (-0.01, -0.045, -0.3), (-0.12, -0.12, -0.08), left=True)
    g.add(gd.Marker3D(name="Muzzle", position=(0, 0.03, -0.64)))
    _flash(g, (0, 0.03, -0.67), 1.2)


def _notch(gun, y, z, h):
    """Rear sight: two thin ears with an open notch between them, so aiming looks through it."""
    for side in (-1, 1):
        box(gun, f"Ear{'L' if side < 0 else 'R'}", (0.007, h, 0.012), (side * 0.013, y, z), "gun_metal", shadow=False)
    box(gun, "SightBase", (0.034, 0.006, 0.014), (0, y - h / 2, z), "gun_metal", shadow=False)


def _hand(gun, hand_pos, sleeve_pos, left=False):
    box(gun, "HandL" if left else "HandR", (0.07, 0.08, 0.1), hand_pos, "glove", shadow=False)
    box(gun, "SleeveL" if left else "SleeveR", (0.09, 0.09, 0.3), sleeve_pos, "sleeve",
        rot=(0.15, -0.5 if left else 0.25, 0), shadow=False)


def _flash(gun, pos, size):
    flash = gun.add(gd.Node3D(name="Flash", position=pos, visible=False))
    m = gd.StandardMaterial3D(shading_mode=gd.BaseMaterial3D.SHADING_MODE_UNSHADED, albedo_color=C("#ffd27a"),
                              cull_mode=gd.BaseMaterial3D.CULL_DISABLED)
    for i, rot in enumerate([(0, 0, 0), (0, math.pi / 2, 0)]):
        part(flash, f"Plane{i}", gd.QuadMesh(size=(0.07 * size, 0.2 * size), material=m), (0, 0, -0.08 * size),
             (math.pi / 2, rot[1], 0), shadow=False)
    part(flash, "Star", gd.PrismMesh(size=(0.12 * size, 0.12 * size, 0.01), material=m), (0, 0, 0), shadow=False)


def _player(project) -> None:
    player_gd = project.scripts.create("res://scripts/player.gd", read("player.gd"))
    p = gd.CharacterBody3D(name="Player", collision_layer=2, collision_mask=1 | 4 | 16)
    p.script = player_gd
    p.add(gd.CollisionShape3D(shape=gd.CapsuleShape3D(radius=0.4, height=1.8), position=(0, 0.9, 0)))
    head = p.add(gd.Node3D(name="Head", position=(0, 1.62, 0)))
    cam = head.add(gd.Camera3D(name="Camera", fov=80.0, near=0.02, current=True))
    hands = cam.add(gd.Node3D(name="Hands", scale=(0.42, 0.42, 0.42)))
    _gun_pistol(hands)
    _gun_rifle(hands)
    _gun_shotgun(hands)
    for mesh in hands.find_all(gd.MeshInstance3D):
        mesh.layers = 2  # only the weapon fill light below reaches these
    cam.add(gd.OmniLight3D(name="WeaponLight", position=(0.25, 0.25, 0.15), light_color=C("#ffe2c4"),
                           light_energy=1.6, omni_range=3.0, light_cull_mask=2))
    cam.add(gd.OmniLight3D(name="MuzzleLight", visible=False, light_color=C("#ffb35c"), light_energy=3.0, omni_range=7.0))
    cam.add(gd.RayCast3D(name="Interact", target_position=(0, 0, -3.0), collision_mask=1))
    project.new_scene("res://scenes/player.tscn", root=p).save()


# --- UI scenes --------------------------------------------------------------------------------

def _vignette_rect(parent, name, color, intensity, inner=0.35, unique=False):
    mat = gd.ShaderMaterial(shader=PROJECT["vignette"])
    mat.set_shader_parameter("color", color)
    mat.set_shader_parameter("intensity", intensity)
    mat.set_shader_parameter("inner", inner)
    r = ui(parent, gd.ColorRect(name=name, material=mat, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE), unique=unique)
    return full(r)


def _blur_rect(parent):
    mat = gd.ShaderMaterial(shader=PROJECT["blur"])
    return full(ui(parent, gd.ColorRect(name="Backdrop", material=mat)))


PROJECT: dict = {}


def _settings_panel(project, fonts):
    panel_gd = project.scripts.create("res://scripts/settings_panel.gd", read("settings_panel.gd"))
    root = gd.PanelContainer(name="SettingsPanel")
    root.script = panel_gd
    root.custom_minimum_size = (600, 0)
    v = vbox(root, "VBox", 14)
    label(v, "SETTINGS", 36, font=fonts["title"])
    ui(v, gd.HSeparator(name="Sep"), in_container=True)
    grid = ui(v, gd.GridContainer(name="Grid", columns=3), in_container=True)
    grid.add_theme_constant_override("h_separation", 22)
    grid.add_theme_constant_override("v_separation", 16)

    def row(text, control, value_name=None, value_text=""):
        label(grid, text, 18, C(TEXT, 0.75), custom_minimum_size=(220, 0))
        c = ui(grid, control, unique=True, in_container=True)
        c.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
        if value_name:
            label(grid, value_text, 18, C(GOLD), unique_name=value_name, custom_minimum_size=(60, 0))
        else:
            ui(grid, gd.Control(name=f"Pad{text.replace(' ', '')}"), in_container=True)
        return c

    row("Mouse sensitivity", gd.HSlider(name="Sensitivity", min_value=0.05, max_value=1.5, step=0.01, value=0.35,
                                        custom_minimum_size=(240, 24)), "SensitivityValue", "0.35")
    row("Field of view", gd.HSlider(name="Fov", min_value=60, max_value=110, step=1, value=80,
                                    custom_minimum_size=(240, 24)), "FovValue", "80°")
    row("Difficulty", gd.OptionButton(name="Difficulty", custom_minimum_size=(240, 0)))
    row("Fullscreen", gd.CheckButton(name="Fullscreen"))
    row("Show FPS", gd.CheckButton(name="ShowFps"))
    label(v, "Difficulty changes zombie health and damage for zombies that spawn afterwards.", 14, C(TEXT, 0.45),
          autowrap_mode=3, custom_minimum_size=(520, 0))
    b = button(v, "BACK", "Back", 160, 48)
    b.size_flags_horizontal = gd.Control.SIZE_SHRINK_END
    project.new_scene("res://scenes/ui/settings_panel.tscn", root=root).save()


def _hud(project, fonts):
    hud_gd = project.scripts.create("res://scripts/hud.gd", read("hud.gd"))
    cross_gd = project.scripts.create("res://scripts/crosshair.gd", read("crosshair.gd"))
    hud = gd.CanvasLayer(name="HUD", layer=1)
    hud.script = hud_gd
    root = full(hud.add(gd.Control(name="Root", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))
    _vignette_rect(root, "Vignette", rgba(0, 0, 0, 1), 0.55, 0.4)
    _vignette_rect(root, "DamageVignette", rgba(0.6, 0.02, 0.0, 1), 0.0, 0.2, unique=True)
    cross = ui(root, gd.Control(name="Crosshair", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE), unique=True)
    cross.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER)
    cross.script = cross_gd

    top = ui(root, gd.VBoxContainer(name="TopCenter", alignment=1))
    top.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_TOP)
    top.offset_top = 20
    top.add_theme_constant_override("separation", 0)
    label(top, "GET READY", 32, C(TEXT), "WaveLabel", align=1, outline=6, font=fonts["title"])
    label(top, "", 18, C(GOLD), "WaveSub", align=1, outline=5)

    tr = ui(root, gd.VBoxContainer(name="TopRight", alignment=0))
    tr.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_RIGHT)
    tr.offset_right, tr.offset_top = -30, 20
    tr.add_theme_constant_override("separation", 0)
    label(tr, "SCORE", 14, C(TEXT, 0.6), align=2, outline=4)
    label(tr, "0", 42, C(GOLD), "ScoreValue", align=2, outline=6, font=fonts["title"])
    feed = vbox(tr, "Feed", 2, unique=True)
    feed.custom_minimum_size = (260, 0)

    fps = label(root, "", 14, C(TEXT, 0.6), "FPS", outline=4, in_container=False)
    fps.position = (16, 12)

    bl = ui(root, gd.PanelContainer(name="BottomLeft", theme_type_variation="HudPanel"))
    bl.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_LEFT)
    bl.offset_left, bl.offset_bottom = 30, -30
    blv = vbox(bl, "VBox", 6)
    row = hbox(blv, "Row", 8)
    label(row, "HEALTH", 14, C(TEXT, 0.6), size_flags_horizontal=gd.Control.SIZE_EXPAND_FILL)
    label(row, "100", 26, C(TEXT), "HealthText", align=2, font=fonts["title"])
    hb = ui(blv, gd.ProgressBar(name="HealthBar", show_percentage=False, value=100), unique=True, in_container=True)
    hb.custom_minimum_size = (300, 14)
    hb.add_theme_stylebox_override("fill", sbf(C("#58c46a"), 2, (0, 0, 0, 0)))
    sb = ui(blv, gd.ProgressBar(name="StaminaBar", show_percentage=False, value=100), unique=True, in_container=True)
    sb.custom_minimum_size = (300, 5)
    sb.add_theme_stylebox_override("fill", sbf(C("#8fd3ff"), 2, (0, 0, 0, 0)))

    br = ui(root, gd.PanelContainer(name="BottomRight", theme_type_variation="HudPanel"))
    br.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_RIGHT)
    br.offset_right, br.offset_bottom = -30, -30
    brv = vbox(br, "VBox", 2)
    label(brv, "SIDEARM", 16, C(TEXT, 0.7), "WeaponName", align=2)
    ammo = hbox(brv, "Ammo", 8, align=2)
    label(ammo, "12", 56, C(TEXT), "MagLabel", align=2, font=fonts["title"])
    res = label(ammo, "/ ∞", 24, C(TEXT, 0.55), "ReserveLabel")
    res.size_flags_vertical = gd.Control.SIZE_SHRINK_END
    slots = hbox(brv, "Slots", 16, unique=True, align=2)
    for i, name in enumerate(("1 SIDEARM", "2 CARBINE", "3 SHOTGUN")):
        label(slots, name, 13, C(TEXT, 0.3), unique_name=None, name=f"Slot{i + 1}")

    mid = ui(root, gd.VBoxContainer(name="CenterInfo", alignment=1, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
    mid.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER)
    mid.offset_left, mid.offset_right, mid.offset_top, mid.offset_bottom = -160, 160, 48, 110
    rb = ui(mid, gd.ProgressBar(name="ReloadBar", show_percentage=False), unique=True, in_container=True)
    rb.custom_minimum_size = (140, 4)
    rb.size_flags_horizontal = gd.Control.SIZE_SHRINK_CENTER
    rb.add_theme_stylebox_override("fill", sbf(C(GOLD), 2, (0, 0, 0, 0)))
    label(mid, "", 16, C(ACCENT), "AmmoHint", align=1, outline=5)

    pp = ui(root, gd.PanelContainer(name="PromptPanel", theme_type_variation="HudPanel"), unique=True)
    pp.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_BOTTOM)
    pp.offset_bottom = -170
    label(pp, "", 20, C(TEXT), "PromptLabel", align=1)

    banner = ui(root, gd.VBoxContainer(name="Banner", alignment=1, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE), unique=True)
    banner.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_WIDE)
    banner.offset_top, banner.offset_bottom = 120, 260
    banner.add_theme_constant_override("separation", 0)
    label(banner, "", 68, C(TEXT), "BannerTitle", align=1, outline=10, font=fonts["title"])
    label(banner, "", 20, C(GOLD), "BannerSub", align=1, outline=6)
    project.new_scene("res://scenes/ui/hud.tscn", root=hud).save()


def _pause(project, fonts):
    pause_gd = project.scripts.create("res://scripts/pause_menu.gd", read("pause_menu.gd"))
    layer = gd.CanvasLayer(name="PauseMenu", layer=10)
    layer.script = pause_gd
    root = full(layer.add(gd.Control(name="Root")))
    _blur_rect(root)
    center = full(ui(root, gd.CenterContainer(name="Center")))
    v = vbox(center, "VBox", 18, align=1)
    label(v, "PAUSED", 64, C(TEXT), align=1, font=fonts["title"])
    buttons = vbox(v, "Buttons", 10, unique=True)
    for text, name in (("RESUME", "Resume"), ("SETTINGS", "SettingsButton"), ("RESTART", "Restart"), ("MAIN MENU", "Quit")):
        button(buttons, text, name, 320, 54)
    settings = project.load("res://scenes/ui/settings_panel.tscn", gd.PackedScene).instantiate()
    ui(v, settings, unique=True)
    settings.name = "Settings"
    project.new_scene("res://scenes/ui/pause_menu.tscn", root=layer).save()


def _game_over(project, fonts):
    over_gd = project.scripts.create("res://scripts/game_over.gd", read("game_over.gd"))
    layer = gd.CanvasLayer(name="GameOver", layer=9)
    layer.script = over_gd
    root = full(layer.add(gd.Control(name="Root")))
    _blur_rect(root)
    center = full(ui(root, gd.CenterContainer(name="Center")))
    panel = ui(center, gd.PanelContainer(name="Panel"), unique=True, in_container=True)
    panel.custom_minimum_size = (620, 0)
    v = vbox(panel, "VBox", 10)
    label(v, "YOU DIED", 72, C(ACCENT), "Title", align=1, font=fonts["title"])
    label(v, "", 18, C(TEXT, 0.7), "Subtitle", align=1)
    ui(v, gd.HSeparator(name="Sep"), in_container=True)
    label(v, "SCORE", 14, C(TEXT, 0.55), align=1)
    label(v, "0", 60, C(GOLD), "Score", align=1, font=fonts["title"])
    grid = ui(v, gd.GridContainer(name="Stats", columns=2), in_container=True)
    grid.size_flags_horizontal = gd.Control.SIZE_SHRINK_CENTER
    grid.add_theme_constant_override("h_separation", 80)
    grid.add_theme_constant_override("v_separation", 8)
    for caption, name in (("WAVES SURVIVED", "Waves"), ("KILLS", "Kills"), ("HEADSHOTS", "Headshots"),
                          ("ACCURACY", "Accuracy"), ("TIME", "Time")):
        label(grid, caption, 17, C(TEXT, 0.6), custom_minimum_size=(200, 0))
        label(grid, "0", 20, C(TEXT), name, align=2, custom_minimum_size=(120, 0))
    ui(v, gd.HSeparator(name="Sep2"), in_container=True)
    label(v, "", 18, C(GOLD), "Best", align=1)
    row = hbox(v, "Buttons", 14, align=1)
    button(row, "RETRY", "Retry", 220, 54, align=1)
    button(row, "MAIN MENU", "Menu", 220, 54, align=1)
    project.new_scene("res://scenes/ui/game_over.tscn", root=layer).save()


def _ui_scenes(project, fonts) -> None:
    PROJECT["vignette"] = project.load("res://shaders/vignette.gdshader")
    PROJECT["blur"] = project.load("res://shaders/blur.gdshader")
    _settings_panel(project, fonts)
    _hud(project, fonts)
    _pause(project, fonts)
    _game_over(project, fonts)


# --- the game and menu scenes -----------------------------------------------------------------

def _game(project) -> None:
    director_gd = project.scripts.create("res://scripts/director.gd", read("director.gd"))
    game = gd.Node3D(name="Game")
    game.script = director_gd
    game.add(project.load("res://scenes/world.tscn", gd.PackedScene).instantiate(), name="World")
    player = game.add(project.load("res://scenes/player.tscn", gd.PackedScene).instantiate(), name="Player",
                      position=(1.5, 0.05, 3.5))
    del player
    game.add(gd.Node3D(name="Zombies"))
    for name, scene in (("HUD", "hud"), ("PauseMenu", "pause_menu"), ("GameOver", "game_over")):
        game.add(project.load(f"res://scenes/ui/{scene}.tscn", gd.PackedScene).instantiate(), name=name)
    project.new_scene("res://scenes/game.tscn", root=game).save()


def _menu(project, fonts) -> None:
    menu_gd = project.scripts.create("res://scripts/main_menu.gd", read("main_menu.gd"))
    cam_gd = project.scripts.create("res://scripts/menu_camera.gd", read("menu_camera.gd"))
    menu = gd.Node3D(name="MainMenu")
    menu.script = menu_gd
    world = menu.add(project.load("res://scenes/world.tscn", gd.PackedScene).instantiate(), name="World")
    world.vars.bake_navigation = False
    horde = menu.add(gd.Node3D(name="Horde"))
    for i, (kind, x, z) in enumerate([("walker", 9, -3), ("walker", 13, 2), ("runner", -8, 13), ("walker", -14, -6),
                                      ("brute", 16, -12), ("walker", 4, 14), ("walker", -4, -15)]):
        zb = horde.add(project.load(f"res://scenes/zombies/{kind}.tscn", gd.PackedScene).instantiate(),
                       name=f"Zombie{i + 1}", position=(x, 0.05, z))
        zb.vars.demo = True
    cam = menu.add(gd.Camera3D(name="Camera", fov=60.0, current=True, position=(20, 9, 15)))
    cam.script = cam_gd

    layer = menu.add(gd.CanvasLayer(name="UI"))
    root = full(layer.add(gd.Control(name="Root")))
    grad = gd.Gradient(offsets=gd.PackedFloat32Array([0.0, 0.38, 0.75]),
                       colors=gd.PackedColorArray([rgba(0.02, 0.02, 0.03, 0.94), rgba(0.02, 0.02, 0.03, 0.7),
                                                   rgba(0.02, 0.02, 0.03, 0.0)]))
    shade = ui(root, gd.TextureRect(name="Shade", texture=gd.GradientTexture2D(gradient=grad, width=256, height=4),
                                    expand_mode=1, stretch_mode=0, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
    full(shade)
    _vignette_rect(root, "Vignette", rgba(0, 0, 0, 1), 0.6, 0.35)

    col = ui(root, gd.VBoxContainer(name="MenuColumn"), unique=True)
    col.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_LEFT)
    col.offset_left = 90
    col.offset_top, col.offset_bottom = -290, 290
    col.add_theme_constant_override("separation", 0)
    label(col, "A  ZOMBIE  SURVIVAL  SHOOTER", 16, C(ACCENT))
    title = label(col, "HOLLOW\nCREEK", 92, C(TEXT), font=fonts["title"], name="Title")
    title.add_theme_constant_override("line_spacing", -18)
    label(col, "Hold the crossroads. Survive six waves until dawn.", 18, C(TEXT, 0.6))
    ui(col, gd.Control(name="Spacer", custom_minimum_size=(0, 36)), in_container=True)
    buttons = vbox(col, "Buttons", 10)
    for text, name in (("PLAY", "Play"), ("HOW TO PLAY", "HowTo"), ("SETTINGS", "SettingsButton"), ("QUIT", "Quit")):
        button(buttons, text, name, 360, 58)

    ui(col, gd.Control(name="Spacer2", custom_minimum_size=(0, 22)), in_container=True)
    label(col, "", 15, C(TEXT, 0.5), "Best")
    ver = label(root, "v1.0  ·  Godot 4.6  ·  built with GDWeaver", 13, C(TEXT, 0.35), in_container=False, align=2)
    ver.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_RIGHT)
    ver.offset_left, ver.offset_top, ver.offset_right, ver.offset_bottom = -420, -56, -36, -36

    host = ui(root, gd.CenterContainer(name="PanelHost", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
    host.set_anchors_and_offsets_preset(gd.Control.PRESET_RIGHT_WIDE)
    host.anchor_left = 0.42
    host.offset_left, host.offset_right = 0, -40

    how = ui(host, gd.PanelContainer(name="HowToPanel"), unique=True, in_container=True)
    how.custom_minimum_size = (620, 0)
    hv = vbox(how, "VBox", 12)
    label(hv, "HOW TO PLAY", 36, font=fonts["title"])
    ui(hv, gd.HSeparator(name="Sep"), in_container=True)
    grid = ui(hv, gd.GridContainer(name="Keys", columns=2), in_container=True)
    grid.add_theme_constant_override("h_separation", 20)
    grid.add_theme_constant_override("v_separation", 8)
    for keys, what in (("W A S D", "Move"), ("MOUSE", "Look around"), ("LEFT CLICK", "Shoot"),
                       ("RIGHT CLICK", "Aim down sights"), ("SHIFT", "Sprint"), ("SPACE", "Jump"),
                       ("R", "Reload"), ("1  2  3  /  WHEEL", "Switch weapon"), ("E", "Use the supply crate"),
                       ("ESC", "Pause")):
        k = label(grid, keys, 16, None, theme_type_variation="KeyLabel", align=1)
        k.custom_minimum_size = (190, 0)
        label(grid, what, 18, C(TEXT, 0.85))
    ui(hv, gd.HSeparator(name="Sep2"), in_container=True)
    label(hv, "Zombies attack in six waves from the roads, the woods and the graveyard. Headshots do more than "
              "double damage. Runners are fast and fragile; brutes are slow and soak up bullets. The supply crate "
              "in the plaza refills all your ammo once per wave, and the dead sometimes drop ammo and medkits. "
              "Survive wave 2 to earn the shotgun.", 16, C(TEXT, 0.7), autowrap_mode=3,
          custom_minimum_size=(560, 0))
    back = button(hv, "BACK", "HowToBack", 160, 48)
    back.size_flags_horizontal = gd.Control.SIZE_SHRINK_END
    settings = project.load("res://scenes/ui/settings_panel.tscn", gd.PackedScene).instantiate()
    ui(host, settings, unique=True, in_container=True)
    settings.name = "Settings"

    fade = ui(root, gd.ColorRect(name="Fade", color=rgba(0, 0, 0, 1), mouse_filter=gd.Control.MOUSE_FILTER_IGNORE),
              unique=True)
    full(fade)
    project.new_scene("res://scenes/main_menu.tscn", root=menu).save()
    project.settings["application/run/main_scene"] = "res://scenes/main_menu.tscn"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    out = build(sys.argv[1])
    print(f"built {out}; run: godot --path {out}")
