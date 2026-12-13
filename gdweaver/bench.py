"""Scale and performance benchmarks: how GDWeaver behaves at sizes real projects reach.

    python -m gdweaver.bench [--godot PATH] [--scale 1.0] [--json out.json] [--render] [--editor]

Each tier builds something of a fixed size in a fresh project and measures wall time, the
traffic over the bridge, peak memory on both sides and orphaned nodes after cleanup:

    nodes       1,000 scene nodes (one by one, then in one batch), saved as a scene
    properties  10,000 property writes and 10,000 reads, batched
    mesh        an ArrayMesh with 200,000 vertices from numpy, saved as .res
    multimesh   10,000 MultiMesh instances in one buffer, saved as .res
    objects     Python memory held per live object proxy
    startup     time to a usable session: headless runtime, render runtime, headless editor

--scale multiplies every size (0.1 for a quick check). The numbers are this machine's: they
are for comparing versions and spotting regressions, not promises.
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import json
import os
import platform
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any, Iterator

__all__ = ["run", "TIERS"]

TIER_NAMES = ("nodes", "properties", "mesh", "multimesh", "objects", "startup")
TIERS = {"nodes": 1000, "properties": 10000, "mesh_vertices": 200000, "multimesh": 10000, "objects": 10000}


def _vm_hwm_kib(pid: int) -> int | None:
    """Peak resident memory of a process in KiB (Linux /proc), None elsewhere."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


