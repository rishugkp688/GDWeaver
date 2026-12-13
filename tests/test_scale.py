"""Scale (0.6): bulk data paths and the benchmark suite, against the real binary.

The timing numbers themselves are recorded in docs/performance.md, not asserted: a slow CI
machine must not fail the suite. What is asserted is that the fast paths give exactly what the
slow ones give, and that a benchmark run leaves no orphans."""
from __future__ import annotations

import numpy as np
import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver import bench, variant
from gdweaver import geometry as geo
from gdweaver.errors import UnsupportedValue


# --- no engine needed -------------------------------------------------------------------------

def test_wire_matches_the_packed_encoding():
    v = np.array([[0.1, 2.0, -3.5], [1e39, -1e39, 7.0]])
    for name, data in [("PackedVector3Array", v), ("PackedVector2Array", v[:, :2]),
                       ("PackedColorArray", np.c_[v, np.ones(2)]), ("PackedFloat32Array", v.ravel()),
                       ("PackedFloat64Array", v.ravel()), ("PackedInt32Array", np.array([0, -5, 2 ** 31 - 1])),
                       ("PackedInt64Array", np.array([0, -(2 ** 62)]))]:
        w = variant.packed_wire(name, data)
        slow = variant.encode(getattr(gd, name)(data))
        assert variant.encode(w) == slow, name
        assert len(w) == len(getattr(gd, name)(data))
        assert w.to_packed() == variant.decode(slow)
    with pytest.raises(UnsupportedValue, match="32-bit"):
        variant.packed_wire("PackedInt32Array", np.array([2 ** 31]))
    with pytest.raises(UnsupportedValue, match="integers"):
        variant.packed_wire("PackedInt32Array", np.array([0.5]))
    with pytest.raises(UnsupportedValue, match=r"\(n, 3\)"):
        variant.packed_wire("PackedVector3Array", np.zeros((4, 2)))
    with pytest.raises(UnsupportedValue, match="expects PackedVector2Array"):
        variant.coerce(variant.packed_wire("PackedVector3Array", v), "PackedVector2Array")


def test_numpy_decode_matches_the_list_decode():
    for cls, data in [(gd.PackedVector3Array, np.arange(12.0).reshape(4, 3)),
                      (gd.PackedColorArray, np.linspace(0, 1, 8).reshape(2, 4)),
                      (gd.PackedInt32Array, np.array([3, -1, 7])), (gd.PackedFloat64Array, np.array([0.1, 1e300]))]:
        wire = variant.encode(cls(data))
        a = variant.decode(wire, as_numpy=True)
        assert isinstance(a, np.ndarray)
        assert np.array_equal(a, variant.decode(wire).to_numpy())
    nested = variant.decode([variant.encode(gd.PackedInt32Array([1, 2])), "s:x"], as_numpy=True)
    assert isinstance(nested[0], np.ndarray) and nested[1] == "x"


def test_packed_arrays_from_numpy_are_the_same_values():
    a = np.random.default_rng(3).random((50, 3))
    p = gd.PackedVector3Array(a)
    assert p[7] == gd.Vector3(*a[7]) and len(p) == 50
    assert np.array_equal(p.to_numpy(), a.astype(np.float32))      # to_numpy() is float32, as Godot stores it
    assert gd.PackedVector2Array(a[:, :2].ravel())[1] == gd.Vector2(*a[1, :2])


# --- against Godot ----------------------------------------------------------------------------

