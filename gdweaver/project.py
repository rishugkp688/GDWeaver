"""Pythonic authoring API (M1c): projects, scenes, scripts, settings and play-testing.

    import gdweaver as gd

    with gd.open_project("my_game", create=True) as project:
        scene = project.new_scene("res://main.tscn", root=gd.Node3D(name="Main"))
        scene.root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), position=(0, 1, 0)))
        scene.save()

Nothing here hides Godot: classes, properties and methods are Godot's own (generated
from extension_api.json). What this module adds is the session lifecycle, scene
ownership and saving with verification, safe file writes, and play-testing helpers.
"""
from __future__ import annotations

import difflib
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from . import engine, objects, variant
from .errors import (EngineError, FileConflict, GDWeaverError, NodeNotFound, SceneError, SceneNotSafeToEdit,
                     ScriptError, ScriptInUse, SettingsError, UnsavedChanges)
from .files import MoveReport, ProjectFiles
from .objects import GodotObject, ProxyBatch, ProxySession, get_class, helper
from .runtime import launch

PROJECT_TEMPLATE = """; Engine configuration file.
; It's best edited using the editor UI and not directly,
; since the parameters that go here are not all obvious.
;
; Format:
;   [section] ; section goes between []
;   param=value ; assign values to parameters

config_version=5

[application]

config/name={name}
config/features=PackedStringArray("{minor}")
"""


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def create_project(path: str | os.PathLike, name: str | None = None, minor: str | None = None,
                   *, godot: str | None = None) -> Path:
    """Create a new, empty Godot project folder (refuses a non-empty folder). minor is the
    Godot version in config/features ("4.6"); by default that of `godot` (or $GODOT_BIN),
    which Godot would otherwise rewrite on its first save."""
    p = Path(path).resolve()
    if minor is None:
        minor = _engine_minor(godot)
    if (p / "project.godot").exists():
        raise FileConflict(f"{p} already contains a Godot project")
    if p.exists() and any(p.iterdir()):
        raise FileConflict(f"refusing to create a project in the non-empty folder {p}")
    p.mkdir(parents=True, exist_ok=True)
    (p / "project.godot").write_text(PROJECT_TEMPLATE.format(name=_q(name or p.name), minor=minor))
    return p


def open_project(path: str | os.PathLike, *, create: bool = False, name: str | None = None,
                 godot: str | None = None, import_assets: str = "auto", timeout: float = 60.0,
                 user_args: tuple[str, ...] | list[str] = (), render: bool = False,
                 window_size: tuple[int, int] = (640, 360)) -> "Project":
    """A Godot project for authoring. The engine starts when the `with` block is entered
    and stops when it ends, even after an exception.

    create=True makes a new project when the folder is missing or empty. user_args are the
    engine's command-line user arguments (OS.get_cmdline_user_args() in game code).

    render=True runs Godot with its real renderer in a small window (window_size) instead of
    headless: project.renderer() and game.capture() then return pixels. It needs a display
    and a GPU; everything else works the same."""
    p = Path(path).expanduser().resolve()
    if not (p / "project.godot").exists():
        if not create:
            raise FileNotFoundError(f"no project.godot in {p}; pass create=True to make a new project")
        create_project(p, name, godot=godot)
    return Project(p, godot=godot, import_assets=import_assets, timeout=timeout, user_args=user_args,
                   render=render, window_size=window_size)


def _engine_minor(godot: str | None) -> str:
    from . import bindings
    try:
        v, _ = engine.engine_version(engine.find_godot(godot))
        return f"{v[0]}.{v[1]}"
    except GDWeaverError:
        return bindings.active()[1:].replace("_", ".")   # no binary: the bindings in use


