"""gdweaver.models: bounds() of authored nodes, place() sizing/anchoring/collision, and the
import step registering new UIDs in the open session (no "invalid UID" warnings)."""
from __future__ import annotations

import math
import re
import warnings

import numpy as np
import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver import models
from gdweaver.runtime import GodotWarning

pytestmark = needs_godot


def _prop(project):
    """A 'model' as an author might ship it: 2 x 1 x 4 units, pivot off-centre, nested, with a
    particle system whose visibility box must not count."""
    root = gd.Node3D(name="Prop")
    inner = root.add(gd.Node3D(name="Inner", position=(1, 0, 0)))
    inner.add(gd.MeshInstance3D(name="Body", mesh=gd.BoxMesh(size=(2, 1, 4)), position=(0, 0.5, 0)))
    root.add(gd.GPUParticles3D(name="Dust", visibility_aabb=gd.AABB(position=(-50, -50, -50), size=(100, 100, 100))))
    root.add(gd.MeshInstance3D(name="Hidden", mesh=gd.BoxMesh(size=(30, 30, 30)), visible=False))
    project.new_scene("res://prop.tscn", root).save()
    return project.load("res://prop.tscn", gd.PackedScene)


def _v(v):
    return np.array([float(v.x), float(v.y), float(v.z)])


