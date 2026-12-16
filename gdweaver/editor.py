"""The Godot editor, driven from Python (0.7).

    import gdweaver as gd

    with gd.open_editor("my_game") as editor:              # headless; headless=False shows it
        root = editor.edit_scene("res://level.tscn")       # opens a tab, as a double-click does
        editor.selection.set([root.find("Player")])
        with editor.action("Raise selection") as act:      # one undoable step
            for node in editor.selection:
                act.set(node, "position", node.position + gd.Vector3(0, 2, 0))
        editor.undo()                                      # Ctrl+Z
        editor.redo()
        editor.save_scene()

gd.open_editor() starts the real editor with the gdweaver bridge inside it: nothing is
installed in the project. With headless=False the window is the editor a developer uses, and
Python and the developer edit the same scenes. Everything a Project does (scripts, settings,
saving resources, project.files, export) works here too; play() does not, because the
game would replace the editor's own scene tree: use project.run() (a separate stock process).

Undo: changes made through editor.action(), editor.set(), the Selection and edit_scene() go
through the editor's EditorUndoRedoManager and mark the scene unsaved, exactly like edits in
the inspector. Plain property sets (node.position = ...) change the node at once, like a
script would, and are not undoable.
"""
from __future__ import annotations

import os
import posixpath
import time
from pathlib import Path
from typing import Any, Iterable, Iterator

from .errors import (ActionFailed, BatchError, FileConflict, GDWeaverError, MoveFailed, NotInEditor,
                     RequiresCapability, SceneError, UnsavedChanges)
from .files import LoadCheck, MoveReport, ProjectFiles
from .objects import GodotObject, ProxyBatch, get_class
from .project import Project, Unsaved, _run_dir, create_project, scene_text_diff

GLOBAL_HISTORY = 0          # EditorUndoRedoManager.GLOBAL_HISTORY
DISCARDED = "(gdweaver: failed action, discarded)"   # the empty step that replaces a failed action's redo entry


def open_editor(path: str | os.PathLike, *, create: bool = False, name: str | None = None,
                godot: str | None = None, headless: bool = True,
                window_size: tuple[int, int] = (1280, 720), import_assets: str = "auto",
                timeout: float = 60.0, startup_timeout: float = 180.0,
                discard_unsaved: bool = False) -> "Editor":
    """The project in the Godot editor. The editor starts when the `with` block is entered
    and closes when it ends. headless=False opens its window (needs a display and a GPU;
    editor.capture_viewport() then works). create=True makes a new project first.

    Closing (the end of the `with` block, or editor.close()) is refused with UnsavedChanges
    while a tab has changes that are not saved, and the editor stays open so they can still be
    saved, by Python (editor.save_all()) or in the window. discard_unsaved=True closes anyway,
    as quitting without saving does. When the `with` block ends with an exception, that
    exception propagates; if tabs have unsaved changes the editor is left open (save them with
    editor.save_all() in an except clause, or in the window) and a copy of each such scene is
    written to a new folder in ~/.cache/gdweaver/recovery/, which a GodotWarning (and, on Python
    3.11+, a note on the exception) names. The block's own exception is never replaced, even
    with warnings configured as errors. With nothing unsaved, or discard_unsaved=True, it simply closes."""
    p = Path(path).expanduser().resolve()
    if not (p / "project.godot").exists():
        if not create:
            raise FileNotFoundError(f"no project.godot in {p}; pass create=True to make a new project")
        create_project(p, name, godot=godot)
    return Editor(p, godot=godot, headless=headless, window_size=window_size,
                  import_assets=import_assets, timeout=timeout, startup_timeout=startup_timeout,
                  discard_unsaved=discard_unsaved)


