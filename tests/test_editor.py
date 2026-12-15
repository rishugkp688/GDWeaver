"""The Godot editor driven from Python (0.7): scenes in tabs, selection, undoable actions,
saving, moves inside the editor, editor bindings, and editor viewport captures.

The editor runs headless for most tests (no display needed); the viewport tests open its
window and need GDWEAVER_VISUAL_TESTS=1."""
from __future__ import annotations

import os
from pathlib import Path as gd_path

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot, tree_snapshot
from gdweaver.errors import (FileConflict, GDWeaverError, MoveFailed, NotInEditor, RequiresCapability,
                             SceneError, UnsavedChanges)
from test_files import build, same_but_new_uids, stock_run

pytestmark = needs_godot
visual_only = pytest.mark.skipif(not os.environ.get("GDWEAVER_VISUAL_TESTS"),
                                 reason="opens the editor window: set GDWEAVER_VISUAL_TESTS=1 on a machine with a display")


def level(path):
    with gd.open_project(path, create=True, godot=GODOT) as project:
        root = gd.Node3D(name="Level")
        root.add(gd.Node3D(name="Player", position=(1, 0, 0)))
        root.add(gd.MeshInstance3D(name="Crate", mesh=gd.BoxMesh()))
        root.add(gd.Node3D(name="Exit"))
        project.new_scene("res://level.tscn", root).save()
    return path


@pytest.fixture(scope="module")
def editor(tmp_path_factory):
    path = level(tmp_path_factory.mktemp("editor") / "game")
    with gd.open_editor(path, godot=GODOT) as e:
        yield e


def test_the_editor_runs_with_the_bridge_inside(editor):
    s = editor.session
    assert s.role == "editor" and "editor" in s.capabilities and not s.renders
    assert type(editor.interface).__name__ == "EditorInterface"
    sel = s.call(editor.interface, "get_selection")
    assert type(sel).__name__ == "EditorSelection"                       # a bound editor class
    assert type(editor.filesystem).__name__ == "EditorFileSystem"
    assert type(editor.undo_redo).__name__ == "EditorUndoRedoManager"
    editor_node = s.call(s.get(editor.tree, "root"), "get_child", 0)
    assert s.call(editor_node, "get_class") == "EditorNode"
    assert type(editor_node).__name__ == "Node"                          # unbound: nearest bound base
    settings = editor.settings_editor
    assert type(settings).__name__ == "EditorSettings"
    assert settings.has_setting("interface/editor/display_scale")
    with pytest.raises(NotInEditor, match=r"project.run\(\)"):
        editor.play("res://level.tscn")


def test_scenes_open_in_tabs(editor):
    root = editor.edit_scene("res://level.tscn")
    assert editor.current_scene is root and str(root.scene_file_path) == "res://level.tscn"
    assert "res://level.tscn" in editor.open_scenes
    assert [str(c.name) for c in root.get_children()] == ["Player", "Crate", "Exit"]
    assert not editor.unsaved()
    with pytest.raises(FileNotFoundError):
        editor.edit_scene("res://nope.tscn")
    assert editor.edit_scene("res://./sub/../level.tscn") is root     # same tab, canonical path
    assert editor.open_scenes.count("res://level.tscn") == 1
    hud = gd.Control(name="Hud")
    hud.add(gd.Label(name="Score", text="0"))
    r2 = editor.create_scene("res://hud.tscn", hud)
    assert editor.current_scene is r2 and r2.find("Score").text == "0"
    assert not hud.is_valid()                         # the authored tree was saved and freed
    editor.edit_scene("res://level.tscn")
    editor.close_scene("res://hud.tscn")
    assert "res://hud.tscn" not in editor.open_scenes and editor.current_scene is root


def test_selection(editor):
    root = editor.edit_scene("res://level.tscn")
    player, crate = root.find("Player"), root.find("Crate")
    sel = editor.selection
    sel.set([player, crate])
    assert sel.nodes == [player, crate] and len(sel) == 2 and crate in sel
    sel.remove(crate)
    assert list(sel) == [player]
    sel.add(crate)
    assert set(sel.nodes) == {player, crate}
    sel.clear()
    assert sel.nodes == []
    stray = gd.Node3D(name="Stray")
    with pytest.raises(SceneError, match="not in the scene"):
        sel.set([stray])
    stray.free()


