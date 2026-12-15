"""Project files: what refers to what, and moving files with their references updated.

    files = gd.project_files("my_game")
    files.dependencies("res://player.tscn")          # what it uses
    files.references_to("res://player.tscn")        # what uses it
    files.missing()                                  # references to files that do not exist
    files.move("res://player.tscn", "res://characters/player.tscn")

Works on the files, without an engine session (inside a session use `project.files`, which
closes and reopens the engine around a move). References are found the way Godot stores them:

- text scenes and resources (.tscn/.tres): `[ext_resource ... uid=... path=...]` and any other
  quoted "res://..." string;
- scripts and shaders (.gd, .gdshader, .gdshaderinc): quoted "res://..." strings (preload,
  load, #include, constants);
- project.godot: main scene, autoloads ("*res://..."), theme, icon and other settings;
- UIDs: scene/resource headers, `.import` files and `.uid` files, so a reference whose path is
  stale but whose UID is known is resolved as Godot does.

Paths built at run time ("res://levels/%d.tscn" % n) cannot be found by any static scan.
Binary .scn/.res files are searched for the path bytes; they cannot be rewritten, so a move that
would need to change one is refused.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any
from dataclasses import dataclass, field
from pathlib import Path

from . import engine
from .errors import FileConflict, GDWeaverError, MoveFailed

TEXT_RESOURCES = (".tscn", ".tres")
TEXT_CODE = (".gd", ".gdshader", ".gdshaderinc")
BINARY_RESOURCES = (".scn", ".res")
SIDECARS = (".import", ".uid")
_SKIP_DIRS = {".godot", ".gdweaver", ".git", ".hg", ".svn"}

_HEADER = re.compile(r'^\[gd_(?:scene|resource)\b([^\]]*)\]', re.M)
_EXT = re.compile(r'^\[ext_resource\b([^\]]*)\]', re.M)
_ATTR = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
_STRING = re.compile(r'"(\*?)(res://(?:[^"\\]|\\.)*)"')
_UID_STRING = re.compile(r'"(uid://[a-z0-9]+)"|\'(uid://[a-z0-9]+)\'')
_UID_LINE = re.compile(r'^uid="(uid://[a-z0-9]+)"', re.M)
_SOURCE_LINE = re.compile(r'^source_file="(res://(?:[^"\\]|\\.)*)"', re.M)


@dataclass(frozen=True)
class Reference:
    """One place where `source` refers to `target`."""
    source: str           # res:// path of the file holding the reference
    target: str           # res:// path it resolves to (via the UID when the path is stale)
    kind: str             # ext_resource | string | setting | autoload | binary
    line: int             # 1-based line in source (0 for binary files)
    uid: str = ""         # the uid:// written next to the path, if any
    written_path: str = ""   # the path as written (differs from target when stale)

    @property
    def stale(self) -> bool:
        """The written path is gone but the UID still finds the file (Godot warns and loads it)."""
        return bool(self.written_path) and self.written_path != self.target


@dataclass
class MoveReport:
    moved: list[tuple[str, str]] = field(default_factory=list)       # (old, new) res:// paths
    rewritten: list[str] = field(default_factory=list)               # files whose text changed
    references: int = 0                                              # references rewritten
    verified: bool = False                                           # Godot loaded every affected file
    log: str = ""

    def __str__(self) -> str:
        return (f"moved {len(self.moved)} file(s), rewrote {self.references} reference(s) in "
                f"{len(self.rewritten)} file(s)" + ("; Godot loaded every affected file" if self.verified else ""))


class ProjectFiles:
    """The reference graph of one Godot project folder. Each query rescans the files, so the
    answer is always that of the folder as it is now."""

    def __init__(self, path: str | os.PathLike, *, godot: str | None = None):
        self.root = Path(path).expanduser().resolve()
        if not (self.root / "project.godot").exists():
            raise FileNotFoundError(f"no project.godot in {self.root}")
        self._godot = godot

    # paths --------------------------------------------------------------------------------
    def res(self, f: Path) -> str:
        return "res://" + f.relative_to(self.root).as_posix()

    def abspath(self, res_path: str) -> Path:
        if not res_path.startswith("res://"):
            raise ValueError(f"expected a res:// path, got {res_path!r}")
        rel = res_path[len("res://"):].strip("/")
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ValueError(f"{res_path} is outside the project")
        return p

    def files(self) -> list[Path]:
        """Every project file Godot would see (skips .godot/, folders with .gdignore, dot folders)."""
        out = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            d = Path(dirpath)
            if d != self.root and (d / ".gdignore").exists():
                dirnames[:] = []
                continue
            dirnames[:] = sorted(n for n in dirnames if n not in _SKIP_DIRS and not n.startswith("."))
            out += [d / n for n in sorted(filenames)]
        return out

    # UIDs -----------------------------------------------------------------------------------
    def uids(self) -> dict[str, str]:
        """uid:// -> res:// path, from headers, .import and .uid files."""
        out: dict[str, str] = {}
        for f in self.files():
            if f.suffix in TEXT_RESOURCES:
                m = _HEADER.search(_read(f))
                if m:
                    uid = dict(_ATTR.findall(m.group(1))).get("uid")
                    if uid:
                        out[uid] = self.res(f)
            elif f.suffix == ".import":
                m = _UID_LINE.search(_read(f))
                if m:
                    out[m.group(1)] = self.res(f.with_suffix(""))
            elif f.suffix == ".uid":
                uid = _read(f).strip()
                if uid.startswith("uid://"):
                    out[uid] = self.res(f.with_suffix(""))
        return out

    def uid_of(self, res_path: str) -> str | None:
        for uid, p in self.uids().items():
            if p == res_path:
                return uid
        return None

    # references ------------------------------------------------------------------------------
    def references(self, res_path: str | None = None) -> list[Reference]:
        """Every reference in the project, or only those held by `res_path`."""
        uids = self.uids()
        out: list[Reference] = []
        files = [self.abspath(res_path)] if res_path else self.files()
        for f in files:
            if f.is_file():
                out += self._refs_in(f, uids)
        return out

    def _refs_in(self, f: Path, uids: dict[str, str]) -> list[Reference]:
        src = self.res(f)
        out: list[Reference] = []
        if f.suffix in BINARY_RESOURCES:
            data = f.read_bytes()
            for bm in re.finditer(rb'res://[^\x00"\s]+', data):
                p = bm.group(0).decode("utf-8", "replace")
                if p != src:
                    out.append(Reference(src, p, "binary", 0))
            return out
        if f.suffix not in TEXT_RESOURCES + TEXT_CODE and f.name != "project.godot":
            return out
        text = _read(f)
        ext_spans = []
        if f.suffix in TEXT_RESOURCES:
            for m in _EXT.finditer(text):
                attrs = dict(_ATTR.findall(m.group(1)))
                written, uid = _unescape(attrs.get("path", "")), attrs.get("uid", "")
                target = written
                if uid and uid in uids and not self._exists(written):
                    target = uids[uid]
                out.append(Reference(src, target, "ext_resource", _line(text, m.start()), uid, written))
                ext_spans.append((m.start(), m.end()))
        kind_of = _text_kind(f)
        comments = _comment_spans(text, kind_of) if kind_of else []
        for start, _end, star, p in _string_paths(text, kind_of, ext_spans + comments):
            if f.name == "project.godot":
                kind = "autoload" if star else "setting"
            else:
                kind = "string"
            out.append(Reference(src, p, kind, _line(text, start)))
        if f.name == "project.godot" or f.suffix in TEXT_CODE:
            for m in _UID_STRING.finditer(text):
                if any(a <= m.start() < b for a, b in comments):
                    continue
                if m.group(2) and kind_of != "gd":
                    continue
                uid = m.group(1) or m.group(2)
                target = uids.get(uid, uid)
                out.append(Reference(src, target, "setting" if f.name == "project.godot" else "string",
                                     _line(text, m.start()), uid))
        return out

    def _exists(self, res_path: str) -> bool:
        try:
            return res_path.startswith("res://") and self.abspath(res_path).exists()
        except ValueError:
            return False

    def dependencies(self, res_path: str, *, recursive: bool = False) -> list[str]:
        """res:// paths `res_path` refers to (with recursive=True, also what those refer to)."""
        self._require(res_path)
        seen: list[str] = []
        todo = [res_path]
        while todo:
            cur = todo.pop(0)
            if not self._exists(cur):
                continue
            for r in self.references(cur):
                if r.target not in seen and r.target != res_path:
                    seen.append(r.target)
                    if recursive:
                        todo.append(r.target)
        return seen

    def references_to(self, res_path: str) -> list[Reference]:
        """Every reference to `res_path` (or, for a folder, to anything inside it)."""
        prefix = res_path.rstrip("/") + "/"
        return [r for r in self.references()
                if r.target == res_path or r.target.startswith(prefix)]

    def missing(self) -> list[Reference]:
        """References to files that do not exist and that no UID resolves."""
        out = []
        for r in self.references():
            if r.target.startswith("uid://"):
                out.append(r)              # a UID no file in the project has
            elif r.target.startswith("res://") and not self._exists(r.target):
                if r.kind == "string" and _looks_dynamic(r.target):
                    continue
                out.append(r)
        return out

    def unreferenced(self) -> list[str]:
        """Scenes, resources, scripts and shaders that nothing reaches from project.godot (main
        scene, autoloads, settings). Code can still load them by a path built at run time."""
        reached: set[str] = set()
        todo = ["res://project.godot"]
        while todo:
            cur = todo.pop()
            if cur in reached:
                continue
            reached.add(cur)
            if self._exists(cur):
                todo += [r.target for r in self.references(cur) if r.target not in reached]
        kinds = TEXT_RESOURCES + TEXT_CODE + BINARY_RESOURCES
        return [self.res(f) for f in self.files()
                if f.suffix in kinds and self.res(f) not in reached]

    def _require(self, res_path: str) -> None:
        if not self._exists(res_path):
            raise FileNotFoundError(f"{res_path} does not exist in {self.root}")

    # moving ------------------------------------------------------------------------------------
    def move(self, src: str, dst: str, *, update_references: bool = True, verify: bool = True,
             timeout: float = 300.0) -> MoveReport:
        """Move a file or folder inside the project, as the editor's FileSystem dock does:
        its .import/.uid files go with it (so its UID and import settings are kept) and every
        reference to it is rewritten. Never overwrites: `dst` must not exist.

        With verify=True (the default) Godot then rescans the project and loads every moved
        and every rewritten file; if any fails to load, or Godot reports an error about them,
        everything is put back and MoveFailed is raised. A move is all or nothing.

        Refused when a binary .scn/.res refers to what moves (its bytes cannot be rewritten:
        save it as .tres/.tscn first), when update_references=False would leave references
        broken, or while an engine session holds the project."""
        src = src.rstrip("/")
        dst = dst.rstrip("/")
        s_abs, d_abs = self.abspath(src), self.abspath(dst)
        if not s_abs.exists():
            raise FileNotFoundError(f"{src} does not exist")
        if s_abs == self.root or s_abs.name == "project.godot":
            raise MoveFailed(f"refusing to move {src}")
        if d_abs.exists():
            raise FileConflict(f"{dst} already exists; a move never overwrites")
        if s_abs.suffix in SIDECARS:
            raise MoveFailed(f"{src} is a {s_abs.suffix} file; move the file it belongs to")
        if s_abs.is_dir() and (d_abs == s_abs or s_abs in d_abs.parents):
            raise MoveFailed(f"cannot move {src} into itself")
        if s_abs.is_file() and s_abs.suffix != d_abs.suffix:
            raise MoveFailed(f"{src} -> {dst} changes the extension; Godot picks the loader by "
                             "extension, so that is a conversion, not a move")

        lock = engine.ProjectLock(self.root)
        lock.acquire()
        try:
            return self._move_locked(src, dst, s_abs, d_abs, update_references, verify, timeout)
        finally:
            lock.release()

    def _move_locked(self, src: str, dst: str, s_abs: Path, d_abs: Path, update: bool,
                     verify: bool, timeout: float) -> MoveReport:
        # 1. what moves: (old abs, new abs), sidecars included
        pairs: list[tuple[Path, Path]] = []
        if s_abs.is_dir():
            for dirpath, _dirs, names in os.walk(s_abs):
                for n in names:
                    f = Path(dirpath) / n
                    pairs.append((f, d_abs / f.relative_to(s_abs)))
        else:
            pairs.append((s_abs, d_abs))
            for ext in SIDECARS:
                side = s_abs.with_name(s_abs.name + ext)
                if side.exists():
                    if Path(str(d_abs) + ext).exists():
                        raise FileConflict(f"{dst}{ext} already exists")
                    pairs.append((side, Path(str(d_abs) + ext)))
        moved_res = {self.res(a): "res://" + b.relative_to(self.root).as_posix()
                     for a, b in pairs if a.suffix not in SIDECARS}

        def new_path(p: str) -> str | None:
            if p == src:
                return dst
            if p.startswith(src + "/"):
                return dst + p[len(src):]
            return None

        # 2. who refers to it; binary holders cannot be rewritten
        refs = self.references_to(src)
        binary = sorted({r.source for r in refs if r.kind == "binary"})
        if binary:
            raise MoveFailed(f"cannot move {src}: binary file(s) refer to it and cannot be rewritten: "
                             + ", ".join(binary) + ". Save them as .tscn/.tres first, or move it in the editor.")
        holders = sorted({r.source for r in refs})
        if not update and holders:
            raise MoveFailed(f"{src} is referenced by {', '.join(holders)}; moving it with "
                             "update_references=False would break them")

        # 3. new text for every text file holding a reference (moved files at their new place)
        rewrites: dict[Path, tuple[bytes, str, int]] = {}   # final abs path -> (old bytes, new text, n)
        moved_from = {a: b for a, b in pairs}
        for holder in holders:
            f = self.abspath(holder)
            old = f.read_bytes()
            text, count = _rewrite(old.decode("utf-8"), new_path, _text_kind(f))
            if count:
                rewrites[moved_from.get(f, f)] = (old, text, count)
        for a, b in pairs:   # .import files name their source
            if a.suffix == ".import":
                old = a.read_bytes()
                text = _SOURCE_LINE.sub(lambda m: f'source_file="{_source_line(m.group(1), new_path)}"',
                                        old.decode("utf-8"))
                if text.encode() != old:
                    prev = rewrites.get(b)
                    rewrites[b] = (old, text, prev[2] if prev else 0)

        baseline = self._load_check(self.loadable(), timeout) if verify else None

        # 4. apply; undo everything on any failure
        done: list[tuple[Path, Path]] = []
        written: dict[Path, bytes] = {}
        made_dirs: list[Path] = []
        report = MoveReport(moved=sorted(moved_res.items()))

        def undo() -> None:
            for f, data in written.items():
                f.write_bytes(data)
            for a, b in reversed(done):
                b.rename(a)
            for d in reversed(made_dirs):
                try:
                    d.rmdir()
                except OSError:
                    pass

        try:
            for a, b in pairs:
                for parent in reversed(b.parents):
                    if self.root in parent.parents and not parent.exists():
                        parent.mkdir()
                        made_dirs.append(parent)
                a.rename(b)
                done.append((a, b))
            for f, (old, text, count) in rewrites.items():
                written[f] = f.read_bytes() if f.exists() else old
                _write_text(f, text)
                report.references += count
            report.rewritten = sorted({self.res(f) for f in rewrites})
            if verify:
                assert baseline is not None
                report.log = self._verify(baseline, list(moved_res), new_path, timeout)
                report.verified = True
        except BaseException as e:
            undo()
            if verify:
                try:
                    self._rescan(timeout)
                except GDWeaverError:
                    pass
            if isinstance(e, MoveFailed):
                raise
            if isinstance(e, Exception):
                raise MoveFailed(f"moving {src} to {dst} failed and was undone: {e}") from e
            raise
        # an emptied source folder goes too, as in the editor
        if s_abs.is_dir():
            for dirpath, _dirs, _names in sorted(os.walk(s_abs), key=lambda t: -len(t[0])):
                try:
                    Path(dirpath).rmdir()
                except OSError:
                    pass
        return report

    # Godot checks -------------------------------------------------------------------------------
    def _binary(self) -> str:
        binary = engine.find_godot(self._godot)
        engine.check_engine(binary)
        return binary

    def _rescan(self, timeout: float) -> str:
        """Let the editor rescan: it updates .godot/uid_cache.bin and imports moved assets."""
        rep = engine.run_import(self._binary(), self.root, timeout=timeout, force=True)
        return rep.log

    def _load_check(self, paths: list[str], timeout: float) -> "LoadCheck":
        """Load every path in Godot (a separate stock process here; inside the editor for
        gdweaver.editor, which must not race a second process on the project's cache)."""
        return godot_check_load(self._binary(), self.root, paths, timeout)

    def loadable(self) -> list[str]:
        """Every scene, resource, script and shader in the project (what a move check loads)."""
        kinds = TEXT_RESOURCES + BINARY_RESOURCES + (".gd", ".gdshader")
        return [self.res(f) for f in self.files() if f.suffix in kinds]

    def _verify(self, baseline: "LoadCheck", old_paths: list[str], new_path, timeout: float) -> str:
        """Rescan, load everything again, and fail on anything that loaded before the move and
        does not now, or on an error that still names a path that moved away."""
        log = self._rescan(timeout)
        after = self._load_check(self.loadable(), timeout)
        before = {new_path(p) or p: why for p, why in baseline.failed.items()}
        broke = {p: why for p, why in after.failed.items() if p not in before}
        dangling = [e for e in after.errors
                    if any(f'"{p}"' in e or f"'{p}'" in e or f" {p} " in e + " " for p in old_paths)
                    or "invalid UID" in e]
        if broke or dangling:
            lines = [f"  {p}: {why}" for p, why in sorted(broke.items())] + [f"  {e}" for e in dangling[:20]]
            ctx = [e for e in after.errors if e not in dangling][:20] if broke else []
            raise MoveFailed("after the move Godot could not load what it loaded before:\n" + "\n".join(lines)
                             + ("\n" + "\n".join(ctx) if ctx else "")
                             + "\nA reference the scan cannot rewrite (a relative path, a path built in code) "
                               "may be the cause. Everything was put back.")
        return log + after.log


