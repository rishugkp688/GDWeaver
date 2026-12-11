# Changelog

## Unreleased: 0.4 coverage and correctness

### Added
- Usage ledger (`godot_sdk.ledger`). With `GODOT_SDK_LEDGER=<dir>`, every committed batch
  records each `new`/`call`/`call_static`/`get`/`set` against the class that declares the member,
  with its outcome (ok, warned, failed). Operations after a failure and batches with an unknown
  outcome are not recorded; script members are counted separately as unresolved. Each Python
  process writes `ledger-<pid>.json`.
- `python -m godot_sdk.verify --report-only [--ledger <dir>]` merges a ledger run and rewrites
  the report without running the engine.
  BINDING_COVERAGE.md gains a measured "Exercised through the bridge" section in place of the
  hand-written list of classes whose methods the tests call, and
  `bindings/<tag>.coverage.json.gz` holds one record per generated method and property.
- `tests/test_ledger.py` (6 tests).

### Fixed
- `project.IP` and `project.NavigationServer2D` came back as plain `Object` proxies, so none of
  their generated methods could be called: Godot's instances are of classes ClassDB does not
  expose (`IPUnix`, `GodotNavigationServer2D`). Singletons now always get their own proxy class.
  The first ledger run found it (`get_maps` was recorded on Object).

## Unreleased: ARCANE ASCENT platformer example

### Added
- `examples/arcane_ascent/`: a third-person low-poly 3D platformer with three spells (Firebolt,
  Frost, Wind Dash), one level of floating islands, menus, HUD, pause and a summit screen.
  The islands, rocks, clouds and crystals are numpy meshes (`islands.py`), and the build fails
  if its jump model finds a gap on the route that can't be crossed. Test hooks: `--autopilot`
  (follows a route of Marker3D nodes with metadata), `--god`, `--checkpoint=N`, `--capture=<dir>`.
- `tests/test_benchmark_arcane_ascent.py` (9 tests).

## 0.3.0.dev0: stability, Python data, docs and the gdweaver command

### Added
- `godot_sdk.geometry` (needs numpy): `array_mesh` (smooth or flat normals, UVs, colours,
  several surfaces), `terrain` / `heightmap_mesh` / `heightmap_shape` (mesh plus a matching
  HeightMapShape3D collider), `transforms` and `multimesh` (instances from arrays in one round
  trip), `image` / `texture`, and `curve3d`. Tested in `tests/test_python_data.py`, including a
  raycast check that the collider sits at the array's heights and an editor re-save.
- Packed arrays accept numpy arrays and return them with `.to_numpy()`.
- `project.import_files()` runs Godot's import step mid-session (no restart), and
  `project.save_image(array_or_image, "res://x.png|.exr|.webp|.jpg")` writes, imports and
  returns a Texture2D.
- `project.settings.input_actions({"jump": ["Space", "joy:0"], ...})`: input actions from key,
  mouse, joypad button and axis names.
- `game.wait_for_navigation()`: waits until every navigation map has synced its regions.
- The `gdweaver` command (`python -m godot_sdk`): `doctor` (checks the setup with a real
  session), `new` (starter build script with a play-test), `play`, `edit`, `run`, `import`,
  `screenshot`. Tested in `tests/test_cli.py`.
- `examples/island/build.py`: fractal noise, thermal erosion, slope colours, rejection-sampled
  forests and an EXR heightmap, play-tested; `tests/test_example_island.py`.
- `docs/`: getting started, concepts, cookbook, Python data, testing and troubleshooting.
- Optional dependency groups `numpy` and `dev` (now includes numpy).

### Changed
- Wire protocol 3: numeric packed arrays (int, float, vector and colour) travel as base64 of
  their little-endian bytes instead of one tagged string per number. Decoding the old form is
  still supported. Value types are built without re-validation when decoded, which makes
  200,000-element arrays about twice as fast.
- MultiMesh `set_instance_transform` / `_2d` / `_color` / `_custom_data` and their getters,
  called from Python, edit the `buffer` (see KNOWN_LIMITATIONS). Before, they did nothing.

### Fixed
- `tests/test_navigation.py`: path queries waited a fixed 3 physics frames, and failed about one
  run in three because Godot 4.6 syncs navigation maps asynchronously. They now wait for the
  maps to sync, as does the stock-game path script (up to 120 frames). 8 of 8 runs passed.
- RIDGELINE: glancing barrier hits tipped the car. A bench of 24 hits (50-110 km/h, 8-25
  degrees, both sides) measured up to 54 degrees of roll (about 50 at 70 km/h and 15 degrees).
  `car.gd` now has a roll stabiliser (a spring-damper about the forward axis, 30 and 8 per kg).
  Worst case is now 17 degrees. `test_barrier_hits_stay_upright` checks four hits stay under 30.

## Unreleased: RIDGELINE racing example

