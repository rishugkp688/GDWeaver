# Cookbook

Short recipes for common tasks. All of them assume:

```python
import gdweaver as gd
with gd.open_project("game", create=True) as project:
    ...
```

## Scenes and nodes

```python
root = gd.Node3D(name="Level")
body = root.add(gd.StaticBody3D(name="Floor"))           # add() returns the child
body.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(20, 1, 20))))
body.add(gd.MeshInstance3D(mesh=gd.BoxMesh(size=(20, 1, 20))), name="Mesh")
scene = project.new_scene("res://level.tscn", root)
scene.save()

root.find("Mesh")                      # a bare name searches all descendants
root.find("Floor/Mesh")                # or a path
root.find("Floor", gd.StaticBody3D)    # with a type check
root.find_all(gd.MeshInstance3D)       # every match below
```

Set `transform` rather than `global_transform` or `look_at()` while authoring: the authored
tree is not inside a running SceneTree. Use
`transform=gd.Transform3D(origin=(0, 3, 8)).looking_at((0, 0, 0))`.

## Sub-scenes (prefabs)

```python
coin = gd.Area2D(name="Coin")
...
project.new_scene("res://coin.tscn", coin).save()

coin_scene = project.load("res://coin.tscn", gd.PackedScene)
for i, x in enumerate(range(100, 600, 100)):
    level.add(coin_scene.instantiate(), name=f"Coin{i}", position=(x, 300))
```

`instantiate()` defaults to the editor's mode (`GEN_EDIT_STATE_INSTANCE`), so the saved
level references `coin.tscn` and stores only your overrides.

## Inherited scenes