class Project:
    _editor = False                 # Editor (gdweaver.editor) runs the bridge inside the editor
    _startup_timeout = 30.0

    def __init__(self, path: Path, godot: str | None = None, import_assets: str = "auto",
                 timeout: float = 60.0, user_args: tuple[str, ...] | list[str] = (),
                 render: bool = False, window_size: tuple[int, int] = (640, 360)):
        self.path = path
        self.render = bool(render)
        self.window_size = (int(window_size[0]), int(window_size[1]))
        self.user_args = _user_args(user_args)
        self._godot = godot
        self._import = import_assets
        self._timeout = timeout
        self._s: ProxySession | None = None
        self._token: Any = None
        self._singletons: dict[str, GodotObject] = {}
        self._scenes: list[Scene] = []                      # editable scenes of this session
        self._saved_res: dict[str, GodotObject] = {}        # path -> resource that owns the file
        self.scripts = Scripts(self)
        self.settings = Settings(self)

    # lifecycle ------------------------------------------------------------------------
    def __enter__(self) -> "Project":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def start(self) -> "Project":
        if self._s is not None and not self._s.closed:
            raise GDWeaverError("this project is already open")
        self._singletons.clear()
        self._scenes.clear()
        self._saved_res.clear()
        self._s = launch(self.path, godot=self._godot, timeout=self._timeout,
                         import_assets=self._import, session_class=ProxySession,
                         user_args=self.user_args, render=self.render, editor=self._editor,
                         window_size=self.window_size,
                         startup_timeout=self._startup_timeout)  # type: ignore[assignment]
        self._token = objects._current.set(self._s)
        return self

    def close(self) -> int | None:
        if self._s is None:
            return None
        if self._token is not None:
            try:
                objects._current.reset(self._token)
            except ValueError:   # closed from another context
                objects._current.set(None)
            self._token = None
        code = self._s.close()
        return code

    def restart(self, *, user_args: tuple[str, ...] | list[str] | None = None,
                discard_unsaved: bool = False) -> "Project":
        """Close and reopen the engine (runs the import step if needed). Needed after
        changing autoloads or adding class_name scripts, which Godot reads at startup.
        Proxies from before the restart belong to the closed session. user_args replaces
        the command-line user arguments (None keeps the current ones).

        Work that exists only in the engine would be lost, so the restart is refused with
        UnsavedChanges when project.unsaved() finds any (a scene never saved or changed since
        its save, a saved .tres changed since, an authored node tree outside any scene, a
        project setting not in project.godot). discard_unsaved=True restarts anyway."""
        if self.scripts._deferred is not None:
            raise GDWeaverError("cannot restart inside `with project.scripts.deferred():` "
                                "(its stand-ins live in this session); restart before or after the block")
        if not discard_unsaved:
            report = self.unsaved()
            if report:
                raise UnsavedChanges("project.restart()", report)
        if user_args is not None:
            self.user_args = _user_args(user_args)
        Project.close(self)       # checked above (Editor.close would check again)
        self._s = None
        self._singletons.clear()
        return self.start()

    def unsaved(self) -> "Unsaved":
        """What exists only in the running engine and a restart or close would lose. Each
        check compares with the file on disk, so a change undone counts as saved:

        - scenes (new_scene, new_inherited_scene, open_scene) never saved, or that re-save
          differently from their file (UIDs, resource ids and unique node ids ignored);
        - resources saved with project.save() as .tres whose re-save now differs;
        - authored node trees (gd.Node3D() ...) with no parent, in no scene, never saved;
        - project settings in memory that project.godot does not have (set through
          project.ProjectSettings directly; project.settings saves every change).

        Not covered: resources never saved, binary .res/.scn files, and changes made by game
        code during play()."""
        s = self.session
        out = Unsaved()
        tracked = set()
        for sc in list(self._scenes):
            if not sc.root.is_valid():
                self._scenes.remove(sc)
                continue
            tracked.add(sc.root._id)
            if sc.read_only:
                continue
            if not sc._opened:
                out.scenes.append(f"{sc.path}: never saved")
                continue
            diff = sc._changes()
            if diff:
                out.scenes.append(f"{sc.path}: {len(diff)} line(s) differ from the file, e.g. {diff[0]!r}")
        o = s._one("orphans")
        out.roots = [str(n) for i, n in zip(o.get("unsaved_root_ids", []), o.get("unsaved_root_names", []))
                     if int(i) not in tracked]
        for path, res in list(self._saved_res.items()):
            if not res.is_valid() or res._path != path:
                del self._saved_res[path]
                continue
            if not path.endswith(".tres"):
                continue
            f = self.abspath(path)
            if not f.exists():
                out.resources.append(f"{path}: the file was deleted")
                continue
            tmp = _run_dir(s) / f"unsaved_{len(out.resources)}_{int(time.time() * 1000)}.tres"
            try:
                b = s.batch()
                b._add({"op": "save", "target": b._enc(res), "path": str(tmp), "allow_outside": True})
                b.commit()
                diff = scene_text_diff(f.read_text(), tmp.read_text())
            finally:
                tmp.unlink(missing_ok=True)
            if diff:
                out.resources.append(f"{path}: {len(diff)} line(s) differ from the file, e.g. {diff[0]!r}")
        cfg = self.path / "project.godot"
        tmp = _run_dir(s) / f"unsaved_{int(time.time() * 1000)}.godot"
        try:
            err = s.call(self.ProjectSettings, "save_custom", str(tmp))
            if err == 0:
                out.settings = _unexpected_settings_changes(cfg.read_text(), tmp.read_text(), [])
        finally:
            tmp.unlink(missing_ok=True)
        return out

    @property
    def session(self) -> ProxySession:
        if self._s is None:
            raise GDWeaverError("the project is not open; use `with gd.open_project(...) as project:`")
        self._s._check_open()
        return self._s

    @property
    def diagnostics(self) -> list[dict]:
        """Engine errors and warnings not attributed to any operation (background noise)."""
        return list(self.session.diagnostics)

    # paths ----------------------------------------------------------------------------------
    def abspath(self, res_path: str) -> Path:
        if not res_path.startswith("res://"):
            raise ValueError(f"expected a res:// path, got {res_path!r}")
        p = (self.path / res_path[len("res://"):]).resolve()
        if p != self.path and self.path not in p.parents:
            raise ValueError(f"{res_path} is outside the project")
        return p

    # objects ------------------------------------------------------------------------------
    def __getattr__(self, name: str) -> Any:
        """Engine singletons: project.Input, project.ProjectSettings, project.OS, ..."""
        if name.startswith("_"):
            raise AttributeError(name)
        from . import bindings
        if name in bindings.metadata()["singletons"]:
            if bindings.metadata()["classes"].get(name, {}).get("api") == "editor":
                get_class(name)        # raises for editor classes outside the bindings
                if self.session.role != "editor":
                    from .errors import EditorOnly
                    raise EditorOnly(f"project.{name} exists only inside the editor; open the project "
                                     "with gd.open_editor(path)")
            if name not in self._singletons:
                obj = self.session.singleton(name)
                cls = get_class(name)
                if not isinstance(obj, cls):
                    # Some singletons are instances of an engine class that ClassDB does not
                    # expose (IP is IPUnix, NavigationServer2D is GodotNavigationServer2D), so
                    # the handle arrives as a plain Object. Give it the singleton's class so its
                    # generated methods resolve. Generated classes add no slots: safe to swap.
                    obj.__class__ = cls
                self._singletons[name] = obj
            return self._singletons[name]
        raise AttributeError(f"Project has no attribute '{name}'")

    @property
    def tree(self) -> GodotObject:
        """The running SceneTree (the bridge runs as the MainLoop)."""
        return self.session._one("tree")

    def batch(self) -> ProxyBatch:
        """`with project.batch():` one round trip for the whole block (see objects.ProxyBatch)."""
        return ProxyBatch(self.session)

    def load(self, path: str, cls: type | None = None, *, cache: str = "") -> Any:
        """ResourceLoader.load. cls checks the type: project.load("res://x.tscn", gd.PackedScene)."""
        self.scripts._refuse_standin(path)
        r = self.session._one("load", path, "", False, cache)
        if cls is not None and not isinstance(r, cls):
            raise TypeError(f"{path} is a {type(r).__name__}, not a {cls.__name__}")
        return r

    def exists(self, path: str) -> bool:
        return bool(self.session.call(self.ResourceLoader, "exists", path))

    def save(self, resource: GodotObject, path: str, *, overwrite: bool = False) -> str:
        """ResourceSaver.save, then reload from disk to check. Refuses to replace another file.

        A resource that belongs to no file yet becomes the saved file's resource, as with the
        editor's Save: scenes saved afterwards reference the file instead of embedding a copy.
        A resource that already belongs to another file (a loaded .tres, an imported model's
        mesh) is written as a copy and keeps its own path. Returns `path`."""
        target = self.abspath(path)
        own = resource._path if isinstance(resource, GodotObject) else ""
        if target.exists() and own != path and not overwrite:
            raise FileConflict(f"{path} already exists; pass overwrite=True to replace it")
        target.parent.mkdir(parents=True, exist_ok=True)
        self.scripts._before_save(path)
        owned = self.session._one("save", resource, path)
        if owned and isinstance(resource, GodotObject):
            object.__setattr__(resource, "_path", owned)
            self._saved_res[path] = resource
        self.scripts._after_save(path)
        return path

    # scenes -------------------------------------------------------------------------------
    def new_scene(self, path: str, root: GodotObject, *, overwrite: bool = False,
                  flatten: bool = False) -> "Scene":
        """A new scene file with `root` as its root, saved by scene.save().

        A root instanced from another scene file is refused: saving it here would make a flat
        copy that no longer follows that file. Use new_inherited_scene() for a scene that
        inherits it, or pass flatten=True for an independent copy."""
        if not path.endswith((".tscn", ".scn")):
            raise SceneError(f"scene paths end in .tscn or .scn: {path}")
        if self.abspath(path).exists() and not overwrite:
            raise FileConflict(f"{path} already exists; open it with project.open_scene() or pass overwrite=True")
        if not isinstance(root, get_class("Node")):
            raise SceneError("a scene root must be a Node")
        source = str(root.scene_file_path or "")
        if source and source != path and not flatten:
            # pack() cannot make an inherited scene from a script: this would be a flat copy
            # of `source` that no longer follows it. Ask which one was meant.
            raise SceneError(
                f"the root is an instance of {source}; saving it as {path} makes a flat copy that "
                f"does not follow later changes to {source}. For an inherited scene use "
                f"project.new_inherited_scene({path!r}, base={source!r}); for an independent copy "
                "pass flatten=True")
        return Scene(self, path, root)

    def new_inherited_scene(self, path: str, base: str, *, name: str | None = None,
                            overwrite: bool = False) -> "Scene":
        """A scene that inherits `base` (the editor's New Inherited Scene). Its root is an
        instance of the base: the file stores only what this scene changes or adds, and later
        edits to the base reach it. Edit scene.root like any scene, then scene.save().

        Godot only makes such a root when it loads a file whose root is an instance, so the
        SDK writes that one-line starting file in its own temporary folder, loads it and
        deletes it; the scene file itself is written by Godot on save."""
        if not path.endswith((".tscn", ".scn")):
            raise SceneError(f"scene paths end in .tscn or .scn: {path}")
        if self.abspath(path).exists() and not overwrite:
            raise FileConflict(f"{path} already exists; open it with project.open_scene() or pass overwrite=True")
        if not self.abspath(base).exists():
            raise FileNotFoundError(base)
        s = self.session
        base_ps = self.load(base, get_class("PackedScene"))   # refuses non-scenes clearly
        if name is None:
            name = str(base_ps.get_state().get_node_name(0))    # the editor keeps the base's name
        if not name or any(c in name for c in '"\\'):
            raise SceneError(f"invalid root name {name!r}")
        stub = _run_dir(s) / f"inherit_{int(time.time() * 1000)}.tscn"
        stub.write_text('[gd_scene format=3]\n\n'
                        f'[ext_resource type="PackedScene" path="{base}" id="1"]\n\n'
                        f'[node name="{name}" instance=ExtResource("1")]\n')
        try:
            ps = self.load(str(stub), get_class("PackedScene"), cache="ignore")
            root = ps.instantiate()
        finally:
            stub.unlink(missing_ok=True)
        root.scene_file_path = path
        return Scene(self, path, root, inherits=base)

    def open_scene(self, path: str, *, read_only: bool = False) -> "Scene":
        """Instantiate a saved scene for editing. First checks that re-saving it with no edits
        reproduces the file (ignoring UIDs and resource ids); otherwise editing it here could
        lose data and SceneNotSafeToEdit is raised (open with read_only=True to inspect)."""
        f = self.abspath(path)
        if not f.exists():
            raise FileNotFoundError(path)
        s = self.session
        ps = self.load(path, get_class("PackedScene"), cache="ignore")
        base_state = ps.get_state().get_base_scene_state()
        inherits = str(base_state.get_path()) if base_state is not None else None
        root = ps.instantiate()
        if not read_only:
            tmp = _run_dir(s) / f"fidelity_{int(time.time() * 1000)}.tscn"
            b = s.batch()
            b._add({"op": "save_scene", "target": b._enc(root), "path": str(tmp), "editable": "error",
                    "allow_outside": True})
            try:
                b.commit()
            except GDWeaverError as e:
                root.free()
                raise SceneNotSafeToEdit(f"{path} cannot be re-saved here without changes: {e}") from e
            diff = scene_text_diff(f.read_text(), tmp.read_text())
            tmp.unlink(missing_ok=True)
            if diff:
                root.free()
                raise SceneNotSafeToEdit(
                    f"{path} changes when re-saved with no edits ({len(diff)} differences, e.g. "
                    f"{diff[0]!r}). Editing scenes like this needs the editor, which v1 does not drive. "
                    f"Open it read-only to inspect: project.open_scene({path!r}, read_only=True)")
        return Scene(self, path, root, opened=True, read_only=read_only, inherits=inherits)

    # play-testing -------------------------------------------------------------------------
    def play(self, scene: str | None = None, *, user_args: tuple[str, ...] | list[str] | None = None,
             discard_unsaved: bool = False) -> "Game":
        """Run a scene inside this session (scripts execute) for gameplay checks.

        user_args are the command-line user arguments game code sees through
        OS.get_cmdline_user_args() (for example ["--autopilot", "--wave=5"]). Godot fixes
        them when the engine starts, and autoloads usually read them in _ready, so arguments
        different from the running engine's restart it first, as project.restart() does:
        objects from before belong to the closed session, and the restart is refused with
        UnsavedChanges while project.unsaved() lists anything (discard_unsaved=True drops it).
        None keeps the current arguments."""
        if user_args is not None and _user_args(user_args) != self.session.user_args:
            if not discard_unsaved:
                report = self.unsaved()
                if report:
                    raise UnsavedChanges("play(user_args=...) restarts the engine and", report)
            self.restart(user_args=user_args, discard_unsaved=True)
        if scene is None:
            scene = str(self.settings.get("application/run/main_scene", ""))
            if not scene:
                raise SceneError("no scene given and application/run/main_scene is not set")
        return Game(self, scene)

    def run(self, scene: str | None = None, frames: int = 300, timeout: float = 120.0, *,
            user_args: tuple[str, ...] | list[str] = (), extra_args: tuple[str, ...] = ()) -> engine.RunResult:
        """Run the project with the stock Godot binary: no bridge and no SDK code involved.
        user_args reach the game as OS.get_cmdline_user_args(); extra_args are engine
        options such as ("--fixed-fps", "60")."""
        return engine.run_project(self.path, scene, frames, godot=self._godot, timeout=timeout,
                                  extra_args=tuple(extra_args), user_args=user_args)

    def screenshot(self, scene: str | None = None, *, at_seconds: float | list[float],
                   out_dir: str | os.PathLike, **kw: Any) -> list[Path]:
        """PNG screenshots of the saved game at the given game times, from the stock binary
        (see engine.screenshot: fixed frame rate, repeatable, needs a display and a GPU).

            project.screenshot("res://main.tscn", at_seconds=[0.5, 3], out_dir="shots")"""
        return engine.screenshot(self.path, at_seconds, out_dir, scene=scene, godot=self._godot, **kw)

    def orphans(self) -> dict:
        return self.session._one("orphans")

    # rendering ----------------------------------------------------------------------------
    def renderer(self, size: tuple[int, int] = (640, 360), *, transparent: bool = False,
                 settle_frames: int = 2) -> Any:
        """An offscreen view inside this session for colour, depth and instance-id captures
        from any camera (see gdweaver.render.Renderer). Needs open_project(..., render=True)."""
        from .render import Renderer
        return Renderer(self, size, transparent=transparent, settle_frames=settle_frames)

    # assets -------------------------------------------------------------------------------
    def import_files(self, *, force: bool = False) -> engine.ImportReport:
        """Run Godot's import step for asset files added or changed while the session is open
        (PNG, EXR, glTF, WAV, fonts, ...), without restarting. Afterwards project.load() returns
        the imported resource. Raises ImportFailed with Godot's messages if an asset fails."""
        self.session  # the project must be open
        rep = engine.run_import(engine.find_godot(self._godot), self.path, strict=True, force=force)
        if rep.ran:
            self._register_uids()
        return rep

    def _register_uids(self) -> int:
        """Tell the session about UIDs written by another process (the import step): .import
        files' [remap] uid and .uid files. Returns how many it did not know."""
        pairs = []
        for f in self.path.rglob("*.import"):
            if ".godot" in f.relative_to(self.path).parts:
                continue
            m = re.search(r'^uid="(uid://[a-z0-9]+)"', f.read_text(errors="replace"), re.M)
            if m:
                pairs.append([m.group(1), "res://" + f.relative_to(self.path).with_suffix("").as_posix()])
        for f in self.path.rglob("*.uid"):
            if ".godot" in f.relative_to(self.path).parts:
                continue
            text = f.read_text(errors="replace").strip()
            if text.startswith("uid://"):
                pairs.append([text, "res://" + f.relative_to(self.path).with_suffix("").as_posix()])
        if not pairs:
            return 0
        b = self.session.batch()
        ref = b._add({"op": "register_uids", "uids": pairs})
        b.commit()
        return int(ref.value)

    def save_image(self, image: Any, path: str, *, overwrite: bool = False) -> GodotObject:
        """Write an image file into the project, import it and return the imported Texture2D.

        image: a gd.Image or a numpy array (see gdweaver.geometry.image). The extension picks
        the format: .png (8-bit), .exr (float data such as heightmaps), .webp or .jpg. Unlike an
        embedded ImageTexture, the result is an ordinary imported asset, which the editor
        re-saves unchanged."""
        writers = {"png": "save_png", "exr": "save_exr", "webp": "save_webp", "jpg": "save_jpg",
                   "jpeg": "save_jpg"}
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        if ext not in writers:
            raise ValueError(f"save_image: {path} needs one of the extensions .{', .'.join(writers)}")
        if not objects.is_godot_instance(image, "Image"):
            from .geometry import image as to_image
            image = to_image(image)
        target = self.abspath(path)
        if target.exists() and not overwrite:
            raise FileConflict(f"{path} already exists; pass overwrite=True to replace it")
        target.parent.mkdir(parents=True, exist_ok=True)
        err = getattr(image, writers[ext])(str(target))
        if err != 0 or not target.exists():
            raise GDWeaverError(f"Image.{writers[ext]}({path}) failed with error {err}")
        self.import_files()
        return self.load(path, cache="replace")


    # files and export -----------------------------------------------------------------------
    @property
    def files(self) -> "SessionFiles":
        """The project's reference graph (dependencies, references_to, missing, move); see
        gdweaver.files. Queries read the files on disk, so save first what they should see."""
        return SessionFiles(self)

    def export(self, platform: str = "linux", output: str | os.PathLike | None = None,
               **kwargs: Any) -> Any:
        """Export a build with Godot's exporter (see gdweaver.export.export_project for the
        arguments and checks). Godot exports the files on disk, so this is refused with
        UnsavedChanges while project.unsaved() reports work the build would not contain."""
        self.session
        report = self.unsaved()
        if report:
            raise UnsavedChanges("project.export()", report)
        from .export import export_project
        kwargs.setdefault("godot", self._godot)
        return export_project(self.path, platform, output, **kwargs)