def _rss_kib(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


class _Meter:
    """Wall time and bridge traffic for one measured step."""

    def __init__(self, project: Any) -> None:
        self.p = project

    @contextlib.contextmanager
    def __call__(self, out: dict, key: str) -> Iterator[None]:
        st = self.p.session.conn.stats
        before = dict(st)
        t = time.perf_counter()
        yield
        dt = time.perf_counter() - t
        out[key] = {
            "seconds": round(dt, 4),
            "requests": st["requests"] - before["requests"],
            "sent_kib": round((st["sent"] - before["sent"]) / 1024, 1),
            "received_kib": round((st["received"] - before["received"]) / 1024, 1),
            "json_s": round((st["encode_s"] - before["encode_s"]) + (st["decode_s"] - before["decode_s"]), 4),
        }


def _monitor(project: Any, name: str) -> int:
    gd = _gd()
    return int(project.Performance.get_monitor(getattr(gd.Performance, name)))


def _gd() -> Any:
    import gdweaver
    return gdweaver


def _tier_nodes(project: Any, n: int, meter: _Meter) -> dict:
    gd = _gd()
    out: dict = {"count": n}
    nodes_before = _monitor(project, "OBJECT_NODE_COUNT")
    root = gd.Node3D(name="Root")
    one = max(1, n // 10)
    with meter(out, "one_by_one"):
        for i in range(one):
            root.add(gd.Node3D(name=f"Single{i}", position=(i, 0, 0)))
    out["one_by_one"]["count"] = one
    out["one_by_one"]["per_node_ms"] = round(out["one_by_one"]["seconds"] * 1000 / one, 3)
    with meter(out, "batched"):
        with project.batch():
            for i in range(n):
                root.add(gd.Node3D(name=f"N{i}", position=(i, 0, 0)))
    out["batched"]["per_node_ms"] = round(out["batched"]["seconds"] * 1000 / n, 3)
    with meter(out, "save"):
        project.new_scene("res://bench_nodes.tscn", root).save()
    out["scene_kib"] = round((Path(project.path) / "bench_nodes.tscn").stat().st_size / 1024, 1)
    with meter(out, "load"):
        inst = project.load("res://bench_nodes.tscn").instantiate()
    out["loaded_children"] = len(inst.get_children())
    inst.free()
    root.free()
    gc.collect()
    out["orphan_nodes_after_free"] = _monitor(project, "OBJECT_ORPHAN_NODE_COUNT")
    out["nodes_left_after_free"] = _monitor(project, "OBJECT_NODE_COUNT") - nodes_before
    return out


def _tier_properties(project: Any, n: int, meter: _Meter) -> dict:
    gd = _gd()
    out: dict = {"count": n}
    holder = gd.Node3D(name="Holder")
    per = 100
    with project.batch():
        kids = [gd.Node3D(name=f"K{i}") for i in range(max(1, n // per))]
        for k in kids:
            holder.add(k)
    with meter(out, "writes"):
        with project.batch():
            for i in range(n):
                k = kids[i % len(kids)]
                k.position = gd.Vector3(i, 0, 0)
    with meter(out, "reads"):
        with project.batch() as b:
            reads = [b.get(kids[i % len(kids)], "position") for i in range(n)]
    assert reads[-1].value.x == float(n - 1)
    one = max(1, n // 100)
    with meter(out, "unbatched_writes"):
        for i in range(one):
            kids[0].visible = bool(i % 2)
    out["unbatched_writes"]["count"] = one
    for key in ("writes", "reads"):
        out[key]["per_op_us"] = round(out[key]["seconds"] * 1e6 / n, 2)
    out["unbatched_writes"]["per_op_us"] = round(out["unbatched_writes"]["seconds"] * 1e6 / one, 2)
    holder.free()
    return out


def _tier_mesh(project: Any, n: int, meter: _Meter) -> dict:
    import numpy as np
    gd = _gd()
    from gdweaver import geometry
    side = max(2, int(round(n ** 0.5)))
    out: dict = {"vertices": side * side, "triangles": 2 * (side - 1) ** 2}
    rng = np.random.default_rng(1)
    heights = rng.random((side, side)).cumsum(axis=0) * 0.01
    with meter(out, "build"):
        mesh = geometry.heightmap_mesh(heights, 0.5)
    with meter(out, "save"):
        project.save(mesh, "res://bench_mesh.res")
    out["file_kib"] = round((Path(project.path) / "bench_mesh.res").stat().st_size / 1024, 1)
    with meter(out, "read_back"):
        arrays = mesh.surface_get_arrays(0)
    assert len(arrays[gd.Mesh.ARRAY_VERTEX]) == side * side
    del arrays
    with meter(out, "read_numpy"):
        fast = geometry.mesh_arrays(mesh)
    assert fast["vertex"].shape == (side * side, 3)
    out["throughput_mib_s"] = round((out["build"]["sent_kib"] / 1024) / max(out["build"]["seconds"], 1e-9), 1)
    return out


def _tier_multimesh(project: Any, n: int, meter: _Meter) -> dict:
    import numpy as np
    gd = _gd()
    from gdweaver import geometry
    out: dict = {"instances": n}
    rng = np.random.default_rng(2)
    pos = rng.random((n, 3)) * 100
    with meter(out, "build"):
        mm = geometry.multimesh(gd.BoxMesh(), pos, colors=rng.random((n, 3)))
    assert mm.instance_count == n
    with meter(out, "save"):
        project.save(mm, "res://bench_multimesh.res")
    out["file_kib"] = round((Path(project.path) / "bench_multimesh.res").stat().st_size / 1024, 1)
    return out


def _tier_objects(project: Any, n: int, meter: _Meter) -> dict:
    gd = _gd()
    out: dict = {"count": n}
    holder = gd.Node(name="Holder")
    with project.batch():
        for i in range(n):
            holder.add(gd.Node(name=f"O{i}"))
    gc.collect()
    tracemalloc.start()
    base = tracemalloc.get_traced_memory()[0]
    with meter(out, "fetch"):
        kids = holder.get_children()
    held = tracemalloc.get_traced_memory()[0] - base
    tracemalloc.stop()
    out["python_bytes_per_proxy"] = round(held / max(1, len(kids)))
    del kids
    gc.collect()
    holder.free()
    return out


def _startup(godot: str | None, render: bool, editor: bool) -> dict:
    gd = _gd()
    out: dict = {}
    with tempfile.TemporaryDirectory(prefix="gdweaver-bench-") as tmp:
        path = Path(tmp) / "p"
        gd.create_project(path, godot=godot)
        with gd.open_project(path, godot=godot):           # first open imports / makes .godot
            pass
        t = time.perf_counter()
        with gd.open_project(path, godot=godot):
            out["headless_s"] = round(time.perf_counter() - t, 3)
        if render:
            t = time.perf_counter()
            with gd.open_project(path, godot=godot, render=True):
                out["render_s"] = round(time.perf_counter() - t, 3)
        if editor:
            t = time.perf_counter()
            with gd.open_editor(path, godot=godot):
                out["editor_headless_s"] = round(time.perf_counter() - t, 3)
    return out


def run(godot: str | None = None, scale: float = 1.0, *, render: bool = False,
        editor: bool = False, tiers: list[str] | None = None) -> dict:
    """Run the benchmark tiers and return the results as a dict (see the module docstring)."""
    gd = _gd()
    if not scale > 0:
        raise ValueError(f"scale must be positive, got {scale}")
    unknown = sorted(set(tiers or []) - set(TIER_NAMES))
    if unknown:
        raise ValueError(f"unknown benchmark tier(s) {unknown}; the tiers are {list(TIER_NAMES)}")
    sizes = {k: max(2, int(v * scale)) for k, v in TIERS.items()}
    want = tiers or list(TIER_NAMES)
    result: dict = {
        "gdweaver": gd.__version__, "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}", "scale": scale, "tiers": {},
    }
    t_all = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="gdweaver-bench-") as tmp:
        path = Path(tmp) / "bench"
        gd.create_project(path, godot=godot)
        with gd.open_project(path, godot=godot) as project:
            result["godot"] = ".".join(map(str, project.session.engine_version))
            meter = _Meter(project)
            pid = project.session.process.pid if project.session.process is not None else None
            steps = {
                "nodes": lambda: _tier_nodes(project, sizes["nodes"], meter),
                "properties": lambda: _tier_properties(project, sizes["properties"], meter),
                "mesh": lambda: _tier_mesh(project, sizes["mesh_vertices"], meter),
                "multimesh": lambda: _tier_multimesh(project, sizes["multimesh"], meter),
                "objects": lambda: _tier_objects(project, sizes["objects"], meter),
            }
            for name in want:
                if name not in steps:
                    continue
                result["tiers"][name] = steps[name]()
            if pid is not None:
                result["godot_peak_rss_mib"] = round((_vm_hwm_kib(pid) or 0) / 1024, 1) or None
                result["godot_rss_mib"] = round((_rss_kib(pid) or 0) / 1024, 1) or None
            result["orphan_nodes_at_end"] = _monitor(project, "OBJECT_ORPHAN_NODE_COUNT")
    if "startup" in want:
        result["tiers"]["startup"] = _startup(godot, render, editor)
    result["total_s"] = round(time.perf_counter() - t_all, 2)
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["python_peak_rss_mib"] = round(r / 1024 / (1024 if sys.platform == "darwin" else 1), 1)
    except ImportError:  # pragma: no cover  (Windows)
        pass
    return result


def report(r: dict) -> str:
    """The results as a Markdown table."""
    t = r["tiers"]
    L = [f"GDWeaver {r['gdweaver']}, Godot {r.get('godot', '?')}, Python {r['python']}, {r['machine']}, scale {r['scale']}",
         "", "| Step | Size | Time | Per item | Requests | Sent | Received |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]

    def row(step: str, size: Any, m: dict, per: str = "") -> None:
        L.append(f"| {step} | {size} | {m['seconds']:.3f} s | {per} | {m['requests']} | "
                 f"{m['sent_kib']:,.0f} KiB | {m['received_kib']:,.0f} KiB |")
    if "nodes" in t:
        n = t["nodes"]
        row("nodes, one by one", n["one_by_one"]["count"], n["one_by_one"], f"{n['one_by_one']['per_node_ms']} ms")
        row("nodes, one batch", n["count"], n["batched"], f"{n['batched']['per_node_ms']} ms")
        row("save scene", f"{n['scene_kib']} KiB", n["save"])
        row("load + instantiate", n["loaded_children"], n["load"])
    if "properties" in t:
        p = t["properties"]
        row("property writes, batched", p["count"], p["writes"], f"{p['writes']['per_op_us']} µs")
        row("property reads, batched", p["count"], p["reads"], f"{p['reads']['per_op_us']} µs")
        row("property writes, one by one", p["unbatched_writes"]["count"], p["unbatched_writes"],
            f"{p['unbatched_writes']['per_op_us']} µs")
    if "mesh" in t:
        m = t["mesh"]
        row("ArrayMesh from numpy", f"{m['vertices']:,} vertices", m["build"], f"{m['throughput_mib_s']} MiB/s")
        row("save mesh .res", f"{m['file_kib']:,} KiB", m["save"])
        row("read surface back, packed lists", m["vertices"], m["read_back"])
        row("read surface back, numpy (mesh_arrays)", m["vertices"], m["read_numpy"])
    if "multimesh" in t:
        m = t["multimesh"]
        row("MultiMesh from numpy", f"{m['instances']:,} instances", m["build"])
        row("save MultiMesh .res", f"{m['file_kib']:,} KiB", m["save"])
    if "objects" in t:
        o = t["objects"]
        row("fetch object proxies", o["count"], o["fetch"], f"{o['python_bytes_per_proxy']} B each")
    L.append("")
    if "nodes" in t:
        L.append(f"Orphan nodes after freeing the node tier: {t['nodes']['orphan_nodes_after_free']}; "
                 f"nodes left: {t['nodes']['nodes_left_after_free']}. At the end: {r.get('orphan_nodes_at_end')}.")
    if r.get("godot_peak_rss_mib"):
        L.append(f"Godot peak RSS {r['godot_peak_rss_mib']} MiB; Python peak RSS {r.get('python_peak_rss_mib')} MiB.")
    if "startup" in t:
        L.append("Startup: " + ", ".join(f"{k.removesuffix('_s')} {v} s" for k, v in t["startup"].items()) + ".")
    L.append(f"Total {r['total_s']} s.")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gdweaver.bench", description=__doc__.split("\n\n")[0])
    ap.add_argument("--godot", default=os.environ.get("GODOT_BIN"))
    ap.add_argument("--scale", type=float, default=1.0, help="multiply every size (0.1 for a quick run)")
    ap.add_argument("--render", action="store_true", help="also time a render session's startup (needs a display)")
    ap.add_argument("--editor", action="store_true", help="also time a headless editor's startup")
    ap.add_argument("--tier", action="append", choices=list(TIER_NAMES),
                    help="run only these tiers (repeatable)")
    ap.add_argument("--json", type=Path, help="also write the results to this JSON file")
    a = ap.parse_args(argv)
    if not a.scale > 0:
        ap.error(f"--scale must be positive, got {a.scale}")
    r = run(a.godot, a.scale, render=a.render, editor=a.editor, tiers=a.tier)
    print(report(r))
    if a.json:
        a.json.write_text(json.dumps(r, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