### Added
- `examples/ridgeline/`: a 3D arcade racing game (track, terrain, trees and cars generated as
  meshes, five AI rivals, menus, HUD, results) and `tests/test_benchmark_ridgeline.py` (8 tests).

### Found
- MultiMesh `set_instance_transform()`/`set_instance_color()` do nothing in the headless
  authoring engine; assigning `buffer` works and saves (KNOWN_LIMITATIONS.md).
- Godot shader includes: a local variable in an included function that shares its name with a
  uniform of the including shader resolves to the uniform, so the GPU compile fails. The
  RIDGELINE include prefixes its locals.

### Fixed
- HOLLOW CREEK: all seven of its MultiMeshes were saved empty, not only the fence posts: the
  outer forest (299 pines and 57 round trees, five MultiMeshes), 900 grass tufts and 96
  fence posts. `_multimesh()` now assigns `buffer`, and `test_generated_files`
  checks that each saved buffer holds `instance_count` instances.
- RIDGELINE: the car rolled over under full steering lock. Its centre of mass was too high for
  its grip (y = 0.36, now 0.15), and the speed-limited steering angle had a 0.07 rad floor that
  asked for far more than the 1.9 g the tyres are tuned for above about 27 m/s (now 0.02 rad).
  This made `test_driving` fail by chance at its braking check, with the car on its side.
  `test_driving` now checks that the car stays upright through a right-then-left steer.

## Unreleased: day-to-day API (from the HOLLOW CREEK review)

### Added
- **Script methods on proxies.** `player.take_damage(10, source="zombie")` calls the attached
  script's method. Arguments are checked against the script's signature: count, keyword names
  mapped onto GDScript's positional parameters, and defaults taken from the script. Inherited
  script methods resolve; calls inside `project.batch()` are deferred. Names starting with `_`
  still go through `node.call("_name")`. The method list is cached per object and dropped when
  the object's script is replaced or any script is recompiled.
- **`project.scripts.deferred()`.** Inside the block, a script that preloads a `res://` scene or
  resource that does not exist yet still compiles: an empty in-memory stand-in takes the path in
  Godot's cache, and nothing is written for it. Saving the real file (`scene.save()`,
  `project.save()`) drops the stand-in and recompiles the scripts waiting on it. At the end of the
  block, ScriptError names any preload that was never saved. `project.load()` of a stand-in path
  raises FileNotFoundError. Outside the block, a missing-preload ScriptError now points to it.
- **`project.screenshot()` / `gd.screenshot()`.** PNGs at given game times
  (`shot_2.5s.png`), from the stock binary with Movie Maker at a fixed frame rate, so they can be
  repeated. Unwanted frames are deleted while the game runs. Existing files are kept unless
  `overwrite=True`. `user_args` are passed to the game.
- `tests/test_dx.py` covers all three; the HOLLOW CREEK play-test now calls `player.take_damage(...)`.
- `tests/test_layout.py`: Control layout modes in every parent context (scene root, CanvasLayer,
  Node2D/3D, SubViewport, Control, nested Containers, instanced UI scenes, presets before and after
  parenting, reparenting, editing an opened scene), checked in the saved text, by an editor re-save
  and in the running game.

- **Baking navigation while authoring.** `NavigationRegion3D.bake_navigation_mesh()` and
  `NavigationRegion2D.bake_navigation_polygon()` work on authored regions, through a script-free
  copy of the scene that is in the tree for two frames (new bridge op `bake_navigation`,
  capability `navigation.bake`). They return `{"polygons", "vertices", "in_tree"}` and warn on
  an empty result or a navigation resource that is its own file. In a running scene,
  `on_thread=True` is still Godot's threaded bake. HOLLOW CREEK now ships its navmesh pre-baked
  (`world.gd` bakes only if a scene comes without one). `tests/test_navigation.py` has 9 tests.
- **User arguments.** `project.play(user_args=[...])`, `gd.open_project(user_args=...)`,
  `project.restart(user_args=...)`, `project.run(user_args=..., extra_args=...)` and
  `gd.run_project(user_args=...)`. New arguments restart the engine, and a GodotWarning counts
  authored trees that were never saved. The bridge's `orphans` op reports `unsaved_roots`.
  `tests/test_user_args.py` has 6 tests, and HOLLOW CREEK is play-tested with `--god --wave=4`.

### Fixed
- **False `layout_mode adjusted 1→3` warning.** `set_anchors_preset()` (and `layout_mode = 0/1`)
  on a Control with no parent Control no longer warns. Godot reports 3 there but keeps the
  stored Anchors mode, which is saved (mode 1) as soon as the node is under a Control.
  `layout_mode` warnings that remain point at real mistakes: a preset or mode other than 2 on a
  Container child, which the Container ignores, or 2 on a node with no parent Control.
- **Save check refused Control subclasses with a preset and no parent Control** (a `ColorRect` or
  `PanelContainer` scene root, a `MarginContainer` under a CanvasLayer): "anchors_preset is 15,
  saved as 0". The file was correct (the editor writes, loads and keeps the same text); outside
  the editor Godot reads the preset back as 0 because `layout_mode` 3 equals the subclass default
  and is not written. The check now accepts the preset when all four anchors match.

