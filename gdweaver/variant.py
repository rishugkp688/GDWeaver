"""Godot value types with local math, and the wire codec (protocol 3).

Value types (Vector3, Color, Transform3D, ...) are immutable Python values: setting a
component raises ImmutableValue with the fix. Math runs locally; differential tests
check it against the engine.

Wire format: ints "i:<decimal>", floats "d:<IEEE-754 bit pattern as int64>" (exact,
including NaN, infinity and -0.0), strings "s:", StringName "sn:", NodePath "np:", structs
{"type": T, "args": [...]} with every number tagged, numeric packed arrays {"type": T, "raw":
base64 of little-endian values} (vector/colour arrays add "f": bytes per component),
PackedByteArray as base64, typed containers with element types, objects as handles {"$h": id}.
"""
from __future__ import annotations

import base64
import math
import struct
import sys
from array import array
from typing import Any, Callable, Iterable, NamedTuple

from .errors import ImmutableValue, UnsupportedValue

INT64_MIN, INT64_MAX = -(2 ** 63), 2 ** 63 - 1


class StringName(str):
    """Godot StringName."""

    def __repr__(self) -> str:
        return f"&{str.__repr__(self)}"


class NodePath(str):
    """Godot NodePath."""

    def __repr__(self) -> str:
        return f"NodePath({str.__repr__(self)})"


# --- value types -----------------------------------------------------------------

def _num(v: Any, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise UnsupportedValue(f"{name} must be a number, got {type(v).__name__} {v!r}")
    return float(v)


def _int(v: Any, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        if isinstance(v, float) and v.is_integer():
            return int(v)
        raise UnsupportedValue(f"{name} must be an int, got {type(v).__name__} {v!r}")
    if not -(2 ** 31) <= v < 2 ** 31:
        raise UnsupportedValue(f"{name}={v} does not fit Godot's 32-bit integer component")
    return v


class _Value:
    """Immutable value base. Subclasses define _fields and set them in __init__."""
    __slots__ = ()
    _fields: tuple[str, ...] = ()

    def _init(self, **kw: Any) -> None:
        for k, v in kw.items():
            object.__setattr__(self, k, v)

    def __setattr__(self, key: str, value: Any) -> None:
        name = type(self).__name__
        hint = f".with_{key}(...)" if hasattr(self, f"with_{key}") else f".replace({key}=...)"
        raise ImmutableValue(
            f"{name} values are immutable, so changing .{key} would not change any node. "
            f"Assign a new value instead, e.g. node.position = node.position{hint} "
            f"or node.position += Vector3(0, 1, 0)")

    def __delattr__(self, key: str) -> None:
        self.__setattr__(key, None)

    def _tuple(self) -> tuple:
        return tuple(getattr(self, f) for f in self._fields)

    def replace(self, **kw: Any):
        d = {f: getattr(self, f) for f in self._fields}
        d.update(kw)
        return type(self)(**d)

    def __eq__(self, other: Any) -> bool:
        if type(other) is not type(self) and isinstance(other, type(self)):
            return NotImplemented  # a bound view of this type compares by its current value
        return type(other) is type(self) and self._tuple() == other._tuple()

    def __ne__(self, other: Any) -> bool:
        r = self.__eq__(other)
        return r if r is NotImplemented else not r

    def __hash__(self) -> int:
        return hash((type(self).__name__, self._tuple()))

    def __repr__(self) -> str:
        return f"{type(self).__name__}({', '.join(repr(x) for x in self._tuple())})"

    def __reduce__(self):
        return (type(self), self._tuple())

    def copy(self):
        return self


CMP_EPSILON = 1e-5     # Godot's tolerance for is_equal_approx / is_zero_approx
UNIT_EPSILON = 1e-3    # Godot's tolerance for is_normalized


def is_equal_approx(a: float, b: float, eps: float = CMP_EPSILON) -> bool:
    """Godot's is_equal_approx: relative tolerance with an absolute floor."""
    if a == b:
        return True
    tol = eps * abs(a)
    if tol < eps:
        tol = eps
    return abs(a - b) < tol


def _clamp(x, lo, hi):
    """Godot's CLAMP: the lower bound wins when lo > hi."""
    return lo if x < lo else (hi if x > hi else x)


def _round(x: float) -> float:
    """Godot's round: halves go away from zero (Python's round() goes to even)."""
    return float(math.floor(x + 0.5)) if x >= 0 else -float(math.floor(-x + 0.5))


def _idiv(a: int, b: int) -> int:
    """C integer division (truncates toward zero), as Godot's Vector2i / int."""
    if b == 0:
        raise ZeroDivisionError("integer division by zero")
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _imod(a: int, b: int) -> int:
    """C remainder (takes the sign of a), as Godot's Vector2i % int."""
    if b == 0:
        raise ZeroDivisionError("integer modulo by zero")
    return a - b * _idiv(a, b)


def _scalar(o: Any) -> bool:
    return isinstance(o, (int, float)) and not isinstance(o, bool)


# Methods Godot gives float vectors but not int vectors or Color, for a useful AttributeError.
_FLOAT_VECTOR_ONLY = frozenset({
    "normalized", "is_normalized", "dot", "lerp", "floor", "ceil", "round", "direction_to",
    "limit_length", "is_equal_approx", "is_zero_approx", "cross", "angle", "angle_to", "rotated"})


class _Vec(_Value):
    """Component-wise value: iteration and the arithmetic operators Godot defines for it.

    Operands must be the same type (or a tuple/list of the right length): Godot refuses
    Vector2i + Vector2 and Color + Vector4, and so does this. An int vector times or divided
    by a float gives the float vector, as in Godot (Vector2i(3, 4) * 0.5 == Vector2(1.5, 2)).
    """
    __slots__ = ()
    _int_type = False
    _float_type: Any = None    # int vectors: the float vector a float scalar promotes to

    def __iter__(self):
        return iter(self._tuple())

    def __len__(self) -> int:
        return len(self._fields)

    def __getitem__(self, i: int):
        return self._tuple()[i]

    def __getattr__(self, name: str):
        if name in _FLOAT_VECTOR_ONLY and type(self)._family() is not None:
            fam = type(self)._family()
            alt = {"Vector2i": "Vector2", "Vector3i": "Vector3", "Vector4i": "Vector4"}.get(fam.__name__)
            fix = f"; convert with {alt}(*v)" if alt else ""
            raise AttributeError(f"Godot's {fam.__name__} has no {name}(){fix}")
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    @classmethod
    def _family(cls) -> Any:
        """The concrete value class (bound views subclass it)."""
        for c in cls.__mro__:
            if c.__module__ == __name__ and not c.__name__.startswith("_"):
                return c
        return None

    def _make(self, vals: Iterable):
        return type(self)._family()(*vals)

    def _other(self, o: Any) -> tuple:
        if isinstance(o, _Vec):
            if isinstance(o, type(self)._family()):
                return o._tuple()
            return NotImplemented  # type: ignore[return-value]
        if isinstance(o, (tuple, list)) and len(o) == len(self):
            return tuple(o)
        return NotImplemented  # type: ignore[return-value]

    def _promote(self, o: Any) -> Any:
        """Int vector with a float scalar: the equivalent float vector, as Godot does."""
        if self._int_type and isinstance(o, float):
            return self._float_type(*self)
        return self

    def __add__(self, o):
        t = self._other(o)
        if t is NotImplemented:
            return NotImplemented
        return self._make(a + b for a, b in zip(self, t))

    __radd__ = __add__

    def __sub__(self, o):
        t = self._other(o)
        if t is NotImplemented:
            return NotImplemented
        return self._make(a - b for a, b in zip(self, t))

    def __rsub__(self, o):
        t = self._other(o)
        if t is NotImplemented:
            return NotImplemented
        return self._make(b - a for a, b in zip(self, t))

    def __mul__(self, o):
        if _scalar(o):
            base = self._promote(o)
            return base._make(a * o for a in base)
        t = self._other(o)
        if t is NotImplemented:
            return NotImplemented
        return self._make(a * b for a, b in zip(self, t))

    __rmul__ = __mul__

    def __truediv__(self, o):
        if _scalar(o):
            base = self._promote(o)
            if base._int_type:
                return base._make(_idiv(a, o) for a in base)
            return base._make(a / o for a in base)
        t = self._other(o)
        if t is NotImplemented:
            return NotImplemented
        if self._int_type:
            return self._make(_idiv(a, b) for a, b in zip(self, t))
        return self._make(a / b for a, b in zip(self, t))

    def __neg__(self):
        return self._make(-a for a in self)

    def __pos__(self):
        return self


class _IntOps:
    """Integer-vector extras: % with C semantics (Godot's Vector2i % int)."""
    __slots__ = ()

    def __mod__(self, o):
        if isinstance(o, int) and not isinstance(o, bool):
            return self._make(_imod(a, o) for a in self)  # type: ignore[attr-defined]
        t = self._other(o)  # type: ignore[attr-defined]
        if t is NotImplemented:
            return NotImplemented
        return self._make(_imod(a, b) for a, b in zip(self, t))  # type: ignore[attr-defined]


class _Metric(_Vec):
    """Methods Godot gives both float and int vectors."""
    __slots__ = ()

    def __abs__(self):
        return self._make(abs(a) for a in self)

    def abs(self):
        return abs(self)

    def sign(self):
        return self._make((a > 0) - (a < 0) for a in self)

    def min(self, o):
        return self._make(min(a, b) for a, b in zip(self, self._other(o)))

    def max(self, o):
        return self._make(max(a, b) for a, b in zip(self, self._other(o)))

    def clamp(self, lo, hi):
        """Component-wise; where lo > hi the lower bound wins, as in Godot."""
        return self._make(_clamp(a, b, c) for a, b, c in zip(self, self._other(lo), self._other(hi)))

    def length_squared(self):
        return sum(a * a for a in self)

    def length(self) -> float:
        return math.sqrt(self.length_squared())

    def distance_squared_to(self, o):
        return sum((a - b) ** 2 for a, b in zip(self, self._other(o)))

    def distance_to(self, o) -> float:
        return math.sqrt(self.distance_squared_to(o))


class _FloatVec(_Metric):
    """Methods Godot gives float vectors (Vector2, Vector3, Vector4) only."""
    __slots__ = ()

    def dot(self, o) -> float:
        return sum(a * b for a, b in zip(self, self._other(o)))

    def normalized(self):
        n = self.length()
        if n == 0:
            return self._make(0.0 for _ in self)
        return self._make(a / n for a in self)

    def is_normalized(self) -> bool:
        """Godot's test: length squared within UNIT_EPSILON (0.001) of 1."""
        return is_equal_approx(self.length_squared(), 1.0, UNIT_EPSILON)

    def direction_to(self, o):
        return (self._make(self._other(o)) - self).normalized()

    def lerp(self, to, weight: float):
        return self._make(a + (b - a) * weight for a, b in zip(self, self._other(to)))

    def is_equal_approx(self, o) -> bool:
        return all(is_equal_approx(a, b) for a, b in zip(self, self._other(o)))

    def is_zero_approx(self) -> bool:
        return all(abs(a) < CMP_EPSILON for a in self)

    def floor(self):
        return self._make(float(math.floor(a)) for a in self)

    def ceil(self):
        return self._make(float(math.ceil(a)) for a in self)

    def round(self):
        return self._make(_round(a) for a in self)


class _Limit:
    """limit_length, which Godot gives Vector2 and Vector3 but not Vector4."""
    __slots__ = ()

    def limit_length(self, length: float = 1.0):
        n = self.length()  # type: ignore[attr-defined]
        if n > 0 and length < n:
            return self * (length / n)  # type: ignore[operator]
        return self


class Vector2(_Limit, _FloatVec):
    __slots__ = ("x", "y")
    x: float
    y: float
    _fields = ("x", "y")

    def __init__(self, x: float = 0.0, y: float = 0.0):
        self._init(x=_num(x, "x"), y=_num(y, "y"))

    def with_x(self, x: float) -> "Vector2":
        return Vector2(x, self.y)

    def with_y(self, y: float) -> "Vector2":
        return Vector2(self.x, y)

    def angle(self) -> float:
        return math.atan2(self.y, self.x)

    def rotated(self, angle: float) -> "Vector2":
        c, s = math.cos(angle), math.sin(angle)
        return Vector2(self.x * c - self.y * s, self.x * s + self.y * c)

    def cross(self, o) -> float:
        ox, oy = self._other(o)
        return self.x * oy - self.y * ox

    def orthogonal(self) -> "Vector2":
        return Vector2(self.y, -self.x)

    def aspect(self) -> float:
        return self.x / self.y

    @staticmethod
    def from_angle(angle: float) -> "Vector2":
        return Vector2(math.cos(angle), math.sin(angle))


class Vector2i(_IntOps, _Metric):
    __slots__ = ("x", "y")
    x: int
    y: int
    _fields = ("x", "y")
    _int_type = True
    _float_type = Vector2

    def __init__(self, x: int = 0, y: int = 0):
        self._init(x=_int(x, "x"), y=_int(y, "y"))

    def with_x(self, x: int) -> "Vector2i":
        return Vector2i(x, self.y)

    def with_y(self, y: int) -> "Vector2i":
        return Vector2i(self.x, y)


class Vector3(_Limit, _FloatVec):
    __slots__ = ("x", "y", "z")
    x: float
    y: float
    z: float
    _fields = ("x", "y", "z")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0):
        self._init(x=_num(x, "x"), y=_num(y, "y"), z=_num(z, "z"))

    def with_x(self, x: float) -> "Vector3":
        return Vector3(x, self.y, self.z)

    def with_y(self, y: float) -> "Vector3":
        return Vector3(self.x, y, self.z)

    def with_z(self, z: float) -> "Vector3":
        return Vector3(self.x, self.y, z)

    def cross(self, o) -> "Vector3":
        ox, oy, oz = self._other(o)
        return Vector3(self.y * oz - self.z * oy, self.z * ox - self.x * oz, self.x * oy - self.y * ox)

    def rotated(self, axis, angle: float) -> "Vector3":
        return Basis.from_axis_angle(axis, angle) * self

    def angle_to(self, o) -> float:
        return math.atan2(self.cross(o).length(), self.dot(o))


class Vector3i(_IntOps, _Metric):
    __slots__ = ("x", "y", "z")
    x: int
    y: int
    z: int
    _fields = ("x", "y", "z")
    _int_type = True
    _float_type = Vector3

    def __init__(self, x: int = 0, y: int = 0, z: int = 0):
        self._init(x=_int(x, "x"), y=_int(y, "y"), z=_int(z, "z"))

    def with_x(self, x: int) -> "Vector3i":
        return Vector3i(x, self.y, self.z)

    def with_y(self, y: int) -> "Vector3i":
        return Vector3i(self.x, y, self.z)

    def with_z(self, z: int) -> "Vector3i":
        return Vector3i(self.x, self.y, z)


class Vector4(_FloatVec):
    __slots__ = ("x", "y", "z", "w")
    x: float
    y: float
    z: float
    w: float
    _fields = ("x", "y", "z", "w")

    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0, w: float = 0.0):
        self._init(x=_num(x, "x"), y=_num(y, "y"), z=_num(z, "z"), w=_num(w, "w"))

    def with_x(self, x): return Vector4(x, self.y, self.z, self.w)
    def with_y(self, y): return Vector4(self.x, y, self.z, self.w)
    def with_z(self, z): return Vector4(self.x, self.y, z, self.w)
    def with_w(self, w): return Vector4(self.x, self.y, self.z, w)


