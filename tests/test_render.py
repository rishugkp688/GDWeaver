"""Render sessions (0.6): colour, depth and instance-id captures checked against geometry,
live game capture, previews and golden-image regression checks, with the real renderer.

Everything but the first test opens a window, so it needs a display and a GPU: set
GDWEAVER_VISUAL_TESTS=1 (as for the other visual tests)."""
from __future__ import annotations

import math
import os

import numpy as np
import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver import visual
from gdweaver.errors import GDWeaverError, RequiresCapability

pytestmark = needs_godot
visual_only = pytest.mark.skipif(not os.environ.get("GDWEAVER_VISUAL_TESTS"),
                                 reason="opens a window: set GDWEAVER_VISUAL_TESTS=1 on a machine with a display")

MOVER = '''extends Node3D
func _ready() -> void:
	position.y += 10.0
'''


def test_headless_sessions_refuse_rendering_with_the_fix(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        assert not project.session.renders and project.session.role == "runtime"
        with pytest.raises(RequiresCapability, match=r"render=True"):
            project.renderer()


def _world(project) -> None:
    """A 1 m box standing on a 20 m floor at y=0, a sun, an ACES-tonemapped sky colour (the
    data passes must not be tonemapped) and a camera 1.5 m up at z=5 looking along -Z."""
    root = gd.Node3D(name="World")
    box = root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), position=(0, 0.5, 0)))
    box.material_override = gd.StandardMaterial3D(albedo_color=(0.9, 0.1, 0.1, 1))
    root.add(gd.MeshInstance3D(name="Floor", mesh=gd.PlaneMesh(size=(20, 20))))
    root.add(gd.DirectionalLight3D(name="Sun", rotation_degrees=(-50, 30, 0)))
    env = gd.Environment(tonemap_mode=3, background_mode=1, background_color=(0.4, 0.6, 0.9, 1), glow_enabled=True)
    root.add(gd.WorldEnvironment(name="Env", environment=env))
    root.add(gd.Camera3D(name="Cam", position=(0, 1.5, 5), current=True))
    mover = root.add(gd.Node3D(name="Mover"))
    mover.script = project.scripts.create("res://mover.gd", MOVER)
    project.new_scene("res://world.tscn", root).save()


@pytest.fixture(scope="module")
def rproject(tmp_path_factory):
    path = tmp_path_factory.mktemp("render") / "game"
    with gd.open_project(path, create=True, godot=GODOT, render=True, window_size=(320, 180)) as project:
        _world(project)
        yield project


@visual_only
def test_render_session_reports_the_capability(rproject):
    assert rproject.session.renders and rproject.session.role == "runtime"


@visual_only
def test_colour_capture_is_repeatable_and_matches_the_scene(rproject):
    with rproject.renderer((320, 180)) as r:
        r.load("res://world.tscn")
        a = r.capture()
        assert a.shape == (180, 320, 3) and a.dtype == np.uint8
        assert np.array_equal(a, r.capture())                 # same state, same pixels
        r.look_at((0, 1.5, 3), (0, 0.5, 0), fov=40)           # the red box fills the middle
        c = r.capture()[90, 160].astype(int)
        assert c[0] > 100 and c[0] > 2 * c[1] and c[0] > 2 * c[2], c
        # the scene's own camera again, by name
        sky = r.capture(camera="Cam")[10, 160].astype(int)
        assert sky[2] > sky[0], sky                           # blue background up top


@visual_only
def test_depth_matches_geometry(rproject):
    with rproject.renderer((320, 180)) as r:
        r.load("res://world.tscn")
        d = r.capture_depth(camera="Cam")
        assert d.shape == (180, 320) and d.dtype == np.float32
        # bottom row of a camera 1.5 m above the floor, vertical fov 75, looking along -Z:
        # view depth = 1.5 / (tan(37.5 deg) * |ndc y|) at the pixel centre
        for row in (179, 170, 150):
            ndc = 1 - (row + 0.5) / 90
            want = 1.5 / (math.tan(math.radians(37.5)) * -ndc)
            assert d[row, 40] == pytest.approx(want, rel=1e-4), (row, d[row, 40], want)
        assert np.isinf(d[5, 5])                              # sky
        r.look_at((5, 10, 5), (5, 0, 5), up=(0, 0, -1), fov=30)   # straight down at bare floor (x 0.2..9.8)
        d = r.capture_depth()
        assert np.allclose(d, 10.0, rtol=1e-5), (d.min(), d.max())
        r.look_at((0, 10, 0), (0, 0, 0), up=(0, 0, -1), fov=30, orthographic_size=4)
        d = r.capture_depth()
        assert d[90, 160] == pytest.approx(9.0, rel=1e-5)    # the box top, 1 m up
        assert d[2, 2] == pytest.approx(10.0, rel=1e-5)      # floor at the corner


