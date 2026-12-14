"""Binding generator: Godot's own extension_api.json -> compact class metadata + type stubs.

    python -m gdweaver.generate [--godot /path/to/godot] [--api extension_api.json]

Writes, for the engine's major.minor (for example 4.6):

- gdweaver/bindings/v4_6.json.gz  metadata the runtime builds proxy classes from (lazily)
- gdweaver/bindings/v4_6.pyi      type stubs for editors and type checkers
- gdweaver/bindings/v4_6.report.json  what was generated, skipped and why

The bridge never changes: calls go by method and property *name* through Object.callv /
Object.get / Object.set, so the generated data only drives Python-side typing, argument
binding, value coercion and enum wrapping.
"""
from __future__ import annotations

import argparse
import gzip
import json
import keyword
import os
import subprocess
import sys
import tempfile
from pathlib import Path

OUT = Path(__file__).resolve().parent / "bindings"

# Names the proxy base class uses itself; generated members with these names get a "_" suffix.
RESERVED = {"add", "find", "find_all", "vars", "free", "signal", "make_material_unique",
            "is_valid", "props"}
VALUE_TYPES = {"Vector2", "Vector2i", "Vector3", "Vector3i", "Vector4", "Vector4i", "Color",
               "Quaternion", "Basis", "Transform2D", "Transform3D", "Rect2", "Rect2i", "AABB",
               "Plane", "Projection"}
UNSUPPORTED_TYPES = {"Signal"}


def py_name(n: str) -> str:
    return n + "_" if keyword.iskeyword(n) or n in RESERVED else n


def arg_unsupported(t: str) -> str | None:
    if "*" in t:
        return f"native pointer type {t}"
    if t in UNSUPPORTED_TYPES:
        return f"{t} values cannot be sent from Python"
    return None


def dump_api(godot: str) -> dict:
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run([godot, "--headless", "--dump-extension-api"], cwd=d,
                           capture_output=True, text=True, timeout=120)
        p = Path(d) / "extension_api.json"
        if not p.exists():
            raise SystemExit(f"--dump-extension-api produced nothing:\n{r.stdout}\n{r.stderr}")
        return json.loads(p.read_text())


_TEXT = {"String", "StringName", "NodePath"}


def _same_kind(declared: str, accessor: str, classes: dict) -> bool:
    """Whether a property's declared type and its accessor's type describe the same kind of
    value (the declaration is then kept: it is often the more precise one)."""
    if declared == accessor or (declared in _TEXT and accessor in _TEXT):
        return True
    if "int" in (declared, accessor) and any(x.startswith(("enum::", "bitfield::")) for x in (declared, accessor)):
        return True
    def container(x: str) -> str:
        if x == "Array" or x.startswith(("typedarray::", "Packed")):
            return "array"
        if x == "Dictionary" or x.startswith("typeddictionary::"):
            return "dict"
        return ""
    if container(declared) and container(declared) == container(accessor):
        return True
    def objects(x: str) -> bool:   # "Texture2D", "BaseMaterial3D,ShaderMaterial", "Texture2D,-AtlasTexture"
        return all(part.lstrip("-") in classes for part in x.split(","))
    return objects(declared) and objects(accessor)


def _collapse_subclasses(t: str, classes: dict) -> str:
    """Godot 4.8 lists every concrete subclass a resource property accepts, base included
    ("QuadMesh,BoxMesh,...,Mesh"); earlier versions name only the base ("Mesh"). When the list
    holds one class that every other entry inherits from, keep that class alone, so the
    bindings (and the stubs) read the same on every supported version. Lists with exclusions
    ("Texture2D,-AtlasTexture") or of unrelated classes are kept as they are."""
    parts = t.split(",")
    if len(parts) < 2 or any(x.startswith("-") or x not in classes for x in parts):
        return t
    def inherits(c: str, base: str) -> bool:
        while c:
            if c == base:
                return True
            c = classes[c].get("inherits", "") if c in classes else ""
        return False
    for base in parts:
        if all(inherits(x, base) for x in parts):
            return base
    return t