class Vector4i(_IntOps, _Metric):
    __slots__ = ("x", "y", "z", "w")
    x: int
    y: int
    z: int
    w: int
    _fields = ("x", "y", "z", "w")
    _int_type = True
    _float_type = Vector4

    def __init__(self, x: int = 0, y: int = 0, z: int = 0, w: int = 0):
        self._init(x=_int(x, "x"), y=_int(y, "y"), z=_int(z, "z"), w=_int(w, "w"))


Vector2.ZERO = Vector2()  # type: ignore[attr-defined]
Vector2.ONE = Vector2(1, 1)  # type: ignore[attr-defined]
Vector2.UP = Vector2(0, -1)  # type: ignore[attr-defined]  # Godot 2D: y grows downward
Vector2.DOWN = Vector2(0, 1)  # type: ignore[attr-defined]
Vector2.LEFT = Vector2(-1, 0)  # type: ignore[attr-defined]
Vector2.RIGHT = Vector2(1, 0)  # type: ignore[attr-defined]
Vector3.ZERO = Vector3()  # type: ignore[attr-defined]
Vector3.ONE = Vector3(1, 1, 1)  # type: ignore[attr-defined]
Vector3.UP = Vector3(0, 1, 0)  # type: ignore[attr-defined]
Vector3.DOWN = Vector3(0, -1, 0)  # type: ignore[attr-defined]
Vector3.LEFT = Vector3(-1, 0, 0)  # type: ignore[attr-defined]
Vector3.RIGHT = Vector3(1, 0, 0)  # type: ignore[attr-defined]
Vector3.FORWARD = Vector3(0, 0, -1)  # type: ignore[attr-defined]
Vector3.BACK = Vector3(0, 0, 1)  # type: ignore[attr-defined]


