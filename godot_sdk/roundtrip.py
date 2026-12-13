"""Test values and comparison for the verifier's property write round trip.

For each writable property of a freshly created object the verifier writes a value that
differs from the current one, reads it back, and restores the old value. This module
chooses that value (from the property's type and its runtime hint) and classifies what
came back. It has no engine access, so tests/test_unit.py covers it without Godot.

Outcomes:
  match     read back equal to the value written (floats within float32 rounding)
  adjusted  accepted without error, read back as a third value (clamped, normalised, snapped)
  unchanged accepted without error, read back as the value it had before (ignored)
  error     Godot logged an error on the write, read or restore
  crash     the engine died; the property was retried alone and crashed again
  skipped   no test value can be built for the type (the reason is recorded)
"""
from __future__ import annotations

import math
from typing import Any

from . import variant as v

# PropertyHint values (Godot 4.6 global enum PropertyHint).
H_RANGE, H_ENUM, H_FLAGS, H_RESOURCE_TYPE = 1, 2, 6, 17
H_LAYERS = {7, 8, 9, 10, 11, 12, 37}
# PropertyUsage flag: the property only exists for the editor or storage, not as an API.
F32_REL = 1e-6   # float32 keeps ~7 significant digits; engine round trips stay within this

# Properties the round trip never writes, with the reason.
SKIP_PROPS = {
    "script": "attaching scripts is covered by the script tests",
    "owner": "a Node reference",
    "multiplayer": "a Node reference",
}


class NoValue(Exception):
    """No test value can be built for this property; the message is the reason."""


def _parse_range(hint_string: str) -> tuple[float | None, float | None, float]:
    parts = [p.strip() for p in hint_string.split(",")]
    nums = []
    for p in parts[:3]:
        try:
            nums.append(float(p))
        except ValueError:
            break
    lo = nums[0] if len(nums) > 0 else None
    hi = nums[1] if len(nums) > 1 else None
    step = nums[2] if len(nums) > 2 else 0.0
    if "or_greater" in parts:
        hi = None
    if "or_less" in parts:
        lo = None
    return lo, hi, step


def _enum_values(hint_string: str) -> list[int]:
    out, nxt = [], 0
    for item in hint_string.split(","):
        if not item.strip():
            continue
        if ":" in item:
            try:
                nxt = int(item.rsplit(":", 1)[1])
            except ValueError:
                pass
        out.append(nxt)
        nxt += 1
    return out


def _step_in_range(cur: float, delta: float, lo: float | None, hi: float | None) -> float:
    up = cur + delta
    if hi is None or up <= hi:
        if lo is None or up >= lo:
            return up
    down = cur - delta
    if (lo is None or down >= lo) and (hi is None or down <= hi):
        return down
    if lo is not None and (hi is None or lo + delta <= hi):
        return lo + delta   # the current value is outside the range: step in from its edge
    raise NoValue(f"range [{lo}, {hi}] has no value {delta} away from {cur}")


def number(kind: str, cur: Any, hint: int, hint_string: str) -> int | float:
    """A value near `cur` that the hint allows. Near, so no property allocates much more
    than it does by default (amounts, sizes, counts)."""
    if kind == "int":
        c = int(cur) if isinstance(cur, (int, float)) and not isinstance(cur, bool) else 0
        if hint == H_ENUM and hint_string:
            vals = [x for x in _enum_values(hint_string) if x != c]
            if not vals:
                raise NoValue("enum with a single value")
            return vals[0]
        if hint == H_FLAGS and hint_string:
            vals = [x for x in _enum_values(hint_string) if x > 0]
            for x in vals:
                if (c ^ x) != c:
                    return c ^ x
            raise NoValue("flags with no settable bit")
        if hint in H_LAYERS:
            return c ^ 2
        if hint == H_RANGE and hint_string:
            lo, hi, step = _parse_range(hint_string)
            return int(_step_in_range(c, max(1, int(step) if step >= 1 else 1), lo, hi))
        return c - 1 if c >= 2**31 - 1 else c + 1   # unsigned maxima (0xFFFFFFFF) would wrap
    f = float(cur) if isinstance(cur, (int, float)) and not isinstance(cur, bool) else 0.0
    if not math.isfinite(f):
        f = 0.0
    if hint == H_RANGE and hint_string:
        lo, hi, step = _parse_range(hint_string)
        if step and step > 0:
            delta = step
        elif lo is not None and hi is not None and hi - lo < 2:
            delta = (hi - lo) / 4
        else:
            delta = 0.5
        return _step_in_range(f, delta, lo, hi)
    return f + 0.5