An inherited scene stores only what it changes or adds; later edits to the base reach it (the
editor's **New Inherited Scene**):

```python
boss = project.new_inherited_scene("res://enemies/boss.tscn", base="res://enemies/enemy.tscn",
                                   name="Boss")
boss.root.scale = (2, 2, 2)                       # an override
boss.root.find("Gun").position = (0, 3, 0)         # an inherited node, overridden
boss.root.add(gd.OmniLight3D(name="Aura"))         # a node of its own
boss.save()
```

- `project.open_scene()` on an inherited scene keeps it inherited (`scene.inherits` names the
  base), and every save checks that the file still inherits it.
- A scene cannot remove or rename the nodes it inherits (the file cannot express it; Godot
  would bring the node back). The save is refused and the file is left as it was.
- `project.new_scene(path, root)` with a root instanced from another scene file is refused,
  because it would save a flat copy that stops following that file. Use `new_inherited_scene`,
  or `new_scene(..., flatten=True)` when a copy is what you want.

## Materials and shared resources

```python
wood = gd.StandardMaterial3D(albedo_color=gd.Color("#a0703c"), roughness=0.8)
project.save(wood, "res://materials/wood.tres")         # shared by every scene that uses it
crate = gd.MeshInstance3D(mesh=gd.BoxMesh(material=wood))

shader = project.load("res://shaders/water.gdshader")    # after writing the .gdshader file
water = gd.ShaderMaterial(shader=shader)
water.set_shader_parameter("depth_color", gd.Color(0, 0.2, 0.4))
```

## Scripts

```python
PLAYER = """extends CharacterBody3D
@export var speed := 6.0
func take_damage(amount: int) -> void:
\tprint("ouch ", amount)
"""
player.script = project.scripts.create("res://player.gd", PLAYER)
player.vars.speed = 9.0           # exported and member variables
```

- Scripts are compiled before they are written. A syntax error raises `ScriptError` with line
  numbers, and nothing reaches the disk.
- Script methods can be called directly on nodes: `player.take_damage(5)`. The arguments are
  checked against the script's signature. Methods whose names start with `_` go through
  `player.call("_name", ...)`.
- If a script `preload()`s something saved later in the build, put the block inside
  `with project.scripts.deferred():`.
- `create(..., overwrite=True)` that changes `extends` to a class the script's users are not
  (`Node3D` to `Control`) raises `ScriptInUse` while live nodes or project files use the
  script, and writes nothing: Godot would detach it from those nodes, and saved scenes would
  not load in stock Godot. A failed write puts the old file and the old script back.
- Autoloads and `class_name` scripts need a restart before other scripts can use their names
  (save what you have built first: `restart()` refuses while `project.unsaved()` lists anything):

```python
project.scripts.create("res://game_state.gd", GAME_STATE)
project.settings["autoload/GameState"] = "*res://game_state.gd"
project.restart()
# now create scripts that use GameState
```

## Signals

```python
coin.body_entered.connect(gd.Callable(coin, "_on_body_entered"))   # saved with the scene
coin.signal("collected")                                           # a script's own signal
```

Connections are persistent (saved) by default. Pass `flags=0` for a runtime-only one. A
signal can target only a Godot object and method, never a Python function. To react from
Python during a play-test, use `game.wait_for(node, "signal_name")`.

## Groups

```python
enemy.add_to_group("enemies", True)     # True = persistent, so it is saved
```

Saving refuses non-persistent groups, because Godot would drop them silently.

## Project settings and input

```python
project.settings["application/run/main_scene"] = "res://main.tscn"
project.settings.update({"display/window/size/viewport_width": 1280,
                         "display/window/size/viewport_height": 720})

project.settings.input_actions({
    "move_left": ["A", "Left", "axis:0-"],
    "move_right": ["D", "Right", "axis:0+"],
    "jump": ["Space", "joy:0"],
    "shoot": ["mouse:left"],
})
```

Each write saves `project.godot` and checks that only the edited lines changed. Input actions
are usable in play sessions right away.

## UI

```python
hud = gd.CanvasLayer(name="HUD")
panel = hud.add(gd.PanelContainer(name="Panel"))
panel.set_anchors_preset(gd.Control.PRESET_TOP_RIGHT)
box = panel.add(gd.VBoxContainer())
score = box.add(gd.Label(name="Score", text="0"))
score.add_theme_font_size_override("font_size", 28)
```

`set_anchors_preset()` works before or after parenting and under any parent, and the editor
keeps the result. Children of Containers need no layout settings.

## Navigation

```python
nm = gd.NavigationMesh(agent_radius=0.5)
region = level.add(gd.NavigationRegion3D(name="Nav", navigation_mesh=nm))
# ... add floors, walls and obstacles under the region ...
region.bake_navigation_mesh()          # baked now, saved with the scene
```

The bake uses a script-free copy of your tree, so no game code runs, and the result matches
Godot's own bake of the saved scene. In play-tests, call `game.wait_for_navigation()` before
querying paths, because Godot (4.6 and later) syncs navigation maps asynchronously.

## Animation

```python
A = gd.Animation
bob = A(length=2.0, loop_mode=A.LOOP_PINGPONG)
t = bob.add_track(A.TYPE_VALUE)
bob.track_set_path(t, gd.NodePath("Coin:position:y"))
bob.track_insert_key(t, 0.0, 0.0)
bob.track_insert_key(t, 2.0, 0.5)
t = bob.add_track(A.TYPE_METHOD)                       # calls coin.gd's sparkle(3) at 1 s
bob.track_set_path(t, gd.NodePath("Coin"))
bob.track_insert_key(t, 1.0, {"method": gd.StringName("sparkle"), "args": [3]})
lib = gd.AnimationLibrary()
lib.add_animation("bob", bob)
player = level.add(gd.AnimationPlayer(name="AP", autoplay="bob"))
player.add_animation_library("", lib)
```

Bone tracks use `TYPE_POSITION_3D` / `TYPE_ROTATION_3D` / `TYPE_SCALE_3D` with a path such as
`"Skel:spine"` and `position_track_insert_key(t, time, gd.Vector3(...))`. AnimationTree nodes
are resources like any other (`gd.AnimationNodeBlendSpace1D()`, `add_blend_point(...)`), and
their parameters are set with `project.session.set(tree, "parameters/blend_position", 0.25)`.

- Don't play or seek an animation before saving: outside a running game, the player applies
  the tracks to your authored nodes, `stop()` doesn't undo it, and the animated values are saved.
- In play-tests, set `callback_mode_process=gd.AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_PHYSICS`
  and advance with `game.advance(n, physics=True)`. Headless idle frames run at real-time
  speed, so the results would vary between runs. The first tick after `play()` applies time 0.

## Tiles

```python
atlas = project.save_image(pixels, "res://tiles/atlas.png")         # or an imported PNG
ts = gd.TileSet(tile_size=gd.Vector2i(16, 16))
ts.add_physics_layer()
ts.add_custom_data_layer()
ts.set_custom_data_layer_name(0, "kind")
ts.set_custom_data_layer_type(0, gd.TYPE_STRING)
src = gd.TileSetAtlasSource(texture=atlas, texture_region_size=gd.Vector2i(16, 16))
ts.add_source(src, 0)
src.create_tile(gd.Vector2i(0, 0))
tile = src.get_tile_data(gd.Vector2i(0, 0), 0)
tile.add_collision_polygon(0)
tile.set_collision_polygon_points(0, 0, gd.PackedVector2Array([(-8, -8), (8, -8), (8, 8), (-8, 8)]))
tile.set_custom_data("kind", "wall")
project.save(ts, "res://tiles/tiles.tres")       # scenes saved later reference this file

layer = level.add(gd.TileMapLayer(name="Ground", tile_set=ts))
layer.set_cell(gd.Vector2i(3, 5), 0, gd.Vector2i(0, 0))
layer.set_cells_terrain_connect([gd.Vector2i(x, 10) for x in range(20)], 0, 0)   # Godot's terrain solver
```

For terrains, give each tile `terrain_set`, `terrain` and `set_terrain_peering_bit(side, terrain)`;
the solver then picks tiles as the editor's terrain brush does. GridMap takes a `gd.MeshLibrary`
(`create_item`, `set_item_mesh`, `set_item_shapes(id, [shape, transform])`) and
`set_cell_item(gd.Vector3i(x, y, z), item)`.

## Editing an existing project

```python
with gd.open_project("existing_game") as project:
    scene = project.open_scene("res://levels/level1.tscn")
    scene.root.find("Boss").vars.health = 500
    scene.save()
```

`open_scene` refuses (with `SceneNotSafeToEdit`) any scene that Godot would not re-save
exactly, so your scene is never damaged. `read_only=True` opens it for inspection only.
Before the first save, a backup is written to `~/.cache/gdweaver/backups/`.

## Imported assets

```python
(project.path / "models").mkdir(exist_ok=True)
shutil.copy("ship.glb", project.path / "models" / "ship.glb")
project.import_files()
ship = project.load("res://models/ship.glb", gd.PackedScene).instantiate()
level.add(ship, name="Ship")
ship.find("Hull").make_material_unique(0)      # then edit that copy freely
```

`project.import_files()` also tells the open session about the UIDs the import step wrote, so
scenes that refer to the new files load without "invalid UID" warnings.

### Placing models at a known size

Downloaded models come in their author's units, pivot and facing. `gdweaver.models` measures
the geometry and fits it:

```python
import math
from gdweaver import models

bed = project.load("res://models/bed.glb", gd.PackedScene)
models.place(room, bed, name="Bed", position=(3, 0, -2), yaw=math.pi / 2,
             size=(1.6, None, 2.1),        # fit inside 1.6 m wide and 2.1 m long, uniformly
             model_yaw=math.pi,            # glTF faces +Z; Godot's forward is -Z
             collision="box")              # or "convex" (one hull per mesh), or None
models.place(ceiling, "res://models/lamp.glb", name="Lamp", anchor="top", height=0.8)
top = models.bounds(room.find("Bed"))      # AABB in the node's own space
```

`place` returns a `Node3D` wrapper (move that one) holding the instance as `Model`, scaled and
shifted so the anchor (`"bottom"` by default: the centre of its base) sits at the wrapper's
origin, plus `Body` when a collider is asked for. The scene keeps referring to the model file.
`stretch=True` fits each given axis exactly; `shadows=False`, `visibility_range=` and
`overlay=material` (a `material_overlay` on every mesh, e.g. a grime shader that weathers
downloaded furniture) change nodes inside the instance, so the scene saves them as Editable
Children overrides. A failed call leaves nothing behind.

## What refers to what, and moving files

```python
files = gd.project_files("existing_game")         # no engine needed; project.files in a session
files.dependencies("res://player.tscn")           # what it uses
files.dependencies("res://main.tscn", recursive=True)
for ref in files.references_to("res://player.tscn"):
    print(ref.source, ref.line, ref.kind)         # ext_resource, string, setting, autoload, binary
files.missing()                                   # references to files that do not exist
files.unreferenced()                              # nothing reaches them from project.godot
```

References are read the way Godot stores them: `ext_resource` lines (path and UID) in
`.tscn`/`.tres`, quoted `"res://..."` strings in scripts and shaders (`preload`, `load`,
`#include`, constants), and `project.godot` (main scene, autoloads, theme, ...). A reference
whose path is stale but whose UID still names a file resolves to that file, as in Godot, and
`ref.stale` is true. For scenes and resources the result is the same list as Godot's own
`ResourceLoader.get_dependencies` (tested).

```python
report = files.move("res://scenes/zombies", "res://enemies")   # a file or a folder
print(report)      # moved 6 file(s), rewrote 9 reference(s) in 3 file(s); Godot loaded every affected file
```

A move works like the editor's FileSystem dock. The `.import` and `.uid` files go along, so
UIDs and import settings are kept, and every reference is rewritten. Then the editor rescans the
project and Godot loads every scene, resource and script again. If something that loaded before
the move does not load now, every file is put back and `MoveFailed` names what broke. It is
refused up front when the destination exists, when the extension would change, or when a binary
`.scn`/`.res` refers to what moves (its bytes cannot be rewritten). Inside a session,
`project.files.move()` refuses while `project.unsaved()` lists work, then restarts the engine,
because its caches hold the old paths.

A rewritten literal keeps its quote style (`"..."`, `'...'`, triple quotes, GDScript raw
strings) and is escaped as the new path needs, so a destination with quotes, backslashes or
non-ASCII letters still gives valid GDScript, `.tscn` and `project.godot` text. A literal that
is written with escapes (`"res://caf\u00e9.tscn"`) is read as the file it names. A raw string
(`r"..."`) that cannot hold the new path becomes an ordinary escaped one.

Two kinds of reference cannot be rewritten: paths built in code (`"res://levels/%d.tscn" % n`)
and relative preloads (`preload("icon.png")`). The load check after the move catches a script
that stops compiling because of one. A path built at run time only fails when the game runs.

Command line: `gdweaver deps game res://player.tscn [--references] [--recursive]`,
`gdweaver deps game --missing`, `gdweaver deps game --unused` and
`gdweaver mv game res://player.tscn res://characters/player.tscn`.

## Exporting a build

```python
result = gd.export_project("game", "linux", "dist/linux/mygame.x86_64")
print(result)    # linux release build from preset 'Linux': 2 file(s), 71.6 MB at ...; it ran headless without errors
gd.export_project("game", "windows", "dist/windows/mygame.exe")
gd.export_project("game", "web", "dist/web/index.html")
gd.export_project("game", "linux", "dist/mygame.pck", mode="pack")     # project data only, no templates
```

Godot's own exporter does the work (`--export-release`, `--export-debug`, `--export-pack`).
Around it GDWeaver:

- **picks the preset**: `preset="Name"` from `export_presets.cfg`, or the platform's runnable
  preset. If there is none, it adds one with Godot's defaults, as the editor's Export dialog would
  (`result.preset_created`). `options={"binary_format/embed_pck": True}` goes into a preset it
  creates. To change an existing preset, use `gd.export_presets("game").add(name, platform,
  options=..., overwrite=True)`. Other presets are kept byte for byte.
- **refuses before Godot runs** when the export templates are missing
  (`ExportTemplatesMissing`: `gdweaver templates --download` installs the official ones and checks
  their SHA-512), when a reference points at a missing file (`allow_missing=True` exports anyway),
  when there is no main scene, when the output is inside the project (the next export would pack
  it), and when the build files exist (`overwrite=True`).
- **exports into a staging folder**, and fails with Godot's own messages (`ExportFailed`, full log
  on `e.log`) when Godot exits with an error, logs an error or skips an expected file. A failed
  export leaves nothing behind, and an old build is replaced only when the new one passed.
  The replacement is transactional, with recovery on any exception (Ctrl+C included): the old
  files are moved aside and put back if a file fails to install. It is not crash-atomic. If the
  process is killed or the machine stops mid-install, the output folder can hold a mix of
  old and new files. The old ones are then in a `.gdweaver-export-old-<id>` folder next to it,
  whose `manifest.json` says where each belongs, and the next export warns about that folder.
  `gdweaver recover dist` lists such installs; `gdweaver recover dist --restore <id>` puts the
  previous build back (old files return, files the killed export added are removed) and
  `--discard <id>` deletes the old files and keeps the folder as it is. Restoring refuses to
  overwrite a file that belongs to neither build (a later export wrote it) unless `--force`
  is given. In Python: `gd.interrupted_exports(folder)`, `gd.restore_interrupted_export(folder,
  id)`, `gd.discard_interrupted_export(folder, id)`.
- **runs one export at a time** per project (they share `export_presets.cfg` and Godot's
  `.godot` folder) and one install at a time per output folder, across processes. A second
  export waits (up to `timeout`) instead of moving the first one's files. An install that is
  still running is never reported as interrupted.
- **checks the build**: nothing from GDWeaver is in the pack, and with `run=True` (the default)
  the Linux build or pack runs headless for `run_frames` frames without an engine error. A
  Windows build runs the same way under Wine when Wine is installed. A Web build is checked for
  its files (`.html`, `.js`, `.wasm`, `.pck`), not run in a browser.

Inside a session, `project.export(...)` takes the same arguments. It refuses while
`project.unsaved()` lists work the build would miss. On the command line:
`gdweaver export game --platform linux --platform windows --platform web` writes to
`dist/<platform>/`. Android, iOS and macOS exports are not supported yet.

## Speed

- Use `with project.batch():` around loops that create many nodes: one round trip instead
  of one per call.
- Use array-based APIs (`geometry.multimesh`, `array_mesh`, packed arrays) for bulk data.
- Wrap the whole build in a function and let `with gd.open_project(...)` close the engine
  even on errors.
