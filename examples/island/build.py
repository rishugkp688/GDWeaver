"""ISLAND: terrain, forests and a walkable player, generated with numpy.

    python examples/island/build.py /path/to/new_folder [seed]
    gdweaver play /path/to/new_folder

What Python does here that is awkward inside Godot: fractal noise and erosion on a 257x257
grid in a few vectorised numpy lines, terrain colours from height and slope, forest placement
by rejection sampling on slope and height, and the heightmap written out as an EXR file. All
of it lands in ordinary Godot resources (ArrayMesh, HeightMapShape3D, MultiMesh, an imported
texture) saved in the scene, so the game needs neither numpy nor godot_sdk.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import numpy as np

import godot_sdk as gd
from godot_sdk import geometry as geo

SIZE = 257            # grid samples per side
CELL = 1.5            # metres between samples: a 384 m island
SEA = 0.0             # water level

PLAYER = """extends CharacterBody3D
## Third-person walker: WASD or arrows (ui_* actions), Space to jump. The camera follows.
@export var speed := 7.0
@export var jump := 6.0

func _physics_process(delta: float) -> void:
\tvar input := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
\tvar dir := Vector3(input.x, 0.0, input.y)
\tvelocity.x = dir.x * speed
\tvelocity.z = dir.z * speed
\tif is_on_floor() and Input.is_action_just_pressed("ui_accept"):
\t\tvelocity.y = jump
\tif not is_on_floor():
\t\tvelocity += get_gravity() * delta
\tmove_and_slide()
\tif global_position.y < -20.0:
\t\tglobal_position = Vector3(0, 40, 0)
"""


# --- terrain with numpy -------------------------------------------------------------------------

def value_noise(shape: tuple[int, int], cells: int, rng: np.random.Generator) -> np.ndarray:
    """Smooth value noise: random values on a coarse lattice, bicubic-smoothed up to `shape`."""
    lat = rng.random((cells + 3, cells + 3))
    ys = np.linspace(1, cells + 1, shape[0], endpoint=False)
    xs = np.linspace(1, cells + 1, shape[1], endpoint=False)
    yi, xi = ys.astype(int), xs.astype(int)
    fy, fx = ys - yi, xs - xi
    fy, fx = fy * fy * (3 - 2 * fy), fx * fx * (3 - 2 * fx)    # smoothstep
    a = lat[np.ix_(yi, xi)]
    b = lat[np.ix_(yi, xi + 1)]
    c = lat[np.ix_(yi + 1, xi)]
    d = lat[np.ix_(yi + 1, xi + 1)]
    top = a + (b - a) * fx[None, :]
    bottom = c + (d - c) * fx[None, :]
    return top + (bottom - top) * fy[:, None]


def fbm(shape: tuple[int, int], rng: np.random.Generator, octaves: int = 6) -> np.ndarray:
    out = np.zeros(shape)
    amp, cells = 1.0, 4
    for _ in range(octaves):
        out += value_noise(shape, cells, rng) * amp
        amp *= 0.5
        cells *= 2
    return out / (2 - 2 ** (1 - octaves))


def thermal_erosion(h: np.ndarray, iterations: int = 40, talus: float = 0.9, rate: float = 0.25) -> np.ndarray:
    """Material slides from each cell to lower neighbours wherever the slope exceeds `talus`
    (metres of drop per cell): sharp peaks slump into screes and the valleys fill a little."""
    h = h.copy()
    for _ in range(iterations):
        moved = np.zeros_like(h)
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nb = np.roll(np.roll(h, dy, 0), dx, 1)
            diff = h - nb
            flow = np.where(diff > talus, (diff - talus) * rate / 4, 0.0)
            moved -= flow
            moved += np.roll(np.roll(flow, -dy, 0), -dx, 1)
        h += moved
    return h


def island_heights(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = fbm((SIZE, SIZE), rng)
    y, x = np.mgrid[-1:1:SIZE * 1j, -1:1:SIZE * 1j]
    falloff = np.clip(1.2 - np.hypot(x, y) * 1.3, 0, 1) ** 1.5    # sea all around the edges
    ridges = 1 - np.abs(fbm((SIZE, SIZE), rng, 5) * 2 - 1)           # sharp ridge lines
    h = (n * 0.6 + ridges * 0.7) ** 1.6 * falloff * 85 - 8
    return thermal_erosion(h)


def slope(h: np.ndarray) -> np.ndarray:
    gy, gx = np.gradient(h, CELL)
    return np.hypot(gx, gy)


def colours(h: np.ndarray) -> np.ndarray:
    """Sand by the sea, grass, rock on steep slopes and snow on the peaks, per vertex."""
    sand, grass, rock, snow = (np.array(c) for c in ((0.86, 0.80, 0.58), (0.32, 0.52, 0.22),
                                                      (0.45, 0.42, 0.40), (0.95, 0.96, 0.98)))
    s = slope(h)[..., None]
    t = h[..., None]
    col = np.where(t < SEA + 1.5, sand, grass)
    col = np.where(s > 0.8, rock, col)
    col = np.where(t > 48, snow, col)
    return col * (0.9 + 0.2 * np.random.default_rng(1).random(h.shape)[..., None])   # a little variation


def scatter_trees(h: np.ndarray, rng: np.random.Generator, count: int) -> np.ndarray:
    """Rejection sampling: keep random points on gentle, grassy ground, denser lower down."""
    pts = rng.uniform(0, SIZE - 1, (count * 8, 2))
    r, c = pts[:, 0].astype(int), pts[:, 1].astype(int)
    hh, ss = h[r, c], slope(h)[r, c]
    keep = (hh > SEA + 2) & (hh < 40) & (ss < 0.6) & (rng.random(len(pts)) < 1.2 - hh / 40)
    pts, hh = pts[keep][:count], hh[keep][:count]
    x = (pts[:, 1] - (SIZE - 1) / 2) * CELL
    z = (pts[:, 0] - (SIZE - 1) / 2) * CELL
    return np.stack([x, hh - 0.2, z], axis=1)


# --- the build --------------------------------------------------------------------------------

def build(path, godot=None, seed: int = 7):
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
    h = island_heights(seed)
    rng = np.random.default_rng(seed)
    with gd.open_project(path, create=True, name="Island", godot=godot) as project:
        root = gd.Node3D(name="Island")
        ground = gd.StandardMaterial3D(vertex_color_use_as_albedo=True, vertex_color_is_srgb=True, roughness=0.95)
        root.add(geo.terrain(h, CELL, material=ground, colors=colours(h)))

        water = gd.StandardMaterial3D(albedo_color=gd.Color(0.05, 0.22, 0.38, 0.85), roughness=0.05, metallic=0.2,
                                      transparency=gd.BaseMaterial3D.TRANSPARENCY_ALPHA)
        root.add(gd.MeshInstance3D(name="Sea", mesh=gd.PlaneMesh(size=(SIZE * CELL * 3, SIZE * CELL * 3),
                                                                 material=water), position=(0, SEA, 0)))

        # Forests: one MultiMesh for trunks and one for crowns, sharing the same transforms.
        trees = scatter_trees(h, rng, 1500)
        xf = geo.transforms(trees, yaw=rng.uniform(0, 6.283, len(trees)), scale=rng.uniform(0.7, 1.4, len(trees)))
        bark = gd.StandardMaterial3D(albedo_color=gd.Color("#5b3a1e"))
        leaves = gd.StandardMaterial3D(vertex_color_use_as_albedo=True, vertex_color_is_srgb=True)
        trunk = gd.CylinderMesh(top_radius=0.15, bottom_radius=0.25, height=2.0, radial_segments=6, material=bark)
        crown = gd.CylinderMesh(top_radius=0.0, bottom_radius=1.4, height=3.5, radial_segments=7, material=leaves)
        crown_xf = xf.copy()
        crown_xf[:, :, 3] += crown_xf[:, :, 1] * 2.6        # up the tree's own (scaled) y axis
        trunk_xf = xf.copy()
        trunk_xf[:, :, 3] += trunk_xf[:, :, 1] * 1.0
        greens = np.stack([rng.uniform(0.1, 0.2, len(trees)), rng.uniform(0.35, 0.55, len(trees)),
                           rng.uniform(0.1, 0.2, len(trees))], axis=1)
        forest = root.add(gd.Node3D(name="Forest"))
        forest.add(gd.MultiMeshInstance3D(name="Trunks", multimesh=geo.multimesh(trunk, trunk_xf)))
        forest.add(gd.MultiMeshInstance3D(name="Crowns", multimesh=geo.multimesh(crown, crown_xf, colors=greens)))

        # The heightmap as an imported EXR texture, for shaders or tools that want it.
        project.save_image(h.astype(np.float32), "res://terrain/height.exr")

        # Start on gentle ground about halfway up, looking over the island.
        mid = np.where((slope(h) < 0.3) & (h > 12) & (h < 22), h, np.nan)
        top = np.unravel_index(np.nanargmin(np.abs(mid - 17)), h.shape)
        start = ((top[1] - (SIZE - 1) / 2) * CELL, float(h[top]) + 2, (top[0] - (SIZE - 1) / 2) * CELL)
        player = root.add(gd.CharacterBody3D(name="Player", position=start))
        player.add(gd.CollisionShape3D(shape=gd.CapsuleShape3D(), position=(0, 1, 0)))
        player.add(gd.MeshInstance3D(mesh=gd.CapsuleMesh(material=gd.StandardMaterial3D(
            albedo_color=gd.Color("#d94f30"))), position=(0, 1, 0)))
        player.add(gd.Camera3D(name="Camera", transform=gd.Transform3D(origin=(0, 9, 14)).looking_at((0, 1, 0)),
                               far=2000.0))
        player.script = project.scripts.create("res://player.gd", PLAYER)

        root.add(gd.DirectionalLight3D(name="Sun", rotation_degrees=(-40, 35, 0), shadow_enabled=True,
                                       directional_shadow_max_distance=200.0))
        root.add(gd.WorldEnvironment(environment=gd.Environment(
            background_mode=gd.Environment.BG_SKY, sky=gd.Sky(sky_material=gd.ProceduralSkyMaterial()),
            fog_enabled=True, fog_density=0.002, tonemap_mode=gd.Environment.TONE_MAPPER_FILMIC)))

        project.new_scene("res://island.tscn", root).save()
        project.settings["application/run/main_scene"] = "res://island.tscn"
        project.settings["application/config/name"] = "Island"

        # Play-test: the player lands on the terrain at its start point, and can walk.
        with project.play() as game:
            game.seconds(1.0)
            p = game.find("Player")
            assert p.is_on_floor(), "the player should be standing on the terrain"
            assert abs(p.position.y - float(h[top])) < 1.5
    return path


if __name__ == "__main__":
    print(build(sys.argv[1], seed=int(sys.argv[2]) if len(sys.argv) > 2 else 7))
