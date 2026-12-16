---
name: gdweaver
description: Build, edit, play-test, render, refactor and export Godot 4.5 to 4.8 projects from Python with the gdweaver package (import gdweaver as gd). Use when asked to make or change a Godot game or scene from code, generate levels or meshes procedurally, write automated play-tests or visual regression tests for a Godot project, drive the Godot editor (selection, undoable edits), move or rename Godot assets safely, find broken references, or export a Godot build for Linux, Windows or the Web.
---

# GDWeaver: Godot from Python

GDWeaver drives the stock Godot binary headless. Python creates engine objects through Godot,
and Godot writes every `.tscn`/`.tres` itself, so the output is an ordinary Godot project with
no Python or gdweaver dependency. Gameplay code is GDScript. Python builds, tests and ships it.

## Before anything

```bash
gdweaver doctor            # Python, Godot, numpy, export templates, and a real test session
```

Godot is found from `godot=`, then `$GODOT_BIN`, then `godot`/`godot4` on PATH. Versions 4.5,
4.6, 4.7 and 4.8 work (standard build, not .NET). If `doctor` fails, fix what it prints first.

## Working rules

1. **Write a build script, then rerun it.** Keep the whole project in a `build.py` that deletes and
   regenerates the output folder. Edit the script, not the generated files. `gdweaver new <dir>`
   writes a starter.
2. **Gameplay goes in GDScript strings** passed to `project.scripts.create(path, source)`. Python
   never runs in the game.
3. **Verify by running, not by reading.** Play-test inside the session (`project.play()`), then run
   the saved project in stock Godot (`gd.run_project(path)` or `gdweaver run`). Treat any engine
   error as a failure.
4. **Do not catch and ignore gdweaver errors.** Each one names the object, the operation and a fix
   (table below). Nothing is half-written: failed saves, script writes, settings writes, moves
   and exports put the old state back.
5. **Never hand-edit `.tscn`/`.tres`.** Go through the API so Godot writes and checks them.

## A complete build script

```python
import shutil
from pathlib import Path
import gdweaver as gd

GAME = Path(__file__).resolve().parent / "game"      # independent of the working directory
PLAYER = """extends CharacterBody2D
@export var speed := 200.0
func _physics_process(_delta: float) -> void:
\tvelocity.x = Input.get_axis("left", "right") * speed
\tmove_and_slide()
"""

if GAME.exists():
    shutil.rmtree(GAME)
with gd.open_project(GAME, create=True, name="Demo") as project:
    project.settings.input_actions({"left": ["A", "Left"], "right": ["D", "Right"]})
    root = gd.Node2D(name="Main")
    player = root.add(gd.CharacterBody2D(name="Player", position=(100, 100)))
    player.add(gd.CollisionShape2D(shape=gd.RectangleShape2D(size=(32, 32))))
    player.add(gd.ColorRect(size=(32, 32), position=(-16, -16), color=gd.Color("#e0a030")))
    player.script = project.scripts.create("res://player.gd", PLAYER)
    project.new_scene("res://main.tscn", root).save()      # Godot saves, reloads and compares
    project.settings["application/run/main_scene"] = "res://main.tscn"

    with project.play() as game:                            # a play-test in the same engine
        game.advance(5, physics=True)
        x0 = game.find("Player").position.x
        game.press("right")
        game.seconds(0.5)
        game.release("right")
        assert game.find("Player").position.x > x0 + 50

result = gd.run_project(GAME, frames=60)                    # stock Godot, no gdweaver
assert result.ok, result.output
```

## API in one screen

