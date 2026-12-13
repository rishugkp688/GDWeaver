"""Usage ledger: which generated methods and properties the SDK actually exercised.

Off by default. Set ``GODOT_SDK_LEDGER=<dir>`` (or call ``enable(dir)``) and every committed
batch records, for each ``new``/``call``/``call_static``/``get``/``set`` operation, the Godot
class that *defines* the member (found by walking the generated metadata from the object's
runtime class) and the outcome:

- ``ok``: the operation ran and Godot logged no warning for it;
- ``warned``: it ran, but Godot reported a warning for it;
- ``failed``: it was the operation that stopped its batch (an engine error or a refusal).

Operations after a failed operation never ran and are not recorded; neither is a batch whose
outcome is unknown (the engine was lost). Members that are not in the generated metadata
(script methods and variables, ``Object.get`` paths with sub-names) are counted only in
``unresolved``.

What the ledger proves is *invocation*: Godot accepted the call or property access from
Python. It does not prove the result was correct; behaviour is what the tests assert.
Calls made by GDScript inside a running game never pass through the bridge and are not seen.

Each Python process writes ``<dir>/ledger-<pid>.json`` at exit (or on ``dump()``), so pytest
runs and the subprocesses they start (the ``gdweaver`` CLI) each leave their own file.
``merge_dir(dir)`` adds them up; ``python -m godot_sdk.verify --report-only --ledger <dir>``
merges them into ``bindings/<tag>.ledger.json`` and rewrites the report.
"""
from __future__ import annotations

import atexit
import contextlib
import json
import os
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Iterator

KINDS = ("new", "call", "call_static", "get", "set")
OUTCOMES = ("ok", "warned", "failed")

_lock = threading.Lock()
_dir: Path | None = None
_counts: Counter[tuple[str, str, str, str]] = Counter()   # (kind, class, member, outcome)
_unresolved: Counter[tuple[str, str]] = Counter()         # (kind, "Class.member")
_errors: dict[tuple[str, str, str], str] = {}             # (kind, class, member) -> first error
_meta: dict | None = None
_registered = False


def enable(directory: str | os.PathLike) -> None:
    """Start recording; the ledger is written to `directory` at interpreter exit."""
    global _dir, _registered
    _dir = Path(directory)
    if not _registered:
        atexit.register(dump)
        _registered = True


def disable() -> None:
    global _dir
    _dir = None


def enabled() -> bool:
    return _dir is not None


@contextlib.contextmanager
def paused() -> Iterator[None]:
    """Record nothing inside the block: for sweeps such as the verifier's, which would
    otherwise count as calls the tests make."""
    global _dir
    saved, _dir = _dir, None
    try:
        yield
    finally:
        _dir = saved


def reset() -> None:
    with _lock:
        _counts.clear()
        _unresolved.clear()
        _errors.clear()


def _classes() -> dict:
    global _meta
    if _meta is None:
        from . import bindings
        _meta = bindings.metadata()["classes"]
    return _meta


def defining_class(cls: str, member: str, kind: str) -> str | None:
    """The class in `cls`'s ancestry whose generated metadata declares `member`."""
    classes = _classes()
    key = "pr" if kind in ("get", "set") else "m"
    seen = 0
    while cls and cls in classes and seen < 64:
        c = classes[cls]
        if any(x[0] == member for x in c[key]):
            return cls
        cls = c["p"]
        seen += 1
    return None


def _class_of(target: Any, batch: Any) -> str:
    """Runtime Godot class of an operation target as the Python side knows it."""
    from .runtime import BatchState, Ref
    from .variant import Handle
    if isinstance(target, Ref):
        b = target._batch
        if b.state is BatchState.COMMITTED and b.results is not None:
            target = b.results[target.index]
        elif b.state is BatchState.FAILED and b.error is not None and \
                target.index < len(b.error.completed):
            target = b.error.completed[target.index]
        else:
            return ""
    if isinstance(target, Handle):
        return target.cls
    cls = getattr(type(target), "_godot_class", None)
    return cls if isinstance(cls, str) else ""


