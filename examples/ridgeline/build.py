"""Build RIDGELINE, a 3D arcade racing game, with the godot_sdk authoring API.

    python examples/ridgeline/build.py /path/to/new_folder

One circuit: a 1.8 km mountain track at golden hour, with climbs and descents, a hairpin, a
lake in the infield, forests, a grandstand and a start gantry, and snow-capped peaks around it.
Race five AI rivals over 1 to 5 laps, with a chase camera (three views), a speedometer, a
minimap, live standings, start lights, lap timing, a results screen, a garage for the car's
paint, race setup, video settings and a pause menu.

The track, terrain, trees and cars are generated here as meshes (trackgen.py does the maths)
and saved through Godot; the gameplay is native GDScript in gd/. The output is an ordinary
Godot 4.6 project: open it in the editor and press F5, or run `godot --path <folder>`.
Test hooks: `-- --autopilot` (the AI drives your car and clicks through the menus),
`--laps=N`, `--capture=<dir>` (screenshots, needs a window).
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

import godot_sdk as gd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trackgen as tg  # noqa: E402

GD = HERE / "gd"
TAU = math.tau
M: dict = {}       # name -> saved material
ACCENT = "#f97316"
CYAN = "#38bdf8"
TEXT = "#f1f5f9"


def read(name: str) -> str:
    return (GD / name).read_text()


def C(color: str, a: float | None = None):
    c = gd.Color(color)
    return c if a is None else gd.Color(c.r, c.g, c.b, a)


def rgba(r, g, b, a=1.0):
    return gd.Color(r, g, b, a)


# --- mesh helpers ---------------------------------------------------------------------------

def array_mesh(parts):
    """parts: [(tg.Mesh, material), ...] -> one ArrayMesh with a surface per part."""
    am = gd.ArrayMesh()
    surface = 0
    for m, mat in parts:
        if not m.i:
            continue
        m.smooth_normals()
        arrays = [None] * gd.Mesh.ARRAY_MAX
        arrays[gd.Mesh.ARRAY_VERTEX] = gd.PackedVector3Array(m.v)
        arrays[gd.Mesh.ARRAY_NORMAL] = gd.PackedVector3Array(m.n)
        arrays[gd.Mesh.ARRAY_TEX_UV] = gd.PackedVector2Array(m.uv)
        if any(c is not None for c in m.c):
            arrays[gd.Mesh.ARRAY_COLOR] = gd.PackedColorArray([c or (1, 1, 1, 1) for c in m.c])
        arrays[gd.Mesh.ARRAY_INDEX] = gd.PackedInt32Array(m.i)
        am.add_surface_from_arrays(gd.Mesh.PRIMITIVE_TRIANGLES, arrays)
        am.surface_set_material(surface, mat)
        surface += 1
    return am


def part(parent, name, mesh, pos=(0, 0, 0), rot=(0, 0, 0), scale=None, shadow=True, **kw):
    n = gd.MeshInstance3D(name=name, mesh=mesh, position=pos, rotation=rot, **kw)
    if scale is not None:
        n.scale = scale
    if not shadow:
        n.cast_shadow = 0
    return parent.add(n)


def box(parent, name, size, pos, mat, rot=(0, 0, 0), **kw):
    return part(parent, name, gd.BoxMesh(size=size, material=M[mat] if isinstance(mat, str) else mat), pos, rot, **kw)


def cyl(parent, name, r, h, pos, mat, rot=(0, 0, 0), seg=16, top=None, **kw):
    mesh = gd.CylinderMesh(top_radius=r if top is None else top, bottom_radius=r, height=h, radial_segments=seg,
                           rings=1, material=M[mat] if isinstance(mat, str) else mat)
    return part(parent, name, mesh, pos, rot, **kw)


def multimesh(parent, name, mesh, transforms, colors=None, shadow=True):
    """MultiMesh from xf() tuples. The instance data is assigned as one `buffer`: headless
    Godot (which the SDK drives) drops set_instance_transform(), but keeps and saves the buffer."""
    mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_3D, use_colors=colors is not None, mesh=mesh)
    mm.instance_count = len(transforms)
    flat = []
    for i, t in enumerate(transforms):
        flat.extend(t)
        if colors is not None:
            c = colors[i]
            flat.extend((c.r, c.g, c.b, c.a))
    mm.buffer = gd.PackedFloat32Array(flat)
    n = gd.MultiMeshInstance3D(name=name, multimesh=mm)
    if not shadow:
        n.cast_shadow = 0
    return parent.add(n)


def hsv(h, s, v):
    import colorsys
    return gd.Color(*colorsys.hsv_to_rgb(h % 1.0, s, v))


def xf(x, y, z, yaw=0.0, s=1.0, tilt=(0.0, 0.0)):
    """A transform as MultiMesh buffer rows: Ry(yaw) * Rx(tilt0) * Rz(tilt1) * scale, origin."""
    sx, sy, sz = (s, s, s) if isinstance(s, (int, float)) else s
    cy, sy_ = math.cos(yaw), math.sin(yaw)
    cx, sx_ = math.cos(tilt[0]), math.sin(tilt[0])
    cz, sz_ = math.cos(tilt[1]), math.sin(tilt[1])
    ry = ((cy, 0, sy_), (0, 1, 0), (-sy_, 0, cy))
    rx = ((1, 0, 0), (0, cx, -sx_), (0, sx_, cx))
    rz = ((cz, -sz_, 0), (sz_, cz, 0), (0, 0, 1))

    def mul(a, b):
        return tuple(tuple(sum(a[r][k] * b[k][c] for k in range(3)) for c in range(3)) for r in range(3))
    b = mul(mul(ry, rx), rz)
    sc = (sx, sy, sz)
    rows = [[b[r][c] * sc[c] for c in range(3)] for r in range(3)]
    return (rows[0][0], rows[0][1], rows[0][2], x, rows[1][0], rows[1][1], rows[1][2], y,
            rows[2][0], rows[2][1], rows[2][2], z)


# --- the build ------------------------------------------------------------------------------

def build(path: str | Path, godot: str | None = None) -> Path:
    rng = random.Random(11)
    pts = tg.centre_line()
    tg.place_lake(pts)
    with gd.open_project(path, create=True, name="Ridgeline", godot=godot) as project:
        project.scripts.create("res://scripts/game_state.gd", read("game_state.gd"))
        project.settings["autoload/Game"] = "*res://scripts/game_state.gd"
        _settings(project)
        _shaders(project)
        project.restart()
        _materials(project, pts)
        fonts = _theme(project)
        _car(project)
        _track(project, pts, rng)
        _ui_scenes(project, fonts)
        _race(project)
        _menu(project, fonts, pts)
    return Path(path)


def key(code):
    return gd.InputEventKey(physical_keycode=code)


def joy_button(b):
    return gd.InputEventJoypadButton(button_index=b)


def joy_axis(axis, value):
    return gd.InputEventJoypadMotion(axis=axis, axis_value=value)


def _settings(project) -> None:
    actions = {
        "accelerate": [key(gd.KEY_W), key(gd.KEY_UP), joy_axis(gd.JOY_AXIS_TRIGGER_RIGHT, 1.0), joy_button(gd.JOY_BUTTON_A)],
        "brake": [key(gd.KEY_S), key(gd.KEY_DOWN), joy_axis(gd.JOY_AXIS_TRIGGER_LEFT, 1.0), joy_button(gd.JOY_BUTTON_X)],
        "steer_left": [key(gd.KEY_A), key(gd.KEY_LEFT), joy_axis(gd.JOY_AXIS_LEFT_X, -1.0)],
        "steer_right": [key(gd.KEY_D), key(gd.KEY_RIGHT), joy_axis(gd.JOY_AXIS_LEFT_X, 1.0)],
        "handbrake": [key(gd.KEY_SPACE), joy_button(gd.JOY_BUTTON_B)],
        "respawn": [key(gd.KEY_R), joy_button(gd.JOY_BUTTON_Y)],
        "camera": [key(gd.KEY_C), joy_button(gd.JOY_BUTTON_RIGHT_SHOULDER)],
        "pause": [key(gd.KEY_ESCAPE), key(gd.KEY_P), joy_button(gd.JOY_BUTTON_START)],
    }
    project.settings.update({
        "application/config/description": "Arcade racing on a mountain circuit at golden hour.",
        "display/window/size/viewport_width": 1280,
        "display/window/size/viewport_height": 720,
        "display/window/size/window_width_override": 1600,
        "display/window/size/window_height_override": 900,
        "display/window/stretch/mode": "canvas_items",
        "display/window/stretch/aspect": "expand",
        "physics/3d/physics_engine": "Jolt Physics",
        "physics/common/physics_ticks_per_second": 120,
        "physics/common/max_physics_steps_per_frame": 12,
        "rendering/anti_aliasing/quality/msaa_3d": 2,
        "rendering/anti_aliasing/quality/use_debanding": True,
        "rendering/lights_and_shadows/directional_shadow/size": 4096,
        "rendering/lights_and_shadows/directional_shadow/soft_shadow_filter_quality": 3,
        "rendering/environment/defaults/default_clear_color": C("#d79a6a"),
        "layer_names/3d_physics/layer_1": "track",
        "layer_names/3d_physics/layer_2": "cars",
        **{f"input/{name}": {"deadzone": 0.2, "events": ev} for name, ev in actions.items()},
    })


SHADERS = ["sky", "road", "curb", "barrier", "terrain", "foliage", "water", "car_paint", "lamp"]


def _shaders(project) -> None:
    project.save(gd.ShaderInclude(code=read("noise.gdshaderinc")), "res://shaders/noise.gdshaderinc")
    for name in SHADERS:
        project.save(gd.Shader(code=read(f"{name}.gdshader")), f"res://shaders/{name}.gdshader")
    project.save(gd.Shader(code=VIGNETTE), "res://shaders/vignette.gdshader")
    project.save(gd.Shader(code=BLUR), "res://shaders/blur.gdshader")


VIGNETTE = """shader_type canvas_item;
// Darkened screen edges.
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
// Frosted backdrop for menus over the race: blurred, darkened screen.
uniform sampler2D screen_tex : hint_screen_texture, filter_linear_mipmap;
uniform float lod = 3.0;
uniform vec4 tint : source_color = vec4(0.02, 0.03, 0.05, 0.55);

