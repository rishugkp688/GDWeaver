# Known limitations (0.7.0a1)

Status words: **verified** = tested against the real Godot binaries (4.5.1, 4.6, 4.7.2 and 4.8; see TEST_RESULTS.md); **partial** = works
for the tested cases, with known gaps; **unsupported** = refused with an error;
**design-only** = described, not built; **blocked** = needs something not available here.

## Engine and platform

- **Godot 4.5 to 4.8 (verified on 4.5.1-stable, 4.6-stable, 4.7.2-stable and 4.8-stable).**
  The shipped bindings are `v4_5`, `v4_6`, `v4_7` and `v4_8`; a session uses the ones that
  match its engine. Engine classes are built
  from the bindings once per Python process, so one process works with one minor version
  (`$GODOT_BIN` picks it before the first session; a session on another version raises
  `UnsupportedEngine`). Other versions are refused; they need
  `python -m gdweaver.generate --godot <binary>` and a test run. The local math parity tests
  and the labs ran on all four versions. The binding verifier also ran on 4.7.2 (800/816
  instantiable classes) and 4.8 (828/844); the only class that fails on those versions and not
  on 4.6 is the new `AwaitTweener`, which, like the other tweeners, only `Tween` can create.
  The usage ledger and BINDING_COVERAGE.md are for 4.6. The 4.6 and 4.7 patch releases before
  the ones above (4.6.1 to 4.6.3, 4.7.0 and 4.7.1) have not been run here.
- **Differences between versions that gdweaver hides:**
  - Godot 4.8's extension_api.json lists every concrete subclass a resource property takes
    (`MeshInstance3D.mesh` is `QuadMesh,BoxMesh,...,Mesh`). The generator keeps the base class
    when it is in the list and the others inherit from it, so the bindings and stubs read as on 4.6.
  - On 4.8, `EditorInterface.get_open_scenes()` lists the empty startup tab as `""` and keeps a
    tab's old path after `save_scene_as`; `editor.open_scenes` reads the tab roots instead.
  - 4.8 turned the editor's main screens into docks (`ScriptEditor` now extends `EditorDock`).
    `editor.show_screen()` still works there (windowed editor test).
  - Removed between 4.6 and 4.8: `ImageTexture.get_format`,
    `PortableCompressedTexture2D.get_format`, `AudioEffectSpectrumAnalyzer.tap_back_pos` and
    `AnimationNodeBlendSpace2D.triangles` (the property; its methods remain). Code that uses
    them works only on the versions that have them.
- **Linux only (verified).** Windows and macOS have not been run. The launcher and paths are
  written portably, but that is untested. The wheel was installed and tested on Python 3.10.22
  and 3.14.10. Exporting *for* Windows and the Web from Linux is verified (below).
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
  - inherited scenes (`[node ... instance=ExtResource(base)]` roots), three levels deep:
    overrides, added nodes, base changes reaching them, a stock run
    (`tests/test_session_state.py`)

  Not tested: scenes with editor-only metadata that does not round-trip, and scenes saved by
  much older Godot versions. Expect a refusal, not corruption.
- **Inherited scenes cannot remove or rename inherited nodes (verified engine behaviour,
  refused).** The file format has no way to say so: Godot brings a removed node back on load,
  and a renamed one is saved as a new node next to the original. The save is refused.
- **Inherited scenes need a starting file (verified engine behaviour, handled).** From a
  script, `PackedScene.pack()` writes a flat copy for every edit state, including
  `GEN_EDIT_STATE_MAIN_INHERITED`: only a root loaded from a file whose root is an instance
  carries the inherited state, and `Node.set_scene_inherited_state` is not exposed.
  `new_inherited_scene` writes that one-line file in the SDK's temporary folder, loads it and
  deletes it; Godot writes the scene file itself.
- **What a restart would lose (verified, `project.unsaved()`).** `restart()` and
  `play(user_args=...)` refuse with `UnsavedChanges` while scenes, saved `.tres` resources,
  authored node trees or in-memory project settings differ from the files. Not tracked:
  resources never saved, binary `.res`/`.scn` files, and changes game code makes during
  `play()`. `close()` does not check (leaving the `with` block is the end of the session).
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
- **Partial: no editor-mode operations.** `EditorInterface`, selection and editor undo/redo are
  not available: sessions run headless, with no editor attached. Importing runs
  `godot --editor --import` as a subprocess, also mid-session with `project.import_files()`. A
  file imported mid-session is referenced by path without its `uid=`, because the running
  session loaded its UID cache at startup. Godot resolves it by path, and the editor adds the UID
  on its next save. Moving files with references updated is available (below).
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

