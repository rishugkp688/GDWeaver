# Concepts

Read this page once. It explains the few ideas that make the rest of the API predictable.

## The engine does the work

```
build.py ──JSON-RPC over 127.0.0.1──▶ godot --headless --script bridge.gd   (stock Godot 4.5-4.8)
                                                 │
                                                 ▼
                                   game/  .tscn  .tres  .gd  project.godot
```

`gd.open_project()` starts the stock Godot binary headless with a small GDScript bridge.
Python sends operations ("create a MeshInstance3D", "set its mesh", "save this tree as
res://main.tscn") and Godot carries them out. Godot writes every file itself, with
`ResourceSaver` and `PackedScene`, exactly as the editor would. GDWeaver never writes `.tscn`
or `.tres` text, so the files are always valid.

When the `with` block ends, the engine stops and the bridge is removed. Nothing from GDWeaver
stays in the project. This is tested for every example.

## Sessions and proxies

```python
with gd.open_project("game", create=True) as project:
    box = gd.MeshInstance3D(name="Box")        # created in the engine now
    box.mesh = gd.BoxMesh(size=(2, 1, 1))      # one round trip
    print(box.mesh.size)                        # Vector3(2.0, 1.0, 1.0), read from the engine
```

`box` is a **proxy**: a Python handle to an object that lives in the Godot process. Property
reads and writes and method calls go to the engine. Proxies belong to their session; after
`project.close()` or `project.restart()` they are dead, and using one raises `SessionClosed`.

Names are Godot's own. Anything in the [Godot class reference](https://docs.godotengine.org/en/stable/classes/)
works the same way:

| GDScript | Python |
| --- | --- |
| `var n = Node3D.new()` | `n = gd.Node3D()` |
| `n.name = "Player"` | `n.name = "Player"` or `gd.Node3D(name="Player")` |
| `parent.add_child(n)` | `parent.add(n)`, which also returns `n` |
| `n.get_node("Body/Mesh")` | `n.find("Body/Mesh")` (or a bare name, searched below `n`) |
| `Mesh.PRIMITIVE_TRIANGLES` | `gd.Mesh.PRIMITIVE_TRIANGLES` |
| `KEY_SPACE` | `gd.KEY_SPACE` |
| `Input.is_action_pressed("x")` | `project.Input.is_action_pressed("x")` (singletons hang off the project) |
| `n.my_script_var` | `n.vars.my_script_var` |
| `n.my_script_method(1)` | `n.my_script_method(1)` (checked against the script's signature) |

Misspelled names raise immediately, with a suggestion: `gd.Node3D(positon=...)` gives
"Node3D has no property 'positon'. Did you mean 'position'?".

## Values

`gd.Vector3`, `gd.Color`, `gd.Transform3D` and the other built-in types are immutable Python
values with Godot's math (`length()`, `normalized()`, `looking_at()`, operators), so most
calculations run locally without a round trip. Tuples are accepted wherever a value type is
expected: `position=(0, 1, 0)`. The local math is checked against the engine's answers
(tests/test_math_parity.py) and follows Godot's rules, including the odd ones:
`Vector2i(3, 4) * 0.5` is a `Vector2`, `Vector2i(-7, 7) / 2` truncates to `Vector2i(-3, 3)`,
and `-Color` is the inverted colour. Python computes in double precision and Godot in float32,
so results agree to about five significant digits. For a method Godot has and the Python
type does not, ask the engine: `project.session.vcall(v, "slerp", other, 0.5)`.

Properties that hold a value type return a **view bound to the property**, which behaves like
GDScript:

```python
node.position.y += 1        # moves the node (writes position:y)
p = node.position
p.x = 5                     # also moves the node
saved = node.position.copy()   # a detached value
```

Packed arrays (`gd.PackedVector3Array`, `gd.PackedFloat32Array`, ...) are Python lists that
also accept numpy arrays and give one back with `.to_numpy()`. Numeric packed arrays travel
as raw bytes, so a 200,000-vertex mesh takes about a second. See [Python data](python-data.md).

## Batches: one round trip for many calls

Each operation outside a batch is one round trip, well under a millisecond. That is fast,
but loops over thousands of objects add up. A batch sends the whole block at once:

```python
with project.batch():
    for i in range(1000):
        level.add(gd.MeshInstance3D(mesh=rock, position=(i, 0, 0)))
```

Inside a batch, reads return a deferred `Ref` whose `.value` is filled in when the block
ends. Compound updates (`node.position.y += 1`) need the current value, so they are refused
inside a batch with an explanation. If an operation fails, the batch stops there and raises
`BatchError` with the operation's index, and the earlier results are kept.

## Scenes and saving

```python
scene = project.new_scene("res://level.tscn", root)    # refuses to overwrite a different file
scene.save()
scene = project.open_scene("res://level.tscn")          # edit an existing scene
```

`save()` makes the tree persistable the way the editor would: it sets every node's `owner`,
packs and saves it, then **loads the file back and compares** properties, nodes, groups and
signal connections with what you authored. If anything differs, the previous file is restored
and the error lists the differences. When `save()` returns, the file on disk is exactly what
you built.

Other safety rules:

- **No silent overwrites.** New scenes, scripts, resources and images refuse to replace a
  different existing file unless you pass `overwrite=True`. Opened scenes are backed up
  (to the cache folder) before their first save.
- **Opening is checked.** `open_scene()` first re-saves the scene to a temporary file. If Godot
  would not reproduce it exactly, you get `SceneNotSafeToEdit` instead of a damaged file.
  `read_only=True` still allows inspection.
- **Imported assets are not edited silently.** Changing a material that belongs to an
  imported `.glb` raises `SharedResourceEdit`. Use `mesh_instance.make_material_unique()`.
- **Engine errors are never swallowed.** An error Godot logs during an operation fails that
  operation with Godot's own message (`EngineError`). Warnings arrive as Python
  `GodotWarning`s.

## Scripts

Gameplay code is GDScript. Python does not run inside the shipped game, by design: the game
must not depend on Python.

```python
script = project.scripts.create("res://player.gd", PLAYER_SOURCE)   # compiled first
player.script = script
player.vars.speed = 8            # @export / member variables
```

`scripts.create()` compiles the source before writing anything. A syntax error raises
`ScriptError` with line numbers, and nothing is written. When scripts `preload()` scenes that
are saved later in the build, wrap the block in `with project.scripts.deferred():`.

## Play-testing inside the session

```python
with project.play("res://main.tscn") as game:
    game.press("jump")
    game.seconds(0.5)
    assert game.find("Player").position.y > 1
```

The scene runs in the same engine. You can advance frames, press input actions, wait for
signals, read any node, call script methods and assert on game state. See [Testing](testing.md).

## Restarts

Godot reads autoloads, `class_name` registrations and command-line user arguments once, at
startup. After changing those, call `project.restart()`. The settings API warns you when this
is needed. Proxies from before the restart belong to the old session.

A restart loses everything that exists only in the engine, so `project.restart()` (and
`play(user_args=...)` with new arguments) first calls `project.unsaved()` and refuses with
`UnsavedChanges` if it lists anything:

```python
report = project.unsaved()      # empty (falsy) when a restart loses nothing
print(report)                   # scene res://level.tscn: 2 line(s) differ from the file, ...
project.restart(discard_unsaved=True)   # restart anyway
```

The report compares with the files, so a change you undo counts as saved. It covers scenes
from `new_scene`, `new_inherited_scene` and `open_scene` (never saved, or re-saving
differently), `.tres` files saved with `project.save()` and changed since, node trees you
created that are in no scene, and project settings set in memory but not in `project.godot`.
It does not see resources that were never saved, binary `.res`/`.scn` files, or what game code
changes during `play()`.

## What the SDK is not

- Not Python at game runtime (GDScript runs the game).
- Not an editor plugin or engine fork (the stock binary, unmodified).
- Not attached to an editor you opened yourself. Sessions are headless by default;
  `render=True` gives a session a window for captures, and `gd.open_editor()` starts its own
  editor (headless or windowed, see [Editor](editor.md)). Run `gdweaver edit` on the output
  whenever you like.