@visual_only
def test_data_passes_leave_the_camera_and_materials_as_they_were(rproject):
    with rproject.renderer((160, 90)) as r:
        world = r.load("res://world.tscn")
        cam = world.find("Cam", gd.Camera3D)
        box = world.find("Box", gd.MeshInstance3D)
        mat = box.material_override
        before = r.capture(camera=cam)
        r.capture_depth()
        r.capture_instances()
        assert cam.environment is None and cam.attributes is None
        assert box.material_override is mat
        assert np.array_equal(before, r.capture())


@visual_only
def test_instance_ids_name_the_objects_under_each_pixel(rproject):
    with rproject.renderer((320, 180)) as r:
        r.load("res://world.tscn")
        r.look_at((0, 6, 6), (0, 0.5, 0), fov=40)
        ids, legend = r.capture_instances()
        assert ids.dtype == np.int32 and ids.shape == (180, 320)
        names = {v: k for k, v in legend.items()}
        assert set(names) >= {"World/Box", "World/Floor"}
        assert ids[90, 160] == names["World/Box"]            # the target is the box
        assert ids[175, 5] == names["World/Floor"]
        assert set(np.unique(ids)) <= set(legend) | {0}
        # the box's pixels in the id pass are where its red is in the colour pass
        rgb = r.capture().astype(int)
        red = (rgb[..., 0] > 2 * rgb[..., 1] + 30) & (rgb[..., 0] > 2 * rgb[..., 2] + 30)
        box = ids == names["World/Box"]
        assert (red & box).sum() / box.sum() > 0.9
        # a projected point lands on its object: the box's top centre through the intrinsics
        k = r.intrinsics()
        xf = r._use.global_transform
        p = xf.affine_inverse() * gd.Vector3(0, 1.0, 0)
        u = k["cx"] + k["fx"] * (p.x / -p.z)
        v = k["cy"] - k["fy"] * (p.y / -p.z)
        assert ids[int(v), int(u)] == names["World/Box"]
        sky, _ = r.capture_instances(camera="Cam")            # level camera: sky at the top
        assert sky[2, 2] == 0


@visual_only
def test_scripts_run_only_when_asked(rproject):
    with rproject.renderer((64, 64)) as r:
        quiet = r.load("res://world.tscn")
        assert quiet.find("Mover").position.y == 0          # copy without scripts: _ready never ran
        live = r.load("res://world.tscn", scripts=True)
        assert live.find("Mover").position.y == 10


@visual_only
def test_showing_an_authored_tree_leaves_it_untouched(rproject):
    root = gd.Node3D(name="Draft")
    root.add(gd.MeshInstance3D(name="M", mesh=gd.SphereMesh()))
    with rproject.renderer((96, 96)) as r:
        copy = r.show(root)
        assert copy is not root
        r.frame()
        ids, legend = r.capture_instances()
        assert list(legend.values()) == ["Draft/M"] and (ids == 1).sum() > 100
    assert root.get_parent() is None and not root.is_inside_tree()
    root.free()


@visual_only
def test_frame_straight_down_sees_the_content(rproject):
    # pitch -90 looks along -Y: the default up vector (+Y) is parallel to the view, so frame()
    # must pick another one (a degenerate camera would see nothing)
    root = gd.Node3D(name="Top")
    root.add(gd.MeshInstance3D(name="M", mesh=gd.BoxMesh()))
    with rproject.renderer((96, 96)) as r:
        r.show(root)
        cam = r.frame(pitch=-90.0)
        assert cam.global_transform.basis.z.is_equal_approx(gd.Vector3(0, 1, 0))
        ids, legend = r.capture_instances()
        assert list(legend.values()) == ["Top/M"] and (ids == 1).sum() > 100
    root.free()


@visual_only
def test_preview_frames_meshes_scenes_and_materials(rproject):
    project = rproject
    project.save(gd.TorusMesh(), "res://torus.tres")
    project.save(gd.StandardMaterial3D(albedo_color=(0.1, 0.8, 0.1, 1)), "res://green.tres")
    with project.renderer((128, 128)) as r:
        torus = r.preview("res://torus.tres")
        ids, _ = r.capture_instances()
        cov = (ids > 0).mean()
        assert 0.1 < cov < 0.9, cov                           # framed: neither tiny nor clipped
        assert not (ids[0] > 0).any() and not (ids[-1] > 0).any()
        green = r.preview("res://green.tres").astype(int)
        c = green[64, 64]
        assert c[1] > c[0] + 40 and c[1] > c[2] + 40, c
        assert torus.shape == (128, 128, 3)
        r.preview("res://world.tscn")
        with pytest.raises(TypeError, match="preview"):
            r.preview("res://mover.gd")