class Editor(Project):
    """A Project whose engine is the Godot editor (see the module docstring)."""

    _editor = True

    def __init__(self, path: Path, *, godot: str | None = None, headless: bool = True,
                 window_size: tuple[int, int] = (1280, 720), import_assets: str = "auto",
                 timeout: float = 60.0, startup_timeout: float = 180.0, discard_unsaved: bool = False):
        super().__init__(path, godot=godot, import_assets=import_assets, timeout=timeout,
                         render=not headless, window_size=window_size)
        self._startup_timeout = startup_timeout
        self.discard_unsaved = bool(discard_unsaved)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self.close()
            return
        # The block failed. Its exception is what the caller sees, but the unsaved tabs are not
        # thrown away with it: a copy of each goes to a recovery folder, and the editor stays
        # open so they can still be saved (editor.save_all() in an except clause, or in the window).
        # Nothing done here may replace the block's exception: a failure is reported as a note.
        try:
            self._exit_failed(exc)
        except Exception as e:
            self._note(exc, f"gdweaver: closing the editor after the failure also failed ({e!r})", stacklevel=3)

    def _exit_failed(self, exc: Any) -> None:
        s = self._s
        if s is None or s.closed or s.dead or self.discard_unsaved:
            Project.close(self)
            return
        try:
            dirty = self._unsaved_tabs()
        except Exception as e:                       # cannot tell: keep it, say why
            self._note(exc, f"gdweaver: the editor was left open because its tabs could not be "
                            f"checked for unsaved changes ({e}); close it with editor.close()")
            return
        if not dirty:
            Project.close(self)
            return
        try:
            folder = str(self._save_recovery([root for root, _ in dirty]))
        except Exception as e:
            folder = f"(the recovery copy failed: {e})"
        self._note(exc, "gdweaver: the editor was left open because the block failed with unsaved "
                        f"changes in {', '.join(t for _, t in dirty)}. Recovery copies: {folder}. "
                        "Save with editor.save_all(), then editor.close(); or editor.close(discard_unsaved=True)")

    @staticmethod
    def _note(exc: Any, text: str, stacklevel: int = 4) -> None:
        """Tell the caller about the kept editor without replacing the block's exception: a
        GodotWarning, and on Python 3.11+ a note on the exception. Under
        warnings.simplefilter("error") the warning itself raises; that is swallowed here (the
        note is on the exception), so the caller still sees the original exception."""
        import sys
        import warnings
        from .runtime import GodotWarning
        noted = False
        if exc is not None and hasattr(exc, "add_note"):         # Python 3.11+
            try:
                exc.add_note(text)
                noted = True
            except Exception:
                pass
        try:
            warnings.warn(text, GodotWarning, stacklevel=stacklevel)
        except Exception:                                        # warnings configured as errors
            if not noted:
                try:
                    print(f"GodotWarning: {text}", file=sys.stderr)
                except Exception:
                    pass

    def _unsaved_tabs(self) -> list[tuple[GodotObject, str]]:
        """(root, description) for each open tab whose scene differs from its file."""
        out = []
        for root in self._roots():
            diff = self._scene_changes(root)
            if diff:
                out.append((root, f"{root.scene_file_path or '(new scene)'}: {diff[0]}"))
        return out

    def _save_recovery(self, roots: list[GodotObject]) -> Path:
        """Save the open scenes as they are now to a new folder outside the project
        (~/.cache/gdweaver/recovery/<project>-<time>-<random>/<path in the project>), and
        return it. The folder is made with mkdtemp, so it is always new: two projects with one
        folder name, or two recoveries in the same second, never write into the same folder."""
        import tempfile
        from .engine import cache_dir
        base = cache_dir() / "recovery"
        base.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=f"{self.path.name}-{time.strftime('%Y%m%d-%H%M%S')}-",
                                       dir=base))
        s = self.session
        for i, root in enumerate(roots):
            p = str(root.scene_file_path)
            rel = p[len("res://"):] if p.startswith("res://") else f"new_scene_{i}.tscn"
            dst = folder / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            ps = get_class("PackedScene")()
            err = s.call(ps, "pack", root)
            if err == 0:
                err = s.call(self.ResourceSaver, "save", ps, str(dst))
            if err != 0:
                raise GDWeaverError(f"could not save a copy of {p or '(new scene)'}: error {err}")
        return folder

    def close(self, *, discard_unsaved: bool | None = None) -> int | None:
        """Close the editor. Refused with UnsavedChanges, leaving the editor open, while a tab
        has unsaved changes, unless discard_unsaved=True (default: the value given to
        open_editor)."""
        s = self._s
        discard = self.discard_unsaved if discard_unsaved is None else discard_unsaved
        if s is not None and not s.closed and not s.dead and not discard:
            tabs = [f"{t} (open in the editor)" for _, t in self._unsaved_tabs()]
            if tabs:
                raise UnsavedChanges("closing the editor (it is still open: save with editor.save_all(), "
                                     "then close; or editor.close(discard_unsaved=True))", Unsaved(scenes=tabs))
        return super().close()

    def __repr__(self) -> str:
        return f"<Editor {self.path}{'' if self.render else ' headless'}>"

    # --- editor objects --------------------------------------------------------------------
    @property
    def interface(self) -> GodotObject:
        """The EditorInterface singleton (every editor service starts here)."""
        return self.EditorInterface

    @property
    def undo_redo(self) -> GodotObject:
        return self.session.call(self.interface, "get_editor_undo_redo")

    @property
    def filesystem(self) -> GodotObject:
        """EditorFileSystem: the editor's view of the project's files."""
        return self.session.call(self.interface, "get_resource_filesystem")

    @property
    def settings_editor(self) -> GodotObject:
        """EditorSettings (the editor's own preferences, not project settings)."""
        return self.session.call(self.interface, "get_editor_settings")

    # --- scenes ------------------------------------------------------------------------------
    @property
    def current_scene(self) -> GodotObject | None:
        """The root of the scene in the current tab, or None."""
        return self.session.call(self.interface, "get_edited_scene_root")

    @property
    def open_scenes(self) -> list[str]:
        """Paths of the scenes open in tabs (a new, never saved scene has no path)."""
        # From the tab roots, not EditorInterface.get_open_scenes(): on Godot 4.8 that lists the
        # empty startup tab as "" and keeps a tab's old path after save_scene_as().
        return [str(r.scene_file_path) for r in self._roots()]

    def _roots(self) -> list[GodotObject]:
        return list(self.session.call(self.interface, "get_open_scene_roots"))

    def edit_scene(self, path: str) -> GodotObject:
        """Open a scene in a tab (or switch to its tab) and return its root, the editor's own
        node: changes to it are changes to the open scene."""
        f = self.abspath(path)
        if not f.is_file():
            raise FileNotFoundError(path)
        # the editor reports the canonical path ("res://./a.tscn" opens as "res://a.tscn")
        path = "res://" + posixpath.normpath(path[len("res://"):]).lstrip("/")
        s = self.session
        for _attempt in range(3):
            s.call(self.interface, "open_scene_from_path", path)
            for _ in range(30):
                s._one("wait_frames", 1)
                root = self.current_scene
                if root is not None and str(root.scene_file_path) == path:
                    # the editor finishes a tab change over the next frames (deferred calls)
                    s._one("wait_frames", 2)
                    root = self.current_scene
                    if root is not None and str(root.scene_file_path) == path:
                        return root
                    break
        raise SceneError(f"the editor did not open {path} (check project.diagnostics for its errors)")

    def create_scene(self, path: str, root: GodotObject, *, overwrite: bool = False) -> GodotObject:
        """Save an authored tree as a new scene file (checked as project.new_scene().save()
        does) and open it in a tab. The authored tree is freed; returns the editor's root."""
        sc = self.new_scene(path, root, overwrite=overwrite)
        sc.save()
        sc.free()
        return self.edit_scene(path)

    def save_scene(self, path: str | None = None) -> str:
        """Save the scene in the current tab (or switch to `path`'s tab and save it), as Ctrl+S
        does, then load the file back to check it."""
        s = self.session
        if path is not None:
            self.edit_scene(path)
        root = self.current_scene
        if root is None:
            raise SceneError("no scene is open in the editor")
        target = str(root.scene_file_path)
        if not target:
            raise SceneError("the current scene was never saved; save it with editor.save_scene_as(path)")
        # Saved without a thumbnail: save_scene() makes one by grabbing the viewport, which
        # logs an engine error under the headless editor's dummy renderer, and shows a progress
        # dialog that logs one when the editor window has no focus. The file is the same; only
        # the file dialog's preview image is not refreshed.
        self._save_current(lambda: s.call(self.interface, "save_scene_as", target, False), target)
        return target

    def save_scene_as(self, path: str, *, overwrite: bool = False) -> str:
        if self.abspath(path).exists() and not overwrite:
            raise FileConflict(f"{path} already exists; pass overwrite=True to replace it")
        s = self.session
        if self.current_scene is None:
            raise SceneError("no scene is open in the editor")
        self.abspath(path).parent.mkdir(parents=True, exist_ok=True)
        self._save_current(lambda: s.call(self.interface, "save_scene_as", path, False), path)
        return path

    def _save_current(self, do_save: Any, path: str) -> None:
        f = self.abspath(path)
        previous = f.read_bytes() if f.exists() else None
        err = do_save()
        if err not in (None, 0):
            raise SceneError(f"the editor could not save {path}: error {err}")
        check = self._check_load([path])
        if check.failed:
            if previous is None:
                f.unlink(missing_ok=True)
            else:
                f.write_bytes(previous)
            raise SceneError(f"{path} was saved but does not load back ({check.failed[path]}); "
                             "the previous file was put back. " + "; ".join(check.errors[:5]))

    def save_all(self) -> list[str]:
        """Save every open scene that has a file and changes (as Save All Scenes does), each
        checked like save_scene(). Returns the paths saved; the current tab stays current."""
        current = self.current_scene
        back = str(current.scene_file_path) if current is not None else ""
        saved = []
        for root in self._roots():
            p = str(root.scene_file_path)
            if p and self._scene_changes(root):
                self.save_scene(p)
                saved.append(p)
        if back and back in self.open_scenes:
            self.edit_scene(back)
        return saved

    def reload_scene(self, path: str) -> GodotObject:
        """Reload an open scene from its file, dropping its unsaved changes."""
        self.session.call(self.interface, "reload_scene_from_path", path)
        return self.edit_scene(path)

    def close_scene(self, path: str | None = None, *, discard_unsaved: bool = False) -> None:
        """Close a tab (the current one by default). Refused with UnsavedChanges when the scene
        has changes that are not saved, unless discard_unsaved=True."""
        s = self.session
        if path is not None:
            self.edit_scene(path)
        root = self.current_scene
        if root is None:
            raise SceneError("no scene is open in the editor")
        if not discard_unsaved:
            changes = self._scene_changes(root)
            if changes:
                rep = Unsaved(scenes=[f"{root.scene_file_path or '(new scene)'}: {changes[0]}"])
                raise UnsavedChanges("editor.close_scene()", rep)
        err = s.call(self.interface, "close_scene")
        if err != 0:
            raise SceneError(f"the editor could not close the scene: error {err}")
        s._one("wait_frames", 2)

    def _scene_changes(self, root: GodotObject) -> list[str]:
        """How saving this open scene now would change its file (empty when it would not).
        Packs the editor's tree without touching it and compares the text."""
        path = str(root.scene_file_path)
        if not path:
            return ["never saved"]
        f = self.abspath(path)
        if not f.exists():
            return ["its file was deleted"]
        s = self.session
        tmp = _run_dir(s) / f"editor_dirty_{int(time.time() * 1000)}.tscn"
        try:
            ps = get_class("PackedScene")()
            err = s.call(ps, "pack", root)
            if err != 0:
                return [f"cannot be packed (error {err})"]
            err = s.call(self.ResourceSaver, "save", ps, str(tmp))
            if err != 0:
                return [f"cannot be saved (error {err})"]
            return scene_text_diff(f.read_text(), tmp.read_text())
        finally:
            tmp.unlink(missing_ok=True)

    def unsaved(self) -> Unsaved:
        """Project.unsaved() plus the editor's open scenes that differ from their files."""
        out = super().unsaved()
        for root in self._roots():
            diff = self._scene_changes(root)
            if diff:
                out.scenes.append(f"{root.scene_file_path or '(new scene)'} (open in the editor): "
                                  f"{len(diff)} line(s) differ, e.g. {diff[0]!r}")
        return out

    def play(self, *a: Any, **kw: Any) -> Any:
        raise NotInEditor("play() runs the game in the engine's own scene tree, which here is the "
                          "editor's. Use project.run() (a stock process), or a gd.open_project() session")

    # --- selection -----------------------------------------------------------------------
    @property
    def selection(self) -> "Selection":
        return Selection(self)

    # --- undo and redo -------------------------------------------------------------------
    def action(self, name: str, *, merge: int = 0, mark_unsaved: bool = True) -> "Action":
        """`with editor.action("Name") as act:` records one undoable step. merge is
        UndoRedo.MergeMode (0 disable, 1 ends, 2 all). Nothing is applied if the block raises."""
        return Action(self, name, merge=merge, mark_unsaved=mark_unsaved)

    def set(self, obj: GodotObject, prop: str, value: Any, *, name: str | None = None) -> None:
        """Set one property as an undoable step (as the inspector does)."""
        with self.action(name or f"Set {prop}") as act:
            act.set(obj, prop, value)

    def history(self, obj: GodotObject | None = None) -> "History":
        """The undo history that holds edits to obj (default: the current scene's)."""
        return History(self, obj)

    def undo(self, obj: GodotObject | None = None) -> bool:
        """Undo the last step in the current scene's history (or obj's). False if there was
        nothing to undo."""
        return self.history(obj).undo()

    def redo(self, obj: GodotObject | None = None) -> bool:
        return self.history(obj).redo()

    # --- viewports -------------------------------------------------------------------------
    def viewport_3d(self, index: int = 0) -> GodotObject:
        """One of the 3D editor's SubViewports (0-3; the main view is 0)."""
        return self.session.call(self.interface, "get_editor_viewport_3d", int(index))

    def viewport_2d(self) -> GodotObject:
        return self.session.call(self.interface, "get_editor_viewport_2d")

    def viewport_camera(self, index: int = 0) -> GodotObject:
        """The camera of a 3D editor viewport (read its transform: the editor moves it)."""
        return self.session.call(self.viewport_3d(index), "get_camera_3d")

    def show_screen(self, name: str) -> None:
        """Switch the main screen: "2D", "3D", "Script", "Game" or "AssetLib"."""
        self.session.call(self.interface, "set_main_screen_editor", name)
        self.session._one("wait_frames", 2)

    def capture_viewport(self, kind: str = "3d", index: int = 0, frames: int = 2) -> Any:
        """What an editor viewport shows, as a (h, w, 3) uint8 array (gizmos and grid
        included). Needs the editor window: gd.open_editor(path, headless=False)."""
        if not self.session.renders:
            raise RequiresCapability("render", "editor.capture_viewport()",
                                     "open the editor with its window: gd.open_editor(path, headless=False)")
        from .render import capture_viewport
        vp = self.viewport_3d(index) if kind == "3d" else self.viewport_2d()
        return capture_viewport(vp, frames)[..., :3]

    # --- editor-only bakes ---------------------------------------------------------------
    def bake_lightmaps(self, lightmap: GodotObject, path: str | None = None, *, overwrite: bool = False,
                       timeout: float = 1800.0) -> dict:
        """Bake a LightmapGI, as its Bake Lightmaps button in the 3D toolbar does. Godot binds no
        bake method for LightmapGI: only its editor plugin can bake, and that is what runs here.

        Needs the editor window (gd.open_editor(path, headless=False)): the lightmapper runs on
        the GPU. The node must be in the scene of the current tab (editor.edit_scene()). Meshes
        need UV2 (PrimitiveMesh add_uv2=True, or Light Baking: Static Lightmaps on import) and
        gi_mode Static; lights need light_bake_mode Static or Dynamic.

        path: where the LightmapGIData goes (.lmbake; the texture is written next to it as .exr).
        By default the node's current data file, else the scene's path with .lmbake, as the editor
        does. A file that is not the node's own data is replaced only with overwrite=True.
        The bake blocks for its whole duration (timeout seconds). The scene tab is marked unsaved:
        save it (editor.save_scene()) so the scene refers to the new data.
        Returns {"path", "ms", "light_data", "users" (meshes baked), "textures"}."""
        return self._bake("lightmap", lightmap, path, overwrite, timeout)

    def bake_occluders(self, occluder: GodotObject, path: str | None = None, *, overwrite: bool = False,
                       timeout: float = 600.0) -> dict:
        """Bake an OccluderInstance3D (occlusion culling), as its Bake Occluders button does.
        Godot binds no bake method for it outside the editor. Works in the headless editor too.

        It bakes the meshes under the node's parent (the whole scene when it is the root) whose
        layers are in its bake_mask. path (.occ) defaults to the node's current occluder file,
        else the scene's path with .occ; overwrite as in bake_lightmaps. The scene tab is marked
        unsaved. Returns {"path", "ms", "occluder", "vertices", "triangles"}. Occlusion culling
        also needs the project setting rendering/occlusion_culling/use_occlusion_culling."""
        return self._bake("occluder", occluder, path, overwrite, timeout)

    def _bake(self, kind: str, node: GodotObject, path: str | None, overwrite: bool, timeout: float) -> dict:
        if not isinstance(node, GodotObject):
            raise TypeError(f"bake_{kind}s() takes the node, not {type(node).__name__}")
        b = self.session.batch()
        ref = b._add({"op": "editor_bake", "target": b._enc(node), "kind": kind,
                      "path": "" if path is None else str(path), "overwrite": bool(overwrite)})
        b.commit(timeout=timeout)
        return dict(ref.value)

    # --- files --------------------------------------------------------------------------
    @property
    def files(self) -> "EditorFiles":   # type: ignore[override]
        """project.files for the editor: moves close and reopen the tabs they touch, the
        editor rescans, and stock Godot checks the result (see EditorFiles)."""
        return EditorFiles(self)

    def rescan(self, timeout: float = 120.0) -> None:
        """Let the editor scan the project's files now (new, changed and deleted files, UIDs,
        imports), and wait until it has finished."""
        s = self.session
        fs = self.filesystem
        s.call(fs, "scan")
        deadline = time.monotonic() + timeout
        quiet = 0
        while time.monotonic() < deadline:
            s._one("wait_frames", 2)
            if s.call(fs, "is_scanning"):
                quiet = 0
                continue
            quiet += 1
            if quiet >= 3:
                return
        raise GDWeaverError(f"the editor's filesystem scan did not finish within {timeout} s")

    def _check_load(self, paths: list[str]) -> LoadCheck:
        b = self.session.batch()
        ref = b._add({"op": "check_load", "paths": [str(p) for p in paths], "deps": []})
        b.commit()
        v = ref.value
        return LoadCheck([str(x) for x in v["ok"]], {str(k): str(x) for k, x in dict(v["failed"]).items()},
                         [str(x) for x in v["errors"]], {}, "")


