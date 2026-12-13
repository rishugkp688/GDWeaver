"""Tests that run without Godot: variant codec, value math, framing, and the client
against a fake bridge.

The fake bridge speaks protocol 3 like gdweaver_bridge.gd, so the client side (handshake,
batching, $r references, error propagation, protocol checks, shutdown) is exercised.
It proves nothing about Godot itself; the engine tests do that.
"""
from __future__ import annotations

import json
import math
import socket
import struct
import threading
import time

import pytest

from gdweaver import variant as v
from gdweaver.errors import (BatchError, BatchStateError, EngineLost, EngineTimeout,
                              ImmutableValue, NotCommitted, OperationNotExecuted, ProtocolError,
                              StaleObjectError, UnsupportedValue)
from gdweaver.runtime import BatchState, Session
from gdweaver.transport import BridgeError, Connection


def wire(x):
    """Encode and pass through JSON, as on the socket."""
    return json.loads(json.dumps(v.encode(x)))


def bits(f: float) -> str:
    return "d:%d" % struct.unpack("<q", struct.pack("<d", f))[0]


# --- codec -----------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (42, "i:42"), (-7, "i:-7"), (1.5, bits(1.5)), (1.0, bits(1.0)), ("hi", "s:hi"),
    (v.StringName("n"), "sn:n"), (v.NodePath("A/B:position:x"), "np:A/B:position:x"),
    (True, True), (None, None),
    (v.Vector3(1, 2, 3), {"type": "Vector3", "args": [bits(1.0), bits(2.0), bits(3.0)]}),
    (v.Vector2i(1, -2), {"type": "Vector2i", "args": ["i:1", "i:-2"]}),
])
def test_encode(value, expected):
    assert v.encode(value) == expected


@pytest.mark.parametrize("x", [3, 3.0, -0.0, 1e-9, 2 ** 40, 0.1 + 0.2, 5e-324, 1e308,
                               -(2 ** 63), 2 ** 63 - 1, 2 ** 53 + 1, -(2 ** 53) - 1])
def test_numbers_exact(x):
    back = v.decode(wire(x))
    assert type(back) is type(x)
    assert struct.pack("<d", back) == struct.pack("<d", x) if isinstance(x, float) else back == x


def test_non_finite_floats():
    assert math.isnan(v.decode(wire(float("nan"))))
    assert v.decode(wire(float("inf"))) == float("inf")
    vec = v.decode(wire(v.Vector3(float("nan"), float("-inf"), 1)))
    assert math.isnan(vec.x) and vec.y == float("-inf")


def test_int64_bounds_rejected():
    with pytest.raises(UnsupportedValue):
        v.encode(2 ** 63)
    with pytest.raises(UnsupportedValue):
        v.encode(-(2 ** 63) - 1)
    with pytest.raises(UnsupportedValue):
        v.PackedInt64Array([2 ** 64])


def test_packed_int64_exact():
    vals = [-(2 ** 63), -(2 ** 53) - 1, -(2 ** 53), 2 ** 31, 2 ** 53, 2 ** 53 + 1, 2 ** 63 - 1, 0, 1, -1]
    back = v.decode(wire(v.PackedInt64Array(vals)))
    assert isinstance(back, v.PackedInt64Array) and list(back) == vals


def test_packed_round_trips():
    for value in [v.PackedByteArray(b"\x00\x01\xff" * 100), v.PackedFloat32Array([0.5, 1.25]),
                  v.PackedVector3Array([(1, 2, 3), (4, 5, 6)]), v.PackedColorArray([v.Color(1, 0, 0, 0.5)]),
                  v.PackedStringArray(["a", "", "🦊"]), v.PackedInt32Array([-(2 ** 31), 2 ** 31 - 1]),
                  v.PackedFloat64Array([0.1, -0.0, 1e300]), v.PackedVector2Array([]),
                  v.PackedVector4Array([(1, 2, 3, 4)])]:
        back = v.decode(wire(value))
        assert type(back) is type(value) and back == value
    assert v.encode(v.PackedByteArray(b"abc")) == {"type": "PackedByteArray", "b64": "YWJj"}


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def test_packed_numbers_travel_as_little_endian_bytes():
    assert v.encode(v.PackedInt32Array([1, -2])) == {
        "type": "PackedInt32Array", "raw": "AQAAAP7///8="}          # 01 00 00 00 fe ff ff ff
    w = v.encode(v.PackedVector3Array([(1, 2, 3)]))
    assert w["f"] == 4 and struct.unpack("<3f", __import__("base64").b64decode(w["raw"])) == (1, 2, 3)
    assert v.encode(v.PackedFloat32Array([])) == {"type": "PackedFloat32Array", "raw": ""}


