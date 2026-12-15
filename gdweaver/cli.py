"""The `gdweaver` command (also `python -m gdweaver`).

    gdweaver doctor                  check Python, Godot, numpy and a real session
    gdweaver new my_game             a starter build script and its generated project
    gdweaver play my_game/game       open the game in a window (stock Godot)
    gdweaver edit my_game/game       open the project in the Godot editor
    gdweaver run my_game/game        run headless for some frames and report errors
    gdweaver import my_game/game     run Godot's import step for new or changed assets
    gdweaver screenshot my_game/game --at 1 3 --out shots
    gdweaver export my_game/game --platform linux --platform web
    gdweaver templates [--download]  export templates for this Godot
    gdweaver deps my_game/game res://player.tscn [--references]   (or --missing, --unused)
    gdweaver mv my_game/game res://player.tscn res://characters/player.tscn
    gdweaver skill --install .claude/skills    the agent skill for coding agents
    gdweaver docs [topic]            the documentation, offline
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, engine
from .errors import GDWeaverError

STARTER = '''"""Builds the Godot project in ./game from Python. Run it again after any change:

    python build.py            # regenerate ./game (rebuilt from scratch every time)
    gdweaver play game         # play it in stock Godot
    gdweaver edit game         # or open it in the editor

The generated folder is an ordinary Godot project: it does not need Python or gdweaver.
"""
import shutil
from pathlib import Path

import gdweaver as gd

HERE = Path(__file__).resolve().parent
GAME = HERE / "game"

PLAYER = """extends CharacterBody3D
@export var speed := 6.0