def build(api: dict) -> tuple[dict, dict]:
    classes = {c["name"]: c for c in api["classes"]}
    singletons = {s["name"]: s["type"] for s in api["singletons"]}
    report = {"header": api["header"], "classes": {}, "skipped_methods": {}, "virtual_methods": 0,
              "renamed": [], "property_method_clash": [], "editor_classes": [], "property_type_fixed": [],
              "builtin_classes": {}}
    out_classes = {}
    for c in api["classes"]:
        name = c["name"]
        methods_by_name = {m["name"]: m for m in c.get("methods", [])}
        enums = []
        for e in c.get("enums", []):
            enums.append([e["name"], bool(e.get("is_bitfield")), [[v["name"], v["value"]] for v in e["values"]]])
        consts = [[k["name"], k["value"]] for k in c.get("constants", [])]
        props = []
        for p in c.get("properties", []):
            t = p["type"]
            # Enum-typed properties are "int" in the dump; the setter argument names the enum.
            setter = _find_method(classes, name, p.get("setter", ""))
            getter = _find_method(classes, name, p.get("getter", ""))
            idx = 1 if "index" in p else 0
            if setter and len(setter.get("arguments", [])) > idx:
                st = setter["arguments"][idx]["type"]
                if st.startswith(("enum::", "bitfield::", "typedarray::", "typeddictionary::")):
                    t = st
            elif getter and getter.get("return_value", {}).get("type", "").startswith(("enum::", "bitfield::")):
                t = getter["return_value"]["type"]
            # Some declarations in the dump name the wrong kind of value (XRPose.transform is
            # "String", OpenXRMarkerTracker.bounds_size "int"); the accessors are right.
            at = (setter["arguments"][idx]["type"] if setter and len(setter.get("arguments", [])) > idx
                  else getter.get("return_value", {}).get("type", "") if getter else "")
            if at and not _same_kind(t, at, classes):
                report["property_type_fixed"].append(f"{name}.{p['name']}: {t} -> {at}")
                t = at
            t = _collapse_subclasses(t, classes)
            flags = ("r" if p.get("getter") else "") + ("w" if p.get("setter") else "")
            if "/" in p["name"] or not p["name"].isidentifier():
                flags += "x"   # not an identifier: only reachable through obj.get()/obj.set()
            props.append([p["name"], t, flags])
            if p["name"] in methods_by_name:
                report["property_method_clash"].append(f"{name}.{p['name']}")
        methods = []
        for m in c.get("methods", []):
            if m.get("is_virtual"):
                report["virtual_methods"] += 1
                continue
            args = []
            why = None
            for a in m.get("arguments", []):
                why = why or arg_unsupported(a["type"])
                args.append([a["name"], a["type"], a.get("default_value")])
            ret = m.get("return_value", {}).get("type", "")
            why = why or (arg_unsupported(ret) if ret else None)
            flags = ("s" if m.get("is_static") else "") + ("v" if m.get("is_vararg") else "") + (
                "c" if m.get("is_const") else "")
            if why:
                report["skipped_methods"][f"{name}.{m['name']}"] = why
                continue
            if py_name(m["name"]) != m["name"]:
                report["renamed"].append(f"{name}.{m['name']} -> {py_name(m['name'])}")
            methods.append([m["name"], args, ret, flags])
        signals = [[s["name"], [[a["name"], a["type"]] for a in s.get("arguments", [])]]
                   for s in c.get("signals", [])]
        if c["api_type"] == "editor":
            report["editor_classes"].append(name)
        out_classes[name] = {
            "p": c.get("inherits", ""), "rc": c.get("is_refcounted", False),
            "i": c.get("is_instantiable", False), "api": c["api_type"],
            "e": enums, "k": consts, "pr": props, "m": methods, "s": signals,
        }
        report["classes"][name] = {"api": c["api_type"], "methods": len(methods),
                                   "properties": len(props), "signals": len(signals),
                                   "instantiable": c.get("is_instantiable", False)}
    gl_enums = [[e["name"], bool(e.get("is_bitfield")), [[v["name"], v["value"]] for v in e["values"]]]
                for e in api["global_enums"]]
    for b in api["builtin_classes"]:
        report["builtin_classes"][b["name"]] = sorted(m["name"] for m in b.get("methods", []))
    meta = {"version": [api["header"]["version_major"], api["header"]["version_minor"],
                        api["header"]["version_patch"]],
            "precision": api["header"]["precision"], "classes": out_classes,
            "singletons": singletons, "global_enums": gl_enums,
            "global_constants": [[k["name"], k["value"]] for k in api.get("global_constants", [])],
            "utility_functions": sorted(u["name"] for u in api["utility_functions"])}
    return meta, report


