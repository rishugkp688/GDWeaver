"""Local value math (godot_sdk.variant) against Godot's own results.

Every public method, operator, constructor and constant of the Python value types is run
locally and in the engine on the same inputs, and the two answers must agree. The engine side
is real GDScript (a script built from the cases below), so static calls such as
Vector2.from_angle and constants such as Vector3.FORWARD are covered as well as methods.

Inputs are float32-exact, so both sides start from the same numbers. Python then computes in
double and Godot in single precision, so floats are compared with a tolerance of 2e-5 relative
to the size of the result (ints, bools and strings exactly). Matrices that get inverted are
well conditioned (rotation x scale 0.5..3 x rotation), so the tolerance is not about
conditioning.

test_every_local_member_is_checked fails when someone adds a method without a parity case, and
test_local_api_is_a_subset_of_godots fails when Python offers a method Godot's type lacks.
"""
from __future__ import annotations

import json
import math
import random
import struct
import subprocess
from typing import Any, Callable, NamedTuple

import pytest

import godot_sdk as gd
from godot_sdk import variant as v
from conftest import GODOT, needs_godot

pytestmark = needs_godot

V2, V2i, V3, V3i, V4, V4i = v.Vector2, v.Vector2i, v.Vector3, v.Vector3i, v.Vector4, v.Vector4i
C, Q, B, T3, T2 = v.Color, v.Quaternion, v.Basis, v.Transform3D, v.Transform2D
R2, R2i, P, AB, PR = v.Rect2, v.Rect2i, v.Plane, v.AABB, v.Projection

VALUE_CLASSES = [V2, V2i, V3, V3i, V4, V4i, C, Q, B, T3, T2, R2, R2i, P, AB, PR]

# Members that exist only on the Python side, with the reason they have no engine twin.
PY_ONLY = {
    "copy": "returns the same immutable value (bound views return a detached value)",
    "replace": "immutable-value helper: a copy with some fields changed",
    "with_x": "immutable-value helper", "with_y": "immutable-value helper",
    "with_z": "immutable-value helper", "with_w": "immutable-value helper",
    "with_r": "immutable-value helper", "with_g": "immutable-value helper",
    "with_b": "immutable-value helper", "with_a": "immutable-value helper",
    "with_origin": "immutable-value helper", "with_basis": "immutable-value helper",
    "rows": "Python accessor; Godot has no rows() (the parity case compares it with the columns)",
}
# Python names whose Godot spelling differs (static constructors become constructor overloads).
GODOT_NAME = {
    ("Quaternion", "from_axis_angle"): "Quaternion(axis, angle)",
    ("Basis", "from_axis_angle"): "Basis(axis, angle)",
    ("Basis", "from_quaternion"): "Basis(quaternion)",
    ("Basis", "from_rows"): "Basis(x, y, z) with the rows transposed",
    ("Transform2D", "from_rotation"): "Transform2D(rotation, position)",
}


# --- inputs ---------------------------------------------------------------------------------

def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


class Gen:
    """Seeded float32-exact inputs."""

    def __init__(self, seed: int):
        self.r = random.Random(seed)

    def f(self, lo: float = -10, hi: float = 10) -> float:
        return f32(self.r.uniform(lo, hi))

    def i(self, lo: int = -20, hi: int = 20) -> int:
        return self.r.randint(lo, hi)

    def nz(self, lo: int = 1, hi: int = 9) -> int:
        return self.r.choice([-1, 1]) * self.r.randint(lo, hi)

    def v2(self): return V2(self.f(), self.f())
    def v3(self): return V3(self.f(), self.f(), self.f())
    def v4(self): return V4(self.f(), self.f(), self.f(), self.f())
    def v2i(self): return V2i(self.i(), self.i())
    def v3i(self): return V3i(self.i(), self.i(), self.i())
    def v4i(self): return V4i(self.i(), self.i(), self.i(), self.i())
    def col(self): return C(self.f(0, 1), self.f(0, 1), self.f(0, 1), self.f(0, 1))
    def ang(self): return self.f(-3, 3)
    def w(self): return self.f(0, 1)
    def scale(self): return V3(self.f(0.5, 3), self.f(0.5, 3), self.f(0.5, 3))

    def unit3(self) -> V3:
        return V3(*map(f32, self.v3().normalized()))

    def quat(self) -> Q:
        x, y, z, w = (self.f() for _ in range(4))
        n = math.sqrt(x * x + y * y + z * z + w * w)
        return Q(f32(x / n), f32(y / n), f32(z / n), f32(w / n))

    def euler(self) -> V3:
        return V3(self.f(-1.4, 1.4), self.f(-3, 3), self.f(-3, 3))

    def rot(self) -> B:
        return f32_basis(B.from_euler(self.euler()))

    def basis(self) -> B:
        """A general (non-orthogonal) basis with a condition number of at most 6."""
        return f32_basis(self.rot() * B.from_scale(self.scale()) * self.rot())

    def xf(self) -> T3: return T3(self.basis(), self.v3())
    def xf2(self) -> T2: return T2(self.v2() * 0.3, self.v2() * 0.3, self.v2())
    def rect(self) -> R2: return R2(self.f(), self.f(), self.f(0, 10), self.f(0, 10))
    def recti(self) -> R2i: return R2i(self.i(), self.i(), self.i(0, 20), self.i(0, 20))
    def plane(self) -> P: return P(self.unit3(), self.f())
    def aabb(self) -> AB: return AB(self.v3(), V3(self.f(0, 5), self.f(0, 5), self.f(0, 5)))

    def lo_hi(self, make: Callable[[], Any]) -> tuple[Any, Any]:
        """Two random bounds for clamp, so some components have lo > hi (Godot: lo wins)."""
        return make(), make()

    def divisor(self, mk: str) -> Any:
        """A vector of the kind `mk` makes, with no zero component (|c| >= 0.5)."""
        like = getattr(self, mk)()
        if like._int_type:
            return type(like)(*(self.nz() for _ in like))
        return type(like)(*(self.f(0.5, 9) * self.nz(1, 1) for _ in like))