def test_actions_undo_and_redo(editor):
    root = editor.edit_scene("res://level.tscn")
    player = root.find("Player")
    hist = editor.history()
    n0 = len(hist.actions)
    editor.selection.set([player])
    with editor.action("Raise selection") as act:
        for n in editor.selection:
            act.set(n, "position", n.position + gd.Vector3(0, 2, 0))
    assert player.position == gd.Vector3(1, 2, 0)
    assert hist.actions[n0:] == ["Raise selection"] and hist.current == "Raise selection"
    assert editor.unsaved().scenes                       # the tab has unsaved changes
    assert editor.undo() and player.position == gd.Vector3(1, 0, 0)
    assert not editor.unsaved()                          # undone: matches the file again
    assert editor.redo() and player.position == gd.Vector3(1, 2, 0)
    assert editor.undo()
    # nothing happens when the block raises
    with pytest.raises(RuntimeError):
        with editor.action("Broken") as act:
            act.set(player, "position", gd.Vector3(9, 9, 9))
            raise RuntimeError("stop")
    assert player.position == gd.Vector3(1, 0, 0) and "Broken" not in editor.history().actions
    editor.set(player, "visible", False)
    assert player.visible is False and editor.history().current == "Set visible"
    editor.undo()
    assert player.visible is True
    # a method step with its undo
    with editor.action("Rename exit") as act:
        ex = root.find("Exit")
        act.call(ex, "set_name", "Door", undo=("set_name", "Exit"))
    assert root.find("Door") and editor.undo() and root.find("Exit")
    with pytest.raises(GDWeaverError, match="already committed"):
        act.set(player, "visible", False)


def test_undoable_add_and_remove_save_correctly(tmp_path):
    path = level(tmp_path / "game")
    with gd.open_editor(path, godot=GODOT) as editor:
        root = editor.edit_scene("res://level.tscn")
        with editor.action("Add lamp") as act:
            lamp = gd.OmniLight3D(name="Lamp", omni_range=7.0)
            lamp.add(gd.Node3D(name="Socket"))
            act.add_child(root, lamp)
        assert lamp.get_parent() is root and lamp.owner is root and lamp.find("Socket").owner is root
        editor.undo()
        assert lamp.get_parent() is None and lamp.is_valid()       # kept alive for redo
        editor.redo()
        assert lamp.get_parent() is root
        crate = root.find("Crate")
        with editor.action("Delete crate") as act:
            act.remove(crate)
        assert [str(c.name) for c in root.get_children()] == ["Player", "Exit", "Lamp"]
        editor.undo()
        assert [str(c.name) for c in root.get_children()] == ["Player", "Crate", "Exit", "Lamp"]
        assert crate.owner is root
        editor.redo()
        with pytest.raises(UnsavedChanges):
            editor.close_scene()
        assert editor.save_scene() == "res://level.tscn"
        assert not editor.unsaved()
        editor.close_scene()
        assert editor.open_scenes == []
    with gd.open_project(path, godot=GODOT) as project:
        back = project.open_scene("res://level.tscn", read_only=True).root
        assert [str(c.name) for c in back.get_children()] == ["Player", "Exit", "Lamp"]
        assert back.find("Lamp").omni_range == 7.0 and back.find("Socket")
    assert gd.run_project(path, "res://level.tscn", frames=3, godot=GODOT).ok


def test_save_as_and_closing_with_changes(tmp_path):
    path = level(tmp_path / "game")
    with gd.open_editor(path, godot=GODOT) as editor:
        root = editor.edit_scene("res://level.tscn")
        editor.set(root.find("Player"), "position", gd.Vector3(0, 5, 0))
        with pytest.raises(FileConflict):
            editor.save_scene_as("res://level.tscn")
        assert editor.save_scene_as("res://level_b.tscn") == "res://level_b.tscn"
        assert "res://level_b.tscn" in editor.open_scenes
        assert (path / "level_b.tscn").exists()
        assert "0, 5, 0" in (path / "level_b.tscn").read_text()
        assert "0, 5, 0" not in (path / "level.tscn").read_text()
        editor.edit_scene("res://level_b.tscn")
        editor.set(editor.current_scene.find("Player"), "visible", False)
        with pytest.raises(UnsavedChanges, match="level_b"):
            editor.restart()                                # a restart refuses to lose the tab's work
        editor.close_scene(discard_unsaved=True)
        assert "visible = false" not in (path / "level_b.tscn").read_text()