@needs_godot
def test_bulk_mesh_paths_round_trip_exactly(tmp_path):
    rng = np.random.default_rng(4)
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        h = rng.random((60, 50))
        mesh = geo.heightmap_mesh(h, 0.5, colors=rng.random((60, 50, 3)))
        fast = geo.mesh_arrays(mesh)
        slow = mesh.surface_get_arrays(0)
        assert fast["vertex"].shape == (3000, 3) and fast["vertex"].dtype == np.float32
        assert np.array_equal(fast["vertex"], slow[gd.Mesh.ARRAY_VERTEX].to_numpy().astype(np.float32))
        assert np.array_equal(fast["color"], slow[gd.Mesh.ARRAY_COLOR].to_numpy().astype(np.float32))
        assert np.array_equal(fast["index"], np.asarray(slow[gd.Mesh.ARRAY_INDEX]))
        assert np.allclose(fast["vertex"][:, 1], h.ravel(), atol=1e-6)        # heights, row-major
        # vertices given as float64 arrive rounded to float32, as Godot itself rounds them
        v = np.array([[0.1, 0.2, 0.3], [1, 0, 0], [0, 0, 1]])
        m = geo.array_mesh(v, [0, 1, 2], normals=None, uvs=[[0, 0], [1, 0], [0, 1]])
        back = geo.mesh_arrays(m)
        assert set(back) == {"vertex", "uv", "index"}
        assert np.array_equal(back["vertex"], v.astype(np.float32))
        # MultiMesh and HeightMapShape3D, built from wire arrays, read back the same
        pos = rng.random((300, 3)) * 10
        mm = geo.multimesh(gd.BoxMesh(), pos)
        assert mm.instance_count == 300
        assert np.allclose(geo.fetch_numpy(mm, "buffer").reshape(300, 12)[:, [3, 7, 11]], pos, atol=1e-5)
        shape, _ = geo.heightmap_shape(h, 0.5)
        assert np.array_equal(geo.fetch_numpy(shape, "map_data"), (h / 0.5).ravel().astype(np.float32))
        project.save(mesh, "res://m.res")
        again = project.load("res://m.res", cache="ignore")          # from the file, not the cache
        assert again is not mesh
        assert np.array_equal(geo.mesh_arrays(again)["vertex"], fast["vertex"])
        with project.batch():
            with pytest.raises(RuntimeError, match="outside project.batch"):
                geo.fetch_numpy(mesh, "surface_get_arrays", 0)


@needs_godot
def test_property_checks_still_see_script_and_dynamic_properties(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        n = gd.Node3D(name="N")
        n.script = project.scripts.create("res://s.gd", "extends Node3D\n@export var speed := 1.5\n")
        n.vars.speed = 4.0
        assert n.vars.speed == 4.0
        n.set_meta("tag", 3)
        project.session.set(n, "metadata/tag", 9)
        assert n.get_meta("tag") == 9
        mat = gd.ShaderMaterial(shader=gd.Shader(code="shader_type spatial;\nuniform float k = 1.0;\nvoid fragment(){ALBEDO=vec3(k);}"))
        project.session.set(mat, "shader_parameter/k", 0.25)
        assert mat.get_shader_parameter("k") == 0.25
        with pytest.raises(gd.GDWeaverError, match="no property nope"):
            project.session.set(n, "nope", 1)
        n.free()


@needs_godot
def test_many_objects_created_in_one_batch_bind_to_the_right_nodes(tmp_path):
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        root = gd.Node(name="R")
        with project.batch():
            kids = [gd.Node(name=f"K{i}") for i in range(3000)]
            for k in kids:
                root.add(k)
        assert [k.name for k in kids[::500]] == [f"K{i}" for i in range(0, 3000, 500)]
        assert root.get_child(2999) is kids[2999]
        root.free()


@needs_godot
def test_quick_benchmark_runs_clean():
    r = bench.run(GODOT, scale=0.02, editor=True)
    t = r["tiers"]
    assert set(t) == {"nodes", "properties", "mesh", "multimesh", "objects", "startup"}
    assert t["nodes"]["orphan_nodes_after_free"] == 0 and t["nodes"]["nodes_left_after_free"] == 0
    assert r["orphan_nodes_at_end"] == 0
    assert t["nodes"]["batched"]["requests"] == 1                 # one round trip for the whole tier
    assert t["nodes"]["loaded_children"] == t["nodes"]["count"] + t["nodes"]["one_by_one"]["count"]
    assert t["mesh"]["vertices"] == 63 * 63 and t["multimesh"]["instances"] == 200
    assert t["startup"]["headless_s"] > 0 and t["startup"]["editor_headless_s"] > 0
    assert "| nodes, one batch |" in bench.report(r)


def test_bench_refuses_unknown_tiers_and_bad_scales(capsys):
    from gdweaver import bench
    with pytest.raises(ValueError, match="unknown benchmark tier"):
        bench.run(tiers=["node"])
    with pytest.raises(ValueError, match="positive"):
        bench.run(scale=0)
    with pytest.raises(SystemExit):
        bench.main(["--tier", "node"])