@visual_only
def test_golden_regression_catches_a_moved_object(rproject, tmp_path):
    golden = tmp_path / "goldens" / "world.png"
    with rproject.renderer((160, 90)) as r:
        world = r.load("res://world.tscn")
        r.look_at((2, 3, 4), (0, 0.5, 0), fov=50)
        visual.assert_matches(r.capture(), golden)            # first run writes it
        visual.assert_matches(r.capture(), golden)            # same picture passes
        world.find("Box").position = gd.Vector3(1.5, 0.5, 0)
        with pytest.raises(visual.ImageMismatch):
            visual.assert_matches(r.capture(), golden)
        assert (golden.parent / "world.png.diff.png").exists()
        world.find("Box").position = gd.Vector3(0, 0.5, 0)
        visual.assert_matches(r.capture(), golden)
        # depth goldens are float arrays
        visual.assert_matches(r.capture_depth(), tmp_path / "goldens" / "world_depth.npy")
        visual.assert_matches(r.capture_depth(), tmp_path / "goldens" / "world_depth.npy")


@visual_only
def test_godot_and_gdweaver_read_each_others_pngs(rproject, tmp_path):
    rng = np.random.default_rng(3)
    a = (rng.random((37, 53, 4)) * 256).astype(np.uint8)
    a[:10] = 128
    img = gd.Image.create_from_data(53, 37, False, 5, a.tobytes())
    img.save_png(str(tmp_path / "godot.png"))
    assert np.array_equal(visual.read_png(tmp_path / "godot.png"), a)
    visual.write_png(tmp_path / "ours.png", a)
    from gdweaver.render import image_to_numpy
    assert np.array_equal(image_to_numpy(gd.Image.load_from_file(str(tmp_path / "ours.png"))), a)


@visual_only
def test_live_capture_of_a_running_game(rproject):
    project = rproject
    rect = gd.ColorRect(name="Back", color=(0, 0, 1, 1))
    rect.set_anchors_preset(gd.Control.PRESET_FULL_RECT)
    project.new_scene("res://ui.tscn", rect).save()
    with project.play("res://ui.tscn") as game:
        a = game.capture()
        assert a.shape == (180, 320, 3)
        assert a[90, 160].tolist() == [0, 0, 255]
        game.scene.color = gd.Color(1, 1, 0)
        assert game.capture()[90, 160].tolist() == [255, 255, 0]


@visual_only
def test_render_session_still_authors_and_the_game_runs_stock(rproject):
    project = rproject
    assert not project.unsaved()
    r = project.run("res://world.tscn", frames=5)
    assert r.ok, r.errors
    with pytest.raises(GDWeaverError, match="closed"):
        rr = project.renderer((32, 32))
        rr.close()
        rr.capture()


@visual_only
def test_capture_all_freezes_moving_content(rproject):
    """A body moving at 30 m/s: with freeze (the default) the colour, depth and id passes show
    it in the same place; without, the passes disagree (which shows the test can tell)."""
    import numpy as np
    with rproject.renderer((128, 128)) as r:
        r.clear()
        body = gd.RigidBody3D(name="Faller", gravity_scale=0.0)
        mesh = body.add(gd.MeshInstance3D(name="Mesh", mesh=gd.BoxMesh(size=(2, 2, 2))))
        mesh.material_override = gd.StandardMaterial3D(shading_mode=0, albedo_color=(1, 1, 1, 1))
        body.add(gd.CollisionShape3D(name="Shape", shape=gd.BoxShape3D(size=(2, 2, 2))))
        body = r.show(body)                              # the copy that is rendered
        r.look_at(eye=(0, 0, 12), target=(0, 0, 0), fov=60)

        def masks(freeze):
            body.position = gd.Vector3(0, 4, 0)
            body.linear_velocity = gd.Vector3(0, -30, 0)
            out = r.capture_all(freeze=freeze)
            rgb = out["rgb"].astype(int)
            lit = np.abs(rgb - rgb[0, 0]).sum(axis=2) > 60           # differs from the background
            return lit, np.isfinite(out["depth"]), out["ids"] > 0

        lit, deep, ids = masks(True)
        area = int(ids.sum())
        assert area > 100, area
        assert int((lit ^ ids).sum()) <= area * 0.05 and int((deep ^ ids).sum()) <= area * 0.05
        y = body.position.y
        rproject.session._one("wait_frames", 3, True)
        assert body.position.y < y                       # it moves again after the capture
        lit, deep, ids = masks(False)
        assert int((deep ^ ids).sum()) + int((lit ^ deep).sum()) > area * 0.2
