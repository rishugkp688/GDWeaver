# Driving the Godot editor

`gd.open_editor(path)` starts the real Godot editor with the gdweaver bridge running inside
it. Nothing is installed in the project: there is no addon or plugin, and nothing is left
behind. Python then works with the editor's own objects: the open scene tabs, the selection,
the undo history, the file system dock and the viewports.

```python
import gdweaver as gd

with gd.open_editor("my_game") as editor:                  # headless editor
    root = editor.edit_scene("res://level.tscn")           # opens a tab, as a double-click does
    editor.selection.set([root.find("Player"), root.find("Crate")])
    with editor.action("Raise selection") as act:          # one undoable step
        for node in editor.selection:
            act.set(node, "position", node.position + gd.Vector3(0, 2, 0))
    editor.undo()                                          # Ctrl+Z
    editor.redo()                                          # Ctrl+Shift+Z
    editor.save_scene()                                    # Ctrl+S, then checked
```

- **Headless** (the default) needs no display. It starts in about 2 s and is right for scripted
  refactors, CI and agents.
- **`headless=False`** opens the editor window that a developer uses: Python and the developer
  edit the same scenes, and the viewports can be captured (below). It needs a display and a GPU.

`Editor` is a `Project`. Everything else works as it does in `gd.open_project`:
`editor.scripts`, `editor.settings`, `editor.save()`, `editor.load()`, `editor.files`,
`editor.export()`, `editor.restart()`. One thing does not: `play()` would run the game in the
engine's own scene tree, which here is the editor's, so it raises `NotInEditor`. Run the game
with `editor.run()` (a separate stock Godot process), or play-test in a `gd.open_project`
session.

## Scenes in tabs

| Call | What it does |
| --- | --- |
| `editor.edit_scene(path)` | Opens the scene in a tab, or switches to its tab, and returns the root node. The root is the editor's own node: changing it changes the open scene |
| `editor.create_scene(path, root)` | Saves a tree you built (checked as `new_scene().save()` checks) and opens it |
| `editor.current_scene`, `editor.open_scenes` | The current tab's root and the paths of all tabs |
| `editor.save_scene(path=None)` | Saves the current tab (or `path`'s tab), then loads the file back to check it |
| `editor.save_scene_as(path)` | Saves the current tab under a new path. An existing file is refused unless `overwrite=True` |
| `editor.save_all()` | Saves every tab that has changes; returns their paths |
| `editor.reload_scene(path)` | Reloads a tab from its file and drops its changes |
| `editor.close_scene(path=None)` | Closes a tab. Refused with `UnsavedChanges` if the scene has unsaved changes, unless `discard_unsaved=True` |
| `editor.unsaved()` | `project.unsaved()` plus every tab whose scene differs from its file |

"Unsaved" means that saving now would change the file. gdweaver packs the open scene and
compares it with the file, so a change that was undone no longer counts. `editor.restart()`
with unsaved tabs is refused, as in a session. So is closing the editor: leaving the `with`
block (or `editor.close()`) with unsaved tabs raises `UnsavedChanges` and leaves the editor
open, so the work can still be saved, from Python (`editor.save_all()`, then `editor.close()`)
or in the window. `editor.close(discard_unsaved=True)`, or `gd.open_editor(...,
discard_unsaved=True)`, closes anyway, as quitting without saving does.

When the block ends with an exception, that exception is the one you see, but unsaved work is
not thrown away with it. If a tab has unsaved changes, the editor is left open and a copy of
each such scene is written to a new folder, `~/.cache/gdweaver/recovery/<project>-<time>-<random>/`
(outside the project, at the same relative path). Every recovery gets its own folder, so two
projects with the same folder name, or two failures in the same second, never overwrite each
other's copies. A `GodotWarning` names the folder (on Python 3.11+ the exception carries the
same note). Nothing in this path replaces your exception: with warnings turned into errors
(`warnings.simplefilter("error")`), the warning is dropped and the note on the exception is
what remains (on Python 3.10, which has no notes, the message goes to stderr). Save from an
`except` clause, or in the window:

```python
editor = gd.open_editor("my_game")
try:
    with editor:
        ...                      # raises
except Exception:
    editor.save_all()            # or copy the recovery file back by hand
    editor.close()
    raise
```

With nothing unsaved, or with `discard_unsaved=True`, the editor simply closes.

## Selection

`editor.selection` is the editor's selection, the one the inspector and gizmos follow:
`nodes`, iteration, `len()`, `in`, `set([...])`, `add(node)`, `remove(node)` and `clear()`.
Only nodes of the current scene can be selected. Others raise `SceneError`.

## Undo and redo

