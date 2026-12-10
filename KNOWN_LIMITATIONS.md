# Known limitations (0.2.0.dev0)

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
- **Unsupported: removing nodes that come from an instanced scene.** The save is refused,
  with an explanation. Godot's own format can express it, but it was not verified.
- **Unsupported: silent edits to imported resources.** Changing a material or mesh owned by an
  imported asset raises `SharedResourceEdit`. Use `make_material_unique()`, which was verified
  to persist as a surface override and to run in stock Godot.
- **Partial: no editor-mode operations.** UIDs, moving or renaming files with reference
  fix-ups, and `EditorInterface` are not available. Importing runs `godot --editor --import`
  as a subprocess.
- **Settings are written per call.** Each `settings[...] =` or `update()` saves
  `project.godot` immediately, guarded by a diff check. Settings writes are not part of a
  scene-save transaction.
- **Signals connect to `gd.Callable(object, "method")` only.** You cannot connect a Python
  function. To react from Python, use `game.wait_for(obj, "signal")`. Connections default to
  `CONNECT_PERSIST`, so they are saved. Pass `flags=0` for a runtime-only connection.
- **Callables:** only standard object-plus-method Callables with no bound arguments
  round-trip. Lambdas, bound and custom Callables, and `Signal` values cross as opaque values
  and are refused when sent back.

- **Unsupported: baking navmeshes while authoring (verified engine behaviour).** Authored
  nodes are not inside a SceneTree, so `NavigationRegion3D.bake_navigation_mesh()` fails with
  "The root node needs to be inside the SceneTree." Author the region and its `NavigationMesh`
  settings, then bake when the scene loads (HOLLOW CREEK does this in `world.gd`).

## Generated bindings

- **Partial verification.** All 944 runtime classes are name-checked against ClassDB, and
  791 of 807 instantiable classes are created with every property read. Only the methods used
  by the tests, examples and benchmark have been called. The rest are name-verified only. See
  BINDING_COVERAGE.md for the 16 classes that fail and why; all of these are expected by the engine.
- **3 methods are unsupported** because they take native pointers.
- **Typing:** the `.pyi` stubs type-check cleanly with mypy, and a deliberately wrong user
  script gets the expected errors. The package internals still have about 175 loose-typing
  mypy errors, which do not affect users.
- **Bound value views are unhashable.** Use `.copy()` to get a hashable value. Outside
  `project.batch()`, each component write is one round trip.

## Not built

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
- **Partial: `project.scripts.deferred()`.** Only preloads of scenes (`.tscn`/`.scn`) and
  other resources are stood in. A preload of a `.gd` script that is not created yet still fails:
  create that script first. Each stand-in is an empty PackedScene or plain Resource, so a script
  that uses its preload with a specific type (for example, `const M: StandardMaterial3D =
  preload(...)`) still fails until the file exists. Until the real file is saved, script code
  that uses the constant sees the empty stand-in. A preload that is never saved is reported at
  the end of the block, after the script files were written.
- **Engine fact: Control layout modes.** `layout_mode` reads back from the parent: 3 with no
  parent Control, 2 under a Container, otherwise the stored mode. Control's default is 0 but every
  subclass's default is 3, so a subclass with no parent Control has no `layout_mode` line in the
  saved file and, outside the editor, reads back as anchors preset 0 (its anchors are kept, and the
  editor keeps the preset). The SDK's save check compares the four anchors instead of the preset
  in that case.
- **Script methods on proxies:** names starting with `_` are not resolved (use `node.call`).
  The first lookup on each object costs one round trip. Inside `project.batch()` the lookup
  itself is immediate; only the call is deferred, and objects created in the same uncommitted
  batch have no script methods yet.
- **Not built: export pipelines.** Export presets are not authored. AT-15 checks only that an
  SDK project exports cleanly with a preset the test writes.