def _vec_value(t: str, cur: Any) -> Any:
    ints = t.endswith("i")
    # Positive and increasing: sizes reject negatives and min/max pairs (x <= y) stay valid.
    a, b, c, d = (1, 2, 3, 4) if ints else (0.5, 1.25, 2.0, 2.5)
    cls = getattr(v, t)
    n = len(cls._fields)
    val = cls(*(a, b, c, d)[:n])
    if val == cur:
        val = cls(*(x * 2 for x in (a, b, c, d)[:n]))
    return val


def builtin(t: str, cur: Any) -> Any:
    """A test value for a builtin (non-object) type, different from `cur`."""
    val: Any
    if t == "bool":
        return not bool(cur)
    if t in ("String", "StringName", "NodePath"):
        s = "gdw_rt" if str(cur) != "gdw_rt" else "gdw_rt2"
        return {"String": s, "StringName": v.StringName(s), "NodePath": v.NodePath(s)}[t]
    if t in ("Vector2", "Vector2i", "Vector3", "Vector3i", "Vector4", "Vector4i"):
        return _vec_value(t, cur)
    if t == "Color":
        val = v.Color(0.25, 0.5, 0.75, 1.0)
        return val if val != cur else v.Color(0.75, 0.5, 0.25, 1.0)
    if t == "Rect2":
        val = v.Rect2(1.0, 2.0, 3.0, 4.0)
        return val if val != cur else v.Rect2(2.0, 4.0, 6.0, 8.0)
    if t == "Rect2i":
        val = v.Rect2i(1, 2, 3, 4)
        return val if val != cur else v.Rect2i(2, 4, 6, 8)
    if t == "AABB":
        val = v.AABB(v.Vector3(1, 2, 3), v.Vector3(4, 5, 6))
        return val if val != cur else v.AABB(v.Vector3(2, 4, 6), v.Vector3(8, 10, 12))
    if t == "Plane":
        val = v.Plane(v.Vector3(0, 1, 0), 2.0)
        return val if val != cur else v.Plane(v.Vector3(1, 0, 0), 3.0)
    if t == "Quaternion":
        val = v.Quaternion(0.0, 0.0, 0.6, 0.8)
        return val if val != cur else v.Quaternion(0.0, 0.6, 0.0, 0.8)
    if t == "Basis":
        val = v.Basis(v.Vector3(2, 0, 0), v.Vector3(0, 2, 0), v.Vector3(0, 0, 2))
        return val if val != cur else v.Basis(v.Vector3(3, 0, 0), v.Vector3(0, 3, 0), v.Vector3(0, 0, 3))
    if t == "Transform2D":
        val = v.Transform2D(v.Vector2(1, 0), v.Vector2(0, 1), v.Vector2(3, 4))
        return val if val != cur else v.Transform2D(v.Vector2(1, 0), v.Vector2(0, 1), v.Vector2(5, 6))
    if t == "Transform3D":
        val = v.Transform3D(v.Basis(), v.Vector3(1, 2, 3))
        return val if val != cur else v.Transform3D(v.Basis(), v.Vector3(4, 5, 6))
    packed = {
        "PackedByteArray": lambda: v.PackedByteArray(b"\x01\x02\x03"),
        "PackedInt32Array": lambda: v.PackedInt32Array([1, 2, 3]),
        "PackedInt64Array": lambda: v.PackedInt64Array([1, 2, 3]),
        "PackedFloat32Array": lambda: v.PackedFloat32Array([0.5, 1.0, 1.5]),
        "PackedFloat64Array": lambda: v.PackedFloat64Array([0.5, 1.0, 1.5]),
        "PackedStringArray": lambda: v.PackedStringArray(["a", "b"]),
        "PackedVector2Array": lambda: v.PackedVector2Array([v.Vector2(0, 0), v.Vector2(1, 0), v.Vector2(0, 1)]),
        "PackedVector3Array": lambda: v.PackedVector3Array([v.Vector3(0, 0, 0), v.Vector3(1, 0, 0), v.Vector3(0, 1, 0)]),
        "PackedVector4Array": lambda: v.PackedVector4Array([v.Vector4(0, 0, 0, 0), v.Vector4(1, 0, 0, 1)]),
        "PackedColorArray": lambda: v.PackedColorArray([v.Color(1, 0, 0), v.Color(0, 1, 0), v.Color(0, 0, 1)]),
    }
    if t in packed:
        val = packed[t]()
        if same(val, cur):   # one element longer
            val = type(val)(val + val[:1]) if isinstance(val, bytes) else type(val)(list(val) + list(val)[:1])
        return val
    if t.startswith("typedarray::"):
        of = t.split("::", 1)[1]
        items: Any = {"String": ["a", "b"], "int": [1, 2], "float": [0.5, 1.5],
                 "StringName": [v.StringName("a"), v.StringName("b")],
                 "NodePath": [v.NodePath("A"), v.NodePath("B")]}.get(of)
        if items is None:
            raise NoValue(f"typed array of {of}")
        if same(items, cur):
            items = items[::-1]
        return v.TypedArray(items, of=of)
    if t in ("RID", "Callable", "Signal", "Variant", "Array", "Dictionary", "Projection") \
            or t.startswith(("typeddictionary::", "typedarray::")):
        raise NoValue({"RID": "RIDs are engine-made handles",
                       "Callable": "Callables travel only as object + method",
                       "Variant": "no declared type",
                       "Array": "untyped Array: its expected content is not declared",
                       "Dictionary": "untyped Dictionary: its expected content is not declared",
                       }.get(t, f"{t} is not generated by the round trip"))
    raise NoValue(f"{t} is not a builtin type")