## Animation and tiles

- **Verified (animation lab, `tests/test_lab_animation.py`):** Animation resources built from
  Python with value tracks (linear, cubic, discrete), bezier, position/rotation/scale 3D tracks
  on Skeleton3D bones and method tracks; AnimationLibrary and AnimationPlayer (autoplay,
  linear and ping-pong loops, `animation_finished`); BoneAttachment3D; AnimationTree with a
  BlendSpace1D, a Blend2 blend tree, a state machine (auto start, `travel()`) and root motion;
  Tween sequences on the physics tick. Saved, loaded back, played, and run in stock Godot.
- **Not tested:** imported animations and retargeting (BoneMap, SkeletonProfile: they happen
  at import, which belongs to an asset-pipeline lab), BlendSpace2D, OneShot/Transition/TimeScale
  nodes, IK and SkeletonModifier3D, audio and animation-in-animation tracks, AnimatedSprite and
  SpriteFrames, 2D skeletons, and `tween_callback`/`tween_method` (they need a Callable to a
  script method, which the SDK can send but the lab does not use).
- **Playing an animation while authoring changes the saved scene (verified engine behaviour).**
  An AnimationPlayer outside a tree applies its tracks on `play()` + `seek(t, true)`, and
  `stop()` does not put the values back, so the animated values are saved with the scene. The
  editor avoids this with a RESET animation and `reset_on_save`; outside the editor nothing
  does. Check animations in `project.play()`, or set the properties back before saving.
- **The first tick after `play()` does not advance (verified engine behaviour).** It applies
  time 0, so after n ticks an animation is at n − 1 ticks.
- **Headless idle frames run at real-time delta (verified).** `game.advance(n)` without
  `physics=True` moves an animation on by however long the frames took. For repeatable
  play-tests, set `callback_mode_process` to `ANIMATION_CALLBACK_MODE_PROCESS_PHYSICS` (and
  `Tween.set_process_mode(TWEEN_PROCESS_PHYSICS)`) and advance physics ticks. A playing
  animation also moves on between two calls from Python: pause it before `seek()` and read.
- **Verified (tile world lab, `tests/test_lab_tiles.py`):** TileSet with an imported atlas,
  physics, navigation and custom-data layers, a match-sides terrain set and a scene-collection
  source, saved as `.tres`; TileMapLayer `set_cell`/`erase_cell`, coordinates,
  `set_cells_terrain_connect` and `set_cells_terrain_path`; tile collision, tile navigation and
  scene tiles in a running game; GridMap with a saved MeshLibrary (items, orientations,
  coordinates, collision). Run in stock Godot.
- **Not tested:** the corner terrain modes, isometric and hexagonal tile shapes, animated
  tiles, flipped/transposed alternative tiles, occlusion layers, y-sorting, the deprecated
  TileMap node, GridMap navigation, and editing a TileSet the editor made.

## Python data

- **numpy is optional.** Packed arrays accept numpy arrays when numpy is installed;
  `gdweaver.geometry` requires it.
- **32-bit data.** `PackedFloat32Array`, vector and colour arrays are rounded to float32 when
  sent, which is the precision Godot stores them at. Double-precision Godot builds are untested.
- **Local value math is double precision.** `Vector3`, `Basis` and the other value types compute
  in Python floats; Godot computes in float32. Results agree within about 2e-5 of their size
  (tests/test_math_parity.py), not bit for bit, and a value near a threshold (`is_normalized`,
  `is_equal_approx`, `has_point` on an edge) can come out differently. Send the value to the
  engine (`session.vcall(value, "method", ...)`) when the exact engine answer matters.
- **Value math refuses where Godot returns special values.** A float vector divided by zero
  raises ZeroDivisionError locally (Godot returns inf/nan), and int vector components that
  overflow 32 bits raise UnsupportedValue (Godot wraps).
- **Only part of each value type is local.** Methods Godot has but Python lacks (for example
  `Vector3.slerp`, `Basis.get_rotation_quaternion`, `Rect2.intersection`) raise AttributeError;
  evaluate them in the engine with `session.vcall`.
- **Large arrays cost Python objects.** 200,000 Vector3 values take about 0.4 s to build from
  numpy and 0.3 s to send; a 257 x 257 terrain is a 6 MB text scene (save meshes as `.res`
  for compact binary files).

