"""Python object model over the generic bridge (M1a) built from generated bindings (M1b).

- One proxy per Godot object per session (identity: `a is b`).
- A proxy carries its session; using it after close or in another session raises before
  anything is sent.
- Python garbage collection never frees a node. Collecting a proxy queues a *release* of
  the bridge's reference (sent with the next request): RefCounted objects are then freed
  by Godot when nothing else uses them; nodes and engine objects are untouched.
- Unparented nodes and plain Objects the SDK created are freed when the session closes.
- `obj.free()` is explicit. Using a freed object raises StaleObjectError.
- Inside `with project.batch():` reads and calls return deferred values (Ref) and new
  objects are placeholders bound when the batch commits.
- Value-typed properties (`node.position`) return a *bound view*: reading a component
  reads the engine's current value; writing a component (`node.position.y = 2`) sets just
  that component in the engine with Object.set_indexed ("position:y"), so a stored view
  never writes stale data for the other components. `.copy()` detaches a plain value.
"""
from __future__ import annotations

import contextvars
import difflib
import enum
import keyword
import re
import weakref
from typing import Any, Iterator

from . import bindings, variant
from .errors import (BatchStateError, EngineError, GDWeaverError, ImmutableValue,
                     NoActiveSession, NotCommitted, NotInSceneTree, NodeNotFound,
                     OperationNotExecuted, SessionClosed, SharedResourceEdit,
                     UnsupportedValue, WrongSession)
from .runtime import Batch, BatchState, Ref, Session

_current: contextvars.ContextVar["ProxySession | None"] = contextvars.ContextVar("gdweaver_session", default=None)

CONNECT_PERSIST = 2
PROPERTY_USAGE_SCRIPT_VARIABLE = 4096
METHOD_FLAG_VARARG = 16


def current_session() -> "ProxySession":
    s = _current.get()
    if s is None:
        raise NoActiveSession("Godot objects can only be created inside `with gd.open_project(...) as project:`")
    return s


def _suggest(name: str, options: Any) -> str:
    m = difflib.get_close_matches(name, list(options), n=1)
    return f" Did you mean '{m[0]}'?" if m else ""


# --- the proxy base --------------------------------------------------------------------

class GodotObject:
    """Base of every generated engine class proxy (Object and its subclasses)."""
    __slots__ = ("_s", "_id", "_ref", "_kind", "_path", "_script", "_script_class",
                 "_freed", "_fin", "__weakref__")
    _godot_class = "Object"
    _meta: dict = {}
    _prop_types: dict[str, str] = {}

    # creation ---------------------------------------------------------------------
    def __init__(self, **props: Any):
        cls = type(self)
        meta = cls._meta
        if not meta.get("i", False):
            raise TypeError(f"{cls._godot_class} cannot be instantiated (abstract, singleton or "
                            "engine-created); use a concrete subclass" +
                            (f" or project.{cls._godot_class}" if cls._godot_class in _singletons() else ""))
        if cls._godot_class in _singletons():
            raise TypeError(f"{cls._godot_class} is an engine singleton; use project.{cls._godot_class}")
        s = current_session()
        if cls._meta.get("api") == "editor" and s.role != "editor":
            from .errors import EditorOnly
            raise EditorOnly(f"{cls._godot_class} is an editor class: it exists only inside the editor. "
                             "Open the project with gd.open_editor(path)")
        _init_slots(self, s)
        for k in props:
            _check_settable(cls, k)
        b = s._batch
        if b is not None:
            self._ref = b.new(cls._godot_class)
            b._pending[self._ref.index] = self
            for k, v in props.items():
                b.set(self, k, _coerce_prop(cls, k, v))
            return
        b = s.batch()
        r = b.new(cls._godot_class)
        b._pending[r.index] = self
        self._ref = r
        for k, v in props.items():
            b.set(r, k, _coerce_prop(cls, k, v))
        b.commit()

    # identity & state ---------------------------------------------------------------
    def __repr__(self) -> str:
        if self._id is None:
            return f"<{type(self).__name__} (pending)>"
        extra = f" {self._path!r}" if self._path else ""
        return f"<{type(self).__name__}#{self._id}{extra}{' freed' if self._freed else ''}>"

    def __eq__(self, o: Any) -> bool:
        return self is o

    def __hash__(self) -> int:
        return id(self)

    def __setattr__(self, k: str, v: Any) -> None:
        if k.startswith("_") or k in ("script",):
            object.__setattr__(self, k, v)
            return
        cls = type(self)
        d = getattr(cls, k, None)
        if isinstance(d, PropDesc):
            object.__setattr__(self, k, v)
            return
        if isinstance(d, (SignalDesc,)) or callable(d):
            raise AttributeError(f"{cls._godot_class}.{k} is a {'signal' if isinstance(d, SignalDesc) else 'method'}, not a property")
        raise AttributeError(f"{cls._godot_class} has no property '{k}'."
                             f"{_suggest(k, cls._prop_types)} Script variables are set through "
                             f"node.vars.{k}; other properties through node.set('{k}', value).")

    def __getattr__(self, k: str) -> Any:
        if k.startswith("_"):
            # Private names (and unset slots) never reach the engine; script methods with a
            # leading underscore are called with node.call("_name", ...).
            raise AttributeError(k)
        cls = type(self)
        methods: dict[str, dict] = {}
        if self._id is not None and not self._freed and not self._s.closed and not self._s.dead:
            methods = self._s._script_methods(self)
            if k in methods:
                return ScriptMethod(self, k, methods[k])
        raise AttributeError(f"{cls._godot_class} has no property or method '{k}'."
                             f"{_suggest(k, list(cls._prop_types) + list(methods) + [n for n in dir(cls) if not n.startswith('_')])}"
                             f" Script variables: node.vars.{k}; anything else: node.get('{k}') / node.call('{k}', ...).")

    def is_valid(self) -> bool:
        """False once the object was freed by the SDK (game code freeing it is detected on use)."""
        return self._id is not None and not self._freed and not self._s.closed

    # explicit lifetime -----------------------------------------------------------------
    def free(self) -> None:
        """Free the object now (Object.free). RefCounted objects are only released."""
        s = self._s
        r = s._op("free", self)
        if not isinstance(r, Ref):
            self._freed = True

    # script support ---------------------------------------------------------------
    @property
    def script(self) -> Any:
        return self._s._op("get", self, "script")

    @script.setter
    def script(self, value: Any) -> None:
        if value is not None and not isinstance(value, GodotObject):
            raise UnsupportedValue("script must be a Script (project.load(...) or project.scripts.create(...)) or None")
        self._s._op("set", self, "script", value)
        self._s._forget_script(self)

    @property
    def vars(self) -> "Vars":
        """Variables of the attached script: node.vars.speed = 2.5 (checked against the script)."""
        return Vars(self)

    def signal(self, name: str) -> "BoundSignal":
        """Any signal by name, including script signals: node.signal("hit").connect(...)."""
        return BoundSignal(self, name)


