"""M1c authoring API against the real Godot binary: scripts, settings, scenes, signals,
play-testing, materials on imported models, and the stock-engine independence check."""
from __future__ import annotations

import warnings

import pytest

import godot_sdk as gd
from conftest import GODOT, gltf_text, needs_godot, png_bytes
from godot_sdk.errors import (EngineError, FileConflict, NodeNotFound, SceneError,
                              SceneNotSafeToEdit, ScriptError, SettingsError, SharedResourceEdit,
                              UnsupportedValue)

pytestmark = needs_godot

SPIN = '''extends Node3D
signal spun(angle: float)
@export var speed: float = 1.0
var turns := 0

func _process(delta: float) -> void:
	rotate_y(speed * delta)
	turns += 1
	if turns == 5:
		spun.emit(rotation.y)
'''


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


# --- scripts -------------------------------------------------------------------------------

def test_script_create_attach_vars(project):
    spin = project.scripts.create("res://scripts/spin.gd", SPIN)
    assert isinstance(spin, gd.GDScript) and spin.resource_path == "res://scripts/spin.gd"
    box = gd.Node3D(name="Box")
    box.script = spin
    box.vars.speed = 2.5
    assert box.vars.speed == 2.5
    assert "speed" in dir(box.vars)
    with pytest.raises(AttributeError, match="Did you mean 'speed'"):
        box.vars.sped = 1
    with pytest.raises(UnsupportedValue, match="float"):
        box.vars.speed = "fast"
    scene = project.new_scene("res://spin.tscn", root=box)
    scene.save()
    text = (project.path / "spin.tscn").read_text()
    assert 'path="res://scripts/spin.gd"' in text and "speed = 2.5" in text


def test_script_errors_write_nothing(project):
    bad = SPIN.replace("rotate_y", "rotat_y")
    with pytest.raises(ScriptError, match="rotat_y") as ei:
        project.scripts.create("res://scripts/bad.gd", bad)
    assert ei.value.errors and ei.value.errors[0]["line"] == 7
    assert not (project.path / "scripts" / "bad.gd").exists()
    project.scripts.create("res://scripts/spin.gd", SPIN)
    project.scripts.create("res://scripts/spin.gd", SPIN)            # same content: fine
    with pytest.raises(FileConflict):
        project.scripts.create("res://scripts/spin.gd", SPIN + "\n# changed\n")
    s2 = project.scripts.create("res://scripts/spin.gd", SPIN.replace("1.0", "3.0"), overwrite=True)
    n = gd.Node3D()
    n.script = s2
    assert n.vars.speed == 3.0                                         # reloaded, not cached


# --- settings ------------------------------------------------------------------------------

def test_settings_only_edited_lines_change(project):
    f = project.path / "project.godot"
    before = f.read_text()
    project.settings["application/run/main_scene"] = "res://main.tscn"
    after = f.read_text()
    added = [l for l in after.splitlines() if l not in before.splitlines()]
    assert added == ['run/main_scene="res://main.tscn"']
    assert project.settings["application/run/main_scene"] == "res://main.tscn"
    with pytest.raises(KeyError, match="did you mean 'application/run/main_scene'"):
        project.settings["application/run/main_scen"]


def test_settings_input_action_available_in_session(project):
    project.settings["input/jump"] = {"deadzone": 0.5, "events": [
        gd.InputEventKey(physical_keycode=gd.KEY_SPACE)]}
    assert "jump" in (project.path / "project.godot").read_text()
    assert project.InputMap.has_action("jump")
    events = project.InputMap.action_get_events("jump")
    assert events[0].physical_keycode == gd.KEY_SPACE


def test_settings_unexpected_rewrite_is_restored(project):
    f = project.path / "project.godot"
    # Godot normalises "key = value" to "key=value" on save: a change we did not ask for.
    text = f.read_text().replace('config/name="game"', 'config/name = "game"')
    f.write_text(text)
    with pytest.raises(SettingsError, match="restored"):
        project.settings["application/config/description"] = "x"
    assert f.read_text() == text


# --- scenes --------------------------------------------------------------------------------

def test_new_scene_refuses_overwrite_and_open_edit_save(project):
    scene = project.new_scene("res://main.tscn", root=gd.Node3D(name="Main"))
    scene.root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh()))
    scene.save()
    with pytest.raises(FileConflict):
        project.new_scene("res://main.tscn", root=gd.Node3D())
    s2 = project.open_scene("res://main.tscn")
    box = s2.root.find("Box", gd.MeshInstance3D)
    box.position.y += 1
    box.rotation_degrees = (0, 45, 0)
    if isinstance(box.mesh, gd.BoxMesh):
        box.mesh.size.x = 2.0
    s2.root.add(gd.OmniLight3D(name="Lamp"))
    s2.save()
    assert s2.backup is not None and s2.backup.exists()
    s3 = project.open_scene("res://main.tscn", read_only=True)
    assert s3.root.find("Box").position == gd.Vector3(0, 1, 0)
    assert s3.root.find("Box").mesh.size == gd.Vector3(2, 1, 1)
    assert isinstance(s3.root.find("Lamp"), gd.OmniLight3D)
    with pytest.raises(SceneError, match="read-only"):
        s3.save()
    with pytest.raises(NodeNotFound, match="Did you mean 'Box'"):
        s3.root.find("Bx")
    with pytest.raises(TypeError):
        s3.root.find("Box", gd.Camera3D)


