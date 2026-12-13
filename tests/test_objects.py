"""M1a object model and M1d bound values, against the real Godot binary.

OL-01..OL-07 and VB-01..VB-07 are the design document's acceptance tests; the extra
VB-x tests are the additional bound-vector scenarios from the M1 brief.
"""
from __future__ import annotations

import gc
import threading

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver.errors import (NoActiveSession, NotCommitted, NotInSceneTree, OperationNotExecuted,
                              SessionClosed, StaleObjectError, UnsupportedValue, WrongSession)

pytestmark = needs_godot


@pytest.fixture
def project(tmp_path):
    with gd.open_project(tmp_path / "game", create=True, godot=GODOT) as p:
        yield p


# --- creation, identity, typing --------------------------------------------------------------

def test_constructor_outside_session():
    with pytest.raises(NoActiveSession):
        gd.Node3D()


def test_inheritance_matches_godot():
    assert [c.__name__ for c in gd.MeshInstance3D.__mro__[:6]] == [
        "MeshInstance3D", "GeometryInstance3D", "VisualInstance3D", "Node3D", "Node", "Object"]
    assert gd.Node.ProcessMode.PROCESS_MODE_ALWAYS is gd.Node.PROCESS_MODE_ALWAYS == 3
    assert gd.KEY_SPACE == gd.Key.KEY_SPACE == 32
    with pytest.raises(AttributeError, match="did you mean 'Node3D'"):
        gd.Nod3D  # noqa: B018
    with pytest.raises(AttributeError, match="editor class outside gdweaver's editor bindings"):
        gd.EditorImportPlugin  # noqa: B018
    assert gd.EditorInterface.__name__ == "EditorInterface"     # a bound editor class (0.7)


def test_ol01_identity(project):
    root = gd.Node3D(name="Root")
    a = root.add(gd.Node3D(name="A"))
    assert root.find("A") is a
    assert root.get_child(0) is a
    assert root.get_children()[0] is a
    assert {a: 1}[root.find("A")] == 1


def test_unknown_property_and_type_checks(project):
    with pytest.raises(AttributeError, match="(?i)did you mean 'position'"):
        gd.Node3D(positon=(1, 2, 3))
    n = gd.Node3D()
    with pytest.raises(AttributeError, match="node.vars"):
        n.speed = 3
    with pytest.raises(UnsupportedValue, match="3 components"):
        n.position = (1, 2)
    with pytest.raises(UnsupportedValue, match="Mesh"):
        gd.MeshInstance3D(mesh=gd.Node3D())
    with pytest.raises(TypeError, match="cannot be instantiated"):
        gd.Shape3D()


def test_methods_defaults_keywords_enums(project):
    n = gd.Node3D(name="N")
    assert n.get_process_mode() is gd.Node.PROCESS_MODE_INHERIT
    n.process_mode = gd.Node.PROCESS_MODE_ALWAYS
    assert n.process_mode == 3
    c = gd.Node(name="C")
    n.add_child(c, force_readable_name=True)           # keyword skips nothing
    n.add_child(gd.Node(), internal=gd.Node.INTERNAL_MODE_DISABLED)  # fills the default in between
    assert n.get_child_count() == 2
    with pytest.raises(TypeError, match="no argument 'interal'"):
        n.add_child(gd.Node(), interal=0)
    img = gd.Image.create_empty(4, 4, False, gd.Image.FORMAT_RGBA8)   # static method
    assert isinstance(img, gd.Image) and img.get_width() == 4


def test_not_in_scene_tree(project):
    cam = gd.Camera3D()
    with pytest.raises(NotInSceneTree, match="transform"):
        cam.look_at((0, 0, 0))


# --- lifetimes -------------------------------------------------------------------------------

def test_ol02_game_code_frees_node(project):
    n = gd.Node3D(name="Doomed")
    project.tree.root.add_child(n)
    n.queue_free()                         # game-side free, not the SDK's free()
    project.session.wait_frames(2)
    with pytest.raises(StaleObjectError, match="Node3D was freed"):
        n.get_name()


def test_ol03_resources_released_after_gc(project):
    base = project.orphans()["handles"]
    with project.batch():
        meshes = [gd.BoxMesh() for _ in range(10000)]
    assert all(m.is_valid() for m in meshes)
    assert project.orphans()["handles"] >= base + 10000
    for _ in range(300):
        gd.SphereMesh(radius=0.25)       # immediate mode, dropped at once
    del meshes
    gc.collect()
    project.orphans()                    # the releases ride along with this request
    assert project.orphans()["handles"] <= base + 2


def test_release_queue_does_not_shift_batch_refs(project):
    """Regression: queued releases used to be sent as op 0, shifting every $r index."""
    m = gd.BoxMesh()
    del m
    gc.collect()
    assert project.session._releases
    b = gd.BoxMesh(size=(1, 2, 3))       # new + set($r 0) in the same request as the release
    assert b.size == gd.Vector3(1, 2, 3)