def resource_class(type_string: str, classes: dict) -> str:
    """A concrete, instantiable RefCounted class for a property typed `type_string`
    ("Texture2D,-AtlasTexture", "BaseMaterial3D,ShaderMaterial", "Mesh")."""
    parts = [p.strip() for p in type_string.split(",") if p.strip()]
    excluded = {p[1:] for p in parts if p.startswith("-")}
    allowed = [p for p in parts if not p.startswith("-")]

    def refcounted(n: str) -> bool:
        while n:
            if n == "RefCounted":
                return True
            n = classes.get(n, {}).get("p", "")
        return False

    def descends(n: str, base: str) -> bool:
        while n:
            if n == base:
                return True
            n = classes.get(n, {}).get("p", "")
        return False

    def depth(n: str) -> int:
        d = 0
        while n:
            d, n = d + 1, classes.get(n, {}).get("p", "")
        return d

    for base in allowed:
        if base not in classes:
            continue
        if not refcounted(base):
            raise NoValue(f"{base} is not a resource (object references are not written)")
        cands = sorted((n for n, c in classes.items()
                        if c["i"] and c["api"] != "editor" and n not in excluded and descends(n, base)),
                       key=lambda n: (depth(n), n))
        # A base with subclasses (Mesh, Texture2D, Material) is usually abstract in practice:
        # instantiable in ClassDB but needing virtual overrides. Prefer a subclass.
        sub = [n for n in cands if n != base]
        if sub or cands:
            return (sub or cands)[0]
    raise NoValue(f"no instantiable class for {type_string}")


def _num_close(a: float, b: float) -> bool:
    if a == b or (math.isnan(a) and math.isnan(b)):
        return True
    return abs(a - b) <= F32_REL * max(1.0, abs(a), abs(b))


def same(a: Any, b: Any, exact: bool = False) -> bool:
    """Value equality for round-trip results. Floats compare within float32 rounding
    unless exact; objects by identity; text types by their text."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b if exact else _num_close(float(a), float(b))
    if isinstance(a, str) and isinstance(b, str):
        return str(a) == str(b)
    if isinstance(a, bytes) and isinstance(b, bytes):
        return a == b
    if isinstance(a, v._Value) and isinstance(b, v._Value):
        if type(a).__name__ != type(b).__name__:
            return False
        return all(same(x, y, exact) for x, y in zip(a._tuple(), b._tuple()))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y, exact) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], exact) for k in a)
    if isinstance(a, v.Handle) or isinstance(b, v.Handle):
        return a == b   # raw session: the same engine object
    ia, ib = getattr(a, "_id", None), getattr(b, "_id", None)
    if ia is not None or ib is not None:
        return ia == ib   # engine objects: the same handle
    return a is b or (a is None and b is None)


def classify(requested: Any, before: Any, after: Any) -> str:
    if same(after, requested):
        return "match"
    if same(after, before):
        return "unchanged"
    return "adjusted"


def show(x: Any, n: int = 80) -> str:
    s = repr(x)
    return s if len(s) <= n else s[:n - 3] + "..."