class Color(_Vec):
    """Color(r, g, b, a=1.0) or Color("#rrggbb[aa]"). Components are 32-bit floats in Godot."""
    __slots__ = ("r", "g", "b", "a")
    r: float
    g: float
    b: float
    a: float
    _fields = ("r", "g", "b", "a")

    def __init__(self, r: Any = 0.0, g: float = 0.0, b: float = 0.0, a: float = 1.0):
        if isinstance(r, str):
            r, g, b, a2 = Color._parse_html(r)
            a = a2 if a == 1.0 else a
        self._init(r=_num(r, "r"), g=_num(g, "g"), b=_num(b, "b"), a=_num(a, "a"))

    @staticmethod
    def _parse_html(s: str) -> tuple[float, float, float, float]:
        h = s[1:] if s.startswith("#") else s
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) not in (6, 8) or any(c not in "0123456789abcdefABCDEF" for c in h):
            raise UnsupportedValue(f"invalid HTML color {s!r}: use #rgb, #rgba, #rrggbb or #rrggbbaa")
        vals = [int(h[i:i + 2], 16) / 255.0 for i in range(0, len(h), 2)]
        if len(vals) == 3:
            vals.append(1.0)
        return vals[0], vals[1], vals[2], vals[3]

    @staticmethod
    def html(s: str) -> "Color":
        return Color(s)

    def to_html(self, with_alpha: bool = True) -> str:
        def c(x: float) -> str:
            return f"{int(_clamp(_round(x * 255), 0, 255)):02x}"   # halves round up, as in Godot
        out = c(self.r) + c(self.g) + c(self.b)
        return out + c(self.a) if with_alpha else out

    def with_r(self, r): return Color(r, self.g, self.b, self.a)
    def with_g(self, g): return Color(self.r, g, self.b, self.a)
    def with_b(self, b): return Color(self.r, self.g, b, self.a)
    def with_a(self, a): return Color(self.r, self.g, self.b, a)

    def __neg__(self) -> "Color":
        """Godot's -Color is the inverted colour, 1 - c per component (alpha included)."""
        return Color(1 - self.r, 1 - self.g, 1 - self.b, 1 - self.a)

    def lerp(self, to: "Color", weight: float) -> "Color":
        return self._make(a + (b - a) * weight for a, b in zip(self, self._other(to)))

    def is_equal_approx(self, o: "Color") -> bool:
        return all(is_equal_approx(a, b) for a, b in zip(self, self._other(o)))

    def clamp(self, min: Any = None, max: Any = None) -> "Color":
        """Component-wise, by default to 0..1 (Godot's Color.clamp())."""
        lo = self._other(min if min is not None else Color(0, 0, 0, 0))
        hi = self._other(max if max is not None else Color(1, 1, 1, 1))
        return self._make(_clamp(a, b, c) for a, b, c in zip(self, lo, hi))

    def lightened(self, amount: float) -> "Color":
        return Color(self.r + (1 - self.r) * amount, self.g + (1 - self.g) * amount,
                     self.b + (1 - self.b) * amount, self.a)

    def darkened(self, amount: float) -> "Color":
        return Color(self.r * (1 - amount), self.g * (1 - amount), self.b * (1 - amount), self.a)


class Quaternion(_Value):
    __slots__ = ("x", "y", "z", "w")
    x: float
    y: float
    z: float
    w: float
    _fields = ("x", "y", "z", "w")

    def __init__(self, x: Any = 0.0, y: Any = 0.0, z: float = 0.0, w: float = 1.0):
        # Godot's Quaternion(axis: Vector3, angle: float) overload.
        if isinstance(x, Vector3) or (isinstance(x, tuple) and len(x) == 3):
            q = Quaternion.from_axis_angle(x, _num(y, "angle"))
            x, y, z, w = q.x, q.y, q.z, q.w
        self._init(x=_num(x, "x"), y=_num(y, "y"), z=_num(z, "z"), w=_num(w, "w"))

    def __iter__(self):
        return iter(self._tuple())

    @staticmethod
    def from_axis_angle(axis, angle: float) -> "Quaternion":
        ax = Vector3(*axis)
        if not ax.is_normalized():
            raise ValueError(f"rotation axis {ax} must be normalized (Godot refuses it too)")
        s = math.sin(angle * 0.5)
        return Quaternion(ax.x * s, ax.y * s, ax.z * s, math.cos(angle * 0.5))

    def length(self) -> float:
        return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2 + self.w ** 2)

    def normalized(self) -> "Quaternion":
        n = self.length()
        return Quaternion(self.x / n, self.y / n, self.z / n, self.w / n)

    def inverse(self) -> "Quaternion":
        return Quaternion(-self.x, -self.y, -self.z, self.w)

    def __mul__(self, o):
        if isinstance(o, Quaternion):
            x, y, z, w = self.x, self.y, self.z, self.w
            return Quaternion(w * o.x + x * o.w + y * o.z - z * o.y,
                              w * o.y + y * o.w + z * o.x - x * o.z,
                              w * o.z + z * o.w + x * o.y - y * o.x,
                              w * o.w - x * o.x - y * o.y - z * o.z)
        if isinstance(o, Vector3):
            return Basis.from_quaternion(self) * o
        if isinstance(o, (int, float)):
            return Quaternion(self.x * o, self.y * o, self.z * o, self.w * o)
        return NotImplemented

    def is_equal_approx(self, o: "Quaternion") -> bool:
        return all(is_equal_approx(a, b) for a, b in zip(self._tuple(), o._tuple()))

    def get_euler(self, order: int = 2) -> Vector3:
        return Basis.from_quaternion(self).get_euler(order)