## Generated bindings

- **Partial verification.** All 944 runtime classes are name-checked against ClassDB, and
  792 of 807 instantiable classes are created with every property read. On those objects the
  verifier writes each read-write property and reads it back: 3,647 of 3,973 match on every
  class (setter and getter agree on a fresh object; what the property does is not checked),
  70 are adjusted or ignored by the engine, 51 need other state first and log an error, and
  205 are not written (untyped Array/Dictionary, RIDs, node references, or on no creatable
  class). Measured by the usage ledger, the test suite invokes 261 of the 14,462 generated
  methods from Python (1.8%) and sets 347 of 3,973 writable properties. Methods are
  name-verified only unless a test calls them. See BINDING_COVERAGE.md for the 15 classes
  that fail and why; all of these are expected by the engine.
- **Property types from the accessors.** 16 properties have a wrong type in Godot 4.6's
  extension_api.json (`XRPose.transform` is declared String, for example). The bindings use the
  setter's or getter's type instead; the list is in BINDING_COVERAGE.md.
- **JavaObject / JavaClass outside Android** return null from `get_property_list()`; the bridge
  refuses `props` on them with that reason.
- **3 methods are unsupported** because they take native pointers.
- **Typing:** the `.pyi` stubs type-check cleanly with mypy, and a deliberately wrong user
  script gets the expected errors. The package internals have 38 loose-typing mypy
  errors (down from about 190), mostly in the dynamically built proxy classes and the bindings
  verifier. They do not affect users.
- **Bound value views are unhashable.** Use `.copy()` to get a hashable value. Outside
  `project.batch()`, each component write is one round trip.

## Project files and moves

- **Verified (`tests/test_files.py`):** for scenes and resources, the reference graph equals
  Godot's `ResourceLoader.get_dependencies`. Scripts' quoted `res://` strings (preloads, loads)
  and `project.godot` settings and autoloads are found too, and so are editor-style references
  whose path is stale but whose UID resolves (Godot loads them the same way). Moves were tested
  for a scene, a folder with an imported PNG (its UID and `.import` kept, `source_file`
  rewritten), a script with its `.uid` file, a preloaded scene, an autoload and the main scene,
  each followed by a stock run. A move broken by a relative preload is undone. So are refused
  moves: existing destination, changed extension, a binary holder, moving into itself.
  Rewritten literals are escaped for their quote style: a move into a folder named
  `it's "ok" é` loads in Godot with single- and double-quoted preloads, and rewriting round
  trips for quotes, backslashes and non-ASCII letters in every quote style and file format.
- **What a static scan cannot see:** paths built in code (`"res://levels/%d.tscn" % n`, skipped
  by `missing()` when they contain `%`, `{` or `}`), relative paths (`preload("icon.png")`) and
  paths in JSON or other data files. Paths inside comments (`#` in GDScript, `//` and `/* */`
  in shaders, `;` in project.godot) are not references, and a move does not rewrite them. The load check after the move
  catches a script that stops compiling, but not a path that only fails when the game runs it.
- **The load check instantiates every scene** (outside the tree: `_init` runs, `_ready` does not)
  and loads every resource and script, twice per move. This takes a few seconds for the example
  games. `verify=False` skips it, and then nothing checks the result.
- **Godot's editor scan writes `.uid` files.** The rescan in a move gives scripts and shaders that
  lack one a `.uid` file, as opening the project in the editor would. An undone move keeps
  those new `.uid` files; every other file is restored byte for byte.
- **Binary `.scn`/`.res` holders are refused, not rewritten.** Their references are found by
  searching their bytes for the path.
- **Not built:** copying with new UIDs, reference-aware deletes, and renaming `class_name` symbols.

## Capture and export

- **Partial, experimental: visual capture.** `gdweaver.engine.capture_frames()` uses Godot's
  Movie Maker in a real window and needs a display and a GPU.
  - Verified once on this machine: 150 frames were captured and checked visually; see `docs/evidence/`.
  - Movie Maker with `--headless` **crashes Godot 4.6** with a segfault, so capture cannot run
    on the headless bridge. It is deliberately a separate process.
  - Movie Maker also reports success but writes nothing when the output folder is missing.
    The helper creates the folder and checks the result.
  - The test is skipped unless `GDWEAVER_VISUAL_TESTS=1` is set.
  - `project.screenshot()` uses the same windowed Movie Maker run and keeps only the requested
    frames. Its pixel check (`tests/test_dx.py::test_screenshot_at_times`) has the same opt-in.