def f32_basis(b: B) -> B:
    return B(*(V3(*map(f32, c)) for c in (b.x, b.y, b.z)))


# --- cases ----------------------------------------------------------------------------------

class T(NamedTuple):
    covers: tuple[str, ...]          # "Class.member" names this template checks
    expr: str                        # GDScript expression over v, a0, a1, ...
    py: Callable[..., Any]           # the same computation in Python, called with the inputs
    args: Callable[[Gen], tuple]     # inputs (v first)
    n: int = 12                      # random inputs per template


def vec_templates(name: str, mk: str, floaty: bool, limit: bool) -> list[T]:
    """Methods shared by a vector type, parametrised by its Gen maker."""
    g = lambda: (lambda gen: (getattr(gen, mk)(),))            # noqa: E731
    g2 = lambda: (lambda gen: (getattr(gen, mk)(), getattr(gen, mk)()))  # noqa: E731
    c = lambda *ms: tuple(f"{name}.{m}" for m in ms)           # noqa: E731
    out = [
        T(c("__add__", "__radd__"), "v + a0", lambda a, b: a + b, g2()),
        T(c("__sub__", "__rsub__"), "v - a0", lambda a, b: a - b, g2()),
        T(c("__mul__", "__rmul__"), "v * a0", lambda a, b: a * b, g2()),
        T(c("__neg__"), "-v", lambda a: -a, g()),
        T(c("__pos__"), "+v", lambda a: +a, g()),
        T(c("__abs__", "abs"), "v.abs()", lambda a: a.abs(), g()),
        T(c("sign"), "v.sign()", lambda a: a.sign(), g()),
        T(c("min"), "v.min(a0)", lambda a, b: a.min(b), g2()),
        T(c("max"), "v.max(a0)", lambda a, b: a.max(b), g2()),
        T(c("clamp"), "v.clamp(a0, a1)", lambda a, lo, hi: a.clamp(lo, hi),
          lambda gen: (getattr(gen, mk)(), *gen.lo_hi(getattr(gen, mk)))),
        T(c("length"), "v.length()", lambda a: a.length(), g()),
        T(c("length_squared"), "v.length_squared()", lambda a: a.length_squared(), g()),
        T(c("distance_to"), "v.distance_to(a0)", lambda a, b: a.distance_to(b), g2()),
        T(c("distance_squared_to"), "v.distance_squared_to(a0)", lambda a, b: a.distance_squared_to(b), g2()),
        T(c("__truediv__"), "v / a0", lambda a, b: a / b, lambda gen: (getattr(gen, mk)(), gen.divisor(mk))),
        T(c("__mul__"), "v * a0", lambda a, k: a * k, lambda gen: (getattr(gen, mk)(), gen.f(-5, 5))),
        T(c("__rmul__"), "a0 * v", lambda a, k: k * a, lambda gen: (getattr(gen, mk)(), gen.f(-5, 5))),
        T(c("__truediv__"), "v / a0", lambda a, k: a / k, lambda gen: (getattr(gen, mk)(), gen.f(0.5, 5))),
        T(c("__iter__", "__len__", "__getitem__"), "[v[0], v[1]]", lambda a: [list(a)[0], a[1]], g(), n=2),
    ]
    if not floaty:
        out += [
            T(c("__mul__"), "v * a0", lambda a, k: a * k, lambda gen: (getattr(gen, mk)(), gen.nz())),
            T(c("__truediv__"), "v / a0", lambda a, k: a / k, lambda gen: (getattr(gen, mk)(), gen.nz())),
            T(c("__mod__"), "v % a0", lambda a, k: a % k, lambda gen: (getattr(gen, mk)(), gen.nz())),
            T(c("__mod__"), "v % a0", lambda a, b: a % b, lambda gen: (getattr(gen, mk)(), gen.divisor(mk))),
        ]
    if floaty:
        out += [
            T(c("dot"), "v.dot(a0)", lambda a, b: a.dot(b), g2()),
            T(c("normalized"), "v.normalized()", lambda a: a.normalized(), g()),
            T(c("is_normalized"), "v.is_normalized()", lambda a: a.is_normalized(), g(), n=3),
            T(c("direction_to"), "v.direction_to(a0)", lambda a, b: a.direction_to(b), g2()),
            T(c("lerp"), "v.lerp(a0, a1)", lambda a, b, w: a.lerp(b, w),
              lambda gen: (getattr(gen, mk)(), getattr(gen, mk)(), gen.w())),
            T(c("is_equal_approx"), "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b), g2(), n=3),
            T(c("is_zero_approx"), "v.is_zero_approx()", lambda a: a.is_zero_approx(), g(), n=3),
            T(c("floor"), "v.floor()", lambda a: a.floor(), g()),
            T(c("ceil"), "v.ceil()", lambda a: a.ceil(), g()),
            T(c("round"), "v.round()", lambda a: a.round(), g()),
        ]
    if limit:
        out.append(T(c("limit_length"), "v.limit_length(a0)", lambda a, n: a.limit_length(n),
                     lambda gen: (getattr(gen, mk)(), gen.f(0, 12))))
    return out


def edge(covers: str, expr: str, py: Callable[..., Any], *args: Any) -> T:
    """A fixed-input case (boundaries, ties, constants)."""
    return T((covers,), expr, py, lambda gen, a=args: a, n=1)


TEMPLATES: list[T] = [
    *vec_templates("Vector2", "v2", True, True),
    *vec_templates("Vector3", "v3", True, True),
    *vec_templates("Vector4", "v4", True, False),
    *vec_templates("Vector2i", "v2i", False, False),
    *vec_templates("Vector3i", "v3i", False, False),
    *vec_templates("Vector4i", "v4i", False, False),
    # Vector2 / Vector3 specifics
    T(("Vector2.angle",), "v.angle()", lambda a: a.angle(), lambda g: (g.v2(),)),
    T(("Vector2.aspect",), "v.aspect()", lambda a: a.aspect(), lambda g: (V2(g.f(), g.f(0.5, 9)),)),
    T(("Vector2.orthogonal",), "v.orthogonal()", lambda a: a.orthogonal(), lambda g: (g.v2(),)),
    T(("Vector2.cross",), "v.cross(a0)", lambda a, b: a.cross(b), lambda g: (g.v2(), g.v2())),
    T(("Vector2.rotated",), "v.rotated(a0)", lambda a, t: a.rotated(t), lambda g: (g.v2(), g.ang())),
    T(("Vector2.from_angle",), "Vector2.from_angle(v)", lambda t: V2.from_angle(t), lambda g: (g.ang(),)),
    T(("Vector3.cross",), "v.cross(a0)", lambda a, b: a.cross(b), lambda g: (g.v3(), g.v3())),
    T(("Vector3.angle_to",), "v.angle_to(a0)", lambda a, b: a.angle_to(b), lambda g: (g.v3(), g.v3())),
    T(("Vector3.rotated",), "v.rotated(a0, a1)", lambda a, ax, t: a.rotated(ax, t),
      lambda g: (g.v3(), g.unit3(), g.ang())),
    # int vector with a float scalar gives a float vector; truncating division and remainder
    T(("Vector2i.__mul__",), "v * a0", lambda a, k: a * k, lambda g: (g.v2i(), g.f(-5, 5))),
    T(("Vector3i.__truediv__",), "v / a0", lambda a, k: a / k, lambda g: (g.v3i(), g.f(0.5, 5))),
    edge("Vector2i.__truediv__", "v / a0", lambda a, k: a / k, V2i(-7, 7), 2),
    edge("Vector2i.__mod__", "v % a0", lambda a, k: a % k, V2i(-7, 7), 3),
    edge("Vector2i.__mod__", "v % a0", lambda a, k: a % k, V2i(-7, 7), -3),
    edge("Vector3.round", "v.round()", lambda a: a.round(), V3(0.5, -0.5, 2.5)),
    edge("Vector3.round", "v.round()", lambda a: a.round(), V3(-2.5, 1.5, -0.0)),
    edge("Vector3.sign", "v.sign()", lambda a: a.sign(), V3(0.0, -0.0, -3)),
    edge("Vector3.is_normalized", "v.is_normalized()", lambda a: a.is_normalized(), V3(1.0004, 0, 0)),
    edge("Vector3.is_normalized", "v.is_normalized()", lambda a: a.is_normalized(), V3(1.0006, 0, 0)),
    edge("Vector2.is_normalized", "v.is_normalized()", lambda a: a.is_normalized(), V2(0.6, 0.8)),
    edge("Vector3.is_equal_approx", "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
         V3(1, 2, 3), V3(1.000005, 2.00001, 3)),
    edge("Vector3.is_equal_approx", "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
         V3(100, 0, 0), V3(100.002, 0, 0)),
    edge("Vector3.is_zero_approx", "v.is_zero_approx()", lambda a: a.is_zero_approx(), V3(9e-6, -9e-6, 0)),
    edge("Vector3.normalized", "v.normalized()", lambda a: a.normalized(), V3()),
    edge("Vector3.limit_length", "v.limit_length()", lambda a: a.limit_length(), V3(3, 4, 0)),
    edge("Vector2.min", "v.min(a0)", lambda a, b: a.min(b), V2(1, -2), V2(-1, 2)),
    # Color
    T(("Color.__add__", "Color.__radd__"), "v + a0", lambda a, b: a + b, lambda g: (g.col(), g.col())),
    T(("Color.__sub__", "Color.__rsub__"), "v - a0", lambda a, b: a - b, lambda g: (g.col(), g.col())),
    T(("Color.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.col(), g.col())),
    T(("Color.__mul__",), "v * a0", lambda a, k: a * k, lambda g: (g.col(), g.f(0, 2))),
    T(("Color.__rmul__",), "a0 * v", lambda a, k: k * a, lambda g: (g.col(), g.f(0, 2))),
    T(("Color.__truediv__",), "v / a0", lambda a, k: a / k, lambda g: (g.col(), g.f(0.5, 2))),
    T(("Color.__truediv__",), "v / a0", lambda a, b: a / b,
      lambda g: (g.col(), C(g.f(0.5, 1), g.f(0.5, 1), g.f(0.5, 1), g.f(0.5, 1)))),
    T(("Color.__neg__",), "-v", lambda a: -a, lambda g: (g.col(),)),
    T(("Color.__pos__",), "+v", lambda a: +a, lambda g: (g.col(),), n=2),
    T(("Color.__iter__", "Color.__len__", "Color.__getitem__"), "[v.r, v[3]]",
      lambda a: [list(a)[0], a[3]], lambda g: (g.col(),), n=2),
    T(("Color.lerp",), "v.lerp(a0, a1)", lambda a, b, w: a.lerp(b, w), lambda g: (g.col(), g.col(), g.w())),
    T(("Color.lightened",), "v.lightened(a0)", lambda a, w: a.lightened(w), lambda g: (g.col(), g.w())),
    T(("Color.darkened",), "v.darkened(a0)", lambda a, w: a.darkened(w), lambda g: (g.col(), g.w())),
    T(("Color.to_html",), "v.to_html()", lambda a: a.to_html(), lambda g: (g.col(),)),
    T(("Color.to_html",), "v.to_html(false)", lambda a: a.to_html(False), lambda g: (g.col(),)),
    T(("Color.clamp",), "v.clamp(a0, a1)", lambda a, lo, hi: a.clamp(lo, hi),
      lambda g: (C(g.f(-1, 2), g.f(-1, 2), g.f(-1, 2), g.f(-1, 2)), g.col() * 0.5, g.col() * 0.5 + C(.5, .5, .5, .5))),
    edge("Color.clamp", "v.clamp()", lambda a: a.clamp(), C(1.5, -1, 0.5, 2)),
    edge("Color.is_equal_approx", "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
         C(0.5, 0.5, 0.5), C(0.500005, 0.5, 0.5)),
    edge("Color.is_equal_approx", "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
         C(0.5, 0.5, 0.5), C(0.50002, 0.5, 0.5)),
    edge("Color.to_html", "v.to_html()", lambda a: a.to_html(), C(2.5 / 255, 0.5 / 255, 254.5 / 255, 1)),
    edge("Color.to_html", "v.to_html()", lambda a: a.to_html(), C(-0.5, 1.5, 127.5 / 255, 0)),
    edge("Color.html", "Color.html(v)", lambda s: C.html(s), "#3a7f"),
    edge("Color.html", "Color.html(v)", lambda s: C.html(s), "ff8000"),
    edge("Color.__init__", "Color(v)", lambda s: C(s), "#abcdef80"),
    # Quaternion
    T(("Quaternion.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.quat(), g.quat())),
    T(("Quaternion.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.quat(), g.v3())),
    T(("Quaternion.__mul__",), "v * a0", lambda a, k: a * k, lambda g: (g.quat(), g.f(-5, 5))),
    T(("Quaternion.__iter__",), "[v.x, v.y, v.z, v.w]", lambda a: list(a), lambda g: (g.quat(),), n=2),
    T(("Quaternion.inverse",), "v.inverse()", lambda a: a.inverse(), lambda g: (g.quat(),)),
    T(("Quaternion.length",), "v.length()", lambda a: a.length(), lambda g: (g.quat() * g.f(0.5, 3),)),
    T(("Quaternion.normalized",), "v.normalized()", lambda a: a.normalized(), lambda g: (g.quat() * g.f(0.5, 3),)),
    T(("Quaternion.is_equal_approx",), "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
      lambda g: (g.quat(), g.quat()), n=3),
    T(("Quaternion.get_euler",), "v.get_euler()", lambda a: a.get_euler(), lambda g: (g.quat(),)),
    *[T(("Quaternion.get_euler",), f"v.get_euler({o})", (lambda a, o=o: a.get_euler(o)),
        lambda g: (g.quat(),), n=3) for o in range(6)],
    T(("Quaternion.from_axis_angle",), "Quaternion(v, a0)", lambda ax, t: Q.from_axis_angle(ax, t),
      lambda g: (g.unit3(), g.ang())),
    T(("Quaternion.__init__",), "Quaternion(v, a0)", lambda ax, t: Q(ax, t), lambda g: (g.unit3(), g.ang())),
    # Basis
    T(("Basis.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.basis(), g.basis())),
    T(("Basis.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.basis(), g.v3())),
    T(("Basis.__mul__",), "v * a0", lambda a, k: a * k, lambda g: (g.basis(), g.f(-5, 5))),
    T(("Basis.transposed",), "v.transposed()", lambda a: a.transposed(), lambda g: (g.basis(),)),
    T(("Basis.determinant",), "v.determinant()", lambda a: a.determinant(), lambda g: (g.basis(),)),
    T(("Basis.inverse",), "v.inverse()", lambda a: a.inverse(), lambda g: (g.basis(),)),
    T(("Basis.orthonormalized",), "v.orthonormalized()", lambda a: a.orthonormalized(), lambda g: (g.basis(),)),
    T(("Basis.get_scale",), "v.get_scale()", lambda a: a.get_scale(), lambda g: (g.basis(),)),
    T(("Basis.get_scale",), "v.get_scale()", lambda a: a.get_scale(),
      lambda g: (f32_basis(g.rot() * B.from_scale(g.scale() * -1)),), n=3),
    T(("Basis.scaled",), "v.scaled(a0)", lambda a, s: a.scaled(s), lambda g: (g.basis(), g.scale())),
    T(("Basis.rotated",), "v.rotated(a0, a1)", lambda a, ax, t: a.rotated(ax, t),
      lambda g: (g.basis(), g.unit3(), g.ang())),
    T(("Basis.is_equal_approx",), "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
      lambda g: (g.basis(), g.basis()), n=3),
    *[T(("Basis.from_euler",), f"Basis.from_euler(v, {o})", (lambda e, o=o: B.from_euler(e, o)),
        lambda g: (g.euler(),), n=6) for o in range(6)],
    T(("Basis.from_euler",), "Basis.from_euler(v)", lambda e: B.from_euler(e), lambda g: (g.euler(),)),
    *[T(("Basis.get_euler",), f"v.get_euler({o})", (lambda a, o=o: a.get_euler(o)),
        lambda g: (g.rot(),), n=6) for o in range(6)],
    *[T(("Basis.get_euler",), f"v.get_euler({o})", (lambda a, o=o: a.get_euler(o)),
        lambda g: (g.basis(),), n=4) for o in range(6)],   # skewed: Godot does not orthonormalize
    *[edge("Basis.get_euler", f"v.get_euler({o})", (lambda a, o=o: a.get_euler(o)),
           B.from_euler(e, eo))
      for o in range(6) for eo in range(6)
      for e in (V3(math.pi / 2, 0.3, -0.2), V3(-math.pi / 2, 0.3, -0.2), V3(0.4, math.pi / 2, 0.1),
                V3(0.4, -math.pi / 2, 0.1), V3(0.3, 0.2, math.pi / 2), V3(0.7, 0, 0), V3(0, 0.7, 0))],
    T(("Basis.from_scale",), "Basis.from_scale(v)", lambda s: B.from_scale(s), lambda g: (g.scale(),)),
    T(("Basis.from_axis_angle",), "Basis(v, a0)", lambda ax, t: B.from_axis_angle(ax, t),
      lambda g: (g.unit3(), g.ang())),
    T(("Basis.from_quaternion",), "Basis(v)", lambda q: B.from_quaternion(q), lambda g: (g.quat(),)),
    T(("Basis.__init__",), "Basis(v)", lambda q: B(q), lambda g: (g.quat(),)),
    T(("Basis.__init__",), "Basis(v, a0)", lambda ax, t: B(ax, t), lambda g: (g.unit3(), g.ang())),
    T(("Basis.looking_at",), "Basis.looking_at(v)", lambda t: B.looking_at(t), lambda g: (g.v3(),)),
    T(("Basis.looking_at",), "Basis.looking_at(v, a0, true)", lambda t, up: B.looking_at(t, up, True),
      lambda g: (g.v3(), g.v3())),
    T(("Basis.from_rows",), "Basis(Vector3(v.x, a0.x, a1.x), Vector3(v.y, a0.y, a1.y), "
      "Vector3(v.z, a0.z, a1.z))", lambda r0, r1, r2: B.from_rows(r0, r1, r2),
      lambda g: (g.v3(), g.v3(), g.v3()), n=3),
    T(("Basis.rows",), "[Vector3(v.x.x, v.y.x, v.z.x), Vector3(v.x.y, v.y.y, v.z.y), "
      "Vector3(v.x.z, v.y.z, v.z.z)]", lambda b: list(b.rows()), lambda g: (g.basis(),), n=3),
    # Transform3D
    T(("Transform3D.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.xf(), g.xf())),
    T(("Transform3D.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.xf(), g.v3())),
    T(("Transform3D.affine_inverse",), "v.affine_inverse()", lambda a: a.affine_inverse(), lambda g: (g.xf(),)),
    T(("Transform3D.inverse",), "v.inverse()", lambda a: a.inverse(), lambda g: (T3(g.rot(), g.v3()),)),
    T(("Transform3D.translated",), "v.translated(a0)", lambda a, o: a.translated(o), lambda g: (g.xf(), g.v3())),
    T(("Transform3D.translated_local",), "v.translated_local(a0)", lambda a, o: a.translated_local(o),
      lambda g: (g.xf(), g.v3())),
    T(("Transform3D.rotated",), "v.rotated(a0, a1)", lambda a, ax, t: a.rotated(ax, t),
      lambda g: (g.xf(), g.unit3(), g.ang())),
    T(("Transform3D.rotated_local",), "v.rotated_local(a0, a1)", lambda a, ax, t: a.rotated_local(ax, t),
      lambda g: (g.xf(), g.unit3(), g.ang())),
    T(("Transform3D.scaled",), "v.scaled(a0)", lambda a, s: a.scaled(s), lambda g: (g.xf(), g.scale())),
    T(("Transform3D.looking_at",), "v.looking_at(a0)", lambda a, t: a.looking_at(t),
      lambda g: (T3(g.rot(), g.v3()), g.v3())),
    T(("Transform3D.looking_at",), "v.looking_at(a0, a1, true)", lambda a, t, up: a.looking_at(t, up, True),
      lambda g: (T3(g.rot(), g.v3()), g.v3(), g.v3())),
    T(("Transform3D.is_equal_approx",), "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
      lambda g: (g.xf(), g.xf()), n=3),
    # Transform2D
    T(("Transform2D.from_rotation",), "Transform2D(v, a0)", lambda t, p: T2.from_rotation(t, p),
      lambda g: (g.ang(), g.v2())),
    T(("Transform2D.get_rotation",), "v.get_rotation()", lambda a: a.get_rotation(), lambda g: (g.xf2(),)),
    T(("Transform2D.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.xf2(), g.v2())),
    T(("Transform2D.__mul__",), "v * a0", lambda a, b: a * b, lambda g: (g.xf2(), g.xf2())),
    T(("Transform2D.affine_inverse",), "v.affine_inverse()", lambda a: a.affine_inverse(), lambda g: (g.xf2(),)),
    T(("Transform2D.translated",), "v.translated(a0)", lambda a, o: a.translated(o), lambda g: (g.xf2(), g.v2())),
    T(("Transform2D.is_equal_approx",), "v.is_equal_approx(a0)", lambda a, b: a.is_equal_approx(b),
      lambda g: (g.xf2(), g.xf2()), n=3),
    # Rect2 / Rect2i / Plane / AABB
    T(("Rect2.end",), "v.end", lambda a: a.end, lambda g: (g.rect(),)),
    T(("Rect2.get_center",), "v.get_center()", lambda a: a.get_center(), lambda g: (g.rect(),)),
    T(("Rect2.has_point",), "v.has_point(a0)", lambda a, p: a.has_point(p), lambda g: (g.rect(), g.v2() * 0.6), n=24),
    T(("Rect2.has_point",), "v.has_point(v.position)", lambda a: a.has_point(a.position), lambda g: (g.rect(),), n=3),
    edge("Rect2.has_point", "v.has_point(a0)", lambda a, p: a.has_point(p), R2(0, 0, 2, 2), V2(2, 1)),
    edge("Rect2.has_point", "v.has_point(a0)", lambda a, p: a.has_point(p), R2(0, 0, 2, 2), V2(0, 1.999)),
    T(("Rect2i.end",), "v.end", lambda a: a.end, lambda g: (g.recti(),)),
    T(("Rect2i.get_center",), "v.get_center()", lambda a: a.get_center(), lambda g: (g.recti(),)),
    T(("Rect2i.has_point",), "v.has_point(a0)", lambda a, p: a.has_point(p),
      lambda g: (g.recti(), V2i(g.i(-25, 25), g.i(-25, 25))), n=24),
    T(("Plane.distance_to",), "v.distance_to(a0)", lambda a, p: a.distance_to(p), lambda g: (g.plane(), g.v3())),
    edge("Plane.__init__", "Plane(v)", lambda n: P(n), V3(0, 0, 2)),
    edge("Plane.__init__", "Plane(v, a0)", lambda n, d: P(n, d), V3(0, 1, 0), 2.5),
    edge("Plane.__init__", "Plane(1, 2, 2, v)", lambda d: P(1, 2, 2, d), 3.0),
    T(("AABB.end",), "v.end", lambda a: a.end, lambda g: (g.aabb(),)),
    T(("AABB.get_center",), "v.get_center()", lambda a: a.get_center(), lambda g: (g.aabb(),)),
    # constructors with no arguments, and constants
    *[edge(f"{cls.__name__}.__init__", f"{cls.__name__}()", (lambda c=cls: c()))
      for cls in VALUE_CLASSES],
    edge("Rect2.__init__", "Rect2(1, 2, 3, 4)", lambda: R2(1, 2, 3, 4)),
    edge("Basis.__init__", "Basis(Vector3(1, 2, 3), Vector3(4, 5, 6), Vector3(7, 8, 10))",
         lambda: B((1, 2, 3), (4, 5, 6), (7, 8, 10))),
    edge("Transform2D.__init__", "Transform2D(Vector2(1, 2), Vector2(3, 4), Vector2(5, 6))",
         lambda: T2((1, 2), (3, 4), (5, 6))),
    *[edge(f"{c}.{k}", f"{c}.{k}", (lambda c=c, k=k: getattr(getattr(v, c), k)))
      for c, ks in {"Vector2": ["ZERO", "ONE", "UP", "DOWN", "LEFT", "RIGHT"],
                    "Vector3": ["ZERO", "ONE", "UP", "DOWN", "LEFT", "RIGHT", "FORWARD", "BACK"],
                    "Basis": ["IDENTITY"], "Transform3D": ["IDENTITY"],
                    "Transform2D": ["IDENTITY"]}.items() for k in ks],
]


class Case(NamedTuple):
    template: int
    args: tuple
    expected: Any       # the Python result, or the exception it raised


def build_cases() -> list[Case]:
    gen = Gen(20261212)
    cases = []
    for ti, t in enumerate(TEMPLATES):
        for _ in range(t.n):
            args = t.args(gen)
            try:
                expected = t.py(*args)
            except Exception as e:      # reported as a mismatch below, not swallowed
                expected = e
            cases.append(Case(ti, args, expected))
    return cases


def oracle_source() -> str:
    lines = ["extends RefCounted", ""]
    for ti, t in enumerate(TEMPLATES):
        lines.append(f"func e{ti}(v = null, a0 = null, a1 = null, a2 = null):")
        lines.append(f"\treturn {t.expr}")
    return "\n".join(lines) + "\n"


# --- comparison -----------------------------------------------------------------------------

TOL = 2e-5


def _floats(x: Any) -> list[float]:
    if isinstance(x, v._Value):
        return [f for c in x._tuple() for f in _floats(c)]
    if isinstance(x, (list, tuple)):
        return [f for c in x for f in _floats(c)]
    return [float(x)] if isinstance(x, (int, float)) and not isinstance(x, bool) else []


def agree(py: Any, eng: Any, scale: float | None = None) -> bool:
    if scale is None:
        scale = max([1.0] + [abs(f) for f in _floats(py) + _floats(eng) if math.isfinite(f)])
    if isinstance(py, bool) or isinstance(eng, bool):
        return type(py) is type(eng) and py == eng
    if isinstance(py, int) and isinstance(eng, int):
        return py == eng
    if isinstance(py, float) and isinstance(eng, float):
        if math.isnan(py) or math.isnan(eng):
            return math.isnan(py) and math.isnan(eng)
        return abs(py - eng) <= TOL * scale
    if isinstance(py, str) or isinstance(eng, str):
        return type(py) is type(eng) and py == eng
    if isinstance(py, (list, tuple)) and isinstance(eng, (list, tuple)):
        return len(py) == len(eng) and all(agree(a, b, scale) for a, b in zip(py, eng))
    if isinstance(py, v._Value) and isinstance(eng, v._Value):
        return type(py) is type(eng) and all(agree(a, b, scale) for a, b in zip(py._tuple(), eng._tuple()))
    return False


def _norm_engine(x: Any) -> Any:
    return list(x) if isinstance(x, list) else x


# --- tests ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def engine_results(tmp_path_factory):
    cases = build_cases()
    with gd.open_project(tmp_path_factory.mktemp("parity") / "game", create=True, godot=GODOT) as p:
        s = p.session
        script = gd.GDScript()
        script.source_code = oracle_source()
        assert script.reload() == 0, "oracle script failed to compile"
        oracle = s.call(script, "new")
        b = s.batch()
        refs = [b.call(oracle, f"e{c.template}", *c.args) for c in cases]
        b.commit()
        results = [r.value for r in refs]
    return cases, results


def test_local_math_matches_the_engine(engine_results):
    cases, results = engine_results
    bad: dict[str, list[str]] = {}
    for c, eng in zip(cases, results):
        t = TEMPLATES[c.template]
        eng = _norm_engine(eng)
        if isinstance(c.expected, Exception) or not agree(c.expected, eng):
            bad.setdefault(f"{'/'.join(t.covers)}  ({t.expr})", []).append(
                f"args={c.args!r}\n      python: {c.expected!r}\n      godot:  {eng!r}")
    assert len(cases) > 1500
    report = [f"{k}: {len(lst)} differ, e.g.\n      {lst[0]}" for k, lst in bad.items()]
    assert not bad, (f"{sum(map(len, bad.values()))} of {len(cases)} results differ:\n"
                     + "\n".join(report))


def _local_members(cls: type) -> set[str]:
    names = set()
    for k in dir(cls):
        if k.startswith("_") and k not in {
                "__add__", "__radd__", "__sub__", "__rsub__", "__mul__", "__rmul__", "__truediv__",
                "__mod__", "__neg__", "__pos__", "__abs__", "__iter__", "__len__", "__getitem__"}:
            continue
        if k.isupper():
            continue        # constants are checked by name below
        attr = getattr(cls, k)
        if callable(attr) or isinstance(attr, property):
            names.add(k)
    return names


def test_every_local_member_is_checked():
    covered = {m for t in TEMPLATES for m in t.covers}
    missing = []
    for cls in VALUE_CLASSES:
        for name in sorted(_local_members(cls)):
            if name not in PY_ONLY and f"{cls.__name__}.{name}" not in covered:
                missing.append(f"{cls.__name__}.{name}")
        for name in dir(cls):
            if name.isupper() and f"{cls.__name__}.{name}" not in covered and isinstance(getattr(cls, name), v._Value):
                missing.append(f"{cls.__name__}.{name}")
    assert not missing, ("these members have no engine parity case in tests/test_math_parity.py "
                         f"(add one, or list them in PY_ONLY with the reason): {missing}")


@pytest.fixture(scope="module")
def godot_builtins(tmp_path_factory) -> dict[str, dict]:
    d = tmp_path_factory.mktemp("api")
    subprocess.run([GODOT, "--headless", "--dump-extension-api"], cwd=d, check=True,
                   capture_output=True, timeout=120)
    api = json.loads((d / "extension_api.json").read_text())
    return {c["name"]: c for c in api["builtin_classes"]}


def test_local_api_is_a_subset_of_godots(godot_builtins):
    """A method Python offers must exist on Godot's type, so code reads the same in both."""
    extra = []
    for cls in VALUE_CLASSES:
        gb = godot_builtins[cls.__name__]
        godot = ({m["name"] for m in gb.get("methods", [])} | {m["name"] for m in gb.get("members", [])}
                 | {c["name"] for c in gb.get("constants", [])})
        for name in sorted(_local_members(cls) | {k for k in dir(cls) if k.isupper()}):
            if name.startswith("_") or name in PY_ONLY or (cls.__name__, name) in GODOT_NAME:
                continue
            if name not in godot:
                extra.append(f"{cls.__name__}.{name}")
    assert not extra, f"Python offers members Godot's builtin types lack: {extra}"


def test_python_refuses_what_godot_refuses(engine_results):
    """Operations Godot rejects are rejected locally too, with a pointer to the fix."""
    with pytest.raises(TypeError):
        V2i(1, 2) + V2(1, 2)
    with pytest.raises(TypeError):
        C(1, 0, 0) + V4(1, 0, 0, 0)
    with pytest.raises(ZeroDivisionError):
        V2i(1, 2) / 0
    with pytest.raises(ZeroDivisionError):
        V3i(1, 2, 3) % V3i(1, 0, 1)
    with pytest.raises(ValueError, match="normalized"):
        Q.from_axis_angle(V3(0, 2, 0), 1.0)
    with pytest.raises(ValueError, match="normalized"):
        B.from_axis_angle(V3(0, 2, 0), 1.0)
    with pytest.raises(AttributeError, match=r"Vector3i has no normalized\(\); convert with Vector3"):
        V3i(1, 2, 3).normalized()
    with pytest.raises(AttributeError, match="Color has no dot"):
        C(1, 0, 0).dot(C(0, 1, 0))
    with pytest.raises(AttributeError, match="Vector4 has no limit_length"):
        V4(1, 2, 3, 4).limit_length()


def test_float_promotion_and_integer_division_types():
    """Spelled out because they changed in 0.4: they used to truncate or raise."""
    assert V2i(3, 4) * 0.5 == V2(1.5, 2.0) and type(V2i(3, 4) * 0.5) is V2
    assert V3i(-7, 7, 1) / 2 == V3i(-3, 3, 0)          # truncates toward zero, like C
    assert V3i(-7, 7, 1) / 2.0 == V3(-3.5, 3.5, 0.5)
    assert V2i(-7, 7) % 3 == V2i(-1, 1)
    assert 2 * V2i(1, 2) == V2i(2, 4)