class SessionFiles(ProjectFiles):
    """project.files: ProjectFiles for an open project. A move closes the engine, moves the
    files and starts the engine again (its caches hold the old paths): proxies from before the
    move belong to the closed session, as after project.restart()."""

    def __init__(self, project: Project):
        super().__init__(project.path, godot=project._godot)
        self._project = project

    def move(self, src: str, dst: str, **kwargs: Any) -> MoveReport:
        p = self._project
        p.session
        if p.scripts._deferred is not None:
            raise GDWeaverError("cannot move files inside `with project.scripts.deferred():`")
        report = p.unsaved()
        if report:
            raise UnsavedChanges("project.files.move()", report)
        p.close()
        p._s = None
        p._singletons.clear()
        try:
            return super().move(src, dst, **kwargs)
        finally:
            p.start()


def _run_dir(s: ProxySession) -> Path:
    """The session's temporary folder (outside the project; removed when it closes)."""
    if s.run_dir is None:
        raise GDWeaverError("this session has no temporary folder")
    return s.run_dir


def _user_args(args: Any) -> tuple[str, ...]:
    if isinstance(args, str):
        raise TypeError("user_args is a list of arguments, e.g. ['--autopilot', '--wave=5'], not one string")
    return tuple(str(a) for a in args)


_ID_RE = re.compile(r'\b(ExtResource|SubResource)\("([^"]+)"\)')


