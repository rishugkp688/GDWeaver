"""Export presets and exporting a project to a game build with Godot's own exporter.

    import gdweaver as gd
    result = gd.export_project("my_game", platform="linux", output="dist/linux/my_game.x86_64")
    print(result)                     # files written, and whether the build ran

Inside a session use `project.export(...)`. The command line is `gdweaver export`.

Godot does the export (`--export-release` / `--export-debug` / `--export-pack`); this module
chooses or writes the preset, checks what Godot would otherwise fail on late or silently
(templates, broken references, main scene, an output inside the project), runs the export, and
checks the result: the expected files exist, Godot logged no errors, nothing from gdweaver is in
the pack, and (on a Linux host, for Linux builds) the exported binary starts and runs headless.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Any, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import engine
from .errors import ExportFailed, ExportTemplatesMissing, FileConflict

# platform key -> (Godot platform name, output extension, template names {mode: file})
PLATFORMS: dict[str, tuple[str, str, dict[str, str]]] = {
    "linux": ("Linux", ".x86_64", {"release": "linux_release.x86_64", "debug": "linux_debug.x86_64"}),
    "windows": ("Windows Desktop", ".exe", {"release": "windows_release_x86_64.exe",
                                            "debug": "windows_debug_x86_64.exe"}),
    "web": ("Web", ".html", {"release": "web_nothreads_release.zip", "debug": "web_nothreads_debug.zip"}),
}
_ALIASES = {"x11": "linux", "linuxbsd": "linux", "win": "windows", "win64": "windows",
            "windows desktop": "windows", "html5": "web", "html": "web"}
MODES = ("release", "debug", "pack")
_DEFAULT_OPTION: dict[str, dict[str, object]] = {
    "linux": {"binary_format/embed_pck": False},
    "windows": {"binary_format/embed_pck": False},
    "web": {"variant/thread_support": False},     # the nothreads templates checked for
}
_ERR = re.compile(r"^(ERROR|SCRIPT ERROR|USER ERROR):")


def platform_key(platform: str) -> str:
    p = platform.strip().lower()
    p = _ALIASES.get(p, p)
    if p not in PLATFORMS:
        raise ValueError(f"unknown platform {platform!r}; supported: {', '.join(PLATFORMS)} "
                         "(Android, iOS and macOS exports are not supported yet)")
    return p


# --- export templates ---------------------------------------------------------------------------

def template_version(binary: str) -> str:
    """The export-template folder name for this binary: '4.8.stable', '4.7.2.stable', '4.5.1.stable'."""
    _, full = engine.engine_version(binary)
    parts = full.split(".")
    for i, part in enumerate(parts):
        if not part.isdigit():
            return ".".join(parts[: i + 1])
    return full


def templates_dir(binary: str) -> Path:
    """Where this Godot binary looks for its export templates (self-contained mode included)."""
    exe = Path(binary).resolve()
    if (exe.parent / "._sc_").exists() or (exe.parent / "_sc_").exists():
        base = exe.parent / "editor_data" / "export_templates"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Godot" / "export_templates"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Godot" / "export_templates"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "godot" / "export_templates"
    return base / template_version(binary)


def missing_templates(binary: str, platform: str, mode: str = "release") -> list[str]:
    if mode == "pack":
        return []
    key = platform_key(platform)
    d = templates_dir(binary)
    name = PLATFORMS[key][2][mode]
    return [] if (d / name).is_file() else [str(d / name)]


def templates_url(binary: str) -> str:
    v = template_version(binary)           # 4.6.stable -> 4.6-stable
    num, status = v.rsplit(".", 1)
    return (f"https://github.com/godotengine/godot/releases/download/{num}-{status}/"
            f"Godot_v{num}-{status}_export_templates.tpz")


def install_templates(binary: str, tpz: str | os.PathLike | None = None, *,
                      download: bool = False, sha512: str | None = None) -> Path:
    """Install Godot's official export templates for this binary, from a .tpz file you have
    or (download=True) from the Godot release on GitHub, checked against that release's
    SHA512-SUMS.txt. Returns the template folder. Existing templates are left alone."""
    dest = templates_dir(binary)
    version = template_version(binary)
    tmp_dl: Path | None = None
    try:
        if tpz is None:
            if not download:
                raise ValueError("give the .tpz file, or download=True to fetch it from the Godot release")
            import urllib.request
            url = templates_url(binary)
            sums_url = url.rsplit("/", 1)[0] + "/SHA512-SUMS.txt"
            with urllib.request.urlopen(sums_url, timeout=60) as r:
                sums = r.read().decode()
            fname = url.rsplit("/", 1)[1]
            want = next((l.split()[0] for l in sums.splitlines() if l.strip().endswith(fname)), None)
            if not want:
                raise ExportFailed(f"{fname} is not listed in {sums_url}")
            sha512 = sha512 or want
            fd, name = tempfile.mkstemp(suffix=".tpz", dir=engine.cache_dir())
            os.close(fd)
            tmp_dl = Path(name)
            with urllib.request.urlopen(url, timeout=60) as r, open(tmp_dl, "wb") as out:
                shutil.copyfileobj(r, out, 1 << 20)
            tpz = tmp_dl
        tpz = Path(tpz)
        if sha512:
            h = hashlib.sha512()
            with open(tpz, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != sha512.lower():
                raise ExportFailed(f"{tpz} does not match the published SHA-512; not installed")
        with zipfile.ZipFile(tpz) as z:
            names = [n for n in z.namelist() if n.startswith("templates/") and not n.endswith("/")]
            if "templates/version.txt" not in names:
                raise ExportFailed(f"{tpz} is not a Godot export template archive")
            got = z.read("templates/version.txt").decode().strip()
            if got != version:
                raise ExportFailed(f"{tpz} holds templates for {got}, but this Godot needs {version}")
            dest.mkdir(parents=True, exist_ok=True)
            for n in names:
                target = dest / n[len("templates/"):]
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(n) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                if target.suffix in (".x86_64", ".x86_32", ".arm64", ".arm32"):
                    target.chmod(0o755)
        return dest
    finally:
        if tmp_dl is not None:
            tmp_dl.unlink(missing_ok=True)


# --- export_presets.cfg ---------------------------------------------------------------------------

@dataclass
class Preset:
    index: int
    name: str
    platform: str                          # Godot's platform name, e.g. "Linux"
    values: dict[str, str] = field(default_factory=dict)    # [preset.N] raw values
    options: dict[str, str] = field(default_factory=dict)   # [preset.N.options] raw values

    @property
    def runnable(self) -> bool:
        return self.values.get("runnable", "false") == "true"


def _cfg_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, (list, tuple)):
        return "PackedStringArray(" + ", ".join(_cfg_value(str(x)) for x in v) + ")"
    raise TypeError(f"export option values are bool, int, float, str or a list of str, not {type(v).__name__}")


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        return raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return raw


_SECTION = re.compile(r"^\[preset\.(\d+)(\.options)?\]\s*$")


class ExportPresets:
    """The project's export_presets.cfg (the file the editor's Export dialog writes)."""

    def __init__(self, project: str | os.PathLike):
        self.project = Path(project).expanduser().resolve()
        self.path = self.project / "export_presets.cfg"

    def _sections(self) -> list[tuple[str, list[str]]]:
        """(header, lines) per section; the text before the first header has header ''."""
        out: list[tuple[str, list[str]]] = [("", [])]
        if self.path.exists():
            for line in self.path.read_text("utf-8").splitlines():
                if line.startswith("[") and line.rstrip().endswith("]"):
                    out.append((line.strip(), []))
                else:
                    out[-1][1].append(line)
        return out

    def list(self) -> list[Preset]:
        presets: dict[int, Preset] = {}
        for header, lines in self._sections():
            m = _SECTION.match(header)
            if not m:
                continue
            i = int(m.group(1))
            p = presets.setdefault(i, Preset(i, "", ""))
            target = p.options if m.group(2) else p.values
            for line in lines:
                if "=" in line and not line.startswith(";"):
                    k, v = line.split("=", 1)
                    target[k.strip()] = v.strip()
            if not m.group(2):
                p.name = _unquote(p.values.get("name", ""))
                p.platform = _unquote(p.values.get("platform", ""))
        return [presets[i] for i in sorted(presets)]

    def get(self, name: str) -> Preset | None:
        return next((p for p in self.list() if p.name == name), None)

    def for_platform(self, platform: str) -> Preset | None:
        godot_name = PLATFORMS[platform_key(platform)][0]
        found = [p for p in self.list() if p.platform == godot_name]
        return next((p for p in found if p.runnable), found[0] if found else None)

    def add(self, name: str, platform: str, *, options: dict[str, object] | None = None,
            runnable: bool = True, export_filter: str = "all_resources", include_filter: str = "",
            exclude_filter: str = "", export_path: str = "", overwrite: bool = False) -> Preset:
        """Add a preset. Options not given keep Godot's defaults for that platform (Godot fills
        them in when it loads the file). An existing preset with that name is replaced only
        with overwrite=True; other presets are kept byte for byte."""
        key = platform_key(platform)
        existing = self.get(name)
        if existing and not overwrite:
            raise FileConflict(f"export preset {name!r} already exists in {self.path}; pass overwrite=True")
        sections = self._sections()
        if existing:
            sections = [(h, l) for h, l in sections
                        if not ((m := _SECTION.match(h)) and int(m.group(1)) == existing.index)]
            index = existing.index
        else:
            index = max((p.index for p in self.list()), default=-1) + 1
        values = {"name": name, "platform": PLATFORMS[key][0], "runnable": runnable,
                  "dedicated_server": False, "custom_features": "", "export_filter": export_filter,
                  "include_filter": include_filter, "exclude_filter": exclude_filter,
                  "export_path": export_path}
        if runnable:     # Godot allows one runnable preset per platform
            for h, body_lines in sections:
                m = _SECTION.match(h)
                if m and not m.group(2):
                    plat = next((_unquote(l.split("=", 1)[1]) for l in body_lines if l.startswith("platform=")), "")
                    if plat == PLATFORMS[key][0]:
                        for j, l in enumerate(body_lines):
                            if l.startswith("runnable="):
                                body_lines[j] = "runnable=false"
        block = [""] + [f"{k}={_cfg_value(v)}" for k, v in values.items()] + [""]
        # Godot logs an error for an empty options section (ConfigFile drops it), so each
        # preset states one option whose default it would pick anyway.
        opts_d = dict(_DEFAULT_OPTION[key])
        opts_d.update(options or {})
        opts = [""] + [f"{k}={_cfg_value(v)}" for k, v in opts_d.items()] + [""]
        sections += [(f"[preset.{index}]", block), (f"[preset.{index}.options]", opts)]
        sections = [sections[0]] + sorted(sections[1:], key=lambda s: _sort_key(s[0]))
        lines: list[str] = []
        for h, body in sections:
            lines += ([h] if h else []) + body
        while lines and not lines[0].strip():
            lines.pop(0)
        out = "\n".join(_collapse_blank(lines)).rstrip("\n") + "\n"
        old = self.path.read_bytes() if self.path.exists() else None
        try:
            self.path.write_text(out, "utf-8")
        except BaseException:
            if old is not None:
                self.path.write_bytes(old)
            raise
        p = self.get(name)
        assert p is not None
        return p


def _sort_key(header: str) -> tuple[int, int]:
    m = _SECTION.match(header)
    return (int(m.group(1)), 1 if m.group(2) else 0) if m else (10**9, 0)


def _collapse_blank(lines: list[str]) -> list[str]:
    out: list[str] = []
    for l in lines:
        if not l.strip() and out and not out[-1].strip():
            continue
        out.append(l)
    return out


def export_presets(project: str | os.PathLike) -> ExportPresets:
    return ExportPresets(project)


# --- export -------------------------------------------------------------------------------------

@dataclass
class ExportResult:
    output: Path
    files: list[Path]
    platform: str
    preset: str
    mode: str
    seconds: float
    preset_created: bool = False
    ran: bool | None = None          # True: the build started and ran headless; None: not run here
    run_output: str = ""
    runner: str = ""                 # "wine" when a Windows build ran under Wine
    warnings: list[str] = field(default_factory=list)
    log: str = ""

    def __str__(self) -> str:
        size = sum(f.stat().st_size for f in self.files if f.exists())
        run = {True: "; it ran headless without errors" + (" (under Wine)" if self.runner else ""),
               False: "; the run FAILED", None: "; not run on this machine"}[self.ran]
        return (f"{self.platform} {self.mode} build from preset {self.preset!r}: "
                f"{len(self.files)} file(s), {size / 1e6:.1f} MB at {self.output}{run}")


def _expected_files(key: str, mode: str, out: Path, embed: bool) -> list[Path]:
    if mode == "pack":
        return [out]
    if key == "web":
        return [out, out.with_suffix(".js"), out.with_suffix(".wasm"), out.with_suffix(".pck")]
    return [out] if embed else [out, out.with_suffix(".pck")]


def export_project(project: str | os.PathLike, platform: str = "linux", output: str | os.PathLike | None = None,
                   *, mode: str = "release", preset: str | None = None,
                   options: dict[str, object] | None = None, overwrite: bool = False,
                   run: bool = True, run_frames: int = 120, allow_missing: bool = False,
                   godot: str | None = None, timeout: float = 900.0) -> ExportResult:
    """Export with Godot's exporter. `preset` names a preset in export_presets.cfg; without it
    the platform's runnable preset is used, and if there is none a default one is added to
    export_presets.cfg (as the editor would) and reported in `preset_created`. `options` are
    written into that new preset ({"binary_format/embed_pck": True}). mode is "release",
    "debug" or "pack" (a .pck/.zip of the project only, no templates needed).

    Refused before Godot runs: missing templates (ExportTemplatesMissing, with the install
    command), references to files that do not exist (allow_missing=True to export anyway), no
    main scene for a runnable build, an output inside the project, an output that exists
    (overwrite=True replaces the build files). After Godot runs, ExportFailed if it exited with
    an error, logged an error, did not write every expected file, or (run=True, Linux build on a
    Linux host, or any pack) the build did not run cleanly headless for `run_frames` frames.

    All or nothing: a refused or failed export leaves export_presets.cfg and any earlier build
    at `output` exactly as they were (the new files are installed only after every check, and
    an install that fails half way puts the old files back). A killed install is recovered with
    restore_interrupted_export (`gdweaver recover`).

    Exports of one project run one at a time, and so do installs into one output folder, also
    across processes: a second export waits up to `timeout` seconds for the first."""
    root = Path(project).expanduser().resolve()
    if not (root / "project.godot").exists():
        raise FileNotFoundError(f"no project.godot in {root}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    key = platform_key(platform)
    binary = engine.find_godot(godot)
    engine.check_engine(binary)

    # A refused or failed export leaves export_presets.cfg as it was: a preset added for this
    # export stays only if the export succeeds.
    # Exports of one project run one at a time: they share export_presets.cfg and Godot's
    # .godot import folder. (Installs into one output folder are serialised too, in _export.)
    with _wait_lock(root, "project", timeout):
        presets = ExportPresets(root)
        presets_before = presets.path.read_bytes() if presets.path.exists() else None
        try:
            return _export(root, key, binary, presets, output, mode, preset, options, overwrite, run,
                           run_frames, allow_missing, timeout)
        except BaseException:
            now = presets.path.read_bytes() if presets.path.exists() else None
            if now != presets_before:
                if presets_before is None:
                    presets.path.unlink(missing_ok=True)
                else:
                    presets.path.write_bytes(presets_before)
            raise


def _export(root: Path, key: str, binary: str, presets: "ExportPresets", output: Any, mode: str,
            preset: str | None, options: dict[str, object] | None, overwrite: bool, run: bool,
            run_frames: int, allow_missing: bool, timeout: float) -> ExportResult:
    from .files import ProjectFiles
    # preset
    created = False
    if preset is not None:
        p = presets.get(preset)
        if p is None:
            have = ", ".join(repr(x.name) for x in presets.list()) or "none"
            raise ExportFailed(f"no export preset named {preset!r} in {presets.path} (have: {have})")
        if p.platform != PLATFORMS[key][0]:
            raise ExportFailed(f"preset {preset!r} is for {p.platform}, not {PLATFORMS[key][0]}")
        if options:
            raise ValueError("options apply only to a preset gdweaver creates; edit the existing "
                             "preset with export_presets(project).add(..., overwrite=True)")
    else:
        p = presets.for_platform(key)
        if p is None:
            p = presets.add(PLATFORMS[key][0], key, options=options)
            created = True
        elif options:
            raise ValueError(f"the project already has a {PLATFORMS[key][0]} preset ({p.name!r}); "
                             "edit it with export_presets(project).add(..., overwrite=True) instead of options=")

    # output
    if output is None:
        output = Path("dist") / key / (_safe_name(root) + (".pck" if mode == "pack" else PLATFORMS[key][1]))
    out = Path(output).expanduser().resolve()
    if out == root or root in out.parents:
        raise ExportFailed(f"the output {out} is inside the project; Godot would pack the build "
                           "into the next export. Choose a folder outside it")
    if mode == "pack" and out.suffix not in (".pck", ".zip"):
        raise ExportFailed(f"a pack export writes .pck or .zip, not {out.name}")
    if mode != "pack" and out.suffix != PLATFORMS[key][1] and key != "linux":
        raise ExportFailed(f"a {PLATFORMS[key][0]} build must end in {PLATFORMS[key][1]}: {out.name}")
    embed = _unquote(p.options.get("binary_format/embed_pck", "false")) == "true"
    existing = [f for f in _expected_files(key, mode, out, embed) if f.exists()]
    if existing and not overwrite:
        raise FileConflict(f"{', '.join(map(str, existing))} already exist(s); pass overwrite=True "
                           "to replace the build")

    # checks Godot would fail late or silently on
    missing = missing_templates(binary, key, mode)
    if missing:
        raise ExportTemplatesMissing(
            f"export templates for Godot {template_version(binary)} are not installed (looked for "
            f"{missing[0]}). Install them with `gdweaver templates --download` or from the editor's "
            f"Export dialog (Manage Export Templates), or pass a .tpz to `gdweaver templates --install`.")
    if not allow_missing:
        broken = ProjectFiles(root).missing()
        if broken:
            raise ExportFailed("references to files that do not exist (pass allow_missing=True to "
                               "export anyway):\n" + "\n".join(
                                   f"  {r.source}:{r.line} -> {r.written_path or r.target}" for r in broken[:30]))
    main = _main_scene(root)
    if mode != "pack" and p.runnable and not main:
        raise ExportFailed("the project has no main scene (application/run/main_scene); a build "
                           "would open an empty window. Set project.settings['application/run/main_scene']")

    engine.run_import(binary, root, timeout=timeout)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Godot writes into a staging folder; the files move next to `output` only after every
    # check passed, so a failed export never leaves a partial build or touches an old one.
    stage = Path(tempfile.mkdtemp(prefix=".gdweaver-export-", dir=out.parent))
    flag = {"release": "--export-release", "debug": "--export-debug", "pack": "--export-pack"}[mode]
    t0 = time.monotonic()
    try:
        staged = stage / out.name
        r = subprocess.run([binary, "--headless", "--path", str(root), flag, p.name, str(staged)],
                           capture_output=True, text=True, timeout=timeout, errors="replace")
        log = (r.stdout or "") + (r.stderr or "")
        errors = _errors(log)
        produced = sorted(f for f in stage.rglob("*") if f.is_file())
        absent = [f.name for f in _expected_files(key, mode, staged, embed) if not f.exists()]
        if r.returncode != 0 or errors or absent:
            why = (f"Godot exited with code {r.returncode}" if r.returncode else
                   "Godot logged errors" if errors else "Godot did not write " + ", ".join(absent))
            raise ExportFailed(f"export of {root.name} ({p.name}, {mode}) failed: {why}\n"
                               + "\n".join(errors[:20] or log.splitlines()[-25:]), log)
        res = ExportResult(staged, produced, key, p.name, mode, 0.0, created, log=log,
                           warnings=[l.strip() for l in log.splitlines() if l.strip().startswith("WARNING:")])
        _check_no_residue(res)
        if run:
            _run_build(binary, res, run_frames, main)
            if res.ran is False:
                raise ExportFailed(f"the exported build did not run cleanly:\n{res.run_output[-3000:]}", log)
        final = [out.parent / f.relative_to(stage) for f in produced]
        with _wait_lock(out.parent, "output folder", timeout):
            for d in _interrupted_installs(out.parent):     # none is in progress: we hold the lock
                import warnings
                from .runtime import GodotWarning
                warnings.warn(f"{d} is left from an export install that was interrupted (killed or "
                              f"crashed): it holds the previous build's files. `gdweaver recover "
                              f"{out.parent} --restore {d.name[len(ASIDE_PREFIX):]}` puts them back "
                              "(--discard deletes them).", GodotWarning, stacklevel=3)
            clash = [f for f in final if f.exists()]
            if clash and not overwrite:
                raise FileConflict(f"{', '.join(map(str, clash))} already exist(s); pass overwrite=True "
                                   "to replace the build")
            _install(produced, final)
        res.output, res.files = out, final
        res.seconds = time.monotonic() - t0
        return res
    finally:
        shutil.rmtree(stage, ignore_errors=True)


ASIDE_PREFIX = ".gdweaver-export-old-"


@contextlib.contextmanager
def _wait_lock(key: Path, what: str, timeout: float) -> Iterator[None]:
    """Hold an OS file lock (in the cache's lock folder) named after the resolved path `key`,
    waiting up to `timeout` seconds for another process to release it. The OS releases it
    when a holder dies, so a killed export never leaves a stale lock."""
    digest = hashlib.sha256(str(key).encode()).hexdigest()[:20]
    d = engine.cache_dir() / "locks"
    d.mkdir(parents=True, exist_ok=True)
    fh = open(d / f"{what.split()[0]}-{digest}.lock", "a+")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ExportFailed(f"waited {timeout:.0f} s for another export to finish with "
                                       f"{what} {key}") from None
                time.sleep(0.1)
        try:
            yield
        finally:
            if sys.platform == "win32":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def _stat_key(f: Path) -> list[int]:
    st = f.stat()
    return [st.st_size, st.st_mtime_ns]


def _install(produced: list[Path], final: list[Path]) -> None:
    """Move the staged build files to their final paths, all or nothing as far as Python can
    see: files they replace are kept aside until every move succeeded, and put back if one
    fails (any exception, KeyboardInterrupt included). This is not crash-atomic: if the process
    is killed or the machine stops mid-install, the output folder can hold a mix of old and new
    files. The old files are then still in the .gdweaver-export-old-* folder next to the
    output, whose manifest.json says where each one belongs; the next export warns about it,
    and restore_interrupted_export (`gdweaver recover --restore`) puts the old build back.
    Callers hold the output folder's lock (see _export), so two installs never interleave."""
    aside = Path(tempfile.mkdtemp(prefix=ASIDE_PREFIX, dir=final[0].parent)) if final else None
    kept: list[tuple[Path, Path]] = []        # (old file aside, its path)
    placed: list[Path] = []
    made: list[Path] = []
    if aside is not None:
        plan = [{"old": str(aside / f"{i}_{dst.name}"), "path": str(dst), "replaced": dst.exists(),
                 "new": _stat_key(src)}       # size and mtime of the new file, kept by os.replace
                for i, (src, dst) in enumerate(zip(produced, final))]
        with open(aside / "manifest.json", "w") as fh:
            json.dump({"about": "gdweaver export install in progress: each 'old' file is the "
                                "previous build's file at 'path'. If this folder is still here, the "
                                "install was interrupted: `gdweaver recover <folder> --restore "
                                f"{aside.name[len(ASIDE_PREFIX):]}` puts the previous build back.",
                       "id": aside.name[len(ASIDE_PREFIX):], "pid": os.getpid(),
                       "time": time.strftime("%Y-%m-%d %H:%M:%S"), "files": plan}, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
    try:
        for i, (src, dst) in enumerate(zip(produced, final)):
            for d in reversed([dst.parent, *dst.parent.parents]):
                if not d.exists():
                    d.mkdir()
                    made.append(d)
            if dst.exists():
                assert aside is not None
                old = aside / f"{i}_{dst.name}"
                os.replace(dst, old)
                kept.append((old, dst))
            os.replace(src, dst)
            placed.append(dst)
    except BaseException as e:
        # every step of the rollback is tried, whatever the others do
        lost = []
        stranded = False                      # an old file is still in the aside folder
        restored = {dst for _, dst in kept}
        for f in placed:
            if f in restored:
                continue                      # the old file is moved back over it below
            try:
                f.unlink(missing_ok=True)
            except OSError as e2:
                lost.append(f"{f} is from the failed build and could not be removed ({e2})")
        for old, dst in kept:
            try:
                os.replace(old, dst)
            except OSError as e2:
                stranded = True
                lost.append(f"{dst} could not be put back ({e2}; the old file is kept as {old})")
        for d in reversed(made):
            try:
                d.rmdir()
            except OSError:
                pass
        if aside is not None and not stranded:
            shutil.rmtree(aside, ignore_errors=True)
        if lost:
            raise ExportFailed(f"installing the build failed ({e}), and the rollback was incomplete: "
                               + "; ".join(lost)) from e
        raise
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


def _interrupted_installs(folder: Path) -> list[Path]:
    """Folders left by an install that was killed before it finished (see _install)."""
    if not folder.is_dir():
        return []
    return sorted(d for d in folder.glob(ASIDE_PREFIX + "*") if (d / "manifest.json").exists())


@dataclass
class InterruptedExport:
    """An export install that was killed half way (see _install): `folder` holds the previous
    build's files that were moved aside, `output` is the build folder they belong in."""
    id: str
    folder: Path
    output: Path
    time: str
    files: list[dict[str, Any]]

    @property
    def kept_old(self) -> list[Path]:
        """Files of the previous build still in the aside folder."""
        return [Path(f["path"]) for f in self.files if Path(f["old"]).exists()]

    def __str__(self) -> str:
        return (f"{self.id}  {self.time or '?'}  {self.output}  ({len(self.kept_old)} old file(s) "
                f"aside of {len(self.files)})")


def interrupted_exports(folder: str | os.PathLike = "dist") -> list[InterruptedExport]:
    """Interrupted export installs in `folder` and the folders under it (an export in progress
    in another process is not listed)."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        return []
    out = []
    for d in sorted(root.rglob(ASIDE_PREFIX + "*")):
        m = d / "manifest.json"
        if not d.is_dir() or not m.exists():
            continue
        try:
            with _wait_lock(d.parent, "output folder", 0):
                pass                          # an install still running holds this lock
        except ExportFailed:
            continue
        try:
            data = json.loads(m.read_text("utf-8"))
        except (OSError, ValueError):
            data = {"files": []}
        out.append(InterruptedExport(d.name[len(ASIDE_PREFIX):], d, d.parent, data.get("time", ""),
                                     list(data.get("files", []))))
    return out


def _find_interrupted(folder: str | os.PathLike, id: str) -> InterruptedExport:
    found = [x for x in interrupted_exports(folder) if x.id == id or x.folder.name == id]
    if not found:
        have = ", ".join(x.id for x in interrupted_exports(folder)) or "none"
        raise ExportFailed(f"no interrupted export {id!r} under {Path(folder).resolve()} (have: {have})")
    if len(found) > 1:
        raise ExportFailed(f"{id!r} names several interrupted exports: "
                           + ", ".join(str(x.folder) for x in found))
    return found[0]


def restore_interrupted_export(folder: str | os.PathLike, id: str, *, force: bool = False) -> list[str]:
    """Put the previous build back after an interrupted install (`gdweaver recover
    --restore`): every old file goes back to its path, files the interrupted build added are
    removed, and the aside folder is deleted. Returns what was done, one line per file.

    Refused (ExportFailed, nothing changed) when a path now holds a file that is neither the
    old build's nor the interrupted build's, as after a later export: force=True replaces it."""
    x = _find_interrupted(folder, id)
    with _wait_lock(x.output, "output folder", 60.0):
        steps: list[tuple[str, Path | None, Path]] = []
        conflicts: list[str] = []
        for f in x.files:
            old, path = Path(f["old"]), Path(f["path"])
            if x.output not in path.parents:
                raise ExportFailed(f"{x.folder / 'manifest.json'} names {path}, outside {x.output}; "
                                   "not touching it")
            new = f.get("new")
            is_new = path.is_file() and new is not None and _stat_key(path) == list(new)
            if old.exists():
                if path.exists() and not is_new:
                    conflicts.append(str(path))
                steps.append(("restore", old, path))
            elif not f.get("replaced") and path.exists():
                if is_new:
                    steps.append(("remove", None, path))
                else:
                    conflicts.append(str(path))
        if conflicts and not force:
            raise ExportFailed("restoring would replace file(s) that are not from the interrupted "
                               "export (a later export?): " + ", ".join(conflicts)
                               + ". Pass force=True (--force) to restore anyway, or discard the "
                               "old build instead")
        done = []
        for kind, src, path in steps:
            if kind == "restore":
                assert src is not None
                os.replace(src, path)
                done.append(f"restored {path}")
            else:
                path.unlink()
                done.append(f"removed {path} (added by the interrupted export)")
        shutil.rmtree(x.folder)
        return done


def discard_interrupted_export(folder: str | os.PathLike, id: str) -> list[Path]:
    """Delete an interrupted install's aside folder, keeping the output folder as it is now
    (`gdweaver recover --discard`). Returns the old files that were deleted."""
    x = _find_interrupted(folder, id)
    with _wait_lock(x.output, "output folder", 60.0):
        gone = x.kept_old
        shutil.rmtree(x.folder)
        return gone


def _safe_name(root: Path) -> str:
    text = (root / "project.godot").read_text("utf-8", "replace")
    m = re.search(r'^config/name="((?:[^"\\]|\\.)*)"', text, re.M)
    name = m.group(1) if m else root.name
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "game"


def _main_scene(root: Path) -> str:
    text = (root / "project.godot").read_text("utf-8", "replace")
    m = re.search(r'^run/main_scene="([^"]*)"', text, re.M)
    return m.group(1) if m else ""


def _errors(log: str) -> list[str]:
    """Godot errors with their detail: the exporter writes the reason on the lines between
    `ERROR: ...:` and the `at:` line (missing templates, invalid options)."""
    lines = log.splitlines()
    out = []
    for i, line in enumerate(lines):
        if _ERR.match(line.strip()):
            d = [line.strip()]
            for nxt in lines[i + 1: i + 30]:
                s = nxt.strip()
                if s.startswith("at:"):
                    d.append(s)
                    break
                if _ERR.match(s) or s.startswith("WARNING:"):
                    break
                if s:
                    d.append(s)
            out.append("\n  ".join(d))
    return out


def _check_no_residue(res: ExportResult) -> None:
    for f in res.files:
        if f.suffix in (".pck", ".zip") or (f.suffix in (".x86_64", ".exe") and len(res.files) == 1):
            data = f.read_bytes()
            for needle in (b"res://.gdweaver", b"gdweaver_bridge", b"GDWEAVER_TOKEN"):
                if needle in data:
                    raise ExportFailed(f"{f.name} contains gdweaver code ({needle.decode()}); "
                                       "the project is not clean", res.log)


def _run_build(binary: str, res: ExportResult, frames: int, main: str) -> None:
    env = dict(os.environ)
    if res.mode == "pack":
        cmd = [binary, "--headless", "--main-pack", str(res.output)]
        if main:
            cmd.append(main)
    elif res.platform == "linux" and sys.platform.startswith("linux") and res.output.suffix in (".x86_64", ""):
        res.output.chmod(res.output.stat().st_mode | 0o111)
        cmd = [str(res.output), "--headless"]
    elif res.platform == "windows":
        with open(res.output, "rb") as fh:
            if fh.read(2) != b"MZ":
                res.ran = False
                res.run_output = f"{res.output.name} is not a Windows executable"
                return
        wine = shutil.which("wine") if not sys.platform.startswith("win") else None
        if sys.platform.startswith("win"):
            cmd = [str(res.output), "--headless"]
        elif wine:
            cmd = [wine, str(res.output), "--headless"]
            env["WINEDEBUG"] = "-all"
            res.runner = "wine"
        else:
            return
    elif res.platform == "web":
        html = res.output.read_text("utf-8", "replace")
        js = res.output.with_suffix(".js").name
        if js not in html:
            res.ran = False
            res.run_output = f"{res.output.name} does not load {js}"
        return
    else:
        return
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd + ["--quit-after", str(int(frames))], capture_output=True, text=True,
                           timeout=600, errors="replace", cwd=cwd, env=env)
    out = (r.stdout or "") + (r.stderr or "")
    res.run_output = out
    res.ran = r.returncode == 0 and not _errors(out)