# --- Godot-side helpers -------------------------------------------------------------------------

_CHECK_SCRIPT = '''extends SceneTree
# Runs on the first frame: by then the autoloads are registered, so scripts that use them compile.
var _done := false

func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_check()
	return true

func _check() -> void:
	var paths: PackedStringArray = OS.get_environment("GDWEAVER_CHECK_PATHS").split("\\n", false)
	for p in paths:
		if not ResourceLoader.exists(p):
			print("GDWEAVER_LOAD_FAIL ", p, " missing")
			continue
		var r = ResourceLoader.load(p, "", ResourceLoader.CACHE_MODE_IGNORE)
		if r == null:
			print("GDWEAVER_LOAD_FAIL ", p)
			continue
		if r is PackedScene:
			var n = r.instantiate()
			if n == null:
				print("GDWEAVER_LOAD_FAIL ", p, " instantiate")
				continue
			n.free()
		if p.ends_with(".gd") and r is GDScript and not r.can_instantiate() and not r.is_abstract():
			print("GDWEAVER_LOAD_FAIL ", p, " does not compile")
			continue
		print("GDWEAVER_LOAD_OK ", p)
	for p in OS.get_environment("GDWEAVER_DEPS_PATHS").split("\\n", false):
		print("GDWEAVER_DEPS ", p, " ", JSON.stringify(ResourceLoader.get_dependencies(p)))
'''


