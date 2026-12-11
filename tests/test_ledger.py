"""Usage ledger (godot_sdk.ledger) against the real Godot binary: what it attributes to which
class, how batch outcomes map to ok/warned/failed, and the per-process file and merge."""
from __future__ import annotations

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot
from godot_sdk import ledger
from godot_sdk.errors import BatchError

pytestmark = needs_godot


@pytest.fixture
def recording(tmp_path):
    """Record into tmp_path, then restore whatever the outer run was recording."""
    saved_dir = ledger._dir
    saved = (ledger._counts.copy(), ledger._unresolved.copy(), dict(ledger._errors))
    ledger.reset()
    ledger.enable(tmp_path / "ledger")
    try:
        yield tmp_path / "ledger"
    finally:
        ledger.reset()
        ledger._dir = saved_dir
        ledger._counts.update(saved[0])
        ledger._unresolved.update(saved[1])
        ledger._errors.update(saved[2])


def _members() -> dict:
    return ledger.snapshot()["members"]


def test_defining_class_walks_the_ancestry():
    assert ledger.defining_class("MeshInstance3D", "add_child", "call") == "Node"
    assert ledger.defining_class("MeshInstance3D", "position", "get") == "Node3D"
    assert ledger.defining_class("MeshInstance3D", "mesh", "set") == "MeshInstance3D"
    assert ledger.defining_class("Node3D", "take_damage", "call") is None   # a script method
    assert ledger.defining_class("Node3D", "add_child", "get") is None      # a method, not a property


def test_ledger_records_calls_properties_and_outcomes(recording, tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as project:
        root = gd.Node3D(name="Root", position=gd.Vector3(1, 2, 3))
        mesh = gd.MeshInstance3D(name="Mesh")
        root.add_child(mesh)
        assert mesh.get_parent() is root
        assert root.position == gd.Vector3(1, 2, 3)
        mesh.position = gd.Vector3(0, 1, 0)
        mesh.position.y = 5                                    # bound view: "position:y"
        with project.batch():                                  # same-batch Ref targets
            box = gd.BoxMesh()
            box.size = gd.Vector3(2, 2, 2)
        assert box.size == gd.Vector3(2, 2, 2)
        with pytest.raises(BatchError):
            root.add_child(mesh)                               # already has a parent

    m = _members()
    assert m["Node3D.Node3D"]["new"]["ok"] >= 1
    assert m["MeshInstance3D.MeshInstance3D"]["new"]["ok"] >= 1
    assert m["Node.add_child"]["call"]["ok"] >= 1
    assert m["Node.add_child"]["call"]["failed"] >= 1          # the second add_child
    assert m["Node.get_parent"]["call"]["ok"] >= 1
    assert m["Node3D.position"]["set"]["ok"] >= 2               # constructor kwarg, assignment, view
    assert m["Node3D.position"]["get"]["ok"] >= 1
    assert m["BoxMesh.size"]["set"]["ok"] >= 1
    assert m["BoxMesh.size"]["get"]["ok"] >= 1
    errors = ledger.snapshot()["errors"]
    assert "call:Node.add_child" in errors

    path = ledger.dump()
    assert path is not None and path.parent == recording
    merged = ledger.merge_dir(recording)
    assert merged["sources"] == 1
    assert merged["members"]["Node.add_child"]["call"] == m["Node.add_child"]["call"]


def test_operations_after_a_failure_are_not_recorded(recording, tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as project:
        a = gd.Node3D(name="A")
        b = gd.Node3D(name="B")
        a.add_child(b)
        ledger.reset()
        with pytest.raises(BatchError):
            with project.batch():
                a.add_child(b)                 # fails: b already has a parent
                b.set_visible(False)           # never runs
    m = _members()
    assert m["Node.add_child"]["call"] == {"failed": 1}
    assert "Node3D.set_visible" not in m


def test_script_members_are_unresolved_not_counted(recording, tmp_path):
    src = "extends Node3D\nvar hp := 3\nfunc hit() -> int:\n\thp -= 1\n\treturn hp\n"
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as project:
        n = gd.Node3D(name="P")
        n.script = project.scripts.create("res://p.gd", src)
        assert n.hit() == 2
        assert n.vars.hp == 2
    snap = ledger.snapshot()
    assert "call:Node3D.hit" in snap["unresolved"]
    assert "get:Node3D.hp" in snap["unresolved"]
    assert not any(k.endswith(".hit") for k in snap["members"])


def test_disabled_ledger_records_nothing(tmp_path):
    saved = ledger._dir
    ledger.disable()
    try:
        before = ledger.snapshot()
        with gd.open_project(tmp_path / "game", create=True, godot=GODOT):
            gd.Node3D(name="X").position = gd.Vector3(1, 0, 0)
        assert ledger.snapshot() == before
    finally:
        ledger._dir = saved


def test_singletons_with_unexposed_engine_classes_get_their_typed_proxy(tmp_path):
    """Found by the first ledger run: NavigationServer2D.get_maps was recorded on Object."""
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as project:
        nav = project.NavigationServer2D
        assert project.session.call(nav, "get_class") == "GodotNavigationServer2D"
        assert type(nav)._godot_class == "NavigationServer2D"
        assert nav.get_maps() == []                    # a generated method, now reachable
        assert type(project.IP)._godot_class == "IP"
        assert "127.0.0.1" in list(project.IP.get_local_addresses())
        assert project.NavigationServer2D is nav