- **Verified: export for Linux, Windows and the Web (`tests/test_export.py`)** with the official
  templates of Godot 4.6, 4.7.2 and 4.8. Linux release and debug builds and packs are run headless after the export.
  Windows builds are run under Wine (11.23 here) when Wine is installed. Web builds
  are checked for their files only; no browser is started. Presets are read and appended
  without changing the others. A refused or failed export leaves `export_presets.cfg` byte
  for byte as it was, including a preset it would have added. The new build files replace the
  old ones transactionally: if an install fails half way (any exception), the old files are
  put back, and each rollback step is tried even when another fails (failure injection in
  `test_export.py`). **Not crash-atomic:** a killed process or a power loss mid-install can
  leave a mix of old and new files. The old ones stay in `.gdweaver-export-old-<id>/` next to
  the output, with a `manifest.json` of where each belongs, and the next export warns.
  Recovery is a command, not automatic: `gdweaver recover <folder> --restore <id>` (or
  `gd.restore_interrupted_export`) puts the previous build back, `--discard <id>` drops it.
  Exports of one project, and installs into one output folder, are serialised across
  processes by OS file locks (four parallel exports into one folder are tested). A preset gdweaver writes always contains one option: Godot logs
  an error for an empty `[preset.N.options]` section and drops it. AT-15 used to write one and
  did not check the export log for errors; it does now.
- **Not supported: Android, iOS and macOS exports** (they need SDKs, signing or a Mac), and
  dedicated-server or encryption presets made by gdweaver (edit those in the editor;
  `preset="Name"` uses them). Exports for Godot 4.5 need its own templates: the 4.5.1 suite run
  skipped the template-based export tests, because only the 4.6, 4.7.2 and 4.8 templates are
  installed here (the export tests passed on those three).

## Rendering (0.6)

- **Verified on one machine.** Render sessions, the renderer's colour, depth and id captures,
  `game.capture()` and editor viewport captures were tested on Linux with an NVIDIA GTX 1650
  (Vulkan, Forward+) under Wayland, with Godot 4.5.1, 4.6, 4.7.2 and 4.8. Other GPUs, drivers, the Compatibility renderer and
  machines without a display are untested. The render tests are skipped unless
  `GDWEAVER_VISUAL_TESTS=1` is set.
- **Goldens are per machine.** Different GPUs and drivers filter and anti-alias slightly
  differently. Compare with a small `threshold`, and keep goldens per platform.
- **Depth pass:**
  - transparent surfaces write no depth and are seen through;
  - depth beyond 65,504 m from the camera is not represented (half-float range);
  - accuracy is about 1e-6 relative.
- **Id pass:** objects are drawn with a flat replacement material, so vertex animation in an
  object's own shader and alpha cut-outs (leaves, fences) are not reproduced, and their edges
  can differ from the colour capture. All instances of one MultiMesh share an id. Decals and fog
  volumes are hidden in the pass. 2D nodes get no ids.
- **Frozen captures.** `capture_all()` freezes the content (process mode Disabled) while its
  three passes draw; a test checks that a body moving at 30 m/s is in the same pixels in all
  three. Nodes that process Always and shaders animated with `TIME` are not frozen.
- **The renderer shows a copy.** `r.load()` instantiates the scene without scripts by default,
  so what scripts do in `_ready` is not shown unless `scripts=True`.

## Baked lighting and imported models (0.8, in progress)

- `VoxelGI.bake()` while authoring needs a render session: with the headless renderer Godot
  cannot read the distance field back and the data cannot be saved (verified on 4.8). With the
  dummy renderer, `VoxelGIData.get_octree_cells()` is empty even for good data, so check cell
  counts in a render session.
- **LightmapGI and occluder bakes are editor-only (verified on 4.5.1 to 4.8,
  `tests/test_editor_bakes.py`).** Godot binds no bake method for them; `editor.bake_lightmaps()`
  and `editor.bake_occluders()` run the editor plugins, so they need a `gd.open_editor()` session
  with the node in the current tab, and lightmaps need the window (GPU). A plain project session
  cannot bake them. The plugins are reached through Godot's internal button and dialog wiring,
  which a Godot release can change: the call then fails with "bake tool was not found".
  Overwrite protection checks the `.lmbake`/`.occ` file and the `.exr` next to a lightmap, not
  other files a bake writes. Tested: box meshes with UV2, LOW quality, one light; imported
  models, directional/shadowmask modes and large scenes are not.
