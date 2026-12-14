"""Godot binary discovery, version checks, the import step, project locking and run folders.

Nothing here writes inside the user's project except Godot's own import step
(`--import`, which creates `.godot/` and the `.import` / `.uid` files the editor would).
Bridge files, ports and locks live in the user's cache folder.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ImportFailed, ImportTimeout, ProjectLocked, UnsupportedEngine

SUPPORTED_MINORS = {(4, 5), (4, 6), (4, 7), (4, 8)}

IMPORTABLE = {
    "png", "jpg", "jpeg", "webp", "svg", "tga", "bmp", "exr", "hdr", "ktx", "dds",
    "glb", "gltf", "fbx", "blend", "obj", "dae", "wav", "ogg", "mp3", "ttf", "otf",
    "woff", "woff2", "fnt", "font", "csv",
}


def cache_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    d = base / "gdweaver"
    d.mkdir(parents=True, exist_ok=True)
    return d


# --- binary and version ----------------------------------------------------------------

def find_godot(explicit: str | os.PathLike | None = None) -> str:
    """Explicit argument, then GODOT_BIN, then `godot` / `godot4` on PATH."""
    candidates = [str(explicit)] if explicit else []
    if not candidates and os.environ.get("GODOT_BIN"):
        candidates.append(os.environ["GODOT_BIN"])
    if not candidates:
        for name in ("godot", "godot4"):
            p = shutil.which(name)
            if p:
                candidates.append(p)
    if not candidates:
        raise UnsupportedEngine(
            "no Godot binary found: pass godot=/path/to/Godot_v4.6-stable_..., set the GODOT_BIN "
            "environment variable, or put `godot` on PATH")
    path = candidates[0]
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        found = shutil.which(path)
        if not found:
            raise UnsupportedEngine(f"Godot binary {path!r} does not exist or is not executable")
        path = found
    return path


_VERSION_CACHE: dict[tuple[str, float], tuple[tuple[int, int, int], str]] = {}


def engine_version(binary: str) -> tuple[tuple[int, int, int], str]:
    """(major, minor, patch) and the full version string reported by `--version`."""
    key = (binary, os.path.getmtime(binary))
    if key in _VERSION_CACHE:
        return _VERSION_CACHE[key]
    try:
        r = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30,
                           errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UnsupportedEngine(f"could not run {binary} --version: {e}") from None
    text = (r.stdout or "").strip().splitlines()
    line = text[-1].strip() if text else ""
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?\.[A-Za-z]", line)
    if not m:
        raise UnsupportedEngine(f"{binary} does not look like a Godot binary (--version printed {line!r})")
    v = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    _VERSION_CACHE[key] = (v, line)
    return v, line


def check_engine(binary: str) -> tuple[tuple[int, int, int], str]:
    v, full = engine_version(binary)
    if (v[0], v[1]) not in SUPPORTED_MINORS:
        supported = ", ".join(f"{a}.{b}" for a, b in sorted(SUPPORTED_MINORS))
        raise UnsupportedEngine(f"Godot {full} is not supported; this gdweaver supports {supported}")
    if ".mono." in full:
        raise UnsupportedEngine(f"Godot {full} is the .NET build; use the standard build")
    return v, full


# --- project lock --------------------------------------------------------------------

class ProjectLock:
    """Single-writer lock per project, held as an OS file lock in the cache folder.
    The OS releases it when the process dies, so a crashed session never leaves a stale lock."""

    def __init__(self, project: Path):
        self.project = project
        digest = hashlib.sha256(str(project).encode()).hexdigest()[:20]
        d = cache_dir() / "locks"
        d.mkdir(exist_ok=True)
        self.path = d / f"{digest}.lock"
        self._fh: Any = None

    def acquire(self) -> None:
        fh = open(self.path, "a+")
        try:
            if sys.platform == "win32":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.seek(0)
            holder = fh.read().strip()
            fh.close()
            raise ProjectLocked(f"another gdweaver session is using {self.project}"
                                + (f" ({holder})" if holder else "")
                                + "; close it first. Two sessions must not write one project.") from None
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid {os.getpid()}")
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is not None:
            try:
                self._fh.seek(0)
                self._fh.truncate()
                if sys.platform == "win32":
                    import msvcrt
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            finally:
                self._fh.close()
                self._fh = None


# --- run folders --------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def reap_run_dirs() -> int:
    """Remove run folders left by sessions whose Python process is gone. Only touches
    folders the SDK created in its own cache folder."""
    root = cache_dir() / "run"
    if not root.is_dir():
        return 0
    n = 0
    for d in root.iterdir():
        m = re.match(r"^(\d+)-", d.name)
        if d.is_dir() and m and not _pid_alive(int(m.group(1))):
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    return n


def new_run_dir() -> Path:
    root = cache_dir() / "run"
    root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=root))


# --- import step ----------------------------------------------------------------------

def _walk(project: Path):
    for dirpath, dirnames, filenames in os.walk(project):
        d = Path(dirpath)
        if (d / ".gdignore").exists() and d != project:
            dirnames[:] = []
            continue
        dirnames[:] = [n for n in dirnames if not n.startswith(".")]
        for f in filenames:
            yield d / f


def import_reasons(project: Path) -> list[str]:
    """Why Godot's import step must run before a session, or [] if the cache is current."""
    reasons: list[str] = []
    gdir = project / ".godot"
    class_cache = gdir / "global_script_class_cache.cfg"
    imported = gdir / "imported"
    for p in _walk(project):
        ext = p.suffix.lower().lstrip(".")
        if ext in IMPORTABLE:
            imp = p.with_name(p.name + ".import")
            if imp.exists() and _import_invalid(imp):
                continue  # Godot does not retry failed imports; reported by invalid_imports()
            if not imp.exists():
                reasons.append(f"{p.relative_to(project)} was never imported")
            elif not imported.is_dir():
                reasons.append(f"{p.relative_to(project)}: no import cache (.godot/imported)")
            elif p.stat().st_mtime > imp.stat().st_mtime + 0.5:
                reasons.append(f"{p.relative_to(project)} changed since its last import")
        elif ext == "gd":
            try:
                head = p.read_text(errors="replace")[:4000]
            except OSError:
                continue
            if re.search(r"^\s*class_name\s", head, re.M):
                if not class_cache.exists():
                    reasons.append(f"{p.relative_to(project)} declares class_name and there is no class cache")
                elif p.stat().st_mtime > class_cache.stat().st_mtime + 0.5:
                    reasons.append(f"{p.relative_to(project)} changed since the class cache was built")
        if len(reasons) >= 20:
            break
    return reasons


