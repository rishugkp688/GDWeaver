"""VoxelGI.bake() while authoring: the bake runs in a render session, keeps the data's settings,
saves to a binary file the scene refers to, and the baked GI lights a room the next time it is
loaded. Everything but the first test opens a window: set GDWEAVER_VISUAL_TESTS=1."""
from __future__ import annotations

import os
import warnings

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver.errors import RequiresCapability
from gdweaver.runtime import GodotWarning

pytestmark = needs_godot
visual_only = pytest.mark.skipif(not os.environ.get("GDWEAVER_VISUAL_TESTS"),
                                 reason="opens a window: set GDWEAVER_VISUAL_TESTS=1 on a machine with a display")


def _room(with_gi: bool):
    """A closed 6x3x6 m white room with one spotlight aimed at the floor and a camera looking at
    a wall the spot does not reach: everything the camera sees there is bounced light."""
    root = gd.Node3D(name="Room")
    white = gd.StandardMaterial3D(albedo_color=gd.Color(0.9, 0.9, 0.9))
    for name, size, pos in [("Floor", (6, 0.2, 6), (0, -0.1, 0)), ("Ceiling", (6, 0.2, 6), (0, 3.1, 0)),
                            ("N", (6, 3, 0.2), (0, 1.5, -3.1)), ("S", (6, 3, 0.2), (0, 1.5, 3.1)),
                            ("E", (0.2, 3, 6), (3.1, 1.5, 0)), ("W", (0.2, 3, 6), (-3.1, 1.5, 0))]:
        root.add(gd.MeshInstance3D(name=name, mesh=gd.BoxMesh(size=size, material=white), position=pos))
    spot = root.add(gd.SpotLight3D(name="Spot", position=(0, 2.9, 2), light_energy=12, spot_range=8,
                                   spot_angle=25))
    spot.rotation = (-1.5707, 0, 0)
    env = gd.Environment(background_mode=gd.Environment.BG_COLOR, background_color=gd.Color(0, 0, 0),
                         ambient_light_source=gd.Environment.AMBIENT_SOURCE_COLOR,
                         ambient_light_color=gd.Color(0, 0, 0), ambient_light_energy=0.0)
    root.add(gd.WorldEnvironment(name="Env", environment=env))
    cam = root.add(gd.Camera3D(name="Cam", position=(0, 1.5, 2.5), current=True))
    cam.rotation = (0, 0, 0)        # looks along -Z, at the north wall
    if with_gi:
        root.add(gd.VoxelGI(name="GI", size=(7, 4, 7), position=(0, 1.5, 0), subdiv=gd.VoxelGI.SUBDIV_64,
                            data=gd.VoxelGIData(energy=2.5, interior=True, propagation=0.8)))
    return root


def test_headless_bake_asks_for_a_render_session(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        root = _room(True)
        with pytest.raises(RequiresCapability, match=r"render=True"):
            root.get_node("GI").bake()


@visual_only
def test_bake_keeps_settings_saves_binary_and_lights_the_room(tmp_path):
    p = tmp_path / "p"
    with gd.open_project(p, create=True, godot=GODOT, render=True) as project:
        root = _room(True)
        gi = root.get_node("GI")
        info = gi.bake()
        assert not info["empty"] and info["cells"] > 100 and info["ms"] >= 0
        assert gi.data.energy == pytest.approx(2.5) and gi.data.interior
        assert gi.data.propagation == pytest.approx(0.8)
        project.save(gi.data, "res://gi/room.res")
        project.new_scene("res://lit.tscn", root).save()
        project.new_scene("res://dark.tscn", _room(False)).save()
    text = (p / "lit.tscn").read_text()
    assert 'path="res://gi/room.res"' in text and "octree_cells" not in text
    assert (p / "gi" / "room.res").stat().st_size > 10_000

    # A new session: the bake comes back from the file, and it lights what the spot misses.
    with gd.open_project(p, godot=GODOT, render=True) as project:
        means = {}
        with project.renderer(size=(160, 90)) as r:
            for name in ("lit", "dark"):
                r.load(f"res://{name}.tscn")
                r.use_camera("Cam")
                means[name] = float(r.capture()[10:50, 30:130].mean())
        assert means["lit"] > means["dark"] + 8, means


@visual_only
def test_bake_with_no_geometry_warns(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT, render=True) as project:
        root = gd.Node3D(name="Empty")
        gi = root.add(gd.VoxelGI(name="GI", size=(4, 4, 4)))
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            info = gi.bake()
        assert info["empty"]
        assert any(issubclass(x.category, GodotWarning) and "no geometry" in str(x.message) for x in w)
