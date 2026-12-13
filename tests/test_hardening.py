"""M0.5 hardening: B-01 to B-08 and scene ownership, against the real Godot binary.

Each test names the bug or design-doc test it covers. Run with GODOT_BIN set.
"""
from __future__ import annotations

import math
import os
import random
import signal
import socket
import struct
import subprocess
import sys
import textwrap
import time
import warnings
from pathlib import Path

import pytest

from conftest import GODOT, ROOT, copy_fixture, needs_godot, png_bytes, tree_snapshot
from godot_sdk import engine, variant as v
from godot_sdk.errors import (BatchError, EngineError, EngineLost, EngineStartError,
                              ImportFailed, ProjectLocked, StaleObjectError, UnsupportedEngine,
                              UnsupportedValue)
from godot_sdk.runtime import BatchState, GodotWarning, launch, start_bridge, _abort

pytestmark = needs_godot


@pytest.fixture
def hp(tmp_path):
    return copy_fixture("hardening_project", tmp_path / "hp")


@pytest.fixture
def s(hp):
    sess = launch(hp, godot=GODOT)
    yield sess
    sess.close()


def _sigs(s):
    with s.batch() as b:
        n = b.new("Node")
        b.set(n, "script", b.load("res://sigs.gd"))
        b.set(n, "name", "Sigs")
        b.call(b.get(b.tree(), "root"), "add_child", n)
    return n.value


# --- B-01: non-blocking sends --------------------------------------------------------

def test_b01_slow_reader_does_not_freeze_the_game(s):
    """TH-08/TH-09: a 24 MB reply while Python does not read; Godot keeps running frames."""
    with s.batch() as b:
        root = b.get(b.tree(), "root")
        pr = b.call(root, "get_node", v.NodePath("Probe"))
    probe = pr.value
    f0 = s.get(probe, "frames")
    # Send the request by hand and do not read the reply for 3 seconds.
    conn = s.conn
    req = {"jsonrpc": "2.0", "id": 999999, "method": "batch", "params": {"ops": [
        {"op": "vcall", "value": "s:x", "method": "", "expr": "v.repeat(a0).to_utf8_buffer()",
         "args": ["i:%d" % (24 * 1024 * 1024)]}]}}
    import json
    data = json.dumps(req).encode()
    conn.sock.sendall(struct.pack(">I", len(data)) + data)
    time.sleep(3.0)
    conn.sock.settimeout(60)
    (n,) = struct.unpack(">I", conn._recv_exact(4))
    reply = json.loads(conn._recv_exact(n))
    assert reply["id"] == 999999
    payload = v.decode(reply["result"]["results"][0])
    assert isinstance(payload, v.PackedByteArray) and len(payload) == 24 * 1024 * 1024
    assert set(payload[:1000]) == {ord("x")}
    conn._next_id = 1000000  # keep ids increasing after the manual request
    frames = s.get(probe, "frames") - f0
    assert frames > 150, f"game loop stalled while the client was not reading: {frames} frames in 3 s"


def test_b01_undeliverable_reply_closes_connection(hp, monkeypatch):
    """TH-13: outgoing buffer cap exceeded -> connection closed, EngineLost, nothing silent."""
    monkeypatch.setenv("GODOT_SDK_OUT_CAP", str(1024 * 1024))
    sess = launch(hp, godot=GODOT)
    try:
        with pytest.raises(EngineLost):
            sess.vcall("x", "", 5 * 1024 * 1024, expr="v.repeat(a0)")
        assert sess.dead
        assert sess.process.wait(timeout=15) == 5
    finally:
        sess.close()


# --- B-02: signal arguments --------------------------------------------------------------

@pytest.mark.parametrize("sig, args", [
    ("s0", []), ("s1", [None]), ("s4", [1, "two", v.Vector3(1, 2, 3), None]),
    ("s6", [1, 2, 3, 4, None, None]), ("s8", [1.5, None, "x", None, 5, v.NodePath("A:b"), [1, None], None]),
])
def test_b02_signal_args_count_order_types_nulls(s, sig, args):
    n = _sigs(s)
    with s.batch() as b:
        b.call(n, "call_deferred", "emit_signal", sig, *args)
        got = b.await_signal(n, sig, 60)
    assert got.value == args
    assert [type(x) for x in got.value] == [type(x) for x in args]