class Basis(_Value):
    """3x3 matrix stored as columns x, y, z, as Godot exposes them."""
    __slots__ = ("x", "y", "z")
    x: Vector3
    y: Vector3
    z: Vector3
    _fields = ("x", "y", "z")

    def __init__(self, x: Any = None, y: Any = None, z: Any = None):
        # Godot's Basis(quaternion) and Basis(axis: Vector3, angle: float) overloads.
        if isinstance(x, Quaternion) and y is None and z is None:
            x, y, z = Basis.from_quaternion(x)._tuple()
        elif x is not None and isinstance(y, (int, float)) and not isinstance(y, bool) and z is None:
            x, y, z = Basis.from_axis_angle(x, y)._tuple()
        self._init(x=Vector3(*x) if x is not None else Vector3(1, 0, 0),
                   y=Vector3(*y) if y is not None else Vector3(0, 1, 0),
                   z=Vector3(*z) if z is not None else Vector3(0, 0, 1))

    @staticmethod
    def from_rows(r0, r1, r2) -> "Basis":
        return Basis(Vector3(r0[0], r1[0], r2[0]), Vector3(r0[1], r1[1], r2[1]),
                     Vector3(r0[2], r1[2], r2[2]))

    def rows(self) -> tuple[Vector3, Vector3, Vector3]:
        x, y, z = self.x, self.y, self.z
        return Vector3(x.x, y.x, z.x), Vector3(x.y, y.y, z.y), Vector3(x.z, y.z, z.z)

    @staticmethod
    def from_axis_angle(axis, angle: float) -> "Basis":
        a = Vector3(*axis)
        if not a.is_normalized():
            raise ValueError(f"rotation axis {a} must be normalized (Godot refuses it too)")
        c, s = math.cos(angle), math.sin(angle)
        t = 1 - c
        x, y, z = a.x, a.y, a.z
        return Basis.from_rows(
            (t * x * x + c, t * x * y - s * z, t * x * z + s * y),
            (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
            (t * x * z - s * y, t * y * z + s * x, t * z * z + c))

    @staticmethod
    def from_quaternion(q: Quaternion) -> "Basis":
        d = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w
        s = 2.0 / d
        xs, ys, zs = q.x * s, q.y * s, q.z * s
        wx, wy, wz = q.w * xs, q.w * ys, q.w * zs
        xx, xy, xz = q.x * xs, q.x * ys, q.x * zs
        yy, yz, zz = q.y * ys, q.y * zs, q.z * zs
        return Basis.from_rows((1.0 - (yy + zz), xy - wz, xz + wy),
                               (xy + wz, 1.0 - (xx + zz), yz - wx),
                               (xz - wy, yz + wx, 1.0 - (xx + yy)))

    @staticmethod
    def from_euler(euler, order: int = 2) -> "Basis":
        """order: Godot EulerOrder (0 XYZ, 1 XZY, 2 YXZ (default), 3 YZX, 4 ZXY, 5 ZYX)."""
        ex, ey, ez = Vector3(*euler)
        c, s = math.cos(ex), math.sin(ex)
        xm = Basis.from_rows((1, 0, 0), (0, c, -s), (0, s, c))
        c, s = math.cos(ey), math.sin(ey)
        ym = Basis.from_rows((c, 0, s), (0, 1, 0), (-s, 0, c))
        c, s = math.cos(ez), math.sin(ez)
        zm = Basis.from_rows((c, -s, 0), (s, c, 0), (0, 0, 1))
        return {0: lambda: xm * ym * zm, 1: lambda: xm * zm * ym, 2: lambda: ym * xm * zm,
                3: lambda: ym * zm * xm, 4: lambda: zm * xm * ym, 5: lambda: zm * ym * xm}[order]()

    @staticmethod
    def from_scale(scale) -> "Basis":
        sx, sy, sz = Vector3(*scale)
        return Basis(Vector3(sx, 0, 0), Vector3(0, sy, 0), Vector3(0, 0, sz))

    @staticmethod
    def looking_at(target, up=None, use_model_front: bool = False) -> "Basis":
        up = Vector3(0, 1, 0) if up is None else Vector3(*up)
        target = Vector3(*target)
        # Godot refuses these (and returns an identity Basis with an error): a zero basis
        # here would silently break whatever uses it, such as a camera.
        if target.is_zero_approx():
            raise ValueError("looking_at: the target vector can't be zero")
        if up.is_zero_approx():
            raise ValueError("looking_at: the up vector can't be zero")
        vz = target.normalized()
        if not use_model_front:
            vz = -vz
        vx = up.cross(vz)
        if vx.is_zero_approx():
            raise ValueError("looking_at: the target vector and up vector can't be parallel "
                             "to each other (pass another up vector)")
        vx = vx.normalized()
        vy = vz.cross(vx)
        return Basis(vx, vy, vz)

    def __mul__(self, o):
        if isinstance(o, Basis):
            r = self.rows()
            cols = []
            for c in (o.x, o.y, o.z):
                cols.append(Vector3(r[0].dot(c), r[1].dot(c), r[2].dot(c)))
            return Basis(*cols)
        if isinstance(o, Vector3):
            return self.x * o.x + self.y * o.y + self.z * o.z
        if isinstance(o, (int, float)) and not isinstance(o, bool):
            return Basis(self.x * o, self.y * o, self.z * o)
        return NotImplemented

    def transposed(self) -> "Basis":
        return Basis(*self.rows())

    def determinant(self) -> float:
        return self.x.dot(self.y.cross(self.z))

    def inverse(self) -> "Basis":
        det = self.determinant()
        if det == 0:
            raise ZeroDivisionError("Basis is singular")
        r0, r1, r2 = self.y.cross(self.z), self.z.cross(self.x), self.x.cross(self.y)
        return Basis.from_rows(r0 * (1 / det), r1 * (1 / det), r2 * (1 / det))

    def orthonormalized(self) -> "Basis":
        x = self.x.normalized()
        y = (self.y - x * x.dot(self.y)).normalized()
        z = (self.z - x * x.dot(self.z) - y * y.dot(self.z)).normalized()
        return Basis(x, y, z)

    def get_scale(self) -> Vector3:
        sign = 1.0 if self.determinant() >= 0 else -1.0
        return Vector3(self.x.length(), self.y.length(), self.z.length()) * sign

    def scaled(self, scale) -> "Basis":
        return Basis.from_scale(scale) * self

    def rotated(self, axis, angle: float) -> "Basis":
        return Basis.from_axis_angle(axis, angle) * self

    def get_euler(self, order: int = 2) -> Vector3:
        """Euler angles for a Godot EulerOrder (default 2, YXZ), from the matrix as it is.

        Like Godot, this does not orthonormalize first: for a scaled or skewed basis call
        orthonormalized() (or use get_rotation_quaternion() in the engine) to get the rotation.
        """
        m = self.rows()
        e = 1 - CMP_EPSILON
        half = math.pi / 2
        atan2, asin = math.atan2, math.asin
        if order == 0:      # XYZ
            sy = m[0][2]
            if sy >= e:
                return Vector3(atan2(m[2][1], m[1][1]), half, 0)
            if sy <= -e:
                return Vector3(atan2(m[2][1], m[1][1]), -half, 0)
            if m[1][0] == 0 and m[0][1] == 0 and m[1][2] == 0 and m[2][1] == 0 and m[1][1] == 1:
                return Vector3(0, atan2(m[0][2], m[0][0]), 0)
            return Vector3(atan2(-m[1][2], m[2][2]), asin(sy), atan2(-m[0][1], m[0][0]))
        if order == 1:      # XZY
            sz = m[0][1]
            if sz >= e:
                return Vector3(-atan2(m[1][2], m[2][2]), 0, -half)
            if sz <= -e:
                return Vector3(-atan2(m[1][2], m[2][2]), 0, half)
            return Vector3(atan2(m[2][1], m[1][1]), atan2(m[0][2], m[0][0]), asin(-sz))
        if order == 2:      # YXZ
            m12 = m[1][2]
            if m12 >= e:
                return Vector3(-half, -atan2(m[0][1], m[0][0]), 0)
            if m12 <= -e:
                return Vector3(half, atan2(m[0][1], m[0][0]), 0)
            if m[1][0] == 0 and m[0][1] == 0 and m[0][2] == 0 and m[2][0] == 0 and m[0][0] == 1:
                return Vector3(atan2(-m12, m[1][1]), 0, 0)
            return Vector3(asin(-m12), atan2(m[0][2], m[2][2]), atan2(m[1][0], m[1][1]))
        if order == 3:      # YZX
            sz = m[1][0]
            if sz >= e:
                return Vector3(atan2(m[2][1], m[2][2]), 0, half)
            if sz <= -e:
                return Vector3(atan2(m[2][1], m[2][2]), 0, -half)
            return Vector3(atan2(-m[1][2], m[1][1]), atan2(-m[2][0], m[0][0]), asin(sz))
        if order == 4:      # ZXY
            sx = m[2][1]
            if sx >= e:
                return Vector3(half, atan2(m[0][2], m[0][0]), 0)
            if sx <= -e:
                return Vector3(-half, atan2(m[0][2], m[0][0]), 0)
            return Vector3(asin(sx), atan2(-m[2][0], m[2][2]), atan2(-m[0][1], m[1][1]))
        if order == 5:      # ZYX
            sy = m[2][0]
            if sy >= e:
                return Vector3(0, -half, -atan2(m[0][1], m[1][1]))
            if sy <= -e:
                return Vector3(0, half, -atan2(m[0][1], m[1][1]))
            return Vector3(atan2(m[2][1], m[2][2]), asin(-sy), atan2(m[1][0], m[0][0]))
        raise ValueError(f"order must be a Godot EulerOrder 0..5, got {order!r}")

    def is_equal_approx(self, o: "Basis") -> bool:
        return self.x.is_equal_approx(o.x) and self.y.is_equal_approx(o.y) and self.z.is_equal_approx(o.z)

    def with_x(self, x): return Basis(x, self.y, self.z)
    def with_y(self, y): return Basis(self.x, y, self.z)
    def with_z(self, z): return Basis(self.x, self.y, z)


Basis.IDENTITY = Basis()  # type: ignore[attr-defined]


class Transform3D(_Value):
    __slots__ = ("basis", "origin")
    basis: Basis
    origin: Vector3
    _fields = ("basis", "origin")

    def __init__(self, basis: Any = None, origin: Any = None):
        self._init(basis=basis if isinstance(basis, Basis) else (Basis(*basis) if basis is not None else Basis()),
                   origin=Vector3(*origin) if origin is not None else Vector3())

    def __mul__(self, o):
        if isinstance(o, Transform3D):
            return Transform3D(self.basis * o.basis, self * o.origin)
        if isinstance(o, Vector3):
            return self.basis * o + self.origin
        return NotImplemented

    def affine_inverse(self) -> "Transform3D":
        inv = self.basis.inverse()
        return Transform3D(inv, -(inv * self.origin))

    def inverse(self) -> "Transform3D":
        inv = self.basis.transposed()
        return Transform3D(inv, -(inv * self.origin))

    def translated(self, offset) -> "Transform3D":
        return Transform3D(self.basis, self.origin + Vector3(*offset))

    def translated_local(self, offset) -> "Transform3D":
        return Transform3D(self.basis, self.origin + self.basis * Vector3(*offset))

    def rotated(self, axis, angle: float) -> "Transform3D":
        return Transform3D(Basis.from_axis_angle(axis, angle), Vector3()) * self

    def rotated_local(self, axis, angle: float) -> "Transform3D":
        return Transform3D(self.basis * Basis.from_axis_angle(axis, angle), self.origin)

    def scaled(self, scale) -> "Transform3D":
        b = Basis.from_scale(scale)
        return Transform3D(b * self.basis, b * self.origin)

    def looking_at(self, target, up=None, use_model_front: bool = False) -> "Transform3D":
        return Transform3D(Basis.looking_at(Vector3(*target) - self.origin, up, use_model_front), self.origin)

    def with_origin(self, origin) -> "Transform3D":
        return Transform3D(self.basis, Vector3(*origin))

    def with_basis(self, basis: Basis) -> "Transform3D":
        return Transform3D(basis, self.origin)

    def is_equal_approx(self, o: "Transform3D") -> bool:
        return self.basis.is_equal_approx(o.basis) and self.origin.is_equal_approx(o.origin)


Transform3D.IDENTITY = Transform3D()  # type: ignore[attr-defined]


class Transform2D(_Value):
    """Columns x, y and origin, as Godot exposes them."""
    __slots__ = ("x", "y", "origin")
    x: Vector2
    y: Vector2
    origin: Vector2
    _fields = ("x", "y", "origin")

    def __init__(self, x: Any = None, y: Any = None, origin: Any = None):
        self._init(x=Vector2(*x) if x is not None else Vector2(1, 0),
                   y=Vector2(*y) if y is not None else Vector2(0, 1),
                   origin=Vector2(*origin) if origin is not None else Vector2())

    @staticmethod
    def from_rotation(rotation: float, position: Any = (0, 0)) -> "Transform2D":
        c, s = math.cos(rotation), math.sin(rotation)
        return Transform2D(Vector2(c, s), Vector2(-s, c), Vector2(*position))

    def get_rotation(self) -> float:
        return math.atan2(self.x.y, self.x.x)

    def __mul__(self, o):
        if isinstance(o, Vector2):
            return self.x * o.x + self.y * o.y + self.origin
        if isinstance(o, Transform2D):
            return Transform2D(self.x * o.x.x + self.y * o.x.y, self.x * o.y.x + self.y * o.y.y, self * o.origin)
        return NotImplemented

    def affine_inverse(self) -> "Transform2D":
        det = self.x.x * self.y.y - self.x.y * self.y.x
        idet = 1.0 / det
        nx = Vector2(self.y.y * idet, -self.x.y * idet)
        ny = Vector2(-self.y.x * idet, self.x.x * idet)
        t = Transform2D(nx, ny, Vector2())
        return Transform2D(nx, ny, -(t * self.origin))

    def translated(self, offset) -> "Transform2D":
        return Transform2D(self.x, self.y, self.origin + Vector2(*offset))

    def with_origin(self, origin) -> "Transform2D":
        return Transform2D(self.x, self.y, Vector2(*origin))

    def is_equal_approx(self, o: "Transform2D") -> bool:
        return self.x.is_equal_approx(o.x) and self.y.is_equal_approx(o.y) and self.origin.is_equal_approx(o.origin)


Transform2D.IDENTITY = Transform2D()  # type: ignore[attr-defined]


class Rect2(_Value):
    """Rect2(position, size) or Rect2(x, y, width, height)."""
    __slots__ = ("position", "size")
    position: Vector2
    size: Vector2
    _fields = ("position", "size")
    _vec = Vector2

    def __init__(self, *args: Any, position: Any = None, size: Any = None):
        if len(args) == 4:
            position, size = (args[0], args[1]), (args[2], args[3])
        elif len(args) == 2:
            position, size = args
        elif args:
            raise TypeError(f"{type(self).__name__}() takes (position, size) or (x, y, width, height)")
        self._init(position=self._vec(*(position or (0, 0))), size=self._vec(*(size or (0, 0))))

    def replace(self, **kw):
        return type(self)(kw.get("position", self.position), kw.get("size", self.size))

    @property
    def end(self):
        return self.position + self.size

    def has_point(self, p) -> bool:
        p = self._vec(*p)
        e = self.end
        return self.position.x <= p.x < e.x and self.position.y <= p.y < e.y

    def get_center(self):
        return self.position + self.size / 2


class Rect2i(Rect2):
    __slots__ = ()
    _vec = Vector2i


class Plane(_Value):
    """Plane(normal, d) or Plane(a, b, c, d)."""
    __slots__ = ("normal", "d")
    normal: Vector3
    d: float
    _fields = ("normal", "d")

    def __init__(self, *args: Any, normal: Any = None, d: float = 0.0):
        if len(args) == 4:
            normal, d = (args[0], args[1], args[2]), args[3]
        elif len(args) == 2:
            normal, d = args
        elif len(args) == 1:
            normal = args[0]
        self._init(normal=Vector3(*(normal or (0, 0, 0))), d=_num(d, "d"))   # Plane() is all zero, as in Godot

    def replace(self, **kw):
        return Plane(kw.get("normal", self.normal), kw.get("d", self.d))

    def distance_to(self, p) -> float:
        return self.normal.dot(p) - self.d


class AABB(_Value):
    __slots__ = ("position", "size")
    position: Vector3
    size: Vector3
    _fields = ("position", "size")

    def __init__(self, position: Any = None, size: Any = None):
        self._init(position=Vector3(*(position or (0, 0, 0))), size=Vector3(*(size or (0, 0, 0))))

    @property
    def end(self) -> Vector3:
        return self.position + self.size

    def get_center(self) -> Vector3:
        return self.position + self.size / 2


class Projection(_Value):
    """4x4 matrix as columns x, y, z, w (Vector4)."""
    __slots__ = ("x", "y", "z", "w")
    x: Vector4
    y: Vector4
    z: Vector4
    w: Vector4
    _fields = ("x", "y", "z", "w")

    def __init__(self, x: Any = None, y: Any = None, z: Any = None, w: Any = None):
        self._init(x=Vector4(*(x or (1, 0, 0, 0))), y=Vector4(*(y or (0, 1, 0, 0))),
                   z=Vector4(*(z or (0, 0, 1, 0))), w=Vector4(*(w or (0, 0, 0, 1))))


# --- containers and other values -----------------------------------------------------

class TypeDesc(NamedTuple):
    """Element type of a typed Array or Dictionary: Variant type, class name, script path."""
    builtin: int
    class_name: str = ""
    script: str | None = None

    def __repr__(self) -> str:
        if self.script:
            return f"TypeDesc(script={self.script!r})"
        if self.class_name:
            return f"TypeDesc({self.class_name!r})"
        return f"TypeDesc({VARIANT_TYPE_NAMES.get(self.builtin, self.builtin)})"


VARIANT_TYPE_NAMES = {
    0: "Nil", 1: "bool", 2: "int", 3: "float", 4: "String", 5: "Vector2", 6: "Vector2i",
    7: "Rect2", 8: "Rect2i", 9: "Vector3", 10: "Vector3i", 11: "Transform2D", 12: "Vector4",
    13: "Vector4i", 14: "Plane", 15: "Quaternion", 16: "AABB", 17: "Basis", 18: "Transform3D",
    19: "Projection", 20: "Color", 21: "StringName", 22: "NodePath", 23: "RID", 24: "Object",
    25: "Callable", 26: "Signal", 27: "Dictionary", 28: "Array", 29: "PackedByteArray",
    30: "PackedInt32Array", 31: "PackedInt64Array", 32: "PackedFloat32Array",
    33: "PackedFloat64Array", 34: "PackedStringArray", 35: "PackedVector2Array",
    36: "PackedVector3Array", 37: "PackedColorArray", 38: "PackedVector4Array",
}
VARIANT_TYPE_IDS = {v: k for k, v in VARIANT_TYPE_NAMES.items()}
TYPE_OBJECT = 24


def type_desc(of: Any) -> TypeDesc:
    """TypeDesc from a TypeDesc, a Variant type name ('int', 'Vector3'), a Python type
    (int, float, str, bool, Vector3, ...), an engine class name ('Node') or proxy class."""
    if isinstance(of, TypeDesc):
        return of
    py = {int: "int", float: "float", str: "String", bool: "bool"}
    if isinstance(of, type):
        if of in py:
            of = py[of]
        elif hasattr(of, "_godot_class"):
            return TypeDesc(TYPE_OBJECT, of._godot_class)
        else:
            of = of.__name__
    if isinstance(of, str):
        if of in VARIANT_TYPE_IDS:
            return TypeDesc(VARIANT_TYPE_IDS[of])
        if of.startswith("res://"):
            return TypeDesc(TYPE_OBJECT, "", of)
        return TypeDesc(TYPE_OBJECT, of)
    raise UnsupportedValue(f"cannot use {of!r} as a container element type")


class TypedArray(list):
    """Godot typed Array, e.g. TypedArray([node_a, node_b], of="Node") for Array[Node]."""

    def __init__(self, items: Iterable = (), of: Any = "Variant"):
        super().__init__(items)
        self.of = type_desc(of) if of != "Variant" else TypeDesc(0)

    def __repr__(self) -> str:
        return f"TypedArray({list.__repr__(self)}, of={self.of!r})"

    def __eq__(self, o: Any) -> bool:
        return list.__eq__(self, o) and (not isinstance(o, TypedArray) or o.of == self.of)

    __hash__ = None  # type: ignore[assignment]


class TypedDict(dict):
    """Godot typed Dictionary, e.g. TypedDict({"a": 1}, key=str, value=int)."""

    def __init__(self, items: Any = (), key: Any = "Variant", value: Any = "Variant"):
        super().__init__(items)
        self.key = type_desc(key) if key != "Variant" else TypeDesc(0)
        self.value = type_desc(value) if value != "Variant" else TypeDesc(0)

    def __repr__(self) -> str:
        return f"TypedDict({dict.__repr__(self)}, key={self.key!r}, value={self.value!r})"


class _Packed(list):
    """Godot packed array. Accepts any iterable, including numpy arrays: gd.PackedVector3Array(
    np_points) takes an (n, 3) array, gd.PackedFloat32Array(heights.ravel()) a flat one.
    .to_numpy() gives a numpy array back. Numeric packed arrays travel as raw bytes."""
    __slots__ = ()
    _elem: Callable[[Any], Any] = staticmethod(lambda v: v)
    _width = 0          # components per element for vector/colour arrays
    _dtype = ""         # numpy dtype for to_numpy()

    def __init__(self, items: Iterable = ()):
        if hasattr(items, "__array_interface__") or hasattr(items, "__array__"):
            items = _from_numpy(items, self._width, type(self).__name__)
            if self._width:
                vt = _PACKED_FLAT[type(self).__name__][1]
                super().__init__(_fast_many(vt, items, self._width))
                return
        super().__init__(self._elem(v) for v in items)

    @classmethod
    def _trusted(cls, items: list) -> Any:
        """Build from values already of the right type (decoded from the wire)."""
        out = cls.__new__(cls)
        list.extend(out, items)
        return out

    def to_numpy(self) -> Any:
        """A numpy copy: shape (n,) for number arrays, (n, components) for vectors and colours."""
        import numpy as np
        if self._width:
            vt: Any = _PACKED_FLAT[type(self).__name__][1]
            fields = vt._fields
            flat = [getattr(e, f) for e in self for f in fields]
            return np.array(flat, dtype=self._dtype or np.float64).reshape(-1, self._width)
        return np.array(list(self), dtype=self._dtype or None)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({list.__repr__(self)})"


def _fast(cls: Any, vals: Any) -> Any:
    """A value type from components already known to be floats (decoded or from numpy)."""
    o = object.__new__(cls)
    for f, x in zip(cls._fields, vals):
        object.__setattr__(o, f, x)
    return o


def _fast_many(cls: Any, nums: list, w: int) -> list:
    """Value types from a flat list of floats, w components each: the bulk form of _fast."""
    new, sa, fields = object.__new__, object.__setattr__, cls._fields
    out: list[Any] = []
    append = out.append
    if w == 2:
        fx, fy = fields
        for i in range(0, len(nums), 2):
            o = new(cls); sa(o, fx, nums[i]); sa(o, fy, nums[i + 1]); append(o)
    elif w == 3:
        fx, fy, fz = fields
        for i in range(0, len(nums), 3):
            o = new(cls); sa(o, fx, nums[i]); sa(o, fy, nums[i + 1]); sa(o, fz, nums[i + 2]); append(o)
    else:
        fx, fy, fz, fw = fields
        for i in range(0, len(nums), 4):
            o = new(cls)
            sa(o, fx, nums[i]); sa(o, fy, nums[i + 1]); sa(o, fz, nums[i + 2]); sa(o, fw, nums[i + 3])
            append(o)
    return out


class Wire:
    """A packed array already encoded for the wire, made from numpy by packed_wire().

    The geometry helpers send large arrays this way: the numbers go from numpy to the
    socket without becoming Python objects. It is write-only: Python cannot read it back
    (call .to_packed() for an ordinary packed array). Mostly internal."""
    __slots__ = ("type", "count", "_payload")

    def __init__(self, type_name: str, count: int, payload: dict) -> None:
        self.type, self.count, self._payload = type_name, count, payload

    def __len__(self) -> int:
        return self.count

    def to_packed(self) -> Any:
        return decode(self._payload)

    def __repr__(self) -> str:
        return f"<{self.type} of {self.count} (numpy, sent as raw bytes)>"


def packed_wire(type_name: str, data: Any) -> Wire:
    """numpy data -> a Wire for the packed type `type_name` (PackedVector3Array,
    PackedInt32Array, ...). Same checks and rounding as the packed classes: integers must
    fit, floats round to float32 as Godot does, out-of-range float32 values become infinity."""
    import numpy as np
    a = np.asarray(data)
    if type_name in _PACKED_FLAT:
        w = _PACKED_FLAT[type_name][2]
        if a.ndim == 1 and a.size % w == 0:
            a = a.reshape(-1, w)
        if a.ndim != 2 or a.shape[1] != w:
            raise UnsupportedValue(f"{type_name} needs an (n, {w}) array, got shape {a.shape}")
        if not (np.issubdtype(a.dtype, np.floating) or np.issubdtype(a.dtype, np.integer)) or a.dtype == np.bool_:
            raise UnsupportedValue(f"{type_name} needs numbers, got dtype {a.dtype}")
        with np.errstate(over="ignore"):
            b = np.ascontiguousarray(a, dtype="<f4")
        return Wire(type_name, len(a), {"type": type_name, "f": 4,
                                        "raw": base64.b64encode(b.tobytes()).decode("ascii")})
    code = _PACKED_CODE.get(type_name)
    if code is None:
        raise UnsupportedValue(f"no numpy wire form for {type_name}")
    a = a.reshape(-1)
    if code in "iq":
        if a.dtype == np.bool_ or not (np.issubdtype(a.dtype, np.integer) or a.size == 0):
            if np.issubdtype(a.dtype, np.floating) and np.all(np.mod(a, 1) == 0):
                a = a.astype(np.int64)
            else:
                raise UnsupportedValue(f"{type_name} needs integers, got dtype {a.dtype}")
        lo, hi = (-(2 ** 31), 2 ** 31 - 1) if code == "i" else (INT64_MIN, INT64_MAX)
        if a.size and (int(a.min()) < lo or int(a.max()) > hi):
            raise UnsupportedValue(f"{type_name} values must fit {'32' if code == 'i' else '64'}-bit integers")
        b = np.ascontiguousarray(a, dtype="<i4" if code == "i" else "<i8")
    else:
        with np.errstate(over="ignore"):
            b = np.ascontiguousarray(a, dtype="<f4" if code == "f" else "<f8")
    return Wire(type_name, len(a), {"type": type_name, "raw": base64.b64encode(b.tobytes()).decode("ascii")})


def _from_numpy(a: Any, width: int, what: str) -> list:
    import numpy as np
    arr = np.asarray(a)
    if width:
        if arr.ndim == 1 and arr.size % width == 0:
            arr = arr.reshape(-1, width)
        if arr.ndim != 2 or arr.shape[1] != width:
            raise UnsupportedValue(f"{what} needs an (n, {width}) array, got shape {arr.shape}")
        return arr.astype(np.float64).ravel().tolist()      # flat: _fast_many groups it
    if arr.ndim != 1:
        arr = arr.ravel()
    if np.issubdtype(arr.dtype, np.integer) or arr.dtype == np.bool_:
        return [int(x) for x in arr.tolist()]
    return [float(x) for x in arr.astype(np.float64).tolist()]


class PackedInt32Array(_Packed):
    __slots__ = ()
    _dtype = "int32"
    _elem = staticmethod(lambda v: _int(v, "element"))


class PackedInt64Array(_Packed):
    __slots__ = ()
    _dtype = "int64"

    @staticmethod
    def _elem(v):
        if isinstance(v, bool) or not isinstance(v, int):
            raise UnsupportedValue(f"PackedInt64Array element must be an int, got {v!r}")
        if not INT64_MIN <= v <= INT64_MAX:
            raise UnsupportedValue(f"{v} does not fit a signed 64-bit integer")
        return v


class PackedFloat32Array(_Packed):
    __slots__ = ()
    _dtype = "float32"
    _elem = staticmethod(lambda v: _num(v, "element"))


class PackedFloat64Array(_Packed):
    __slots__ = ()
    _dtype = "float64"
    _elem = staticmethod(lambda v: _num(v, "element"))


class PackedStringArray(_Packed):
    __slots__ = ()
    _elem = staticmethod(lambda v: v if isinstance(v, str) else _bad_str(v))


def _bad_str(v):
    raise UnsupportedValue(f"PackedStringArray element must be a str, got {v!r}")


class PackedVector2Array(_Packed):
    __slots__ = ()
    _dtype = "float32"
    _width = 2
    _elem = staticmethod(lambda v: v if isinstance(v, Vector2) else Vector2(*v))


class PackedVector3Array(_Packed):
    __slots__ = ()
    _dtype = "float32"
    _width = 3
    _elem = staticmethod(lambda v: v if isinstance(v, Vector3) else Vector3(*v))


class PackedVector4Array(_Packed):
    __slots__ = ()
    _dtype = "float32"
    _width = 4
    _elem = staticmethod(lambda v: v if isinstance(v, Vector4) else Vector4(*v))


class PackedColorArray(_Packed):
    __slots__ = ()
    _dtype = "float32"
    _width = 4
    _elem = staticmethod(lambda v: v if isinstance(v, Color) else Color(*v))


class PackedByteArray(bytes):
    """Godot PackedByteArray. Travels as base64."""

    def __repr__(self) -> str:
        return f"PackedByteArray({bytes.__repr__(self)})"


class Opaque:
    """A value Python cannot use or send back (RID, Callable, Signal)."""

    def __init__(self, type: str, text: str):
        self.type = type
        self.text = text

    def __repr__(self) -> str:
        return f"<{self.type} {self.text}>"


class RID:
    """Godot RID: an id for a server-side resource. Round-trips to the same engine process only."""
    __slots__ = ("id",)
    id: int

    def __init__(self, id: int = 0):
        object.__setattr__(self, "id", int(id))

    def __setattr__(self, k: str, v: Any) -> None:
        raise ImmutableValue("RID values are immutable")

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, RID) and o.id == self.id

    def __hash__(self) -> int:
        return hash(("RID", self.id))

    def is_valid(self) -> bool:
        return self.id != 0

    def __repr__(self) -> str:
        return f"RID({self.id})"


