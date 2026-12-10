"""Day-to-day API against the real Godot binary: script methods on proxies, deferred script
compilation (preloads of files saved later), and screenshots at game times."""
from __future__ import annotations

import os

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot
from godot_sdk.errors import ScriptError

pytestmark = needs_godot

PLAYER = '''extends Node3D
signal died
var hp := 100
var last_source := ""

func take_damage(amount: int, source: String = "unknown") -> int:
	hp -= amount
	last_source = source
	if hp <= 0:
		died.emit()
	return hp

func heal(amount: int) -> void:
	hp += amount

func _secret() -> int:
	return 42
'''

BOSS = '''extends "res://player.gd"

func roar() -> String:
	return "ROAR"
'''


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


# --- 1. script methods resolve on the proxy ----------------------------------------------------

def test_script_methods_on_proxy(project):
    script = project.scripts.create("res://player.gd", PLAYER)
    player = gd.Node3D(name="Player")
    player.script = script
    assert player.take_damage(10) == 90
    assert player.vars.last_source == "unknown"            # default from the script
    assert player.take_damage(5, source="zombie") == 85     # keyword maps onto the parameter
    assert player.vars.last_source == "zombie"
    assert player.heal(amount=15) is None and player.vars.hp == 100
    m = player.take_damage
    assert "take_damage(amount, source)" in repr(m)


def test_script_method_argument_errors(project):
    player = gd.Node3D(name="Player")
    player.script = project.scripts.create("res://player.gd", PLAYER)
    with pytest.raises(TypeError, match="missing the argument 'amount'"):
        player.take_damage()
    with pytest.raises(TypeError, match="takes 2 arguments, got 3"):
        player.take_damage(1, "a", "b")
    with pytest.raises(TypeError, match="no parameter 'amout'.*amount"):
        player.take_damage(amout=3)
    with pytest.raises(TypeError, match="two values for 'amount'"):
        player.take_damage(3, amount=3)
    assert player.vars.hp == 100                           # nothing reached the engine


def test_script_method_missing_and_private(project):
    player = gd.Node3D(name="Player")
    player.script = project.scripts.create("res://player.gd", PLAYER)
    with pytest.raises(AttributeError, match="Did you mean 'take_damage'"):
        player.take_damag(1)
    with pytest.raises(AttributeError):
        player._secret()                                   # private: node.call("_secret")
    assert player.call("_secret") == 42
    plain = gd.Node3D(name="Plain")
    assert not hasattr(plain, "take_damage")
    plain.free()
    player.free()
    assert not hasattr(player, "take_damage")              # freed: no engine round trip


def test_script_methods_follow_script_changes(project):
    player = gd.Node3D(name="Player")
    player.script = project.scripts.create("res://player.gd", PLAYER)
    assert player.take_damage(1) == 99
    player.script = project.scripts.create("res://boss.gd", BOSS)
    assert player.roar() == "ROAR" and player.take_damage(1) == 99   # inherited script method
    player.script = None
    assert not hasattr(player, "roar")
    player.script = project.scripts.create("res://player.gd", PLAYER.replace("hp -= amount", "hp -= amount * 2"),
                                           overwrite=True)
    assert player.take_damage(1) == 98                     # recompiled script is used


def test_script_methods_in_batch_and_play(project):
    player = gd.Node3D(name="Player")
    player.script = project.scripts.create("res://player.gd", PLAYER)
    with project.batch():
        a = player.take_damage(10)
        b = player.take_damage(10, "bat")
    assert (a.value, b.value) == (90, 80)
    project.new_scene("res://main.tscn", player).save()
    with project.play("res://main.tscn") as game:
        p = game.scene
        assert p.take_damage(60) == 40
        p.take_damage(50)
        assert p.vars.hp == -10


# --- 2. deferred script compilation ------------------------------------------------------------

SPAWNER = '''extends Node3D
const ZOMBIE = preload("res://scenes/zombie.tscn")
const LOOK = preload("res://looks/skin.tres")

func spawn() -> Node:
	var z := ZOMBIE.instantiate()
	add_child(z)
	return z

func skin() -> Material:
	return LOOK
'''

ZOMBIE = '''extends Node3D
func groan() -> String:
	return "brains"
'''


def test_preload_of_unsaved_scene_hints_deferred(project):
    with pytest.raises(ScriptError, match=r"scripts\.deferred\(\)") as e:
        project.scripts.create("res://spawner.gd", SPAWNER)
    assert "Nothing was written" in str(e.value)
    assert not project.abspath("res://spawner.gd").exists()