def test_packed_float32_rounds_like_godot():
    """Float32, vector and colour arrays are 32-bit in Godot: the codec rounds the same way
    (round to nearest even), so the engine receives exactly the value it would have stored."""
    back = v.decode(wire(v.PackedColorArray([v.Color("#ff000080")])))
    assert back[0].a == f32(128 / 255)
    back = v.decode(wire(v.PackedFloat32Array([0.1, 1e39, -1e39, float("nan")])))
    assert back[0] == f32(0.1) and back[1] == math.inf and back[2] == -math.inf and math.isnan(back[3])


def test_packed_decodes_tagged_numbers_too():
    """The protocol 2 form (every number tagged) is still accepted."""
    assert v.decode({"type": "PackedFloat32Array", "args": ["i:1", v.enc_float(0.5)]}) == [1, 0.5]
    assert v.decode({"type": "PackedVector2Array", "args": ["i:1", "i:2"]}) == [v.Vector2(1, 2)]
    with pytest.raises(UnsupportedValue):
        v.decode({"type": "PackedVector3Array", "f": 4, "raw": "AAAAAA=="})   # 1 float, not 3


def test_packed_arrays_from_numpy():
    np = pytest.importorskip("numpy")
    pts = np.arange(12, dtype=np.float32).reshape(4, 3)
    a = v.PackedVector3Array(pts)
    assert a[1] == v.Vector3(3, 4, 5) and len(a) == 4
    assert v.PackedVector3Array(pts.ravel()) == a              # flat input is reshaped
    assert (a.to_numpy() == pts).all() and a.to_numpy().shape == (4, 3)
    assert v.PackedInt32Array(np.array([1, 2], dtype=np.int64)) == [1, 2]
    f = v.PackedFloat32Array(np.linspace(0, 1, 5))
    assert f == [0, 0.25, 0.5, 0.75, 1] and f.to_numpy().dtype == np.float32
    assert v.PackedColorArray(np.ones((2, 4))) == [v.Color(1, 1, 1, 1)] * 2
    with pytest.raises(UnsupportedValue, match=r"\(n, 3\)"):
        v.PackedVector3Array(np.zeros((2, 2)))
    with pytest.raises(UnsupportedValue):
        v.PackedInt32Array(np.array([2 ** 40]))


def test_structs_round_trip():
    xf = v.Transform3D(v.Basis((1, 0, 0), (0, 0.5, 0), (0, 0, 2)), (0, 2, 6))
    for value in [xf, v.Vector3i(1, 2, 3), v.AABB((1, 2, 3), (4, 5, 6)), v.Rect2(1, 2, 3, 4),
                  v.Plane(0, 1, 0, 5), v.Quaternion(0, 0, 0, 1), v.Transform2D.from_rotation(0.5, (3, 4)),
                  v.Projection(), v.Vector4i(1, 2, 3, 4), [1, "a", v.Vector2(1, 2)],
                  {"k": 1, 2: v.NodePath("x")}, "", "🦊 émoji"]:
        assert v.decode(wire(value)) == value


def test_typed_containers_keep_types():
    ta = v.TypedArray([1, 2], of=int)
    w = wire(ta)
    assert w["of"] == {"b": 2, "c": ""}
    back = v.decode(w)
    assert isinstance(back, v.TypedArray) and back.of == v.TypeDesc(2) and back == ta
    empty = v.decode(wire(v.TypedArray([], of="Node")))
    assert empty.of == v.TypeDesc(24, "Node") and empty == []
    td = v.decode(wire(v.TypedDict({"a": 1}, key=str, value=int)))
    assert isinstance(td, v.TypedDict) and td.key.builtin == 4 and td.value.builtin == 2


