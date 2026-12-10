"""Proof of concept: build a 3D scene, attach a GDScript, save, shut down.

    GODOT_BIN=/path/to/godot python examples/poc.py <project_dir>
"""
from __future__ import annotations

import sys
from pathlib import Path

from godot_sdk import Color, NodePath, Transform3D, Vector3, launch
from godot_sdk.variant import Basis

PLAYER_SPEED = 2.5
CAMERA_XFORM = Transform3D(Basis(), Vector3(0.0, 2.0, 6.0))


def build_prop(s) -> None:
    """A small scene saved first, so the main scene can instance it."""
    with s.batch() as b:
        prop = b.new("Node3D")
        b.set(prop, "name", "Prop")
        mesh = b.new("MeshInstance3D")
        b.set(mesh, "mesh", b.new("CylinderMesh"))
        b.add_child(prop, mesh, "PropMesh")
        b.save_scene(prop, "res://prop.tscn")
        b.free(prop)


def build_main(s) -> dict:
    """The full 3D scene in a single batch (one round trip)."""
    with s.batch() as b:
        blue = b.new("StandardMaterial3D")
        b.set(blue, "albedo_color", Color(0.1, 0.3, 0.9, 1.0))
        b.save(blue, "res://materials/blue.tres")

        root = b.new("Node3D")
        b.set(root, "name", "Main")

        red = b.new("StandardMaterial3D")              # embedded sub-resource
        b.set(red, "albedo_color", Color(0.9, 0.1, 0.1, 1.0))
        box_mesh = b.new("BoxMesh")
        b.set(box_mesh, "material", red)
        box = b.new("MeshInstance3D")
        b.set(box, "mesh", box_mesh)
        b.set(box, "position", Vector3(-1.5, 0.5, 0.0))
        b.add_child(root, box, "Box")

        sphere_mesh = b.new("SphereMesh")
        b.set(sphere_mesh, "material", b.load("res://materials/blue.tres"))  # external
        sphere = b.new("MeshInstance3D")
        b.set(sphere, "mesh", sphere_mesh)
        b.set(sphere, "position", Vector3(1.5, 0.5, 0.0))
        b.add_child(root, sphere, "Sphere")

        b.add_child(root, b.new("DirectionalLight3D"), "Sun")
        cam = b.new("Camera3D")
        b.set(cam, "transform", CAMERA_XFORM)
        b.add_child(root, cam, "Camera")
        env = b.new("WorldEnvironment")
        b.set(env, "environment", b.new("Environment"))
        b.add_child(root, env, "Env")

        floor_body = b.new("StaticBody3D")
        b.add_child(root, floor_body, "Floor")
        shape = b.new("CollisionShape3D")
        box_shape = b.new("BoxShape3D")
        b.set(box_shape, "size", Vector3(10.0, 0.2, 10.0))
        b.set(shape, "shape", box_shape)
        b.add_child(floor_body, shape, "Shape")

        # GEN_EDIT_STATE_INSTANCE (1): the editor binary saves the instance exactly as the editor does.
        prop = b.call(b.load("res://prop.tscn"), "instantiate", 1)
        b.add_child(root, prop, "Prop")

        player = b.new("Node3D")
        b.set(player, "script", b.load("res://scripts/player.gd"))   # native GDScript
        b.set(player, "speed", PLAYER_SPEED)
        b.add_child(root, player, "Player")

        saved = b.save_scene(root, "res://main.tscn")
        orphans_before = b.call(b.singleton("Performance"), "get_monitor", 10)  # OBJECT_ORPHAN_NODE_COUNT
        b.free(root)
        orphans_after = b.call(b.singleton("Performance"), "get_monitor", 10)
    return {"saved": saved.value, "orphans_before_free": orphans_before.value,
            "orphans_after_free": orphans_after.value, "ops": len(b.ops)}


def run(project: Path) -> dict:
    (project / "materials").mkdir(exist_ok=True)
    with launch(project) as s:
        build_prop(s)
        out = build_main(s)
        out["engine"] = s.engine_version
    return out


if __name__ == "__main__":
    print(run(Path(sys.argv[1])))