### Verified, no change needed
- **Container children need no `layout_mode`.** Godot saves `layout_mode = 2` for every child of a
  Container whatever the order of building. The HOLLOW CREEK build no longer sets it by hand, and
  all 107 generated files are identical to the previous build (117 nodes get `layout_mode = 2`).

## 0.2.0.dev0: M0.5 hardening and M1

### Added
- **M1c authoring API:**
  - `gd.open_project` / `create_project`
  - `Project.new_scene`, `open_scene` (with a fidelity check), `load`, `save` and `batch`
  - `play` (play-testing with input, frames and signal waits) and `run` (stock binary)
  - `Scene.save` with backups; `Scripts.create` (compiled first); `Settings` (diff-guarded writes; input actions refreshed)
  - `node.add`, `find`, `find_all`; `PackedScene.instantiate()` in edit-state mode
  - `Control.set_anchors_preset` and `set_anchors_and_offsets_preset`, matching the editor's layout mode and grow directions
  - `MeshInstance3D.make_material_unique`
- **M1b generated bindings:**
  - `python -m godot_sdk.generate` builds `bindings/v4_6.json.gz` (lazy-loaded) and `v4_6.pyi` stubs from `extension_api.json`.
  - All 944 runtime classes, with enums as IntEnum/IntFlag, constants, signals, typed defaults and static methods.
  - `python -m godot_sdk.verify` checks the bindings against ClassDB and writes BINDING_COVERAGE.md.
- **M1a object model:**
  - Proxies with an identity map, GC-driven release, session binding, and placeholders inside batches.
  - Typed errors with name suggestions.
  - `NotInSceneTree` for tree-only calls.
  - `node.vars` for script variables; `node.signal(...)`, `connect`, `emit`.
- **M1d value semantics:** property-bound value views. Component writes use `set_indexed`, so
  stale snapshots never overwrite other components. Covered by VB-01…VB-07 and the extra scenarios.
- `RID` and standard `Callable` round-trip.
- Examples: `examples/quickstart.py`, `examples/platformer/build.py` (the 2D platformer benchmark) and
  `examples/dungeon/build.py` (the 3D dungeon benchmark, `tests/test_benchmark_dungeon.py`) and
  `examples/hollow_creek/build.py` (HOLLOW CREEK, a 3D zombie shooter, `tests/test_benchmark_hollow_creek.py`).
- Experimental `engine.capture_frames()` (Movie Maker, windowed).
- Docs: README, AGENTS, KNOWN_LIMITATIONS, TEST_RESULTS, BINDING_COVERAGE.

### Fixed
- B-01…B-09 from HANDOFF.md, with regression tests in `tests/test_hardening.py`:
  - non-blocking sends
  - any number of signal arguments
  - typed arrays
  - exact int64 and doubles
  - engine error capture
  - frame limits and protocol version
  - startup timeout and import
  - cleanup after crashes and kills
  - AT-02, AT-13 and AT-15 implemented
- **Batch refs off by one.** Pending releases were sent as op 0, which shifted batch-local
  `$r` refs, so a batch that created a temporary resource could fail. Releases now travel in a
  separate `release` field.
- **Empty `PackedByteArray`.** It made `Marshalls.raw_to_base64` log an engine error, which
  also destabilised later operations in the verifier run. It is now encoded as `""`.
- **Silent embedded copies.** Instantiating a sub-scene with `GEN_EDIT_STATE_DISABLED`
  (the old default) made `PackedScene.pack` embed copies of imported sub-resources without
  warning. Instantiation now defaults to `GEN_EDIT_STATE_INSTANCE`, and saves refuse embedded
  copies, restoring the old file.
- **Save checks.** Saves now verify persistent connection counts (sub-scene connections
  excluded) and node groups. A group added without `persistent=true` used to be dropped
  silently on save.
- Script-result encoding errors are now attributed to the operation that produced them.
- The `BYE` line reports the number of objects freed at exit.

### Changed (deviations from the design document, with reasons)
- **`signal.connect` defaults to `CONNECT_PERSIST`.** Connections made while authoring are
  meant to be saved; without the flag Godot drops them silently.
- **`PackedScene.instantiate()` defaults to `GEN_EDIT_STATE_INSTANCE`.** See Fixed. This is what
  the editor does.
- **Bound views are lazy and live.** They read on access and write single components through
  `set_indexed`, instead of caching a value and writing the whole struct. This rules out the
  stale-overwrite case the design document warned about.
- **Settings are written immediately, guarded by a diff check.** Writing them only at
  `close()` would lose them on a crash, and `ProjectSettings.save` rewrites the header and
  `config/features`, so the guard allows exactly those changes plus the edited keys.
- **Releases travel as a separate parameter** (see Fixed).