# --- B-03: typed containers -------------------------------------------------------------

def test_b03_typed_array_of_nodes_round_trip(s):
    n = _sigs(s)
    with s.batch() as b:
        for i in range(3):
            b.call(n, "add_child", b.new("Node3D"))
        kids = b.call(n, "get_children")
    kids = kids.value
    assert isinstance(kids, v.TypedArray) and kids.of == v.TypeDesc(24, "Node") and len(kids) == 3
    assert all(isinstance(k, v.Handle) for k in kids)
    assert s.call(n, "take", kids) == 3                      # accepted where Array[Node] is expected
    s.set(n, "nodes", kids)
    back = s.get(n, "nodes")
    assert isinstance(back, v.TypedArray) and back.of.class_name == "Node" and list(back) == list(kids)


def test_b03_typed_containers_builtin_empty_nested_script(s):
    n = _sigs(s)
    s.set(n, "counts", v.TypedDict({"a": 1, "b": 2}, key=str, value=int))
    d = s.get(n, "counts")
    assert isinstance(d, v.TypedDict) and d == {"a": 1, "b": 2} and d.key.builtin == 4 and d.value.builtin == 2
    s.set(n, "nodes", v.TypedArray([], of="Node"))
    e = s.get(n, "nodes")
    assert isinstance(e, v.TypedArray) and e == [] and e.of.class_name == "Node"
    nested = v.TypedArray([v.TypedArray([1, 2], of=int), [3]], of="Array")
    s.set(n, "grid", nested)
    g = s.get(n, "grid")
    assert g.of.builtin == 28 and g[0] == [1, 2] and isinstance(g[0], v.TypedArray) and g[1] == [3]
    script_typed = s.vcall(v.TypedArray([], of="res://sigs.gd"), "", expr="v")
    assert script_typed.of.script == "res://sigs.gd"
    with pytest.raises(BatchError, match="did not accept"):
        s.set(n, "nodes", v.TypedArray([1], of=int))     # wrong element type rejected, not dropped


# --- B-04: integer and Variant precision ---------------------------------------------------

def _echo(s, value):
    return s.vcall(value, "", expr="v")


def test_b04_int64_boundaries_exact(s):
    vals = [2 ** 31 - 1, 2 ** 31, -(2 ** 31) - 1, 2 ** 53 - 1, 2 ** 53, 2 ** 53 + 1, -(2 ** 53) - 1,
            2 ** 63 - 1, -(2 ** 63), 0, 1, -1]
    assert list(_echo(s, v.PackedInt64Array(vals))) == vals
    assert _echo(s, vals) == vals
    for x in vals:
        assert _echo(s, x) == x
    with pytest.raises(UnsupportedValue):
        _echo(s, 2 ** 63)


def test_b04_doubles_exact_and_non_finite(s):
    random.seed(7)
    vals = [0.1 + 0.2, 5e-324, 2.2250738585072014e-308, 1e308, -0.0, 1 / 3] + [
        struct.unpack("<d", struct.pack("<Q", random.getrandbits(64)))[0] for _ in range(300)]
    vals = [x for x in vals if math.isfinite(x)]
    back = _echo(s, vals)
    assert [struct.pack("<d", x) for x in back] == [struct.pack("<d", x) for x in vals]
    assert list(_echo(s, v.PackedFloat64Array(vals))) == vals
    assert math.isnan(_echo(s, float("nan"))) and _echo(s, float("-inf")) == float("-inf")
    vec = _echo(s, v.Vector3(float("nan"), float("inf"), 1.0))
    assert math.isnan(vec.x) and vec.y == float("inf")


