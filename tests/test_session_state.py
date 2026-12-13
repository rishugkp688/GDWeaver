"""Session state against the real Godot binary: what a restart would lose (project.unsaved()),
rollback of refused settings and script writes, and inherited scenes."""
from __future__ import annotations

import os
import stat

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot
from godot_sdk.errors import (FileConflict, SceneError, ScriptError, ScriptInUse, SettingsError,
                              UnsavedChanges)

pytestmark = needs_godot

ENEMY = '''extends Node3D
var hp := 3
func hit() -> int:
	hp -= 1
	return hp
'''
# Prints in the stock game, so the inherited scene's script is shown to run there.
SAY = '''extends Node3D
func _ready() -> void:
	print("READY ", name, " GUN ", $Gun.position.y, " KIDS ", get_child_count())
'''


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


def _base(project, script=None):
    root = gd.Node3D(name="Enemy")
    if script is not None:
        root.script = script
    root.add(gd.MeshInstance3D(name="Body", mesh=gd.BoxMesh()))
    root.add(gd.Node3D(name="Gun", position=(0, 1, 0)))
    s = project.new_scene("res://base.tscn", root)
    s.save()
    return s


# --- what a restart would lose ---------------------------------------------------------------

def test_unsaved_tracks_scenes_by_content(project):
    assert not project.unsaved() and str(project.unsaved()) == "nothing unsaved"
    scene = project.new_scene("res://main.tscn", gd.Node3D(name="Main"))
    box = scene.root.add(gd.Node3D(name="Box"))
    assert project.unsaved().scenes == ["res://main.tscn: never saved"]
    scene.save()
    assert not project.unsaved()
    box.position = (0, 2, 0)                                   # changed after its save
    (entry,) = project.unsaved().scenes
    assert entry.startswith("res://main.tscn: ") and "Transform3D" in entry
    box.position = (0, 0, 0)                                   # undone: the file has it
    assert not project.unsaved()
    # A scene opened from disk and edited (before, only `new` objects were counted at all).
    opened = project.open_scene("res://main.tscn")
    opened.root.add(gd.OmniLight3D(name="Lamp"))
    assert [x.partition(": ")[0] for x in project.unsaved().scenes] == ["res://main.tscn"]
    opened.free()
    ro = project.open_scene("res://main.tscn", read_only=True)
    ro.root.find("Box").position = (5, 5, 5)                   # read-only: never saved, not work
    assert not project.unsaved()


def test_unsaved_tracks_trees_resources_and_settings(project):
    loose = gd.Node3D(name="Loose")
    loose.add(gd.Node(name="Child"))
    assert project.unsaved().roots == ["Loose"]                # children are part of the tree
    loose.free()
    assert not project.unsaved()

    wood = gd.StandardMaterial3D(albedo_color=gd.Color(0.5, 0.3, 0.1))
    project.save(wood, "res://wood.tres")
    assert not project.unsaved()
    wood.roughness = 0.2
    (entry,) = project.unsaved().resources
    assert entry.startswith("res://wood.tres: ") and "roughness" in entry
    project.save(wood, "res://wood.tres")
    assert not project.unsaved()
    assert wood._path == "res://wood.tres"                     # the check's temp save took nothing
    scene = project.new_scene("res://m.tscn", gd.MeshInstance3D(name="M", mesh=gd.BoxMesh(material=wood)))
    scene.save()
    assert 'path="res://wood.tres"' in (project.path / "m.tscn").read_text()

    # Set past project.settings (which saves): in memory only.
    project.ProjectSettings.set_setting("application/config/description", "only in memory")
    (line,) = project.unsaved().settings
    assert line == '+config/description="only in memory"'


def test_restart_refuses_unsaved_work(project):
    project.restart()                                          # nothing unsaved: fine
    scene = project.new_scene("res://main.tscn", gd.Node3D(name="Main"))
    with pytest.raises(UnsavedChanges, match=r"(?s)project.restart\(\).*res://main.tscn: never saved"
                                             r".*discard_unsaved=True") as e:
        project.restart()
    assert e.value.report.scenes == ["res://main.tscn: never saved"]
    assert scene.root.is_valid()                               # refused before closing anything
    scene.save()
    project.ProjectSettings.set_setting("application/config/description", "lost")
    with pytest.raises(UnsavedChanges, match="project settings not in project.godot"):
        project.restart()
    project.restart(discard_unsaved=True)
    assert not scene.root.is_valid()
    assert project.settings.get("application/config/description", "") == ""
    assert not project.unsaved()                               # the old session's scenes are gone


# --- settings rollback ----------------------------------------------------------------------

def test_refused_settings_write_restores_engine_values(project):
    f = project.path / "project.godot"
    project.settings["application/config/description"] = "first"
    good = f.read_text()
    f.write_text(good.replace('config/name="game"', 'config/name = "game"'))   # Godot rewrites it
    with pytest.raises(SettingsError, match="the file and the values in the engine were restored"):
        project.settings.update({"application/config/description": "BAD",
                                 "application/config/brand_new": 7})
    # Before the fix the engine kept "BAD": play sessions saw it, and the next write failed on it.
    assert project.settings["application/config/description"] == "first"
    assert "application/config/brand_new" not in project.settings
    f.write_text(good)
    project.settings["application/config/version"] = "1.0"   # an unrelated write now works
    text = f.read_text()
    assert 'config/description="first"' in text and "BAD" not in text and "brand_new" not in text
    assert not project.unsaved()