def _singletons() -> dict:
    try:
        return bindings.metadata()["singletons"]
    except ImportError:
        return {}


def _init_slots(p: GodotObject, s: "ProxySession", id: int | None = None) -> None:
    object.__setattr__(p, "_s", s)
    object.__setattr__(p, "_id", id)
    object.__setattr__(p, "_ref", None)
    object.__setattr__(p, "_kind", "")
    object.__setattr__(p, "_path", "")
    object.__setattr__(p, "_script", None)
    object.__setattr__(p, "_script_class", None)
    object.__setattr__(p, "_freed", False)
    object.__setattr__(p, "_fin", None)


def _check_settable(cls: type, k: str) -> None:
    if k not in cls._prop_types:
        raise AttributeError(f"{cls._godot_class} has no property '{k}'.{_suggest(k, cls._prop_types)}")


# --- type coercion -------------------------------------------------------------------

def _class_chain(name: str) -> list[str]:
    classes = bindings.metadata()["classes"]
    out = []
    while name in classes:
        out.append(name)
        name = classes[name]["p"]
    return out


def is_godot_instance(obj: Any, cls_name: str) -> bool:
    if isinstance(obj, GodotObject):
        return cls_name in _class_chain(type(obj)._godot_class) or type(obj)._godot_class == cls_name
    return False


def coerce(value: Any, t: str, what: str) -> Any:
    """Python value -> value for Godot type `t` (from the bindings), or UnsupportedValue."""
    if value is None or t in ("", "Variant"):
        return value
    if isinstance(value, (Ref, BoundValueMixin)):
        return value
    if isinstance(value, GodotObject):
        if t in bindings.metadata()["classes"] or "," in t:
            allowed = t.split(",")
            if not any(is_godot_instance(value, a) for a in allowed):
                raise UnsupportedValue(f"{what} expects {' or '.join(allowed)}, got {type(value)._godot_class}")
        return value
    if t.startswith("typedarray::"):
        elem = t.split("::", 1)[1].split(":")[-1]
        if isinstance(value, variant.TypedArray):
            return value
        if isinstance(value, (list, tuple)):
            if elem in variant.VARIANT_TYPE_IDS:
                return variant.TypedArray([coerce(v, elem, what) for v in value], of=elem)
            return variant.TypedArray([coerce(v, elem, what) for v in value], of=elem)
        raise UnsupportedValue(f"{what} expects a list of {elem}, got {type(value).__name__}")
    if t.startswith(("enum::", "bitfield::")):
        if isinstance(value, bool) or not isinstance(value, int):
            raise UnsupportedValue(f"{what} expects {t.split('::', 1)[1]} (an int enum), got {value!r}")
        return int(value)
    if t in bindings.metadata()["classes"]:
        raise UnsupportedValue(f"{what} expects a {t} object, got {type(value).__name__} {value!r}")
    if t == "Callable" and isinstance(value, variant.Callable):
        return value
    if t == "RID" and isinstance(value, variant.RID):
        return value
    return variant.coerce(value, t, what)