class Callable:
    """Godot Callable bound to an object method: Callable(node, "on_body_entered").
    Only object + method callables travel; a Python function cannot become a Callable."""
    __slots__ = ("object", "method")

    def __init__(self, object: Any, method: str):
        if not isinstance(method, str) or not method:
            raise UnsupportedValue("Callable needs a method name")
        if object is None or callable(object) and not hasattr(object, "_godot_class") and not isinstance(object, Handle):
            raise UnsupportedValue("Callable needs a Godot object and a method name; "
                                   "Python functions cannot be called from Godot")
        self.object = object
        self.method = StringName(method)

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, Callable) and o.object == self.object and o.method == self.method

    def __hash__(self) -> int:
        return hash(("Callable", id(self.object), self.method))

    def __repr__(self) -> str:
        return f"Callable({self.object!r}, {str(self.method)!r})"


class Handle:
    """Opaque reference to an object in the Godot process (low-level API)."""
    __slots__ = ("id", "cls", "kind", "script", "script_class")

    def __init__(self, id: int, cls: str = "", kind: str = "", script: str | None = None,
                 script_class: str | None = None):
        self.id = id
        self.cls = cls
        self.kind = kind
        self.script = script
        self.script_class = script_class

    def __eq__(self, o: Any) -> bool:
        return isinstance(o, Handle) and o.id == self.id

    def __hash__(self) -> int:
        return hash(self.id)

    def __repr__(self) -> str:
        return f"<{self.cls or 'Object'} #{self.id}>"


