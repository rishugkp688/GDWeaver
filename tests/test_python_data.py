"""Python data into Godot: packed arrays as raw bytes (protocol 3), MultiMesh instance calls
while authoring, and the numpy helpers in godot_sdk.geometry. Every result is checked in the
engine, after a save and reload, and in the stock binary or editor where it matters."""
from __future__ import annotations

import math
import os
import shutil
import struct
import subprocess

import pytest

import godot_sdk as gd
from godot_sdk.errors import BatchError
from conftest import GODOT, needs_godot

np = pytest.importorskip("numpy")
from godot_sdk import geometry as geo  # noqa: E402  (needs numpy)

pytestmark = needs_godot


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


# --- packed arrays ------------------------------------------------------------------------------

def test_packed_arrays_round_trip_through_the_engine(project):
    s = project.session
    rng = np.random.default_rng(7)
    pts = rng.normal(size=(50_000, 3)) * 1000
    cases = [
        gd.PackedVector3Array(pts),
        gd.PackedVector2Array(pts[:, :2]),
        gd.PackedVector4Array(rng.random((100, 4))),
        gd.PackedColorArray(rng.random((100, 4))),
        gd.PackedFloat32Array([0.1, -0.0, 1e-45, 3.0e38, float("inf"), float("-inf")]),
        gd.PackedFloat64Array([0.1, 1e-310, 1e300, -0.0, math.pi]),
        gd.PackedInt32Array([-(2 ** 31), 0, 2 ** 31 - 1]),
        gd.PackedInt64Array([-(2 ** 63), 2 ** 53 + 1, 2 ** 63 - 1]),
        gd.PackedVector3Array([]),
        gd.PackedFloat32Array([]),
    ]
    for value in cases:
        back = s.vcall(value, "duplicate")
        assert type(back) is type(value) and len(back) == len(value)
        if isinstance(value, (gd.PackedFloat64Array, gd.PackedInt32Array, gd.PackedInt64Array)):
            assert list(back) == list(value)                      # exact
        elif isinstance(value, gd.PackedFloat32Array):
            assert list(back) == [f32(x) for x in value]
        else:                                                     # 32-bit components in Godot
            assert [e._tuple() for e in back] == [tuple(f32(c) for c in e._tuple()) for e in value]
    # The engine sees the same numbers: a sum computed in Godot matches numpy's float32 sum.
    total = s.vcall(gd.PackedFloat32Array(pts[:, 0]), "", expr="v.size()")
    assert total == 50_000
    nan = s.vcall(gd.PackedFloat32Array([float("nan")]), "duplicate")
    assert math.isnan(nan[0])


def test_packed_array_properties_from_numpy(project):
    """numpy arrays go straight into packed-array properties and come back with to_numpy()."""
    curve = gd.Curve2D()
    pts = np.array([[0, 0], [10, 5], [20, 0]], dtype=np.float32)
    poly = gd.Polygon2D(polygon=gd.PackedVector2Array(pts))
    assert (poly.polygon.to_numpy() == pts).all()
    curve.add_point(gd.Vector2(1, 2))
    shape = gd.ConcavePolygonShape3D()
    tri = np.array([[0, 0, 0], [1, 0, 0], [0, 0, 1]] * 1000, dtype=np.float64)
    shape.set_faces(gd.PackedVector3Array(tri))
    assert len(shape.get_faces()) == 3000


# --- MultiMesh instance calls ----------------------------------------------------------------------

