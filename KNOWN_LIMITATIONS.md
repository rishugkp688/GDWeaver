# Known limitations (0.3.0.dev0)

Status words: **verified** = tested against the real Godot 4.6 binary; **partial** = works
for the tested cases, with known gaps; **unsupported** = refused with an error;
**design-only** = described, not built; **blocked** = needs something not available here.

## Engine and platform

- **Godot 4.6 only (verified).** The shipped bindings are `v4_6`. Other versions need
  `python -m godot_sdk.generate --godot <binary>` and a new tag, and have not been tested.
- **Linux only (verified).** Windows and macOS have not been run. The launcher and paths are
  written portably, but that is untested.
- **One session per project at a time (verified, B-08).** A second session is refused until
  the first one closes.

## Authoring

- **Game logic is GDScript (by design).** Python authors projects and drives play-tests.
  It does not run inside the shipped game. Virtual methods (`_ready`, `_process`, …) cannot
  be overridden from Python.
- **Autoloads and `class_name` scripts need `project.restart()` (verified engine behaviour).**
  Godot binds these names at startup. A script that refers to a new autoload fails to compile
  until a restart, and the error message says so. `settings[...]` warns when an autoload changes.
- **Partial: editing existing scenes.** `open_scene` re-saves the scene to a temporary file
  and refuses it with `SceneNotSafeToEdit` if Godot would not reproduce it exactly.
  `read_only=True` still allows inspection. Tested scene shapes:
  - scenes the SDK created
  - instanced sub-scenes with added children
  - changed original children (edited in editable-children mode, or rejected)
  - surface material overrides on imported glTF instances

  Not tested: inherited scenes (`[gd_scene ... inherits]`), scenes with editor-only metadata
  that does not round-trip, and scenes saved by much older Godot versions. Expect a refusal,
  not corruption.
- **MultiMesh instance data (verified engine behaviour, handled).** The SDK drives Godot
  headless, and the dummy renderer ignores `set_instance_transform()`, `set_instance_color()` and
  `set_instance_custom_data()`. Called from Python, these are redirected into the MultiMesh
  `buffer`, which Godot keeps and saves. Instances never set are identity transforms, white,
  with zero custom data. GDScript that calls them in a headless play session still loses them.
  Tested in `tests/test_python_data.py`, including a stock-binary run that reads the instances.
- **Embedded ImageTexture is not stable under an editor re-save (verified engine behaviour).**
  The editor gives the texture's Image a new sub-resource id on every save. `geometry.texture()`
  makes such a texture. Use `project.save_image()` (an imported PNG/EXR) for projects people
  also edit in the editor.
- **Navigation maps sync asynchronously (verified engine behaviour).** In Godot 4.6, path
  queries in the first frames of a scene return nothing. In play-tests, call
  `game.wait_for_navigation()` first. A fixed 3-frame wait made a test fail about one run in three.
- **Unsupported: removing nodes that come from an instanced scene.** The save is refused,
  with an explanation. Godot's own format can express it, but it was not verified.
- **Unsupported: silent edits to imported resources.** Changing a material or mesh owned by an
  imported asset raises `SharedResourceEdit`. Use `make_material_unique()`, which was verified
  to persist as a surface override and to run in stock Godot.
- **Partial: no editor-mode operations.** UIDs, moving or renaming files with reference
  fix-ups, and `EditorInterface` are not available. Importing runs `godot --editor --import`
  as a subprocess, also mid-session with `project.import_files()`. A file imported mid-session
  is referenced by path without its `uid=`, because the running session loaded its UID cache at
  startup. Godot resolves it by path, and the editor adds the UID on its next save.
- **Settings are written per call.** Each `settings[...] =` or `update()` saves
  `project.godot` immediately, guarded by a diff check. Settings writes are not part of a
  scene-save transaction.
- **Signals connect to `gd.Callable(object, "method")` only.** You cannot connect a Python
  function. To react from Python, use `game.wait_for(obj, "signal")`. Connections default to
  `CONNECT_PERSIST`, so they are saved. Pass `flags=0` for a runtime-only connection.
- **Callables:** only standard object-plus-method Callables with no bound arguments
  round-trip. Lambdas, bound and custom Callables, and `Signal` values cross as opaque values
  and are refused when sent back.