# --- codec -------------------------------------------------------------------------

_STRUCTS: dict[str, tuple[type, Callable[[Any], list], Callable[[list], Any]]] = {}


def _reg(t: type, flat: Callable[[Any], list], build: Callable[[list], Any]) -> None:
    _STRUCTS[t.__name__] = (t, flat, build)


def _f(v: _Value) -> list:
    return list(v._tuple())


_reg(Vector2, _f, lambda a: Vector2(*a))
_reg(Vector2i, _f, lambda a: Vector2i(*a))
_reg(Vector3, _f, lambda a: Vector3(*a))
_reg(Vector3i, _f, lambda a: Vector3i(*a))
_reg(Vector4, _f, lambda a: Vector4(*a))
_reg(Vector4i, _f, lambda a: Vector4i(*a))
_reg(Color, _f, lambda a: Color(*a))
_reg(Quaternion, _f, lambda a: Quaternion(*a))
_reg(Rect2, lambda v: [*v.position, *v.size], lambda a: Rect2(*a))
_reg(Rect2i, lambda v: [*v.position, *v.size], lambda a: Rect2i(*a))
_reg(Plane, lambda v: [*v.normal, v.d], lambda a: Plane(*a))
_reg(AABB, lambda v: [*v.position, *v.size], lambda a: AABB(a[0:3], a[3:6]))
_reg(Basis, lambda v: [*v.x, *v.y, *v.z], lambda a: Basis(a[0:3], a[3:6], a[6:9]))
_reg(Transform3D, lambda v: [*v.basis.x, *v.basis.y, *v.basis.z, *v.origin],
     lambda a: Transform3D(Basis(a[0:3], a[3:6], a[6:9]), a[9:12]))