def test_b04_struct_precision_follows_destination(s):
    """Vector components are 32-bit in this (single-precision) build; Color always is."""
    assert s.precision == "single"
    f32 = lambda x: struct.unpack("<f", struct.pack("<f", x))[0]  # noqa: E731
    vec = _echo(s, v.Vector3(0.1, 0.2, 0.3))
    assert vec == v.Vector3(f32(0.1), f32(0.2), f32(0.3))
    assert vec.is_equal_approx(v.Vector3(0.1, 0.2, 0.3))
    col = _echo(s, v.Color(0.1, 0.2, 0.3, 0.4))
    assert col == v.Color(f32(0.1), f32(0.2), f32(0.3), f32(0.4))
    xf = v.Transform3D(v.Basis.from_euler((0.3, 0.2, 0.1)), (1.5, -2.25, 3))
    assert _echo(s, xf).is_equal_approx(xf)


def test_b04_strings_paths_names(s):
    for x in ["", "🦊 émoji \n\t\"q\"", v.StringName("name"), v.NodePath("A/B:position:x"), v.NodePath("")]:
        back = _echo(s, x)
        assert back == x and type(back) is type(x)
    assert _echo(s, v.PackedByteArray(bytes(range(256)) * 10)) == bytes(range(256)) * 10
    # Regression: an empty PackedByteArray made Godot log an error while encoding the reply.
    assert _echo(s, v.PackedByteArray(b"")) == b""
    s.ping()
    assert not [d for d in s.diagnostics if "raw_to_base64" in str(d.get("function"))]
    # RIDs round-trip (same process only): methods that take RIDs stay callable.
    rid = s.call(s.new("BoxMesh"), "get_rid")
    assert isinstance(rid, v.RID) and rid.is_valid()
    assert _echo(s, rid) == rid
    assert s.vcall(None, "", expr="RID()") == v.RID(0)
    # A Callable bound to an object method round-trips; a lambda stays opaque and is refused.
    n = s.new("Node")
    cb = s.vcall(n, "", expr="Callable(v, 'queue_free')")
    assert isinstance(cb, v.Callable) and cb.object == n and cb.method == "queue_free"
    assert _echo(s, cb) == cb
    sigs = _sigs(s)
    lam = s.call(sigs, "make_lambda")
    assert isinstance(lam, v.Opaque) and lam.type == "Callable"
    with pytest.raises(UnsupportedValue):
        _echo(s, lam)


def test_b04_basis_layout_matches_godot_columns(s):
    b = v.Basis((1, 2, 3), (4, 5, 6), (7, 8, 10))
    assert s.vcall(b, "", expr="v.x") == v.Vector3(1, 2, 3)
    assert s.vcall(b, "", expr="v.z") == v.Vector3(7, 8, 10)
    t2 = v.Transform2D((1, 2), (3, 4), (5, 6))
    assert s.vcall(t2, "", expr="v.y") == v.Vector2(3, 4)
    assert s.vcall(v.Rect2(1, 2, 3, 4), "", expr="v.size") == v.Vector2(3, 4)
    assert s.vcall(v.Plane(0, 1, 0, 5), "", expr="v.d") == 5.0


# --- B-05: engine error capture --------------------------------------------------------------

def test_b05_silent_engine_failure_fails_the_op(s):
    """PR-01: add_child of a node that already has a parent returns normally but logs an error."""
    with s.batch() as b:
        a, c, child = b.new("Node"), b.new("Node"), b.new("Node")
        b.call(a, "add_child", child)
    b2 = s.batch()
    ok = b2.call(c, "get_child_count")
    b2.call(c, "add_child", child.value)
    never = b2.call(c, "get_child_count")
    with pytest.raises(EngineError) as ei:
        b2.commit()
    e = ei.value
    assert e.op_index == 1 and "already has a parent" in str(e)
    assert e.engine_errors[0]["function"] == "add_child"
    assert ok.value == 0 and b2.state is BatchState.FAILED


def test_b05_warnings_attached_errors_from_scripts(s):
    n = _sigs(s)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert s.call(n, "warn") == 7
    assert any("SIGS_WARNING" in str(x.message) for x in w if issubclass(x.category, GodotWarning))
    with pytest.raises(EngineError, match="SIGS_BOOM") as ei:
        s.call(n, "boom")
    assert "sigs.gd" in ei.value.engine_errors[0].get("backtrace", "")