| Task | Code |
| --- | --- |
| Any engine class | `gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), position=(0, 1, 0))`, with Godot's own names |
| Add a child | `parent.add(child)` returns the child |
| Find nodes | `root.find("Body/Mesh")`, `root.find("Mesh")` (descendant by name), `root.find_all(gd.Light3D)` |
| Script variables, methods | `node.vars.speed = 5`, `node.take_damage(3)` |
| Singletons | `project.Input`, `project.ProjectSettings`, `project.ResourceLoader` |
| Enums, constants | `gd.Mesh.PRIMITIVE_TRIANGLES`, `gd.KEY_SPACE` |
| Values | `gd.Vector3`, `gd.Color("#fff")`, `gd.Transform3D(origin=(0, 3, 8)).looking_at((0, 0, 0))`; tuples work too |
| Save a shared resource | `project.save(gd.StandardMaterial3D(...), "res://materials/wood.tres")` |
| New, open, inherited scene | `project.new_scene(path, root).save()`, `project.open_scene(path)`, `project.new_inherited_scene(path, base=...)` |
| Prefab instance | `project.load("res://coin.tscn").instantiate()` |
| Many calls at once | `with project.batch(): ...` (reads inside return deferred `Ref`s) |
| Signals | `coin.body_entered.connect(gd.Callable(level_root, "_on_coin"))` is saved with the scene (target: a node with that script method). Connecting in GDScript `_ready()` also works. Python functions cannot be targets |
| Groups | `node.add_to_group("coins", True)`: the `True` (persistent) is required, or the save is refused |
| Settings, input | `project.settings[key] = v`, `project.settings.input_actions({...})` |
| Autoload, `class_name` | create the script, set `autoload/Name`, then `project.restart()` |
| Preloads of later files | `with project.scripts.deferred(): ...` |
| Assets | copy files in, then `project.import_files()`; `project.save_image(array, "res://t.png")` |
| Place an imported model | `from gdweaver import models`; `models.place(room, project.load("res://bed.glb"), name="Bed", position=(3, 0, -2), size=(1.6, None, 2.1), model_yaw=math.pi, collision="box")`: sized, standing on the floor, collider; `models.bounds(node)` measures |
| Baked GI (display + GPU) | in a `render=True` session: `gi = level.add(gd.VoxelGI(size=(30, 4, 30)))`, `gi.bake()`, `project.save(gi.data, "res://gi/level.res")`, then save the scene |
| Lightmaps, occlusion culling | editor only: `with gd.open_editor(path, headless=False) as editor:` `root = editor.edit_scene("res://level.tscn")`, `editor.bake_lightmaps(root.find("LightmapGI"))` (meshes need UV2: `BoxMesh(add_uv2=True)`), `editor.bake_occluders(root.find("Occluder"))` (also headless), then `editor.save_scene()` |
| numpy geometry | `gdweaver.geometry`: `array_mesh`, `terrain`, `multimesh`, `image`, `curve3d`, `mesh_arrays`, `fetch_numpy` |
| Large data back as numpy | `geo.mesh_arrays(mesh)` (named arrays), `geo.fetch_numpy(obj, "map_data")`: no Python object per element |
| Play-test | `with project.play(scene) as game:` then `advance(n, physics=True)`, `seconds(t)`, `press`/`release`, `wait_for(obj, "signal")`, `wait_for_navigation()`. `game.find(path)` returns a live proxy of the running node (reads are current). It raises `NodeNotFound` once the node is gone, and a proxy you hold reports `node.is_valid() == False` after the node is freed |
| Stock run | `gd.run_project(path, scene="res://level.tscn", frames=300)` runs any scene, not only the main one (`.ok`, `.errors`, `.output`) |
| Evaluate in the engine | `project.session.vcall(value, "slerp", other, 0.5)` for value methods Python lacks |
| What a restart would lose | `project.unsaved()` |
| Screenshots (needs a display) | `project.screenshot(at_seconds=[1, 2], out_dir="shots")` or `gdweaver screenshot` |
| Render inside a session (display + GPU) | `gd.open_project(path, render=True)`, then `r = project.renderer((640, 360))`, `r.load(scene)`, `r.look_at(eye, target)`, `r.capture()` / `capture_depth()` / `capture_instances()`; `game.capture()` in `play()` |
| Visual regression | `from gdweaver import visual`; `visual.assert_matches(image, "goldens/x.png", threshold=2)` (first run writes the golden; `GDWEAVER_UPDATE_GOLDENS=1` rewrites) |
| Many nodes, big meshes | `with project.batch():` around loops; numpy into `gdweaver.geometry`; `python -m gdweaver.bench` measures |