func _physics_process(delta: float) -> void:
\tvar input := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
\tvelocity.x = input.x * speed
\tvelocity.z = input.y * speed
\tif not is_on_floor():
\t\tvelocity += get_gravity() * delta
\tmove_and_slide()
"""


def build() -> None:
    if GAME.exists():
        shutil.rmtree(GAME)
    with gd.open_project(GAME, create=True, name="{name}") as project:
        root = gd.Node3D(name="Main")
        ground = root.add(gd.StaticBody3D(name="Ground"))
        ground.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(30, 1, 30)), position=(0, -0.5, 0)))
        grass = gd.StandardMaterial3D(albedo_color=gd.Color("#5a8f3c"))
        ground.add(gd.MeshInstance3D(mesh=gd.BoxMesh(size=(30, 1, 30), material=grass), position=(0, -0.5, 0)))

        player = root.add(gd.CharacterBody3D(name="Player", position=(0, 1, 0)))
        player.add(gd.CollisionShape3D(shape=gd.CapsuleShape3D()))
        player.add(gd.MeshInstance3D(mesh=gd.CapsuleMesh()))
        player.script = project.scripts.create("res://player.gd", PLAYER)

        root.add(gd.DirectionalLight3D(name="Sun", rotation_degrees=(-50, 30, 0), shadow_enabled=True))
        root.add(gd.Camera3D(name="Camera", transform=gd.Transform3D(origin=(0, 9, 12)).looking_at((0, 0, 0))))
        root.add(gd.WorldEnvironment(environment=gd.Environment(
            background_mode=gd.Environment.BG_SKY, sky=gd.Sky(sky_material=gd.ProceduralSkyMaterial()))))

        project.new_scene("res://main.tscn", root).save()
        project.settings["application/run/main_scene"] = "res://main.tscn"

        # A play-test inside the session: pressing right moves the player right.
        with project.play() as game:
            game.advance(10, physics=True)
            x0 = game.find("Player").position.x
            game.press("ui_right")
            game.seconds(0.5)
            game.release("ui_right")
            assert game.find("Player").position.x > x0 + 1, "the player should move right"
    print(f"built {{GAME}}")


if __name__ == "__main__":
    build()
'''


def _ok(msg: str) -> None:
    print(f"  ok    {msg}")


def _bad(msg: str, fix: str = "") -> None:
    print(f"  FAIL  {msg}" + (f"\n        fix: {fix}" if fix else ""))


def _warn(msg: str) -> None:
    print(f"  note  {msg}")


def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"gdweaver {__version__} on Python {platform.python_version()}, {platform.system()}")
    failed = 0
    if sys.version_info < (3, 10):
        _bad("Python 3.10 or newer is needed", "use a newer Python")
        failed += 1
    else:
        _ok(f"Python {platform.python_version()}")
    try:
        binary = engine.find_godot(args.godot)
        source = "--godot" if args.godot else ("GODOT_BIN" if os.environ.get("GODOT_BIN") else "PATH")
        _ok(f"Godot binary ({source}): {binary}")
    except GDWeaverError as e:
        _bad(str(e), "download Godot 4.5 to 4.8 (standard, not .NET) from godotengine.org and set "
                     "GODOT_BIN=/path/to/Godot_v4.8-stable_...")
        return 1
    try:
        v, full = engine.check_engine(binary)
        _ok(f"Godot {full} is supported")
    except GDWeaverError as e:
        _bad(str(e), "use a Godot 4.5, 4.6, 4.7 or 4.8 standard build")
        return 1
    try:
        import numpy
        _ok(f"numpy {numpy.__version__} (gdweaver.geometry and numpy packed arrays)")
    except ImportError:
        _warn("numpy is not installed: gdweaver.geometry needs it (pip install numpy)")
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        _warn("no display found: screenshots and `gdweaver play` need one (authoring does not)")
    else:
        _ok("display available (screenshots and windowed play)")
    _ok(f"cache folder: {engine.cache_dir()}")
    from . import export as ex
    gone = [k for k in ex.PLATFORMS if ex.missing_templates(binary, k)]
    if gone:
        _warn(f"export templates missing for {', '.join(gone)}: `gdweaver templates --download` "
              "(only needed for `gdweaver export`)")
    else:
        _ok(f"export templates for {', '.join(ex.PLATFORMS)} ({ex.templates_dir(binary)})")
    if args.quick:
        return failed
    import gdweaver as gd
    t0 = time.monotonic()
    try:
        with tempfile.TemporaryDirectory() as d:
            with gd.open_project(Path(d) / "doctor", create=True, godot=binary) as project:
                root = gd.Node3D(name="Main")
                root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh()))
                project.new_scene("res://main.tscn", root).save()
                project.settings["application/run/main_scene"] = "res://main.tscn"
            r = engine.run_project(Path(d) / "doctor", frames=5, godot=binary)
            if not r.ok:
                raise GDWeaverError("the stock game did not run cleanly:\n" + r.output[-2000:])
        _ok(f"session started, scene saved and run in stock Godot ({time.monotonic() - t0:.1f} s)")
    except Exception as e:  # noqa: BLE001  (report anything, with its type)
        _bad(f"a test session failed: {type(e).__name__}: {e}")
        failed += 1
    print("all good" if not failed else f"{failed} problem(s) found")
    return 1 if failed else 0


def cmd_new(args: argparse.Namespace) -> int:
    d = Path(args.folder).resolve()
    if d.exists() and any(d.iterdir()):
        print(f"{d} is not empty; pick a new folder", file=sys.stderr)
        return 1
    d.mkdir(parents=True, exist_ok=True)
    (d / "build.py").write_text(STARTER.format(name=d.name))
    print(f"created {d / 'build.py'}", flush=True)
    if not args.no_build:
        r = subprocess.run([sys.executable, str(d / "build.py")], cwd=d,
                           env=dict(os.environ, **({"GODOT_BIN": args.godot} if args.godot else {})))
        if r.returncode:
            return r.returncode
        print(f"next: edit {d / 'build.py'}, run it again, then `gdweaver play {d / 'game'}`")
    return 0


def _project(path: str) -> Path:
    p = Path(path).resolve()
    if not (p / "project.godot").exists():
        raise SystemExit(f"no project.godot in {p}")
    return p


def cmd_play(args: argparse.Namespace) -> int:
    binary = engine.find_godot(args.godot)
    engine.check_engine(binary)
    cmd = [binary, "--path", str(_project(args.project))] + ([args.scene] if args.scene else [])
    if args.user_args:
        cmd += ["--", *args.user_args]
    return subprocess.call(cmd)


def cmd_edit(args: argparse.Namespace) -> int:
    binary = engine.find_godot(args.godot)
    engine.check_engine(binary)
    return subprocess.call([binary, "--editor", "--path", str(_project(args.project))])


def cmd_run(args: argparse.Namespace) -> int:
    r = engine.run_project(_project(args.project), scene=args.scene, frames=args.frames, godot=args.godot,
                           user_args=args.user_args or ())
    print(r.output.rstrip())
    if r.errors:
        print(f"\n{len(r.errors)} engine error(s)", file=sys.stderr)
    return 0 if r.ok else 1


def cmd_import(args: argparse.Namespace) -> int:
    rep = engine.run_import(engine.find_godot(args.godot), _project(args.project), force=args.force)
    if not rep.ran:
        print("nothing to import" + ("" if not rep.errors else ":\n" + "\n".join(rep.errors)))
    else:
        print(f"imported in {rep.seconds:.1f} s" + ("" if not rep.errors else ":\n" + "\n".join(rep.errors)))
    return 1 if rep.errors else 0


def cmd_screenshot(args: argparse.Namespace) -> int:
    shots = engine.screenshot(_project(args.project), args.at, args.out, scene=args.scene,
                              resolution=args.resolution, overwrite=args.overwrite, godot=args.godot,
                              user_args=tuple(args.user_args or ()))
    for s in shots:
        print(s)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from .export import export_project
    plats = args.platform or ["linux"]
    if args.output and len(plats) > 1:
        raise SystemExit("--output names one build; leave it out to export several platforms into dist/<platform>/")
    failed = 0
    for plat in plats:
        try:
            r = export_project(_project(args.project), plat, args.output, mode=args.mode, preset=args.preset,
                               overwrite=args.overwrite, run=not args.no_run, allow_missing=args.allow_missing,
                               godot=args.godot)
        except GDWeaverError as e:
            print(f"{plat}: error: {e}", file=sys.stderr)
            failed += 1
            continue
        print(r)
        if r.preset_created:
            print(f"  added the preset {r.preset!r} to export_presets.cfg (edit it in the editor's Export dialog)")
        for w in r.warnings:
            print(f"  {w}")
    return 1 if failed else 0


def cmd_recover(args: argparse.Namespace) -> int:
    from . import export as ex
    if args.restore and args.discard:
        raise SystemExit("give --restore or --discard, not both")
    if args.restore:
        for line in ex.restore_interrupted_export(args.folder, args.restore, force=args.force):
            print(line)
        print("the previous build is back")
        return 0
    if args.discard:
        gone = ex.discard_interrupted_export(args.folder, args.discard)
        print(f"deleted {len(gone)} old file(s); the output folder is kept as it is")
        return 0
    found = ex.interrupted_exports(args.folder)
    for x in found:
        print(x)
    print(f"{len(found)} interrupted export install(s) under {Path(args.folder).resolve()}"
          + ("; restore one with --restore ID, or delete its old files with --discard ID" if found else ""))
    return 1 if found else 0


def cmd_templates(args: argparse.Namespace) -> int:
    from . import export as ex
    binary = engine.find_godot(args.godot)
    engine.check_engine(binary)
    if args.install or args.download:
        d = ex.install_templates(binary, args.install, download=args.download)
        print(f"installed in {d}")
    d = ex.templates_dir(binary)
    print(f"Godot {ex.template_version(binary)} export templates: {d}")
    missing = 0
    for key in ex.PLATFORMS:
        for mode in ("release", "debug"):
            m = ex.missing_templates(binary, key, mode)
            print(f"  {'ok     ' if not m else 'missing'}  {key} {mode}")
            missing += bool(m)
    if missing:
        print(f"install them: gdweaver templates --download   (from {ex.templates_url(binary)})")
    return 1 if missing else 0


def cmd_deps(args: argparse.Namespace) -> int:
    from .files import ProjectFiles
    f = ProjectFiles(_project(args.project), godot=args.godot)
    if args.missing:
        broken = f.missing()
        for r in broken:
            print(f"{r.source}:{r.line}  ->  {r.written_path or r.target}  (missing)")
        print(f"{len(broken)} broken reference(s)")
        return 1 if broken else 0
    if args.unused:
        for p in f.unreferenced():
            print(p)
        return 0
    if not args.path:
        raise SystemExit("give a res:// path, or --missing / --unused")
    if args.references:
        for r in f.references_to(args.path):
            print(f"{r.source}:{r.line}  ({r.kind}{', stale path' if r.stale else ''})")
    else:
        for p in f.dependencies(args.path, recursive=args.recursive):
            print(p)
    return 0


def cmd_mv(args: argparse.Namespace) -> int:
    from .files import ProjectFiles
    rep = ProjectFiles(_project(args.project), godot=args.godot).move(args.src, args.dst, verify=not args.no_verify)
    print(rep)
    for f in rep.rewritten:
        print(f"  updated {f}")
    return 0


def skill_source() -> Path:
    from importlib import resources
    return Path(str(resources.files("gdweaver").joinpath("skill")))


def docs_dir() -> Path:
    from importlib import resources
    return Path(str(resources.files("gdweaver").joinpath("docs")))


def doc_topics() -> dict[str, Path]:
    return {f.stem.lower().replace("_", "-"): f for f in sorted(docs_dir().glob("*.md"))}


def cmd_docs(args: argparse.Namespace) -> int:
    topics = doc_topics()
    if not args.topic:
        print("gdweaver docs <topic>   (shipped with the package; also on GitHub)")
        for name, f in topics.items():
            first = next((l for l in f.read_text("utf-8").splitlines() if l.strip()), "")
            print(f"  {name:<20} {first.lstrip('# ')}")
        print(f"folder: {docs_dir()}")
        return 0
    key = args.topic.lower().removesuffix(".md").replace("_", "-")
    if key not in topics:
        print(f"no topic {args.topic!r}; topics: {', '.join(topics)}", file=sys.stderr)
        return 1
    print(topics[key].read_text("utf-8"))
    return 0


def cmd_skill(args: argparse.Namespace) -> int:
    src = skill_source() / "SKILL.md"
    if not args.install:
        print(src.read_text("utf-8"))
        return 0
    dest = Path(args.install).expanduser().resolve() / "gdweaver"
    target = dest / "SKILL.md"
    new = src.read_bytes()
    if target.exists() and target.read_bytes() != new and not args.overwrite:
        print(f"{target} exists with other content; pass --overwrite to replace it", file=sys.stderr)
        return 1
    dest.mkdir(parents=True, exist_ok=True)
    target.write_bytes(new)
    print(f"installed {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gdweaver", description="Build and run Godot projects from Python.")
    ap.add_argument("--version", action="version", version=f"gdweaver {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name: str, fn, help: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help, description=help)
        p.add_argument("--godot", help="Godot binary (default: GODOT_BIN, then godot/godot4 on PATH)")
        p.set_defaults(fn=fn)
        return p

    p = add("doctor", cmd_doctor, "check that everything is set up, with a real test session")
    p.add_argument("--quick", action="store_true", help="skip the test session")
    p = add("new", cmd_new, "create a starter build.py in a new folder and build it")
    p.add_argument("folder")
    p.add_argument("--no-build", action="store_true", help="only write build.py")
    for name, fn, help in (("play", cmd_play, "play a project in a window with stock Godot"),
                           ("run", cmd_run, "run a project headless and report engine errors")):
        p = add(name, fn, help)
        p.add_argument("project")
        p.add_argument("--scene", help="res:// scene to run instead of the main scene")
        if name == "run":
            p.add_argument("--frames", type=int, default=300)
        p.add_argument("user_args", nargs="*", help="after --: arguments for the game")
    p = add("edit", cmd_edit, "open a project in the Godot editor")
    p.add_argument("project")
    p = add("import", cmd_import, "run Godot's import step for new or changed assets")
    p.add_argument("project")
    p.add_argument("--force", action="store_true")
    p = add("screenshot", cmd_screenshot, "PNG screenshots at game times (needs a display)")
    p.add_argument("project")
    p.add_argument("--at", type=float, nargs="+", required=True, help="game times in seconds")
    p.add_argument("--out", default="screenshots")
    p.add_argument("--scene")
    p.add_argument("--resolution", default="1280x720")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("user_args", nargs="*", help="after --: arguments for the game")
    p = add("export", cmd_export, "export a build with Godot's exporter and check that it runs")
    p.add_argument("project")
    p.add_argument("--platform", action="append", choices=["linux", "windows", "web"],
                   help="repeat for several (default: linux)")
    p.add_argument("--output", help="the build's main file (default: dist/<platform>/<name>.<ext>)")
    p.add_argument("--mode", choices=["release", "debug", "pack"], default="release")
    p.add_argument("--preset", help="an export preset by name (default: the platform's runnable one, "
                                    "added to export_presets.cfg if there is none)")
    p.add_argument("--overwrite", action="store_true", help="replace an existing build")
    p.add_argument("--no-run", action="store_true", help="do not start the build to check it")
    p.add_argument("--allow-missing", action="store_true", help="export despite broken references")
    p = add("recover", cmd_recover, "list export installs that were interrupted, and put the "
                                    "previous build back (--restore) or drop it (--discard)")
    p.add_argument("folder", nargs="?", default="dist", help="the output folder, searched with its "
                                                              "subfolders (default: dist)")
    p.add_argument("--list", action="store_true", help="list them (the default)")
    p.add_argument("--restore", metavar="ID", help="put the previous build back")
    p.add_argument("--discard", metavar="ID", help="delete the previous build's files, keep the folder as it is")
    p.add_argument("--force", action="store_true", help="with --restore: replace files a later export wrote")
    p = add("templates", cmd_templates, "show or install Godot's export templates")
    p.add_argument("--install", metavar="TPZ", help="install from a downloaded .tpz file")
    p.add_argument("--download", action="store_true",
                   help="download the official templates for this Godot (about 1.2 GB, SHA-512 checked)")
    p = add("deps", cmd_deps, "what a file uses, what uses it, broken or unused files")
    p.add_argument("project")
    p.add_argument("path", nargs="?", help="res:// path")
    p.add_argument("--references", action="store_true", help="list what refers to the path")
    p.add_argument("--recursive", action="store_true", help="dependencies of dependencies too")
    p.add_argument("--missing", action="store_true", help="list references to files that do not exist")
    p.add_argument("--unused", action="store_true", help="list files nothing reaches from project.godot")
    p = add("mv", cmd_mv, "move a file or folder and update every reference to it")
    p.add_argument("project")
    p.add_argument("src", help="res:// path")
    p.add_argument("dst", help="res:// path (must not exist)")
    p.add_argument("--no-verify", action="store_true", help="skip loading the affected files in Godot")
    p = add("docs", cmd_docs, "print a documentation page (concepts, cookbook, troubleshooting, ...)")
    p.add_argument("topic", nargs="?", help="leave out to list the topics")
    p = add("skill", cmd_skill, "print the agent skill (SKILL.md), or install it for a coding agent")
    p.add_argument("--install", metavar="DIR",
                   help="skills folder, e.g. .claude/skills (project) or ~/.claude/skills (user); "
                        "writes DIR/gdweaver/SKILL.md")
    p.add_argument("--overwrite", action="store_true")
    args = ap.parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except GDWeaverError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
