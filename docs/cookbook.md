# Cookbook

Short recipes for common tasks. All of them assume:

```python
import godot_sdk as gd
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
- Autoloads and `class_name` scripts need a restart before other scripts can use their names:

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
querying paths, because Godot 4.6 syncs navigation maps asynchronously.

## Editing an existing project

```python
with gd.open_project("existing_game") as project:
    scene = project.open_scene("res://levels/level1.tscn")
    scene.root.find("Boss").vars.health = 500
    scene.save()
```

`open_scene` refuses (with `SceneNotSafeToEdit`) any scene that Godot would not re-save
exactly, so your scene is never damaged. `read_only=True` opens it for inspection only.
Before the first save, a backup is written to `~/.cache/godot_sdk/backups/`.

## Imported assets

```python
(project.path / "models").mkdir(exist_ok=True)
shutil.copy("ship.glb", project.path / "models" / "ship.glb")
project.import_files()
ship = project.load("res://models/ship.glb", gd.PackedScene).instantiate()
level.add(ship, name="Ship")
ship.find("Hull").make_material_unique(0)      # then edit that copy freely
```

## Speed

- Use `with project.batch():` around loops that create many nodes: one round trip instead
  of one per call.
- Use array-based APIs (`geometry.multimesh`, `array_mesh`, packed arrays) for bulk data.
- Wrap the whole build in a function and let `with gd.open_project(...)` close the engine
  even on errors.