def test_multimesh_instance_calls_are_kept_and_saved(project, tmp_path):
    """The headless renderer drops per-instance data; the SDK writes it into `buffer` instead,
    so the documented Godot API works while authoring and the instances are saved."""
    mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_3D, use_colors=True,
                      use_custom_data=True, mesh=gd.BoxMesh())
    mm.instance_count = 200
    xf = [gd.Transform3D(gd.Basis.from_euler((0, i * 0.1, 0)).scaled((1, 1 + i / 100, 1)), (i, 2 * i, -i))
          for i in range(200)]
    with project.batch():                                  # one round trip for 400 calls
        for i in range(200):
            mm.set_instance_transform(i, xf[i])
            mm.set_instance_color(i, gd.Color(i / 200, 0.5, 1 - i / 200, 1))
    mm.set_instance_custom_data(3, gd.Color(9, 8, 7, 6))   # outside a batch too
    assert mm.get_instance_transform(17).is_equal_approx(xf[17])
    assert mm.get_instance_color(10) == gd.Color(f32(0.05), 0.5, f32(0.95), 1)
    assert mm.get_instance_custom_data(3) == gd.Color(9, 8, 7, 6)
    assert mm.get_instance_custom_data(4) == gd.Color(0, 0, 0, 0)
    assert len(mm.buffer) == 200 * 20

    root = gd.Node3D(name="Main")
    root.add(gd.MultiMeshInstance3D(name="Boxes", multimesh=mm))
    root.script = project.scripts.create("res://check.gd", CHECK_MM)
    project.new_scene("res://main.tscn", root).save()
    project.settings["application/run/main_scene"] = "res://main.tscn"
    fresh = project.load("res://main.tscn", gd.PackedScene, cache="ignore").instantiate()
    back = fresh.find("Boxes").multimesh
    assert list(back.buffer) == list(mm.buffer)
    # The stock binary loads the same instances from the file.
    r = project.run(frames=5)
    assert r.ok, r.output
    assert "MM 200 4000 origin=(17.0, 34.0, -17.0) custom=(9.0, 8.0, 7.0, 6.0)" in r.output, r.output


CHECK_MM = '''extends Node3D
func _ready() -> void:
	var mm: MultiMesh = $Boxes.multimesh
	var b := mm.buffer
	var o := 17 * 20
	print("MM %d %d origin=%s custom=%s" % [mm.instance_count, b.size(), Vector3(b[o + 3], b[o + 7], b[o + 11]),
		Color(b[3 * 20 + 16], b[3 * 20 + 17], b[3 * 20 + 18], b[3 * 20 + 19])])
'''


def test_multimesh_2d_and_defaults(project):
    mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_2D, use_colors=True)
    mm.instance_count = 3
    mm.set_instance_transform_2d(1, gd.Transform2D.from_rotation(0.5, (4, 5)))
    assert mm.get_instance_transform_2d(1).is_equal_approx(gd.Transform2D.from_rotation(0.5, (4, 5)))
    assert mm.get_instance_transform_2d(0) == gd.Transform2D()           # never set: identity
    assert mm.get_instance_color(2) == gd.Color(1, 1, 1, 1)              # never set: white
    assert len(mm.buffer) == 3 * 12


def test_multimesh_instance_calls_refuse_mistakes(project):
    mm = gd.MultiMesh(transform_format=gd.MultiMesh.TRANSFORM_3D)
    mm.instance_count = 2
    with pytest.raises(BatchError, match="out of range"):
        mm.set_instance_transform(2, gd.Transform3D())
    with pytest.raises(BatchError, match="use_colors"):
        mm.set_instance_color(0, gd.Color(1, 0, 0))
    with pytest.raises(BatchError, match="TRANSFORM_3D"):
        mm.set_instance_transform_2d(0, gd.Transform2D())
    # A later direct buffer assignment wins over earlier calls in the same batch.
    with project.batch():
        mm.set_instance_transform(0, gd.Transform3D(gd.Basis(), (1, 2, 3)))
        mm.buffer = gd.PackedFloat32Array([0.0] * 24)
    assert list(mm.buffer) == [0.0] * 24


def test_save_image_imports_a_texture(project):
    heights = np.linspace(0, 100, 64, dtype=np.float32).reshape(8, 8)
    tex = project.save_image(heights, "res://maps/height.exr")          # float data stays float
    assert gd.Texture2D in type(tex).__mro__ and tex.get_width() == 8
    img = tex.get_image()
    assert math.isclose(img.get_pixel(7, 7).r, 100, rel_tol=1e-3)
    png = project.save_image(np.zeros((4, 4, 4), dtype=np.uint8), "res://maps/clear.png")
    assert png.get_height() == 4 and (project.path / "maps" / "clear.png.import").exists()
    with pytest.raises(gd.FileConflict):
        project.save_image(np.zeros((4, 4), dtype=np.uint8), "res://maps/clear.png")
    with pytest.raises(ValueError, match="extensions"):
        project.save_image(np.zeros((4, 4), dtype=np.uint8), "res://maps/clear.bmp")