def normalize_scene_text(text: str) -> list[str]:
    """Scene text without what Godot regenerates on every save: UIDs, resource ids, unique
    node ids and load_steps."""
    ids: dict[str, str] = {}
    out = []
    for line in text.splitlines():
        line = re.sub(r' uid="uid://[a-z0-9]+"', "", line)
        line = re.sub(r" load_steps=\d+", "", line)
        line = re.sub(r" unique_id=\d+", "", line)
        m = re.match(r'^\[(ext_resource|sub_resource) (.*)id="([^"]+)"\]$', line)
        if m:
            ids.setdefault(m.group(3), f"{m.group(1)}#{len(ids)}")
            line = f'[{m.group(1)} {m.group(2)}id="{ids[m.group(3)]}"]'
        line = _ID_RE.sub(lambda mm: f'{mm.group(1)}("{ids.get(mm.group(2), mm.group(2))}")', line)
        if line.strip():
            out.append(line.rstrip())
    return out


def scene_text_diff(a: str, b: str) -> list[str]:
    return [l for l in difflib.unified_diff(normalize_scene_text(a), normalize_scene_text(b), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]


@dataclass
class Unsaved:
    """project.unsaved(): work that exists only in the running engine. False when empty."""
    scenes: list[str] = field(default_factory=list)      # "res://x.tscn: never saved", ...
    resources: list[str] = field(default_factory=list)   # saved .tres files changed since
    roots: list[str] = field(default_factory=list)       # names of authored trees in no scene
    settings: list[str] = field(default_factory=list)    # project.godot lines that would change

    def __bool__(self) -> bool:
        return bool(self.scenes or self.resources or self.roots or self.settings)

    def __str__(self) -> str:
        if not self:
            return "nothing unsaved"
        lines = [f"  scene {x}" for x in self.scenes] + [f"  resource {x}" for x in self.resources]
        if self.roots:
            lines.append(f"  {len(self.roots)} authored node tree(s) in no scene, never saved: "
                         + ", ".join(self.roots[:8]) + (" ..." if len(self.roots) > 8 else ""))
        if self.settings:
            lines.append("  project settings not in project.godot: " + ", ".join(self.settings[:6])
                         + (" ..." if len(self.settings) > 6 else ""))
        return "\n".join(lines)


class Scene:
    def __init__(self, project: Project, path: str, root: GodotObject, opened: bool = False,
                 read_only: bool = False, inherits: str | None = None):
        self.project = project
        self.path = path
        self.root = root
        self.read_only = read_only
        self.inherits = inherits      # the base scene's path, for an inherited scene
        self._opened = opened
        self.backup: Path | None = None
        project._scenes.append(self)

    def save(self, *, editable_instances: str = "auto") -> str:
        """Set owners, pack, save and reload to verify the file matches the tree.

        editable_instances: "auto" turns on Editable Children for an instanced sub-scene
        whose original nodes were changed (with a GodotWarning), "error" refuses instead.
        Removing original nodes of an instance is always refused."""
        if self.read_only:
            raise SceneError(f"{self.path} was opened read-only")
        f = self.project.abspath(self.path)
        if self._opened and f.exists() and self.backup is None:
            d = engine.cache_dir() / "backups" / f"{int(time.time())}-{os.getpid()}"
            d.mkdir(parents=True, exist_ok=True)
            self.backup = d / f.name
            shutil.copy2(f, self.backup)
        f.parent.mkdir(parents=True, exist_ok=True)
        self.project.scripts._before_save(self.path)
        s = self.project.session
        b = s.batch()
        ref = b._add({"op": "save_scene", "target": b._enc(self.root), "path": self.path,
                      "editable": editable_instances, "inherits": self.inherits or ""})
        b.commit()
        r = ref.value
        self._opened = True
        self.project.scripts._after_save(self.path)
        return r

    def _changes(self) -> list[str]:
        """Lines a save now would change in the file (empty when the tree matches it)."""
        s = self.project.session
        tmp = _run_dir(s) / f"dirty_{int(time.time() * 1000)}.tscn"
        b = s.batch()
        b._add({"op": "save_scene", "target": b._enc(self.root), "path": str(tmp), "editable": "error",
                "allow_outside": True, "track": False})
        try:
            b.commit()
            return scene_text_diff(self.project.abspath(self.path).read_text(), tmp.read_text())
        except GDWeaverError as e:
            return [f"cannot be saved as it is: {str(e).splitlines()[0]}"]
        finally:
            tmp.unlink(missing_ok=True)

    def free(self) -> None:
        """Free the authored tree (the file on disk is not touched)."""
        self.root.free()
        if self in self.project._scenes:
            self.project._scenes.remove(self)

    def __repr__(self) -> str:
        return f"<Scene {self.path}{' read-only' if self.read_only else ''}>"


_TEXT_RESOURCES = (".tscn", ".tres", ".gd", ".gdshader", ".godot", ".cfg")
_BINARY_RESOURCES = (".scn", ".res")


def _files_referencing(project: Path, res_path: str) -> list[str]:
    """res:// paths of project files that mention res_path (scenes, resources and scripts
    that use, preload or extend it). Godot's own .godot folder is skipped."""
    needle = f'"{res_path}"'.encode()
    out = []
    for f in project.rglob("*"):
        rel = f.relative_to(project)
        if rel.parts[0] in (".godot", ".gdweaver") or not f.is_file():
            continue
        if f.suffix not in _TEXT_RESOURCES + _BINARY_RESOURCES or "res://" + rel.as_posix() == res_path:
            continue
        data = f.read_bytes()
        if (needle in data or f'"*{res_path}"'.encode() in data          # an autoload
                or (f.suffix in _BINARY_RESOURCES and res_path.encode() in data)):
            out.append("res://" + rel.as_posix())
    return sorted(out)


_MISSING_PRELOAD = re.compile(r'Preload file "(res://[^"]+)" does not exist')


def _missing_preloads(errors: list[dict]) -> list[str]:
    out = []
    for e in errors:
        m = _MISSING_PRELOAD.search(str(e.get("message", "")))
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


class Scripts:
    """project.scripts.create(path, source): compile in this project first, then write."""

    def __init__(self, project: Project):
        self.p = project
        self._deferred: "DeferredScripts | None" = None

    def deferred(self) -> "DeferredScripts":
        """`with project.scripts.deferred():` lets scripts preload scenes and resources that
        are saved later in the same block, so a build need not be ordered by hand.

        Inside the block, a script whose only problem is a preload of a res:// file that does
        not exist yet still compiles: an empty in-memory stand-in (a PackedScene for
        .tscn/.scn, a plain Resource otherwise) takes the missing path in Godot's cache.
        Nothing is written for it. When the real file is saved (scene.save() or
        project.save()) the stand-in is dropped and the waiting scripts recompile against the
        real file. When the block ends, every stand-in must have been replaced by a saved
        file; otherwise ScriptError names the missing files and the scripts that preload them.

        Until its preloads are saved, such a script's constant holds the empty stand-in: do
        not call script code that uses the constant before then. A preload of another .gd
        script is not stood in: create that script first."""
        return DeferredScripts(self)

    def _refuse_standin(self, path: str) -> None:
        d = self._deferred
        if d is not None and path in d.standins:
            raise FileNotFoundError(
                f"{path} is not saved yet: deferred scripts preload it ({', '.join(d.waiting[path])}). "
                "Save it first; until then it is only an empty stand-in.")

    def _before_save(self, path: str) -> None:
        d = self._deferred
        if d is not None and path in d.standins:
            # Drop the stand-in from Godot's cache so the saved file is what loads from now on.
            self.p.session.set(d.standins.pop(path), "resource_path", "")
            d.saving.add(path)

    def _after_save(self, path: str) -> None:
        d = self._deferred
        if d is None or path not in d.saving:
            return
        d.saving.discard(path)
        for spath in d.waiting.pop(path, []):
            if any(spath in w for w in d.waiting.values()):
                continue   # still waits on another stand-in; recompiled when that is saved
            self._recompile(spath, d.scripts[spath])

    def validate(self, source: str) -> dict:
        return self.p.session._one("validate_script", source)

    def create(self, path: str, source: str, *, overwrite: bool = False) -> GodotObject:
        if not path.endswith(".gd"):
            raise ValueError(f"GDScript paths end in .gd: {path}")
        target = self.p.abspath(path)
        if target.exists() and target.read_text() != source and not overwrite:
            raise FileConflict(f"{path} exists with different content; pass overwrite=True to replace it")
        v = self.validate(source)
        d = self._deferred
        stood_in: list[str] = []
        if not v["ok"] and d is not None:
            missing = [m for m in _missing_preloads(v["errors"])
                       if not m.endswith(".gd") and not self.p.abspath(m).exists()]
            if missing:
                for m in missing:
                    d.stand_in(m)
                stood_in = missing
                v = self.validate(source)
        if not v["ok"]:
            raise ScriptError(path, v["errors"] or [{"line": 0, "message": v["error"]}],
                              deferred=d is not None)
        previous = target.read_bytes() if target.exists() else None
        if previous is not None and previous.decode("utf-8", "replace") != source:
            self._refuse_base_change(path, str(v.get("base", "")))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".sdk-tmp")
        tmp.write_text(source)
        os.replace(tmp, target)
        script = None
        try:
            script = self.p.load(path, cache="replace")
            # A script already in Godot's cache keeps its old source and compiled state:
            # give it the new source and recompile it.
            self.p.session.set(script, "source_code", source)
            self._recompile(path, script)
        except BaseException:
            self._restore_script(path, target, previous, script)
            raise
        if d is not None:
            d.scripts[path] = script
            for m in stood_in:
                if path not in d.waiting.setdefault(m, []):
                    d.waiting[m].append(path)
        return script

    def _refuse_base_change(self, path: str, new_base: str) -> None:
        """An overwrite that changes `extends` to a class the users of the script are not
        (Node3D -> Control) detaches it from live nodes and breaks saved scenes in stock
        Godot. Refuse it while anything uses the script."""
        s = self.p.session
        try:
            old = self.p.load(path)
            old_base = str(s.call(old, "get_instance_base_type"))
        except GDWeaverError:
            return                       # the old file does not load: nothing can be using it
        if not new_base or not old_base or new_base == old_base:
            return
        if s.call(self.p.ClassDB, "is_parent_class", old_base, new_base):
            return                       # every user of the old base is also a new_base
        b = s.batch()
        ref = b._add({"op": "script_users", "path": path})
        b.commit()
        live = list(ref.value)
        files = _files_referencing(self.p.path, path)
        if not live and not files:
            return
        what = []
        if live:
            what.append(f"{len(live)} live object(s) ({', '.join(map(str, live[:4]))}{' ...' if len(live) > 4 else ''})")
        if files:
            what.append(f"{len(files)} file(s) ({', '.join(files[:4])}{' ...' if len(files) > 4 else ''})")
        raise ScriptInUse(
            f"refusing to overwrite {path}: it extends {old_base}, the new source extends {new_base}, "
            f"and {' and '.join(what)} use it. Godot would detach it from those {old_base} nodes, and "
            "saved scenes would fail to load in stock Godot. Nothing was written. Keep the "
            f"`extends` compatible ({new_base} must be {old_base} or one of its base classes), "
            "or save the new script under another path.")

    def _restore_script(self, path: str, target: Path, previous: bytes | None,
                        script: GodotObject | None) -> None:
        """A write that failed after the file changed: put the old bytes back, and give the
        cached script its old source so live nodes keep working."""
        if previous is None:
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(previous)
        s = self.p.session
        if script is None or previous is None or s.closed or s.dead:
            return
        try:
            s.set(script, "source_code", previous.decode("utf-8", "replace"))
            s.call(script, "reload", True)
        except GDWeaverError:
            pass                         # the original error is the one to report
        finally:
            s._forget_all_scripts()

    def _recompile(self, path: str, script: GodotObject) -> None:
        s = self.p.session
        try:
            err = s.call(script, "reload", True)
        except GDWeaverError as e:
            raise ScriptError(path, [{"line": 0, "message": str(e)}]) from e
        finally:
            s._forget_all_scripts()
        if err != 0:
            raise ScriptError(path, [{"line": 0, "message": f"reload failed with error {err}"}])