def test_handles_and_opaque():
    h = v.decode({"$h": 9, "class": "Node", "kind": "node"})
    assert h == v.Handle(9, "Node") and h.kind == "node"
    assert v.encode(v.Handle(9, "Node")) == {"$h": "i:9"}
    big = -9223372010514544640          # RefCounted ids have the top bit set: beyond 2^53
    assert v.decode(wire(v.Handle(big)))  == v.Handle(big)
    assert v.decode({"$h": f"i:{big}"}).id == big
    rid = v.decode({"type": "RID", "opaque": "RID(5)"})
    assert isinstance(rid, v.Opaque)
    with pytest.raises(UnsupportedValue):
        v.encode(rid)
    with pytest.raises(UnsupportedValue):
        v.encode(object())


def test_untagged_wire_strings_rejected():
    with pytest.raises(UnsupportedValue):
        v.decode("hello")


# --- value types -------------------------------------------------------------

def test_values_are_immutable_with_fix_in_message():
    p = v.Vector3(1, 2, 3)
    with pytest.raises(ImmutableValue, match="with_y"):
        p.y = 5  # type: ignore[misc]
    assert p.with_y(5) == v.Vector3(1, 5, 3)
    assert p + (1, 1, 1) == v.Vector3(2, 3, 4)
    assert hash(p) == hash(v.Vector3(1, 2, 3))


def test_vector_math():
    a, b = v.Vector3(1, 0, 0), v.Vector3(0, 1, 0)
    assert a.cross(b) == v.Vector3(0, 0, 1)
    assert a.dot(b) == 0
    assert (a * 2 - b).length() == pytest.approx(math.sqrt(5))
    assert a.rotated(v.Vector3(0, 1, 0), math.pi / 2).is_equal_approx(v.Vector3(0, 0, -1))
    assert v.Vector2(3, 4).normalized().is_equal_approx(v.Vector2(0.6, 0.8))
    assert v.Vector2i(7, 9) / 2 == v.Vector2i(3, 4)


def test_color_html():
    assert v.Color("#ff8000") == v.Color(1.0, 128 / 255, 0.0, 1.0)
    assert v.Color("#ff800080").a == pytest.approx(128 / 255)
    assert v.Color(1, 0.5, 0).to_html(False) == "ff8000"
    with pytest.raises(UnsupportedValue):
        v.Color("#xyz12")


def test_transform_math():
    t = v.Transform3D(origin=(1, 2, 3))
    assert t * v.Vector3(1, 0, 0) == v.Vector3(2, 2, 3)
    r = v.Transform3D(v.Basis.from_euler((0.3, 0.7, -0.2)), (4, 5, 6))
    assert (r * r.affine_inverse()).is_equal_approx(v.Transform3D())
    eu = v.Basis.from_euler((0.3, 0.7, -0.2)).get_euler()
    assert eu.is_equal_approx(v.Vector3(0.3, 0.7, -0.2))
    look = v.Transform3D(origin=(0, 0, 5)).looking_at((0, 0, 0))
    assert look.basis.z.is_equal_approx(v.Vector3(0, 0, 1))


def test_coerce():
    assert v.coerce((1, 2, 3), "Vector3") == v.Vector3(1, 2, 3)
    assert v.coerce("#00ff00", "Color") == v.Color(0, 1, 0)
    assert v.coerce(2, "float") == 2.0 and isinstance(v.coerce(2, "float"), float)
    with pytest.raises(UnsupportedValue):
        v.coerce("fast", "float")
    with pytest.raises(UnsupportedValue):
        v.coerce((1, 2), "Vector3")
    with pytest.raises(UnsupportedValue):
        v.coerce(1.5, "int")


# --- fake bridge -----------------------------------------------------------