def _coerce_prop(cls: type, k: str, v: Any) -> Any:
    return coerce(v, cls._prop_types.get(k, "Variant"), f"{cls._godot_class}.{k}")


# --- descriptors -----------------------------------------------------------------------

class PropDesc:
    __slots__ = ("name", "type", "readable", "writable", "owner")

    def __init__(self, name: str, t: str, flags: str, owner: str):
        self.name, self.type, self.owner = name, t, owner
        self.readable, self.writable = "r" in flags, "w" in flags

    def __get__(self, obj: GodotObject | None, cls: type | None = None) -> Any:
        if obj is None:
            return self
        if self.type in BOUND_TYPES:
            return BOUND_TYPES[self.type]._bind(obj, self.name)
        return obj._s._op("get", obj, self.name)

    def __set__(self, obj: GodotObject, value: Any) -> None:
        if not self.writable:
            raise AttributeError(f"{self.owner}.{self.name} is read-only")
        obj._s._guard_shared(obj, self.name)
        obj._s._op("set", obj, self.name, coerce(value, self.type, f"{self.owner}.{self.name}"))

    def __repr__(self) -> str:
        return f"<property {self.owner}.{self.name}: {self.type}>"


class SignalDesc:
    __slots__ = ("name", "args", "owner")

    def __init__(self, name: str, args: list, owner: str):
        self.name, self.args, self.owner = name, args, owner

    def __get__(self, obj: GodotObject | None, cls: type | None = None) -> Any:
        if obj is None:
            return self
        return BoundSignal(obj, self.name)


class BoundSignal:
    """A signal of one object. connect() defaults to CONNECT_PERSIST so the connection is
    saved with the scene (Godot's own Object.connect defaults to 0, which is not saved)."""
    __slots__ = ("obj", "name")

    def __init__(self, obj: GodotObject, name: str):
        self.obj, self.name = obj, name

    def connect(self, target: variant.Callable, flags: int = CONNECT_PERSIST) -> Any:
        if not isinstance(target, variant.Callable):
            raise UnsupportedValue("connect() takes gd.Callable(node, 'method'); Python functions "
                                   "cannot be called from Godot")
        return self.obj._s._op("call", self.obj, "connect", variant.StringName(self.name), target, int(flags))

    def disconnect(self, target: variant.Callable) -> Any:
        return self.obj._s._op("call", self.obj, "disconnect", variant.StringName(self.name), target)

    def is_connected(self, target: variant.Callable) -> Any:
        return self.obj._s._op("call", self.obj, "is_connected", variant.StringName(self.name), target)

    def emit(self, *args: Any) -> Any:
        return self.obj._s._op("call", self.obj, "emit_signal", variant.StringName(self.name), *args)

    def get_connections(self) -> Any:
        return self.obj._s._op("call", self.obj, "get_signal_connection_list", variant.StringName(self.name))

    def __repr__(self) -> str:
        return f"<signal {self.name} of {self.obj!r}>"


class ScriptMethod:
    """A method of the attached script, bound to one object: player.take_damage(10).

    Arguments are checked against the script's signature (count, and keyword names, which
    map onto GDScript's positional parameters); defaults come from the script. Inside a
    batch the call is deferred like any other. The call goes through Object.call."""
    __slots__ = ("obj", "name", "params", "defaults", "vararg")

    def __init__(self, obj: GodotObject, name: str, info: dict):
        self.obj = obj
        self.name = name
        self.params = [str(a.get("name", f"arg{i}")) for i, a in enumerate(info.get("args", []))]
        self.defaults = list(info.get("default_args", []))
        self.vararg = bool(int(info.get("flags", 0)) & METHOD_FLAG_VARARG)

    def _bind(self, a: tuple, kw: dict) -> list:
        n, p = len(self.params), self.params
        sig = f"{self.name}({', '.join(p)}{', ...' if self.vararg else ''})"
        if len(a) > n and not self.vararg:
            raise TypeError(f"{sig} takes {n} argument{'s' * (n != 1)}, got {len(a)}")
        for name in kw:
            if name not in p:
                raise TypeError(f"{sig} has no parameter '{name}'.{_suggest(name, p)}")
            if name in p[:len(a)]:
                raise TypeError(f"{sig} got two values for '{name}'")
        out = list(a)
        first_default = n - len(self.defaults)
        for i in range(len(a), n):
            name = p[i]
            if name in kw:
                out.append(kw.pop(name))
            elif i >= first_default:
                out.append(self.defaults[i - first_default])
            else:
                raise TypeError(f"{sig} is missing the argument '{name}'")
        return out

    def __call__(self, *a: Any, **kw: Any) -> Any:
        return self.obj._s._op("call", self.obj, self.name, *self._bind(a, dict(kw)))

    def __repr__(self) -> str:
        return f"<script method {self.name}({', '.join(self.params)}) of {self.obj!r}>"