class DeferredScripts:
    """The `with project.scripts.deferred():` block (see Scripts.deferred)."""

    def __init__(self, scripts: Scripts):
        self.s = scripts
        self.standins: dict[str, GodotObject] = {}     # missing path -> in-memory stand-in
        self.waiting: dict[str, list[str]] = {}        # missing path -> scripts preloading it
        self.scripts: dict[str, GodotObject] = {}      # script path -> Script, made in the block
        self.saving: set[str] = set()

    def __enter__(self) -> "DeferredScripts":
        if self.s._deferred is not None:
            raise GDWeaverError("project.scripts.deferred() blocks do not nest")
        self.s._deferred = self
        return self

    def stand_in(self, path: str) -> None:
        if path in self.standins:
            return
        cls = get_class("PackedScene" if path.endswith((".tscn", ".scn")) else "Resource")
        s = self.s.p.session
        with ProxyBatch(s):
            obj = cls()
            s._op("call", obj, "take_over_path", path)
        self.standins[path] = obj

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.s._deferred = None
        p = self.s.p
        s = p._s
        unsaved = dict(self.waiting)
        if s is not None and not s.closed and not s.dead:
            for obj in self.standins.values():
                s.set(obj, "resource_path", "")
        self.standins.clear()
        if exc_type is not None or not unsaved:
            return
        lines = [{"line": 0, "message": f'{", ".join(us)} preload{"s" * (len(us) == 1)} "{m}", '
                                        "which was not saved before the deferred block ended"}
                 for m, us in unsaved.items()]
        users = sorted({u for us in unsaved.values() for u in us})
        raise ScriptError(", ".join(users), lines, written=True)