def test_b05_background_errors_go_to_diagnostics(s):
    """PR-02: an autoload logging errors between ops never fails an op."""
    probe = s.call(s.get(s._one("tree"), "root"), "get_node", v.NodePath("Probe"))
    s.set(probe, "noisy", True)
    for _ in range(20):
        s.get(probe, "frames")
        time.sleep(0.02)
    s.wait_frames(30)   # errors during waits come back as warnings, not failures
    s.set(probe, "noisy", False)
    assert any("PROBE_BACKGROUND_ERROR" in d["message"] for d in s.diagnostics)


def test_b05_deferred_errors_attributed_with_flush(s):
    """TH-01: an error in a deferred call fails the batch only when the batch flushes."""
    n = _sigs(s)
    with pytest.raises(EngineError) as ei:
        with s.batch() as b:
            b.call(n, "deferred_boom")
            b.flush()
    assert ei.value.op_index == 1 and ei.value.engine_errors[0].get("deferred") is True
    s.call(n, "deferred_boom")      # without flush: the call succeeds; the error is still reported,
    with warnings.catch_warnings(record=True) as w:   # as a warning of the next wait or as a
        warnings.simplefilter("always")               # session diagnostic, never dropped
        s.wait_frames(2)
        s.get(n, "name")
    assert (any("SIGS_BOOM" in d["message"] for d in s.diagnostics)
            or any("SIGS_BOOM" in str(x.message) for x in w))


def test_b05_worker_thread_errors_not_attributed(s):
    """TH-03: errors logged from another thread go to diagnostics with their thread id."""
    n = _sigs(s)
    s.call(n, "thread_boom")
    s.get(n, "name")
    hits = [d for d in s.diagnostics if "SIGS_THREAD_BOOM" in d["message"]]
    assert hits and hits[0]["thread"] != 1


def test_b05_set_postconditions(s):
    """PR-07: a value the engine clamps succeeds with a warning; a rejected value fails."""
    sl = s.new("HSlider")
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        s.set(sl, "value", 500.0)
    assert s.get(sl, "value") == 100.0
    assert any("adjusted" in str(x.message) for x in w)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        s.set(sl, "value", 500.0)        # clamped to the value it already had: still a warning
    assert any("adjusted" in str(x.message) for x in w)
    n = s.new("Node")
    with pytest.raises(BatchError):
        s.set(n, "script", _node3d_script(s))


def _node3d_script(s):
    gs = s.new("GDScript")
    s.set(gs, "source_code", "extends Node3D\n")
    s.call(gs, "reload")
    return gs


def test_b05_save_postconditions(s, hp):
    """PR-06: a save to an unwritable or outside path fails with the path in the error."""
    m = s.new("StandardMaterial3D")
    with pytest.raises(BatchError, match="outside res://"):
        with s.batch() as b:
            b.save(m, "/tmp/escape.tres")
    with pytest.raises(BatchError, match="res://nope/missing/m.tres"):
        with s.batch() as b:
            b.save(m, "res://nope/missing/m.tres")
    with s.batch() as b:
        p = b.save(m, "res://ok.tres")
    assert p.value == "res://ok.tres" and (hp / "ok.tres").exists()


# --- B-06: protocol reliability ---------------------------------------------------------------

def _raw_bridge(hp):
    proc, port, token, log, _, run_dir, lock, _ = start_bridge(hp, godot=GODOT)
    return proc, port, token, log, run_dir, lock


@pytest.mark.parametrize("junk", [b"\x00\x00\x00\x05{nope", b"\xff\xff\xff\xff",
                                  struct.pack(">I", 12) + b"[1, 2, 3]   ", os.urandom(64)])
def test_b06_malformed_frames_close_cleanly(hp, junk):
    proc, port, token, log, run_dir, lock = _raw_bridge(hp)
    try:
        c = socket.create_connection(("127.0.0.1", port), timeout=10)
        c.sendall(junk)
        c.settimeout(10)
        try:
            while c.recv(65536):
                pass
        except (ConnectionResetError, socket.timeout):
            pass
        code = proc.wait(timeout=15)
        assert code in (0, 4), "\n".join(log)
        assert not any("crash" in l.lower() or "signal" in l.lower() for l in log)
    finally:
        _abort(proc, run_dir, lock)