class Vars:
    """Script variables of one object, checked against the attached script."""
    __slots__ = ("_obj",)

    def __init__(self, obj: GodotObject):
        object.__setattr__(self, "_obj", obj)

    def _list(self) -> dict[str, int]:
        return self._obj._s._script_vars(self._obj)

    def __getattr__(self, k: str) -> Any:
        if k.startswith("__"):
            raise AttributeError(k)
        names = self._list()
        if k not in names:
            raise AttributeError(f"the script on {self._obj!r} has no variable '{k}'.{_suggest(k, names)}")
        return self._obj._s._op("get", self._obj, k)

    def __setattr__(self, k: str, v: Any) -> None:
        names = self._list()
        if k not in names:
            raise AttributeError(f"the script on {self._obj!r} has no variable '{k}'.{_suggest(k, names)}")
        t = variant.VARIANT_TYPE_NAMES.get(names[k], "Variant")
        if t == "Object" or t == "Nil":
            t = "Variant"
        self._obj._s._op("set", self._obj, k, coerce(v, t, f"script variable {k}"))

    def __dir__(self) -> list[str]:
        return sorted(self._list())

    def __iter__(self) -> Iterator[str]:
        return iter(self._list())


# --- bound values (M1d) -------------------------------------------------------------------

class BoundValueMixin:
    """Marker for bound views (see module docstring)."""


def _make_bound(base: type) -> type:
    fields = base._fields
    sample = base()
    sub = {f: type(getattr(sample, f)) for f in fields}

    def _bind(cls, obj, path):
        v = object.__new__(cls)
        object.__setattr__(v, "_obj", obj)
        object.__setattr__(v, "_bpath", path)
        return v

    def copy(self):
        """A detached plain value (hashable, never writes back)."""
        obj = object.__getattribute__(self, "_obj")
        r = obj._s._op("get", obj, object.__getattribute__(self, "_bpath"))
        if isinstance(r, Ref):
            return r
        return r

    def __getattribute__(self, name):
        if name in fields:
            obj = object.__getattribute__(self, "_obj")
            path = object.__getattribute__(self, "_bpath") + ":" + name
            st = sub[name]
            if st in BOUND_BY_CLASS:
                return BOUND_BY_CLASS[st]._bind(obj, path)
            return obj._s._op("get", obj, path)
        if name in ("_obj", "_bpath", "copy", "__class__", "_bind", "__dict__") or name.startswith("__"):
            return object.__getattribute__(self, name)
        snap = object.__getattribute__(self, "copy")()
        if isinstance(snap, Ref):
            raise NotCommitted(f"reading {name} of a bound value inside a batch needs its value; "
                               "read the property before the batch, or set whole values")
        return getattr(snap, name)

    def __setattr__(self, name, value):
        if name in fields:
            obj = object.__getattribute__(self, "_obj")
            path = object.__getattribute__(self, "_bpath") + ":" + name
            st = sub[name]
            tname = "float" if st is float else ("int" if st is int else st.__name__)
            obj._s._guard_shared(obj, path)
            obj._s._op("set", obj, path, coerce(value, tname, f"{base.__name__}.{name}"))
            return
        raise ImmutableValue(f"{base.__name__} has no component '{name}'")

    ns: dict[str, Any] = {"__slots__": ("_obj", "_bpath"), "_bind": classmethod(_bind), "copy": copy,
                          "__getattribute__": __getattribute__, "__setattr__": __setattr__,
                          "__hash__": None, "__module__": __name__}

    def snapshot_dunder(dn):
        def f(self, *a):
            a = tuple(x.copy() if isinstance(x, BoundValueMixin) else x for x in a)
            snap = self.copy()
            if isinstance(snap, Ref):
                raise NotCommitted("a bound value cannot be used in arithmetic inside a batch; "
                                   "read it before the batch or set whole values")
            return getattr(snap, dn)(*a)
        f.__name__ = dn
        return f

    for dn in ("__add__", "__radd__", "__sub__", "__rsub__", "__mul__", "__rmul__", "__truediv__", "__mod__",
               "__neg__", "__pos__", "__abs__", "__iter__", "__len__", "__getitem__", "__eq__",
               "__ne__", "__reduce__", "__bool__"):
        if hasattr(base, dn) or dn == "__bool__":
            if dn == "__bool__" and not hasattr(base, "__len__"):
                continue
            ns[dn] = snapshot_dunder(dn)

    def __repr__(self):
        try:
            return f"bound {self.copy()!r} ({object.__getattribute__(self, '_obj')!r}.{object.__getattribute__(self, '_bpath')})"
        except GDWeaverError as e:
            return f"<bound {base.__name__} {object.__getattribute__(self, '_bpath')}: {e.__class__.__name__}>"
    ns["__repr__"] = __repr__
    return type(f"Bound{base.__name__}", (BoundValueMixin, base), ns)