class Selection:
    """editor.selection: the nodes selected in the scene tree dock (iterable, sized)."""

    def __init__(self, editor: Editor):
        self.e = editor
        self.obj = editor.session.call(editor.interface, "get_selection")

    @property
    def nodes(self) -> list[GodotObject]:
        return list(self.e.session.call(self.obj, "get_selected_nodes"))

    def __iter__(self) -> Iterator[GodotObject]:
        return iter(self.nodes)

    def __len__(self) -> int:
        return len(self.nodes)

    def __contains__(self, node: Any) -> bool:
        return node in self.nodes

    def _settle(self) -> None:
        self.e.session._one("wait_frames", 1)

    def set(self, nodes: Iterable[GodotObject]) -> None:
        """Select exactly these nodes (they must be in the current scene)."""
        nodes = list(nodes)
        root = self.e.current_scene
        s = self.e.session
        for n in nodes:
            if root is None or not (n is root or s.call(root, "is_ancestor_of", n)):
                raise SceneError(f"{n!r} is not in the scene open in the editor")
        with ProxyBatch(s):
            s._op("call", self.obj, "clear")
            for n in nodes:
                s._op("call", self.obj, "add_node", n)
        self._settle()

    def add(self, node: GodotObject) -> None:
        self.e.session.call(self.obj, "add_node", node)
        self._settle()

    def remove(self, node: GodotObject) -> None:
        self.e.session.call(self.obj, "remove_node", node)
        self._settle()

    def clear(self) -> None:
        self.e.session.call(self.obj, "clear")
        self._settle()

    def __repr__(self) -> str:
        return f"<Selection {self.nodes!r}>"