def test_b06_protocol_version_checked(hp):
    from godot_sdk.transport import Connection
    from godot_sdk.errors import BridgeError
    proc, port, token, log, run_dir, lock = _raw_bridge(hp)
    try:
        c = Connection("127.0.0.1", port)
        with pytest.raises(BridgeError, match="protocol mismatch"):
            c.call("hello", {"token": token, "protocol": 1})
        assert proc.wait(timeout=15) == 0
    finally:
        _abort(proc, run_dir, lock)


def test_b06_startup_timeout_without_client(hp):
    proc, port, token, log, _, run_dir, lock, _ = start_bridge(hp, godot=GODOT, timeout=5)
    try:
        t0 = time.monotonic()
        code = proc.wait(timeout=30)
        assert code == 3 and time.monotonic() - t0 < 15, "\n".join(log)
    finally:
        _abort(proc, run_dir, lock)


# --- B-07: startup, versions and import ------------------------------------------------------

def _stub_binary(tmp_path: Path, version: str) -> str:
    p = tmp_path / "fake_godot"
    p.write_text(f"#!/bin/sh\necho {version}\n")
    p.chmod(0o755)
    return str(p)


def test_b07_binary_validation(tmp_path, hp):
    before = tree_snapshot(hp, ignore_godot=False)
    with pytest.raises(UnsupportedEngine, match="4.3"):
        launch(hp, godot=_stub_binary(tmp_path, "4.3.stable.official.abc"))
    with pytest.raises(UnsupportedEngine, match="does not exist"):
        launch(hp, godot=str(tmp_path / "missing"))
    with pytest.raises(UnsupportedEngine, match="does not look like"):
        launch(hp, godot="/bin/true")
    assert tree_snapshot(hp, ignore_godot=False) == before     # nothing touched


def test_b07_failed_start_reports_and_cleans_up(tmp_path, hp):
    stub = tmp_path / "dies"
    real = engine.engine_version(GODOT)[1]                      # the version this process uses
    stub.write_text(f"#!/bin/sh\nif [ \"$1\" = --version ]; then echo {real}; exit 0; fi\n"
                    "echo BRIDGE_PARSE_FAILED; exit 7\n")
    stub.chmod(0o755)
    runs_before = set((engine.cache_dir() / "run").glob(f"{os.getpid()}-*"))
    with pytest.raises(EngineStartError, match="code 7") as ei:
        launch(hp, godot=str(stub), import_assets="never")
    assert "BRIDGE_PARSE_FAILED" in str(ei.value)
    assert set((engine.cache_dir() / "run").glob(f"{os.getpid()}-*")) == runs_before
    launch(hp, godot=GODOT).close()      # lock was released


def _asset_project(tmp_path: Path) -> Path:
    p = tmp_path / "assets"
    p.mkdir()
    (p / "project.godot").write_text('config_version=5\n\n[application]\n\nconfig/name="assets"\n')
    (p / "icon.png").write_bytes(png_bytes(16, 8))
    (p / "hero.gd").write_text("class_name Hero\nextends Node\n\nvar hp := 3\n")
    (p / "uses_hero.gd").write_text("extends Node\n\nfunc make() -> int:\n\treturn Hero.new().hp\n")
    return p


def test_b07_fresh_clone_import(tmp_path):
    """LC-01: PNG and class_name script, no .godot: launch imports, texture loads, class resolves."""
    p = _asset_project(tmp_path)
    with launch(p, godot=GODOT) as s:
        assert s.import_report is not None and s.import_report.ran
        tex = s.load("res://icon.png")
        assert tex.cls == "CompressedTexture2D"
        assert s.call(tex, "get_width") == 16
        with s.batch() as b:
            n = b.new("Node")
            b.set(n, "script", b.load("res://uses_hero.gd"))
            hp_ = b.call(n, "make")
            b.free(n)
        assert hp_.value == 3
    with launch(p, godot=GODOT) as s:                   # second launch: cache is current
        assert s.import_report is not None and not s.import_report.ran