def _import_invalid(imp: Path) -> bool:
    try:
        return re.search(r"^valid=false\s*$", imp.read_text(errors="replace"), re.M) is not None
    except OSError:
        return False


def invalid_imports(project: Path) -> list[str]:
    """Assets whose last import failed (Godot marks them valid=false and does not retry)."""
    out = []
    for p in _walk(project):
        if p.name.endswith(".import") and _import_invalid(p):
            out.append(str(p.relative_to(project))[: -len(".import")])
    return sorted(out)


@dataclass
class ImportReport:
    ran: bool
    reasons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0
    log: str = ""


_ERR = re.compile(r"^(ERROR|SCRIPT ERROR|USER ERROR):")


def run_import(binary: str, project: Path, timeout: float = 300.0, strict: bool = False,
               force: bool = False) -> ImportReport:
    reasons = ["forced"] if force else import_reasons(project)
    if not reasons:
        bad = [f"{f}: import failed earlier (valid=false); fix the file, then delete {f}.import to retry"
               for f in invalid_imports(project)]
        if strict and bad:
            raise ImportFailed(f"assets in {project} failed to import:\n" + "\n".join(bad))
        return ImportReport(False, errors=bad)
    t0 = time.monotonic()
    cmd = [binary, "--headless", "--editor", "--path", str(project), "--import"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
        raise ImportTimeout(f"Godot's import step did not finish within {timeout} s for {project}\n"
                            + "\n".join(out.splitlines()[-30:])) from None
    log = (r.stdout or "") + (r.stderr or "")
    lines = log.splitlines()
    errors = []
    for i, line in enumerate(lines):
        if _ERR.match(line.strip()):
            detail = line.strip()
            if i + 1 < len(lines) and lines[i + 1].strip().startswith("at:"):
                detail += " " + lines[i + 1].strip()
            errors.append(detail)
    named = " ".join(errors)
    for f in invalid_imports(project):
        if f not in named:
            errors.append(f"{f}: import failed (valid=false)")
    rep = ImportReport(True, reasons, errors, time.monotonic() - t0, log)
    if r.returncode != 0 or (strict and errors):
        raise ImportFailed(f"Godot's import step failed for {project} (exit {r.returncode}):\n"
                           + "\n".join(errors[:20] or lines[-20:]))
    return rep


# --- running the stock game ------------------------------------------------------------

@dataclass
class RunResult:
    returncode: int
    output: str
    errors: list[str]

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.errors


def run_project(project: str | os.PathLike, scene: str | None = None, frames: int = 300,
                godot: str | None = None, timeout: float = 120.0, extra_args: tuple[str, ...] = (),
                user_args: tuple[str, ...] | list[str] = ()) -> RunResult:
    """Run the project with the stock Godot binary, no bridge and no SDK code in the game.
    user_args reach the game as OS.get_cmdline_user_args()."""
    binary = find_godot(godot)
    check_engine(binary)
    cmd = [binary, "--headless", "--path", str(Path(project).resolve()), *extra_args]
    if scene:
        cmd.append(scene)
    cmd += ["--quit-after", str(int(frames))]
    if isinstance(user_args, str):
        raise TypeError("user_args is a list of arguments, not one string")
    if user_args:
        cmd += ["--", *(str(a) for a in user_args)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    return RunResult(r.returncode, out, [l for l in out.splitlines() if _ERR.match(l.strip())])


# --- visual capture (experimental, needs a display and a GPU) --------------------------------

def capture_frames(project: str | os.PathLike, out_dir: str | os.PathLike, frames: int = 60,
                   scene: str | None = None, fps: int = 60, resolution: str = "960x540",
                   user_args: tuple[str, ...] = (), godot: str | None = None,
                   timeout: float = 120.0) -> list[Path]:
    """EXPERIMENTAL. Render `frames` frames of the project with the stock binary and Godot's
    Movie Maker (deterministic: fixed fps, one PNG per frame) and return the PNG paths.

    Separate from the headless authoring bridge: it opens a real window, so it needs a
    display and a GPU. Godot 4.6 crashes when Movie Maker runs with --headless, and writes
    nothing (while reporting success) when the output folder is missing; both are checked."""
    binary = find_godot(godot)
    check_engine(binary)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("frame*.png"):
        old.unlink()
    cmd = [binary, "--path", str(Path(project).resolve()), "--resolution", resolution,
           "--write-movie", str(out / "frame.png"), "--fixed-fps", str(int(fps)),
           "--quit-after", str(int(frames))]
    if scene:
        cmd.insert(3, scene)
    if user_args:
        cmd += ["--", *user_args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    pngs = sorted(out.glob("frame*.png"))
    if r.returncode != 0 or not pngs:
        log = (r.stdout or "") + (r.stderr or "")
        raise RuntimeError(f"frame capture produced {len(pngs)} frames (exit {r.returncode}); "
                           "it needs a display and a GPU.\n" + "\n".join(log.splitlines()[-20:]))
    return pngs


def screenshot(project: str | os.PathLike, at_seconds: float | list[float], out_dir: str | os.PathLike, *,
               scene: str | None = None, fps: int = 30, resolution: str = "960x540",
               user_args: tuple[str, ...] = (), prefix: str = "shot", overwrite: bool = False,
               godot: str | None = None, timeout: float = 180.0) -> list[Path]:
    """Screenshots of the running game at the given game times, one PNG per time.

    Runs the stock binary with Movie Maker at a fixed frame rate, so a time always maps to
    the same frame (frame round(t * fps)) and the shots are repeatable. Frames that are not
    wanted are deleted while the game runs, so only the requested shots stay on disk.
    Files are named <prefix>_<t>s.png (shot_2.5s.png) in out_dir; existing files are not
    replaced unless overwrite=True. user_args reach the game as OS.get_cmdline_user_args().

    Like capture_frames, it opens a real window: it needs a display and a GPU."""
    times = sorted({float(t) for t in ([at_seconds] if isinstance(at_seconds, (int, float)) else at_seconds)})
    if not times or times[0] < 0:
        raise ValueError("at_seconds needs one or more times >= 0")
    want = {round(t * fps): t for t in times}
    if len(want) < len(times):
        raise ValueError(f"at {fps} fps some of {times} fall on the same frame; pass a higher fps")
    out = Path(out_dir).resolve()
    names = {k: out / f"{prefix}_{t:g}s.png" for k, t in want.items()}
    if not overwrite:
        clash = [p.name for p in names.values() if p.exists()]
        if clash:
            raise FileExistsError(f"{', '.join(clash)} already exist in {out}; pass overwrite=True to replace them")
    binary = find_godot(godot)
    check_engine(binary)
    work = Path(tempfile.mkdtemp(prefix="shots-", dir=cache_dir()))
    last = max(want)
    cmd = [binary, "--path", str(Path(project).resolve()), "--resolution", resolution,
           "--write-movie", str(work / "frame.png"), "--fixed-fps", str(int(fps)),
           "--quit-after", str(last + 1)]
    if scene:
        cmd.insert(3, scene)
    if user_args:
        cmd += ["--", *user_args]

    def prune(final: bool = False) -> None:
        # Movie Maker writes frames in order: everything but the newest file is complete.
        files = sorted(work.glob("frame*.png"))
        for f in files if final else files[:-1]:
            k = int(f.stem[len("frame"):])
            if k not in want:
                f.unlink(missing_ok=True)

    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        log: list[str] = []
        reader = threading.Thread(target=lambda: log.extend(proc.stdout or []), daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout
        while proc.poll() is None:
            if time.monotonic() > deadline:
                proc.kill()
                proc.wait()
                raise TimeoutError(f"screenshot run did not finish within {timeout}s")
            prune()
            time.sleep(0.1)
        reader.join(5)
        prune(final=True)
        got = {k: work / f"frame{k:08d}.png" for k in want}
        missing = [want[k] for k, f in got.items() if not f.exists()]
        if proc.returncode != 0 or missing:
            raise RuntimeError(f"screenshot run (exit {proc.returncode}) produced no frame for t={missing}; "
                               "it needs a display and a GPU.\n" + "".join(log[-20:]))
        out.mkdir(parents=True, exist_ok=True)
        result = []
        for k in sorted(want):
            shutil.copyfile(got[k], names[k])
            result.append(names[k])
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)
