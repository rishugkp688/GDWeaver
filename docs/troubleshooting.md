# Troubleshooting

Start with `gdweaver doctor`. It checks the whole setup and prints a fix for each problem.

Every exception derives from `gd.GDWeaverError` and names the Godot object and operation
involved. The most common ones are below.

## Setup

| Error | Cause | Fix |
| --- | --- | --- |
| `UnsupportedEngine: no Godot binary found` | No `godot=`, no `GODOT_BIN`, no `godot` on PATH | `export GODOT_BIN=/path/to/Godot_v4.6-stable_...` |
| `UnsupportedEngine: Godot 4.x is not supported` | A version other than 4.5 to 4.8 | Use Godot 4.5, 4.6, 4.7 or 4.8, or regenerate the bindings (`python -m gdweaver.generate --godot <binary>`; untested) |
| `UnsupportedEngine: ... is the .NET build` | The Mono/.NET download | Use the standard build |
| `ProjectLocked` | Another session (maybe in another terminal) has the project open | Close it. A crashed session releases its lock automatically |
| `EngineStartError` | Godot exited before the bridge started | Read the log in the message. Often a broken `project.godot` or an autoload that fails |
| `ImportFailed` | Godot rejected an asset during import | The message lists the files. Fix or remove them, then retry |

## Authoring

| Error | Cause | Fix |
| --- | --- | --- |
| `AttributeError: X has no property 'y'. Did you mean ...` | A typo, or a script variable | Fix the name. Script variables are set through `node.vars.y` |
| `NoActiveSession` | A `gd.Node3D()` created outside `with gd.open_project(...)` | Create objects inside the block |
| `SessionClosed` | A proxy used after `close()` or `restart()` | Look the object up again in the new session (`scene.root.find(...)`) |
| `ScriptError ... line N` | GDScript does not compile; nothing was written | Fix the line shown. If it names an autoload or `class_name`, register it and `project.restart()` first |
| `ScriptError: Preload file "res://..." does not exist` | The script preloads a file that does not exist yet | Save that file first, or wrap the block in `with project.scripts.deferred():` |
| `NotInSceneTree` | `global_transform`, `look_at()`, `get_world_3d()` and similar on an authored node | Use local `transform`/`looking_at()` while authoring, or call them in `project.play()` |
| `NotCommitted` | A value read inside `with project.batch():` | Read `.value` after the block, or read before it. `x.y += 1` cannot run in a batch |
| `UnsupportedValue` | A Python value that does not fit the Godot type, such as a string for a Vector3 | The message names the expected type |
| `ImmutableValue` | `v = gd.Vector3(); v.x = 1` | Values are immutable: `v = v.with_x(1)`. Properties are views: `node.position.x = 1` works |
| `FileConflict` | Creating a file that already exists with different content | Pass `overwrite=True`, or choose another path |
| `BatchError ... did not accept the value` | Godot rejected or changed a property value | The message shows what you asked for and what Godot kept |
| `EngineError: engine error: ...` | Godot logged an error during the operation | It is Godot's own message, with file, line and backtrace on `e.engine_errors` |
| `SharedResourceEdit` | Editing a material or mesh owned by an imported file | `mesh_instance.make_material_unique(surface)` |
| `UnsavedChanges` | `restart()` or `play(user_args=...)` would lose scenes, resources, node trees or settings that exist only in the engine | Save them, free what you do not need, or pass `discard_unsaved=True`. `e.report` (or `project.unsaved()`) lists them |
| `ScriptInUse` | An overwrite changes `extends` to a class the script's users are not | Keep `extends` compatible (the old class or one of its bases), or save the new script under another path |
| `SettingsError ... restored` | Godot changed more of `project.godot` than asked, or could not write it | The file and the engine's values are as before; the message lists the unexpected lines |
| `SceneError: the root is an instance of ...` | `new_scene()` with a root instanced from another scene file | `project.new_inherited_scene(path, base=...)`, or `flatten=True` for a copy |

## Saving