void fragment() {
	vec3 c = textureLod(screen_tex, SCREEN_UV, lod).rgb;
	COLOR = vec4(mix(c, tint.rgb, tint.a), 1.0);
}
"""


def _shader_mat(project, shader, name, **params):
    m = gd.ShaderMaterial(shader=project.load(f"res://shaders/{shader}.gdshader"))
    for k, v in params.items():
        m.set_shader_parameter(k, v)
    M[name] = project.load(project.save(m, f"res://materials/{name}.tres"))
    return M[name]


def _std(project, name, color, rough=0.8, metal=0.0, **kw):
    m = gd.StandardMaterial3D(albedo_color=C(color) if isinstance(color, str) else color, roughness=rough,
                              metallic=metal, **kw)
    M[name] = project.load(project.save(m, f"res://materials/{name}.tres"))
    return M[name]


def _materials(project, pts) -> None:
    lap = len(pts) * tg.STEP
    _shader_mat(project, "road", "road", lap_length=lap, half_width=tg.HALF)
    _shader_mat(project, "curb", "curb")
    _shader_mat(project, "barrier", "barrier")
    _shader_mat(project, "terrain", "terrain", water_level=tg.WATER_Y)
    _shader_mat(project, "foliage", "pine", albedo=C("#2c4a26"), sway=0.025)
    _shader_mat(project, "foliage", "leaf", albedo=C("#4b6b2a"), sway=0.04)
    _shader_mat(project, "foliage", "bush", albedo=C("#3f5f24"), sway=0.06)
    _shader_mat(project, "water", "water")
    _shader_mat(project, "car_paint", "paint")
    _shader_mat(project, "lamp", "lamp")
    _std(project, "trunk", "#4a3424", 0.95)
    _std(project, "rock", "#7c7a74", 0.9)
    _std(project, "tire", "#141416", 0.85)
    _std(project, "rim", "#b9bcc2", 0.25, 0.9)
    _std(project, "rim_dark", "#2b2d31", 0.35, 0.8)
    _std(project, "carbon", "#16171a", 0.45, 0.3)
    _std(project, "chrome", "#d9dce1", 0.12, 1.0)
    _std(project, "glass", "#0c1016", 0.04, 0.6)
    _std(project, "grille", "#0a0a0c", 0.6)
    _std(project, "concrete", "#9a978f", 0.95)
    _std(project, "concrete_dark", "#6f6c66", 0.95)
    _std(project, "steel", "#5d6168", 0.45, 0.7)
    _std(project, "steel_light", "#a7adb5", 0.4, 0.8)
    _std(project, "seat_blue", "#1e4e9c", 0.7)
    _std(project, "seat_red", "#a3221d", 0.7)
    _std(project, "roof", "#e8e6e0", 0.6, 0.2)
    _std(project, "pit_wall", "#d9d6cf", 0.8)
    _std(project, "pit_door", "#2a2f38", 0.6, 0.4)
    _std(project, "window", "#1d2a38", 0.08, 0.5)
    _std(project, "tyre_stack", "#1b1b1d", 0.9)
    _std(project, "banner_orange", ACCENT, 0.6)
    _std(project, "banner_dark", "#111827", 0.6)
    _std(project, "crowd", "#ffffff", 0.9)
    _std(project, "board_white", "#f4f4f2", 0.6)
    smoke = gd.StandardMaterial3D(albedo_color=rgba(0.85, 0.85, 0.85, 0.32), roughness=1.0,
                                  transparency=gd.BaseMaterial3D.TRANSPARENCY_ALPHA,
                                  shading_mode=gd.BaseMaterial3D.SHADING_MODE_UNSHADED,
                                  billboard_mode=gd.BaseMaterial3D.BILLBOARD_PARTICLES,
                                  vertex_color_use_as_albedo=True)
    M["smoke"] = project.load(project.save(smoke, "res://materials/smoke.tres"))


# --- theme ------------------------------------------------------------------------------------

def sbf(bg, radius=4, margins=(20, 12, 20, 12), border=None, widths=(0, 0, 0, 0), shadow=0, draw_center=True,
        skew=0.0):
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
    if skew:
        sb.skew = (skew, 0)
    return sb


def _theme(project) -> dict:
    slant = gd.Transform2D((1, 0), (0.2, 1), (0, 0))
    body = project.load(project.save(gd.FontVariation(variation_embolden=0.3), "res://ui/font_body.tres"))
    title = project.load(project.save(gd.FontVariation(variation_embolden=1.2, variation_transform=slant,
                                                       spacing_glyph=1), "res://ui/font_title.tres"))
    italic = project.load(project.save(gd.FontVariation(variation_embolden=0.7, variation_transform=slant),
                                       "res://ui/font_italic.tres"))
    t = gd.Theme(default_font=body, default_font_size=20)
    accent = C(ACCENT)
    btn = dict(radius=2, margins=(26, 12, 26, 12), skew=0.18)
    t.set_stylebox("normal", "Button", sbf(rgba(0.04, 0.05, 0.07, 0.78), border=rgba(1, 1, 1, 0.12),
                                           widths=(4, 0, 0, 0), **btn))
    t.set_stylebox("hover", "Button", sbf(C(ACCENT, 0.95), border=C("#fed7aa"), widths=(4, 0, 0, 0), **btn))
    t.set_stylebox("pressed", "Button", sbf(C("#c2410c"), border=C("#fed7aa"), widths=(4, 0, 0, 0), **btn))
    t.set_stylebox("hover_pressed", "Button", sbf(C("#c2410c"), border=C("#fed7aa"), widths=(4, 0, 0, 0), **btn))
    t.set_stylebox("focus", "Button", sbf(rgba(0, 0, 0, 0), border=C(CYAN, 0.9), widths=(4, 0, 0, 0),
                                          draw_center=False, **btn))
    t.set_stylebox("disabled", "Button", sbf(rgba(0.04, 0.05, 0.07, 0.4), **btn))
    for name, color in [("font_color", C(TEXT)), ("font_hover_color", C("#ffffff")),
                        ("font_pressed_color", C("#ffffff")), ("font_focus_color", C("#ffffff")),
                        ("font_hover_pressed_color", C("#ffffff")), ("font_disabled_color", rgba(1, 1, 1, 0.3))]:
        t.set_color(name, "Button", color)
    t.set_font("font", "Button", italic)
    t.set_font_size("font_size", "Button", 22)
    empty = gd.StyleBoxEmpty()
    for st in ["normal", "hover", "pressed", "hover_pressed"]:
        t.set_stylebox(st, "CheckButton", empty)
    t.set_stylebox("focus", "CheckButton", sbf(rgba(0, 0, 0, 0), 3, (0, 0, 0, 0), C(CYAN, 0.7), (0, 0, 0, 2),
                                               draw_center=False))
    for st, bg in [("normal", rgba(1, 1, 1, 0.07)), ("hover", C(ACCENT, 0.9)), ("pressed", C("#c2410c"))]:
        t.set_stylebox(st, "OptionButton", sbf(bg, 3, (14, 6, 14, 6)))
    t.set_stylebox("focus", "OptionButton", sbf(rgba(0, 0, 0, 0), 3, (14, 6, 14, 6), C(CYAN, 0.8), (1, 1, 1, 1),
                                                draw_center=False))
    t.set_font_size("font_size", "OptionButton", 18)
    t.set_stylebox("panel", "PopupMenu", sbf(rgba(0.04, 0.05, 0.07, 0.98), 4, (6, 6, 6, 6), rgba(1, 1, 1, 0.1),
                                             (1, 1, 1, 1)))
    t.set_stylebox("hover", "PopupMenu", sbf(C(ACCENT, 0.9), 2, (10, 4, 10, 4)))
    t.set_font_size("font_size", "PopupMenu", 18)
    t.set_stylebox("panel", "PanelContainer", sbf(rgba(0.03, 0.04, 0.06, 0.86), 6, (32, 28, 32, 28),
                                                  rgba(1, 1, 1, 0.08), (1, 1, 1, 1), shadow=20))
    t.set_type_variation("HudPanel", "PanelContainer")
    t.set_stylebox("panel", "HudPanel", sbf(rgba(0.02, 0.03, 0.05, 0.62), 4, (18, 10, 18, 10),
                                            C(ACCENT, 0.9), (4, 0, 0, 0), skew=0.12))
    t.set_type_variation("KeyLabel", "Label")
    t.set_stylebox("normal", "KeyLabel", sbf(rgba(1, 1, 1, 0.06), 4, (10, 3, 10, 3), C(CYAN, 0.6), (1, 1, 1, 2)))
    t.set_color("font_color", "KeyLabel", C(CYAN))
    t.set_font_size("font_size", "KeyLabel", 16)
    t.set_color("font_color", "Label", C(TEXT))
    t.set_stylebox("slider", "HSlider", sbf(rgba(1, 1, 1, 0.14), 3, (0, 3, 0, 3)))
    t.set_stylebox("grabber_area", "HSlider", sbf(accent, 3, (0, 3, 0, 3)))
    t.set_stylebox("background", "ProgressBar", sbf(rgba(1, 1, 1, 0.1), 2, (0, 0, 0, 0)))
    t.set_stylebox("fill", "ProgressBar", sbf(accent, 2, (0, 0, 0, 0)))
    t.set_stylebox("separator", "HSeparator", sbf(rgba(1, 1, 1, 0.1), 0, (0, 1, 0, 1)))
    t.set_constant("separation", "HSeparator", 18)
    project.save(t, "res://ui/theme.tres")
    project.settings["gui/theme/custom"] = "res://ui/theme.tres"
    return {"body": body, "title": title, "italic": italic}


# --- car --------------------------------------------------------------------------------------

def _interp(keys, t):
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t <= t1:
            f = (t - t0) / (t1 - t0)
            f = f * f * (3 - 2 * f)
            return v0 + (v1 - v0) * f
    return keys[-1][1]


CAR_LEN = 4.5
AXLE_R, AXLE_F = -1.38, 1.38
WHEEL_R = 0.34
TRACK_W = 0.83


def _t_of(z):
    return (z + CAR_LEN / 2) / CAR_LEN


BOTTOM = [(0.0, 0.34), (0.05, 0.27), (0.15, 0.25), (0.85, 0.25), (0.95, 0.27), (1.0, 0.31)]
TOP = [(0.0, 0.80), (0.05, 0.90), (0.16, 0.94), (0.32, 0.92), (0.55, 0.86), (0.72, 0.80), (0.86, 0.73),
       (0.95, 0.60), (1.0, 0.47)]
HALFW = [(0.0, 0.80), (0.05, 0.90), (0.18, 0.95), (0.45, 0.90), (0.7, 0.92), (0.88, 0.91), (0.96, 0.84),
         (1.0, 0.72)]


def _body_profile(t):
    bottom = _interp(BOTTOM, t)
    top = _interp(TOP, t)
    hw = _interp(HALFW, t)
    for tw, bulge in ((_t_of(AXLE_R), 0.05), (_t_of(AXLE_F), 0.035)):
        g = math.exp(-((t - tw) / 0.075) ** 2)
        hw += bulge * g
        top += 0.035 * g
        # Wheel arch: the body's underside rises over each wheel, so the wheels show from the side.
        a = (t - tw) / (WHEEL_R * 1.18 / CAR_LEN)
        if abs(a) < 1:
            bottom = max(bottom, 0.34 + (WHEEL_R + 0.05) * math.sqrt(1 - a * a))
    return bottom, top, hw


def _body_mesh(rows=56, ring=28, n=5.0):
    m = tg.Mesh()
    rings = []
    for r in range(rows + 1):
        t = r / rows
        z = -CAR_LEN / 2 + t * CAR_LEN
        bottom, top, hw = _body_profile(t)
        yc, hh = (top + bottom) / 2, (top - bottom) / 2
        row = []
        for k in range(ring):
            a = TAU * k / ring
            ca, sa = math.cos(a), math.sin(a)
            x = hw * math.copysign(abs(ca) ** (2 / n), ca)
            y = yc + hh * math.copysign(abs(sa) ** (2 / n), sa)
            row.append(m.vert((x, y, z), (t, k / ring)))
        rings.append(row)
    for r in range(rows):
        for k in range(ring):
            a, b = rings[r][k], rings[r][(k + 1) % ring]
            d, c = rings[r + 1][k], rings[r + 1][(k + 1) % ring]
            m.i += [a, d, c, a, c, b]
    for r, front in ((0, False), (rows, True)):
        ps = [m.v[j] for j in rings[r]]
        cx = sum(p[0] for p in ps) / len(ps)
        cy = sum(p[1] for p in ps) / len(ps)
        normal = (0, 0, 1 if front else -1)
        c = m.vert((cx, cy, ps[0][2]), n=normal)
        cap = [m.vert(p, n=normal) for p in ps]
        for k in range(ring):
            p, q = cap[k], cap[(k + 1) % ring]
            m.tri(c, q, p) if front else m.tri(c, p, q)
    return m


def _cabin_mesh(t0=0.25, t1=0.71, rows=30, seg=16, theta=(0.0, math.pi), grow=0.0, span=(0.0, 1.0)):
    m = tg.Mesh()
    rings = []
    for r in range(rows + 1):
        u = span[0] + (span[1] - span[0]) * r / rows
        t = t0 + (t1 - t0) * u
        z = -CAR_LEN / 2 + t * CAR_LEN
        _, top, hw = _body_profile(t)
        h = 0.43 * _smooth(0.0, 0.36, u) * (1 - _smooth(0.52, 1.0, u))
        base = top - 0.04
        wb, wr = hw * 0.84, hw * 0.6
        row = []
        for k in range(seg + 1):
            a = theta[0] + (theta[1] - theta[0]) * k / seg
            ca, sa = math.cos(a), math.sin(a)
            s = max(sa, 0.0) ** 0.55
            x = (wb * (1 - s) + wr * s) * math.copysign(abs(ca) ** 0.5, ca)
            y = base + h * s
            row.append(m.vert((x * (1 + grow), y + grow * 0.6 * s, z), (u, k / seg)))
        rings.append(row)
    for r in range(rows):
        for k in range(seg):
            a, b = rings[r][k], rings[r][k + 1]
            d, c = rings[r + 1][k], rings[r + 1][k + 1]
            m.i += [a, d, c, a, c, b]
    return m


def _smooth(a, b, x):
    f = max(0.0, min(1.0, (x - a) / (b - a)))
    return f * f * (3 - 2 * f)


def _wheel(car, name, x, z, front):
    w = car.add(gd.VehicleWheel3D(
        name=name, position=(x, 0.52, z), use_as_traction=not front, use_as_steering=front,
        wheel_radius=WHEEL_R, wheel_rest_length=0.2, suspension_travel=0.22, suspension_stiffness=60.0,
        suspension_max_force=16000.0, damping_compression=0.45, damping_relaxation=0.65,
        wheel_friction_slip=3.2, wheel_roll_influence=0.08))
    side = 1 if x > 0 else -1
    cyl(w, "Tire", WHEEL_R, 0.27, (0, 0, 0), "tire", rot=(0, 0, math.pi / 2), seg=24)
    cyl(w, "Sidewall", WHEEL_R - 0.03, 0.275, (0, 0, 0), "grille", rot=(0, 0, math.pi / 2), seg=24, shadow=False)
    cyl(w, "Rim", 0.225, 0.28, (0, 0, 0), "rim_dark", rot=(0, 0, math.pi / 2), seg=20, shadow=False)
    for k in range(5):
        a = k * TAU / 5
        box(w, f"Spoke{k}", (0.03, 0.2, 0.055), (side * 0.142, math.cos(a) * 0.1, math.sin(a) * 0.1), "rim",
            rot=(a, 0, 0), shadow=False)
    cyl(w, "Hub", 0.05, 0.03, (side * 0.15, 0, 0), "chrome", rot=(0, 0, math.pi / 2), seg=10, shadow=False)
    return w


def _particles_smoke(name, pos):
    grad = gd.Gradient(offsets=gd.PackedFloat32Array([0.0, 0.25, 1.0]),
                       colors=gd.PackedColorArray([rgba(1, 1, 1, 0.0), rgba(1, 1, 1, 0.55), rgba(1, 1, 1, 0.0)]))
    curve = gd.Curve()
    curve.add_point((0, 0.35))
    curve.add_point((1, 1.0))
    return gd.CPUParticles3D(
        name=name, position=pos, emitting=False, amount=48, lifetime=1.4, local_coords=False,
        mesh=gd.QuadMesh(size=(1.4, 1.4), material=M["smoke"]), direction=(0, 1, 0), spread=60.0,
        initial_velocity_min=0.5, initial_velocity_max=1.8, gravity=(0, 0.6, 0), damping_min=1.0, damping_max=2.0,
        scale_amount_min=0.6, scale_amount_max=1.4, scale_amount_curve=curve, color_ramp=grad, cast_shadow=0)


def _car(project) -> None:
    car_gd = project.scripts.create("res://scripts/car.gd", read("car.gd"))
    car = gd.VehicleBody3D(name="Car", mass=1250.0, collision_layer=2, collision_mask=1 | 2,
                           center_of_mass_mode=gd.RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM,
                           center_of_mass=(0, 0.15, 0.05), continuous_cd=True, can_sleep=False,
                           angular_damp=0.8,
                           physics_material_override=gd.PhysicsMaterial(friction=0.25, bounce=0.05))
    car.script = car_gd
    car.add(gd.CollisionShape3D(name="BodyShape", shape=gd.BoxShape3D(size=(1.84, 0.5, 4.4)), position=(0, 0.6, 0)))
    car.add(gd.CollisionShape3D(name="CabinShape", shape=gd.BoxShape3D(size=(1.3, 0.42, 1.9)), position=(0, 1.04, -0.15)))
    body = car.add(gd.Node3D(name="Body"))
    part(body, "PaintBody", array_mesh([(_body_mesh(), M["paint"])]))
    part(body, "Glass", array_mesh([(_cabin_mesh(), M["glass"])]))
    part(body, "PaintRoof", array_mesh([(_cabin_mesh(rows=16, seg=10, theta=(0.2 * math.pi, 0.8 * math.pi),
                                                     grow=0.012, span=(0.22, 0.6)), M["paint"])]))
    # Trim, lights and aero.
    box(body, "Splitter", (1.78, 0.04, 0.32), (0, 0.27, 2.12), "carbon")
    box(body, "Diffuser", (1.5, 0.14, 0.24), (0, 0.33, -2.18), "carbon")
    for side in (-1, 1):
        s = "L" if side > 0 else "R"
        box(body, f"Skirt{s}", (0.07, 0.11, 1.9), (side * 0.93, 0.31, 0.0), "carbon")
        lamp = box(body, f"Head{s}", (0.44, 0.07, 0.24), (side * 0.56, 0.61, 1.97), "lamp", rot=(-0.42, 0, 0),
                   shadow=False)
        lamp.set_instance_shader_parameter("glow", rgba(0.85, 0.92, 1.0))
        lamp.set_instance_shader_parameter("energy", 2.5)
        tail = box(body, f"Tail{s}", (0.5, 0.07, 0.05), (side * 0.5, 0.79, -2.22), "lamp", shadow=False)
        tail.set_instance_shader_parameter("glow", rgba(1.0, 0.04, 0.02))
        tail.set_instance_shader_parameter("energy", 1.6)
        box(body, f"PaintMirror{s}", (0.18, 0.08, 0.1), (side * 0.93, 0.98, 0.62), "paint")
        cyl(body, f"Exhaust{s}", 0.045, 0.14, (side * 0.3, 0.34, -2.22), "chrome", rot=(math.pi / 2, 0, 0), seg=10)
        box(body, f"WingPlate{s}", (0.03, 0.2, 0.4), (side * 0.86, 1.1, -2.0), "carbon")
        box(body, f"Strut{s}", (0.04, 0.24, 0.09), (side * 0.45, 0.96, -1.97), "carbon")
        num = body.add(gd.Label3D(name=f"Number{s}", text="1", font_size=96, pixel_size=0.0032, outline_size=18,
                                  position=(side * 0.965, 0.58, 0.1), rotation=(0, side * math.pi / 2, 0),
                                  double_sided=False))
        num.font = project.load("res://ui/font_title.tres")
    tailbar = box(body, "TailBar", (1.0, 0.025, 0.04), (0, 0.8, -2.22), "lamp", shadow=False)
    tailbar.set_instance_shader_parameter("glow", rgba(1.0, 0.04, 0.02))
    tailbar.set_instance_shader_parameter("energy", 1.6)
    box(body, "Wing", (1.72, 0.035, 0.34), (0, 1.09, -2.0), "carbon")
    box(body, "Grille", (1.0, 0.16, 0.05), (0, 0.4, 2.2), "grille")
    _wheel(car, "WheelFL", TRACK_W, AXLE_F, True)
    _wheel(car, "WheelFR", -TRACK_W, AXLE_F, True)
    _wheel(car, "WheelRL", TRACK_W, AXLE_R, False)
    _wheel(car, "WheelRR", -TRACK_W, AXLE_R, False)
    car.add(_particles_smoke("SmokeL", (TRACK_W, 0.15, AXLE_R)))
    car.add(_particles_smoke("SmokeR", (-TRACK_W, 0.15, AXLE_R)))
    tag = car.add(gd.Label3D(name="Tag", text="", font_size=44, pixel_size=0.006, outline_size=14,
                             position=(0, 2.1, 0), billboard=gd.BaseMaterial3D.BILLBOARD_ENABLED, visible=False,
                             modulate=rgba(1, 1, 1, 0.9), fixed_size=False, visibility_range_begin=14.0,
                             visibility_range_begin_margin=4.0, visibility_range_end=160.0,
                             visibility_range_fade_mode=gd.GeometryInstance3D.VISIBILITY_RANGE_FADE_SELF))
    tag.font = project.load("res://ui/font_italic.tres")
    project.new_scene("res://scenes/car.tscn", root=car).save()


# --- track ------------------------------------------------------------------------------------

def _track(project, pts, rng) -> None:
    track_gd = project.scripts.create("res://scripts/track.gd", read("track.gd"))
    fr = tg.frames(pts)
    n = len(pts)
    k = tg.curvature(pts)
    idx = tg.TrackIndex(pts)

    track = gd.Node3D(name="Track")
    track.script = track_gd
    track.vars.points = gd.PackedVector3Array(pts)
    track.vars.speeds = gd.PackedFloat32Array(tg.speed_profile(pts))
    # Racing line: towards the inside of corners, smoothed so it starts early and ends late.
    line = [max(-4.0, min(4.0, c * 260.0)) for c in k]
    for _ in range(30):
        line = [(line[i - 1] + line[i] + line[(i + 1) % n]) / 3 for i in range(n)]
    track.vars.lines = gd.PackedFloat32Array(line)
    track.vars.step = tg.STEP
    track.vars.half_width = tg.HALF

    _environment(project, track)

    # Road: asphalt, verges with a skirt down into the terrain, and kerbs on the corners.
    road = track.add(gd.StaticBody3D(name="Road", collision_layer=1, collision_mask=0,
                                     physics_material_override=gd.PhysicsMaterial(friction=1.0)))
    asphalt = tg.strip(pts, fr, [-tg.HALF - 0.1, 0.0, tg.HALF + 0.1], [0.0, 0.0, 0.0],
                       [-tg.HALF - 0.1, 0.0, tg.HALF + 0.1])
    gravel = (1.0, 0, 0, 1)
    grass = (0.0, 0, 0, 1)
    verge = tg.strip(pts, fr, [-tg.SKIRT, -tg.SHOULDER - 0.6, -tg.HALF - 1.5, -tg.HALF], [-0.9, -0.03, -0.03, -0.03],
                     [0, 0, 0, 0], colors=[grass, grass, gravel, gravel])
    tg.strip(pts, fr, [tg.HALF, tg.HALF + 1.5, tg.SHOULDER + 0.6, tg.SKIRT], [-0.03, -0.03, -0.03, -0.9],
             [0, 0, 0, 0], colors=[gravel, gravel, grass, grass], mesh=verge)
    corners = tg.runs([abs(c) > 1 / 140 for c in k])
    curbs = tg.Mesh()
    for side in (-1, 1):
        offs = [tg.HALF - 0.05, tg.HALF + 0.35, tg.HALF + 1.0, tg.HALF + 1.4]
        hs = [0.005, 0.07, 0.07, -0.02]
        if side < 0:
            offs = [-o for o in reversed(offs)]
            hs = list(reversed(hs))
        # Only on the inside and outside of corners, not along the straights.
        tg.strip(pts, fr, offs, hs, [0, 0, 0, 0], subset=corners, mesh=curbs)
    road.add(gd.MeshInstance3D(name="Surface", mesh=array_mesh([(asphalt, M["road"]), (verge, M["terrain"]),
                                                                 (curbs, M["curb"])])))
    faces = asphalt.faces() + verge.faces() + curbs.faces()
    road.add(gd.CollisionShape3D(name="Shape", shape=gd.ConcavePolygonShape3D(
        data=gd.PackedVector3Array(faces), backface_collision=True)))

    # Barriers on both sides.
    walls = track.add(gd.StaticBody3D(name="Barriers", collision_layer=1, collision_mask=0,
                                      physics_material_override=gd.PhysicsMaterial(friction=0.1, bounce=0.15)))
    wall = tg.Mesh()
    s, w, hgt = tg.SHOULDER, 0.45, 1.05
    tg.strip(pts, fr, [s, s, s + w, s + w], [-0.4, hgt, hgt, -0.4], [-0.4, hgt, hgt, -0.4], mesh=wall)
    tg.strip(pts, fr, [-s - w, -s - w, -s, -s], [-0.4, hgt, hgt, -0.4], [-0.4, hgt, hgt, -0.4], mesh=wall)
    walls.add(gd.MeshInstance3D(name="Mesh", mesh=array_mesh([(wall, M["barrier"])])))
    # Collision: thick boxes every 4 m, taller than the wall. Thin two-sided triangles let a
    # car that hits them hard at a steep angle get pushed out of the far side.
    with project.batch():
        for i in range(0, n, 2):
            a_, b_ = pts[i], pts[(i + 2) % n]
            tx, tz = b_[0] - a_[0], b_[2] - a_[2]
            seg = math.hypot(tx, tz)
            tx, tz = tx / seg, tz / seg
            rx, rz = -tz, tx
            mx, my, mz = (a_[0] + b_[0]) / 2, (a_[1] + b_[1]) / 2, (a_[2] + b_[2]) / 2
            for side in (-1, 1):
                off = side * (tg.SHOULDER + 0.75)
                walls.add(gd.CollisionShape3D(
                    name=f"{'L' if side < 0 else 'R'}{i // 2}", shape=gd.BoxShape3D(size=(1.5, 2.4, seg + 0.8)),
                    position=(mx + rx * off, my + 0.7, mz + rz * off), rotation=(0, math.atan2(tx, tz), 0)))

    _terrain(project, track, pts, idx)
    _lake(track)
    _scenery(project, track, pts, fr, k, idx, rng)
    project.new_scene("res://scenes/track.tscn", root=track).save()


def _environment(project, track) -> None:
    sky_mat = gd.ShaderMaterial(shader=project.load("res://shaders/sky.gdshader"))
    sky = gd.Sky(sky_material=sky_mat, radiance_size=gd.Sky.RADIANCE_SIZE_256)
    env = gd.Environment(
        background_mode=gd.Environment.BG_SKY, sky=sky,
        ambient_light_source=gd.Environment.AMBIENT_SOURCE_SKY, ambient_light_energy=1.0,
        reflected_light_source=gd.Environment.REFLECTION_SOURCE_SKY,
        tonemap_mode=gd.Environment.TONE_MAPPER_ACES, tonemap_exposure=1.0, tonemap_white=6.0,
        glow_enabled=True, glow_intensity=0.55, glow_bloom=0.06, glow_hdr_threshold=1.1,
        glow_blend_mode=gd.Environment.GLOW_BLEND_MODE_SOFTLIGHT,
        fog_enabled=True, fog_light_color=C("#e9b48a"), fog_light_energy=1.0, fog_density=0.00055,
        fog_sun_scatter=0.25, fog_sky_affect=0.15, fog_aerial_perspective=0.45,
        volumetric_fog_enabled=True, volumetric_fog_density=0.0012, volumetric_fog_albedo=C("#f5d6b5"),
        volumetric_fog_anisotropy=0.6, volumetric_fog_length=180.0, volumetric_fog_sky_affect=0.0,
        ssao_enabled=True, ssao_radius=1.4, ssao_intensity=1.5,
        ssil_enabled=True, ssil_intensity=0.8,
        ssr_enabled=True, ssr_max_steps=56, ssr_fade_in=0.2, ssr_fade_out=2.0,
        adjustment_enabled=True, adjustment_saturation=1.12, adjustment_contrast=1.04)
    env = project.load(project.save(env, "res://world/environment.tres"))
    track.add(gd.WorldEnvironment(name="Environment", environment=env))
    # Low sun ahead and to the left on the main straight.
    track.add(gd.DirectionalLight3D(
        name="Sun", rotation=(math.radians(-16), math.radians(128), 0), light_color=C("#ffd2a6"),
        light_energy=2.3, shadow_enabled=True, directional_shadow_max_distance=260.0,
        directional_shadow_mode=gd.DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS, directional_shadow_blend_splits=True,
        shadow_blur=1.2, light_angular_distance=0.6))


def _axis(c, inner, step, far):
    """Grid coordinates: `step` apart within `inner` of c, then growing geometrically to `far`."""
    xs = [c + d for d in [i * step for i in range(-int(inner / step), int(inner / step) + 1)]]
    out_r, d, s = [], inner, step
    while d < far:
        s = min(s * 1.2, 90.0)
        d += s
        out_r.append(d)
    return [c - d for d in reversed(out_r)] + xs + [c + d for d in out_r]


TERRAIN_CENTER = [0.0, 0.0]


def _mountain(x, z, cx, cz):
    r = math.hypot(x - cx, z - cz)
    f = _smooth(620.0, 1300.0, r)
    if f <= 0:
        return 0.0
    ridge = 1.0 - abs(tg.fbm(x / 420, z / 420, 4, 41) * 2 - 1)
    return f * (30 + 230 * ridge * (0.45 + tg.fbm(x / 800, z / 800, 3, 77)))


def _terrain(project, track, pts, idx) -> None:
    xs0 = [p[0] for p in pts]
    zs0 = [p[2] for p in pts]
    cx, cz = (min(xs0) + max(xs0)) / 2, (min(zs0) + max(zs0)) / 2
    TERRAIN_CENTER[:] = [cx, cz]
    xs = _axis(cx, 560, 5.0, 2600)
    zs = _axis(cz, 560, 5.0, 2600)
    W, H = len(xs), len(zs)
    hgt = [[0.0] * W for _ in range(H)]
    gravel = [[0.0] * W for _ in range(H)]
    for j, z in enumerate(zs):
        for i, x in enumerate(xs):
            near = abs(x - cx) < 600 and abs(z - cz) < 600
            if near:
                h = tg.terrain_height(idx, x, z)
                d, _ = idx.lateral(x, z, reach=1)
                gravel[j][i] = 1.0 - _smooth(tg.SKIRT, tg.SKIRT + 6, d)
            else:
                h = tg.base_height(x, z)
            hgt[j][i] = h + _mountain(x, z, cx, cz)
    m = tg.Mesh()
    for j, z in enumerate(zs):
        for i, x in enumerate(xs):
            i0, i1 = max(i - 1, 0), min(i + 1, W - 1)
            j0, j1 = max(j - 1, 0), min(j + 1, H - 1)
            dx = (hgt[j][i1] - hgt[j][i0]) / (xs[i1] - xs[i0])
            dz = (hgt[j1][i] - hgt[j0][i]) / (zs[j1] - zs[j0])
            nl = math.sqrt(dx * dx + 1 + dz * dz)
            m.vert((x, hgt[j][i], z), (0, 0), n=(-dx / nl, 1 / nl, -dz / nl), c=(gravel[j][i], 0, 0, 1))
    for j in range(H - 1):
        for i in range(W - 1):
            a = j * W + i
            b, c, d = a + 1, a + W + 1, a + W
            m.i += [a, b, c, a, c, d]
    track.add(gd.MeshInstance3D(name="Terrain", mesh=array_mesh([(m, M["terrain"])])))


def _lake(track) -> None:
    lx, lz, lr = tg.LAKE
    m = tg.Mesh()
    c = m.vert((0, 0, 0), (0, 0), n=(0, 1, 0))
    seg = 64
    ring = [m.vert((math.cos(a) * (lr + 24), 0, math.sin(a) * (lr + 24)), (0, 0), n=(0, 1, 0))
            for a in (TAU * k / seg for k in range(seg))]
    for k in range(seg):
        m.tri(c, ring[(k + 1) % seg], ring[k])
    track.add(gd.MeshInstance3D(name="Lake", mesh=array_mesh([(m, M["water"])]), position=(lx, tg.WATER_Y, lz),
                                cast_shadow=0))


def _pine_mesh():
    m = tg.Mesh()
    for (y0, h, r) in ((1.6, 4.6, 2.3), (3.6, 4.0, 1.8), (5.6, 3.4, 1.25), (7.4, 2.6, 0.75)):
        seg = 9
        tip = m.vert((0, y0 + h, 0), (0.5, (y0 + h) / 10))
        base = [m.vert((math.cos(TAU * k / seg) * r, y0 + (0.25 if k % 2 else 0.0), math.sin(TAU * k / seg) * r),
                       (k / seg, y0 / 10)) for k in range(seg)]
        for k in range(seg):
            m.tri(tip, base[k], base[(k + 1) % seg])
        under = m.vert((0, y0 + 0.4, 0), (0.5, y0 / 10))
        for k in range(seg):
            m.tri(under, base[(k + 1) % seg], base[k])
    return m


def _blob_mesh(r, seed, rings=6, seg=10, squash=0.8):
    rnd = random.Random(seed)
    m = tg.Mesh()
    grid = []
    for j in range(rings + 1):
        phi = math.pi * j / rings
        row = []
        for k in range(seg):
            th = TAU * k / seg
            jit = 1.0 + rnd.uniform(-0.16, 0.16) if 0 < j < rings else 1.0
            x = math.sin(phi) * math.cos(th) * r * jit
            z = math.sin(phi) * math.sin(th) * r * jit
            y = math.cos(phi) * r * squash * jit
            row.append(m.vert((x, y, z), (k / seg, 1 - j / rings)))
        grid.append(row)
    for j in range(rings):
        for k in range(seg):
            a, b = grid[j][k], grid[j][(k + 1) % seg]
            d, c = grid[j + 1][k], grid[j + 1][(k + 1) % seg]
            m.i += [a, b, c, a, c, d]
    return m


def _leafy_mesh():
    m = tg.Mesh()
    for (ox, oy, oz, r, seed) in ((0, 5.2, 0, 2.6, 1), (1.2, 6.4, 0.5, 1.9, 2), (-1.1, 6.0, -0.6, 2.0, 3),
                                  (0.2, 7.3, -0.2, 1.6, 4)):
        b = _blob_mesh(r, seed)
        base = len(m.v)
        for p, uv in zip(b.v, b.uv):
            m.vert((p[0] + ox, p[1] + oy, p[2] + oz), (uv[0], (p[1] + oy) / 9))
        m.i += [base + i for i in b.i]
    return m


def _scenery(project, track, pts, fr, k, idx, rng) -> None:
    lx, lz, lr = tg.LAKE
    n = len(pts)
    start = pts[0]
    deco = track.add(gd.Node3D(name="Scenery"))

    def clear(x, z):
        """Keep scenery off the track, the lake and the paddock by the main straight."""
        d, _ = idx.nearest(x, z, reach=2)
        if d < tg.SKIRT + 4:
            return False
        if math.hypot(x - lx, z - lz) < lr + 6:
            return False
        if start[0] - 110 < x < start[0] + 90 and -45 < z < 50:
            return False
        return True

    def ground(x, z):
        return tg.terrain_height(idx, x, z) + _mountain(x, z, *TERRAIN_CENTER)

    # Forest: pines in clumps, leafy trees nearer the lake.
    pines, pine_cols, trunks, leafy, leafy_cols, leafy_trunks = [], [], [], [], [], []
    tries = 0
    while len(pines) + len(leafy) < 3600 and tries < 60000:
        tries += 1
        x = rng.uniform(-620, 620)
        z = rng.uniform(-800, 470)
        if math.hypot(x - TERRAIN_CENTER[0], z - TERRAIN_CENTER[1]) > 640:
            continue
        forest = tg.fbm(x / 90, z / 90, 3, 9)
        if forest < 0.42 + rng.random() * 0.15 or not clear(x, z):
            continue
        y = ground(x, z)
        if y < tg.WATER_Y + 0.8:
            continue
        s = rng.uniform(0.75, 1.35)
        near_lake = math.hypot(x - lx, z - lz) < lr + 90
        if near_lake and rng.random() < 0.65:
            leafy.append(xf(x, y - 0.2, z, rng.uniform(0, TAU), s))
            leafy_trunks.append(xf(x, y + 2.0 * s - 0.2, z, 0, (s, s * 1.0, s)))
            leafy_cols.append(hsv(rng.uniform(0.2, 0.28), rng.uniform(0.45, 0.7), rng.uniform(0.75, 1.0)))
        else:
            pines.append(xf(x, y - 0.2, z, rng.uniform(0, TAU), (s, s * rng.uniform(0.9, 1.25), s)))
            trunks.append(xf(x, y + 0.9 * s - 0.2, z, 0, s))
            pine_cols.append(hsv(rng.uniform(0.24, 0.33), rng.uniform(0.4, 0.65), rng.uniform(0.7, 1.0)))
    trees = deco.add(gd.Node3D(name="Trees"))
    with project.batch():
        multimesh(trees, "Pines", array_mesh([(_pine_mesh(), M["pine"])]), pines, pine_cols)
        multimesh(trees, "PineTrunks", gd.CylinderMesh(top_radius=0.16, bottom_radius=0.28, height=1.8,
                                                       radial_segments=6, rings=1, material=M["trunk"]), trunks)
        multimesh(trees, "Leafy", array_mesh([(_leafy_mesh(), M["leaf"])]), leafy, leafy_cols)
        multimesh(trees, "LeafyTrunks", gd.CylinderMesh(top_radius=0.18, bottom_radius=0.3, height=4.2,
                                                        radial_segments=6, rings=1, material=M["trunk"]), leafy_trunks)

    # Bushes and rocks scattered just past the barriers.
    bushes, bush_cols, rocks = [], [], []
    for _ in range(9000):
        if len(bushes) > 900 and len(rocks) > 260:
            break
        i = rng.randrange(n)
        p = pts[i]
        _, (rx, rz) = fr[i]
        side = rng.choice((-1, 1))
        off = side * rng.uniform(tg.SKIRT + 2, tg.SKIRT + 28)
        x, z = p[0] + rx * off, p[2] + rz * off
        if not clear(x, z):
            continue
        y = ground(x, z)
        if rng.random() < 0.78 and len(bushes) <= 900:
            bushes.append(xf(x, y - 0.3, z, rng.uniform(0, TAU), (rng.uniform(0.8, 1.6), rng.uniform(0.6, 1.1),
                                                                   rng.uniform(0.8, 1.6))))
            bush_cols.append(hsv(rng.uniform(0.18, 0.3), rng.uniform(0.4, 0.7), rng.uniform(0.6, 1.0)))
        elif len(rocks) <= 260:
            s = rng.uniform(0.5, 2.4)
            rocks.append(xf(x, y - 0.25 * s, z, rng.uniform(0, TAU), (s * rng.uniform(0.8, 1.4), s * 0.7, s),
                            (rng.uniform(-0.2, 0.2), rng.uniform(-0.2, 0.2))))
    with project.batch():
        multimesh(deco, "Bushes", array_mesh([(_blob_mesh(0.9, 7, 4, 8, 0.7), M["bush"])]), bushes, bush_cols)
        multimesh(deco, "Rocks", array_mesh([(_blob_mesh(1.0, 8, 4, 7, 0.75), M["rock"])]), rocks)

    _start_area(project, track, pts, fr, rng)
    _tyre_walls(project, deco, pts, fr, k)
    _corner_boards(project, deco, pts, fr, k)


def _start_area(project, track, pts, fr, rng) -> None:
    sx, sy, sz = pts[0]
    title_font = project.load("res://ui/font_title.tres")
    # Start gantry across the track at the line; the lamps face the grid.
    g = track.add(gd.Node3D(name="StartGantry", position=(sx, sy, sz)))
    for side in (-1, 1):
        box(g, f"Pillar{'L' if side < 0 else 'R'}", (0.7, 7.4, 0.7), (0, 3.7, side * 12.8), "steel")
    box(g, "Beam", (1.2, 1.4, 26.3), (0, 7.0, 0), "banner_dark")
    box(g, "Stripe", (1.25, 0.18, 26.3), (0, 6.25, 0), "banner_orange")
    lamps = g.add(gd.Node3D(name="Lamps"))
    for i in range(5):
        lamp = part(lamps, f"Lamp{i}", gd.SphereMesh(radius=0.3, height=0.6, radial_segments=16, rings=8,
                                                     material=M["lamp"]), (-0.62, 7.05, (i - 2) * 0.9), shadow=False)
        lamp.set_instance_shader_parameter("glow", rgba(0.06, 0.02, 0.02))
        lamp.set_instance_shader_parameter("energy", 6.0)
    for side, rot in ((-1, -math.pi / 2), (1, math.pi / 2)):
        lab = g.add(gd.Label3D(name=f"Title{'Back' if side > 0 else 'Front'}", text="RIDGELINE", font_size=180,
                               pixel_size=0.012, outline_size=0, modulate=C(TEXT), position=(side * 0.62, 7.05, 6.0 * side),
                               rotation=(0, rot, 0)))
        lab.font = title_font
    # Grandstand outside the main straight (+z), facing the track.
    gs = track.add(gd.Node3D(name="Grandstand", position=(sx - 30, sy, sz + 18)))
    rows = 9
    crowd, crowd_cols = [], []
    for r in range(rows):
        y, z = 0.6 + r * 0.62, 1.0 + r * 1.3
        box(gs, f"Step{r}", (110, 0.62, 1.3), (0, y - 0.31, z), "concrete")
        box(gs, f"Seats{r}", (110, 0.3, 0.45), (0, y + 0.15, z + 0.3), "seat_blue" if r % 3 else "seat_red")
        for i in range(80):
            if rng.random() < 0.72:
                x = -54 + i * 1.36 + rng.uniform(-0.2, 0.2)
                crowd.append(xf(x, y + 0.6, z - 0.05, rng.uniform(-0.3, 0.3), (1, rng.uniform(0.85, 1.15), 1)))
                crowd_cols.append(hsv(rng.random(), rng.uniform(0.3, 0.8), rng.uniform(0.35, 0.95)))
    with project.batch():
        multimesh(gs, "Crowd", gd.BoxMesh(size=(0.5, 0.75, 0.35), material=M["crowd"]), crowd, crowd_cols)
    box(gs, "Back", (110, 7.5, 0.4), (0, 3.75, 12.8), "concrete_dark")
    box(gs, "Front", (110, 1.1, 0.3), (0, 0.55, 0.2), "banner_orange")
    for i in range(6):
        box(gs, f"Column{i}", (0.35, 10.5, 0.35), (-50 + i * 20, 5.25, 12.4), "steel")
    box(gs, "Roof", (114, 0.3, 14.5), (0, 10.6, 6.8), "roof", rot=(0.08, 0, 0))
    lab = gs.add(gd.Label3D(name="Banner", text="RIDGELINE  CIRCUIT", font_size=160, pixel_size=0.016,
                            position=(0, 0.6, 0.0), rotation=(0, math.pi, 0), modulate=C("#111827"), outline_size=0))
    lab.font = title_font
    # Pit building on the infield side.
    pit = track.add(gd.Node3D(name="PitBuilding", position=(sx - 20, sy, sz - 24)))
    box(pit, "Block", (120, 7.0, 12), (0, 3.5, -6), "pit_wall")
    box(pit, "Glass", (118, 2.2, 0.2), (0, 5.2, 0.05), "window")
    box(pit, "Canopy", (122, 0.35, 4.0), (0, 7.2, 1.0), "roof")
    for i in range(12):
        box(pit, f"Door{i}", (7.6, 3.6, 0.2), (-55 + i * 10, 1.8, 0.05), "pit_door")
    box(pit, "PitWall", (120, 1.1, 0.4), (0, 0.55, 8.5), "concrete")
    lab = pit.add(gd.Label3D(name="Sign", text="PADDOCK", font_size=140, pixel_size=0.012, position=(0, 8.4, 0.2),
                             modulate=C(ACCENT), outline_size=0))
    lab.font = title_font
    # Flood light towers.
    for i, (dx, dz) in enumerate(((-60, 30), (40, 30), (-60, -40), (40, -40))):
        t = track.add(gd.Node3D(name=f"LightTower{i}", position=(sx + dx, sy, sz + dz)))
        cyl(t, "Mast", 0.3, 18, (0, 9, 0), "steel", seg=8)
        box(t, "Head", (3.0, 1.6, 0.4), (0, 18.2, 0), "steel_light")


def _tyre_walls(project, deco, pts, fr, k) -> None:
    """Stacks of tyres on the outside of the tight corners."""
    n = len(pts)
    xs = []
    for i in range(0, n, 3):
        if abs(k[i]) < 1 / 90:
            continue
        p = pts[i]
        _, (rx, rz) = fr[i]
        side = -1 if k[i] > 0 else 1      # outside of the corner
        off = side * (tg.SHOULDER - 0.45)
        for lvl in range(3):
            xs.append(xf(p[0] + rx * off, p[1] + 0.2 + lvl * 0.3, p[2] + rz * off, 0))
    with project.batch():
        multimesh(deco, "TyreStacks", gd.CylinderMesh(top_radius=0.36, bottom_radius=0.36, height=0.28,
                                                      radial_segments=12, rings=1, material=M["tyre_stack"]), xs)


def _corner_boards(project, deco, pts, fr, k) -> None:
    """Braking boards (300, 200, 100) before the big corners."""
    n = len(pts)
    font = project.load("res://ui/font_title.tres")
    boards = deco.add(gd.Node3D(name="Boards"))
    entries = []
    i = 0
    while i < n:
        if abs(k[i]) > 1 / 70 and abs(k[i - 1]) <= 1 / 70:
            entries.append(i)
            i += 60
        i += 1
    for e, i in enumerate(entries):
        side = 1 if k[i] < 0 else -1
        for dist in (100, 200, 300):
            j = (i - dist // int(tg.STEP)) % n
            p = pts[j]
            (tx, tz), (rx, rz) = fr[j]
            off = side * (tg.SHOULDER + 1.4)
            yaw = math.atan2(-tx, -tz)
            b = boards.add(gd.Node3D(name=f"Board{e}_{dist}", position=(p[0] + rx * off, p[1], p[2] + rz * off),
                                     rotation=(0, yaw, 0)))
            box(b, "Post", (0.12, 1.6, 0.12), (0, 0.8, 0), "steel")
            box(b, "Face", (1.3, 0.9, 0.08), (0, 1.9, 0), "board_white")
            lab = b.add(gd.Label3D(name="Text", text=str(dist), font_size=96, pixel_size=0.0075, position=(0, 1.9, 0.05),
                                   modulate=C("#111827"), outline_size=0))
            lab.font = font


# --- UI scenes --------------------------------------------------------------------------------

def ui(parent, node, unique=False, **props):
    n = parent.add(node)
    if unique:
        n.unique_name_in_owner = True
    for k, v in props.items():
        setattr(n, k, v)
    return n


def label(parent, text, size=20, color=None, unique_name=None, align=0, outline=0, font=None, **props):
    n = ui(parent, gd.Label(name=unique_name or props.pop("name", "Label"), text=text, horizontal_alignment=align),
           unique=unique_name is not None, **props)
    n.add_theme_font_size_override("font_size", size)
    if color is not None:
        n.add_theme_color_override("font_color", color)
    if outline:
        n.add_theme_constant_override("outline_size", outline)
        n.add_theme_color_override("font_outline_color", rgba(0, 0, 0, 0.7))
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


SH: dict = {}


def _vignette(parent, name, intensity, inner=0.4):
    mat = gd.ShaderMaterial(shader=SH["vignette"])
    mat.set_shader_parameter("intensity", intensity)
    mat.set_shader_parameter("inner", inner)
    return full(ui(parent, gd.ColorRect(name=name, material=mat, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))


def _blur(parent):
    return full(ui(parent, gd.ColorRect(name="Backdrop", material=gd.ShaderMaterial(shader=SH["blur"]))))


def _ui_scenes(project, fonts) -> None:
    SH["vignette"] = project.load("res://shaders/vignette.gdshader")
    SH["blur"] = project.load("res://shaders/blur.gdshader")
    _settings_panel(project, fonts)
    _hud(project, fonts)
    _pause(project, fonts)
    _results(project, fonts)


def _settings_panel(project, fonts) -> None:
    root = gd.PanelContainer(name="SettingsPanel")
    root.script = project.scripts.create("res://scripts/settings_panel.gd", read("settings_panel.gd"))
    root.custom_minimum_size = (560, 0)
    v = vbox(root, "VBox", 14)
    label(v, "SETTINGS", 36, font=fonts["title"])
    ui(v, gd.HSeparator(name="Sep"))
    grid = ui(v, gd.GridContainer(name="Grid", columns=2))
    grid.add_theme_constant_override("h_separation", 30)
    grid.add_theme_constant_override("v_separation", 16)
    for text, control in (("Graphics quality", gd.OptionButton(name="Quality", custom_minimum_size=(220, 0))),
                          ("Fullscreen", gd.CheckButton(name="Fullscreen")),
                          ("Show FPS", gd.CheckButton(name="ShowFps"))):
        label(grid, text, 18, C(TEXT, 0.75), custom_minimum_size=(240, 0), name=f"L{control.name}")
        c = ui(grid, control, unique=True)
        c.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
    label(v, "High adds volumetric haze, screen-space reflections and indirect light. Low renders at a lower "
             "resolution for older GPUs.", 14, C(TEXT, 0.5), autowrap_mode=3, custom_minimum_size=(480, 0),
          name="Note")
    b = button(v, "BACK", "Back", 170, 48)
    b.size_flags_horizontal = gd.Control.SIZE_SHRINK_END
    project.new_scene("res://scenes/ui/settings_panel.tscn", root=root).save()


def _hud(project, fonts) -> None:
    hud = gd.CanvasLayer(name="HUD", layer=1)
    hud.script = project.scripts.create("res://scripts/hud.gd", read("hud.gd"))
    speedo_gd = project.scripts.create("res://scripts/speedometer.gd", read("speedometer.gd"))
    minimap_gd = project.scripts.create("res://scripts/minimap.gd", read("minimap.gd"))
    root = full(hud.add(gd.Control(name="Root", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))
    _vignette(root, "Vignette", 0.45, 0.45)

    # Top left: position and lap.
    tl = ui(root, gd.HBoxContainer(name="TopLeft"))
    tl.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_LEFT)
    tl.offset_left, tl.offset_top = 34, 24
    tl.add_theme_constant_override("separation", 18)
    pos_panel = ui(tl, gd.PanelContainer(name="PosPanel", theme_type_variation="HudPanel"))
    ph = hbox(pos_panel, "Row", 4)
    pv = vbox(ph, "Caption", 0)
    label(pv, "POS", 14, C(TEXT, 0.55), name="Cap")
    pr = hbox(pv, "Value", 2)
    label(pr, "1", 54, C(TEXT), "Position", font=fonts["title"])
    p_of = label(pr, "/6", 24, C(TEXT, 0.55), "PositionOf", font=fonts["italic"])
    p_of.size_flags_vertical = gd.Control.SIZE_SHRINK_END
    lap_panel = ui(tl, gd.PanelContainer(name="LapPanel", theme_type_variation="HudPanel"))
    lv = vbox(lap_panel, "Caption", 0)
    label(lv, "LAP", 14, C(TEXT, 0.55), name="Cap")
    label(lv, "1/3", 40, C(TEXT), "Lap", font=fonts["title"])
    lap_panel.size_flags_vertical = gd.Control.SIZE_SHRINK_BEGIN

    # Standings under it.
    st = vbox(root, "Standings", 3, unique=True)
    st.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_LEFT)
    st.offset_left, st.offset_top = 36, 140
    for i in range(6):
        row = hbox(st, f"Row{i}", 8)
        label(row, str(i + 1), 16, C(TEXT, 0.6), custom_minimum_size=(22, 0), align=2, outline=4, name="Pos")
        sw = ui(row, gd.ColorRect(name="Swatch", color=C(ACCENT), custom_minimum_size=(5, 18)))
        sw.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
        label(row, "DRIVER", 16, C(TEXT, 0.85), outline=4, font=fonts["italic"], name="Name")

    # Top right: timing.
    tr = ui(root, gd.PanelContainer(name="Timing", theme_type_variation="HudPanel"))
    tr.set_anchors_and_offsets_preset(gd.Control.PRESET_TOP_RIGHT)
    tr.offset_right, tr.offset_top = -34, 24
    tr.grow_horizontal = gd.Control.GROW_DIRECTION_BEGIN
    tg_grid = ui(tr, gd.GridContainer(name="Grid", columns=2))
    tg_grid.add_theme_constant_override("h_separation", 22)
    tg_grid.add_theme_constant_override("v_separation", 0)
    for cap, name, size in (("TIME", "Time", 30), ("LAP", "Current", 20), ("LAST", "Last", 18), ("BEST", "Best", 18)):
        c = label(tg_grid, cap, 14, C(TEXT, 0.55), name=f"Cap{name}")
        c.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
        label(tg_grid, "0:00.000", size, C(TEXT) if name != "Best" else C("#c084fc"), name, align=2,
              font=fonts["italic"], custom_minimum_size=(150, 0))

    fps = label(root, "", 14, C(TEXT, 0.6), "FPS", outline=4)
    fps.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_TOP)
    fps.offset_top = 6

    # Bottom right: speedometer. Bottom left: minimap.
    sp = ui(root, gd.Control(name="Speedo", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE), unique=True)
    sp.script = speedo_gd
    sp.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_RIGHT)
    sp.offset_left, sp.offset_top, sp.offset_right, sp.offset_bottom = -270, -270, -30, -30
    sp.grow_horizontal = gd.Control.GROW_DIRECTION_BEGIN
    sp.grow_vertical = gd.Control.GROW_DIRECTION_BEGIN
    mm_panel = ui(root, gd.Panel(name="MapPanel", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
    mm_panel.add_theme_stylebox_override("panel", sbf(rgba(0.02, 0.03, 0.05, 0.5), 8, (0, 0, 0, 0),
                                                      rgba(1, 1, 1, 0.08), (1, 1, 1, 1)))
    mm_panel.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_LEFT)
    mm_panel.offset_left, mm_panel.offset_top, mm_panel.offset_right, mm_panel.offset_bottom = 30, -230, 330, -30
    mm_panel.grow_vertical = gd.Control.GROW_DIRECTION_BEGIN
    mm = ui(mm_panel, gd.Control(name="Minimap", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE), unique=True)
    mm.script = minimap_gd
    full(mm)

    # Centre: start lights, messages, lap note, wrong way.
    lights = hbox(root, "Lights", 14, unique=True, align=1)
    lights.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_TOP)
    lights.offset_left, lights.offset_right, lights.offset_top, lights.offset_bottom = -200, 200, 110, 170
    for i in range(5):
        lamp = ui(lights, gd.Panel(name=f"Lamp{i}", custom_minimum_size=(56, 56)))
        lamp.add_theme_stylebox_override("panel", sbf(rgba(1, 1, 1, 1), 28, (0, 0, 0, 0), rgba(0, 0, 0, 0.8),
                                                      (4, 4, 4, 4), shadow=10))
    msg = label(root, "", 96, C(TEXT), "Message", align=1, outline=12, font=fonts["title"])
    msg.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER)
    msg.offset_left, msg.offset_right, msg.offset_top, msg.offset_bottom = -500, 500, -150, -30
    msg.pivot_offset = (500, 60)
    hint = label(root, "", 22, C(TEXT, 0.85), "Hint", align=1, outline=6, font=fonts["italic"])
    hint.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_TOP)
    hint.offset_left, hint.offset_right, hint.offset_top, hint.offset_bottom = -400, 400, 70, 100
    note = label(root, "", 26, C("#facc15"), "LapNote", align=1, outline=8, font=fonts["italic"])
    note.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER)
    note.offset_left, note.offset_right, note.offset_top, note.offset_bottom = -400, 400, 40, 80
    ww = label(root, "WRONG WAY", 56, C("#ef4444"), "WrongWay", align=1, outline=10, font=fonts["title"])
    ww.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER)
    ww.offset_left, ww.offset_right, ww.offset_top, ww.offset_bottom = -400, 400, -230, -160
    keys = label(root, "C  camera     R  reset car     SPACE  handbrake     ESC  pause", 13, C(TEXT, 0.4), align=1,
                 outline=3, name="Keys")
    keys.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_BOTTOM)
    keys.offset_left, keys.offset_right, keys.offset_top, keys.offset_bottom = -400, 400, -34, -12
    project.new_scene("res://scenes/ui/hud.tscn", root=hud).save()


def _pause(project, fonts) -> None:
    layer = gd.CanvasLayer(name="PauseMenu", layer=10)
    layer.script = project.scripts.create("res://scripts/pause_menu.gd", read("pause_menu.gd"))
    root = full(layer.add(gd.Control(name="Root")))
    _blur(root)
    center = full(ui(root, gd.CenterContainer(name="Center")))
    v = vbox(center, "VBox", 14, align=1)
    label(v, "PAUSED", 72, C(TEXT), align=1, font=fonts["title"])
    for text, name in (("RESUME", "Resume"), ("RESTART RACE", "Restart"), ("MAIN MENU", "Quit")):
        button(v, text, name, 340, 56)
    project.new_scene("res://scenes/ui/pause_menu.tscn", root=layer).save()


def _results(project, fonts) -> None:
    layer = gd.CanvasLayer(name="Results", layer=9)
    layer.script = project.scripts.create("res://scripts/results.gd", read("results.gd"))
    root = full(layer.add(gd.Control(name="Root")))
    _blur(root)
    center = full(ui(root, gd.CenterContainer(name="Center")))
    panel = ui(center, gd.PanelContainer(name="Panel"), unique=True)
    panel.custom_minimum_size = (720, 0)
    v = vbox(panel, "VBox", 10)
    label(v, "RACE COMPLETE", 16, C(ACCENT), align=1, font=fonts["italic"], name="Kicker")
    label(v, "VICTORY", 76, C(TEXT), "Title", align=1, font=fonts["title"])
    label(v, "", 18, C(TEXT, 0.65), "Subtitle", align=1)
    ui(v, gd.HSeparator(name="Sep"))
    head = ui(v, gd.GridContainer(name="Head", columns=4))
    head.add_theme_constant_override("h_separation", 26)
    for text, w, align in (("POS", 0, 0), ("DRIVER", 260, 0), ("TIME", 130, 2), ("BEST LAP", 130, 2)):
        label(head, text, 13, C(TEXT, 0.45), align=align, custom_minimum_size=(w, 0), name=text.replace(" ", ""))
    table = ui(v, gd.GridContainer(name="Table", columns=4), unique=True)
    table.add_theme_constant_override("h_separation", 26)
    table.add_theme_constant_override("v_separation", 6)
    ui(v, gd.HSeparator(name="Sep2"))
    row = hbox(v, "Buttons", 14, align=1)
    button(row, "RACE AGAIN", "Again", 250, 54, align=1)
    button(row, "MAIN MENU", "Menu", 250, 54, align=1)
    project.new_scene("res://scenes/ui/results.tscn", root=layer).save()


# --- race and menu ------------------------------------------------------------------------------

def _race(project) -> None:
    race = gd.Node3D(name="Race")
    project.scripts.create("res://scripts/chase_camera.gd", read("chase_camera.gd"))
    race.script = project.scripts.create("res://scripts/race.gd", read("race.gd"))
    race.add(project.load("res://scenes/track.tscn", gd.PackedScene).instantiate(), name="Track")
    race.add(gd.Node3D(name="Cars"))
    cam = race.add(gd.Camera3D(name="ChaseCamera", fov=68.0, near=0.1, far=4000.0, current=True))
    cam.script = project.load("res://scripts/chase_camera.gd")
    for name, scene in (("HUD", "hud"), ("PauseMenu", "pause_menu"), ("Results", "results")):
        race.add(project.load(f"res://scenes/ui/{scene}.tscn", gd.PackedScene).instantiate(), name=name)
    project.new_scene("res://scenes/race.tscn", root=race).save()


def _menu(project, fonts, pts) -> None:
    menu = gd.Node3D(name="MainMenu")
    menu.script = project.scripts.create("res://scripts/main_menu.gd", read("main_menu.gd"))
    menu.add(project.load("res://scenes/track.tscn", gd.PackedScene).instantiate(), name="Track")
    # The showcase car sits on the grid, angled to catch the low sun.
    i = len(pts) - 12
    p = pts[i]
    fr = tg.frames(pts)
    (tx, tz), _ = fr[i]
    yaw = math.atan2(tx, tz)
    car = menu.add(project.load("res://scenes/car.tscn", gd.PackedScene).instantiate(), name="Showcase",
                   position=(p[0], p[1] + 0.02, p[2]), rotation=(0, yaw, 0))
    car.vars.driver = "none"
    cam = menu.add(gd.Camera3D(name="Camera", fov=42.0, current=True, far=4000.0))
    cam.script = project.scripts.create("res://scripts/menu_camera.gd", read("menu_camera.gd"))
    cam.vars.center = gd.Vector3(p[0], p[1], p[2])
    cam.h_offset = -1.9

    layer = menu.add(gd.CanvasLayer(name="UI"))
    root = full(layer.add(gd.Control(name="Root")))
    grad = gd.Gradient(offsets=gd.PackedFloat32Array([0.0, 0.35, 0.7]),
                       colors=gd.PackedColorArray([rgba(0.01, 0.02, 0.04, 0.92), rgba(0.01, 0.02, 0.04, 0.6),
                                                   rgba(0.01, 0.02, 0.04, 0.0)]))
    full(ui(root, gd.TextureRect(name="Shade", texture=gd.GradientTexture2D(gradient=grad, width=256, height=4),
                                 expand_mode=1, stretch_mode=0, mouse_filter=gd.Control.MOUSE_FILTER_IGNORE)))
    _vignette(root, "Vignette", 0.5, 0.4)

    col = ui(root, gd.VBoxContainer(name="MenuColumn"), unique=True)
    col.set_anchors_and_offsets_preset(gd.Control.PRESET_CENTER_LEFT)
    col.offset_left, col.offset_top, col.offset_bottom = 90, -300, 300
    col.add_theme_constant_override("separation", 0)
    label(col, "ARCADE  CIRCUIT  RACING", 16, C(ACCENT), font=fonts["italic"], name="Kicker")
    title = label(col, "RIDGELINE", 104, C(TEXT), font=fonts["title"], name="Title")
    title.add_theme_constant_override("outline_size", 0)
    stripe = ui(col, gd.ColorRect(name="Stripe", color=C(ACCENT), custom_minimum_size=(300, 5)))
    stripe.size_flags_horizontal = gd.Control.SIZE_SHRINK_BEGIN
    ui(col, gd.Control(name="Gap", custom_minimum_size=(0, 14)))
    label(col, "1.8 km of mountain asphalt at golden hour. Five rivals. One line.", 18, C(TEXT, 0.65), name="Tagline")
    ui(col, gd.Control(name="Spacer", custom_minimum_size=(0, 34)))
    buttons = vbox(col, "Buttons", 10)
    for text, name in (("RACE", "Race"), ("GARAGE", "Garage"), ("SETTINGS", "SettingsButton"),
                       ("CONTROLS", "Controls"), ("QUIT", "Quit")):
        button(buttons, text, name, 360, 56)
    ui(col, gd.Control(name="Spacer2", custom_minimum_size=(0, 22)))
    label(col, "", 15, C(TEXT, 0.55), "Records")
    ver = label(root, "v1.0  ·  Godot 4.6  ·  built with GDWeaver", 13, C(TEXT, 0.35), align=2, name="Version")
    ver.set_anchors_and_offsets_preset(gd.Control.PRESET_BOTTOM_RIGHT)
    ver.offset_left, ver.offset_top, ver.offset_right, ver.offset_bottom = -420, -50, -30, -26

    host = ui(root, gd.CenterContainer(name="PanelHost", mouse_filter=gd.Control.MOUSE_FILTER_IGNORE))
    host.set_anchors_and_offsets_preset(gd.Control.PRESET_RIGHT_WIDE)
    host.anchor_left = 0.5
    host.offset_left, host.offset_right = 0, -40

    # Race setup.
    rp = ui(host, gd.PanelContainer(name="RacePanel"), unique=True)
    rp.custom_minimum_size = (520, 0)
    rv = vbox(rp, "VBox", 14)
    label(rv, "RACE SETUP", 36, font=fonts["title"], name="Heading")
    ui(rv, gd.HSeparator(name="Sep"))
    grid = ui(rv, gd.GridContainer(name="Grid", columns=2))
    grid.add_theme_constant_override("h_separation", 30)
    grid.add_theme_constant_override("v_separation", 14)
    label(grid, "Circuit", 18, C(TEXT, 0.7), custom_minimum_size=(200, 0), name="LCircuit")
    label(grid, "Ridgeline  ·  1.8 km", 18, C(TEXT), name="Circuit")
    label(grid, "Laps", 18, C(TEXT, 0.7), name="LLaps")
    ui(grid, gd.OptionButton(name="Laps", custom_minimum_size=(220, 0)), unique=True)
    label(grid, "Rivals", 18, C(TEXT, 0.7), name="LDifficulty")
    ui(grid, gd.OptionButton(name="Difficulty", custom_minimum_size=(220, 0)), unique=True)
    label(rv, "You start fifth of six. Rivals brake for corners and fight for the inside line.", 15,
          C(TEXT, 0.5), autowrap_mode=3, custom_minimum_size=(440, 0), name="Note")
    rb = hbox(rv, "Buttons", 12, align=2)
    button(rb, "BACK", "RaceBack", 150, 50)
    button(rb, "START RACE", "Start", 240, 50)

    # Garage.
    gp = ui(host, gd.PanelContainer(name="GaragePanel"), unique=True)
    gp.custom_minimum_size = (520, 0)
    gv = vbox(gp, "VBox", 14)
    label(gv, "GARAGE", 36, font=fonts["title"], name="Heading")
    ui(gv, gd.HSeparator(name="Sep"))
    label(gv, "PAINT", 14, C(TEXT, 0.5), name="Cap")
    label(gv, "", 26, C(TEXT), "PaintName", font=fonts["italic"])
    sw = ui(gv, gd.GridContainer(name="Swatches", columns=4), unique=True)
    sw.add_theme_constant_override("h_separation", 12)
    sw.add_theme_constant_override("v_separation", 12)
    for k in range(8):
        ui(sw, gd.Button(name=f"Swatch{k}", custom_minimum_size=(100, 56)))
    ui(gv, gd.HSeparator(name="Sep2"))
    stats = ui(gv, gd.GridContainer(name="Stats", columns=2))
    stats.add_theme_constant_override("h_separation", 20)
    stats.add_theme_constant_override("v_separation", 8)
    for name, value in (("TOP SPEED", 0.86), ("ACCELERATION", 0.72), ("GRIP", 0.8), ("BRAKING", 0.78)):
        label(stats, name, 14, C(TEXT, 0.6), custom_minimum_size=(160, 0), name=f"L{name.replace(' ', '')}")
        bar = ui(stats, gd.ProgressBar(name=name.replace(" ", ""), show_percentage=False, max_value=1.0,
                                       value=value, custom_minimum_size=(280, 10)))
        bar.size_flags_vertical = gd.Control.SIZE_SHRINK_CENTER
    gb = button(gv, "DONE", "GarageBack", 150, 50)
    gb.size_flags_horizontal = gd.Control.SIZE_SHRINK_END

    # Settings and controls.
    settings = project.load("res://scenes/ui/settings_panel.tscn", gd.PackedScene).instantiate()
    ui(host, settings, unique=True)
    settings.name = "Settings"
    cp = ui(host, gd.PanelContainer(name="ControlsPanel"), unique=True)
    cp.custom_minimum_size = (560, 0)
    cv = vbox(cp, "VBox", 12)
    label(cv, "CONTROLS", 36, font=fonts["title"], name="Heading")
    ui(cv, gd.HSeparator(name="Sep"))
    keys = ui(cv, gd.GridContainer(name="Keys", columns=2))
    keys.add_theme_constant_override("h_separation", 20)
    keys.add_theme_constant_override("v_separation", 8)
    for i, (k, what) in enumerate((("W  /  UP  /  RT", "Accelerate"), ("S  /  DOWN  /  LT", "Brake, then reverse"),
                                   ("A D  /  ARROWS  /  STICK", "Steer"), ("SPACE  /  B", "Handbrake (slide)"),
                                   ("C  /  RB", "Change camera"), ("R  /  Y", "Reset car to the track"),
                                   ("ESC  /  START", "Pause"))):
        kl = label(keys, k, 15, None, theme_type_variation="KeyLabel", align=1, name=f"Key{i}")
        kl.custom_minimum_size = (240, 0)
        label(keys, what, 18, C(TEXT, 0.85), name=f"What{i}")
    ui(cv, gd.HSeparator(name="Sep2"))
    label(cv, "Brake before the corner, not in it. The handbrake kicks the rear out for tight hairpins. "
              "Kerbs are fine to use; the grass and the gravel are slow.", 15, C(TEXT, 0.6), autowrap_mode=3,
          custom_minimum_size=(500, 0), name="Tip")
    cb = button(cv, "BACK", "ControlsBack", 150, 48)
    cb.size_flags_horizontal = gd.Control.SIZE_SHRINK_END

    full(ui(root, gd.ColorRect(name="Fade", color=rgba(0, 0, 0, 1), mouse_filter=gd.Control.MOUSE_FILTER_IGNORE),
            unique=True))
    project.new_scene("res://scenes/main_menu.tscn", root=menu).save()
    project.settings["application/run/main_scene"] = "res://scenes/main_menu.tscn"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    out = build(sys.argv[1])
    print(f"built {out}; run: godot --path {out}")