@dataclass
class LoadCheck:
    ok: list[str]
    failed: dict[str, str]          # path -> reason
    errors: list[str]
    dependencies: dict[str, list[str]]
    log: str


def godot_check_load(binary: str, project: Path, paths: list[str], timeout: float = 120.0,
                     deps: list[str] | tuple[str, ...] = ()) -> LoadCheck:
    """Ask a stock Godot (headless, no bridge) to load each path (scenes are also instantiated)
    and to list ResourceLoader.get_dependencies() for `deps`."""
    import json
    run_dir = engine.new_run_dir()
    try:
        script = run_dir / "check.gd"
        script.write_text(_CHECK_SCRIPT, "utf-8")
        env = dict(os.environ, GDWEAVER_CHECK_PATHS="\n".join(paths), GDWEAVER_DEPS_PATHS="\n".join(deps))
        r = subprocess.run([binary, "--headless", "--path", str(project), "--script", str(script)],
                           capture_output=True, text=True, timeout=timeout, errors="replace", env=env)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
    log = (r.stdout or "") + (r.stderr or "")
    ok: list[str] = []
    failed: dict[str, str] = {}
    errors: list[str] = []
    dep: dict[str, list[str]] = {}
    lines = log.splitlines()
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("GDWEAVER_LOAD_OK "):
            ok.append(s.split(" ", 1)[1])
        elif s.startswith("GDWEAVER_LOAD_FAIL "):
            parts = s.split(" ", 2)
            failed[parts[1]] = parts[2] if len(parts) > 2 else "load() returned null"
        elif s.startswith("GDWEAVER_DEPS "):
            _, p, js = s.split(" ", 2)
            dep[p] = [d.split("::")[-1] for d in json.loads(js)]
        elif re.match(r"^(ERROR|SCRIPT ERROR|USER ERROR|WARNING):", s):
            detail = s
            if i + 1 < len(lines) and lines[i + 1].strip().startswith("at:"):
                detail += " " + lines[i + 1].strip()
            errors.append(detail)
    for p in paths:
        if p not in ok and p not in failed:
            failed[p] = f"no answer (Godot exited with code {r.returncode})"
    return LoadCheck(ok, failed, errors, dep, log)