def test_moves_in_the_editor_follow_open_tabs(tmp_path):
    game = build(tmp_path / "game")
    with gd.open_editor(game, godot=GODOT) as editor:
        editor.edit_scene("res://player.tscn")
        main = editor.edit_scene("res://main.tscn")
        rep = editor.files.move("res://player.tscn", "res://characters/player.tscn")
        assert rep.verified and rep.rewritten == ["res://main.tscn"]
        assert editor.open_scenes == ["res://characters/player.tscn", "res://main.tscn"]
        main = editor.current_scene
        assert str(main.scene_file_path) == "res://main.tscn"     # the current tab stays current
        assert main.find("Player").scene_file_path == "res://characters/player.tscn"
        rep = editor.files.move("res://materials", "res://looks")
        assert rep.verified
        assert editor.current_scene.find("Box").material_override._path == "res://looks/red.tres"
        # an open scene with unsaved changes blocks a move that touches it
        editor.set(editor.current_scene.find("Box"), "visible", False)
        before = tree_snapshot(game)
        with pytest.raises(UnsavedChanges, match="main.tscn"):
            editor.files.move("res://looks/red.tres", "res://looks/crimson.tres")
        assert tree_snapshot(game) == before
        editor.undo()
        # a move Godot's check rejects is undone, inside the editor, and the tabs come back
        (game / "looks" / "tint.gd").write_text('extends Node\nconst M := preload("red.tres")\n')
        editor.rescan()
        before = tree_snapshot(game)
        with pytest.raises(MoveFailed, match="tint.gd"):
            editor.files.move("res://looks/red.tres", "res://looks/crimson.tres")
        same_but_new_uids(before, tree_snapshot(game))
        assert editor.open_scenes == ["res://characters/player.tscn", "res://main.tscn"]
        (game / "looks" / "tint.gd").unlink()
        (game / "looks" / "tint.gd.uid").unlink(missing_ok=True)
    stock_run(game)


def test_project_api_works_in_the_editor_and_leaves_nothing_behind(tmp_path):
    path = level(tmp_path / "game")
    before = {p for p in tree_snapshot(path) if not p.startswith(".godot")}
    with gd.open_editor(path, godot=GODOT) as editor:
        script = editor.scripts.create("res://spin.gd", "extends Node3D\nfunc _process(d: float) -> void:\n\trotate_y(d)\n")
        root = editor.edit_scene("res://level.tscn")
        editor.set(root.find("Crate"), "script", script)
        editor.save_scene()
        editor.settings["application/run/main_scene"] = "res://level.tscn"
        editor.restart()                                     # the editor starts again
        assert editor.session.role == "editor"
        assert editor.edit_scene("res://level.tscn").find("Crate").script._path == "res://spin.gd"
    after = {p for p in tree_snapshot(path) if not p.startswith(".godot")}
    assert after - before == {"spin.gd", "spin.gd.uid"}           # the script and the editor's .uid
    assert not any("gdweaver" in p for p in tree_snapshot(path, ignore_godot=False))
    r = gd.run_project(path, frames=5, godot=GODOT)
    assert r.ok, r.output


def test_headless_editor_cannot_capture_its_viewport(editor):
    with pytest.raises(RequiresCapability, match="headless=False"):
        editor.capture_viewport()


@visual_only
def test_editor_viewport_capture(tmp_path):
    path = level(tmp_path / "game")
    with gd.open_editor(path, godot=GODOT, headless=False, window_size=(1024, 640)) as editor:
        assert editor.session.renders
        root = editor.edit_scene("res://level.tscn")
        editor.show_screen("3D")
        a = editor.capture_viewport("3d")
        assert a.ndim == 3 and a.shape[2] == 3 and a.shape[0] > 100
        assert a.std() > 5                                    # a picture, not a blank frame
        cam = editor.viewport_camera()
        assert isinstance(cam, gd.Camera3D)
        editor.selection.set([root.find("Crate")])
        b = editor.capture_viewport("3d")
        from gdweaver import visual

        def same_area(x, y):          # docks can resize the viewport when the selection changes
            h, w = min(x.shape[0], y.shape[0]), min(x.shape[1], y.shape[1])
            return visual.compare(x[:h, :w], y[:h, :w])
        assert same_area(a, b).changed > 0.001                # the selection gizmo appears
        editor.selection.clear()
        c = editor.capture_viewport("3d")
        assert same_area(a, c).changed < 0.001                # and goes again
        editor.show_screen("2D")
        assert editor.capture_viewport("2d").shape[2] == 3


def _state(root):
    return [(str(c.name), tuple(c.position), c.visible) for c in root.get_children()]


