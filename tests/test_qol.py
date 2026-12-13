"""Conveniences: input actions from short names, importing assets during a session, and
waiting for navigation maps to sync."""
from __future__ import annotations

import pytest

import gdweaver as gd
from conftest import GODOT, gltf_text, needs_godot

pytestmark = needs_godot


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


def test_input_actions_from_names(project):
    project.settings.input_actions({
        "jump": ["Space", "W", "joy:0"],
        "fire": ["mouse:left", "ctrl"],
        "steer_left": ["A", "Left", "axis:0-"],
        "pause": "Escape",
    })
    events = project.settings["input/jump"]["events"]
    assert [type(e).__name__ for e in events] == ["InputEventKey", "InputEventKey", "InputEventJoypadButton"]
    assert events[0].physical_keycode == gd.KEY_SPACE and events[1].physical_keycode == gd.KEY_W
    fire = project.settings["input/fire"]["events"]
    assert fire[0].button_index == gd.MOUSE_BUTTON_LEFT and fire[1].physical_keycode == gd.KEY_CTRL
    axis = project.settings["input/steer_left"]["events"][2]
    assert axis.axis == 0 and axis.axis_value == -1.0
    assert "input/pause" in project.settings
    # The actions work in a play session right away, and are saved in project.godot.
    root = gd.Node(name="Main")
    project.new_scene("res://main.tscn", root).save()
    with project.play("res://main.tscn") as game:
        game.press("jump")
        assert project.Input.is_action_pressed("jump")
    text = (project.path / "project.godot").read_text()
    assert "jump={" in text and "InputEventJoypadButton" in text
    with pytest.raises(ValueError, match="did you mean 'Space'"):
        project.settings.input_actions({"x": ["Spcae"]})
    with pytest.raises(ValueError, match="mouse button"):
        project.settings.input_actions({"x": ["mouse:side"]})


def test_import_files_during_a_session(project):
    """A glTF written by Python mid-session is imported and instanced without a restart."""
    models = project.path / "models"
    models.mkdir()
    (models / "tri.gltf").write_text(gltf_text())
    rep = project.import_files()
    assert rep.ran and not rep.errors
    scene = project.load("res://models/tri.gltf", gd.PackedScene)
    root = gd.Node3D(name="Main")
    root.add(scene.instantiate(), name="Tri")
    project.new_scene("res://main.tscn", root).save()
    assert 'path="res://models/tri.gltf"' in (project.path / "main.tscn").read_text()
    r = project.run("res://main.tscn", frames=5)
    assert r.ok, r.output
    rep = project.import_files()
    assert not rep.ran                                     # nothing new


def test_wait_for_navigation_with_no_regions(project):
    project.new_scene("res://empty.tscn", gd.Node3D(name="Empty")).save()
    with project.play("res://empty.tscn") as game:
        assert game.wait_for_navigation() <= 3


def test_editor_singleton_is_refused_clearly(project):
    """EditorInterface exists only in the editor: a clear error naming open_editor, raised
    before the engine is asked, not a raw engine error."""
    from gdweaver.errors import EditorOnly
    with pytest.raises(EditorOnly, match=r"gd.open_editor\(path\)"):
        project.EditorInterface  # noqa: B018
    with pytest.raises(EditorOnly, match="exists only inside the editor"):
        gd.EditorSettings()
    with pytest.raises(AttributeError, match="editor class outside"):
        gd.EditorImportPlugin  # noqa: B018
    assert project.diagnostics == [] or all("EditorInterface" not in str(d) for d in project.diagnostics)