# --- helpers ----------------------------------------------------------------------------------

def _read(f: Path) -> str:
    try:
        return f.read_text("utf-8")
    except (UnicodeDecodeError, OSError):
        return ""


def _write_text(f: Path, text: str) -> None:
    with open(f, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _comment_spans(text: str, kind: str) -> list[tuple[int, int]]:
    """(start, end) of each comment in GDScript ("gd"), shader ("shader") or project.godot
    ("cfg") text. String literals are skipped, so a '#' inside a string is not a comment.
    A path in a comment is not a reference: Godot never loads it."""
    return _lex(text, kind)[0]


def _lex(text: str, kind: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """(comments, string literals) as (start, end) spans; a literal's span includes its quotes."""
    spans: list[tuple[int, int]] = []
    strings: list[tuple[int, int]] = []
    i, n = 0, len(text)

    def eol(k: int) -> int:
        j = text.find("\n", k)
        return n if j < 0 else j
    while i < n:
        c = text[i]
        if kind == "cfg" and (i == 0 or text[i - 1] == "\n") and text[i:eol(i)].lstrip().startswith(";"):
            j = eol(i)
            spans.append((i, j))
            i = j
        elif c == '"' or (c == "'" and kind == "gd"):
            start = i
            q = text[i:i + 3] if kind == "gd" and text[i:i + 3] in ('"""', "'''") else c
            i += len(q)
            while i < n and not text.startswith(q, i):
                if len(q) == 1 and text[i] == "\n" and kind != "cfg":   # an unterminated one-line string
                    break
                i += 2 if text[i] == "\\" else 1
            i += len(q)
            strings.append((start, min(i, n)))
        elif (kind == "gd" and c == "#") or (kind == "shader" and text.startswith("//", i)):
            j = eol(i)
            spans.append((i, j))
            i = j
        elif kind == "shader" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            spans.append((i, j))
            i = j
        else:
            i += 1
    return spans, strings


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _looks_dynamic(p: str) -> bool:
    return any(c in p for c in "%{}") or p.endswith("/")


def _text_kind(f: Path) -> str | None:
    """How _comment_spans reads the file: "cfg", "shader", "gd", or None (no comments)."""
    if f.name == "project.godot":
        return "cfg"
    if f.suffix in (".gdshader", ".gdshaderinc"):
        return "shader"
    return "gd" if f.suffix == ".gd" else None


_LITERAL_PATH = re.compile(r"(\*?)(res://(?:[^\\]|\\.)*)\Z", re.S)
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "a": "\a", "v": "\v"}


def _unescape(body: str, gd: bool = False) -> str:
    r"""The value of a string literal's body, as Godot reads it: GDScript's tokenizer
    (gd=True) or the VariantParser of .tscn/.tres/project.godot/.import files. Both take
    \n \t \r \b \f \uXXXX \UXXXXXX and turn any other \c into c (\" -> ", \\ -> \)."""
    if "\\" not in body:
        return body
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\" or i + 1 == n:
            out.append(c)
            i += 1
            continue
        e = body[i + 1]
        width = {"u": 4, "U": 6}.get(e, 0)
        if width and re.fullmatch(r"[0-9a-fA-F]{%d}" % width, body[i + 2:i + 2 + width]):
            out.append(chr(int(body[i + 2:i + 2 + width], 16)))
            i += 2 + width
            continue
        if gd and e == "\n":                # line continuation
            i += 2
            continue
        out.append(_SIMPLE_ESCAPES.get(e, e) if (gd or e not in "av") else e)
        i += 2
    return "".join(out)


def _escape(value: str, quote: str) -> str:
    """`value` as the body of a literal delimited by `quote` (a single or a triple quote of
    either kind) that _unescape, and Godot, read back as `value`."""
    out = value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return out.replace(quote[0], "\\" + quote[0])


def _raw_prefix(text: str, a: int) -> bool:
    """True when the GDScript literal starting at `a` is a raw string (r"...")."""
    return a > 0 and text[a - 1] == "r" and (a < 2 or not (text[a - 2].isalnum() or text[a - 2] == "_"))


def _string_paths(text: str, kind: str | None,
                  skip: list[tuple[int, int]]) -> list[tuple[int, int, str, str]]:
    """(start, end, star, path) for each quoted res:// path outside the skipped spans: a
    string literal whose whole content is the path. GDScript takes both quote styles
    (preload('res://a.tscn')) and raw strings; the other formats only double quotes. `path`
    is the literal's value with its escapes decoded: the file Godot would load."""
    if kind is None:                        # .tscn / .tres: one double-quoted string per value
        found = [(m.start(), m.end(), m.group(1), _unescape(m.group(2)))
                 for m in _STRING.finditer(text)]
    else:
        found = []
        for a, b in _lex(text, kind)[1]:
            q = 3 if text[a:a + 3] in ('"""', "'''") else 1
            if b - a < 2 * q or text[b - q:b] != text[a:a + q]:
                continue                    # unterminated
            m = _LITERAL_PATH.match(text, a + q, b - q)
            if not m:
                continue
            raw = kind == "gd" and _raw_prefix(text, a)
            value = m.group(2) if raw else _unescape(m.group(2), gd=kind == "gd")
            if "\n" not in value:
                found.append((a, b, m.group(1), value))
    return [x for x in found if not any(c <= x[0] < d for c, d in skip)]


def _rewrite(text: str, new_path: Any, kind: str | None = None) -> tuple[str, int]:
    """Replace each quoted res:// path that new_path() maps (the moved file, or one under a
    moved folder) and keep its quote style, escaping what the new path needs (a quote of
    the literal's kind, a backslash), so the literal reads back as the new path. A GDScript
    raw string whose new path cannot be written raw becomes an ordinary literal. Every other
    string, and every comment, is kept byte for byte: a path in a comment is not a
    reference, so it is not rewritten either."""
    comments = _comment_spans(text, kind) if kind else []
    out, last, n = [], 0, 0
    for a, b, star, p in _string_paths(text, kind, comments):
        q = new_path(p)
        if q is None:
            continue
        quote = text[a:a + 3] if text[a:a + 3] in ('"""', "'''") else text[a]
        start, body = a, _escape(star + q, quote)
        if kind == "gd" and _raw_prefix(text, a):
            if "\\" in q or quote[0] in q or "\n" in q:
                start = a - 1               # drop the r: an escaped ordinary literal
            else:
                body = star + q
        out += [text[last:start], f"{quote}{body}{quote}"]
        last, n = b, n + 1
    out.append(text[last:])
    return "".join(out), n


def _source_line(body: str, new_path: Any) -> str:
    """The escaped body of an .import file's source_file="..." line after a move."""
    q = new_path(_unescape(body))
    return body if q is None else _escape(q, '"')


def project_files(path: str | os.PathLike, *, godot: str | None = None) -> ProjectFiles:
    """The reference graph of the project folder at `path` (no engine session needed)."""
    return ProjectFiles(path, godot=godot)