class Action:
    """One undoable step: `with editor.action("Name") as act:` (see Editor.action)."""

    def __init__(self, editor: Editor, name: str, *, merge: int = 0, mark_unsaved: bool = True):
        self.e = editor
        self.name = name
        self.merge = int(merge)
        self.mark_unsaved = bool(mark_unsaved)
        self._steps: list[tuple[str, tuple]] = []       # (EditorUndoRedoManager method, args)
        self._done = False

    def __enter__(self) -> "Action":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self.commit()

    def _add(self, method: str, *args: Any) -> None:
        if self._done:
            raise GDWeaverError(f"the action {self.name!r} was already committed")
        self._steps.append((method, args))

    # recorded steps -------------------------------------------------------------------------
    def set(self, obj: GodotObject, prop: str, value: Any) -> None:
        """obj.prop = value; undo puts back the value it has now."""
        s = self.e.session
        old = s.get(obj, prop)
        from .objects import _coerce_prop
        value = _coerce_prop(type(obj), prop, value) if prop in type(obj)._prop_types else value
        self._add("add_do_property", obj, prop, value)
        self._add("add_undo_property", obj, prop, old)

    def call(self, obj: GodotObject, method: str, *args: Any,
             undo: tuple | None = None) -> None:
        """Call obj.method(*args); undo=(undo_obj, "method", *args) or ("method", *args) on obj."""
        self._add("add_do_method", obj, method, *args)
        if undo is not None:
            if undo and isinstance(undo[0], GodotObject):
                self._add("add_undo_method", *undo)
            else:
                self._add("add_undo_method", obj, *undo)

    def add_child(self, parent: GodotObject, node: GodotObject, *, name: str | None = None) -> GodotObject:
        """Add node (with any children) under parent in the edited scene, owned by the scene
        so it is saved; undo removes it again. Returns node."""
        s = self.e.session
        root = self._scene_root(parent)
        if name is not None:
            node.name = name
        self._add("add_do_method", parent, "add_child", node, True)
        for n in [node] + _unowned_descendants(s, node):
            self._add("add_do_method", n, "set_owner", root)
        self._add("add_do_reference", node)
        self._add("add_undo_method", parent, "remove_child", node)
        return node

    def remove(self, node: GodotObject) -> None:
        """Remove node (and its children) from the edited scene; undo puts it back in the same
        place with the same owners. The node stays alive for undo (the editor keeps it)."""
        s = self.e.session
        parent = node.get_parent()
        if parent is None:
            raise SceneError(f"{node!r} has no parent")
        root = self._scene_root(parent)
        if node is root:
            raise SceneError("the scene root cannot be removed")
        idx = int(node.get_index())
        owned = [n for n in [node] + list(s.call(node, "find_children", "*", "", True, False))
                 if s.get(n, "owner") is root]
        self._add("add_do_method", parent, "remove_child", node)
        self._add("add_undo_method", parent, "add_child", node, True)
        self._add("add_undo_method", parent, "move_child", node, idx)
        for n in owned:
            self._add("add_undo_method", n, "set_owner", root)
        self._add("add_undo_reference", node)

    def _scene_root(self, node: GodotObject) -> GodotObject:
        root = self.e.current_scene
        s = self.e.session
        if root is None or not (node is root or s.call(root, "is_ancestor_of", node)):
            raise SceneError(f"{node!r} is not in the scene open in the editor's current tab")
        return root

    def commit(self) -> None:
        if self._done:
            return
        self._done = True
        if not self._steps:
            return
        self._validate()
        s = self.e.session
        ur = self.e.undo_redo
        hist = self._history()
        before = hist._state()
        try:
            with ProxyBatch(s):
                s._op("call", ur, "create_action", self.name, self.merge, None, False, self.mark_unsaved)
                for method, args in self._steps:
                    s._op("call", ur, method, *args)
                s._op("call", ur, "commit_action", True)
        except BatchError as e:
            self._recover(e, hist, before)

    def _history(self) -> "History":
        """The history the action lands in: EditorUndoRedoManager picks it from the first
        object a step names (a node: its scene's; a saved resource: the global one)."""
        for _method, args in self._steps:
            if args and isinstance(args[0], GodotObject):
                return History(self.e, args[0])
        return History(self.e)

    def _validate(self) -> None:
        """Refuse steps Godot would reject while the action is being recorded, before
        anything is sent: freed objects, methods and properties the object does not have."""
        s = self.e.session
        objs = {id(a[0]): a[0] for _, a in self._steps if a and isinstance(a[0], GodotObject)}
        for o in objs.values():
            if not o.is_valid():
                raise ActionFailed(f"action {self.name!r} refers to {o!r}, which was freed; nothing was changed")
        checks = []
        try:
            with ProxyBatch(s) as b:
                for o in objs.values():          # a StaleObjectError here: freed by game code
                    b.call(o, "get_instance_id")
                for method, args in self._steps:
                    if method in ("add_do_method", "add_undo_method") and len(args) >= 2:
                        checks.append((method, args[0], args[1], b.call(args[0], "has_method", args[1])))
        except BatchError as e:
            raise ActionFailed(f"action {self.name!r} cannot be recorded ({e}); nothing was changed") from e
        for method, obj, name, ok in checks:
            if not ok.value:
                raise ActionFailed(f"action {self.name!r}: {obj!r} has no method {name!r} "
                                   f"({method}); nothing was changed")

    def _recover(self, err: BatchError, hist: "History", before: tuple[int, int, str]) -> None:
        """Undo whatever part of a failed action reached Godot, drop it from the redo list so
        neither editor.redo() nor Ctrl+Shift+Z can run it again, then raise ActionFailed."""
        s = self.e.session
        ur = self.e.undo_redo
        last = len(self._steps) + 1                     # index of commit_action in the batch
        v_before, current_before, name_before = before
        notes: list[str] = []
        undone = True
        try:
            if err.op_index is not None and 0 < err.op_index < last:
                # stopped while recording: close the open action without running it
                s.call(ur, "commit_action", False)
            v_after, current_after, name_after = hist._state()
            # A new entry moves the version on. A merge into the previous entry of the same
            # name (merge=1 or 2) keeps version and index, but the entry now holds this
            # action's steps too: it is undone whole, with the earlier steps merged into it.
            pushed = v_after != v_before
            merged = (not pushed and self.merge != 0 and current_after == current_before >= 0
                      and name_after == self.name and name_before == self.name
                      and err.op_index is not None and err.op_index > 0)
            if pushed or merged:
                try:
                    hist.undo()
                except GDWeaverError as e2:
                    undone = False
                    notes.append(f"undoing it also failed, so the scene may be partly changed "
                                 f"(editor.reload_scene() drops unsaved changes): {e2}")
                hist._discard_redo()
                if merged:
                    notes.append(f"it was merged into the previous {self.name!r} step, so that step "
                                 "was undone too")
        except GDWeaverError as e2:
            undone = False
            notes.append(f"recovering from it also failed: {e2}")
        raise ActionFailed(f"action {self.name!r} failed and " + ("was undone" if undone else "was NOT fully undone")
                           + f": {err}" + ("\n" + "\n".join(notes) if notes else "")) from err


