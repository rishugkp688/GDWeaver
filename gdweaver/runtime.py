"""Runtime session: drive a headless Godot process through the generic bridge.

Trusted local development tool. The bridge listens on loopback only, the token is
fresh per session and passed through the environment, and Godot runs with the
caller's ordinary user privileges. The bridge script lives in a run folder in the
user's cache, never inside the project.
"""
from __future__ import annotations

import atexit
import enum
import os
import secrets
import shutil
import subprocess
import threading
import time
import warnings
import weakref
from collections import deque
from importlib import resources
from pathlib import Path
from typing import Any, Callable

from . import engine, ledger, variant
from .errors import (BatchError, BatchStateError, BridgeError, EngineError, EngineLost,
                     EngineStartError, NotCommitted, OperationNotExecuted, ProtocolError,
                     RequiresCapability, SessionClosed, StaleObjectError, UnsupportedEngine,
                     WrongSession)
from .transport import Connection
from .variant import Handle, NodePath

PROTOCOL = 3


class GodotWarning(UserWarning):
    """Godot accepted an operation but reported something (an adjusted value, an engine warning)."""


class BatchState(enum.Enum):
    CREATED = "created"
    EXECUTING = "executing"
    COMMITTED = "committed"
    FAILED = "failed"
    UNKNOWN = "unknown"   # the connection dropped mid-request: the outcome is not known


class Ref:
    """The result of an operation in a batch; readable once the batch has committed."""

    def __init__(self, batch: "Batch", index: int):
        self._batch = batch
        self.index = index

    @property
    def value(self) -> Any:
        b = self._batch
        if b.state is BatchState.COMMITTED:
            return b.results[self.index]
        if b.state is BatchState.FAILED:
            assert b.error is not None
            failed_at = b.error.op_index if b.error.op_index is not None else -1
            if self.index < failed_at:
                return b.error.completed[self.index]
            raise OperationNotExecuted(
                f"operation {self.index} " + ("failed" if self.index == failed_at else "never ran")
                + f": the batch stopped at operation {failed_at}: {b.error.message}") from b.error
        if b.state is BatchState.UNKNOWN:
            raise BatchStateError(f"operation {self.index} has an unknown outcome: the connection "
                                  "dropped while the batch ran")
        raise NotCommitted(f"operation {self.index} has not run yet: its batch is not committed")

    def __repr__(self) -> str:
        return f"<Ref op#{self.index} {self._batch.state.value}>"

    def _deferred(self, *_: Any) -> Any:
        raise NotCommitted(f"operation {self.index} is a deferred value inside a batch: it has no "
                           "value until the batch commits. Read it with .value after the batch, or "
                           "read the property before the batch (compound updates such as "
                           "node.position.y += 1 need a value and cannot run inside a batch)")

    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = _deferred
    __iadd__ = __isub__ = __neg__ = __bool__ = __iter__ = __len__ = __getitem__ = _deferred
    __float__ = __int__ = __index__ = _deferred


