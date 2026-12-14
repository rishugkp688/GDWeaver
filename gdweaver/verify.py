"""Verify generated bindings against a running engine and write the coverage report.

    python -m gdweaver.verify [--godot BIN] [--project DIR]

For every runtime class in the generated metadata:
  1. names: the class exists in ClassDB with the same parent; every generated method and
     property name exists in ClassDB for that class (BG-03, name level);
  2. instantiation: instantiable classes are created through the bridge, every readable
     generated property is read back with Object.get, and the object is freed or released
     (BG-02). Engine crashes are caught: the class goes on the skip list with the reason
     and a fresh engine continues with the next class.
  3. write round trip: each read-write generated property is written with a value that
     differs from the one read, read back and restored (gdweaver.roundtrip chooses the
     value and classifies the result as match / adjusted / unchanged / error / crash).

Results go to gdweaver/bindings/<tag>.verified.json; BINDING_COVERAGE.md is rendered from
the report and the verification results.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import tempfile
import time
import warnings
from pathlib import Path
from typing import Any

from . import bindings, ledger, roundtrip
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


def _writable(meta: dict, n: str) -> list[tuple[str, str]]:
    """(property, type) for every generated property of n and its bases that is read-write."""
    out, seen = [], set()
    while n:
        for p in meta["classes"][n]["pr"]:
            if "r" in p[2] and "w" in p[2] and p[0] not in seen:
                seen.add(p[0])
                out.append((p[0], p[1]))
        n = meta["classes"][n]["p"]
    return out


def _plan_writes(meta: dict, n: str, cur: dict, hints: dict, out: dict) -> list[tuple[str, str, Any]]:
    """Choose a test value per writable property: ("val", value) or ("new", class)."""
    w = out["writes"]
    bad = set(out["prop_errors"]) | set(out["tree_only"]) | set(out["crashes"])
    plan: list[tuple[str, str, Any]] = []
    for p, t in _writable(meta, n):
        if p in bad or p not in cur:
            w[p] = ["skipped", "its read failed, so there is nothing to compare against", False]
            continue
        if p in roundtrip.SKIP_PROPS:
            w[p] = ["skipped", roundtrip.SKIP_PROPS[p], False]
            continue
        h = hints.get(p, {})
        try:
            if t in ("int", "float") or t.startswith(("enum::", "bitfield::")):
                plan.append((p, "val", roundtrip.number("float" if t == "float" else "int", cur[p],
                                                         int(h.get("hint", 0)), str(h.get("hint_string", "")))))
            elif t[:1].isupper() and t.split(",")[0].lstrip("-") in meta["classes"]:
                plan.append((p, "new", roundtrip.resource_class(t, meta["classes"])))
            else:
                plan.append((p, "val", roundtrip.builtin(t, cur[p])))
        except roundtrip.NoValue as e:
            w[p] = ["skipped", str(e), False]
    return plan


def _write_roundtrip(r: "_Runner", meta: dict, n: str, obj: Any, cur: dict, out: dict, log) -> Any:
    """Write a different value to each writable property, read it back, restore the old one.
    Results go to out["writes"][prop] = [outcome, detail, warned] (see gdweaver.roundtrip).
    Returns the object, which is a new instance if the engine had to be restarted."""
    out["writes"] = {}
    try:
        hints = {d["name"]: d for d in r.s._one("props", obj)}
    except BatchError as e:
        out["writes_error"] = e.message[:200]
        return obj
    except (EngineLost, ProtocolError) as e:
        out["writes_error"] = "engine crashed in get_property_list(): " + str(e).splitlines()[0][:120]
        log(f"  {n}: engine crashed in get_property_list(); writes skipped")
        r.restart()
        return r.s.new(n)
    todo = _plan_writes(meta, n, cur, hints, out)
    w = out["writes"]
    one_by_one = False
    while todo:
        chunk = todo[:1] if one_by_one else todo
        b = r.s.batch()
        steps = []   # (prop, first op index, made in the batch, value ref or value, get ref)
        for p, kind, spec in chunk:
            first = len(b.ops)
            val = b.new(spec) if kind == "new" else spec
            b.set(obj, p, val, check=False)
            g = b.get(obj, p)
            b.set(obj, p, cur[p], check=False)
            steps.append((p, first, kind == "new", val, g))
        failed_at = len(b.ops)
        err: BatchError | None = None
        try:
            b.commit(timeout=60)
        except BatchError as e:
            err, failed_at = e, (e.op_index if e.op_index is not None else 0)
        except (EngineLost, ProtocolError) as e:
            out.setdefault("log_tail", getattr(e, "log_tail", "")[-2000:])
            if one_by_one:
                w[chunk[0][0]] = ["crash", str(e).splitlines()[0][:150], False]
                log(f"  {n}.{chunk[0][0]}: engine crashed on write; skipped")
                todo = todo[1:]
            else:
                one_by_one = True
            r.restart()
            obj = r.s.new(n)
            continue
        warned = {wn.get("op_index") for wn in b.warnings}
        made_vals = [val for _, first, made, val, _ in steps if made and first < failed_at]
        if made_vals:   # the verifier holds raw handles: drop the test resources it created
            try:
                r.s._one("release", *(m.value for m in made_vals))
            except BatchError as e:
                out["writes_release_error"] = e.message[:200]
        done = 0
        for i, (p, first, made, val, g) in enumerate(steps):
            last = first + (3 if made else 2)   # the restore op
            msg = ""
            if err is not None and first <= failed_at <= last:
                msg = (err.engine_errors[0]["message"] if err.engine_errors else err.message)[:200]
            if g.index < failed_at:
                req = val.value if made else val
                outcome = roundtrip.classify(req, cur[p], g.value)
                detail = "" if outcome == "match" else \
                    f"wrote {roundtrip.show(req)}, read {roundtrip.show(g.value)}"
                if msg:   # the write and read worked; putting the old value back did not
                    detail = (detail + "; " if detail else "") + f"restoring {roundtrip.show(cur[p], 40)} failed: {msg}"
                w[p] = [outcome, detail, any(k in warned for k in range(first, last + 1))]
                done = i + 1
                if msg:
                    break
                continue
            stage = ["new", "set", "get"][failed_at - first + (0 if made else 1)]
            w[p] = ["error", f"{stage}: {msg}", False]
            done = i + 1
            break
        todo = todo[done:] if not one_by_one else todo[1:]
    return obj


def _tree_only(msg: str) -> bool:
    return "is_inside_tree()" in msg or "inside tree" in msg.lower()


def _instantiate(godot: str | None, project: Path, meta: dict, classes: list[str], log, depth: int = 0,
                writes: bool = True) -> dict:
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
            out: dict[str, Any] = {"ok": False, "props_read": 0, "prop_errors": {}, "tree_only": [], "crashes": []}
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
                if depth == 0:
                    # Creating it crashed after other classes: run the whole check for this
                    # class alone in a fresh engine (one engine per project, so close ours).
                    r.s.close()
                    retry = _instantiate(godot, project, meta, [n], log, depth + 1, writes=writes).get(n, {})
                    if retry.get("ok"):
                        res[n] = dict(retry, isolated_retry_ok=True, first_crash=out)
                r.restart()
                continue
            todo = list(props)
            one_by_one = False
            cur: dict[str, Any] = {}
            while todo:
                chunk = todo[:1] if one_by_one else todo
                b = r.s.batch()
                refs = [b.get(obj, p) for p in chunk]
                try:
                    b.commit(timeout=30)
                    out["props_read"] += len(refs)
                    cur.update((p, ref.value) for p, ref in zip(chunk, refs))
                    todo = todo[len(chunk):]
                except BatchError as e:
                    k = e.op_index or 0
                    out["props_read"] += k
                    cur.update((p, ref.value) for p, ref in zip(chunk[:k], refs[:k]))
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
            if writes:
                obj = _write_roundtrip(r, meta, n, obj, cur, out, log)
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
                # One engine per project at a time (ProjectLock): close ours for the retry.
                r.s.close()
                retry = _instantiate(godot, project, meta, [n], log, depth + 1, writes=False)
                r.restart()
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
    ap.add_argument("--report-only", action="store_true",
                    help="rewrite BINDING_COVERAGE.md and the coverage ledger from the saved "
                         "verification and usage ledger, without running the engine")
    ap.add_argument("--ledger", metavar="DIR",
                    help="merge the usage ledgers of a GDWEAVER_LEDGER test run into "
                         "bindings/<tag>.ledger.json before writing the report")
    a = ap.parse_args(argv)
    if a.ledger:
        merged = ledger.merge_dir(a.ledger)
        if not merged["sources"]:
            print(f"no ledger-*.json files in {a.ledger}", file=sys.stderr)
            return 1
        (bindings.HERE / f"{a.tag}.ledger.json").write_text(json.dumps(merged, indent=1, sort_keys=True) + "\n")
        print(f"merged {merged['sources']} process ledger(s), {len(merged['members'])} members")
    if a.report_only:
        write_coverage(a.tag)
        return 0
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
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")   # engine warnings are recorded per property
            results = _instantiate(a.godot, proj, meta, inst, print)
    out = {"engine": engine, "names": names, "instantiate": results,
           "not_instantiated": skip}
    (bindings.HERE / f"{a.tag}.verified.json").write_text(json.dumps(out, indent=1, sort_keys=True))
    write_coverage(a.tag)
    ok = sum(1 for r in results.values() if r["ok"])
    print(f"{ok}/{len(results)} instantiable classes verified")
    return 0


def _verified_reads(meta: dict, inst: dict) -> set[tuple[str, str]]:
    """(defining class, property) pairs read without error by the instantiation run."""
    out: set[tuple[str, str]] = set()
    classes = meta["classes"]
    for n, r in inst.items():
        if r.get("stage") == "new" or n not in classes:
            continue
        bad = set(r.get("prop_errors", {})) | set(r.get("tree_only", [])) | set(r.get("crashes", []))
        c = n
        while c:
            for p in classes[c]["pr"]:
                if "r" in p[2] and p[0] not in bad:
                    out.add((c, p[0]))
            c = classes[c]["p"]
    return out


WRITE_OUTCOMES = ("match", "adjusted", "unchanged", "error", "crash")


def _write_results(classes: dict, inst: dict) -> dict[tuple[str, str], dict]:
    """Per (declaring class, property): outcome counts over every instantiated class that
    has the property, one example detail per outcome, and skip reasons."""
    decl: dict[str, dict[str, str]] = {}

    def owner(n: str, prop: str) -> str:
        cache = decl.setdefault(n, {})
        if prop not in cache:
            c = n
            while c and not any(p[0] == prop for p in classes[c]["pr"]):
                c = classes[c]["p"]
            cache[prop] = c or n
        return cache[prop]

    out: dict[tuple[str, str], dict] = {}
    for n, r in inst.items():
        if n not in classes:
            continue
        for prop, (outcome, detail, warned) in r.get("writes", {}).items():
            rec = out.setdefault((owner(n, prop), prop), {"counts": {}, "examples": {}, "skipped": {}})
            if outcome == "skipped":
                rec["skipped"][detail] = rec["skipped"].get(detail, 0) + 1
                continue
            rec["counts"][outcome] = rec["counts"].get(outcome, 0) + 1
            if warned:
                rec["counts"]["warned"] = rec["counts"].get("warned", 0) + 1
            if detail and outcome not in rec["examples"]:
                rec["examples"][outcome] = f"{n}: {detail}"
            if detail and "restoring" in detail:
                rec["restore_failed"] = detail.split("restoring", 1)[1][:160]
    return out


def _write_section(classes: dict, runtime: list[str], inst: dict,
                   wr: dict[tuple[str, str], dict]) -> list[str]:
    L = ["## Property write round trip", ""]
    if not any("writes" in r for r in inst.values()):
        return L + ["Not run: the saved verification predates it. Run `python -m gdweaver.verify`.", ""]
    writable = {(n, p[0]) for n in runtime for p in classes[n]["pr"] if "r" in p[2] and "w" in p[2]}
    tested = {k: r for k, r in wr.items() if k in writable and r["counts"]}
    only = lambda r, oks: all(o in oks for o in r["counts"] if o != "warned")  # noqa: E731
    match_all = [k for k, r in tested.items() if only(r, {"match"})]
    accepted = [k for k, r in tested.items() if only(r, {"match", "adjusted", "unchanged"}) and k not in match_all]
    failed = sorted(k for k, r in tested.items() if r["counts"].get("error") or r["counts"].get("crash"))
    skipped = {k: r for k, r in wr.items() if k in writable and not r["counts"] and r["skipped"]}
    unreached = writable - set(tested) - set(skipped)
    per: dict[str, int] = {}
    for r in inst.values():
        for o in r.get("writes", {}).values():
            per[o[0]] = per.get(o[0], 0) + 1
    attempts = sum(per.get(o, 0) for o in WRITE_OUTCOMES)
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "-"  # noqa: E731
    L += ["On every instantiated class, the verifier writes each read-write generated property with a "
          "value that differs from the one it read: `not` for bools, a step that the property's range "
          "hint allows for numbers, another enum value or flag, a fixed non-default vector, string or "
          "packed array, and a new instance of a concrete class for resource-typed properties. It reads "
          "the property back and writes the old value again. **match** means the value read back equals "
          "the value written (floats within float32 rounding); **adjusted** means Godot accepted the "
          "write and read back a third value (clamped, snapped, normalised); **unchanged** means it read "
          "back the old value with no error. This checks that the setter and getter agree on a fresh, "
          "unconfigured object. It does not check what the property does.", "",
          "Counted per property on the class that declares it, over all instantiated classes that have it:", "",
          "| What | Count | Share of writable |", "| --- | ---: | ---: |",
          f"| Read-write generated properties (runtime classes) | {len(writable)} | |",
          f"| Round-tripped: **match** on every class tested | {len(match_all)} | {pct(len(match_all), len(writable))} |",
          f"| Accepted without error, but **adjusted** or **unchanged** on at least one class | {len(accepted)} | {pct(len(accepted), len(writable))} |",
          f"| Godot logged an error (or crashed) on at least one class | {len(failed)} | {pct(len(failed), len(writable))} |",
          f"| Not written: no test value for the type | {len(skipped)} | {pct(len(skipped), len(writable))} |",
          f"| Not written: on no class the verifier creates | {len(unreached)} | {pct(len(unreached), len(writable))} |",
          "",
          f"Individual writes (property on an instantiated class): {attempts}, of which "
          + ", ".join(f"{per.get(o, 0)} {o}" for o in WRITE_OUTCOMES)
          + f"; {per.get('skipped', 0)} skipped.", ""]
    reasons: dict[str, int] = {}
    for r in skipped.values():
        why = max(r["skipped"], key=r["skipped"].get)
        reasons[why] = reasons.get(why, 0) + 1
    L += ["### Why properties were not written", "", "| Reason | Properties |", "| --- | ---: |"]
    L += [f"| {w.replace('|', '/')} | {c} |" for w, c in sorted(reasons.items(), key=lambda x: (-x[1], x[0]))[:25]]
    if len(reasons) > 25:
        L.append(f"| ({len(reasons) - 25} other reasons) | {sum(sorted(reasons.values(), reverse=True)[25:])} |")
    L += ["", "### Writes that Godot refused with an error", "",
          "Engine behaviour on a fresh object, not binding errors: most need other state first "
          "(`Sprite2D.frame` needs more than one frame, for example).", "",
          "| Property | Classes | Example |", "| --- | ---: | --- |"]
    for k in failed:
        r = tested[k]
        ex = r["examples"].get("error") or r["examples"].get("crash", "")
        n = r["counts"].get("error", 0) + r["counts"].get("crash", 0)
        L.append(f"| `{k[0]}.{k[1]}` | {n} | {ex.replace('|', '/')[:160]} |")
    adj = sorted(accepted)
    L += ["", f"### Accepted but read back differently ({len(adj)})", "",
          "| Property | Outcome | Example |", "| --- | --- | --- |"]
    for k in adj:
        r = tested[k]
        o = "adjusted" if r["counts"].get("adjusted") else "unchanged"
        L.append(f"| `{k[0]}.{k[1]}` | {o} | {r['examples'].get(o, '').replace('|', '/')[:160]} |")
    restore = sorted(k for k, r in tested.items() if r.get("restore_failed"))
    if restore:
        L += ["", "### Old value could not be written back", "",
              "The test value round-tripped, but writing the value read from a fresh object failed: "
              + ", ".join(f"`{a}.{b}`" for a, b in restore) + "."]
    return L + [""]


def _usage_section(tag: str, classes: dict, runtime: list[str], names: dict, inst: dict,
                   name_ok: list[str]) -> list[str]:
    """Write <tag>.coverage.json (one record per generated member) and return the report
    section built from the usage ledger, if one was merged."""
    path = bindings.HERE / f"{tag}.ledger.json"
    used = json.loads(path.read_text()) if path.exists() else None
    members = used["members"] if used else {}
    reads = _verified_reads({"classes": classes}, inst)
    wr = _write_results(classes, inst)
    ok_names = set(name_ok)
    records = []
    for n in runtime:
        c = classes[n]
        for m in c["m"]:
            u = members.get(f"{n}.{m[0]}", {})
            records.append({"class": n, "member": m[0], "kind": "method", "generated": True,
                            "name_verified": n in ok_names,
                            "invoked": u.get("call", u.get("call_static", {}))})
        for p in c["pr"]:
            u = members.get(f"{n}.{p[0]}", {})
            records.append({"class": n, "member": p[0], "kind": "property", "generated": True,
                            "name_verified": n in ok_names, "access": p[2],
                            "read_verified": (n, p[0]) in reads,
                            "write_roundtrip": wr.get((n, p[0]), {}).get("counts", {}),
                            "read": u.get("get", {}), "written": u.get("set", {})})
    out = bindings.HERE / f"{tag}.coverage.json.gz"
    data = json.dumps({"format": 1, "ledger_sources": used["sources"] if used else 0,
                       "members": records}, separators=(",", ":"), sort_keys=True) + "\n"
    out.write_bytes(gzip.compress(data.encode(), mtime=0))

    L = ["## Exercised through the bridge (usage ledger)", ""]
    if used is None:
        return L + ["No usage ledger has been merged, so method calls are not counted. Run the test "
                    "suite with `GDWEAVER_LEDGER=<dir>`, then `python -m gdweaver.ledger <dir>` and "
                    "`python -m gdweaver.verify --report-only`.", ""]

    def ok(d: dict) -> bool:
        return d.get("ok", 0) + d.get("warned", 0) > 0

    meths = [r for r in records if r["kind"] == "method"]
    props = [r for r in records if r["kind"] == "property"]
    m_ok = [r for r in meths if ok(r["invoked"])]
    m_fail_only = [r for r in meths if r["invoked"] and not ok(r["invoked"])]
    writable = [r for r in props if "w" in r["access"]]
    w_ok = [r for r in writable if ok(r["written"])]
    p_read = [r for r in props if ok(r["read"])]
    instantiable = [n for n in runtime if classes[n]["i"]]
    created = {n for n in instantiable if ok(members.get(f"{n}.{n}", {}).get("new", {}))}
    touched = {r["class"] for r in m_ok + w_ok + p_read} | created
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "-"  # noqa: E731
    L += ["Recorded by `gdweaver.ledger` while the test suite ran "
          f"({used['sources']} Python process(es)). **Invoked** means Godot accepted the call or "
          "property access from Python without an error; it does *not* mean the result was checked. "
          "Behaviour is what the tests assert, test by test. Members are counted on the class that "
          "declares them (`add_child` on a MeshInstance3D counts for Node). Calls made by GDScript "
          "inside a running game do not pass through the bridge and are not seen, so the benchmark "
          "games add far less here than they exercise.", "",
          "| What | Count | Share |", "| --- | ---: | ---: |",
          f"| Generated methods invoked from Python | {len(m_ok)} / {len(meths)} | {pct(len(m_ok), len(meths))} |",
          f"| Methods called only in ways that failed (usually tests of error handling) | {len(m_fail_only)} | |",
          f"| Writable properties set from Python | {len(w_ok)} / {len(writable)} | {pct(len(w_ok), len(writable))} |",
          f"| Properties read from Python | {len(p_read)} / {len(props)} | {pct(len(p_read), len(props))} |",
          f"| Instantiable classes created from Python | {len(created)} / {len(instantiable)} | {pct(len(created), len(instantiable))} |",
          f"| Classes with at least one member exercised | {len(touched)} / {len(runtime)} | {pct(len(touched), len(runtime))} |",
          f"| Names outside the generated metadata (script members, `script`; not counted above) | {len(used.get('unresolved', {}))} | |",
          "", "Per-member records (name check, property-read check, invocation, reads and writes with "
          f"ok/warned/failed counts) are in `gdweaver/bindings/{tag}.coverage.json.gz`.", ""]
    per: dict[str, list[int]] = {}
    for r in meths:
        per.setdefault(r["class"], [0, 0])[1] += 1
        if ok(r["invoked"]):
            per[r["class"]][0] += 1
    top = sorted(((n, a, b) for n, (a, b) in per.items() if a), key=lambda x: (-x[1], x[0]))
    L += ["### Classes by methods invoked", "", "| Class | Methods invoked |", "| --- | ---: |"]
    L += [f"| {n} | {a} / {b} |" for n, a, b in top[:60]]
    if len(top) > 60:
        L += ["", f"... and {len(top) - 60} more classes with at least one method invoked."]
    return L + [""]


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
         "Generated by `python -m gdweaver.verify` from the generated metadata, the generator report "
         "and a run against the real engine. Regenerate after changing the generator.", "",
         "Status words: **generated** = a Python wrapper exists; **verified** = checked against the "
         "running engine as described; nothing here claims that every method *behaves* correctly when "
         "called with arbitrary arguments.", "",
         "## Summary", "",
         "| What | Count |", "| --- | ---: |",
         f"| Classes in extension_api.json | {len(classes)} |",
         f"| Runtime classes generated | {len(runtime)} |",
         f"| Editor classes (runtime sessions cannot use them) | {len(rep['editor_classes'])} |",
         f"| Editor classes with Python bindings and stubs, for gd.open_editor() sessions (`EDITOR_BINDINGS`; not checked by this run) | {len(set(bindings.EDITOR_BINDINGS) & set(rep['editor_classes']))} / {len(rep['editor_classes'])} |",
         f"| Runtime classes whose name, parent, every method name and property name match ClassDB | {len(name_ok)} |",
         f"| Instantiable runtime classes instantiated through the bridge, every generated property read (tree-only ones excepted), then freed | {len(inst_ok)} / {len(inst)} |",
         f"| Generated property reads verified by that run | {props_read} |",
         f"| Callable methods generated (runtime classes) | {n_methods} |",
         f"| Properties generated (runtime classes) | {n_props} |",
         f"| Virtual methods (engine calls them; not callable from Python) | {rep['virtual_methods']} |",
         f"| Methods skipped as unsupported | {len(rep['skipped_methods'])} |",
         ""]
    L += _usage_section(tag, classes, runtime, names, inst, name_ok)
    L += _write_section(classes, runtime, inst, _write_results(classes, inst))
    fixed = rep.get("property_type_fixed", [])
    L += ["## Property types corrected from the accessors", "",
          "These properties are declared in Godot's extension_api.json with a type that is a different "
          "kind of value from what their setter takes and getter returns. The bindings use the "
          "accessor's type, so the SDK accepts the values the engine does. The write round trip checks "
          "them with the corrected type.", ""]
    L += [f"- `{f.split(':')[0]}`: declared `{f.split(': ')[1].split(' -> ')[0]}`, accessors use "
          f"`{f.split(' -> ')[1]}`" for f in fixed] or ["None."]
    L += [""]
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
          "- Bindings are generated for Godot 4.5, 4.6, 4.7 and 4.8; other versions are refused at launch.", ""]
    (ROOT / "BINDING_COVERAGE.md").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    sys.exit(main())