BOUND_TYPES: dict[str, type] = {}
BOUND_BY_CLASS: dict[type, type] = {}
for _t in (variant.Vector2, variant.Vector2i, variant.Vector3, variant.Vector3i, variant.Vector4,
           variant.Vector4i, variant.Color, variant.Quaternion, variant.Basis, variant.Transform2D,
           variant.Transform3D, variant.Rect2, variant.Rect2i, variant.AABB, variant.Plane):
    _b = _make_bound(_t)
    BOUND_TYPES[_t.__name__] = _b
    BOUND_BY_CLASS[_t] = _b


# --- generated class factory ---------------------------------------------------------------

_CLASSES: dict[str, type] = {}
_HELPERS: dict[str, type] = {}


def helper(godot_class: str):
    """Register hand-written convenience methods for a generated class (mixed in)."""
    def deco(c: type) -> type:
        _HELPERS[godot_class] = c
        return c
    return deco


_DEFAULT_SIMPLE = {"true": True, "false": False, "null": None}


def parse_default(text: str) -> Any:
    """GDScript default-value expression from extension_api.json -> Python value, or raise."""
    t = text.strip()
    if t in _DEFAULT_SIMPLE:
        return _DEFAULT_SIMPLE[t]
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if re.fullmatch(r"-?(\d+\.\d*|\.\d+|\d+)(e-?\d+)?|-?inf|nan", t):
        return float(t)
    if t.startswith('&"') and t.endswith('"'):
        return variant.StringName(t[2:-1])
    if t.startswith('"') and t.endswith('"'):
        return t[1:-1]
    if t == "[]":
        return []
    if t == "{}":
        return {}
    m = re.fullmatch(r"Array\[(\w+)\]\(\[\]\)", t)
    if m:
        return variant.TypedArray([], of=m.group(1))
    m = re.fullmatch(r"(\w+)\((.*)\)", t)
    if m:
        name, inner = m.group(1), m.group(2).strip()
        if name == "NodePath":
            return variant.NodePath(inner.strip('"'))
        if name == "StringName":
            return variant.StringName(inner.strip('&"'))
        if name.startswith("Packed") and not inner:
            return getattr(variant, name)()
        nums = [parse_default(x) for x in inner.split(",")] if inner else []
        if name in ("Vector2", "Vector2i", "Vector3", "Vector3i", "Vector4", "Vector4i", "Color", "Quaternion",
                    "Rect2", "Rect2i", "Plane"):
            return getattr(variant, name)(*nums)
        if name == "Transform2D" and len(nums) == 6:
            return variant.Transform2D(nums[0:2], nums[2:4], nums[4:6])
        if name == "Transform3D" and len(nums) == 12:
            return variant.Transform3D(variant.Basis(nums[0:3], nums[3:6], nums[6:9]), nums[9:12])
        if name == "AABB" and len(nums) == 6:
            return variant.AABB(nums[0:3], nums[3:6])
    raise ValueError(f"cannot parse default {text!r}")


def _make_method(cname: str, mname: str, args: list, ret: str, flags: str):
    is_static, is_vararg = "s" in flags, "v" in flags
    pnames = [a[0] + "_" if keyword.iskeyword(a[0]) else a[0] for a in args]
    nreq = 0
    for i, a in enumerate(args):
        if a[2] is None:
            nreq = i + 1

    def bind(a: tuple, kw: dict) -> list:
        vals: list = list(a[: len(args)]) if not is_vararg else list(a[: len(args)])
        extra = list(a[len(args):]) if is_vararg else []
        if len(a) > len(args) and not is_vararg:
            raise TypeError(f"{cname}.{mname}() takes {len(args)} arguments, got {len(a)}")
        for k, v in kw.items():
            if k not in pnames:
                raise TypeError(f"{cname}.{mname}() has no argument '{k}'.{_suggest(k, pnames)}")
            i = pnames.index(k)
            if i < len(vals):
                raise TypeError(f"{cname}.{mname}() got '{k}' twice")
            while len(vals) < i:
                j = len(vals)
                if args[j][2] is None:
                    raise TypeError(f"{cname}.{mname}() missing argument '{pnames[j]}'")
                try:
                    vals.append(parse_default(args[j][2]))
                except ValueError:
                    raise TypeError(f"{cname}.{mname}(): pass '{pnames[j]}' explicitly (its default "
                                    f"{args[j][2]} cannot be expressed in Python)") from None
            vals.append(v)
        if len(vals) < nreq:
            raise TypeError(f"{cname}.{mname}() missing argument '{pnames[len(vals)]}'")
        out = [coerce(v, args[i][1], f"{cname}.{mname}() argument '{pnames[i]}'") for i, v in enumerate(vals)]
        return out + extra

    def wrap_ret(r: Any) -> Any:
        if isinstance(r, int) and not isinstance(r, bool) and ret.startswith(("enum::", "bitfield::")):
            e = _enum_by_name(ret.split("::", 1)[1])
            if e is not None:
                try:
                    return e(r)
                except ValueError:
                    return r
        return r

    if is_static:
        def method(*a: Any, **kw: Any) -> Any:
            s = current_session()
            return wrap_ret(s._op("call_static", cname, mname, *bind(a, kw)))
        method = staticmethod(method)  # type: ignore[assignment]
    else:
        def method(self: GodotObject, *a: Any, **kw: Any) -> Any:
            r = self._s._call(self, mname, bind(a, kw))
            return wrap_ret(r)
    f = method.__func__ if isinstance(method, staticmethod) else method
    f.__name__ = mname
    f.__qualname__ = f"{cname}.{mname}"
    sig = ", ".join(f"{p}: {a[1]}" + (f" = {a[2]}" if a[2] is not None else "") for p, a in zip(pnames, args))
    f.__doc__ = f"{cname}.{mname}({sig}{', ...' if is_vararg else ''}) -> {ret or 'void'}"
    return method