def record_batch(batch: Any) -> None:
    """Called by Batch.commit once the outcome is known (committed or failed)."""
    if _dir is None or not batch._ledger:
        return
    from .runtime import BatchState
    if batch.state is BatchState.COMMITTED:
        stop, err = len(batch.ops), ""
    elif batch.state is BatchState.FAILED and batch.error is not None \
            and isinstance(batch.error.op_index, int):
        stop, err = batch.error.op_index, batch.error.message
    else:
        return
    warned = {w.get("op_index") for w in batch.warnings if isinstance(w.get("op_index"), int)}
    rows: list[tuple[tuple[str, str, str, str] | None, tuple[str, str] | None, str]] = []
    for idx, (kind, target, member) in batch._ledger.items():
        if idx > stop:
            continue
        outcome = "failed" if idx == stop else ("warned" if idx in warned else "ok")
        if kind == "new":
            cls, owner = member, member if member in _classes() else None
        elif kind == "call_static":
            cls = target
            owner = defining_class(cls, member, kind)
        else:
            cls = _class_of(target, batch)
            owner = defining_class(cls, member, kind) if cls else None
        if owner is None:
            rows.append((None, (kind, f"{cls or '?'}.{member}"), ""))
        else:
            rows.append(((kind, owner, member, outcome), None, err if outcome == "failed" else ""))
    with _lock:
        for key, unres, e in rows:
            if key is not None:
                _counts[key] += 1
                if e:
                    _errors.setdefault(key[:3], e[:300])
            elif unres is not None:
                _unresolved[unres] += 1


def note(batch: Any, index: int, kind: str, target: Any, member: str) -> None:
    """Remember the Python-side target of operation `index` (Batch calls this when enabled)."""
    if kind in ("get", "set"):
        member = member.split(":", 1)[0]      # bound views read "position:y"
    batch._ledger[index] = (kind, target, member)


def snapshot() -> dict:
    """The ledger recorded in this process, in the file format."""
    members: dict[str, dict[str, dict[str, int]]] = {}
    with _lock:
        for (kind, cls, member, outcome), n in _counts.items():
            d = members.setdefault(f"{cls}.{member}", {}).setdefault(kind, {})
            d[outcome] = d.get(outcome, 0) + n
        errors = {f"{k}:{c}.{m}": e for (k, c, m), e in _errors.items()}
        unresolved = {f"{k}:{n}": c for (k, n), c in _unresolved.items()}
    return {"format": 1, "members": members, "errors": errors, "unresolved": unresolved}


def dump() -> Path | None:
    """Write this process's ledger to <dir>/ledger-<pid>.json (merging with an earlier dump)."""
    if _dir is None:
        return None
    snap = snapshot()
    if not snap["members"] and not snap["unresolved"]:
        return None
    _dir.mkdir(parents=True, exist_ok=True)
    path = _dir / f"ledger-{os.getpid()}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, sort_keys=True))
    tmp.replace(path)
    return path


def _add(into: dict, snap: dict) -> None:
    for name, kinds in snap.get("members", {}).items():
        dst = into["members"].setdefault(name, {})
        for kind, outcomes in kinds.items():
            d = dst.setdefault(kind, {})
            for o, n in outcomes.items():
                d[o] = d.get(o, 0) + int(n)
    for k, e in snap.get("errors", {}).items():
        into["errors"].setdefault(k, e)
    for k, n in snap.get("unresolved", {}).items():
        into["unresolved"][k] = into["unresolved"].get(k, 0) + int(n)


def merge(files: Iterable[str | os.PathLike]) -> dict:
    out: dict = {"format": 1, "members": {}, "errors": {}, "unresolved": {}, "sources": 0}
    for f in files:
        _add(out, json.loads(Path(f).read_text()))
        out["sources"] += 1
    return out


def merge_dir(directory: str | os.PathLike) -> dict:
    return merge(sorted(Path(directory).glob("ledger-*.json")))


if os.environ.get("GODOT_SDK_LEDGER"):
    enable(os.environ["GODOT_SDK_LEDGER"])