@pytest.mark.parametrize("validate", [True, False], ids=["refused-before-sending", "failed-inside-godot"])
def test_a_failing_action_changes_nothing(tmp_path, monkeypatch, validate):
    """Failure injection: the first step of a compound action is valid, the second is not.
    The scene and the history must be as before, and later actions must still work."""
    from gdweaver.editor import Action
    from gdweaver.errors import ActionFailed
    if not validate:                       # skip the Python-side checks: Godot itself fails
        monkeypatch.setattr(Action, "_validate", lambda self: None)
    path = level(tmp_path / "game")
    with gd.open_editor(path, godot=GODOT, discard_unsaved=True) as editor:
        root = editor.edit_scene("res://level.tscn")
        player, exit_ = root.find("Player"), root.find("Exit")
        with editor.action("Good first") as act:
            act.set(exit_, "visible", False)
        before, hist0 = _state(root), editor.history().actions
        bad_steps = [
            lambda act: act.call(exit_, "no_such_method", 1),             # fails while recording
            lambda act: act.call(exit_, "set_position", "x", "y"),        # fails when executed
        ]
        for bad in bad_steps:
            with pytest.raises(ActionFailed):
                with editor.action("Broken") as act:
                    act.set(player, "position", gd.Vector3(5, 0, 0))
                    bad(act)
            assert _state(root) == before
            h = editor.history()
            assert h.actions[:len(hist0)] == hist0 and h.current == "Good first"
        # the history still works: a valid action, its undo and redo, and the earlier one
        with editor.action("Raise") as act:
            act.set(player, "position", gd.Vector3(1, 2, 0))
        assert editor.history().actions == hist0 + ["Raise"]       # the failed one is gone
        assert editor.undo() and player.position == gd.Vector3(1, 0, 0)
        assert editor.redo() and player.position == gd.Vector3(1, 2, 0)
        assert editor.undo() and editor.undo() and exit_.visible is True


def test_a_freed_node_in_an_action_is_refused(tmp_path):
    from gdweaver.errors import ActionFailed
    path = level(tmp_path / "game")
    with gd.open_editor(path, godot=GODOT, discard_unsaved=True) as editor:
        root = editor.edit_scene("res://level.tscn")
        gone = gd.Node3D()
        with pytest.raises(ActionFailed, match="freed"):
            with editor.action("Uses freed") as act:
                act.set(root.find("Player"), "visible", False)
                gone.free()
                act.call(gone, "set_name", "X")
        assert root.find("Player").visible is True and editor.history().current == ""


def test_closing_the_editor_protects_unsaved_tabs(tmp_path):
    path = level(tmp_path / "game")
    editor = gd.open_editor(path, godot=GODOT)
    with pytest.raises(UnsavedChanges, match="still open"):
        with editor:
            root = editor.edit_scene("res://level.tscn")
            editor.set(root.find("Player"), "position", gd.Vector3(0, 7, 0))
    s = editor.session
    assert not s.closed                               # refused: the work can still be saved
    assert editor.save_all() == ["res://level.tscn"]
    editor.close()
    assert s.closed and "0, 7, 0" in (path / "level.tscn").read_text()
    # discard_unsaved=True closes anyway; an exception in the block is not hidden by the check
    with gd.open_editor(path, godot=GODOT, discard_unsaved=True) as editor:
        editor.set(editor.edit_scene("res://level.tscn").find("Player"), "visible", False)
        s = editor.session
    assert s.closed
    # an exception in the block propagates, but the unsaved work is kept: the editor stays
    # open (so the except clause can save it) and a recovery copy is written outside the project
    with pytest.warns(gd.GodotWarning, match="left open") as w:
        with pytest.raises(RuntimeError, match="mine"):
            with gd.open_editor(path, godot=GODOT) as editor:
                editor.set(editor.edit_scene("res://level.tscn").find("Player"), "visible", False)
                s = editor.session
                raise RuntimeError("mine")
    assert not s.closed and "visible = false" not in (path / "level.tscn").read_text()
    folder = str(w[0].message).split("Recovery copies: ")[1].split(". Save")[0]
    copy = gd_path(folder) / "level.tscn"
    assert "visible = false" in copy.read_text() and not str(copy).startswith(str(path))
    assert editor.save_all() == ["res://level.tscn"]
    editor.close()
    assert s.closed and "visible = false" in (path / "level.tscn").read_text()
    # an exception with nothing unsaved just closes
    with pytest.raises(RuntimeError, match="clean"):
        with gd.open_editor(path, godot=GODOT) as editor:
            editor.edit_scene("res://level.tscn")
            s = editor.session
            raise RuntimeError("clean")
    assert s.closed