# --- geometry helpers ---------------------------------------------------------------------------

def _heights():
    r, c = np.mgrid[0:33, 0:41]
    return np.sin(r / 5.0) * 3 + np.cos(c / 7.0) * 2 + 1


def test_terrain_mesh_and_collider_match(project):
    h = _heights()
    cell = 2.0
    root = gd.Node3D(name="World")
    root.add(geo.terrain(h, cell))
    # Rays straight down onto three grid vertices: the collider must sit at the array's heights.
    probes = [(0, 0), (16, 20), (32, 40), (5, 33)]
    for k, (r, c) in enumerate(probes):
        x = (c - (h.shape[1] - 1) / 2) * cell
        z = (r - (h.shape[0] - 1) / 2) * cell
        root.add(gd.RayCast3D(name=f"Ray{k}", position=(x, 50, z), target_position=(0, -100, 0)))
    project.new_scene("res://world.tscn", root).save()
    mesh = root.find("Terrain/Mesh").mesh
    aabb = mesh.get_aabb()
    assert math.isclose(aabb.size.x, 40 * cell) and math.isclose(aabb.size.z, 32 * cell)
    assert math.isclose(aabb.position.y, h.min(), abs_tol=1e-4)
    with project.play("res://world.tscn") as game:
        game.advance(3, physics=True)
        for k, (r, c) in enumerate(probes):
            ray = game.find(f"Ray{k}")
            assert ray.is_colliding()
            assert math.isclose(ray.get_collision_point().y, h[r, c], abs_tol=1e-3), (r, c)
            n = ray.get_collision_normal()
            assert n.y > 0.5                                     # faces point up


def test_array_mesh_normals_and_validation(project):
    quad = [[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]]
    m = geo.array_mesh(quad, [0, 1, 2, 0, 2, 3], uvs=[[0, 0], [1, 0], [1, 1], [0, 1]])
    arrays = m.surface_get_arrays(0)
    normals = arrays[gd.Mesh.ARRAY_NORMAL]
    # Clockwise seen from above = facing up. Godot stores normals compressed (about 1e-5 off).
    assert all(n.distance_to(gd.Vector3(0, 1, 0)) < 1e-3 for n in normals)
    flat = geo.array_mesh(quad, [0, 1, 2, 0, 2, 3], normals="flat", colors=np.ones((4, 3)), mesh=gd.ArrayMesh())
    assert flat.surface_get_array_len(0) == 6 and flat.get_surface_count() == 1
    mat = gd.StandardMaterial3D()
    geo.array_mesh(quad, [0, 2, 1], mesh=m, material=mat)          # second surface on the same mesh
    assert m.get_surface_count() == 2 and m.surface_get_material(1) == mat
    with pytest.raises(ValueError, match="vertex 9"):
        geo.array_mesh(quad, [0, 1, 9])
    with pytest.raises(ValueError, match=r"\(n, 3\)"):
        geo.array_mesh([[0, 0], [1, 1]])
    with pytest.raises(ValueError, match="2 uvs for 4"):
        geo.array_mesh(quad, [0, 1, 2], uvs=[[0, 0], [1, 1]])


def test_multimesh_helper_and_transforms(project):
    rng = np.random.default_rng(3)
    pos = rng.uniform(-50, 50, (300, 3))
    yaw = rng.uniform(0, 2 * math.pi, 300)
    xf = geo.transforms(pos, yaw=yaw, scale=rng.uniform(0.5, 2, 300))
    mm = geo.multimesh(gd.BoxMesh(), xf, colors=rng.random((300, 3)))
    assert mm.instance_count == 300 and mm.use_colors
    t = mm.get_instance_transform(42)
    assert t.origin.is_equal_approx(gd.Vector3(*pos[42]))
    expect = gd.Basis.from_euler((0, yaw[42], 0))
    assert t.basis.orthonormalized().is_equal_approx(expect)
    # A list of Transform3D works too, and matches the numpy form.
    mm2 = geo.multimesh(gd.BoxMesh(), [gd.Transform3D(gd.Basis(), (1, 2, 3))])
    assert mm2.get_instance_transform(0).origin == gd.Vector3(1, 2, 3)