| Error | Cause | Fix |
| --- | --- | --- |
| `BatchError: saved scene ... differs from the authored tree` | Godot would not store something you set (for example a node property that is reset on load) | The listed property is the culprit. The old file was restored |
| `scene cannot be saved without losing content: ... group` | `add_to_group("x")` without `persistent=True` | `add_to_group("x", True)` |
| `scene cannot be saved without losing content: ... embedded copy` | A sub-resource of another file (such as an imported mesh) would be duplicated into the scene | Reference the original, or make it unique explicitly and save it |
| `SceneNotSafeToEdit` | `open_scene()` found a scene that Godot would not re-save exactly | Inspect with `read_only=True`. Edit it in the editor instead, or rebuild it from Python |
| `scene cannot be saved without losing content: ... removed` | Deleting a node that comes from an instanced sub-scene | Not supported yet. Edit the sub-scene itself |
| `node X comes back after save ... cannot remove or rename` | An inherited scene removed or renamed a node of its base | Hide it (`visible = False`) or change the base scene. The file was left as it was |
| `saved scene ... no longer inherits` | The saved file lost its link to the base scene | Report it with the scene; the file was left as it was |

## Moving files and exporting

| Error | Cause | Fix |
| --- | --- | --- |
| `FileConflict: ... a move never overwrites` | The destination exists | Choose a free path, or move or delete the other file yourself |
| `MoveFailed: ... binary file(s) refer to it` | A `.scn`/`.res` holds the path, and its bytes cannot be rewritten | Save that resource as `.tscn`/`.tres`, or do this move in the editor |
| `MoveFailed: after the move Godot could not load ...` | Something the scan cannot rewrite (a relative preload, a path built in code) broke | The message names the file. Make that reference a `res://` path, then move again. Everything was put back |
| `ExportTemplatesMissing` | No export templates for this Godot version | `gdweaver templates --download`, or `--install file.tpz` |
| `ExportFailed: references to files that do not exist` | `files.missing()` found broken references | Fix them, or pass `allow_missing=True` (`--allow-missing`) |
| `ExportFailed: ... Godot logged errors` | Godot's exporter refused the preset or a file | Godot's message follows, for example the missing template path for another architecture |
| `ExportFailed: the exported build did not run cleanly` | The build starts but a script or resource fails at run time | `result.run_output` and the message show Godot's errors. Run `gdweaver run` on the project to reproduce |
| `GodotWarning: ... left from an export install that was interrupted` | An earlier export was killed while it replaced the build | `gdweaver recover <folder>` lists it; `--restore <id>` puts the previous build back, `--discard <id>` keeps the folder as it is |
| `ExportFailed: waited ... for another export to finish` | Another process is exporting the same project or into the same folder | Wait for it, or pass a larger `timeout=` |

## Play-tests

| Symptom | Cause | Fix |
| --- | --- | --- |
| Navigation path is empty | Godot (4.6 and later) syncs navigation maps asynchronously | `game.wait_for_navigation()` before querying |
| An action does nothing | The action was never defined, or it is defined only in the scene | `project.settings.input_actions({...})` |
| `EngineError` while advancing frames | A game script raised an error | The message has the GDScript file, line and backtrace |
| Game code does not see new `user_args` | Godot reads them at startup | Pass `user_args=` to `play()`, which restarts the engine when they change |

## Rendering-dependent features

- **MultiMesh instance data while authoring.** `set_instance_transform()` and friends called
  from Python are kept (the SDK writes them into `buffer`). GDScript in a headless play session
  still loses them, because the headless renderer ignores them.
- **Screenshots** need a display and a GPU, and cannot run with `--headless`.
- **Embedded ImageTexture** gets a new sub-resource id each time the editor re-saves. Use
  `project.save_image()` for textures in projects that people also edit by hand.

## Getting more detail

- `project.diagnostics` lists engine errors and warnings that no operation caused
  (background noise from Godot).
- `e.engine_errors` on an `EngineError` holds Godot's full error records.
- Turn warnings into errors while debugging: `warnings.simplefilter("error", gd.GodotWarning)`.