def test_deferred_scripts_in_any_order(project, tmp_path):
    with project.scripts.deferred():
        # The spawner preloads a scene and a material that do not exist yet.
        spawner_gd = project.scripts.create("res://spawner.gd", SPAWNER)
        assert not project.abspath("res://scenes/zombie.tscn").exists()   # nothing stood in on disk
        with pytest.raises(FileNotFoundError, match="not saved yet"):
            project.load("res://scenes/zombie.tscn")
        root = gd.Node3D(name="Main")
        root.script = spawner_gd
        zombie = gd.Node3D(name="Zombie")
        zombie.script = project.scripts.create("res://zombie.gd", ZOMBIE)
        project.new_scene("res://scenes/zombie.tscn", zombie).save()
        mat = gd.StandardMaterial3D(albedo_color=gd.Color(0.2, 0.6, 0.2))
        project.save(mat, "res://looks/skin.tres")
        # Saved: the spawner now uses the real files, inside the block already.
        z = root.spawn()
        assert z.groan() == "brains"
        skin = root.skin()
        assert skin.resource_path == "res://looks/skin.tres" and skin.albedo_color.g > 0.5
        z.free()
        project.new_scene("res://main.tscn", root).save()
    assert isinstance(project.load("res://scenes/zombie.tscn"), gd.PackedScene)
    project.settings["application/run/main_scene"] = "res://main.tscn"
    with project.play() as game:
        z = game.scene.spawn()
        assert z.groan() == "brains"
    r = project.run(frames=30)
    assert r.ok, r.output


def test_deferred_block_reports_unsaved_preloads(project):
    with pytest.raises(ScriptError, match=r'res://spawner\.gd preloads "res://scenes/zombie\.tscn"') as e:
        with project.scripts.deferred():
            project.scripts.create("res://spawner.gd", SPAWNER)
            project.save(gd.StandardMaterial3D(), "res://looks/skin.tres")
    assert "res://looks/skin.tres" not in str(e.value)
    assert "were written" in str(e.value)
    assert project.abspath("res://spawner.gd").exists()
    # The stand-in is gone: the missing scene is missing again.
    assert not project.exists("res://scenes/zombie.tscn")
    with pytest.raises(ScriptError, match="does not exist"):
        project.scripts.create("res://spawner2.gd", SPAWNER)


def test_deferred_keeps_real_errors(project):
    with project.scripts.deferred():
        with pytest.raises(ScriptError, match="not_declared"):
            project.scripts.create("res://bad.gd", SPAWNER + "\nfunc f():\n\tnot_declared()\n")
        with pytest.raises(ScriptError, match='Preload file "res://later.gd"'):
            project.scripts.create("res://x.gd", 'extends Node\nconst L = preload("res://later.gd")\n')
        with pytest.raises(gd.GodotSDKError, match="do not nest"):
            with project.scripts.deferred():
                pass
        with pytest.raises(gd.GodotSDKError, match="restart"):
            project.restart()
    assert not project.abspath("res://bad.gd").exists()


# --- 6. screenshots ----------------------------------------------------------------------------

def test_screenshot_refuses_to_replace(tmp_path, project):
    shots = tmp_path / "shots"
    shots.mkdir()
    (shots / "shot_1s.png").write_bytes(b"mine")
    with pytest.raises(FileExistsError, match="overwrite=True"):
        project.screenshot("res://main.tscn", at_seconds=[0.5, 1], out_dir=shots)
    with pytest.raises(ValueError, match="same frame"):
        gd.screenshot(project.path, [1.0, 1.01], tmp_path / "x", fps=30, godot=GODOT)
    assert (shots / "shot_1s.png").read_bytes() == b"mine"


@pytest.mark.skipif(not os.environ.get("GODOT_SDK_VISUAL_TESTS"),
                    reason="opens a window: set GODOT_SDK_VISUAL_TESTS=1 on a machine with a display")
def test_screenshot_at_times(tmp_path, project):
    # A red background that turns green after one second: the shots must differ.
    script = project.scripts.create("res://flip.gd", '''extends ColorRect
var t := 0.0
func _process(delta: float) -> void:
	t += delta
	color = Color.GREEN if t >= 1.0 else Color.RED
''')
    rect = gd.ColorRect(name="Rect", color=gd.Color(1, 0, 0))
    rect.set_anchors_preset(gd.Control.PRESET_FULL_RECT)
    rect.script = script
    project.new_scene("res://main.tscn", rect).save()
    out = tmp_path / "shots"
    files = project.screenshot("res://main.tscn", at_seconds=[0.5, 2], out_dir=out, resolution="320x180")
    assert [f.name for f in files] == ["shot_0.5s.png", "shot_2s.png"]
    assert sorted(p.name for p in out.iterdir()) == ["shot_0.5s.png", "shot_2s.png"]   # nothing else kept
    assert all(f.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for f in files)
    img = gd.Image()
    a = project.session.call(img, "load", str(files[0]))
    assert a == 0
    red = project.session.call(img, "get_pixel", 160, 90)
    project.session.call(img, "load", str(files[1]))
    green = project.session.call(img, "get_pixel", 160, 90)
    assert red.r > 0.9 and red.g < 0.1 and green.g > 0.9 and green.r < 0.1