_reg(Transform2D, lambda v: [*v.x, *v.y, *v.origin], lambda a: Transform2D(a[0:2], a[2:4], a[4:6]))
_reg(Projection, lambda v: [*v.x, *v.y, *v.z, *v.w],
     lambda a: Projection(a[0:4], a[4:8], a[8:12], a[12:16]))

_PACKED_NUM = {"PackedInt32Array": PackedInt32Array, "PackedInt64Array": PackedInt64Array,
               "PackedFloat32Array": PackedFloat32Array, "PackedFloat64Array": PackedFloat64Array}
_PACKED_FLAT = {"PackedVector2Array": (PackedVector2Array, Vector2, 2),
                "PackedVector3Array": (PackedVector3Array, Vector3, 3),
                "PackedVector4Array": (PackedVector4Array, Vector4, 4),
                "PackedColorArray": (PackedColorArray, Color, 4)}


_PACKED_CODE = {"PackedInt32Array": "i", "PackedInt64Array": "q",
                "PackedFloat32Array": "f", "PackedFloat64Array": "d"}
_SWAP = sys.byteorder != "little"


def _raw(code: str, values: Any) -> str:
    """Numbers -> base64 of little-endian machine values (protocol 3). float32 follows
    IEEE rounding, as Godot's own conversion does; out-of-range values become infinity."""
    a: array[Any] = array(code)
    if code == "f":
        try:
            a.fromlist([float(x) for x in values])
        except OverflowError:
            a = array("f", [x if -3.4028234663852886e38 <= x <= 3.4028234663852886e38 or x != x
                            else math.copysign(math.inf, x) for x in map(float, values)])
    elif code == "d":
        a.fromlist([float(x) for x in values])
    else:
        a.fromlist(list(values))
    if _SWAP:
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode("ascii")


def _unraw(code: str, text: str) -> list:
    a: array[Any] = array(code)
    a.frombytes(base64.b64decode(text))
    if _SWAP:
        a.byteswap()
    return a.tolist()


def enc_int(v: int) -> str:
    if not INT64_MIN <= v <= INT64_MAX:
        raise UnsupportedValue(f"{v} does not fit Godot's signed 64-bit int")
    return f"i:{v}"


def enc_float(v: float) -> str:
    return "d:%d" % struct.unpack("<q", struct.pack("<d", v))[0]


def _enc_num(v: Any) -> str:
    if isinstance(v, bool):
        raise UnsupportedValue("bool is not a number component")
    if isinstance(v, int):
        return enc_int(v)
    return enc_float(float(v))


def dec_num(v: Any) -> int | float:
    if isinstance(v, str):
        if v.startswith("i:"):
            return int(v[2:])
        if v.startswith("d:"):
            return struct.unpack("<d", struct.pack("<q", int(v[2:])))[0]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    raise UnsupportedValue(f"expected a tagged number on the wire, got {v!r}")


def _enc_desc(d: TypeDesc) -> dict:
    out: dict = {"b": d.builtin, "c": d.class_name}
    if d.script:
        out["s"] = d.script
    return out


def encode(value: Any, hook: Callable[[Any], Any] | None = None) -> Any:
    """Python value -> wire value. `hook` encodes objects (proxies, refs) or returns NotImplemented."""
    if hook is not None:
        r = hook(value)
        if r is not NotImplemented:
            return r
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return enc_int(value)
    if isinstance(value, float):
        return enc_float(value)
    if isinstance(value, Wire):
        return value._payload
    if isinstance(value, NodePath):
        return "np:" + str(value)
    if isinstance(value, StringName):
        return "sn:" + str(value)
    if isinstance(value, str):
        return "s:" + value
    if isinstance(value, Handle):
        return {"$h": enc_int(value.id)}
    if isinstance(value, RID):
        return {"type": "RID", "id": enc_int(value.id)}
    if isinstance(value, Callable):
        return {"type": "Callable", "object": encode(value.object, hook), "method": "sn:" + str(value.method)}
    if isinstance(value, _Value):
        _, flat, _ = _STRUCTS[type(value).__name__]
        return {"type": type(value).__name__, "args": [_enc_num(x) for x in flat(value)]}
    if isinstance(value, (PackedByteArray, bytes, bytearray)):
        return {"type": "PackedByteArray", "b64": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, PackedStringArray):
        return {"type": "PackedStringArray", "args": list(value)}
    for name, cls in _PACKED_NUM.items():
        if isinstance(value, cls):
            return {"type": name, "raw": _raw(_PACKED_CODE[name], value)}
    for name, (cls, _vt, _w) in _PACKED_FLAT.items():
        if isinstance(value, cls):
            return {"type": name, "f": 4,
                    "raw": _raw("f", [c for e in value for c in e._tuple()])}
    if isinstance(value, TypedArray):
        if value.of.builtin == 0:
            return [encode(v, hook) for v in value]
        return {"type": "Array", "of": _enc_desc(value.of), "args": [encode(v, hook) for v in value]}
    if isinstance(value, (list, tuple)):
        return [encode(v, hook) for v in value]
    if isinstance(value, dict):
        args: list = []
        for k, v in value.items():
            args.append(encode(k, hook))
            args.append(encode(v, hook))
        out = {"type": "Dictionary", "args": args}
        if isinstance(value, TypedDict) and (value.key.builtin or value.value.builtin):
            out["key"] = _enc_desc(value.key)
            out["value"] = _enc_desc(value.value)
        return out
    if isinstance(value, Opaque):
        raise UnsupportedValue(f"{value.type} values from Godot cannot be sent back to it")
    raise UnsupportedValue(f"cannot send {type(value).__name__} {value!r} to Godot")