def test_bounds_of_authored_nodes(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        ps = _prop(project)
        holder = gd.Node3D(name="H")
        inst = holder.add(ps.instantiate(), name="I", position=(100, 0, 0))   # own transform ignored
        box = models.bounds(inst)
        assert np.allclose(_v(box.position), (0, 0, -2)) and np.allclose(_v(box.size), (2, 1, 4))
        big = models.bounds(inst, hidden=True)
        assert np.allclose(_v(big.size), (30, 30, 30))
        assert models.bounds(gd.Node3D(name="Empty")) is None
        with pytest.raises(gd.GDWeaverError, match="Node3D"):
            models.bounds(gd.Node(name="N"))


def test_place_fits_anchors_and_collides(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        ps = _prop(project)
        room = gd.Node3D(name="Room")
        a = models.place(room, ps, name="A", position=(5, 0, 5), yaw=math.pi / 2, size=(1.0, None, None),
                         collision="box", collision_layer=4)
        box = models.bounds(a)                    # in A's space: base centre at the origin
        assert np.allclose(_v(box.size), (1, 0.5, 2), atol=1e-5)
        assert np.allclose(_v(box.position), (-0.5, 0, -1), atol=1e-5)
        shape = a.get_node("Body/Shape")
        assert np.allclose(_v(shape.shape.size), (1, 0.5, 2), atol=1e-5)
        assert np.allclose(_v(shape.position), (0, 0.25, 0), atol=1e-5)
        assert a.get_node("Body").collision_layer == 4
        assert a.rotation.y == pytest.approx(math.pi / 2)

        # Exact per-axis size, hung from its top, turned inside so its long side runs along x.
        dirt = gd.StandardMaterial3D(albedo_color=gd.Color(0.2, 0.2, 0.2, 0.5))
        b = models.place(room, ps, name="B", size=(4, 2, 2), stretch=True, anchor="top", model_yaw=math.pi / 2,
                         shadows=False, visibility_range=12.0, overlay=dirt)
        box = models.bounds(b)
        assert np.allclose(_v(box.size), (4, 2, 2), atol=1e-4)
        assert box.position.y + box.size.y == pytest.approx(0, abs=1e-5)
        mi = b.find_children("*", "MeshInstance3D", True, False)
        assert all(m.cast_shadow == 0 and m.visibility_range_end == 12.0 for m in mi if m.visible)

        c = models.place(room, ps, name="C", height=3.0, collision="convex")
        assert models.bounds(c).size.y == pytest.approx(3.0, abs=1e-4)
        assert c.get_node("Body").get_child_count() == 1      # the hidden mesh gets no hull
        hull = c.get_node("Body").get_child(0)
        pts = hull.shape.points.to_numpy().reshape(-1, 3)
        box = models.bounds(c)
        lo, hi = _v(box.position), _v(box.position) + _v(box.size)
        assert np.all(pts >= lo - 1e-3) and np.all(pts <= hi + 1e-3)     # points are in C's space
        assert np.allclose(pts.max(0) - pts.min(0), _v(box.size), atol=0.02)
        assert hull.transform == gd.Transform3D()

        with pytest.raises(ValueError, match="collision"):
            models.place(room, ps, name="D", collision="sphere")
        with pytest.raises(ValueError, match="no geometry"):
            empty = gd.Node3D(name="E")
            project.new_scene("res://empty.tscn", empty).save()
            models.place(room, project.load("res://empty.tscn", gd.PackedScene), name="F")

        assert [str(n.name) for n in room.get_children()] == ["A", "B", "C"]   # failures left nothing
        e = models.place(room, "res://prop.tscn", name="E", height=0.5)        # a path works too
        assert models.bounds(e).size.y == pytest.approx(0.5, abs=1e-5)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", GodotWarning)   # B's overrides turn on Editable Children
            project.new_scene("res://room.tscn", room).save()
        text = (tmp_path / "p" / "room.tscn").read_text()
        assert text.count('instance=ExtResource') == 4    # the model file stays referenced, not copied
        again = project.load("res://room.tscn", gd.PackedScene, cache="ignore").instantiate()
        meshes = [m for m in again.get_node("B").find_children("*", "MeshInstance3D", True, False) if m.visible]
        assert meshes and all(m.cast_shadow == 0 and m.visibility_range_end == 12.0 for m in meshes)
        assert all(m.material_overlay is not None and m.material_overlay.albedo_color.a == pytest.approx(0.5)
                   for m in meshes)
        assert np.allclose(_v(models.bounds(again.get_node("A")).size), (1, 0.5, 2), atol=1e-5)

    # Stock Godot: the box collider stops a falling body on top of A (0.5 m tall).
    (tmp_path / "p" / "drop.gd").write_text(
        "extends Node3D\nvar t := 0\nfunc _physics_process(_d):\n\tt += 1\n\tif t == 120:\n"
        "\t\tprint(\"BALL_Y=\", $Ball.position.y)\n\t\tget_tree().quit()\n")
    with gd.open_project(tmp_path / "p", godot=GODOT) as project:
        root = gd.Node3D(name="Drop")
        root.script = project.load("res://drop.gd")
        root.add(project.load("res://room.tscn", gd.PackedScene).instantiate(), name="Room")
        ball = root.add(gd.RigidBody3D(name="Ball", position=(5, 2, 5), collision_mask=4))   # A is on layer bit 4
        ball.add(gd.CollisionShape3D(name="S", shape=gd.SphereShape3D(radius=0.1)))
        project.new_scene("res://drop.tscn", root).save()
    r = gd.run_project(tmp_path / "p", "res://drop.tscn", frames=400, godot=GODOT)
    y = float(re.search(r"BALL_Y=([-0-9.e]+)", r.output).group(1))
    assert y == pytest.approx(0.6, abs=0.03), r.output


def test_import_files_registers_new_uids(tmp_path):
    p = tmp_path / "p"
    with gd.open_project(p, create=True, godot=GODOT) as project:
        img = np.zeros((4, 4, 3), np.uint8)
        from gdweaver import geometry
        geometry.image(img).save_png(str(p / "tex.png"))
        project.import_files()
        uid = re.search(r'uid="(uid://[a-z0-9]+)"', (p / "tex.png.import").read_text()).group(1)
        (p / "uses.tres").write_text(
            f'[gd_resource type="StandardMaterial3D" format=3]\n\n'
            f'[ext_resource type="Texture2D" uid="{uid}" path="res://wrong_path.png" id="1"]\n\n'
            f'[resource]\nalbedo_texture = ExtResource("1")\n')
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            mat = project.load("res://uses.tres", cache="ignore")
        assert mat.albedo_texture is not None and mat.albedo_texture.resource_path == "res://tex.png"
        assert not [x for x in w if issubclass(x.category, GodotWarning) and "UID" in str(x.message)]