def _find_method(classes: dict, cls: str, method: str):
    while cls and method:
        for m in classes[cls].get("methods", []):
            if m["name"] == method:
                return m
        cls = classes[cls].get("inherits", "")
    return None


# --- stubs ---------------------------------------------------------------------------

_PY = {"int": "int", "float": "float", "bool": "bool", "String": "str", "StringName": "str",
       "NodePath": "str", "Variant": "Any", "Dictionary": "dict[Any, Any]", "Array": "list[Any]",
       "Nil": "None", "": "None", "Callable": "Callable", "RID": "RID",
       "PackedByteArray": "bytes"}
_TUPLE = {"Vector2": "tuple[float, float]", "Vector2i": "tuple[int, int]",
          "Vector3": "tuple[float, float, float]", "Vector3i": "tuple[int, int, int]",
          "Vector4": "tuple[float, float, float, float]", "Vector4i": "tuple[int, int, int, int]",
          "Color": "tuple[float, float, float, float] | tuple[float, float, float] | str"}


def stub_type(t: str, meta: dict, arg: bool = False, own: str = "") -> str:
    if t.startswith("enum::") or t.startswith("bitfield::"):
        e = t.split("::", 1)[1]
        if "." in e:
            c, n = e.split(".", 1)
            if _bound(meta, c):
                return f"{c}.{n}" + (" | int" if arg else "")
            return "int"
        return e + (" | int" if arg else "") if e not in ("Variant.Type", "Variant.Operator") else "int"
    if t.startswith("typedarray::"):
        return f"list[{stub_type(t.split('::', 1)[1].split(':')[-1], meta)}]"
    if t.startswith("typeddictionary::"):
        return "dict[Any, Any]"
    if t in _PY:
        return _PY[t]
    if t in VALUE_TYPES:
        return f"{t} | {_TUPLE[t]}" if arg and t in _TUPLE else t
    if t.startswith("Packed"):
        return f"{t} | list[Any]" if arg else t
    if "," in t:
        return " | ".join(stub_type(x, meta, arg) for x in t.split(",")) + " | None"
    if t in meta["classes"]:
        if not _bound(meta, t):
            return "Any"
        return f"{t} | None"
    return "Any"


# Typed stubs for the hand-written helpers in gdweaver.project (mixed into these classes).
HELPER_STUBS = {
    "Node": [
        "def add(self, child: _T, name: str | None = ..., **props: Any) -> _T: ...",
        "@overload",
        "def find(self, path: str) -> Node: ...",
        "@overload",
        "def find(self, path: str, cls: type[_T]) -> _T: ...",
        "def find_all(self, cls: type[_T] | None = ..., pattern: str = ...) -> list[_T]: ...",
    ],
    "MeshInstance3D": ["def make_material_unique(self, surface: int | None = ...) -> Material: ..."],
}


def _bound(meta: dict, name: str) -> bool:
    """Classes with Python bindings: runtime classes and the selected editor classes."""
    from .bindings import EDITOR_BINDINGS
    c = meta["classes"].get(name)
    return c is not None and (c["api"] != "editor" or name in EDITOR_BINDINGS)