class Batch:
    """Records operations and sends them in one round trip on commit.

    Not a transaction: if operation k fails, operations before k stay applied, k and
    later ones are not, and the BatchError says which. A batch that failed or whose
    outcome is unknown is never replayed."""

    def __init__(self, session: "Session"):
        self.session = session
        self.ops: list[dict] = []
        self.state = BatchState.CREATED
        self.results: list | None = None
        self.error: BatchError | None = None
        self.warnings: list[dict] = []
        self.diagnostics: list[dict] = []
        self._pending: dict[int, Any] = {}   # op index -> placeholder proxy created in this batch
        # Proxies the ops refer to, kept alive until the batch commits: a temporary proxy
        # (project.tree, a method's return value) collected before then would queue a release
        # that reaches the bridge ahead of the ops, which would then see a stale handle.
        self._keep: list[Any] = []
        self._ledger: dict[int, tuple[str, Any, str]] = {}   # filled only when ledger.enabled()
        self._numpy: set[int] = set()        # op indices whose packed arrays decode to numpy

    # encoding --------------------------------------------------------------------
    def _hook(self, v: Any) -> Any:
        if isinstance(v, Ref):
            if v._batch is self:
                return {"$r": v.index}
            return variant.encode(v.value, self._hook)
        return self.session._encode_object(v, self)

    def _enc(self, v: Any) -> Any:
        return variant.encode(v, self._hook)

    def _add(self, op: dict, target: Any = None, member: str = "") -> Ref:
        if self.state is not BatchState.CREATED:
            raise BatchStateError(f"cannot add operations to a {self.state.value} batch")
        self.ops.append(op)
        if member and ledger.enabled():
            ledger.note(self, len(self.ops) - 1, op["op"], target, member)
        return Ref(self, len(self.ops) - 1)

    # generic operations ----------------------------------------------------------------
    def new(self, cls: str) -> Ref:
        return self._add({"op": "new", "class": cls}, cls, cls)

    def call(self, target: Any, method: str, *args: Any) -> Ref:
        return self._add({"op": "call", "target": self._enc(target), "method": method,
                          "args": [self._enc(a) for a in args]}, target, method)

    def call_static(self, cls: str, method: str, *args: Any) -> Ref:
        return self._add({"op": "call_static", "class": cls, "method": method,
                          "args": [self._enc(a) for a in args]}, cls, method)

    def vcall(self, value: Any, method: str, *args: Any, expr: str = "") -> Ref:
        """Call a method on a builtin value in the engine (for example Vector3.rotated)."""
        return self._add({"op": "vcall", "value": self._enc(value), "method": method, "expr": expr,
                          "args": [self._enc(a) for a in args]})

    def get(self, target: Any, prop: str) -> Ref:
        return self._add({"op": "get", "target": self._enc(target), "prop": prop}, target, prop)

    def as_numpy(self, ref: Ref) -> Ref:
        """Decode this operation's numeric packed arrays as numpy arrays (no per-element objects)."""
        self._numpy.add(ref.index)
        return ref

    def set(self, target: Any, prop: str, value: Any, check: bool = True) -> Ref:
        return self._add({"op": "set", "target": self._enc(target), "prop": prop,
                          "value": self._enc(value), "check": check}, target, prop)

    def props(self, target: Any) -> Ref:
        return self._add({"op": "props", "target": self._enc(target)})

    def singleton(self, name: str) -> Ref:
        return self._add({"op": "singleton", "name": name})

    def tree(self) -> Ref:
        return self._add({"op": "tree"})

    def load(self, path: str, type_hint: str = "", fresh: bool = False, cache: str = "") -> Ref:
        """cache: "" (reuse, or ignore when fresh), "reuse", "ignore" or "replace"."""
        return self._add({"op": "load", "path": path, "type_hint": type_hint, "fresh": fresh,
                          "cache": cache})

    def save(self, resource: Any, path: str) -> Ref:
        return self._add({"op": "save", "target": self._enc(resource), "path": path})

    def save_scene(self, root: Any, path: str, editable: str = "auto") -> Ref:
        """Fix node ownership (instanced sub-scenes stay instances), pack, save and verify."""
        return self._add({"op": "save_scene", "target": self._enc(root), "path": path,
                          "editable": editable})

    def validate_script(self, source: str) -> Ref:
        return self._add({"op": "validate_script", "source": source})

    def free(self, obj: Any) -> Ref:
        return self._add({"op": "free", "target": self._enc(obj)})

    def release(self, *objs: Any) -> Ref:
        return self._add({"op": "release", "targets": [self._enc(o) for o in objs]})

    def bake_navigation(self, region: Any) -> Ref:
        """Bake a NavigationRegion3D/2D; an authored region is baked through a script-free copy."""
        return self._add({"op": "bake_navigation", "target": self._enc(region)})

    def bounds(self, node: Any, hidden: bool = False) -> Ref:
        """{"found", "aabb"}: the box around the geometry under a Node3D, in its own space."""
        return self._add({"op": "bounds", "target": self._enc(node), "hidden": bool(hidden)})

    def bake_gi(self, gi: Any, debug: bool = False) -> Ref:
        """Bake a VoxelGI (render sessions only); an authored node is baked through a script-free copy."""
        return self._add({"op": "bake_gi", "target": self._enc(gi), "debug": bool(debug)})

    def wait_frames(self, n: int, physics: bool = False, fail_on_error: bool = False) -> Ref:
        return self._add({"op": "wait_frames", "n": int(n), "physics": physics,
                          "fail_on_error": fail_on_error})

    def flush(self) -> Ref:
        """Let deferred calls run; engine errors they log fail this operation, marked deferred."""
        return self._add({"op": "flush"})

    def await_signal(self, target: Any, signal: str, max_frames: int = 600,
                     fail_on_error: bool = False) -> Ref:
        return self._add({"op": "await_signal", "target": self._enc(target),
                          "signal": signal, "max_frames": int(max_frames),
                          "fail_on_error": fail_on_error})

    def node_info(self, node: Any) -> Ref:
        return self._add({"op": "node_info", "target": self._enc(node)})

    def orphans(self) -> Ref:
        return self._add({"op": "orphans"})

    # convenience -----------------------------------------------------------------------
    def add_child(self, parent: Any, child: Any, name: str | None = None) -> Any:
        if name is not None:
            self.set(child, "name", name)
        self.call(parent, "add_child", child)
        return child

    def commit(self, timeout: float | None = None) -> list:
        if self.state is BatchState.COMMITTED:
            return self.results  # type: ignore[return-value]
        if self.state is not BatchState.CREATED:
            raise BatchStateError(f"this batch is {self.state.value}; batches are never replayed. "
                                  "Check the project state and build a new batch.")
        self.state = BatchState.EXECUTING
        try:
            raw, warns = self.session._execute(self.ops, timeout=timeout, batch=self)
        except BatchError as e:
            self.state = BatchState.FAILED
            self.error = e
            self.session._resolve_pending(self, e.completed)
            ledger.record_batch(self)
            raise
        except (EngineLost, ProtocolError):
            self.state = BatchState.UNKNOWN
            raise
        except BaseException:
            self.state = BatchState.UNKNOWN
            raise
        self.results = raw
        self.warnings = warns
        self.state = BatchState.COMMITTED
        self._keep.clear()
        self.session._resolve_pending(self, raw)
        ledger.record_batch(self)
        return raw

    def __enter__(self) -> "Batch":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.commit()