def test_b07_stale_import_detected(tmp_path):
    """LC-02: PNG changed after import -> reimported, new size seen."""
    p = _asset_project(tmp_path)
    launch(p, godot=GODOT).close()
    time.sleep(1.1)
    (p / "icon.png").write_bytes(png_bytes(32, 8))
    assert engine.import_reasons(p)
    with launch(p, godot=GODOT) as s:
        assert s.import_report.ran
        assert s.call(s.load("res://icon.png"), "get_width") == 32


def test_b07_broken_asset(tmp_path):
    """LC-03: corrupt PNG -> diagnostics naming it; strict mode raises ImportFailed."""
    p = _asset_project(tmp_path)
    (p / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\nthis is not a png")
    with launch(p, godot=GODOT) as s:
        assert any("broken.png" in e for e in s.import_report.errors), s.import_report.log[-3000:]
    assert "broken.png" in " ".join(engine.invalid_imports(p))
    assert not engine.import_reasons(p)          # no pointless re-import on every launch
    with launch(p, godot=GODOT) as s:             # still reported on later launches
        assert any("broken.png" in e for e in s.import_report.errors)
    with pytest.raises(ImportFailed, match="broken.png"):
        launch(p, godot=GODOT, strict_import=True)
    launch(p, godot=GODOT).close()               # strict failure released the lock


# --- B-08: cleanup and isolation --------------------------------------------------------------

def test_b08_second_session_refused_until_first_closes(hp):
    s1 = launch(hp, godot=GODOT)
    try:
        with pytest.raises(ProjectLocked):
            launch(hp, godot=GODOT)
    finally:
        s1.close()
    launch(hp, godot=GODOT).close()


def test_b08_session_leaves_project_untouched(hp):
    before = tree_snapshot(hp)
    with launch(hp, godot=GODOT) as s:
        assert not (hp / ".godot_sdk").exists()
        run_dir = s.run_dir
        assert run_dir.is_dir() and not str(run_dir).startswith(str(hp))
        s.get(s.new("Node"), "name")
    assert not run_dir.exists()
    assert s.process.poll() is not None
    assert tree_snapshot(hp) == before


def test_b08_python_exception_still_cleans_up(hp):
    with pytest.raises(ZeroDivisionError):
        with launch(hp, godot=GODOT) as s:
            1 / 0
    assert s.closed and s.process.poll() is not None and not s.run_dir.exists()


def test_b08_godot_crash_mid_request(hp):
    """PR-04: engine crash -> EngineLost with exit status and log tail, outcome unknown."""
    s = launch(hp, godot=GODOT)
    b = s.batch()
    b.call(b.singleton("OS"), "crash", "SDK_TEST_CRASH")
    with pytest.raises(EngineLost) as ei:
        b.commit()
    assert b.state is BatchState.UNKNOWN
    assert ei.value.exit_code is not None and ei.value.exit_code != 0
    assert ei.value.log_tail and "SDK_TEST_CRASH" in "\n".join(s.log)
    s.close()
    assert not s.run_dir.exists()
    launch(hp, godot=GODOT).close()


def test_b08_godot_killed_during_wait(hp):
    """PR-05: Godot killed with -9 during wait_frames."""
    s = launch(hp, godot=GODOT)
    pid = s.process.pid
    import threading
    threading.Timer(0.5, lambda: os.kill(pid, signal.SIGKILL)).start()
    with pytest.raises(EngineLost):
        s.wait_frames(100000)
    s.close()
    assert s.process.poll() is not None


def test_b08_python_killed_with_sigkill(hp, tmp_path):
    """LC-05: Python killed with -9 mid-session: Godot exits within 5 s, next launch recovers."""
    info = tmp_path / "child.txt"
    child = textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(ROOT)!r})
        from godot_sdk import launch
        s = launch({str(hp)!r}, godot={GODOT!r})
        open({str(info)!r}, "w").write(f"{{s.process.pid}} {{s.run_dir}}")
        os.kill(os.getpid(), signal.SIGKILL)
    """)
    subprocess.run([sys.executable, "-c", child], timeout=60)
    gpid, run_dir = info.read_text().split()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and engine._pid_alive(int(gpid)):
        time.sleep(0.1)
    alive = engine._pid_alive(int(gpid))
    if alive:  # a zombie still counts as gone; check /proc state on Linux
        try:
            alive = "Z" not in Path(f"/proc/{gpid}/stat").read_text().split()[2]
        except OSError:
            alive = False
    assert not alive, "Godot kept running after Python was killed"
    assert Path(run_dir).exists()           # stale until the next launch reaps it
    launch(hp, godot=GODOT).close()          # lock is free again; stale folder reaped
    assert not Path(run_dir).exists()


# --- scene ownership --------------------------------------------------------------------------

def _enemy_scene(s):
    with s.batch() as b:
        enemy = b.new("CharacterBody3D")
        b.set(enemy, "name", "Enemy")
        mesh = b.new("MeshInstance3D")
        b.set(mesh, "mesh", b.new("BoxMesh"))
        b.add_child(enemy, mesh, "Mesh")
        col = b.new("CollisionShape3D")
        b.set(col, "shape", b.new("BoxShape3D"))
        b.add_child(enemy, col, "Collision")
        b.save_scene(enemy, "res://enemy.tscn")
        b.free(enemy)


def test_ownership_new_child_under_instance_persists(s, hp):
    _enemy_scene(s)
    with s.batch() as b:
        main = b.new("Node3D")
        b.set(main, "name", "Main")
        inst = b.call(b.load("res://enemy.tscn"), "instantiate")
        b.add_child(main, inst, "Enemy")
        bar = b.new("Sprite3D")
        b.add_child(inst, bar, "HealthBar")
        saved = b.save_scene(main, "res://main.tscn")
        b.free(main)
    text = (hp / "main.tscn").read_text()
    assert '[node name="HealthBar" type="Sprite3D" parent="Enemy"' in text
    assert 'name="Mesh"' not in text, "instance was flattened"
    with s.batch() as b:
        m = b.call(b.load("res://main.tscn", fresh=True), "instantiate")
        has = b.call(m, "has_node", v.NodePath("Enemy/HealthBar"))
        orig = b.call(m, "has_node", v.NodePath("Enemy/Mesh"))
        b.free(m)
    assert has.value and orig.value


def test_ownership_changed_original_child_made_editable_or_rejected(s, hp):
    _enemy_scene(s)

    def build(editable):
        with s.batch() as b:
            main = b.new("Node3D")
            inst = b.call(b.load("res://enemy.tscn"), "instantiate", 1)  # GEN_EDIT_STATE_INSTANCE, as the editor
            b.add_child(main, inst, "Enemy")
            mesh = b.call(inst, "get_node", v.NodePath("Mesh"))
            b.set(mesh, "position", v.Vector3(0, 2, 0))
            r = b.save_scene(main, f"res://main_{editable}.tscn", editable=editable)
            b.free(main)
        return r

    with pytest.raises(BatchError, match="changed original nodes") as ei:
        build("error")
    assert not (hp / "main_error.tscn").exists()
    with s.batch() as b:   # free the tree left over from the failed batch
        pass
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        build("auto")
    assert any("editable children" in str(x.message) for x in w)
    text = (hp / "main_auto.tscn").read_text()
    assert '[editable path="Enemy"]' in text
    assert "sub_resource" not in text, "the instance's resources were embedded as copies"
    with s.batch() as b:
        m = b.call(b.load("res://main_auto.tscn", fresh=True), "instantiate")
        pos = b.get(b.call(m, "get_node", v.NodePath("Enemy/Mesh")), "position")
        b.free(m)
    assert pos.value == v.Vector3(0, 2, 0)


def test_ownership_removed_original_node_rejected(s, hp):
    _enemy_scene(s)
    with pytest.raises(BatchError, match="was removed"):
        with s.batch() as b:
            main = b.new("Node3D")
            inst = b.call(b.load("res://enemy.tscn"), "instantiate")
            b.add_child(main, inst, "Enemy")
            b.free(b.call(inst, "get_node", v.NodePath("Collision")))
            b.save_scene(main, "res://main_removed.tscn")
    assert not (hp / "main_removed.tscn").exists()


def test_stale_handle_typed_error(s):
    n = s.new("Node")
    s._one("free", n)
    with pytest.raises(StaleObjectError, match="Node was freed"):
        s.get(n, "name")
