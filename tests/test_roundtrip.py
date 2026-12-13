"""Property write round trip in the verifier (godot_sdk.roundtrip, verify._write_roundtrip):
test-value choice and comparison without the engine, then outcomes against the real binary."""
from __future__ import annotations

import json
import warnings

import pytest

from conftest import needs_godot
from godot_sdk import bindings, ledger, roundtrip as rt, variant as v, verify
from godot_sdk.project import create_project


# --- test values (no engine) ------------------------------------------------------------

def test_numbers_respect_range_enum_flags_and_layers():
    H = rt
    assert rt.number("float", 1.0, H.H_RANGE, "0,1,0.01") == pytest.approx(0.99)  # 1.01 is out of range
    assert rt.number("float", 0.0, H.H_RANGE, "0,100") == 0.5
    assert rt.number("float", 0.0, H.H_RANGE, "0,1") == 0.25
    assert rt.number("float", 0.0, H.H_RANGE, "0,1,0.001,or_greater") == 0.001
    assert rt.number("float", float("inf"), 0, "") == 0.5
    assert rt.number("int", 3, H.H_RANGE, "1,1000000") == 4         # near, not mid-range
    assert rt.number("int", 0, H.H_ENUM, "Off,On,Auto:5") == 1
    assert rt.number("int", 1, H.H_ENUM, "Off,On,Auto:5") == 0
    with pytest.raises(rt.NoValue):
        rt.number("int", 5, H.H_ENUM, "A:5")
    assert rt.number("int", 1, H.H_FLAGS, "A:1,B:2") == 0          # toggles a bit
    assert rt.number("int", 1, 10, "") == 3                        # layers: toggle bit 2
    assert rt.number("int", 7, 0, "") == 8
    with pytest.raises(rt.NoValue):
        rt.number("int", 0, H.H_RANGE, "0,0")


def test_builtin_values_differ_from_current():
    for t in ("bool", "String", "StringName", "NodePath", "Vector2", "Vector2i", "Vector3", "Vector3i",
              "Vector4", "Vector4i", "Color", "Rect2", "Rect2i", "AABB", "Plane", "Quaternion",
              "Basis", "Transform2D", "Transform3D", "PackedVector3Array", "typedarray::String"):
        a = rt.builtin(t, None)
        assert not rt.same(rt.builtin(t, a), a), t
    assert isinstance(rt.builtin("NodePath", ""), v.NodePath)
    assert rt.builtin("typedarray::int", None).of == v.type_desc("int")
    for t in ("RID", "Array", "Dictionary", "Callable", "typedarray::RID", "typeddictionary::int;String"):
        with pytest.raises(rt.NoValue):
            rt.builtin(t, None)


def test_resource_class_picks_a_concrete_subclass():
    classes = bindings.metadata(bindings.DEFAULT)["classes"]
    assert rt.resource_class("Mesh", classes) != "Mesh"            # Mesh needs virtual overrides
    tex = rt.resource_class("Texture2D,-AnimatedTexture,-AtlasTexture,-CameraTexture,-CanvasTexture,"
                            "-MeshTexture,-Texture2DRD,-ViewportTexture", classes)
    assert tex not in ("AnimatedTexture", "AtlasTexture", "Texture2D")
    assert rt.resource_class("Curve", classes) == "Curve"
    with pytest.raises(rt.NoValue):
        rt.resource_class("Node", classes)


def test_same_and_classify():
    assert rt.same(0.1, 0.10000000149011612)                        # float32 rounding of 0.1
    assert not rt.same(0.1, 0.1001)
    assert not rt.same(True, 1)
    assert rt.same(v.Vector3(0.1, 0, 0), v.Vector3(0.10000000149011612, 0, 0))
    assert rt.same("a", v.StringName("a"))
    assert rt.same(v.Handle(5, "Curve"), v.Handle(5))
    assert not rt.same(v.Handle(5), v.Handle(6))
    assert rt.classify(2, 1, 2) == "match"
    assert rt.classify(2, 1, 1) == "unchanged"
    assert rt.classify(2, 1, 3) == "adjusted"


# --- against the engine -----------------------------------------------------------------

@pytest.fixture(scope="module")
def results(tmp_path_factory):
    meta = bindings.metadata(bindings.DEFAULT)
    proj = create_project(tmp_path_factory.mktemp("rt") / "p")
    # The sweep is the verifier's, not calls the tests make: keep it out of the usage ledger.
    with warnings.catch_warnings(), ledger.paused():
        warnings.simplefilter("ignore")
        return verify._instantiate(None, proj, meta, ["Node3D", "Sprite2D", "Label", "AudioStreamPlayer",
                                                       "MeshInstance3D", "Curve"], lambda *_: None)