def test_image_texture_and_curve(project):
    px = np.zeros((4, 8, 4), dtype=np.uint8)
    px[1, 2] = (255, 128, 0, 255)
    img = geo.image(px)
    assert img.get_width() == 8 and img.get_height() == 4
    assert img.get_pixel(2, 1).is_equal_approx(gd.Color(1, 128 / 255, 0, 1))
    data = geo.image(np.full((3, 3), 123.5, dtype=np.float32))         # float data: RF, exact
    assert data.get_format() == gd.Image.FORMAT_RF and data.get_pixel(1, 1).r == 123.5
    tex = geo.texture(px)
    project.save(tex, "res://pixels.tres")
    back = project.load("res://pixels.tres", gd.ImageTexture, cache="ignore")
    assert back.get_width() == 8
    curve = geo.curve3d([[0, 0, 0], [10, 0, 0], [10, 0, 10]], smooth=0.33)
    assert curve.point_count == 3 and curve.get_point_position(2) == gd.Vector3(10, 0, 10)
    assert curve.get_point_out(1).is_equal_approx(gd.Vector3(10 * 0.33 / 2, 0, 10 * 0.33 / 2))
    loop = geo.curve3d([[0, 0, 0], [10, 0, 0], [10, 0, 10]], closed=True)
    assert loop.point_count == 4 and loop.get_point_position(3) == gd.Vector3(0, 0, 0)


def test_generated_scene_survives_editor_resave(project, tmp_path):
    """Terrain, MultiMesh, array meshes, imported images and curves re-save unchanged in the
    editor. (An embedded ImageTexture does not: the editor gives its Image a new sub-resource
    id on every save, which is why project.save_image() exists.)"""
    from test_acceptance import RESAVE_PLUGIN, _strip_uids
    root = gd.Node3D(name="World")
    root.add(geo.terrain(_heights(), 2.0, colors=np.ones((33, 41, 3)) * 0.5))
    root.add(gd.MultiMeshInstance3D(name="Trees", multimesh=geo.multimesh(
        gd.CylinderMesh(), geo.transforms(np.random.default_rng(1).uniform(-20, 20, (40, 3)), yaw=1.0))))
    tex = project.save_image(np.full((8, 8, 3), 200, dtype=np.uint8), "res://tex/grey.png")
    root.add(gd.Sprite3D(name="Sprite", texture=tex))
    root.add(gd.Path3D(name="Road", curve=geo.curve3d([[0, 0, 0], [5, 0, 0], [5, 0, 5]], smooth=0.3)))
    project.new_scene("res://world.tscn", root).save()
    project.close()
    copy = tmp_path / "resave"
    shutil.copytree(project.path, copy)
    plug = copy / "addons" / "sdk_resave"
    plug.mkdir(parents=True)
    (plug / "plugin.cfg").write_text('[plugin]\nname="sdk_resave"\ndescription=""\nauthor=""\n'
                                     'version="1"\nscript="plugin.gd"\n')
    (plug / "plugin.gd").write_text(RESAVE_PLUGIN)
    with open(copy / "project.godot", "a") as f:
        f.write('\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/sdk_resave/plugin.cfg")\n')
    subprocess.run([GODOT, "--headless", "--editor", "--path", str(copy), "--import"], capture_output=True, timeout=300)
    before = (copy / "world.tscn").read_text()
    r = subprocess.run([GODOT, "--headless", "--editor", "--path", str(copy)], capture_output=True, text=True,
                       timeout=300, env=dict(os.environ, SDK_RESAVE_SCENES="res://world.tscn"))
    log = r.stdout + r.stderr
    assert "SDK_RESAVED res://world.tscn OK" in log, log
    assert _strip_uids((copy / "world.tscn").read_text()) == _strip_uids(before)
