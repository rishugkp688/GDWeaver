"""M1b generated bindings: engine-free checks (metadata, class factory, defaults, stubs).

The engine-side verification of every generated class (names against ClassDB,
instantiation, property reads) is `python -m gdweaver.verify`; see BINDING_COVERAGE.md.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import gdweaver as gd
from gdweaver import bindings, objects, variant as v
from gdweaver.errors import UnsupportedValue

ROOT = Path(__file__).resolve().parents[1]


def test_metadata_header_and_counts():
    m = bindings.metadata()
    assert f"v{m['version'][0]}_{m['version'][1]}" == bindings.active() and m["precision"] == "single"
    runtime = [n for n, c in m["classes"].items() if c["api"] != "editor"]
    assert len(runtime) > {"v4_5": 890, "v4_6": 940, "v4_7": 950, "v4_8": 980}[bindings.active()]   # 893/944/954/985
    assert "EditorInterface" in m["classes"] and m["classes"]["EditorInterface"]["api"] == "editor"


def test_variant_type_and_operator_constants():
    """GDScript's global TYPE_* and OP_* (Variant.Type / Variant.Operator, from Godot's own
    dump) are module constants, as other global enum members are. The tile lab stores
    TYPE_STRING in a TileSet and checks Godot reads it back as a String layer."""
    m = bindings.metadata()
    dotted = {n: dict(v) for n, _, v in m["global_enums"] if "." in n}
    assert set(dotted) == {"Variant.Type", "Variant.Operator"}
    for values in dotted.values():
        for k, v in values.items():
            assert getattr(gd, k) == v, k
    assert (gd.TYPE_NIL, gd.TYPE_STRING, gd.TYPE_MAX, gd.OP_ADD) == (0, 4, 39, 6)
    with pytest.raises(AttributeError):
        gd.TYPE_STRNG


def test_import_is_lazy_and_fast():
    code = "import time; t=time.perf_counter(); import gdweaver; print(time.perf_counter()-t)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert float(out.stdout) < 0.5
    code = "import gdweaver, gdweaver.objects as o; print(len(o._CLASSES))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "0", "classes must be built on first use"


def test_class_factory_members():
    mi = gd.MeshInstance3D
    assert isinstance(mi.__dict__["mesh"], objects.PropDesc) and mi.__dict__["mesh"].type == "Mesh"
    assert gd.Node3D.__dict__["position"].type == "Vector3"
    assert gd.Node.__dict__["process_mode"].type == "enum::Node.ProcessMode"
    assert isinstance(gd.Area2D.__dict__["body_entered"], objects.SignalDesc)
    assert "add_child" in gd.Node.__dict__ and "_ready" not in gd.Node.__dict__   # virtuals skipped
    assert gd.Node.add_child.__doc__.startswith("Node.add_child(node: Node, force_readable_name: bool = false")
    assert issubclass(gd.Node.ProcessMode, int)
    assert gd.Image.create_empty.__qualname__ == "Image.create_empty"          # static
    assert gd.BaseMaterial3D.Transparency.TRANSPARENCY_ALPHA == 1
    assert gd.Key.KEY_A == 65 and gd.MouseButton.MOUSE_BUTTON_LEFT == 1
    assert gd.Object.CONNECT_PERSIST == 2


@pytest.mark.parametrize("text, value", [
    ("0", 0), ("-1", -1), ("1.5", 1.5), ("true", True), ("null", None), ('""', ""),
    ('&"idle"', v.StringName("idle")), ('NodePath("")', v.NodePath("")),
    ("Vector3(0, 1, 0)", v.Vector3(0, 1, 0)), ("Color(1, 1, 1, 1)", v.Color(1, 1, 1, 1)),
    ("Vector2i(0, 0)", v.Vector2i(0, 0)), ("[]", []), ("{}", {}),
    ("Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)", v.Transform3D()),
    ("PackedStringArray()", v.PackedStringArray()),
    ("Array[StringName]([])", v.TypedArray([], of="StringName")),
])
def test_parse_default(text, value):
    got = objects.parse_default(text)
    assert got == value and type(got) is type(value)


def test_every_default_in_the_dump_parses_or_is_reported():
    unparsed = set()
    for c in bindings.metadata()["classes"].values():
        for _, args, _, _ in c["m"]:
            for _, _, d in args:
                if d is None:
                    continue
                try:
                    objects.parse_default(d)
                except ValueError:
                    unparsed.add(d.split("(")[0])
    # Only these need explicit arguments when a later argument is passed by keyword.
    assert unparsed <= {"Callable", "RID", "Rect2", "Rect2i", "Projection", "Basis", "Dictionary",
                        "PackedByteArray", "PackedVector2Array", "PackedInt32Array", "Array",
                        "PackedColorArray", "PackedFloat32Array", "PackedInt64Array"}, unparsed


def test_coercion():
    c = objects.coerce
    assert c((1, 2, 3), "Vector3", "x") == v.Vector3(1, 2, 3)
    assert c("#ff0000", "Color", "x") == v.Color(1, 0, 0, 1)
    assert c(1, "float", "x") == 1.0 and type(c(1, "float", "x")) is float
    assert c(3, "enum::Node.ProcessMode", "x") == 3
    with pytest.raises(UnsupportedValue):
        c("x", "enum::Node.ProcessMode", "x")
    with pytest.raises(UnsupportedValue, match="expects a Mesh object"):
        c("box", "Mesh", "x")
    t = c([1, 2], "typedarray::int", "x")
    assert isinstance(t, v.TypedArray) and t.of == v.TypeDesc(2)


def test_stubs_parse_and_have_helpers():
    import ast
    text = (bindings.HERE / "v4_6.pyi").read_text()
    ast.parse(text)
    assert "def add(self, child: _T" in text and "def make_material_unique" in text


@pytest.mark.skipif(shutil.which("mypy") is None and subprocess.run(
    [sys.executable, "-m", "mypy", "--version"], capture_output=True).returncode != 0,
    reason="mypy not installed (pip install mypy)")
def test_bg04_stubs_type_check(tmp_path):
    good = tmp_path / "good.py"
    good.write_text(textwrap.dedent('''
        import gdweaver as gd
        with gd.open_project("g", create=True) as project:
            scene = project.new_scene("res://main.tscn", root=gd.Node3D(name="Main"))
            box = scene.root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), position=(0, 1, 0)))
            box.position += gd.Vector3(0, 1, 0)
            cam = scene.root.find("Cam", gd.Camera3D)
            fov: float = cam.fov
            mode: gd.Node.ProcessMode = box.process_mode
            kind: int = gd.TYPE_STRING
            scene.save()
    '''))
    bad = tmp_path / "bad.py"
    bad.write_text(textwrap.dedent('''
        import gdweaver as gd
        a = gd.Node3D(positon=(1, 2, 3))
        b = gd.MeshInstance3D(mesh=gd.Node3D())
        c: gd.Camera3D = gd.Node3D()
    '''))
    cmd = [sys.executable, "-m", "mypy", "--no-incremental", "--follow-imports=silent",
           "--cache-dir", str(tmp_path / ".mypy")]
    r = subprocess.run(cmd + [str(good)], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout
    r = subprocess.run(cmd + [str(bad)], capture_output=True, text=True, cwd=ROOT)
    assert r.stdout.count("error:") == 3, r.stdout