class Settings:
    """project.settings["application/run/main_scene"] = "res://main.tscn"

    Each assignment sets the value, saves project.godot and checks that only the edited
    setting changed (plus the header comment and config/features, which Godot itself adds
    on its first save). Anything else changing restores the file and raises SettingsError."""

    def __init__(self, project: Project):
        self.p = project

    @property
    def _ps(self) -> GodotObject:
        return self.p.ProjectSettings

    def __contains__(self, key: str) -> bool:
        return bool(self.p.session.call(self._ps, "has_setting", key))

    def __getitem__(self, key: str) -> Any:
        if key not in self:
            names = [str(d["name"]) for d in self.p.session.call(self._ps, "get_property_list")]
            m = difflib.get_close_matches(key, names, n=1)
            raise KeyError(f"no project setting {key!r}" + (f"; did you mean {m[0]!r}?" if m else ""))
        return self.p.session.call(self._ps, "get_setting", key)

    def get(self, key: str, default: Any = None) -> Any:
        return self[key] if key in self else default

    def __setitem__(self, key: str, value: Any) -> None:
        self._write({key: value})

    def update(self, values: dict[str, Any]) -> None:
        """Set several settings with one save of project.godot."""
        self._write(dict(values))

    def __delitem__(self, key: str) -> None:
        if key not in self:
            raise KeyError(key)
        self._write({key: None})

    def input_actions(self, actions: dict[str, Any], *, deadzone: float = 0.5) -> None:
        """Define input actions in one save, from short names:

            project.settings.input_actions({
                "jump": ["Space", "W", "joy:0"],
                "fire": ["mouse:left", "Ctrl"],
                "steer_left": ["A", "Left", "axis:0-"],
            })

        A name is a key ("A", "Space", "Left", "F1", "Ctrl", "Escape": any gd.KEY_* name, matched
        by physical position like the editor's default), "mouse:left|right|middle|wheel_up|
        wheel_down", "joy:<button index>" or "axis:<axis index>+|-". InputEvent objects are
        used as they are. Play sessions see the new actions immediately."""
        values = {}
        for name, events in actions.items():
            if isinstance(events, (str, GodotObject)):
                events = [events]
            values[f"input/{name}"] = {"deadzone": float(deadzone), "events": [_input_event(e) for e in events]}
        self._write(values)

    def _write(self, values: dict[str, Any]) -> None:
        s = self.p.session
        f = self.p.path / "project.godot"
        before = f.read_text()
        with self.p.batch():
            had = {k: s._op("call", self._ps, "has_setting", k) for k in values}
            old = {k: s._op("call", self._ps, "get_setting", k) for k in values}
        try:
            with self.p.batch():
                for k, v in values.items():
                    s._op("call", self._ps, "set_setting", k, v)
            try:
                err = s.call(self._ps, "save")
            except EngineError as e:          # Godot logs the failure (read-only file, full disk)
                self._rollback(values, had, old, f, before)
                raise SettingsError(f"saving project.godot failed: {str(e).splitlines()[0]}; the file and "
                                    "the values in the engine were restored") from e
            after = f.read_text()
            bad = _unexpected_settings_changes(before, after, list(values))
        except SettingsError:
            raise
        except BaseException:
            self._rollback(values, had, old, f, before)
            raise
        if err != 0 or bad:
            self._rollback(values, had, old, f, before)
            raise SettingsError(f"saving project.godot {'failed (error %d)' % err if err else 'changed more than the edited settings'}"
                                f"; the file and the values in the engine were restored. Unexpected changes: {bad[:5]}")
        if any(k.startswith("autoload/") for k in values):
            import warnings
            from .runtime import GodotWarning
            warnings.warn(GodotWarning("autoload changes take effect after project.restart() "
                                       "(Godot creates autoloads at startup)"), stacklevel=3)
        if any(k.startswith("input/") for k in values):
            # InputMap reads actions at startup; reload so play-tests see new actions now.
            s.call(self.p.InputMap, "load_from_project_settings")

    def _rollback(self, values: dict[str, Any], had: dict[str, Any], old: dict[str, Any],
                  f: Path, before: str) -> None:
        """Put back project.godot and the engine's in-memory values. Without the second, the
        refused values stay in ProjectSettings: play sessions see them, and the next save
        writes them (or fails on them)."""
        if f.read_text() != before:
            f.write_text(before)
        s = self.p.session
        if s.closed or s.dead:
            return
        with self.p.batch():
            for k in values:
                s._op("call", self._ps, "set_setting", k, old[k].value if had[k].value else None)

_KEY_ALIASES = {"ctrl": "CTRL", "control": "CTRL", "esc": "ESCAPE", "return": "ENTER", "del": "DELETE",
                "pgup": "PAGEUP", "pgdn": "PAGEDOWN", "up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT"}
_MOUSE = {"left": 1, "right": 2, "middle": 3, "wheel_up": 4, "wheel_down": 5}


def _input_event(spec: Any) -> Any:
    if isinstance(spec, GodotObject):
        return spec
    if not isinstance(spec, str) or not spec:
        raise ValueError(f"input event must be a name such as 'Space' or an InputEvent, got {spec!r}")
    kind, _, arg = spec.partition(":")
    if arg and kind == "mouse":
        if arg not in _MOUSE:
            raise ValueError(f"unknown mouse button {arg!r}; use one of {', '.join(_MOUSE)}")
        return get_class("InputEventMouseButton")(button_index=_MOUSE[arg])
    if arg and kind == "joy":
        return get_class("InputEventJoypadButton")(button_index=int(arg))
    if arg and kind == "axis":
        if arg[-1:] not in "+-" or not arg[:-1].isdigit():
            raise ValueError(f"axis events look like 'axis:0+' or 'axis:1-', got {spec!r}")
        return get_class("InputEventJoypadMotion")(axis=int(arg[:-1]), axis_value=1.0 if arg[-1] == "+" else -1.0)
    name = _KEY_ALIASES.get(spec.lower(), spec.upper())
    try:
        code = objects.global_constant("KEY_" + name)
    except AttributeError:
        enum: Any = objects._global_enums().get("Key")
        keys = [k[4:] for k in enum.__members__] if enum is not None else []
        m = difflib.get_close_matches(name, keys, n=1)
        raise ValueError(f"unknown key {spec!r}" + (f"; did you mean {m[0].title()!r}?" if m else "")) from None
    return get_class("InputEventKey")(physical_keycode=int(code))


_KEY_LINE = re.compile(r"^([A-Za-z0-9_./\-]+)=")