class FakeBridge(threading.Thread):
    TOKEN = "t0k3n"

    def __init__(self, misbehave: str = ""):
        super().__init__(daemon=True)
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.objects: dict[int, dict] = {}
        self.next_id = 100
        self.received: list[dict] = []
        self.shut_down = False
        self.misbehave = misbehave

    def _recv(self, c):
        hdr = c.recv(4, socket.MSG_WAITALL)
        if len(hdr) < 4:
            return None
        (n,) = struct.unpack(">I", hdr)
        return json.loads(c.recv(n, socket.MSG_WAITALL))

    def _send(self, c, obj):
        obj = {"jsonrpc": "2.0", **obj}
        d = json.dumps(obj).encode()
        c.sendall(struct.pack(">I", len(d)) + d)

    def _dec(self, x, results):
        if isinstance(x, dict) and "$r" in x:
            return results[x["$r"]]
        if isinstance(x, dict) and "$h" in x:
            if x["$h"] not in self.objects:
                raise KeyError(f"stale handle {x['$h']}")
            return {"$h": x["$h"], "class": "Node"}
        return x

    def run(self):
        c, _ = self.srv.accept()
        authed = False
        while (msg := self._recv(c)) is not None:
            self.received.append(msg)
            rid, method, params = msg["id"], msg["method"], msg.get("params", {})
            if not authed:
                if method == "hello" and params.get("token") == self.TOKEN:
                    authed = True
                    self._send(c, {"id": rid, "result": {"role": "runtime", "protocol": 3,
                               "engine": {"major": 4, "minor": 6, "patch": 0},
                               "capabilities": ["object", "scene.save"], "diagnostics": []}})
                    continue
                self._send(c, {"id": rid, "error": {"code": -32001, "message": "authentication failed"}})
                break
            if self.misbehave == "wrong_id":
                self._send(c, {"id": rid + 7, "result": {"results": []}})
                continue
            if self.misbehave == "huge":
                c.sendall(struct.pack(">I", 0x7FFFFFFF))
                continue
            if self.misbehave == "garbage":
                c.sendall(struct.pack(">I", 5) + b"{nope")
                continue
            if self.misbehave == "silent":
                continue
            if self.misbehave == "drop":
                break
            if method == "shutdown":
                self.shut_down = True
                self._send(c, {"id": rid, "result": {"ok": True}})
                break
            results, enc = [], []
            try:
                for i, op in enumerate(params["ops"]):
                    k = op["op"]
                    if k == "new":
                        self.next_id += 1
                        self.objects[f"i:{self.next_id}"] = {}
                        r = {"$h": f"i:{self.next_id}", "class": op["class"], "kind": "node"}
                    elif k == "set":
                        t = self._dec(op["target"], results)
                        self.objects[t["$h"]][op["prop"]] = self._dec(op["value"], results)
                        r = None
                    elif k == "get":
                        t = self._dec(op["target"], results)
                        if op["prop"] not in self.objects[t["$h"]]:
                            raise LookupError(f"no property {op['prop']}")
                        r = self.objects[t["$h"]][op["prop"]]
                    elif k == "free":
                        t = self._dec(op["target"], results)
                        del self.objects[t["$h"]]
                        r = None
                    elif k == "release":
                        r = None
                    else:
                        raise LookupError(f"unknown op {k}")
                    results.append(r)
                    enc.append(r)
                self._send(c, {"id": rid, "result": {"results": enc, "warnings": [], "diagnostics": []}})
            except KeyError as e:
                self._send(c, {"id": rid, "error": {"code": -32020, "message": str(e).strip("'"),
                                                    "data": {"op_index": i, "results": enc}}})
            except LookupError as e:
                self._send(c, {"id": rid, "error": {"code": -32010, "message": str(e).strip("'"),
                                                    "data": {"op_index": i, "results": enc}}})
        c.close()


def _fake(misbehave: str = "") -> FakeBridge:
    fb = FakeBridge(misbehave)
    fb.start()
    return fb


@pytest.fixture
def fake():
    return _fake()


def _session(fb, timeout: float = 5) -> Session:
    conn = Connection("127.0.0.1", fb.port, timeout=timeout)
    info = conn.call("hello", {"token": FakeBridge.TOKEN, "protocol": 3})
    return Session(conn, info)


def test_handshake_and_capabilities(fake):
    s = _session(fake)
    assert s.engine_version == (4, 6, 0)
    assert "scene.save" in s.capabilities
    s.close()
    assert fake.shut_down


def test_wrong_token_rejected(fake):
    conn = Connection("127.0.0.1", fake.port, timeout=5)
    with pytest.raises(BridgeError, match="authentication failed"):
        conn.call("hello", {"token": "nope"})
    assert conn.closed