def _dec_desc(d: dict) -> TypeDesc:
    return TypeDesc(int(d.get("b", 0)), str(d.get("c", "")), d.get("s") or None)


def decode(value: Any, hook: Callable[[dict], Any] | None = None, as_numpy: bool = False) -> Any:
    """Wire value -> Python value. `hook` turns handle dicts into proxies. as_numpy: numeric
    packed arrays become numpy arrays ((n,) or (n, components)) instead of packed lists."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        tag, sep, rest = value.partition(":")
        if not sep:
            raise UnsupportedValue(f"untagged string on the wire: {value[:40]!r}")
        if tag == "s":
            return rest
        if tag == "i" or tag == "d":
            return dec_num(value)
        if tag == "sn":
            return StringName(rest)
        if tag == "np":
            return NodePath(rest)
        raise UnsupportedValue(f"unknown wire tag {tag!r}")
    if isinstance(value, list):
        return [decode(v, hook, as_numpy) for v in value]
    if isinstance(value, dict):
        if "$h" in value:
            if hook is not None:
                return hook(value)
            return Handle(handle_id(value), value.get("class", ""), value.get("kind", ""),
                          value.get("script"), value.get("script_class"))
        t = value.get("type")
        if "opaque" in value:
            return Opaque(str(t), str(value["opaque"]))
        if t == "RID":
            return RID(int(dec_num(value.get("id", "i:0"))))
        if t == "Callable":
            return Callable(decode(value["object"], hook), decode(value["method"]))
        a = value.get("args", [])
        if t in _STRUCTS:
            return _STRUCTS[t][2]([dec_num(x) for x in a])
        if t == "Array":
            items = [decode(v, hook, as_numpy) for v in a]
            return TypedArray(items, of=_dec_desc(value["of"])) if "of" in value else items
        if t == "Dictionary":
            d = {_hashable(decode(a[i], hook, as_numpy)): decode(a[i + 1], hook, as_numpy) for i in range(0, len(a), 2)}
            if "key" in value:
                return TypedDict(d, key=_dec_desc(value["key"]), value=_dec_desc(value["value"]))
            return d
        if t == "PackedByteArray":
            return PackedByteArray(base64.b64decode(value.get("b64", "")))
        if t == "PackedStringArray":
            return PackedStringArray(a)
        if as_numpy and "raw" in value and (t in _PACKED_NUM or t in _PACKED_FLAT):
            return _numpy_raw(t, value)
        if t in _PACKED_NUM:
            if "raw" in value:
                return _PACKED_NUM[t]._trusted(_unraw(_PACKED_CODE[t], value["raw"]))
            return _PACKED_NUM[t]([dec_num(x) for x in a])
        if t in _PACKED_FLAT:
            cls, vt, w = _PACKED_FLAT[t]
            if "raw" in value:
                nums = _unraw("d" if int(value.get("f", 4)) == 8 else "f", value["raw"])
            else:
                nums = [dec_num(x) for x in a]
            if len(nums) % w:
                raise UnsupportedValue(f"{t} needs a multiple of {w} numbers")
            return cls._trusted(_fast_many(vt, nums, w))
        raise UnsupportedValue(f"unknown wire type {t!r}")
    raise UnsupportedValue(f"unexpected wire value {value!r}")


def _numpy_raw(t: str, value: dict) -> Any:
    import numpy as np
    raw = base64.b64decode(value["raw"])
    if t in _PACKED_NUM:
        return np.frombuffer(raw, dtype={"i": "<i4", "q": "<i8", "f": "<f4", "d": "<f8"}[_PACKED_CODE[t]]).copy()
    w = _PACKED_FLAT[t][2]
    a = np.frombuffer(raw, dtype="<f8" if int(value.get("f", 4)) == 8 else "<f4")
    if a.size % w:
        raise UnsupportedValue(f"{t} needs a multiple of {w} numbers")
    return a.reshape(-1, w).copy()


def handle_id(d: dict) -> int:
    h = d["$h"]
    return int(dec_num(h)) if isinstance(h, str) else int(h)


def _hashable(v: Any) -> Any:
    if isinstance(v, list):
        return tuple(_hashable(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, _hashable(x)) for k, x in v.items()))
    return v


# Coercion from convenient Python values (tuples, hex strings) to the declared Godot type.
_COERCE: dict[str, Callable[[Any], Any]] = {
    "Vector2": lambda v: Vector2(*v), "Vector2i": lambda v: Vector2i(*v),
    "Vector3": lambda v: Vector3(*v), "Vector3i": lambda v: Vector3i(*v),
    "Vector4": lambda v: Vector4(*v), "Vector4i": lambda v: Vector4i(*v),
    "Color": lambda v: Color(v) if isinstance(v, str) else Color(*v),
    "Quaternion": lambda v: Quaternion(*v), "Rect2": lambda v: Rect2(*v), "Rect2i": lambda v: Rect2i(*v),
    "AABB": lambda v: AABB(*v), "Plane": lambda v: Plane(*v),
    "StringName": lambda v: StringName(v), "NodePath": lambda v: NodePath(v),
    "PackedByteArray": lambda v: PackedByteArray(bytes(v)), "PackedInt32Array": PackedInt32Array,
    "PackedInt64Array": PackedInt64Array, "PackedFloat32Array": PackedFloat32Array,
    "PackedFloat64Array": PackedFloat64Array, "PackedStringArray": PackedStringArray,
    "PackedVector2Array": PackedVector2Array, "PackedVector3Array": PackedVector3Array,
    "PackedVector4Array": PackedVector4Array, "PackedColorArray": PackedColorArray,
}


def coerce(value: Any, type_name: str, what: str = "value") -> Any:
    """Convert `value` to the Godot type `type_name` when the conversion is unambiguous.
    Tuples and lists of the right length become vectors; "#hex" strings become Colors;
    ints become floats for float targets. Anything else is passed through unchanged, or
    rejected with UnsupportedValue when it clearly does not fit."""
    if value is None or type_name in ("", "Variant"):
        return value
    if isinstance(value, Wire):
        if value.type != type_name:
            raise UnsupportedValue(f"{what} expects {type_name}, got {value!r}")
        return value
    if type_name == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise UnsupportedValue(f"{what} expects a float, got {type(value).__name__} {value!r}")
        return float(value)
    if type_name == "int" or type_name.startswith("enum::") or type_name.startswith("bitfield::"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise UnsupportedValue(f"{what} expects an int, got {type(value).__name__} {value!r}")
        return int(value)
    if type_name == "bool":
        if not isinstance(value, bool):
            raise UnsupportedValue(f"{what} expects a bool, got {type(value).__name__} {value!r}")
        return value
    if type_name == "String":
        if not isinstance(value, str):
            raise UnsupportedValue(f"{what} expects a str, got {type(value).__name__} {value!r}")
        return value
    conv = _COERCE.get(type_name)
    if conv is not None:
        target = _STRUCTS.get(type_name, (None,))[0]
        if target is not None and isinstance(value, target):
            return value
        if isinstance(value, (StringName, NodePath)) and type_name in ("StringName", "NodePath"):
            return conv(value)
        if (isinstance(value, (tuple, list)) and target is not None and issubclass(target, _Vec)
                and len(value) != len(target._fields)):
            raise UnsupportedValue(f"{what} expects {type_name} ({len(target._fields)} components), "
                                   f"got {len(value)} values {tuple(value)!r}")
        if isinstance(value, (tuple, list, str, bytes, bytearray)) or type_name.startswith("Packed"):
            try:
                return conv(value)
            except (TypeError, ValueError) as e:
                raise UnsupportedValue(f"{what} expects {type_name}; cannot convert {value!r}: {e}") from None
        raise UnsupportedValue(f"{what} expects {type_name}, got {type(value).__name__} {value!r}")
    if type_name.startswith("typedarray::"):
        elem = type_name.split("::", 1)[1]
        if isinstance(value, TypedArray):
            return value
        if isinstance(value, (list, tuple)):
            if elem in VARIANT_TYPE_IDS:
                return TypedArray([coerce(v, elem, what) for v in value], of=elem)
            return TypedArray(value, of=elem)
    return value


# Backwards-compatible alias from the v0 slice.
RawVariant = Opaque