def write_stubs(meta: dict, path: Path) -> None:
    classes = meta["classes"]
    runtime = {n: c for n, c in classes.items() if _bound(meta, n)}
    order: list[str] = []
    seen: set[str] = set()

    def visit(n: str) -> None:
        if n in seen or n not in runtime:
            return
        seen.add(n)
        if runtime[n]["p"]:
            visit(runtime[n]["p"])
        order.append(n)

    for n in sorted(runtime):
        visit(n)
    L = ["# Generated by gdweaver.generate from Godot's extension_api.json. Do not edit.",
         f"# Godot {'.'.join(map(str, meta['version']))}, {meta['precision']} precision.",
         "from enum import IntEnum, IntFlag",
         "from typing import Any",
         "from gdweaver.variant import (AABB, Basis, Callable, Color, NodePath, PackedByteArray,",
         "    PackedColorArray, PackedFloat32Array, PackedFloat64Array, PackedInt32Array,",
         "    PackedInt64Array, PackedStringArray, PackedVector2Array, PackedVector3Array,",
         "    PackedVector4Array, Plane, Projection, Quaternion, RID, Rect2, Rect2i, StringName,",
         "    Transform2D, Transform3D, Vector2, Vector2i, Vector3, Vector3i, Vector4, Vector4i)",
         "from typing import TypeVar, overload",
         "from gdweaver.objects import BoundSignal, Vars, GodotObject as _ObjectBase",
         "_T = TypeVar('_T')", ""]
    for name, bitfield, values in meta["global_enums"]:
        if "." in name:              # Variant.Type / Variant.Operator: global constants only
            L.extend(f"{k}: int" for k, _ in values)
            L.append("")
            continue
        L.append(f"class {name}({'IntFlag' if bitfield else 'IntEnum'}):")
        for k, v in values:
            L.append(f"    {k} = {v}")
        L.append("")
        for k, _ in values:
            L.append(f"{k}: {name}")
        L.append("")

    def all_props(n: str) -> list:
        out: dict[str, list] = {}
        chain = []
        while n:
            chain.append(n)
            n = runtime[n]["p"] if n in runtime else ""
        for c in reversed(chain):
            for p in runtime[c]["pr"]:
                out[p[0]] = p
        return list(out.values())

    for n in order:
        c = runtime[n]
        base = c["p"] or "_ObjectBase"
        L.append(f"class {n}({base}):")
        start = len(L)
        for en, bitfield, values in c["e"]:
            L.append(f"    class {en}({'IntFlag' if bitfield else 'IntEnum'}):")
            for k, v in values:
                L.append(f"        {k} = {v}")
            for k, _ in values:
                L.append(f"    {k}: {n}.{en}")
        enum_keys = {k for _, _, vs in c["e"] for k, _ in vs}
        for k, v in c["k"]:
            if k not in enum_keys:
                L.append(f"    {k}: int")
        if c["i"]:
            kws = [f"{p[0]}: {stub_type(p[1], meta, arg=True)} = ..." for p in all_props(n)
                   if "w" in p[2] and "x" not in p[2] and not keyword.iskeyword(p[0])]
            L.append("    def __init__(self" + (", *, " + ", ".join(kws) if kws else "") + ") -> None: ...")
        names = set()
        for p in c["pr"]:
            if "x" in p[2] or keyword.iskeyword(p[0]):
                continue
            names.add(p[0])
            L.append(f"    {p[0]}: {stub_type(p[1], meta)}")
        for s in c["s"]:
            if s[0] not in names and s[0].isidentifier():
                L.append(f"    {s[0]}: BoundSignal")
        for mname, args, ret, flags in c["m"]:
            pn = py_name(mname)
            if pn in names:
                continue
            params = ["self"] if "s" not in flags else []
            for an, at, ad in args:
                params.append(f"{py_name(an)}: {stub_type(at, meta, arg=True)}" + (" = ..." if ad is not None else ""))
            if "v" in flags:
                params.append("*args: Any")
            dec = "    @staticmethod\n" if "s" in flags else ""
            L.append(f"{dec}    def {pn}({', '.join(params)}) -> {stub_type(ret, meta) if ret else 'None'}: ...")
        for line in HELPER_STUBS.get(n, []):
            L.append("    " + line)
        if len(L) == start:
            L.append("    ...")
        L.append("")
    path.write_text("\n".join(L) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--godot", default=os.environ.get("GODOT_BIN"))
    ap.add_argument("--api", help="use this extension_api.json instead of dumping one")
    a = ap.parse_args(argv)
    if a.api:
        api = json.loads(Path(a.api).read_text())
    else:
        if not a.godot:
            raise SystemExit("pass --godot or set GODOT_BIN")
        api = dump_api(a.godot)
    meta, report = build(api)
    tag = f"v{meta['version'][0]}_{meta['version'][1]}"
    OUT.mkdir(exist_ok=True)
    with gzip.open(OUT / f"{tag}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(meta, f, separators=(",", ":"))
    write_stubs(meta, OUT / f"{tag}.pyi")
    (OUT / f"{tag}.report.json").write_text(json.dumps(report, indent=1, sort_keys=True))
    n_rt = sum(1 for c in meta["classes"].values() if c["api"] != "editor")
    print(f"{tag}: {len(meta['classes'])} classes ({n_rt} runtime, {len(report['editor_classes'])} editor), "
          f"{sum(len(c['m']) for c in meta['classes'].values())} methods, "
          f"{len(report['skipped_methods'])} methods skipped, {report['virtual_methods']} virtual")
    return 0


if __name__ == "__main__":
    sys.exit(main())