- **Godot bug: the editor's progress window under `--script` (verified on 4.8).** The editor's
  progress dialogs log `current_window is null` because `SceneTree::singleton` points at a
  SceneTree `main.cpp` discarded. The bakes report this as one GodotWarning after checking the
  result; other editor operations with a progress window may log it too.
- `models.place` measures geometry with `GeometryInstance3D.get_aabb()`: skinned meshes are
  measured in their rest pose, and particles are ignored.
- Re-saving some scenes built with ShaderMaterials whose parameters were set to `null` does not
  reproduce the file (`shader_parameter/x = null` is dropped), so `project.open_scene()` refuses
  them as not safe to edit (seen on Ashgrove's level scene, 4.8). Unfixed; open read-only or
  rebuild.

## Editor (0.7)

- **Verified headless and windowed** on Godot 4.5.1, 4.6, 4.7.2 and 4.8 (`tests/test_editor.py`).
- **gdweaver starts the editor itself.** It cannot attach to an editor already opened by a
  developer: that would need an addon in the project, and gdweaver installs nothing in projects.
- **`play()` is refused in the editor** (`NotInEditor`). The game would run in the editor's own
  scene tree. Use `editor.run()` or a `gd.open_project` session.
- **The editor camera is read-only.** Python can read where the developer looks, but not move it.
- **Only edits through `editor.action()`, `editor.set()` and the selection are undoable.**
  Plain property assignments change the node immediately, as a script would.
- **Saves skip the thumbnail.** gdweaver saves through `save_scene_as(path, with_preview=False)`,
  because the thumbnail logs engine errors when the editor is headless or its window has no
  focus. The file is the same, but the file dialog's preview image is not refreshed.
- **Closing the editor refuses unsaved tabs.** Leaving the `with` block normally raises
  `UnsavedChanges` and leaves the editor open; `discard_unsaved=True` drops them. A block that
  ends with an exception closes the editor without the check, which drops unsaved tabs.
- **Failing actions are undone.** A step refused before sending changes nothing; a step that
  fails inside Godot has its action undone, which leaves that action on the redo side until
  the next action (Godot has no call that removes one history entry). Failure injection for
  both paths is in `tests/test_editor.py`.
- **Editor bindings cover 17 classes** (`gd.bindings.EDITOR_BINDINGS`). Other editor classes
  (import, export and gizmo plugins, inspector plugins) raise `AttributeError`. They are for
  addons that live in the editor.

## Scale (0.6)

- **Measured on one machine** (`docs/performance.md`). The benchmark asserts correctness and
  zero orphans, not timings.
- **Decoded packed arrays are lists of Python objects.** Reading 200,000 vertices that way
  takes 0.8 to 1.6 s. Use `geometry.mesh_arrays` or `geometry.fetch_numpy` (0.24 s).
- **One proxy costs about 640 bytes of Python memory**, and Godot keeps each object a proxy
  refers to alive until the proxy is collected.
- **Each `get`/`set` in a batch still costs about 20 to 30 µs in the bridge** (GDScript
  dispatch per operation). There is no bulk "set this property on 10,000 nodes" operation yet.

## GDWeaver Geo (prototype, separate package)

- **Partial.** Inputs: local `.osm` XML and `.hgt` tiles (or a numpy grid), with no network
  fetch. Built: terrain, flat-roofed buildings and draped roads.
- **Skipped and counted:** multipolygon relations (buildings with courtyards) and
  self-intersecting footprints.
- **Not built:** roof shapes, bridges, tunnels, layers, water, land use and vegetation.
- **One elevation tile at a time.**
- **A local tangent-plane projection**, which is right to well under a metre across a few
  kilometres and distorts over tens of kilometres.
- **Verified** with synthetic sample data only (`geo/tests`), including a stock run with
  physics. Real OpenStreetMap exports have not been tested here.
- **Areas are capped.** A terrain grid of more than 4097 x 4097 samples is refused, with the
  area's size and the fix (a larger `cell_size` or a smaller area). This includes data that
  spans the antimeridian is handled: `OsmData.bbox()` takes the shortest longitude span
  (west > east when it crosses), and `LocalFrame` wraps longitudes. Origins within 1 degree of
  a pole are refused. An elevation tile still covers one side only.

