# GDWeaver

**Build native Godot 4 projects from Python, then throw the Python away.**

Supported: Godot 4.5, 4.6, 4.7 and 4.8 (other versions are refused). Linux; Python 3.10 to 3.14.

GDWeaver is a `bpy`-style authoring and automation layer for Godot. A Python script creates
and edits scenes, nodes, resources, materials, scripts and project settings, and drives
play-tests of the result. What ends up on disk is an ordinary Godot project (`.tscn`, `.tres`,
`.gd`, `project.godot`) that the stock editor opens and the stock binary runs, with no
dependency on this package.

> Status: **0.7.0a1 (alpha)**. The test suite runs against the real engine; see TEST_RESULTS.md.
> See [KNOWN_LIMITATIONS.md](https://github.com/rishugkp688/GDWeaver/blob/main/KNOWN_LIMITATIONS.md) before relying on it.

## Why this exists

Godot projects are normally built by hand in the editor. That is hard to script, hard to
review, and hard to regenerate. GDWeaver lets you treat a Godot project as **build output**:

- **Procedural and generated content.** Levels from ASCII maps, data tables or algorithms,
  baked into real scenes instead of being built at runtime.
- **Repeatable pipelines.** Regenerate a project, or part of one, from source with one command.
- **Automated testing.** Open a project, play it frame by frame, press inputs, and assert on
  game state from `pytest`.
- **Tooling and agents.** A typed, verified API that a script or coding agent can drive
  safely, without hand-writing `.tscn` text.

The goal is a simple contract: *Python creates a playable Godot game, and that game opens
and runs in an unmodified Godot editor without this library.* The five example games below
(two benchmarks and three complete 3D games) are built and checked that way in the test suite.

## What it is not

- **Not Python at game runtime.** Gameplay logic stays in GDScript. Python authors the
  project and tests it; it does not ship inside the game.
- **Not a scene-file writer.** GDWeaver never writes `.tscn` or `.tres` text by hand. Godot
  itself builds, saves and reloads every file, so Godot stays the source of truth.
- **Not an engine fork or plugin.** There is no GDExtension, custom build or MCP server. It
  drives the official editor binary through a small GDScript bridge.
- **Not an editor addon.** `gd.open_editor()` starts the editor with the bridge inside it,
  headless or with its window. It does not attach to an editor you opened yourself, because
  that would need an addon in your project, and GDWeaver installs nothing in projects.

## How it works

```
your_script.py ──JSON-RPC over 127.0.0.1──▶ godot --headless --script bridge.gd
   (gdweaver)                                  (stock Godot 4.5-4.8 editor binary)
                                                        │
                                                        ▼
                                          my_game/  .tscn  .tres  .gd  project.godot
```

The Python classes (`gd.Node3D`, `gd.BoxMesh`, … every runtime class: 893 on 4.5, 944 on 4.6, 954 on
4.7, 985 on 4.8) are generated from Godot's own `extension_api.json`, with `.pyi` stubs for IDEs and mypy. Every save is
reloaded and compared with what you authored; on any difference the old file is restored.

**This is a trusted local development tool.** The bridge listens on 127.0.0.1 only and uses
a fresh token per session, passed through the environment. Godot runs with your user
privileges, and anything the client sends runs with full engine access.

## Documentation

Start here:

- [Getting started](https://github.com/rishugkp688/GDWeaver/blob/main/docs/getting-started.md): install, `gdweaver doctor`, your first project in five minutes.
- [Concepts](https://github.com/rishugkp688/GDWeaver/blob/main/docs/concepts.md): sessions, proxies, value semantics, batches and the save checks.
- [Cookbook](https://github.com/rishugkp688/GDWeaver/blob/main/docs/cookbook.md): scenes, prefabs, materials, scripts, signals, input, UI, navigation and editing existing projects.
- [Python data](https://github.com/rishugkp688/GDWeaver/blob/main/docs/python-data.md): numpy to meshes, terrain, MultiMesh, images and curves; importing assets made by other libraries.
- [Testing](https://github.com/rishugkp688/GDWeaver/blob/main/docs/testing.md): play-tests from pytest, stock runs, screenshots, CI.
- [Rendering](https://github.com/rishugkp688/GDWeaver/blob/main/docs/rendering.md): render sessions, colour/depth/instance-id captures, visual regression tests.
- [Editor](https://github.com/rishugkp688/GDWeaver/blob/main/docs/editor.md): drive the Godot editor: scene tabs, selection, undoable edits, viewport captures.
- [Performance](https://github.com/rishugkp688/GDWeaver/blob/main/docs/performance.md): the scale benchmark and how to write fast builds.
- [Troubleshooting](https://github.com/rishugkp688/GDWeaver/blob/main/docs/troubleshooting.md): every error, its cause and the fix.

Reference:

- [KNOWN_LIMITATIONS.md](https://github.com/rishugkp688/GDWeaver/blob/main/KNOWN_LIMITATIONS.md): what is partial, unsupported or design-only.
- [TEST_RESULTS.md](https://github.com/rishugkp688/GDWeaver/blob/main/TEST_RESULTS.md): exact commands and results.
- [BINDING_COVERAGE.md](https://github.com/rishugkp688/GDWeaver/blob/main/BINDING_COVERAGE.md): what the generated bindings cover.
- [AGENTS.md](https://github.com/rishugkp688/GDWeaver/blob/main/AGENTS.md): rules for anyone, human or agent, changing this code.
- [CHANGELOG.md](https://github.com/rishugkp688/GDWeaver/blob/main/CHANGELOG.md): what changed.
- [HANDOFF.md](https://github.com/rishugkp688/GDWeaver/blob/main/HANDOFF.md): the M0 handoff, kept for its setup and check commands.

> One name everywhere: the project is GDWeaver, the package is `gdweaver`, you
> `import gdweaver as gd`, and the command is `gdweaver`. It is not on PyPI yet: install it
> from a checkout or from a wheel built with `pip wheel . --no-deps -w dist`.

## Install

    python -m venv .venv && .venv/bin/pip install -e '.[dev]'         # from a checkout (not on PyPI yet)
    export GODOT_BIN=/path/to/Godot_v4.6-stable_linux.x86_64        # Godot 4.5, 4.6, 4.7 or 4.8 editor binary (others are refused)
    gdweaver doctor                                                 # checks everything with a real session
    gdweaver new my_game                                            # a starter build script, built and play-tested
    gdweaver export my_game/game --platform linux                   # a build, checked by running it
    gdweaver skill --install .claude/skills                         # teach a coding agent to use it

## Quickstart (`examples/quickstart.py`, run by the test suite)

```python
import gdweaver as gd

with gd.open_project("my_game", create=True) as project:
    scene = project.new_scene("res://main.tscn", root=gd.Node3D(name="Main"))

    floor = scene.root.add(gd.StaticBody3D(name="Floor"))
    floor.add(gd.CollisionShape3D(shape=gd.BoxShape3D(size=(20, 0.2, 20))))
    floor.add(gd.MeshInstance3D(mesh=gd.BoxMesh(size=(20, 0.2, 20))))

    wood = gd.StandardMaterial3D(albedo_color=gd.Color("#a0703c"), roughness=0.8)
    box = scene.root.add(gd.RigidBody3D(name="Box", position=(0, 3, 0)))
    box.add(gd.CollisionShape3D(shape=gd.BoxShape3D()))
    box.add(gd.MeshInstance3D(mesh=gd.BoxMesh(material=wood)))

    box.position.y += 1          # bound value: writes position:y on the node, like GDScript
    scene.save()                 # owners set, packed, saved, reloaded and compared
    project.settings["application/run/main_scene"] = "res://main.tscn"

    with project.play() as game: # play-test inside the session
        game.advance(120, physics=True)
        assert game.find("Box").position.y < 1.0
```

Then run `godot --path my_game`. The game needs nothing from this package.

## Python's libraries, Godot's engine

Python's libraries compute the content, and Godot stores and runs it. `gdweaver.geometry`
turns numpy arrays into ordinary Godot resources, and packed arrays accept numpy directly:

```python
from gdweaver import geometry as geo

heights = erode(fbm_noise((257, 257)))                    # your numpy code
level.add(geo.terrain(heights, cell_size=1.5, material=ground, colors=colours_from_slope(heights)))
xf = geo.transforms(tree_positions, yaw=angles, scale=sizes)
level.add(gd.MultiMeshInstance3D(multimesh=geo.multimesh(pine, xf)))   # 1,500 trees, one round trip
tex = project.save_image(heights.astype("float32"), "res://terrain/height.exr")   # imported asset
```

Files written by other libraries (trimesh, Pillow, soundfile, ...) are imported mid-session
with `project.import_files()`. `examples/island/build.py` generates an island with fractal
noise, thermal erosion, slope-based colours and rejection-sampled forests, then play-tests it.
See [Python data](https://github.com/rishugkp688/GDWeaver/blob/main/docs/python-data.md).

![island](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/island.png)

## The 2D platformer benchmark

`python examples/platformer/build.py <new_folder>` generates a complete platformer entirely
from Python:
- Gameplay: player movement, jump and gravity, platforms, collectibles, score HUD and a following camera.
- Game flow: a pit (lose), a goal (win), an end screen with restart, and four scenes plus an autoload.
- Engine features: input actions, groups, and persistent signal connections.
- Logic: all native GDScript.

`tests/test_benchmark_platformer.py` checks the result:
- The stock editor imports it without errors.
- The stock editor opens and re-saves every scene unchanged.
- The stock binary plays it to the win screen with `-- --autopilot`.
- A scripted play session asserts movement, jump, coin pickup, score UI, camera follow, losing, restarting and winning.

Frames captured from the stock game are in `docs/evidence/`.

## The 3D dungeon benchmark

`python examples/dungeon/build.py <new_folder>` generates a top-down 3D dungeon crawler from
an ASCII map in the script:
- Gameplay: movement with a facing pivot, a sword swing, 5 gems, a key, a locked door that
  sinks open, two slimes that chase on line of sight and bite, health, and an exit.
- Game flow: lose at 0 HP, win at the exit, an end screen with restart, seven scenes plus an autoload.
- Engine features: shared `.tres` materials, wall runs merged into single bodies, lights,
  an environment, instance overrides (the autopilot route) and persistent signal connections.
- Autopilot: the build script computes a route with BFS (gems, then key, door and exit) and
  stores it on the player; `-- --autopilot` follows it and fights anything nearby.

`tests/test_benchmark_dungeon.py` checks the result the same way as the platformer: clean
import, unchanged editor re-save of every scene, an autopilot clear in the stock binary, and a
scripted play session covering movement, walls, combat, pickups, the locked and opened door,
losing, restarting and winning.

## HOLLOW CREEK: a 3D zombie shooter

`python examples/hollow_creek/build.py <new_folder>` generates a complete low-poly
first-person zombie survival shooter with one level, a crossroads at sundown:
- Gameplay: six waves of walkers, runners and brutes that rise from the ground and chase the
  player along a navmesh. Three hitscan weapons (sidearm, carbine, and a shotgun earned after
  wave 2) with spread, recoil, aim-down-sights and reloads. Headshots, sprint and stamina,
  health regeneration, ammo and medkit drops, and a supply crate that can be used once per wave.
- UI: a main menu over the live level (how to play, settings), a HUD (health, stamina, ammo,
  weapon slots, wave, score feed, dynamic crosshair, hit markers, damage arcs and vignette),
  a pause menu and a win/lose screen with stats. Settings and the best score are saved.
- Engine features: a flat-shading shader shared by ~70 saved materials, a global UI theme, MultiMesh
  forest and grass, CPU particles, a procedural sky with fog and glow, instance shader parameters,
  physics layers and 18 scenes. The gameplay is GDScript in `examples/hollow_creek/gd/`.

`tests/test_benchmark_hollow_creek.py` checks it: a clean import, an unchanged editor re-save
of all 18 scenes, an autopilot run in the stock binary from the menu through waves 5 and 6 to
the victory screen, and a scripted session (movement, a headshot kill, damage, the death screen).

![menu](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/hollow_creek_menu.png)
![gameplay](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/hollow_creek_play.png)

## RIDGELINE: a 3D racing game

`python examples/ridgeline/build.py <new_folder>` generates an arcade circuit racer with one
track, a 1.8 km mountain circuit at golden hour:
- Gameplay: six cars, with you starting fifth against five AI rivals that brake for corners from a
  baked speed profile, take the inside line and steer around traffic. Arcade VehicleBody3D handling:
  an engine curve, drag, downforce, grip assist, steering limited by speed, a handbrake for slides,
  and tyre smoke. Races are 1, 2, 3 or 5 laps with live positions, lap timing, wrong-way warnings
  and automatic or manual resets.
- UI: a 3D main menu with an orbiting showcase car, race setup (laps, rival pace), a garage with
  eight paints, video settings (quality presets, fullscreen, FPS) and controls. In the race there
  is a HUD (position, lap, timing, standings, minimap, drawn speedometer, start lights), three
  cameras, a pause menu and a results table. Settings, best lap and wins are saved.
- Engine features: the track, kerbs, verges, barriers, terrain with snow-capped mountains, the
  lake, trees and the car bodies are meshes generated in Python (`examples/ridgeline/trackgen.py`)
  and saved as ArrayMeshes. Custom shaders for the sky with clouds, asphalt, kerbs, terrain,
  foliage, water and car paint share a `.gdshaderinc`. It also uses MultiMesh forests and crowds,
  ACES tonemapping, volumetric fog, SSAO, SSIL, SSR, glow, Jolt physics, and gamepad support.

`tests/test_benchmark_ridgeline.py` checks it: track geometry, a clean import, an unchanged
editor re-save of all 8 scenes, an autopilot race in the stock binary from the menu through two
laps to the results screen, and scripted driving (start lights, throttle, steering, braking,
reset, rivals' progress, pause and quality presets).

![menu](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/ridgeline_menu.png)
![race](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/ridgeline_race.png)

## ARCANE ASCENT: a 3D platformer with magic spells

`python examples/arcane_ascent/build.py <new_folder>` generates a third-person low-poly
platformer with one level, the Sky Isles at golden hour:
- Gameplay: a young mage climbs from a meadow island over stepping stones, a ruined isle, a sky
  lake, windy cliffs, a moving platform and an updraft to an old tower, then spirals up it to the
  Dawn Crystal. Three spells are learned on the way: Firebolt (lights braziers that raise stones
  from the clouds, burns slimes and sentinels), Frost (freezes ice rafts on the lake to cross on,
  and enemies into blocks) and Wind Dash (an air dash across the widest chasm). It also has a
  double jump, coyote time, jump buffering, variable jump height, crumbling stones, mana, four
  hearts, checkpoints, 40 gems, a timer and a rank.
- UI: a main menu over the level (how to play, settings), a HUD (hearts, mana, gems, timer,
  spell slots, toasts), a pause menu and a summit screen. Settings and the best time are saved.
  Keyboard and mouse or a gamepad.
- Python does the parts that are awkward in Godot: the islands, rocks, clouds, trees and crystals
  are numpy meshes (`examples/arcane_ascent/islands.py`), and the build checks its own layout
  with a jump model, failing if any gap on the route can't be crossed with the moves the player
  has at that point.

`tests/test_benchmark_arcane_ascent.py` checks it: the layout check, a clean import, an unchanged
editor re-save of all 26 scenes, and an autopilot run in the stock binary from the menu through
the whole level to the summit screen, with real damage and no falls. It also starts a run from
checkpoint 3, checks the jump model against the engine, and runs a scripted session (movement,
the double jump, braziers and rising stones, killing a slime, the locked and then unlocked
Frost, an ice raft to stand on, falling into the lake, the Wind Dash, gems and the finish).

![menu](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/arcane_ascent_menu.png)
![lake](https://raw.githubusercontent.com/rishugkp688/GDWeaver/main/docs/evidence/arcane_ascent_lake.png)

## API overview

| Area | API |
| --- | --- |
| Projects | `gd.open_project(path, create=False, godot=None)`, `project.close()`, `project.restart()` |
| Classes | `gd.Node3D(name=..., position=...)`: every runtime class of the running version (944 on 4.6), generated from `extension_api.json`, with `.pyi` stubs for IDEs and mypy |
| Scenes | `project.new_scene(path, root)`, `project.open_scene(path, read_only=False)`, `scene.save()`, `node.add(child, name, **props)`, `node.find(path, cls)`, `node.find_all(cls)` |
| Resources | `project.load(path, cls)`, `project.save(res, path)`, `PackedScene.instantiate()` (edit-state instance by default) |
| Scripts | `project.scripts.create(path, source)` (compiled first; nothing is written on error), `node.script = script`, `node.vars.speed = 3`, script methods called directly: `player.take_damage(10, source="zombie")` (arguments checked against the script; `_private` methods through `node.call`) |
| Build order | `with project.scripts.deferred():` scripts may preload scenes and resources saved later in the block; at the end every such preload must have been saved |
| Settings | `project.settings[key] = value` / `update({...})`: only the edited lines change, which is verified after every write |
| Signals | `node.body_entered.connect(gd.Callable(target, "_method"))` (persistent, saved in the scene), `node.signal("custom")` |
| Values | `Vector2/3/4(i)`, `Color`, `Transform2D/3D`, `Basis`, `Quaternion`, `Rect2`, `AABB`, `Plane`, `Projection`, packed arrays, `NodePath`, `StringName`, `RID`, `Callable` |
| Batching | `with project.batch(): ...` runs all calls in one round trip; reads return refs that are filled in at commit |
| Play-testing | `with project.play(scene, user_args=["--wave=5"]) as game:` then `advance`, `seconds`, `press`, `release`, `wait_for(obj, signal)`, `wait_for_navigation()`, `find`, `scene`. `user_args` are what game code reads from `OS.get_cmdline_user_args()`; new arguments restart the engine. Also `gd.open_project(..., user_args=...)` and `project.restart(user_args=...)` |
| Navigation | `region.bake_navigation_mesh()` / `bake_navigation_polygon()` while authoring: baked through a script-free copy, saved with the scene, identical to Godot's own bake |
| Stock run | `project.run(frames=300, user_args=[...])` / `gd.run_project(path)`: the stock binary with no bridge |
| Screenshots | `project.screenshot(scene, at_seconds=[0.5, 3], out_dir="shots", user_args=(...))`: PNGs at fixed game times from the stock binary (Movie Maker, fixed fps; needs a display and a GPU) |
| Rendering | `gd.open_project(path, render=True)`, `project.renderer(size)`: `load`, `look_at`, `use_camera`, `frame`, `capture()` (colour), `capture_depth()` (metres), `capture_instances()` (object ids), `capture_all()` (all three, content frozen), `intrinsics()`; `game.capture()` during `play()` |
| Visual tests | `gdweaver.visual`: `assert_matches(image, golden)`, `compare`, `write_png`/`read_png` (numpy only), `colorize_ids`, `depth_to_png` |
| Editor | `gd.open_editor(path, headless=True)`: `edit_scene`, `save_scene`, `close_scene`, `selection`, `action()` (undoable steps: `set`, `call`, `add_child`, `remove`; all or nothing), `undo`/`redo`/`history` (a failed action is undone and cannot be redone), closing refuses unsaved tabs (an exception in the block keeps the editor open and writes recovery copies), `capture_viewport`, `files.move` with open tabs; bindings for the main editor classes (`EditorInterface`, `EditorSelection`, `EditorUndoRedoManager`, `EditorFileSystem`, ...) |
| Baked lighting | `VoxelGI.bake()` while authoring (render sessions), `editor.bake_lightmaps(node)` (windowed editor) and `editor.bake_occluders(node)`: Godot's own bakes, checked and saved |
| Imported models | `gdweaver.models`: `place(parent, scene, size=/height=/scale=, anchor=, model_yaw=, collision="box" \| "convex", overlay=)` fits a model to a known size and adds a collider; `bounds(node)` measures it |
| Scale | `python -m gdweaver.bench`: nodes, properties, a 200k-vertex mesh, 10k MultiMesh instances, memory, orphans, startup. `geometry.mesh_arrays` / `fetch_numpy` read large data as numpy |
| Materials | `mesh_instance.make_material_unique(surface)` |
| Input | `project.settings.input_actions({"jump": ["Space", "joy:0"], "fire": ["mouse:left"]})` |
| Assets | `project.import_files()` imports files added mid-session; `project.save_image(array_or_image, "res://t.png")` writes, imports and returns a Texture2D |
| numpy | `gd.PackedVector3Array(np_array)`, `.to_numpy()`; `gdweaver.geometry`: `array_mesh`, `terrain`, `heightmap_mesh`/`_shape`, `transforms`, `multimesh`, `image`, `texture`, `curve3d`, `mesh_arrays`, `fetch_numpy` |
| MultiMesh | `set_instance_transform/_2d/_color/_custom_data` work while authoring (written into `buffer`) |
| Command line | `gdweaver doctor / new / play / edit / run / import / screenshot / export / recover / templates / deps / mv / docs / skill` (also `python -m gdweaver`) |
| Existing projects | `gd.project_files(path)` (or `project.files`): `dependencies(path, recursive=)`, `references_to(path)`, `missing()`, `unreferenced()`, `move(src, dst)`. The graph matches Godot's `ResourceLoader.get_dependencies`; a move keeps UIDs and import settings, rewrites every reference, and is undone unless Godot loads everything it loaded before |
| Export | `gd.export_project(path, "linux" \| "windows" \| "web", output, mode="release" \| "debug" \| "pack")` or `project.export(...)`: Godot's exporter, with presets, template, reference and output checks before it runs, and the build run headless after (Windows under Wine when present). `gd.export_presets(path)` reads and adds presets; `gd.install_templates()` installs the official templates; parallel exports wait for each other; `gdweaver recover` restores the previous build after a killed install |
| Coding agents | `gdweaver skill`: a SKILL.md for coding agents, tested against the package (its build script runs, every name it uses exists) |
| UI layout | `control.set_anchors_preset(gd.Control.PRESET_FULL_RECT)` before or after parenting, under any parent; children of Containers need no `layout_mode` (Godot saves 2) |

### Value semantics (read this)

`node.position` returns a **view bound to the property**, not a copy:

- `node.position.y += 1` and `p = node.position; p.y = 2` both move the node. Each component write is sent as `set_indexed("position:y")`, so a stored view never writes back stale components.
- `a.position = b.position` copies the value.
- Use `node.position.copy()` for a detached value.
- Views are unhashable. Equality compares current values.

These cases are covered by VB-01…VB-07 and the extra scenarios in `tests/test_objects.py`.

### Safety rules the SDK enforces

- **Saving.** A scene is reloaded after saving and compared with the authored tree: properties, nodes, owners, groups and connections. On any difference the previous file is restored and `BatchError` is raised.
- **Embedded copies.** Saving refuses to embed a copy of a sub-resource that belongs to another file, such as an imported mesh. Godot would otherwise silently write a duplicate.
- **Opening scenes.** `open_scene` re-saves the scene to a temporary file first. If Godot would not reproduce it exactly, the scene is refused with `SceneNotSafeToEdit`, and `read_only=True` still allows inspection.
- **Overwriting.** New scenes, scripts and resources never overwrite a different existing file unless `overwrite=True`. Opened scenes are backed up before saving.
- **Imported materials.** Editing a resource that comes from an imported asset raises `SharedResourceEdit`. Call `make_material_unique()` instead.
- **Engine errors.** Godot errors during an operation fail that operation with the engine's message. Nothing is swallowed.

## Layout

- `gdweaver/project.py`: authoring API (Project, Scene, Scripts, Settings, Game, node helpers).
- `gdweaver/geometry.py`: numpy to meshes, terrain, MultiMesh, images and curves.
- `gdweaver/render.py`, `gdweaver/visual.py`: captures in render sessions, PNG and golden-image comparison.
- `gdweaver/editor.py`: the Godot editor driven from Python, including the lightmap and occluder bakes.
- `gdweaver/models.py`: placing imported models at a known size, with colliders.
- `gdweaver/bench.py`: the scale and performance benchmark (`python -m gdweaver.bench`).
- `geo/`: **GDWeaver Geo**, a separate prototype package (`gdweaver-geo`): OpenStreetMap buildings and roads on SRTM terrain, as Godot scenes.
- `gdweaver/cli.py`: the `gdweaver` command.
- `gdweaver/files.py`: the project reference graph and reference-updating moves.
- `gdweaver/export.py`: export presets, templates and builds.
- `gdweaver/skill/SKILL.md`: the agent skill (`gdweaver skill`).
- `gdweaver/objects.py`: object proxies, generated classes, bound value views, signals, batches.
- `gdweaver/bindings/`: generated metadata (`v4_5.json.gz` to `v4_8.json.gz`), stubs (`v4_5.pyi` to `v4_8.pyi`), report and verification results.
- `gdweaver/generate.py`: `python -m gdweaver.generate --godot $GODOT_BIN` regenerates the bindings.
- `gdweaver/verify.py`: `python -m gdweaver.verify` checks the bindings against the engine and writes BINDING_COVERAGE.md.
- `gdweaver/ledger.py`: the usage ledger behind BINDING_COVERAGE.md (`GDWEAVER_LEDGER=<dir>`).
- `gdweaver/roundtrip.py`: values for the verifier's property write round trip.
- `gdweaver/errors.py`: every exception the SDK raises (`GDWeaverError` and its subclasses).
- `gdweaver/runtime.py`, `transport.py`, `variant.py`, `engine.py`: the low-level session, wire protocol, codec and launcher. These are still usable directly; see `examples/poc.py`.
- `gdweaver/bridge/gdweaver_bridge.gd`: the bridge GDScript, run with `--script` from gdweaver's cache folder, never from the project. The same script serves headless, render and editor sessions.

## Tests

    GODOT_BIN=... .venv/bin/python -m pytest -q

Every engine test runs the real Godot binary. See TEST_RESULTS.md.

## License

MIT. See [LICENSE](https://github.com/rishugkp688/GDWeaver/blob/main/LICENSE).