def _cfg_owner(lines: list[str]) -> list[tuple[str, str]]:
    """(section, key) owning each line of a project.godot text."""
    sec, key = "", ""
    out = []
    for line in lines:
        m = re.match(r"^\[([^\]]+)\]\s*$", line)
        if m:
            sec, key = m.group(1), ""
            out.append((sec, "[section]"))
            continue
        m = _KEY_LINE.match(line)
        if m:
            key = m.group(1)
        elif not line.strip() or line.startswith(";"):
            out.append((sec, "[blank]"))
            continue
        out.append((sec, key))
    return out


def _unexpected_settings_changes(before: str, after: str, keys: list[str]) -> list[str]:
    allowed = {("application", "config/features")}
    for k in keys:
        sec, _, rest = k.partition("/")
        allowed.add((sec, rest))
    bl, al = before.splitlines(), after.splitlines()
    bo, ao = _cfg_owner(bl), _cfg_owner(al)
    bad = []
    sm = difflib.SequenceMatcher(a=bl, b=al, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        for i in range(i1, i2):
            if bo[i][1] not in ("[blank]", "[section]") and bo[i] not in allowed:
                bad.append("-" + bl[i])
        for j in range(j1, j2):
            if ao[j][1] not in ("[blank]", "[section]") and ao[j] not in allowed:
                bad.append("+" + al[j])
    return bad


class Game:
    """`with project.play("res://main.tscn") as game:` runs the scene in this session.

    Engine errors logged while frames advance (script errors, failed physics calls) raise
    EngineError instead of passing silently."""

    def __init__(self, project: Project, scene: str):
        self.p = project
        self.scene_path = scene
        self._pressed: set[str] = set()

    def __enter__(self) -> "Game":
        s = self.p.session
        tree = self.p.tree
        err = s.call(tree, "change_scene_to_file", scene_path := self.scene_path)
        if err != 0:
            raise SceneError(f"change_scene_to_file({scene_path!r}) failed with error {err}")
        for _ in range(10):
            s._one("wait_frames", 1, False, True)
            if s.get(tree, "current_scene") is not None:
                break
        else:
            raise SceneError(f"{scene_path} did not become the current scene")
        return self

    def __exit__(self, *exc: Any) -> None:
        s = self.p.session
        if s.closed or s.dead:
            return
        for a in list(self._pressed):
            self.release(a)
        s.call(self.p.tree, "unload_current_scene")
        s._one("wait_frames", 2)

    @property
    def tree(self) -> GodotObject:
        return self.p.tree

    @property
    def root(self) -> GodotObject:
        return self.p.session.get(self.p.tree, "root")

    @property
    def scene(self) -> GodotObject:
        """The current scene (changes when game code switches scenes)."""
        return self.p.session.get(self.p.tree, "current_scene")

    def advance(self, frames: int = 1, *, physics: bool = False) -> None:
        self.p.session._one("wait_frames", frames, physics, True)

    def seconds(self, t: float) -> None:
        """Advance roughly t seconds of game time (at the physics tick rate)."""
        ticks = int(self.p.session.get(self.p.Engine, "physics_ticks_per_second"))
        self.advance(max(1, int(round(t * ticks))), physics=True)

    def wait_for(self, obj: GodotObject, signal: str, timeout_frames: int = 600) -> list:
        """Advance until `obj` emits `signal`; returns its arguments."""
        return self.p.session._one("await_signal", obj, signal, timeout_frames, True)

    def wait_for_navigation(self, max_frames: int = 120) -> int:
        """Advance physics frames until every navigation map (2D and 3D) has synced its regions.

        Godot 4.6 syncs regions and maps asynchronously by default, so a path query right after
        a scene starts comes back empty for a few frames. A map counts as ready once all of its
        regions have synced and the map has rebuilt after that (or, with synchronous maps, has
        stayed unchanged for 3 frames). Returns the frames advanced; raises GDWeaverError if a
        map is not ready after max_frames."""
        s = self.p.session
        servers = [self.p.NavigationServer3D, self.p.NavigationServer2D]
        ready_at: dict[tuple[int, Any], tuple[int, int]] = {}   # map -> (map id, frame) when regions synced
        for frame in range(1, max_frames + 1):
            self.advance(1, physics=True)
            b = s.batch()
            maps = [b.call(srv, "get_maps") for srv in servers]
            b.commit()
            b = s.batch()
            q = []
            for k, (srv, r) in enumerate(zip(servers, maps)):
                for m in r.value:
                    q.append((k, m, b.call(srv, "map_get_iteration_id", m), b.call(srv, "map_get_regions", m)))
            b.commit()
            b = s.batch()
            regs = [[b.call(servers[k], "region_get_iteration_id", rg) for rg in rr.value] for k, _, _, rr in q]
            b.commit()
            done = True
            for (k, m, mid, _), rids in zip(q, regs):
                key = (k, m.id if hasattr(m, "id") else m)
                map_id = int(mid.value)
                if map_id <= 0 or not all(int(r.value) > 0 for r in rids):
                    ready_at.pop(key, None)
                    done = False
                    continue
                if not rids:
                    continue
                first = ready_at.setdefault(key, (map_id, frame))
                if not (map_id > first[0] or frame - first[1] >= 3):
                    done = False
            if done:
                return frame
        raise GDWeaverError(f"navigation maps were still syncing after {max_frames} physics frames")

    def press(self, action: str, strength: float = 1.0) -> None:
        self.p.session.call(self.p.Input, "action_press", variant.StringName(action), float(strength))
        self._pressed.add(action)

    def release(self, action: str) -> None:
        self.p.session.call(self.p.Input, "action_release", variant.StringName(action))
        self._pressed.discard(action)

    def find(self, path: str, cls: type | None = None) -> Any:
        return self.scene.find(path, cls)

    def capture(self, frames: int = 1) -> Any:
        """The game window's current picture as a (h, w, 3) uint8 array, after `frames` more
        draws. Needs open_project(..., render=True); the size is its window_size."""
        from .render import capture_viewport
        return capture_viewport(self.root, frames)[..., :3]


# --- hand-written conveniences mixed into generated classes ---------------------------------

@helper("Node")
class _NodeHelpers:
    def add(self, child: Any, name: str | None = None, **props: Any) -> Any:
        """add_child with a readable name (force_readable_name=True, as the editor does);
        returns the child. Extra keywords set properties on the child first."""
        if name is not None:
            props = {"name": name, **props}
        for k, v in props.items():
            setattr(child, k, v)
        self.add_child(child, True)
        return child

    def find(self, path: str, cls: type | None = None) -> Any:
        """A node by path ("Body/Mesh", "%Unique") or, for a bare name, anywhere below.
        Raises NodeNotFound (with a suggestion) or TypeError when cls does not match."""
        s = self._s
        if "/" in path or path.startswith(("%", ".")):
            n = s.call(self, "get_node_or_null", variant.NodePath(path))
        else:
            n = s.call(self, "find_child", path, True, False)
        if n is None:
            names = []
            try:
                kids = s.call(self, "find_children", "*", "", True, False)
                with objects.ProxyBatch(s) as b:
                    refs = [b.get(k, "name") for k in kids]
                names = [str(r.value) for r in refs]
            except GDWeaverError:
                pass
            m = difflib.get_close_matches(path.split("/")[-1], names, n=1)
            raise NodeNotFound(f"no node {path!r} under {s.get(self, 'name')}."
                               + (f" Did you mean {m[0]!r}?" if m else ""))
        if cls is not None and not isinstance(n, cls):
            raise TypeError(f"{path!r} is a {type(n).__name__}, not a {cls.__name__}")
        return n

    def find_all(self, cls: type | None = None, pattern: str = "*") -> list:
        """All descendants matching a name pattern and (optionally) a class."""
        t = cls._godot_class if cls is not None else ""
        return list(self._s.call(self, "find_children", pattern, t, True, False))


@helper("PackedScene")
class _PackedSceneHelpers:
    def instantiate(self, edit_state: int = 1) -> Any:
        """PackedScene.instantiate, defaulting to GEN_EDIT_STATE_INSTANCE (1) as the editor
        does: the instance remembers it came from this scene, so saving the parent keeps
        it a reference and stores only overrides (Godot's default, 0, would let pack()
        embed copies of the sub-scene's resources). Pass 0 for game-style instancing."""
        return self._s._call(self, "instantiate", [int(edit_state)])


# Grow directions the editor applies with each anchors preset (control.cpp,
# Control::set_grow_direction_preset): 0 = BEGIN, 1 = END, 2 = BOTH.
_GROW_H = {0: 1, 2: 1, 4: 1, 9: 1, 1: 0, 3: 0, 6: 0, 11: 0}
_GROW_V = {0: 1, 1: 1, 5: 1, 10: 1, 2: 0, 3: 0, 7: 0, 12: 0}


def _grow_preset(control: Any, preset: int) -> None:
    s = control._s
    with ProxyBatch(s):
        s._op("set", control, "grow_horizontal", _GROW_H.get(preset, 2))
        s._op("set", control, "grow_vertical", _GROW_V.get(preset, 2))


@helper("Control")
class _ControlHelpers:
    def set_anchors_preset(self, preset: int, keep_offsets: bool = False) -> None:
        """Control.set_anchors_preset as the editor applies a preset: layout_mode becomes
        Anchors (1), then the anchors and the preset's grow directions are set. Without
        this, a Control created in code stays in Position mode and the saved scene does
        not round-trip through the editor.

        Works before or after the node is parented. With no parent Control (scene root,
        CanvasLayer, Node2D/3D, not added yet) Godot reports layout_mode 3 but keeps the
        Anchors mode for when the node is put under a Control; that is not warned about.
        On a child of a Container the preset does nothing (the Container lays it out) and
        a GodotWarning says so. Container children never need layout_mode set: Godot
        saves 2 for them."""
        s = self._s
        s.set(self, "layout_mode", 1)
        s.call(self, "set_anchors_preset", int(preset), bool(keep_offsets))
        _grow_preset(self, int(preset))

    def set_anchors_and_offsets_preset(self, preset: int, resize_mode: int = 0, margin: int = 0) -> None:
        """Control.set_anchors_and_offsets_preset, in Anchors layout mode (see set_anchors_preset)."""
        s = self._s
        s.set(self, "layout_mode", 1)
        s.call(self, "set_anchors_and_offsets_preset", int(preset), int(resize_mode), int(margin))
        _grow_preset(self, int(preset))


def _bake_region(region: Any, kind: str, on_thread: bool) -> Any:
    s = region._s
    res = s.get(region, kind)
    if on_thread and s.call(region, "is_inside_tree"):
        # A running scene: Godot's own threaded bake (bake_finished is emitted when done).
        return s._call(region, "bake_navigation_mesh" if kind == "navigation_mesh" else "bake_navigation_polygon",
                       [True])
    if res is not None:
        s._guard_shared(res, "its baked data")
    info = s._one("bake_navigation", region)
    if res is not None and res._path and "::" not in res._path:
        import warnings
        from .runtime import GodotWarning
        warnings.warn(GodotWarning(f"the {kind} of {region!r} is its own file {res._path}: saving the scene "
                                   f"does not save it; project.save({kind}, {res._path!r}, overwrite=True)"),
                      stacklevel=3)
    if int(info.get("polygons", 0)) == 0:
        import warnings
        from .runtime import GodotWarning
        warnings.warn(GodotWarning(f"baking {region!r} produced no polygons: check the {kind}'s parsed geometry "
                                   "type, collision mask, source geometry mode and the agent size, and that "
                                   "the geometry is where the region looks for it"), stacklevel=3)
    return info


@helper("NavigationRegion3D")
class _NavRegion3DHelpers:
    def bake_navigation_mesh(self, on_thread: bool = True) -> Any:
        """Bake the region's NavigationMesh, also while authoring.

        A region that is only being authored (not in a running scene) is baked through a
        copy of its scene without scripts, added to the tree for one frame: game code never
        runs, and the result is stored in the region's NavigationMesh, so it is saved with
        the scene and the game ships with the mesh already baked. That bake, and any bake
        with on_thread=False, finishes before this returns and gives
        {"polygons": n, "vertices": n, "in_tree": bool}. In a running scene on_thread=True
        is Godot's threaded bake (wait for bake_finished). Source geometry found through
        groups also includes nodes of a scene running in this session."""
        return _bake_region(self, "navigation_mesh", on_thread)


@helper("NavigationRegion2D")
class _NavRegion2DHelpers:
    def bake_navigation_polygon(self, on_thread: bool = True) -> Any:
        """Bake the region's NavigationPolygon, also while authoring (see
        NavigationRegion3D.bake_navigation_mesh)."""
        return _bake_region(self, "navigation_polygon", on_thread)


@helper("VoxelGI")
class _VoxelGIHelpers:
    def bake(self, from_node: Any = None, create_visual_debug: bool = False) -> Any:
        """Bake the VoxelGI, also while authoring, so the game ships with its GI already baked.

        Needs a render session (open_project(..., render=True)): Godot reads the distance field
        back from the GPU, and a headless bake gives data that cannot be saved. An authored node
        is baked through a script-less copy of its whole scene, as bake_navigation_mesh is; the
        new VoxelGIData keeps the settings (energy, bias, propagation, interior, ...) of the data
        it replaces. The data is a few MB: save it to a binary file before saving the scene,
        project.save(gi.data, "res://gi/house.res"), so the .tscn refers to it instead of
        embedding it as text.
        Lights only need to exist when the game runs (VoxelGI stores geometry, not lighting).
        Returns {"data", "ms", "octree_bytes", "cells", "bounds", "empty"} (empty: it found no
        geometry, which also warns)."""
        s = self._s
        if s.call(self, "is_inside_tree"):
            s.call(self, "bake", from_node, bool(create_visual_debug))
            data = s.get(self, "data")
            info: Any = {"data": data, "in_tree": True}
        else:
            s.require("render", "VoxelGI.bake() while authoring")
            info = s._one("bake_gi", self, debug=bool(create_visual_debug))
        if info.get("empty"):
            import warnings
            from .runtime import GodotWarning
            warnings.warn(GodotWarning(f"baking {self!r} found no geometry: meshes need gi_mode Static and must "
                                       "lie inside the VoxelGI's size"), stacklevel=2)
        return info


@helper("MeshInstance3D")
class _MeshInstanceHelpers:
    def make_material_unique(self, surface: int | None = None) -> Any:
        """Copy the material so it can be changed for this node only.

        surface=N: shallow-duplicates the surface's active material and sets it with
        set_surface_override_material(N, copy). surface=None: the same through
        material_override (every surface of this node). Textures inside stay shared
        (a shallow duplicate does not copy nested resources). Inside an instanced
        scene, saving turns on Editable Children for that instance so the override is
        kept. Returns the copy."""
        s = self._s
        if surface is None:
            mat = s.call(self, "get_active_material", 0)
        else:
            mat = s.call(self, "get_active_material", int(surface))
        if mat is None:
            raise GDWeaverError(f"{self!r} has no material on surface {surface or 0} to copy")
        copy = s.call(mat, "duplicate", False)
        if surface is None:
            s.set(self, "material_override", copy)
        else:
            s.call(self, "set_surface_override_material", int(surface), copy)
        return copy