def test_open_scene_refuses_unstable_scene(project):
    (project.path / "odd.tscn").write_text(
        '[gd_scene format=3]\n\n[node name="Root" type="Node3D"]\nvisible = true\n')
    with pytest.raises(SceneNotSafeToEdit, match="read_only=True"):
        project.open_scene("res://odd.tscn")
    s = project.open_scene("res://odd.tscn", read_only=True)
    assert s.root.visible is True


def test_signals_persist_and_run_in_stock_godot(project):
    project.scripts.create("res://coin.gd", '''extends Area2D
func _on_body_entered(_body: Node2D) -> void:
	print("COIN_TAKEN")
	queue_free()
''')
    root = gd.Node2D(name="Level")
    coin = root.add(gd.Area2D(name="Coin", position=(0, 0)))
    coin.script = project.load("res://coin.gd")
    coin.add(gd.CollisionShape2D(shape=gd.CircleShape2D(radius=8)))
    coin.body_entered.connect(gd.Callable(coin, "_on_body_entered"))
    ball = root.add(gd.RigidBody2D(name="Ball", position=(0, -40)))
    ball.add(gd.CollisionShape2D(shape=gd.CircleShape2D(radius=4)))
    project.new_scene("res://level.tscn", root=root).save()
    text = (project.path / "level.tscn").read_text()
    assert '[connection signal="body_entered" from="Coin" to="Coin" method="_on_body_entered"' in text
    project.close()
    r = gd.run_project(project.path, "res://level.tscn", frames=120, godot=GODOT)
    assert r.ok and "COIN_TAKEN" in r.output, r.output


# --- play-testing --------------------------------------------------------------------------

def test_play_signals_input_and_errors(project):
    project.settings.update({
        "input/jump": {"deadzone": 0.5, "events": [gd.InputEventKey(physical_keycode=gd.KEY_SPACE)]},
        "input/crash": {"deadzone": 0.5, "events": []}})
    spin = project.scripts.create("res://spin.gd", SPIN)
    project.scripts.create("res://jumper.gd", '''extends Node3D
var jumps := 0
func _physics_process(_d: float) -> void:
	if Input.is_action_just_pressed("jump"):
		jumps += 1
	if Input.is_action_pressed("crash"):
		var n = null
		n.explode()
''')
    root = gd.Node3D(name="Main")
    root.add(gd.Node3D(name="Box")).script = spin
    root.add(gd.Node3D(name="Jumper")).script = project.load("res://jumper.gd")
    project.new_scene("res://main.tscn", root=root).save()
    with project.play("res://main.tscn") as game:
        box = game.find("Box", gd.Node3D)
        (angle,) = game.wait_for(box, "spun", timeout_frames=60)
        assert angle > 0 and box.rotation.y >= angle
        jumper = game.find("Jumper")
        game.press("jump")
        game.advance(3, physics=True)
        game.release("jump")
        game.advance(2, physics=True)
        assert jumper.vars.jumps == 1
        game.press("crash")
        with pytest.raises(EngineError, match="explode"):
            game.advance(3, physics=True)
        game.release("crash")
    assert project.tree.current_scene is None


def test_saved_resource_is_referenced_not_copied(project):
    """project.save() on a new resource makes it the file's own, as the editor's Save does:
    scenes saved afterwards reference the file, and editing the resource changes what they
    load. A resource that already belongs to a file is saved as a copy and keeps its path."""
    s = project.session
    wood = gd.StandardMaterial3D(albedo_color=gd.Color(0.6, 0.4, 0.2))
    assert project.save(wood, "res://materials/wood.tres") == "res://materials/wood.tres"
    assert wood.resource_path == "res://materials/wood.tres"
    a = gd.MeshInstance3D(name="A", mesh=gd.BoxMesh(material=wood))
    b = gd.MeshInstance3D(name="B", material_override=wood)
    project.new_scene("res://a.tscn", a).save()
    project.new_scene("res://b.tscn", b).save()
    for name in ["a", "b"]:
        text = project.abspath(f"res://{name}.tscn").read_text()
        assert '[ext_resource type="Material" path="res://materials/wood.tres"' in text, text
        assert "StandardMaterial3D" not in text
    # Saving it again goes to its own file without overwrite=True.
    wood.albedo_color = gd.Color(0.1, 0.1, 0.1)
    project.save(wood, "res://materials/wood.tres")
    loaded = s.load("res://b.tscn", fresh=True).instantiate()
    assert loaded.material_override.albedo_color.r < 0.2
    loaded.free()
    # A copy: the loaded wood keeps its path, and the copy file is a separate resource.
    project.save(wood, "res://materials/wood_copy.tres")
    assert wood.resource_path == "res://materials/wood.tres"
    c = gd.MeshInstance3D(name="C", material_override=wood)
    project.new_scene("res://c.tscn", c).save()
    assert 'path="res://materials/wood.tres"' in project.abspath("res://c.tscn").read_text()
    with pytest.raises(FileConflict):
        project.save(gd.StandardMaterial3D(), "res://materials/wood.tres")
    # A file that was loaded before is replaced by the new resource of the same path.
    old = project.load("res://materials/wood_copy.tres")
    fresh = gd.StandardMaterial3D(albedo_color=gd.Color(0, 1, 0))
    project.save(fresh, "res://materials/wood_copy.tres", overwrite=True)
    assert fresh.resource_path == "res://materials/wood_copy.tres" and old.resource_path == ""
    assert project.load("res://materials/wood_copy.tres") == fresh