def test_recovery_never_replaces_the_exception_and_never_reuses_a_folder(tmp_path, monkeypatch):
    """With GodotWarning configured as an error, the block's own exception still reaches the
    caller (the recovery message rides on it as a note). Two recoveries in the same second,
    of two projects with the same folder name, write to two different folders."""
    import sys
    import time
    import warnings
    monkeypatch.setattr(time, "strftime", lambda fmt, *a: "20260101-000000")   # same second
    folders = []
    for parent in ("one", "two"):
        path = level(tmp_path / parent / "game")
        with warnings.catch_warnings():
            warnings.simplefilter("error", gd.GodotWarning)
            with pytest.raises(RuntimeError, match="mine") as info:
                with gd.open_editor(path, godot=GODOT) as editor:
                    editor.set(editor.edit_scene("res://level.tscn").find("Player"), "visible", False)
                    raise RuntimeError("mine")
        assert not editor.session.closed
        if sys.version_info >= (3, 11):
            (note,) = info.value.__notes__
            folders.append(note.split("Recovery copies: ")[1].split(". Save")[0])
        else:
            folders.append(str(sorted((gd.engine.cache_dir() / "recovery").glob("game-20260101-000000-*"),
                                      key=lambda f: f.stat().st_mtime)[-1]))
        editor.close(discard_unsaved=True)
    assert folders[0] != folders[1]
    for f in folders:
        assert "visible = false" in (gd_path(f) / "level.tscn").read_text()


def test_failed_actions_cannot_be_redone_and_every_kind_is_undone(tmp_path, monkeypatch):
    """Failure injection past the Python-side checks: a failed action is undone and dropped
    from the redo list, for scene actions, resource-only actions (global history), actions
    merged into an earlier step, and actions whose undo also fails (reported as such)."""
    import time
    from gdweaver.editor import Action
    from gdweaver.errors import ActionFailed
    monkeypatch.setattr(Action, "_validate", lambda self: None)
    path = level(tmp_path / "game")
    with gd.open_project(path, godot=GODOT) as project:
        project.save(gd.StandardMaterial3D(albedo_color=gd.Color(1, 0, 0)), "res://m.tres")
    with gd.open_editor(path, godot=GODOT, discard_unsaved=True) as editor:
        root = editor.edit_scene("res://level.tscn")
        player, exit_ = root.find("Player"), root.find("Exit")
        # 1. redo straight after a failure does nothing
        with pytest.raises(ActionFailed, match="was undone"):
            with editor.action("Broken") as act:
                act.set(player, "position", gd.Vector3(5, 0, 0))
                act.call(exit_, "set_position", "x", "y")
        assert editor.redo() is False and tuple(player.position) == (1, 0, 0)
        assert "Broken" not in editor.history().actions
        # 2. resource-only action: the global history is used and undone
        mat = editor.load("res://m.tres")
        with pytest.raises(ActionFailed, match="was undone"):
            with editor.action("Recolour") as act:
                act.set(mat, "albedo_color", gd.Color(0, 1, 0))
                act.call(mat, "set_albedo", "x")
        assert tuple(mat.albedo_color) == (1, 0, 0, 1)
        assert editor.redo(mat) is False and editor.history(mat).actions == []
        # 3. merged into an earlier step of the same name: the whole step is undone, and said so
        with editor.action("Move", merge=2) as act:
            act.set(player, "position", gd.Vector3(2, 0, 0))
        with pytest.raises(ActionFailed, match="merged into the previous 'Move' step"):
            with editor.action("Move", merge=2) as act:
                act.set(exit_, "visible", False)
                act.call(exit_, "set_position", "x", "y")
        assert tuple(player.position) == (1, 0, 0) and exit_.visible is True
        assert editor.redo() is False
        # 4. the undo fails too: not claimed as undone, and still not redoable
        time.sleep(1)
        with pytest.raises(ActionFailed, match="NOT fully undone") as info:
            with editor.action("Bad undo") as act:
                act.call(player, "set_position", gd.Vector3(9, 0, 0), undo=("set_position", "bad"))
                act.call(exit_, "set_position", "x", "y")
        assert "undoing it also failed" in str(info.value) and editor.redo() is False
        # the history still works afterwards
        with editor.action("Good") as act:
            act.set(player, "position", gd.Vector3(3, 3, 3))
        assert editor.history().actions[-1] == "Good"
        assert editor.undo() and editor.redo() and tuple(player.position) == (3, 3, 3)