def test_failed_settings_save_restores_engine_values(project):
    f = project.path / "project.godot"
    before = f.read_text()
    mode = f.stat().st_mode
    os.chmod(f, stat.S_IRUSR)                                 # Godot cannot write project.godot
    try:
        with pytest.raises(SettingsError, match="saving project.godot failed.*Couldn't save.*restored"):
            project.settings["application/run/main_scene"] = "res://nowhere.tscn"
    finally:
        os.chmod(f, mode)
    assert f.read_text() == before
    assert project.settings.get("application/run/main_scene", "") == ""
    assert not project.unsaved()


# --- script rollback ------------------------------------------------------------------------

def test_overwrite_that_changes_extends_is_refused_while_used(project):
    root = gd.Node3D(name="Root")
    enemy = root.add(gd.Node3D(name="Enemy"))
    enemy.script = project.scripts.create("res://enemy.gd", ENEMY)
    project.new_scene("res://level.tscn", root).save()
    assert enemy.hit() == 2
    before = (project.path / "enemy.gd").read_text()
    # Before the fix this was accepted: the node lost its script and level.tscn failed to load
    # in stock Godot ("Script inherits from native type 'Control' ...").
    with pytest.raises(ScriptInUse, match=r"(?s)extends Node3D.*extends Control.*live object.*Enemy"
                                          r".*res://level.tscn.*Nothing was written"):
        project.scripts.create("res://enemy.gd", "extends Control\nvar hp := 9\n", overwrite=True)
    assert (project.path / "enemy.gd").read_text() == before
    assert enemy.hit() == 1                                    # still the old, working script
    # A base class of the old one is fine for every user: allowed.
    project.scripts.create("res://enemy.gd", ENEMY.replace("extends Node3D", "extends Node"), overwrite=True)
    assert enemy.hit() == 0

    # After a restart nothing is live, but the saved scene still uses it.
    project.restart()
    with pytest.raises(ScriptInUse, match=r"1 file\(s\) \(res://level.tscn\)"):
        project.scripts.create("res://enemy.gd", "extends Control\n", overwrite=True)
    assert project.run("res://level.tscn", frames=3).ok


def test_overwrite_that_changes_extends_is_allowed_when_unused(project):
    project.scripts.create("res://free.gd", "extends Node3D\n")
    project.scripts.create("res://free.gd", "extends Control\n", overwrite=True)
    assert (project.path / "free.gd").read_text() == "extends Control\n"


def test_failed_script_write_restores_file_and_engine(project, monkeypatch):
    node = gd.Node3D(name="Enemy")
    node.script = project.scripts.create("res://enemy.gd", ENEMY)
    assert node.hit() == 2
    before = (project.path / "enemy.gd").read_bytes()

    # The engine refusing the reload after the file is written (fault injected at that step).
    def refuse(path, script):
        raise ScriptError(path, [{"line": 0, "message": "reload failed with error 1"}])
    monkeypatch.setattr(project.scripts, "_recompile", refuse)
    with pytest.raises(ScriptError, match="Nothing was written"):
        project.scripts.create("res://enemy.gd", ENEMY.replace("hp -= 1", "hp -= 2"), overwrite=True)
    assert (project.path / "enemy.gd").read_bytes() == before
    with pytest.raises(ScriptError):
        project.scripts.create("res://new.gd", "extends Node\n")
    assert not (project.path / "new.gd").exists()                # a new file is removed again
    monkeypatch.undo()
    assert node.hit() == 1                                     # the engine has the old source
    assert project.load("res://enemy.gd").source_code == before.decode()


# --- inherited scenes ----------------------------------------------------------------------

def test_new_inherited_scene_follows_its_base(project):
    base = _base(project)
    boss = project.new_inherited_scene("res://boss.tscn", base="res://base.tscn", name="Boss")
    assert boss.inherits == "res://base.tscn"
    boss.root.scale = (2, 2, 2)
    boss.root.find("Gun").position = (0, 3, 0)
    boss.root.add(gd.OmniLight3D(name="Aura"))
    boss.save()
    text = (project.path / "boss.tscn").read_text()
    assert 'path="res://base.tscn"' in text and 'instance=ExtResource(' in text
    assert '[node name="Boss"' in text
    assert "BoxMesh" not in text and '[node name="Body"' not in text        # not a copy
    assert '[node name="Aura" type="OmniLight3D"' in text
    # A change to the base reaches the inherited scene; its own override wins.
    base.root.find("Body").position = (0, 0.5, 0)
    base.root.find("Gun").position = (0, 9, 0)
    base.save()
    s = project.open_scene("res://boss.tscn", read_only=True)
    assert s.inherits == "res://base.tscn"
    assert s.root.find("Body").position == gd.Vector3(0, 0.5, 0)
    assert s.root.find("Gun").position == gd.Vector3(0, 3, 0)
    assert s.root.scale == gd.Vector3(2, 2, 2)
    with pytest.raises(FileConflict):
        project.new_inherited_scene("res://boss.tscn", base="res://base.tscn")
    with pytest.raises(FileNotFoundError):
        project.new_inherited_scene("res://x.tscn", base="res://missing.tscn")
    assert not list(project.path.rglob("inherit_*"))         # the starting file is not left behind