_ENUMS: dict[str, type] = {}


def _enum_by_name(name: str) -> type | None:
    if name in _ENUMS:
        return _ENUMS[name]
    if "." in name:
        c, e = name.split(".", 1)
        if c in bindings.metadata()["classes"]:
            get_class(c)
            return _ENUMS.get(name)
    return _global_enums().get(name)


def _global_enums() -> dict[str, type]:
    if "__global__" not in _ENUMS:
        for n, bitfield, values in bindings.metadata()["global_enums"]:
            # Variant.Type and Variant.Operator are kept under their dotted names: their members
            # (TYPE_STRING, OP_ADD) are global constants in GDScript, but there is no Variant class.
            _ENUMS[n] = (enum.IntFlag if bitfield else enum.IntEnum)(n, [(k, v) for k, v in values])
        _ENUMS["__global__"] = type
    return {k: v for k, v in _ENUMS.items() if "." not in k and k != "__global__"}


def global_constant(name: str) -> Any:
    _global_enums()
    for k, e in _ENUMS.items():
        if (k in ("Variant.Type", "Variant.Operator") or "." not in k) and k != "__global__" \
                and issubclass(e, enum.Enum) and name in e.__members__:
            return e[name]
    for k, v in bindings.metadata()["global_constants"]:
        if k == name:
            return v
    raise AttributeError(name)


def get_class(name: str) -> type:
    """The proxy class for a Godot class name, built on first use."""
    if name in _CLASSES:
        return _CLASSES[name]
    meta = bindings.metadata()["classes"].get(name)
    if meta is None:
        raise AttributeError(f"Godot has no class '{name}'.{_suggest(name, bindings.metadata()['classes'])}")
    if meta["api"] == "editor" and name not in bindings.EDITOR_BINDINGS:
        raise AttributeError(f"{name} is an editor class outside gdweaver's editor bindings "
                             f"({', '.join(sorted(bindings.EDITOR_BINDINGS))}); in a session from "
                             "gd.open_editor() its objects arrive as their nearest bound base class, "
                             "and obj.call('method', ...) reaches any method")
    parent = get_class(meta["p"]) if meta["p"] else GodotObject
    ns: dict[str, Any] = {"__slots__": (), "_godot_class": name, "_meta": meta, "__module__": "gdweaver",
                          "__qualname__": name, "__doc__": f"Godot {name}. See https://docs.godotengine.org/en/4.6/classes/class_{name.lower()}.html"}
    prop_types = dict(parent._prop_types)
    taken = set()
    for pname, t, flags in meta["pr"]:
        prop_types[pname] = t
        if "x" not in flags and pname.isidentifier() and not keyword.iskeyword(pname):
            ns[pname] = PropDesc(pname, t, flags, name)
            taken.add(pname)
    ns["_prop_types"] = prop_types
    for en, bitfield, values in meta["e"]:
        E = (enum.IntFlag if bitfield else enum.IntEnum)(en, [(k, v) for k, v in values])
        E.__qualname__ = f"{name}.{en}"
        _ENUMS[f"{name}.{en}"] = E
        ns[en] = E
        for k, _v in values:
            ns.setdefault(k, E[k])
    for k, v in meta["k"]:
        ns.setdefault(k, v)
    for mname, args, ret, flags in meta["m"]:
        pn = mname + "_" if keyword.iskeyword(mname) or mname in ("add", "find", "find_all", "vars", "free",
                                                                       "signal", "is_valid", "script") else mname
        if pn in taken:
            continue
        ns[pn] = _make_method(name, mname, args, ret, flags)
    for sname, sargs in meta["s"]:
        if sname.isidentifier() and sname not in ns:
            ns[sname] = SignalDesc(sname, sargs, name)
    h = _HELPERS.get(name)
    if h is not None:
        for k, v in vars(h).items():
            if not k.startswith("__"):
                ns[k] = v
    cls = type(name, (parent,), ns)
    _CLASSES[name] = cls
    return cls


