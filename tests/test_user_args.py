"""Command-line user arguments (OS.get_cmdline_user_args()) for play sessions and stock runs,
against the real Godot binary."""
from __future__ import annotations

import warnings

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot
from godot_sdk.errors import SessionClosed, UnsavedChanges
from godot_sdk.runtime import GodotWarning

pytestmark = needs_godot

# An autoload reads the arguments once, at engine start, as games usually do.
SETTINGS = '''extends Node
var args: PackedStringArray
var wave := 1
var autopilot := false
func _init() -> void:
	args = OS.get_cmdline_user_args()
	autopilot = "--autopilot" in args
	for a in args:
		if a.begins_with("--wave="):
			wave = int(a.trim_prefix("--wave="))
'''
# A scene that reads them when it starts, and prints them in the stock game.
SHOW = '''extends Node
var seen: PackedStringArray
func _ready() -> void:
	seen = OS.get_cmdline_user_args()
	print("USER_ARGS ", "|".join(seen), " WAVE ", Config.wave)
'''


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        p.scripts.create("res://config.gd", SETTINGS)
        with pytest.warns(GodotWarning, match="autoload changes take effect after project.restart"):
            p.settings["autoload/Config"] = "*res://config.gd"
        p.restart()
        root = gd.Node(name="Main")
        root.script = p.scripts.create("res://show.gd", SHOW)
        p.new_scene("res://main.tscn", root).save()
        p.settings["application/run/main_scene"] = "res://main.tscn"
        yield p


def _config(game):
    return game.root.find("Config")


def test_play_with_user_args(project):
    assert project.session.user_args == ()
    with project.play(user_args=["--autopilot", "--wave=5", "name with spaces", "--x=a=b"]) as game:
        assert list(game.scene.vars.seen) == ["--autopilot", "--wave=5", "name with spaces", "--x=a=b"]
        cfg = _config(game)
        assert cfg.vars.autopilot is True and cfg.vars.wave == 5    # the autoload saw them at startup
    assert project.session.user_args == ("--autopilot", "--wave=5", "name with spaces", "--x=a=b")


def test_same_args_do_not_restart(project):
    with project.play(user_args=("--wave=3",)) as game:
        assert _config(game).vars.wave == 3
    session = project.session
    keep = gd.Node(name="Keep")                               # unsaved work survives: no restart
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)
        with project.play(user_args=["--wave=3"]) as game:
            assert _config(game).vars.wave == 3
        with project.play() as game:                          # None keeps the current arguments
            assert _config(game).vars.wave == 3
    assert project.session is session and keep.is_valid()
    keep.free()


def test_changing_args_restarts(project):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)      # the saved Main root is not "lost"
        with project.play(user_args=["--wave=2"]) as game:
            assert _config(game).vars.wave == 2
    with project.play(user_args=["--wave=2"]) as game:
        assert _config(game).vars.wave == 2
    old = gd.Node(name="Old")
    saved_root = project.load("res://main.tscn", gd.PackedScene)
    # A restart would lose `old`, which exists only in the engine: refused, nothing closed.
    with pytest.raises(UnsavedChanges, match=r"(?s)play\(user_args=...\) restarts the engine.*never saved: Old"):
        project.play(user_args=["--wave=4"])
    assert old.is_valid() and project.session.user_args == ("--wave=2",)
    with project.play(user_args=["--wave=4"], discard_unsaved=True) as game:
        assert _config(game).vars.wave == 4
    with pytest.raises(SessionClosed):
        old.name                                              # belongs to the closed session
    with pytest.raises(SessionClosed):
        saved_root.instantiate()
    with project.play(user_args=[]) as game:                  # empty list clears them
        assert list(game.scene.vars.seen) == [] and _config(game).vars.wave == 1
    assert project.session.user_args == ()


def test_open_project_and_restart_with_args(project, tmp_path):
    project.restart(user_args=["--wave=7"])
    assert project.session.user_args == ("--wave=7",)
    with project.play() as game:
        assert _config(game).vars.wave == 7
    project.restart()                                          # keeps them
    with project.play() as game:
        assert _config(game).vars.wave == 7
    project.close()
    with gd.open_project(project.path, godot=GODOT, user_args=["--wave=9"]) as p2:
        with p2.play() as game:
            assert game.root.find("Config").vars.wave == 9


def test_stock_run_with_user_args(project):
    r = project.run(frames=5, user_args=["--wave=6", "--autopilot"])
    assert r.ok, r.output
    assert "USER_ARGS --wave=6|--autopilot WAVE 6" in r.output
    r = gd.run_project(project.path, frames=5, godot=GODOT, user_args=("--wave=8",),
                       extra_args=("--fixed-fps", "30"))
    assert "USER_ARGS --wave=8 WAVE 8" in r.output
    r = project.run(frames=5)
    assert "USER_ARGS  WAVE 1" in r.output


def test_user_args_type_checked(project):
    with pytest.raises(TypeError, match="list of arguments"):
        project.play(user_args="--wave=5")
    with pytest.raises(TypeError, match="list of arguments"):
        project.run(user_args="--wave=5")
    with pytest.raises(TypeError, match="list of arguments"):
        gd.open_project(project.path, user_args="--wave=5")