def test_save_refuses_embedded_copy_and_keeps_old_file(tmp_path):
    p = gd.create_project(tmp_path / "g")
    (p / "crate.gltf").write_text(gltf_text())
    with gd.open_project(p, godot=GODOT) as project:
        crate = project.load("res://crate.gltf", gd.PackedScene)
        main = gd.Node3D(name="Main")
        scene = project.new_scene("res://main.tscn", root=main)
        scene.save()
        before = (p / "main.tscn").read_bytes()
        c = main.add(crate.instantiate(0), name="Crate")       # game-style instancing
        c.find("Body", gd.MeshInstance3D).make_material_unique(surface=0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with pytest.raises(gd.BatchError, match="embedded copy of res://crate.gltf::ArrayMesh"):
                scene.save()
        assert (p / "main.tscn").read_bytes() == before


# --- materials on imported models (M-01, M-02, M-09, M-10) ------------------------------------

def test_imported_material_guard_and_make_unique(tmp_path):
    p = gd.create_project(tmp_path / "g")
    (p / "crate.gltf").write_text(gltf_text())
    (p / "icon.png").write_bytes(png_bytes(8, 8))
    with gd.open_project(p, godot=GODOT) as project:
        crate = project.load("res://crate.gltf", gd.PackedScene)          # M-02
        main = gd.Node3D(name="Main")
        c = main.add(crate.instantiate(), name="Crate", position=(2, 0, 0))
        body = c.find("Body", gd.MeshInstance3D)
        shared = body.get_active_material(0)
        assert shared.resource_path.startswith("res://crate.gltf::")      # M-09
        with pytest.raises(SharedResourceEdit, match="make_material_unique"):
            shared.albedo_color = gd.Color("#00ff00")
        with pytest.raises(SharedResourceEdit):
            shared.albedo_color.g = 1.0
        with pytest.raises(SharedResourceEdit):
            project.load("res://icon.png").resource_name = "x"
        original = shared.albedo_color.copy()
        paint = body.make_material_unique(surface=0)
        assert paint is not shared and paint.resource_path == ""
        paint.albedo_color = gd.Color("#00ff00")
        assert shared.albedo_color == original                           # untouched
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            project.new_scene("res://main.tscn", root=main).save()
        assert any("editable children" in str(x.message) for x in w)
        text = (p / "main.tscn").read_text()
        assert '[editable path="Crate"]' in text and "surface_material_override/0" in text
        assert 'path="res://crate.gltf"' in text                        # still an instance
        assert '[sub_resource type="ArrayMesh"' not in text and "_surfaces" not in text  # no embedded mesh
        project.restart()
        s = project.open_scene("res://main.tscn", read_only=True)        # M-01 / M-10
        body2 = s.root.find("Crate/Body", gd.MeshInstance3D)
        assert body2.get_active_material(0).albedo_color.is_equal_approx(gd.Color("#00ff00"))
        fresh = project.load("res://crate.gltf", gd.PackedScene).instantiate()
        assert fresh.find("Body").get_active_material(0).albedo_color.is_equal_approx(original)
    r = gd.run_project(p, "res://main.tscn", frames=30, godot=GODOT)
    assert r.ok, r.output


def test_save_refuses_non_persistent_group(project):
    root = gd.Node2D(name="Root")
    root.add_to_group("saved", True)
    child = root.add(gd.Node2D(name="Child"))
    child.add_to_group("lost")                  # not persistent: Godot would drop it on save
    with pytest.raises(gd.BatchError, match="Child groups"):
        project.new_scene("res://groups.tscn", root=root).save()
    assert not project.exists("res://groups.tscn")
    child.remove_from_group("lost")
    child.add_to_group("kept", True)
    project.new_scene("res://groups.tscn", root=root, overwrite=True).save()
    text = project.abspath("res://groups.tscn").read_text()
    assert 'groups=["saved"]' in text and 'groups=["kept"]' in text