def _nearest_class(name: str) -> type:
    """The proxy class for an engine object of class `name`: the class itself, or its nearest
    base class with bindings (an unbound editor class, an engine class ClassDB does not list)."""
    classes = bindings.metadata()["classes"]
    while name:
        try:
            return get_class(name)
        except AttributeError:
            name = classes.get(name, {}).get("p", "")
    return get_class("Object")


def is_editor_class(cls: type) -> bool:
    return any(c._meta.get("api") == "editor" for c in cls.__mro__ if issubclass(c, GodotObject) and c._meta)


# --- the session that hands out proxies -----------------------------------------------------

class ProxySession(Session):
    """Session whose results are proxies with identity instead of raw handles."""

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self._proxies: "weakref.WeakValueDictionary[int, GodotObject]" = weakref.WeakValueDictionary()
        self._batch: Batch | None = None
        self._script_props: dict[int, dict[str, int]] = {}
        self._script_meths: dict[int, dict[str, dict]] = {}
        self._chains: dict[str, list[str]] = {}     # engine class -> its ancestors (from the bridge)
        self._decode_hook = self._proxy_for

    # handle <-> proxy ---------------------------------------------------------------------
    def _proxy_for(self, h: dict) -> GodotObject:
        hid = variant.handle_id(h)
        p = self._proxies.get(hid)
        if p is not None:
            if h.get("path"):
                object.__setattr__(p, "_path", h["path"])
            return p
        name = h.get("class", "Object")
        if "chain" in h:
            self._chains[name] = [str(c) for c in h["chain"]]
        classes = bindings.metadata()["classes"]
        if name not in classes:
            # an engine class the bindings lack (EditorNode, IPUnix): its nearest bound ancestor
            name = next((c for c in self._chains.get(name, []) if c in classes), "Object")
        cls = _nearest_class(name)
        p = cls.__new__(cls)
        _init_slots(p, self, hid)
        object.__setattr__(p, "_kind", h.get("kind", ""))
        object.__setattr__(p, "_path", h.get("path", ""))
        object.__setattr__(p, "_script", h.get("script"))
        object.__setattr__(p, "_script_class", h.get("script_class"))
        self._register(p, hid)
        return p

    def _register(self, p: GodotObject, hid: int) -> None:
        self._proxies[hid] = p
        while hid in self._releases:
            self._releases.remove(hid)
        object.__setattr__(p, "_fin", weakref.finalize(p, _collected, weakref.ref(self), hid))

    def _encode_object(self, v: Any, batch: Batch | None) -> Any:
        if isinstance(v, GodotObject):
            if v._s is not self:
                if v._s.closed:
                    raise SessionClosed(f"{v!r} belongs to a closed session")
                raise WrongSession(f"{v!r} belongs to another Godot session")
            if self.closed:
                raise SessionClosed("this Godot session is closed; open a new one")
            if v._id is None:
                r = v._ref
                if r is None:
                    raise OperationNotExecuted(f"{type(v).__name__} was never created")
                if batch is not None and r._batch is batch:
                    return {"$r": r.index}
                if r._batch.state is BatchState.CREATED:
                    raise NotCommitted(f"{type(v).__name__} is created by a batch that has not committed")
                if r._batch.state is BatchState.UNKNOWN:
                    raise BatchStateError(f"{type(v).__name__} has an unknown outcome: the connection dropped")
                raise OperationNotExecuted(f"{type(v).__name__} was never created: its batch failed first")
            if batch is not None:
                batch._keep.append(v)
            return {"$h": variant.enc_int(v._id)}
        if isinstance(v, BoundValueMixin):
            obj = object.__getattribute__(v, "_obj")
            path = object.__getattribute__(v, "_bpath")
            if batch is not None and self._batch is batch:
                return {"$r": batch.get(obj, path).index}
            return variant.encode(self.get(obj, path), lambda x: self._encode_object(x, batch))
        return NotImplemented

    def _resolve_pending(self, batch: Batch, results: list) -> None:
        swap: dict[int, GodotObject] = {}       # id(decoded proxy) -> the placeholder it becomes
        for idx, ph in batch._pending.items():
            if idx < len(results) and isinstance(results[idx], GodotObject):
                d = results[idx]
                if d is ph:
                    continue
                if d._fin is not None:
                    d._fin.detach()
                object.__setattr__(ph, "_id", d._id)
                object.__setattr__(ph, "_kind", d._kind)
                self._register(ph, d._id)
                swap[id(d)] = ph
        if swap:                                # one pass, not one per placeholder
            for i, r in enumerate(results):
                ph = swap.get(id(r))
                if ph is not None:
                    results[i] = ph
        batch._pending.clear()

    # operations: immediate, or recorded into the active batch -------------------------------
    def _op(self, kind: str, *args: Any) -> Any:
        b = self._batch
        if b is not None:
            return getattr(b, kind)(*args)
        try:
            return self._one(kind, *args)
        except EngineError as e:
            if kind in ("call", "get", "set") and isinstance(args[0], GodotObject) and any(
                    "inside tree" in str(x.get("message", "")).lower()
                    or "is_inside_tree()" in str(x.get("message", "")) for x in e.engine_errors):
                what = f"{type(args[0])._godot_class}.{args[1]}" + ("()" if kind == "call" else "")
                raise NotInSceneTree(f"{what} needs the node inside a running scene tree. While "
                                     "authoring, use the local equivalent (transform instead of "
                                     "global_transform; transform = Transform3D(origin=...).looking_at(target) "
                                     "instead of look_at()), or use it during project.play().", e) from e
            raise

    def _call(self, obj: GodotObject, method: str, args: list) -> Any:
        return self._op("call", obj, method, *args)

    def _guard_shared(self, obj: GodotObject, prop: str) -> None:
        """Refuse edits to resources that belong to an imported file (lost on reimport, shared
        by every user). Standalone .tres/.res resources are edited deliberately and saved
        with project.save()."""
        p = obj._path
        if not p or not isinstance(obj, get_class("Resource")):
            return
        base = p.split("::", 1)[0]
        if base.startswith("res://.godot/imported/"):
            raise SharedResourceEdit(
                f"{type(obj)._godot_class} {p} comes from an imported file; it is shared by every user "
                f"and would be lost on reimport; refusing to set '{prop}'. To change it for one node "
                "only: paint = mesh_instance.make_material_unique(surface=0)")
        if self.project is not None and base.startswith("res://"):
            src = self.project / base[len("res://"):]
            if src.with_name(src.name + ".import").exists():
                raise SharedResourceEdit(
                    f"{type(obj)._godot_class} from {base} is shared by every user of that imported file "
                    f"and would be lost on reimport; refusing to set '{prop}'. To change it for one node "
                    "only: paint = mesh_instance.make_material_unique(surface=0)")

    def _script_vars(self, obj: GodotObject) -> dict[str, int]:
        if obj._id in self._script_props:
            return self._script_props[obj._id]
        script = self.get(obj, "script")
        if script is None:
            raise AttributeError(f"{obj!r} has no script attached; node.script = project.load('res://x.gd')")
        lst = self.call(script, "get_script_property_list")
        out = {str(d["name"]): int(d["type"]) for d in lst
               if int(d.get("usage", 0)) & PROPERTY_USAGE_SCRIPT_VARIABLE}
        self._script_props[obj._id] = out
        return out

    def _script_methods(self, obj: GodotObject) -> dict[str, dict]:
        """Methods of the script attached to obj (inherited script methods included); empty
        without a script. Cached per object until its script is replaced."""
        if obj._id in self._script_meths:
            return self._script_meths[obj._id]
        script = self.get(obj, "script")
        out: dict[str, dict] = {}
        if script is not None:
            for d in self.call(script, "get_script_method_list"):
                out.setdefault(str(d["name"]), d)
        self._script_meths[obj._id] = out   # type: ignore[index]
        return out

    def _forget_script(self, obj: GodotObject) -> None:
        self._script_props.pop(obj._id, None)   # type: ignore[arg-type]
        self._script_meths.pop(obj._id, None)   # type: ignore[arg-type]

    def _forget_all_scripts(self) -> None:
        """A script was recompiled: its variables and methods may have changed."""
        self._script_props.clear()
        self._script_meths.clear()

    def batch(self) -> Batch:
        return Batch(self)

    def close(self, timeout: float = 15.0) -> int | None:
        code = super().close(timeout)
        for p in list(self._proxies.values()):
            if p._fin is not None:
                p._fin.detach()
        return code


def _collected(sref: "weakref.ref[ProxySession]", hid: int) -> None:
    # Called by the garbage collector: never touch the network, only queue.
    s = sref()
    if s is None or s.closed or s.dead:
        return
    if s._proxies.get(hid) is None:
        s._releases.append(hid)


class ProxyBatch:
    """`with project.batch() as b:`: reads/calls inside return deferred values (Ref);
    new objects are placeholders bound at commit. One round trip for the whole block."""

    def __init__(self, session: ProxySession):
        self.s = session
        self.b: Batch | None = None

    def __enter__(self) -> Batch:
        if self.s._batch is not None:
            raise BatchStateError("batches do not nest")
        self.b = self.s.batch()
        self.s._batch = self.b
        return self.b

    def __exit__(self, exc_type, exc, tb) -> None:
        self.s._batch = None
        if exc_type is None:
            assert self.b is not None
            self.b.commit()