def test_batch_is_one_round_trip_with_refs(fake):
    s = _session(fake)
    with s.batch() as b:
        node = b.new("Node3D")
        b.set(node, "position", v.Vector3(1, 2, 3))
        pos = b.get(node, "position")
    assert b.state is BatchState.COMMITTED
    assert len(fake.received) == 2  # hello + one batch
    assert fake.received[1]["params"]["ops"][1]["target"] == {"$r": 0}
    assert isinstance(node.value, v.Handle) and node.value.cls == "Node3D"
    assert pos.value == v.Vector3(1, 2, 3)
    assert s.get(node, "position") == v.Vector3(1, 2, 3)  # committed ref usable later
    s.close()


def test_batch_failure_partial_results_and_no_replay(fake):
    s = _session(fake)
    b = s.batch()
    n = b.new("Node")
    b.set(n, "a", 1)
    bad = b.get(n, "missing")
    later = b.get(n, "a")
    with pytest.raises(BatchError) as ei:
        b.commit()
    assert ei.value.op_index == 2
    assert b.state is BatchState.FAILED
    assert isinstance(n.value, v.Handle)           # ran before the failure
    with pytest.raises(OperationNotExecuted):
        bad.value
    with pytest.raises(OperationNotExecuted, match="never ran"):
        later.value
    with pytest.raises(BatchStateError):
        b.commit()                                 # never replayed
    with pytest.raises(BatchStateError):
        b.new("Node")
    s.close()


def test_ref_before_commit():
    b = Session.__new__(Session)
    from gdweaver.runtime import Batch
    batch = Batch(b)
    r = batch.new("Node")
    with pytest.raises(NotCommitted):
        r.value


def test_stale_handle(fake):
    s = _session(fake)
    h = s.new("Node")
    with s.batch() as b:
        b.free(h)
    with pytest.raises(StaleObjectError, match="stale handle"):
        s.get(h, "name")
    s.close()


@pytest.mark.parametrize("mode, exc", [("wrong_id", ProtocolError), ("huge", ProtocolError),
                                       ("garbage", ProtocolError), ("drop", EngineLost)])
def test_bad_replies_close_the_connection(mode, exc):
    fb = _fake(mode)
    s = _session(fb)
    with pytest.raises(exc):
        s.new("Node")
    assert s.conn.closed and s.dead
    with pytest.raises(EngineLost):  # never reused
        s.new("Node")
    s.close()


def test_timeout_marks_outcome_unknown():
    fb = _fake("silent")
    s = _session(fb, timeout=0.5)
    b = s.batch()
    b.new("Node")
    t0 = time.monotonic()
    with pytest.raises(EngineTimeout, match="outcome unknown"):
        b.commit()
    assert time.monotonic() - t0 < 3
    assert b.state is BatchState.UNKNOWN
    with pytest.raises(BatchStateError):
        b.commit()
    s.close()


def test_loopback_only():
    with pytest.raises(ValueError):
        Connection("192.168.1.10", 1234)


def test_bridge_ships_in_package():
    from gdweaver.runtime import _bridge_source
    src = _bridge_source()
    assert src.startswith("extends SceneTree")
    assert '"127.0.0.1"' in src and "GDWEAVER_TOKEN" in src


def test_looking_at_refuses_degenerate_input():
    # Godot errors on these (and returns an identity Basis); a silent zero basis would break
    # a camera pointed straight down with the default up vector.
    from gdweaver.variant import Basis, Transform3D, Vector3
    for args, msg in [((Vector3(0, -1, 0),), "parallel"), ((Vector3(0, 0, 0),), "target"),
                      ((Vector3(0, 0, -1), Vector3(0, 0, 0)), "up vector")]:
        with pytest.raises(ValueError, match=msg):
            Basis.looking_at(*args)
    with pytest.raises(ValueError, match="parallel"):
        Transform3D(origin=Vector3(0, 5, 0)).looking_at(Vector3(0, 0, 0))
    b = Basis.looking_at(Vector3(0, -1, 0), Vector3(0, 0, -1))
    assert b.z.is_equal_approx(Vector3(0, 1, 0))