def _unowned_descendants(s: Any, node: GodotObject) -> list[GodotObject]:
    """Descendants with no owner: nodes made in Python. Nodes inside an instanced scene keep
    their owner (the instance), so the instance is saved as a reference."""
    kids = list(s.call(node, "find_children", "*", "", True, False))
    if not kids:
        return []
    with ProxyBatch(s) as b:
        owners = [b.get(k, "owner") for k in kids]
    return [k for k, o in zip(kids, owners) if o.value is None]


class History:
    """An editor undo history (the current scene's, or the global one for resources)."""

    def __init__(self, editor: Editor, obj: GodotObject | None = None):
        s = editor.session
        ur = editor.undo_redo
        if obj is None:
            obj = editor.current_scene
        self.id = int(s.call(ur, "get_object_history_id", obj)) if obj is not None else GLOBAL_HISTORY
        self.e = editor
        self.undo_redo = s.call(ur, "get_history_undo_redo", self.id)

    def _call(self, m: str, *a: Any) -> Any:
        return self.e.session.call(self.undo_redo, m, *a)

    def _state(self) -> tuple[int, int, str]:
        with ProxyBatch(self.e.session) as b:
            v = b.call(self.undo_redo, "get_version")
            i = b.call(self.undo_redo, "get_current_action")
            n = b.call(self.undo_redo, "get_current_action_name")
        return int(v.value), int(i.value), str(n.value)

    def _discard_redo(self) -> None:
        """Drop the redo entries. UndoRedo only does that when an action is created, so this
        records an empty step (it runs nothing) and steps back over it; the empty step, named
        DISCARDED, is all that redo can reach, and History hides it."""
        if not self._call("has_redo"):
            return
        with ProxyBatch(self.e.session):
            self.e.session._op("call", self.undo_redo, "create_action", DISCARDED, 0, False)
            self.e.session._op("call", self.undo_redo, "commit_action", False)
            self.e.session._op("call", self.undo_redo, "undo")

    def _next_is_discarded(self) -> bool:
        i = int(self._call("get_current_action")) + 1
        return i < int(self._call("get_history_count")) and str(self._call("get_action_name", i)) == DISCARDED

    @property
    def actions(self) -> list[str]:
        """Names of the steps in this history, oldest first (redo entries included)."""
        n = int(self._call("get_history_count"))
        with ProxyBatch(self.e.session) as b:
            names = [b.call(self.undo_redo, "get_action_name", i) for i in range(n)]
        return [str(x.value) for x in names if str(x.value) != DISCARDED]

    @property
    def current(self) -> str:
        """The step that undo would revert ("" when there is none)."""
        return str(self._call("get_current_action_name")) if self._call("has_undo") else ""

    def undo(self) -> bool:
        if not self._call("has_undo"):
            return False
        ok = bool(self._call("undo"))
        self.e.session._one("wait_frames", 1)
        return ok

    def redo(self) -> bool:
        """Redo the next step. False if there is none (a failed action, which ActionFailed
        reported and undid, is not one: it cannot be redone)."""
        if not self._call("has_redo") or self._next_is_discarded():
            return False
        ok = bool(self._call("redo"))
        self.e.session._one("wait_frames", 1)
        return ok

    def __repr__(self) -> str:
        return f"<History {self.id} {self.actions!r}>"