_LIVE_SESSIONS: "weakref.WeakSet[Session]" = weakref.WeakSet()


@atexit.register
def _close_all() -> None:
    for s in list(_LIVE_SESSIONS):
        try:
            s.close()
        except Exception:
            pass


class Session:
    """One headless Godot process and its bridge. Not thread-safe by itself: requests
    are serialised by a lock, so two threads never interleave frames."""

    def __init__(self, conn: Connection, info: dict, process: subprocess.Popen | None = None,
                 project: Path | None = None, log: list[str] | None = None,
                 run_dir: Path | None = None, lock: engine.ProjectLock | None = None):
        self.conn = conn
        self.info = info
        self.process = process
        self.project = project
        self.log = log if log is not None else []
        self.run_dir = run_dir
        self._lock_file = lock
        self.closed = False
        self.dead = False
        self.diagnostics: deque[dict] = deque(maxlen=10000)
        self.import_report: engine.ImportReport | None = None
        self.user_args: tuple[str, ...] = ()
        self.exit_code: int | None = None
        self._lock = threading.RLock()
        self._releases: list[int] = []
        self._decode_hook: Callable[[dict], Any] | None = None
        _LIVE_SESSIONS.add(self)

    # info ---------------------------------------------------------------------------------
    @property
    def capabilities(self) -> list[str]:
        return list(self.info.get("capabilities", []))

    @property
    def role(self) -> str:
        """"runtime" (a SceneTree that authors and plays) or "editor" (inside the Godot editor)."""
        return str(self.info.get("role", "runtime"))

    @property
    def renders(self) -> bool:
        """True when the engine has a real renderer (a window): viewports produce pixels."""
        return "render" in self.capabilities

    @property
    def engine_version(self) -> tuple[int, int, int]:
        e = self.info.get("engine", {})
        return (int(e.get("major", 0)), int(e.get("minor", 0)), int(e.get("patch", 0)))

    @property
    def precision(self) -> str:
        return str(self.info.get("precision", "single"))

    def require(self, capability: str, what: str = "") -> None:
        if capability not in self.capabilities:
            raise RequiresCapability(capability, what)

    # objects ----------------------------------------------------------------------------------
    def _encode_object(self, v: Any, batch: Batch | None) -> Any:
        """Encode hook for non-Ref objects. Overridden by the proxy layer."""
        return NotImplemented

    def _resolve_pending(self, batch: Batch, results: list) -> None:
        """Bind placeholders created in a batch to their objects. Proxy layer hook."""

    def _decode(self, v: Any) -> Any:
        return variant.decode(v, self._decode_hook)

    def _queue_release(self, handle_id: int) -> None:
        # Called from garbage collection: never touches the network, only queues.
        self._releases.append(handle_id)

    # execution -----------------------------------------------------------------------------
    def _check_open(self) -> None:
        if self.closed:
            raise SessionClosed("this Godot session is closed; open a new one")
        if self.dead:
            raise EngineLost("the Godot session was lost earlier; open a new one")

    def _lost_info(self) -> tuple[int | None, str]:
        code = None
        if self.process is not None:
            try:
                code = self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                code = None
        return code, "\n".join(self.log[-40:])

    def _execute(self, ops: list[dict], timeout: float | None = None,
                 batch: Batch | None = None) -> tuple[list, list[dict]]:
        with self._lock:
            self._check_open()
            # Releases queued by garbage collection travel in their own field, processed
            # before the ops; they are not operations, so batch-local $r indices stay valid.
            pre: list[dict] = []
            params: dict = {"ops": ops}
            if self._releases:
                ids, self._releases[:] = list(dict.fromkeys(self._releases)), []
                params["release"] = [variant.enc_int(i) for i in ids]
            try:
                res = self.conn.call("batch", params, timeout=timeout)
            except (EngineLost, ProtocolError):
                self.dead = True
                self._kill()
                raise
            except BridgeError as e:
                data = e.data if isinstance(e.data, dict) else {}
                self._absorb(data.get("diagnostics", []))
                n = len(pre)
                idx = data.get("op_index")
                if isinstance(idx, int):
                    idx -= n
                completed = self._decode_results(data.get("results", []), batch)[n:]
                warns = self._warnings(data.get("warnings", []), n)
                cls = {-32020: StaleObjectError, -32011: EngineError}.get(e.code, BatchError)
                if batch is not None:
                    batch.warnings = warns
                raise cls(e.code, e.message, {"op_index": idx, "results": completed,
                                              "errors": data.get("errors", []), "warnings": warns,
                                              "stale": data.get("stale")}) from None
            self._absorb(res.get("diagnostics", []))
            warns = self._warnings(res.get("warnings", []), len(pre))
            for w in warns:
                warnings.warn(GodotWarning(w.get("message", str(w))), stacklevel=4)
            return self._decode_results(res["results"], batch)[len(pre):], warns

    def _decode_results(self, results: list, batch: Batch | None) -> list:
        want = batch._numpy if batch is not None else ()
        return [variant.decode(r, self._decode_hook, True) if i in want else self._decode(r)
                for i, r in enumerate(results)]

    def _warnings(self, ws: list[dict], offset: int) -> list[dict]:
        out = []
        for w in ws:
            w = dict(w)
            if isinstance(w.get("op_index"), int):
                w["op_index"] -= offset
            out.append(w)
        return out

    def _absorb(self, diags: list[dict]) -> None:
        self.diagnostics.extend(diags)

    def batch(self) -> Batch:
        return Batch(self)

    def _one(self, fn: str, *args: Any, **kw: Any) -> Any:
        b = self.batch()
        ref = getattr(b, fn)(*args, **kw)
        b.commit()
        return ref.value

    # raw generic API ---------------------------------------------------------------------
    def new(self, cls: str) -> Any:
        return self._one("new", cls)

    def call(self, target: Any, method: str, *args: Any) -> Any:
        return self._one("call", target, method, *args)

    def call_static(self, cls: str, method: str, *args: Any) -> Any:
        return self._one("call_static", cls, method, *args)

    def vcall(self, value: Any, method: str, *args: Any, expr: str = "") -> Any:
        return self._one("vcall", value, method, *args, expr=expr)

    def get(self, target: Any, prop: str) -> Any:
        return self._one("get", target, prop)

    def set(self, target: Any, prop: str, value: Any) -> None:
        self._one("set", target, prop, value)

    def load(self, path: str, type_hint: str = "", fresh: bool = False) -> Any:
        return self._one("load", path, type_hint, fresh)

    def singleton(self, name: str) -> Any:
        return self._one("singleton", name)

    def wait_frames(self, n: int = 1, physics: bool = False) -> None:
        self._one("wait_frames", n, physics)

    # editor-only operations: refused up front on the runtime bridge -------------------------
    def reimport(self, *paths: str) -> None:
        """Reimport assets through Godot's import pipeline. Needs the editor bridge, which v1
        does not include: close the session and launch again, which runs the import step."""
        self.require("import", "Session.reimport()")
        raise NotImplementedError  # pragma: no cover  (no bridge offers it yet)

    def move(self, src: str, dst: str) -> None:
        """Move a file and update references to it. Needs the editor bridge (not in v1)."""
        self.require("fs.move", "Session.move()")
        raise NotImplementedError  # pragma: no cover

    def ping(self) -> bool:
        with self._lock:
            self._check_open()
            return bool(self.conn.call("ping").get("ok"))

    # lifecycle --------------------------------------------------------------------------------
    def _kill(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass

    def close(self, timeout: float = 15.0) -> int | None:
        """Ask the bridge to shut down, wait for the process, remove the run folder and
        release the project lock. Safe to call more than once."""
        with self._lock:
            if self.closed:
                return self.exit_code
            self.closed = True
            try:
                if not self.dead and not self.conn.closed:
                    self.conn.call("shutdown", timeout=timeout)
            except (BridgeError, EngineLost, ProtocolError, OSError):
                pass
            self.conn.close()
            if self.process is not None:
                try:
                    self.exit_code = self.process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.exit_code = self.process.wait()
            if self.run_dir is not None:
                shutil.rmtree(self.run_dir, ignore_errors=True)
            if self._lock_file is not None:
                self._lock_file.release()
            _LIVE_SESSIONS.discard(self)
            return self.exit_code

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _bridge_source() -> str:
    return resources.files("gdweaver").joinpath("bridge/gdweaver_bridge.gd").read_text("utf-8")


def launch(project: str | os.PathLike, godot: str | None = None, timeout: float = 60.0,
           extra_args: tuple[str, ...] = (), import_assets: str = "auto",
           strict_import: bool = False, import_timeout: float = 300.0,
           startup_timeout: float = 30.0, session_class: type[Session] = Session,
           user_args: tuple[str, ...] = (), render: bool = False, editor: bool = False,
           window_size: tuple[int, int] = (640, 360)) -> Session:
    """Start a Godot process on `project` with the bridge and connect.

    By default Godot runs headless (no window, a dummy renderer). render=True runs the real
    renderer in a small window of window_size (needs a display and a GPU): viewports then
    produce pixels. editor=True runs the Godot editor itself with the bridge inside it,
    headless unless render=True.

    user_args reach game code as OS.get_cmdline_user_args() (they follow "--").

    import_assets: "auto" runs Godot's import step when the import cache is missing or
    stale, "always" forces it, "never" skips it."""
    proc, port, token, log, project, run_dir, lock, report = start_bridge(
        project, godot, startup_timeout, extra_args, import_assets, strict_import, import_timeout,
        user_args, render=render, editor=editor, window_size=window_size)
    conn = None
    try:
        conn = Connection("127.0.0.1", port, timeout=timeout,
                          on_lost=lambda: (_wait_exit(proc), "\n".join(log[-40:])))
        info = conn.call("hello", {"token": token, "protocol": PROTOCOL}, timeout=startup_timeout)
        if int(info.get("protocol", 0)) != PROTOCOL:
            raise ProtocolError(f"bridge speaks protocol {info.get('protocol')}, client {PROTOCOL}")
    except BaseException:
        if conn is not None:
            conn.close()
        _abort(proc, run_dir, lock)
        raise
    s = session_class(conn, info, proc, project, log, run_dir, lock)
    s.import_report = report
    s.user_args = tuple(user_args)
    return s


def _wait_exit(proc: subprocess.Popen, timeout: float = 10.0) -> int | None:
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    time.sleep(0.2)  # let the log pump read the last lines
    return code


def _abort(proc: subprocess.Popen | None, run_dir: Path | None, lock: engine.ProjectLock | None) -> None:
    if proc is not None and proc.poll() is None:
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    if run_dir is not None:
        shutil.rmtree(run_dir, ignore_errors=True)
    if lock is not None:
        lock.release()


def start_bridge(project: str | os.PathLike, godot: str | None = None, timeout: float = 30.0,
                 extra_args: tuple[str, ...] = (), import_assets: str = "auto",
                 strict_import: bool = False, import_timeout: float = 300.0,
                 user_args: tuple[str, ...] = (), *, render: bool = False, editor: bool = False,
                 window_size: tuple[int, int] = (640, 360)):
    """Start the bridge process without connecting (see launch for render and editor).

    Returns (process, port, token, log, project, run_dir, lock, import_report)."""
    project = Path(project).resolve()
    if not (project / "project.godot").exists():
        raise FileNotFoundError(f"no project.godot in {project}")
    binary = engine.find_godot(godot)
    v, _ = engine.check_engine(binary)       # before any project file is touched
    from . import bindings
    try:
        bindings.select(bindings.tag_for(v))  # the proxies follow this engine's API
    except RuntimeError as e:
        raise UnsupportedEngine(str(e)) from None
    lock = engine.ProjectLock(project)
    lock.acquire()
    run_dir: Path | None = None
    proc: subprocess.Popen | None = None
    try:
        engine.reap_run_dirs()
        report = None
        if import_assets != "never":
            report = engine.run_import(binary, project, import_timeout, strict_import,
                                       force=import_assets == "always")
        run_dir = engine.new_run_dir()
        bridge = run_dir / "bridge.gd"
        bridge.write_text(_bridge_source(), "utf-8")
        port_file = run_dir / "port"
        token = secrets.token_urlsafe(32)
        env = dict(os.environ, GDWEAVER_TOKEN=token, GDWEAVER_PORT_FILE=str(port_file),
                   GDWEAVER_STARTUP_TIMEOUT=str(int(max(timeout, 5))),
                   GDWEAVER_ROLE="editor" if editor else "runtime")
        cmd = [binary]
        if render:
            w, h = (int(x) for x in window_size)
            cmd += ["--windowed", "--resolution", f"{w}x{h}"]
        else:
            cmd += ["--headless"]
        if editor:
            cmd += ["--editor"]
        cmd += ["--path", str(project), *extra_args, "--script", str(bridge)]
        if user_args:
            cmd += ["--", *(str(a) for a in user_args)]
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, errors="replace")
        log: list[str] = []
        threading.Thread(target=_pump, args=(proc, log), daemon=True).start()
        deadline = time.monotonic() + timeout
        port = None
        while time.monotonic() < deadline:
            if port_file.exists():
                txt = port_file.read_text().strip()
                if txt.isdigit():
                    port = int(txt)
                    break
            if proc.poll() is not None:
                break
            time.sleep(0.02)
        if port is None:
            code = proc.poll()
            reason = (f"Godot exited with code {code} before the bridge started" if code is not None
                      else f"the bridge did not start within {timeout} s")
            time.sleep(0.2)  # let the log pump catch the last lines
            raise EngineStartError(reason + "; Godot output:\n" + "\n".join(log[-40:]))
    except BaseException:
        _abort(proc, run_dir, lock)
        raise
    return proc, port, token, log, project, run_dir, lock, report


def _pump(proc: subprocess.Popen, log: list[str]) -> None:
    assert proc.stdout is not None
    for line in proc.stdout:
        log.append(line.rstrip("\n"))
        if len(log) > 20000:
            del log[:10000]


__all__ = ["launch", "start_bridge", "Session", "Batch", "BatchState", "Ref", "BatchError",
           "BridgeError", "Handle", "NodePath", "GodotWarning", "WrongSession"]