Edits made through these calls go through the editor's `EditorUndoRedoManager`, exactly like
edits in the inspector or the scene dock. They appear in the History dock, mark the tab
unsaved, and can be undone by Python or by the developer:

```python
with editor.action("Add lamp") as act:
    lamp = gd.OmniLight3D(name="Lamp", omni_range=7.0)
    act.add_child(root, lamp)                    # owner set, so the lamp is saved with the scene
    act.set(root.find("Sun"), "light_energy", 0.4)
    act.call(root.find("Door"), "set_name", "Gate", undo=("set_name", "Door"))
with editor.action("Delete crate") as act:
    act.remove(root.find("Crate"))               # undo puts it back at its index, with its owners

editor.set(node, "visible", False)               # a one-property step
editor.history().actions                         # ["Add lamp", "Delete crate", "Set visible"]
editor.undo(); editor.redo()
```

An action is applied when its `with` block ends, all at once. If the block raises, nothing is
applied. If a step cannot be applied, the whole action fails with `ActionFailed` and none of
it stays:

- steps Godot would reject while recording (a freed node, a method the object does not have)
  are refused before anything is sent, so the scene and the history are untouched;
- a step that fails when Godot runs it (wrong argument types, say) has the action undone at
  once, in whichever history it landed (a scene's, or the global one for an action that only
  changes saved resources). It is also taken off the redo side: `editor.redo()` returns False
  and the editor's own Redo reaches only an empty placeholder step that changes nothing
  (`History` hides it);
- with `merge=1` or `2`, an action can merge into the previous step of the same name. If it
  then fails, that whole merged step is undone, including the earlier part, and the
  `ActionFailed` message says so;
- if undoing the failed action fails too, the message says "was NOT fully undone" and
  includes both errors. The scene may then be partly changed: `editor.reload_scene(path)`
  goes back to the file.

Plain assignments (`node.position = ...`) change the node at once, as a script would,
and are not undoable. Use them for building, and `action()` when the change should be a step
the developer can undo.

## Viewports

With the window open (`headless=False`):

```python
editor.show_screen("3D")                         # "2D", "3D", "Script", "Game", "AssetLib"
image = editor.capture_viewport("3d")            # (h, w, 3) uint8, grid, gizmos and selection included
camera = editor.viewport_camera()                # where the developer is looking (read-only)
```

The capture is what the developer sees in that viewport. The editor redraws only when
something changes, so the capture forces a draw first. A headless editor raises
`RequiresCapability` with the fix (`headless=False`).

## Moving files with the editor open

`editor.files.move(src, dst)` does what `project.files.move` does, with three additions:

- the editor itself rescans the project;
- tabs the move touches (the moved scenes, and scenes whose references are rewritten) are
  closed first and reopened at their new paths, and the current tab stays current;
- a move that touches a tab with unsaved changes is refused with `UnsavedChanges`, because
  the move rewrites the file under the open scene. Save or close that tab first.

The check afterwards runs in a separate stock Godot process, which only reads the files. The
editor's resource cache still holds what moved and would hide a broken reference. If anything
that loaded before no longer loads, the move is undone, and the tabs come back at their old
paths.

## Editor classes in Python

A selected set of editor classes has Python bindings and type stubs: `EditorInterface`,
`EditorSelection`, `EditorUndoRedoManager`, `EditorFileSystem`, `EditorFileSystemDirectory`,
`EditorResourcePreview`, `EditorSettings`, `EditorPaths`, `EditorInspector`, `EditorToaster`,
`EditorCommandPalette`, `EditorDock`, `FileSystemDock`, `ScriptEditor`, `ScriptEditorBase`,
`EditorFeatureProfile` and `EditorExportPreset`. Use them through the editor:
`editor.interface.get_selection()`, `editor.filesystem.get_filesystem()`, and so on.

- Other editor classes (import plugins, gizmo plugins, ...) are left out on purpose. They are
  for addons that run inside the editor all the time, not for scripts.
- An editor class outside the set raises `AttributeError`.
- An editor object that Godot returns with no Python class (for example `EditorNode`) gets the
  nearest class that has one (`Node`).
- Editor singletons and classes used in a normal session raise `EditorOnly`, with the fix
  (`gd.open_editor(path)`).

## Bakes only the editor can do

`editor.bake_lightmaps(node)` and `editor.bake_occluders(node)` run the LightmapGI and
OccluderInstance3D editor plugins, as their toolbar buttons do. See
[rendering.md](rendering.md#lightmaps-and-occlusion-culling-editor-bakes).

## Limits

- gdweaver starts the editor itself. It cannot attach to an editor the developer has already
  opened: that would need an addon in the project, and gdweaver installs nothing in projects.
- The editor camera is the developer's: it can be read, not moved.
- Only one session or editor per project at a time.