def test_saving_an_instance_root_as_a_new_scene_asks_which_was_meant(project):
    _base(project)
    root = project.load("res://base.tscn", gd.PackedScene).instantiate()
    # pack() makes a flat copy here, which silently stops following base.tscn.
    with pytest.raises(SceneError, match=r"flat copy.*new_inherited_scene\('res://copy.tscn', "
                                         r"base='res://base.tscn'\).*flatten=True"):
        project.new_scene("res://copy.tscn", root)
    project.new_scene("res://copy.tscn", root, flatten=True).save()   # a copy, deliberately
    text = (project.path / "copy.tscn").read_text()
    assert "instance=" not in text and '[node name="Body" type="MeshInstance3D"' in text
    assert '[sub_resource type="BoxMesh"' in text


def test_open_edit_save_keeps_inheritance(project):
    _base(project, project.scripts.create("res://say.gd", SAY))
    project.new_inherited_scene("res://boss.tscn", base="res://base.tscn").save()
    s = project.open_scene("res://boss.tscn")                  # the fidelity check passes
    assert s.inherits == "res://base.tscn"
    s.root.find("Gun").position = (0, 4, 0)
    s.root.add(gd.Node3D(name="Extra"))
    s.save()
    text = (project.path / "boss.tscn").read_text()
    assert "instance=ExtResource(" in text and "say.gd" not in text      # script comes from base
    # Three levels: an inherited scene of an inherited scene.
    elite = project.new_inherited_scene("res://elite.tscn", base="res://boss.tscn", name="Elite")
    elite.root.find("Extra").position = (1, 0, 0)
    elite.save()
    e2 = project.open_scene("res://elite.tscn", read_only=True)
    assert e2.inherits == "res://boss.tscn"
    assert e2.root.find("Gun").position == gd.Vector3(0, 4, 0)
    assert e2.root.find("Extra").position == gd.Vector3(1, 0, 0)
    for scene, line in (("res://boss.tscn", "READY Enemy GUN 4.0 KIDS 3"),
                        ("res://elite.tscn", "READY Elite GUN 4.0 KIDS 3")):
        r = project.run(scene, frames=3)
        assert r.ok and line in r.output, r.output


@pytest.mark.parametrize("edit, why", [
    (lambda r: r.find("Body").free(), "node Body comes back after save"),
    (lambda r: setattr(r.find("Gun"), "name", "Cannon"), "node Gun comes back after save"),
])
def test_inherited_nodes_cannot_be_removed_or_renamed(project, edit, why):
    _base(project)
    project.new_inherited_scene("res://boss.tscn", base="res://base.tscn").save()
    before = (project.path / "boss.tscn").read_text()
    s = project.open_scene("res://boss.tscn")
    edit(s.root)
    # Before the fix both saved: the removed node came back on load, and a renamed one was
    # saved as a new node next to the original.
    with pytest.raises(gd.GodotSDKError, match=f"{why}.*cannot remove or rename"):
        s.save()
    assert (project.path / "boss.tscn").read_text() == before


def test_save_refuses_to_lose_inheritance(project):
    _base(project)
    project.new_scene("res://other.tscn", gd.Node3D(name="Other")).save()
    project.new_inherited_scene("res://boss.tscn", base="res://base.tscn").save()
    before = (project.path / "boss.tscn").read_text()
    s = project.open_scene("res://boss.tscn")
    s.inherits = "res://other.tscn"                            # what the save must find
    with pytest.raises(gd.GodotSDKError, match="no longer inherits res://other.tscn.*inheriting res://base.tscn"):
        s.save()
    assert (project.path / "boss.tscn").read_text() == before


def test_scene_saved_again_is_what_later_instances_get(project):
    """Godot's cache kept the version loaded before a save; later instances got old content."""
    crate = project.new_scene("res://crate.tscn", gd.Node3D(name="Crate"))
    crate.root.add(gd.Node3D(name="Lid", position=(0, 1, 0)))
    crate.save()
    first = project.load("res://crate.tscn", gd.PackedScene)       # now cached
    a = project.new_scene("res://a.tscn", gd.Node3D(name="A"))
    a.root.add(first.instantiate())
    a.save()
    crate.root.find("Lid").position = (0, 2, 0)
    crate.root.add(gd.Node3D(name="Label"))
    crate.save()
    later = project.load("res://crate.tscn", gd.PackedScene).instantiate()
    assert later.find("Lid").position == gd.Vector3(0, 2, 0)
    assert [n.name for n in later.get_children()] == ["Lid", "Label"]
    b = project.open_scene("res://a.tscn", read_only=True)        # instances the file anew
    assert b.root.find("Crate/Lid").position == gd.Vector3(0, 2, 0)