class EditorFiles(ProjectFiles):
    """editor.files: ProjectFiles for a project open in the editor.

    move() works as ProjectFiles.move does (sidecars move along, every reference is rewritten,
    stock Godot must load everything that loaded before, all or nothing), with two differences:
    the editor itself rescans the project (no second editor process writes its .godot folder),
    and scenes open in tabs that the move touches (moved, or holding a rewritten reference) are
    closed first and opened again at their new paths. A move that touches an open scene with
    unsaved changes is refused with UnsavedChanges: save or close it first. The load checks run
    in a separate stock Godot process that only reads the files: the editor's resource cache
    would still hold what moved and hide a reference the move broke."""

    def __init__(self, editor: Editor):
        super().__init__(editor.path, godot=editor._godot)
        self.e = editor

    def move(self, src: str, dst: str, *, update_references: bool = True, verify: bool = True,
             timeout: float = 300.0) -> MoveReport:
        e = self.e
        e.session
        src, dst = src.rstrip("/"), dst.rstrip("/")
        s_abs = self.abspath(src)
        if not s_abs.exists():
            raise FileNotFoundError(f"{src} does not exist")
        holders = {r.source for r in self.references_to(src)}

        def moved(p: str) -> str | None:
            if p == src:
                return dst
            if p.startswith(src + "/"):
                return dst + p[len(src):]
            return None

        touched = [p for p in e.open_scenes if p and (moved(p) or p in holders)]
        dirty = []
        for root in e._roots():
            p = str(root.scene_file_path)
            if p in touched and e._scene_changes(root):
                dirty.append(f"{p} (open in the editor): unsaved changes")
        if dirty:
            raise UnsavedChanges(f"editor.files.move({src!r}, {dst!r})", Unsaved(scenes=dirty))
        current = e.current_scene
        current_path = str(current.scene_file_path) if current is not None else ""
        for p in touched:
            e.close_scene(p, discard_unsaved=True)
        ok = False
        try:
            report = self._move_checked(src, dst, s_abs, update_references, verify, timeout)
            ok = True
            return report
        finally:
            reopen = [(moved(p) or p) if ok else p for p in touched]
            for p in reopen:
                if self.abspath(p).exists():
                    e.edit_scene(p)
            back = (moved(current_path) or current_path) if ok else current_path
            if back and back in e.open_scenes:
                e.edit_scene(back)

    def _move_checked(self, src: str, dst: str, s_abs: Path, update: bool, verify: bool,
                      timeout: float) -> MoveReport:
        # the checks of ProjectFiles.move, without its lock: the editor session holds it
        d_abs = self.abspath(dst)
        from .files import SIDECARS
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
        try:
            report = self._move_locked(src, dst, s_abs, d_abs, update, verify, timeout)
        except BaseException:
            try:
                self.e.rescan(timeout)
            except GDWeaverError:
                pass
            raise
        if not verify:
            self.e.rescan(timeout)
        return report

    def _rescan(self, timeout: float) -> str:
        # The editor owns the project's .godot folder while it runs: it scans, not a second
        # editor process. (The load checks still run in a separate stock process, which only
        # reads files: the editor's caches would hide a broken reference.)
        self.e.rescan(timeout)
        return ""


__all__ = ["open_editor", "Editor", "Selection", "Action", "History", "EditorFiles"]