@needs_godot
def test_plain_properties_match(results):
    w = results["Node3D"]["writes"]
    for p in ("position", "rotation", "scale", "transform", "visible", "rotation_edit_mode", "top_level"):
        assert w[p][0] == "match", (p, w[p])
    assert all(o[0] == "match" for o in results["Curve"]["writes"].values()), results["Curve"]["writes"]


@needs_godot
def test_resource_properties_hold_the_same_object(results):
    w = results["MeshInstance3D"]["writes"]
    for p in ("mesh", "skin", "material_override"):
        assert w[p][0] == "match", (p, w[p])


@needs_godot
def test_engine_refusals_are_reported_not_hidden(results):
    s = results["Sprite2D"]["writes"]
    assert s["frame"][0] == "error" and "out of bounds" in s["frame"][1]   # one frame only
    a = results["AudioStreamPlayer"]["writes"]
    assert a["playing"][0] == "unchanged"         # not in a tree: playing stays false
    assert a["bus"][0] == "unchanged"             # unknown bus name falls back to Master
    lbl = results["Label"]["writes"]
    assert lbl["size"][0] == "adjusted"           # clamped to the minimum size
    assert lbl["text"][0] == "match"


@needs_godot
def test_tree_only_and_node_references_are_skipped_with_reasons(results):
    w = results["Node3D"]["writes"]
    assert w["global_position"][0] == "skipped" and "read failed" in w["global_position"][1]
    assert w["owner"][0] == "skipped"
    # a failed restore does not hide a good round trip: Node.name cannot go back to ""
    assert w["name"][0] == "match" and "restoring" in w["name"][1]


@needs_godot
def test_props_of_an_object_without_a_property_list_fails_fast(tmp_path):
    """JavaObject (outside Android) returns null from get_property_list(); the bridge used to
    stop mid-batch and never reply, so the caller waited for its timeout."""
    import time
    from godot_sdk.errors import BatchError
    from godot_sdk.runtime import launch
    s = launch(create_project(tmp_path / "p"))
    try:
        obj = s.new("JavaObject")
        t0 = time.monotonic()
        with pytest.raises(BatchError, match="get_property_list"):
            s._one("props", obj)
        assert time.monotonic() - t0 < 5
        assert s.ping()          # the session is still usable
    finally:
        s.close()


def test_generator_corrects_property_types_that_disagree_with_their_accessors():
    """Godot 4.6 declares XRPose.transform as String and bounds_size as int; the bindings
    take the accessors' types, and harmless differences (String/StringName) are kept."""
    from godot_sdk.generate import _same_kind
    classes = bindings.metadata(bindings.DEFAULT)["classes"]
    types = lambda n: {p[0]: p[1] for p in classes[n]["pr"]}  # noqa: E731
    assert types("XRPose")["transform"] == "Transform3D"
    assert types("XRPose")["linear_velocity"] == "Vector3"
    assert types("OpenXRMarkerTracker")["bounds_size"] == "Vector2"
    assert types("RenderSceneBuffersConfiguration")["fsr_sharpness"] == "float"
    assert types("Control")["theme_type_variation"] == "String"      # declared String, getter StringName
    assert _same_kind("String", "StringName", classes)
    assert _same_kind("int", "enum::Node.ProcessMode", classes)
    assert _same_kind("Array", "typedarray::NodePath", classes)
    assert _same_kind("Texture2D,-AtlasTexture", "Texture2D", classes)
    assert not _same_kind("String", "Transform3D", classes)
    assert not _same_kind("OpenXRAction", "Array", classes)
    fixed = json.loads((bindings.HERE / f"{bindings.DEFAULT}.report.json").read_text())["property_type_fixed"]
    assert "XRPose.transform: String -> Transform3D" in fixed


@needs_godot
def test_corrected_property_types_accept_engine_values(tmp_path):
    import godot_sdk as gd
    with gd.open_project(create_project(tmp_path / "p")) as project:  # noqa: F841
        pose = gd.XRPose()
        pose.transform = gd.Transform3D(gd.Basis(), gd.Vector3(1, 2, 3))
        assert pose.transform.origin == gd.Vector3(1, 2, 3)
        pose.linear_velocity = gd.Vector3(0, 1, 0)
        assert pose.linear_velocity == gd.Vector3(0, 1, 0)
        cfg = gd.RenderSceneBuffersConfiguration()
        cfg.fsr_sharpness = 0.5
        assert cfg.fsr_sharpness == 0.5