- **Verified: baking navigation while authoring.** Godot can only bake a region inside a
  SceneTree, and authored nodes are not in one. `region.bake_navigation_mesh()` /
  `bake_navigation_polygon()` therefore bake through a copy of the authored scene made with
  `Node.duplicate(DUPLICATE_GROUPS)`: no scripts, no signals, no re-instancing. The copy is added
  under the tree root for two frames, so CSG can build its meshes, then baked synchronously and
  freed. The copy shares the region's NavigationMesh/NavigationPolygon, so the result is stored
  in the authored scene. Tests compare it with Godot's own bake of the saved scene in a running
  game, for 3D (colliders, CSG, groups, instanced sub-scenes) and 2D, and with HOLLOW CREEK's
  world. Limits:
  - Source geometry found through groups also includes nodes of a scene running in the same
    session (bake before `project.play()`, not during it).
  - For the two frames the copy is in the tree, built-in nodes in it process normally. Game
    scripts do not run because the copy has none.
  - A NavigationMesh saved as its own `.tres` is baked in memory. Save it again with
    `project.save(..., overwrite=True)`; a GodotWarning says so.
  - Godot warns that parsing visual meshes (MESH_INSTANCES) "at runtime" is slow. That warning
    is about runtime rebakes and is passed on as a GodotWarning.
- **User arguments need an engine start.** Godot fixes `OS.get_cmdline_user_args()` when the
  process starts, and autoloads usually read them then. `project.play(user_args=...)` with
  arguments different from the running engine's therefore restarts it, as `project.restart()`
  does. Proxies from before belong to the closed session, and authored trees that were never
  saved as a scene are lost (a GodotWarning gives the count). Changes made after a scene was
  saved are also lost and are not counted.
- **Partial: `project.scripts.deferred()`.** Only preloads of scenes (`.tscn`/`.scn`) and
  other resources are stood in. A preload of a `.gd` script that is not created yet still fails:
  create that script first. Each stand-in is an empty PackedScene or plain Resource, so a script
  that uses its preload with a specific type (for example, `const M: StandardMaterial3D =
  preload(...)`) still fails until the file exists. Until the real file is saved, script code
  that uses the constant sees the empty stand-in. A preload that is never saved is reported at
  the end of the block, after the script files were written.
- **Control layout modes (verified engine behaviour).** `layout_mode` reads back from the parent: 3 with no
  parent Control, 2 under a Container, otherwise the stored mode. Control's default is 0 but every
  subclass's default is 3, so a subclass with no parent Control has no `layout_mode` line in the
  saved file and, outside the editor, reads back as anchors preset 0 (its anchors are kept, and the
  editor keeps the preset). The SDK's save check compares the four anchors instead of the preset
  in that case.
- **Partial: script methods on proxies.** Names starting with `_` are not resolved (use `node.call`).
  The first lookup on each object costs one round trip. Inside `project.batch()` the lookup
  itself is immediate; only the call is deferred, and objects created in the same uncommitted
  batch have no script methods yet.

## Python data

- **numpy is optional.** Packed arrays accept numpy arrays when numpy is installed;
  `godot_sdk.geometry` requires it.
- **32-bit data.** `PackedFloat32Array`, vector and colour arrays are rounded to float32 when
  sent, which is the precision Godot stores them at. Double-precision Godot builds are untested.
- **Large arrays cost Python objects.** 200,000 Vector3 values take about 0.4 s to build from
  numpy and 0.3 s to send; a 257 x 257 terrain is a 6 MB text scene (save meshes as `.res`
  for compact binary files).

## Generated bindings

- **Partial verification.** All 944 runtime classes are name-checked against ClassDB, and
  791 of 807 instantiable classes are created with every property read. Measured by the usage
  ledger, the test suite invokes 127 of the 14,462 generated methods from Python (0.9%) and sets
  322 of 3,973 writable properties; the rest are name-verified only. Invoked is not the same as
  behaviour-checked. See
  BINDING_COVERAGE.md for the 16 classes that fail and why; all of these are expected by the engine.
- **3 methods are unsupported** because they take native pointers.
- **Typing:** the `.pyi` stubs type-check cleanly with mypy, and a deliberately wrong user
  script gets the expected errors. The package internals have 48 loose-typing mypy
  errors (down from about 190), mostly in the dynamically built proxy classes and the bindings
  verifier. They do not affect users.
- **Bound value views are unhashable.** Use `.copy()` to get a hashable value. Outside
  `project.batch()`, each component write is one round trip.

## Capture and export

- **Partial, experimental: visual capture.** `godot_sdk.engine.capture_frames()` uses Godot's
  Movie Maker in a real window and needs a display and a GPU.
  - Verified once on this machine: 150 frames were captured and checked visually; see `docs/evidence/`.
  - Movie Maker with `--headless` **crashes Godot 4.6** with a segfault, so capture cannot run
    on the headless bridge. It is deliberately a separate process.
  - Movie Maker also reports success but writes nothing when the output folder is missing.
    The helper creates the folder and checks the result.
  - The test is skipped unless `GODOT_SDK_VISUAL_TESTS=1` is set.
  - `project.screenshot()` uses the same windowed Movie Maker run and keeps only the requested
    frames. Its pixel check (`tests/test_dx.py::test_screenshot_at_times`) has the same opt-in.
- **Not built: export pipelines.** Export presets are not authored. AT-15 checks only that an
  SDK project exports cleanly with a preset the test writes.