## Existing projects: references and moves

```python
files = gd.project_files("game")                  # no session needed (project.files inside one)
files.dependencies("res://player.tscn")           # what it uses (matches Godot's own list)
files.references_to("res://player.tscn")          # who uses it: scenes, scripts, project.godot
files.missing()                                   # broken references, with file and line
files.unreferenced()                              # nothing reaches them from project.godot
files.move("res://player.tscn", "res://characters/player.tscn")
```

Each `Reference` has `source` (the file holding it), `target` (resolved res:// path), `kind`
(`ext_resource` in .tscn/.tres; `string` for any quoted path in scripts and shaders, which
includes `preload`/`load`; `setting` or `autoload` in project.godot; `binary`), `line`, `uid`,
`written_path` and `stale` (path gone, UID still resolves). `move` returns a `MoveReport` with
`moved` [(old, new)], `rewritten` (files changed), `references` (count) and `verified`.

`move` takes `.import`/`.uid` files along (UIDs and import settings are kept) and rewrites every
reference. Then Godot loads every scene, resource and script again. If anything that loaded
before no longer loads, everything is put back and `MoveFailed` says why. Paths built at run time
(`"res://levels/%d.tscn" % n`) and relative preloads are not rewritten: the check catches what they
break. Rewritten literals keep their quote style and are escaped as needed, so paths with quotes,
backslashes or non-ASCII letters stay valid. CLI: `gdweaver deps game res://x.tscn [--references|--recursive]`, `gdweaver deps game --missing`,
`gdweaver mv game res://a.tscn res://b/a.tscn`.

## The Godot editor

```python
with gd.open_editor("game") as editor:               # headless; headless=False shows the window
    root = editor.edit_scene("res://level.tscn")     # a tab; root is the editor's own node
    editor.selection.set([root.find("Player")])
    with editor.action("Raise player") as act:       # one undoable step, in the History dock
        act.set(root.find("Player"), "position", gd.Vector3(0, 2, 0))
        act.add_child(root, gd.OmniLight3D(name="Lamp"))
    editor.undo(); editor.redo()
    editor.save_scene()                              # saved, then checked
```

`editor` is a `Project` (scripts, settings, `files.move`, export work). `play()` raises
`NotInEditor`: run the game with `editor.run()`. `close_scene()`, `editor.files.move()` and the
end of the `with` block refuse tabs with unsaved changes (`UnsavedChanges`; the editor stays
open: `editor.save_all()` then `editor.close()`, or `gd.open_editor(..., discard_unsaved=True)`).
If the block raises with unsaved tabs, the exception propagates, the editor stays open and a
copy of each such scene goes to a new folder in `~/.cache/gdweaver/recovery/` (a `GodotWarning`
and, on Python 3.11+, a note on the exception name it; warnings-as-errors never replace the exception).
An action with a step that fails raises `ActionFailed`, is undone and cannot be redone
(the message says so if its undo failed too).
Plain `node.prop = v` is not undoable; use
`editor.set(node, "prop", v)` or an action. `editor.capture_viewport("3d")` needs
`headless=False`. Editor singletons in a normal session raise `EditorOnly`.

## Export

```python
result = gd.export_project("game", "linux", "dist/linux/demo.x86_64")   # or "windows", "web"
print(result)          # files, size, and whether the build ran headless without errors
```

`mode="debug"` or `mode="pack"` (a .pck, no templates needed). An existing build is never
replaced unless `overwrite=True`. A failed export leaves nothing behind: the old build and
`export_presets.cfg` stay as they were. Without a preset, one
with Godot's defaults is added to the project's `export_presets.cfg`. A build script that
regenerates the project folder recreates it on the next export. To keep custom options, create
the preset in the build: `gd.export_presets(GAME).add("Linux", "linux", options={...})`.
`result.ran` is True when the build ran headless without errors, and None when it could not be
run here. For example, a Web build: its `.html`, `.js`, `.wasm` and `.pck` were checked to exist,
and a missing one raises `ExportFailed`. Inside a session, use `project.export(...)`, which refuses while
`project.unsaved()` lists work. Templates: `gdweaver templates` shows them, and
`gdweaver templates --download` installs Godot's official ones (about 1.2 GB, checksum
verified). CLI: `gdweaver export game --platform linux --platform web`. Linux builds run headless
after export, Windows builds run under Wine when it is installed, and Web builds have their
files checked.