def test_ol04_unparented_nodes_freed_at_close(tmp_path):
    p = gd.open_project(tmp_path / "g", create=True, godot=GODOT).start()
    kept = [gd.Node3D() for _ in range(5)]
    parent = gd.Node()
    parent.add(gd.Node())
    o = p.orphans()
    assert o["created_unparented"] == 6
    p.close()
    assert any("GDWEAVER_BYE freed=6" in l for l in p._s.log), p._s.log[-5:]
    with pytest.raises(SessionClosed):
        kept[0].get_name()


def test_ol05_resource_kept_by_scene_when_proxy_dropped(project):
    mi = gd.MeshInstance3D(mesh=gd.BoxMesh(size=(3, 3, 3)))
    gc.collect()
    project.orphans()
    assert mi.mesh.size == gd.Vector3(3, 3, 3)
    scene = project.new_scene("res://ol05.tscn", root=mi)
    scene.save()
    assert "size = Vector3(3, 3, 3)" in (project.path / "ol05.tscn").read_text()


def test_node_proxy_dropped_node_stays_in_tree(project):
    root = gd.Node3D(name="R")
    root.add(gd.Node3D(name="Child"))
    gc.collect()
    project.orphans()
    assert root.get_child_count() == 1 and root.find("Child").name == "Child"


def test_ol06_closed_and_other_session(tmp_path):
    with gd.open_project(tmp_path / "a", create=True, godot=GODOT):
        a = gd.Node3D()
    with pytest.raises(SessionClosed):
        a.get_name()
    with pytest.raises(SessionClosed):
        a.position.y = 1
    # Two sessions open at once: a proxy from one is refused by the other, before sending.
    import gdweaver.objects as o
    pb = gd.open_project(tmp_path / "b", create=True, godot=GODOT).start()
    pc = gd.open_project(tmp_path / "c", create=True, godot=GODOT).start()
    try:
        other = gd.Node3D()                      # created in pc (the current session)
        tok = o._current.set(pb.session)
        try:
            n = gd.Node3D()
            before = pb.session.conn._next_id
            with pytest.raises(WrongSession):
                n.add_child(other)
            assert pb.session.conn._next_id == before, "a request was sent"
        finally:
            o._current.reset(tok)
    finally:
        pc.close()
        pb.close()
    with pytest.raises(SessionClosed):
        other.get_name()


def test_ol07_threads_share_a_session(project):
    n = gd.Node3D(name="T")
    errors = []

    def work():
        try:
            for i in range(150):
                n.position = (i, 0, 0)
                n.get_name()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=work) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert n.get_name() == "T"


# --- explicit batches ------------------------------------------------------------------------

def test_batch_placeholders_and_deferred_reads(project):
    with project.batch() as b:
        root = gd.Node3D(name="Root")
        box = root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh()), position=(1, 2, 3))
        name = box.get_name()
        with pytest.raises(NotCommitted):
            name.value  # noqa: B018
        n_ops = len(b.ops)
    assert n_ops >= 6 and name.value == "Box"
    assert box.position == gd.Vector3(1, 2, 3)
    assert root.find("Box") is box


def test_batch_failure_never_created_and_not_replayed(project):
    with pytest.raises(gd.BatchError):
        with project.batch() as b:
            ok = gd.Node3D(name="Ok")
            gd.Node3D().call("no_such_method")
            later = gd.Node3D()
    assert ok.get_name() == "Ok"
    with pytest.raises(OperationNotExecuted):
        later.get_name()
    with pytest.raises(gd.BatchStateError):
        b.commit()


# --- bound values (M1d) -----------------------------------------------------------------------

def test_vb01_component_add(project):
    n = gd.Node3D(position=(1, 1, 1))
    n.position.y += 1
    assert n.position == gd.Vector3(1, 2, 1)


def test_vb02_stored_view_writes_back(project):
    n = gd.Node3D()
    p = n.position
    p.y = 2
    assert n.position == gd.Vector3(0, 2, 0)
    assert p.y == 2


def test_vb03_copy_is_detached(project):
    n = gd.Node3D()
    p = n.position.copy()
    assert type(p) is gd.Vector3
    with pytest.raises(gd.ImmutableValue, match="with_y"):
        p.y = 2
    p = p.with_y(2)
    assert n.position == gd.Vector3(0, 0, 0)


def test_vb04_assignment_copies_value(project):
    a, b = gd.Node3D(), gd.Node3D(position=(1, 2, 3))
    a.position = b.position
    b.position.y = 5
    assert a.position == gd.Vector3(1, 2, 3)
    assert b.position == gd.Vector3(1, 5, 3)


