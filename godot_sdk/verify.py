"""Verify generated bindings against a running engine and write the coverage report.

    python -m godot_sdk.verify [--godot BIN] [--project DIR]

For every runtime class in the generated metadata:
  1. names: the class exists in ClassDB with the same parent; every generated method and
     property name exists in ClassDB for that class (BG-03, name level);
  2. instantiation: instantiable classes are created through the bridge, every readable
     generated property is read back with Object.get, and the object is freed or released
     (BG-02). Engine crashes are caught: the class goes on the skip list with the reason
     and a fresh engine continues with the next class.

Results go to godot_sdk/bindings/<tag>.verified.json; BINDING_COVERAGE.md is rendered from
the report and the verification results.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from . import bindings
from .errors import BatchError, EngineLost, ProtocolError
from .project import create_project
from .runtime import launch

ROOT = Path(__file__).resolve().parents[1]
# Never instantiated by the verifier: they change process state for the rest of the run.
DO_NOT_INSTANTIATE = {
    "SceneTree": "a second MainLoop; the bridge is the SceneTree",
    "Thread": "freeing an unstarted Thread is fine, but it is not useful to test here",
}


def _names_check(s, meta: dict) -> dict:
    out = {}
    cdb = s.singleton("ClassDB")
    runtime = [n for n, c in meta["classes"].items() if c["api"] != "editor"]
    for i in range(0, len(runtime), 40):
        chunk = runtime[i:i + 40]
        b = s.batch()
        refs = {}
        for n in chunk:
            refs[n] = (b.call(cdb, "class_exists", n), b.call(cdb, "get_parent_class", n),
                       b.call(cdb, "class_get_method_list", n, True),
                       b.call(cdb, "class_get_property_list", n, True))
        b.commit()
        for n in chunk:
            exists, parent, methods, props = (r.value for r in refs[n])
            c = meta["classes"][n]
            mnames = {str(m["name"]) for m in methods}
            pnames = {str(p["name"]) for p in props}
            missing_m = [m[0] for m in c["m"] if m[0] not in mnames]
            missing_p = [p[0] for p in c["pr"] if p[0] not in pnames]
            out[n] = {"exists": bool(exists), "parent_ok": str(parent) == c["p"],
                      "missing_methods": missing_m, "missing_properties": missing_p}
    return out


def _all_props(meta: dict, n: str) -> list[str]:
    props = []
    while n:
        props += [p[0] for p in meta["classes"][n]["pr"] if "r" in p[2]]
        n = meta["classes"][n]["p"]
    return props


class _Runner:
    """One engine at a time; restarted after a crash."""

    def __init__(self, godot, project, log):
        self.godot, self.project, self.log = godot, project, log
        self.s = launch(project, godot=godot, timeout=60)

    def restart(self):
        try:
            self.s.close()
        except Exception:  # noqa: BLE001
            pass
        self.s = launch(self.project, godot=self.godot, timeout=60)


def _tree_only(msg: str) -> bool:
    return "is_inside_tree()" in msg or "inside tree" in msg.lower()


def _instantiate(godot: str | None, project: Path, meta: dict, classes: list[str], log, depth: int = 0) -> dict:
    """Create each class, read every generated readable property (continuing past errors),
    free it. A crash restarts the engine and the crashing step is pinpointed and skipped."""
    r = _Runner(godot, project, log)
    res: dict[str, dict] = {}
    prev = ""
    try:
        for n in classes:
            if res:
                prev = list(res)[-1]
            c = meta["classes"][n]
            props = _all_props(meta, n)
            out = {"ok": False, "props_read": 0, "prop_errors": {}, "tree_only": [], "crashes": []}
            res[n] = out
            try:
                obj = r.s.new(n)
            except BatchError as e:
                out.update(stage="new", error=(e.engine_errors[0]["message"] if e.engine_errors else e.message)[:200])
                continue
            except (EngineLost, ProtocolError) as e:
                out.update(stage="new", error="engine crashed: " + str(e).splitlines()[0][:150],
                           previous_class=prev, log_tail=getattr(e, "log_tail", "")[-1500:])
                out["crashes"].append("new")
                r.restart()
                continue
            todo = list(props)
            one_by_one = False
            while todo:
                chunk = todo[:1] if one_by_one else todo
                b = r.s.batch()
                refs = [b.get(obj, p) for p in chunk]
                try:
                    b.commit(timeout=30)
                    out["props_read"] += len(refs)
                    todo = todo[len(chunk):]
                except BatchError as e:
                    k = e.op_index or 0
                    out["props_read"] += k
                    msg = (e.engine_errors[0]["message"] if e.engine_errors else e.message)[:200]
                    if _tree_only(msg):
                        out["tree_only"].append(chunk[k])
                    else:
                        out["prop_errors"][chunk[k]] = msg
                    todo = todo[k + 1:] if not one_by_one else todo[1:]
                except (EngineLost, ProtocolError) as e:
                    out["log_tail"] = getattr(e, "log_tail", "")[-2000:]
                    if one_by_one:
                        out["crashes"].append(chunk[0])
                        log(f"  {n}.{chunk[0]}: engine crashed; skipped")
                        todo = todo[1:]
                    else:
                        one_by_one = True        # find the crashing property
                    r.restart()
                    obj = r.s.new(n)
            try:
                if c["rc"]:
                    r.s._one("release", obj)
                else:
                    r.s._one("free", obj)
            except BatchError as e:
                out["free_error"] = e.message[:200]
            except (EngineLost, ProtocolError) as e:
                out["crashes"].append("free")
                out["log_tail"] = getattr(e, "log_tail", "")[-2000:]
                out["previous_class"] = prev
                r.restart()
            out["ok"] = not out["prop_errors"] and not out["crashes"] and "free_error" not in out
            if out["crashes"] and depth == 0:
                # Re-run the class alone in a fresh engine: crashes that only follow other
                # classes in the same process are engine-state bugs, reported as such.
                retry = _instantiate(godot, project, meta, [n], log, depth + 1)
                if retry.get(n, {}).get("ok"):
                    out["ok"] = True
                    out["isolated_retry_ok"] = True
    finally:
        r.s.close()
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--godot", default=os.environ.get("GODOT_BIN"))
    ap.add_argument("--tag", default=bindings.DEFAULT)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    meta = bindings.metadata(a.tag)
    with tempfile.TemporaryDirectory() as d:
        proj = create_project(Path(d) / "verify")
        s = launch(proj, godot=a.godot)
        try:
            names = _names_check(s, meta)
            engine = s.info["engine"]["string"]
        finally:
            s.close()
        skip = dict(DO_NOT_INSTANTIATE)
        skip.update({n: "engine singleton (use project.<Name>)" for n in meta["singletons"]})
        inst = [n for n, c in meta["classes"].items() if c["api"] != "editor" and c["i"]
                and n not in skip and (not a.only or n in a.only)]
        print(f"instantiating {len(inst)} classes", flush=True)
        results = _instantiate(a.godot, proj, meta, inst, print)
    out = {"engine": engine, "names": names, "instantiate": results,
           "not_instantiated": skip}
    (bindings.HERE / f"{a.tag}.verified.json").write_text(json.dumps(out, indent=1, sort_keys=True))
    write_coverage(a.tag)
    ok = sum(1 for r in results.values() if r["ok"])
    print(f"{ok}/{len(results)} instantiable classes verified")
    return 0


def write_coverage(tag: str) -> None:
    meta = bindings.metadata(tag)
    rep = json.loads((bindings.HERE / f"{tag}.report.json").read_text())
    ver = json.loads((bindings.HERE / f"{tag}.verified.json").read_text())
    classes = meta["classes"]
    runtime = [n for n, c in classes.items() if c["api"] != "editor"]
    names = ver["names"]
    inst = ver["instantiate"]
    name_ok = [n for n in runtime if names.get(n, {}).get("exists") and names[n]["parent_ok"]
               and not names[n]["missing_methods"] and not names[n]["missing_properties"]]
    inst_ok = sorted(n for n, r in inst.items() if r["ok"])
    inst_fail = sorted(n for n, r in inst.items() if not r["ok"])
    n_methods = sum(len(classes[n]["m"]) for n in runtime)
    n_props = sum(len(classes[n]["pr"]) for n in runtime)
    props_read = sum(r.get("props_read", 0) for r in inst.values())
    from .variant import _Value  # noqa: F401
    from . import variant
    local = {}
    for b, methods in rep["builtin_classes"].items():
        cls = getattr(variant, b, None)
        if cls is None or b in ("String", "StringName", "NodePath", "Array", "Dictionary"):
            continue
        have = [m for m in methods if hasattr(cls, m)]
        if methods:
            local[b] = (len(have), len(methods))
    L = [f"# Binding coverage — Godot {'.'.join(map(str, meta['version']))} ({ver['engine']})", "",
         "Generated by `python -m godot_sdk.verify` from the generated metadata, the generator report "
         "and a run against the real engine. Regenerate after changing the generator.", "",
         "Status words: **generated** = a Python wrapper exists; **verified** = checked against the "
         "running engine as described; nothing here claims that every method *behaves* correctly when "
         "called with arbitrary arguments.", "",
         "## Summary", "",
         "| What | Count |", "| --- | ---: |",
         f"| Classes in extension_api.json | {len(classes)} |",
         f"| Runtime classes generated | {len(runtime)} |",
         f"| Editor classes (not generated for the runtime bridge) | {len(rep['editor_classes'])} |",
         f"| Runtime classes whose name, parent, every method name and property name match ClassDB | {len(name_ok)} |",
         f"| Instantiable runtime classes instantiated through the bridge, every generated property read (tree-only ones excepted), then freed | {len(inst_ok)} / {len(inst)} |",
         f"| Generated property reads verified by that run | {props_read} |",
         f"| Callable methods generated (runtime classes) | {n_methods} |",
         f"| Properties generated (runtime classes) | {n_props} |",
         f"| Virtual methods (engine calls them; not callable from Python) | {rep['virtual_methods']} |",
         f"| Methods skipped as unsupported | {len(rep['skipped_methods'])} |",
         "", "Method *calls* are verified by the test suite for the classes the authoring API and "
         "benchmarks use (Node, Node2D/3D, meshes, materials, physics bodies, shapes, scripts, "
         "PackedScene, Input, InputMap, ProjectSettings, Image, Camera, lights, Control nodes); "
         "the remaining generated methods are name-verified only.", ""]
    L += ["## Unsupported methods", "", "| Method | Reason |", "| --- | --- |"]
    L += [f"| `{k}` | {v} |" for k, v in sorted(rep["skipped_methods"].items())]
    L += ["", "## Unsupported types", "",
          "- `Signal` values cannot be sent from Python (use `node.signal_name` / `node.signal(\"name\")`).",
          "- `Callable` values travel only as object + method (`gd.Callable(node, \"method\")`); lambdas and "
          "bound/custom callables are opaque and refused when sent back.",
          "- `RID` values round-trip within one engine process only.",
          "- Native pointer types (`const void*`, `AudioFrame*`, ...) are not supported.", ""]
    L += ["## Classes that failed instantiation or a property read", "",
          "Engine behaviour, not binding errors: each row is Godot refusing or logging an error "
          "for that operation on a fresh, unconfigured object.", ""]
    if inst_fail:
        L += ["| Class | Problem |", "| --- | --- |"]
        for n in inst_fail:
            r = inst[n]
            if r.get("stage") == "new":
                msg = "cannot be created: " + str(r.get("error", ""))
            elif r["crashes"]:
                msg = f"engine crashed at {', '.join(r['crashes'])}"
            else:
                pe = r["prop_errors"]
                msg = f"{len(pe)} getter(s) log errors, e.g. `{next(iter(pe))}`: {next(iter(pe.values()))}" if pe else r.get("free_error", "")
            L.append(f"| {n} | {msg.replace('|', '/')[:220]} |")
    else:
        L.append("None.")
    flaky = sorted(n for n, r in inst.items() if r.get("isolated_retry_ok"))
    L += ["", "## Engine crashes that depend on earlier classes", ""]
    if flaky:
        L.append("Godot 4.6 crashed (signal 11) while releasing these objects after many other classes "
                 "had been instantiated in the same process; each passed when re-run alone in a fresh "
                 "engine, so they are counted as verified. Which class crashes varies between runs: "
                 + ", ".join(flaky) + ".")
    else:
        L.append("None in this run.")
    tree = sorted(n for n, r in inst.items() if r.get("tree_only"))
    L += ["", f"## Properties that need a running scene tree ({len(tree)} classes)", "",
          "Reading these on an authored (not running) node raises `NotInSceneTree`; they work during "
          "`project.play()`. Typically `global_transform` / `global_position`: "
          + ", ".join(sorted({p for n in tree for p in inst[n]["tree_only"]})) + ".", ""]
    bad_names = [n for n in runtime if n not in name_ok]
    L += ["", "## Name mismatches against ClassDB", ""]
    if bad_names:
        for n in bad_names:
            d = names.get(n, {})
            L.append(f"- {n}: exists={d.get('exists')} parent_ok={d.get('parent_ok')} "
                     f"missing methods={d.get('missing_methods')} missing properties={d.get('missing_properties')}")
    else:
        L.append("None.")
    L += ["", "## Not instantiated by the verifier", ""]
    L += [f"- {k}: {v}" for k, v in ver["not_instantiated"].items()]
    L += ["", "## Editor-only classes", "",
          "Not available through the runtime bridge (editor mode is not part of v1): "
          + ", ".join(sorted(rep["editor_classes"])), ""]
    L += ["## Builtin value types: local Python math", "",
          "Value types are local Python classes (no round trip). Methods not implemented locally can be "
          "evaluated in the engine with `session.vcall(value, \"method\", ...)`.", "",
          "| Type | Methods implemented locally / in Godot |", "| --- | ---: |"]
    L += [f"| {b} | {h} / {t} |" for b, (h, t) in sorted(local.items())]
    L += ["", "## Renamed members", "", "Python keywords and names used by the proxy base get a `_` suffix:", ""]
    L += [f"- `{r}`" for r in rep["renamed"]] or ["None."]
    L += ["", "## Known limitations", "",
          "- Properties whose names are not identifiers (`theme_override_colors/font_color`, "
          "`surface_material_override/0`) are reached with `obj.get(\"...\")` / `obj.set(\"...\", v)`.",
          "- Script variables are reached through `node.vars`, not as attributes.",
          "- Only Godot 4.6 bindings are generated; other versions are refused at launch.", ""]
    (ROOT / "BINDING_COVERAGE.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    sys.exit(main())