## Errors and their fixes

| Error | Fix |
| --- | --- |
| `UnsupportedEngine` | Set `GODOT_BIN` to a Godot 4.5 to 4.8 standard binary |
| `ProjectLocked` | Another session or move holds the project; close it |
| `ScriptError ... line N` | Fix the GDScript; nothing was written. Autoload/`class_name` names need `project.restart()` first |
| `ScriptError: Preload file ... does not exist` | Save that file first, or use `project.scripts.deferred()` |
| `NotInSceneTree` | Use local `transform`/`looking_at()` while authoring; global ones only in `play()` |
| `NotCommitted` | Read `.value` after the `batch()` block |
| `FileConflict` | The file exists with other content: pick another path or pass `overwrite=True` |
| `SceneNotSafeToEdit` | Godot would not re-save this scene exactly; `open_scene(..., read_only=True)` to inspect |
| `SharedResourceEdit` | `mesh_instance.make_material_unique()` before editing an imported material |
| `UnsavedChanges` | Save scenes/resources first (`e.report` lists them), or `discard_unsaved=True` |
| `ActionFailed` | An editor action step was invalid; nothing of the action stayed. Fix the step and run the action again |
| `EngineError` | Godot's own error (game script errors include file and line) |
| `MoveFailed` | The message names what broke; the project is as before |
| `ExportTemplatesMissing` | `gdweaver templates --download` |
| `ExportFailed` | Godot's export output is in the message and on `e.log` |
| `RequiresCapability` | The session lacks a feature; the message names the fix (`render=True`, `headless=False`, `gd.open_editor`) |
| `EditorOnly` / `NotInEditor` | Editor classes need `gd.open_editor(path)`; `play()` needs `gd.open_project(path)` |
| `ImageMismatch` | A picture differs from its golden: look at the `.actual.png` and `.diff.png` written next to it |

## Engine facts that surprise people

- An AnimationPlayer playing while you author writes its animated values into the saved scene.
  Check animations in `project.play()`.
- In play-tests use physics ticks (`game.advance(n, physics=True)`, `game.seconds(t)`): headless
  idle frames run at wall-clock delta.
- Navigation maps sync asynchronously: call `game.wait_for_navigation()` before path queries.
- `add_to_group("g", True)`: groups must be persistent, or the save is refused.
- A script typed as a native class (`var car: VehicleBody3D`) cannot reach script members; leave
  such variables untyped or use `preload` types.
- Godot's Movie Maker cannot run headless (it crashes; verified on 4.6): screenshots need a display.
- glTF models face +Z; Godot's forward is -Z. Pass `model_yaw=math.pi` to `models.place` for them.
- VoxelGI bakes only in a render session (the headless renderer cannot read the distance field
  back). LightmapGI and occluders have no bake method outside the editor: use
  `editor.bake_lightmaps()` (windowed editor) and `editor.bake_occluders()`.

More, offline: `gdweaver docs` lists the pages shipped with the package (concepts, cookbook,
python-data, testing, rendering, editor, performance, troubleshooting, known-limitations), and
`gdweaver docs cookbook` prints one.