def test_vb05_nested_transform(project):
    n = gd.Node3D()
    n.transform.origin.y = 3
    assert n.position == gd.Vector3(0, 3, 0)
    n.transform.basis.x.x = 2.0
    assert n.scale.x == pytest.approx(2.0)
    n.basis.y.y = 3.0
    assert n.scale == gd.Vector3(2, 3, 1)


def test_vb06_write_after_free(project):
    n = gd.Node3D()
    p = n.position
    n.free()
    with pytest.raises(StaleObjectError):
        p.y = 1
    with pytest.raises(StaleObjectError):
        n.position.x  # noqa: B018


def test_vb07_hash_and_equality(project):
    n = gd.Node3D(position=(1, 2, 3))
    with pytest.raises(TypeError):
        {n.position: 1}
    assert n.position == gd.Vector3(1, 2, 3) and gd.Vector3(1, 2, 3) == n.position
    assert n.position != gd.Vector3(0, 0, 0)
    assert {n.position.copy(): 1}[gd.Vector3(1, 2, 3)] == 1
    assert isinstance(n.position, gd.Vector3)


def test_vb_stale_snapshot_never_overwrites_other_components(project):
    box = gd.Node3D()
    p = box.position
    box.position = gd.Vector3(10, 10, 10)
    p.y = 5
    assert box.position == gd.Vector3(10, 5, 10)


def test_vb_multiple_views_and_engine_side_change(project):
    n = gd.Node3D()
    p1, p2 = n.position, n.position
    p1.x = 4
    assert p2.x == 4
    n.set_position(gd.Vector3(7, 8, 9))          # engine-side change through a method
    assert p1 == gd.Vector3(7, 8, 9)
    n.translate(gd.Vector3(1, 0, 0))
    assert p2.x == 8


def test_vb_views_between_nodes_and_math(project):
    a, b = gd.Node3D(position=(1, 0, 0)), gd.Node3D(position=(0, 2, 0))
    a.position = a.position + b.position
    assert a.position == gd.Vector3(1, 2, 0)
    assert a.position.length() == pytest.approx(5 ** 0.5)
    assert list(a.position) == [1, 2, 0]
    assert a.position.with_z(4) == gd.Vector3(1, 2, 4)
    b.position = a.position * 2
    assert b.position == gd.Vector3(2, 4, 0)


def test_vb_other_value_kinds(project):
    s = gd.Sprite2D()
    s.modulate.g = 0.5
    assert s.modulate == gd.Color(1, 0.5, 1, 1)
    s.position.x = 3
    assert s.position == gd.Vector2(3, 0)
    mi = gd.MeshInstance3D()
    mi.custom_aabb.size.x = 2
    assert mi.custom_aabb.size == gd.Vector3(2, 0, 0)
    c = gd.ColorRect()
    c.size.x = 40
    assert c.size.x == 40


def test_vb_inside_batch(project):
    n = gd.Node3D(position=(1, 1, 1))
    with project.batch():
        n.position.y = 5                         # a component write is just a set op
        with pytest.raises(NotCommitted):
            n.position.y += 1                    # needs a read: refused, not guessed
    assert n.position == gd.Vector3(1, 5, 1)


def test_vb_session_closed(tmp_path):
    with gd.open_project(tmp_path / "g", create=True, godot=GODOT):
        n = gd.Node3D()
        p = n.position
    with pytest.raises(SessionClosed):
        p.y = 1
    with pytest.raises(SessionClosed):
        p.copy()


def test_vb_precision_follows_engine(project):
    n = gd.Node3D(position=(0.1, 0.2, 0.3))
    got = n.position.copy()
    assert got != gd.Vector3(0.1, 0.2, 0.3)                   # single-precision build
    assert got.is_equal_approx(gd.Vector3(0.1, 0.2, 0.3))


def test_object_properties_can_be_set_back_to_none(project):
    """Godot reads an emptied object property back as a null Object, not as NIL; the set
    check used to call that a refusal (found in 0.6)."""
    mi = gd.MeshInstance3D(material_override=gd.StandardMaterial3D())
    mi.material_override = None
    assert mi.material_override is None
    cam = gd.Camera3D()
    cam.environment = None                     # already null: setting it again is accepted too
    assert cam.environment is None
    mi.free()
    cam.free()


def test_a_temporary_proxy_used_in_a_batch_stays_valid_until_commit(project):
    """A proxy that only lives inside a batch (a method's return value) used to be garbage
    collected before the commit; its release travelled ahead of the ops (found in 0.6)."""
    s = project.session
    holder = gd.Node(name="Holder")
    s.call(holder, "add_child", gd.Node(name="Kid"))
    with project.batch() as b:
        for _ in range(3):
            ref = b.get(s.call(holder, "get_child", 0), "name")   # the proxy is dropped at once
            gc.collect()
    assert str(ref.value) == "Kid"
    holder.free()
