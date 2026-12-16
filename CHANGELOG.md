# Changelog

## Unreleased (0.8): features found while making Ashgrove look AAA (2026-12-16)

- **`VoxelGI.bake()` while authoring** (render sessions). A script-less copy of the scene is
  baked, the new data keeps the old data's settings, and `{"ms", "cells", "octree_bytes",
  "bounds", "empty", "data"}` comes back; an empty bake warns. A headless session raises
  `RequiresCapability` naming `render=True`. `tests/test_gi_bake.py` (the baked GI measurably
  lights a wall the spotlight misses, after a reload in a new session).
- **`gdweaver.models`**: `bounds(node)` (AABB of the geometry under an authored node, its own
  transform excluded, particles and hidden nodes skipped) and `place(parent, scene, ...)`
  (size/height/scale/stretch, anchors, `model_yaw`, box or convex colliders with the transform
  baked into the hull points, shadows, visibility range, `overlay` material). Everything is
  undone on failure. `tests/test_models.py`, ending with a stock run where a body lands on the
  box collider.
- **Editor bakes: `editor.bake_lightmaps(node)` and `editor.bake_occluders(node)`** (2026-12-17).
  Godot binds no bake method for LightmapGI or OccluderInstance3D; the editor sessions now run
  their editor plugins (found through the Bake button's `pressed -> _bake` connection, not its
  translated label) by emitting the plugin's file dialog `file_selected` with the save path.
  The result is checked (the node's resource is saved at the path); the editor's warning
  dialogs become errors with its text. Lightmaps need the windowed editor; occluders also bake
  headless. `tests/test_editor_bakes.py` (6 tests; passed on 4.5.1, 4.6, 4.7.2 and 4.8): the
  lightmap measurably lights a wall the spot misses after a reload in a new session.
- **Engine facts found:** in editor mode with `--script`, Godot's `main.cpp` makes a SceneTree
  before the script's, and `SceneTree::singleton` stays on the discarded one, so the editor's
  progress window logs `current_window is null` (reported as one GodotWarning by the bakes).
  `OccluderInstance3D::bake_scene` clears the node's occluder before saving and leaves it
  cleared when the save fails; gdweaver puts it back. A re-bake updates the ArrayOccluder3D in place.
- **Fixed: "invalid UID" warnings after `project.import_files()`.** The import step runs in
  another process, so the open session did not know the UIDs it wrote; every load of a scene
  referring to the new files warned (three warnings per Poly Haven model). The session now
  registers the UIDs from `.import` and `.uid` files after each import.

## 0.7.0a1: rendering, scale, the editor (0.6 and 0.7)

### Fixed: third external review (2026-12-15)
Each claim was checked on the old code first (bugs 1 to 3 by a script, bug 5 by four parallel
exports, three of which crashed); each fix has a test.
- **Recovery messages can no longer replace the block's exception.** With
  `warnings.simplefilter("error", GodotWarning)`, the warning `gd.open_editor()` gives when it
  keeps unsaved work was raised from `__exit__` and replaced the original exception. The
  warning is now dropped in that case (the note on the exception stays; Python 3.10 gets the
  text on stderr), and any other failure while closing after an exception becomes a note too.
- **Recovery folders are always new.** They were named `<project>-<time to the second>`, so two
  projects with the same folder name, or two recoveries in one second, wrote into one folder.
  They are now made with `mkdtemp` (`<project>-<time>-<random>`).
- **Moves escape the paths they write.** A destination with a quote of the literal's kind or a
  backslash produced invalid GDScript, `.tscn` or `project.godot` text, and a literal written
  with escapes (`"res://a\"b.tscn"`) was not recognised as the file it names. Literals are now
  decoded on read and escaped on write (all quote styles, raw strings, `.import` source paths,
  `ext_resource` paths), and a move into `it's "ok" é/` loads in Godot.
- **Concurrent exports wait for each other.** Two exports into one folder moved each other's
  files aside (`FileNotFoundError`), and two exports of a fresh project both added a preset. Exports of
  one project, and installs into one output folder, are now serialised by OS file locks, and an
  install in progress is no longer reported as interrupted.
- **New: `gdweaver recover`.** Lists installs that were killed half way; `--restore <id>` puts
  the previous build back, `--discard <id>` drops it. Restoring refuses to overwrite files from
  a later export unless `--force`. Python: `gd.interrupted_exports`,
  `gd.restore_interrupted_export`, `gd.discard_interrupted_export`. The manifest now records
  each new file's size and mtime, so the files the killed export added can be told apart.

### Fixed: second external review (2026-12-15)
Each claim was reproduced on the old code first; each fix has a test that fails without it.
- **A failed editor action can no longer be redone.** It was undone but stayed on the redo
  side, so `editor.redo()` (or the editor's Redo) ran the broken action again. It is now
  replaced there by an empty placeholder step (hidden by `History`, skipped by `redo()`).
- **Resource-only actions are recovered.** The history was looked up from the first *node* in
  the action, so an action that only changed saved resources was never undone after a failure,
  yet reported "was undone". The first object of any kind now picks the history, as
  `EditorUndoRedoManager` does.
- **Merged actions are recovered.** With `merge=1`/`2`, a failing action merged into the
  previous step of the same name kept the history's version unchanged, so nothing was undone.
  The merged step is now undone whole, and the message says the earlier part went too.
- **A failed undo is reported.** If undoing the failed action fails too, `ActionFailed` says
  "was NOT fully undone" instead of "was undone".
- **An exception no longer discards unsaved editor work.** When `gd.open_editor()`'s `with`
  block raises and tabs have unsaved changes, the exception still propagates, but the editor
  stays open (save from an `except` clause or the window) and a copy of each unsaved scene is
  written to `~/.cache/gdweaver/recovery/<project>-<time>/`, named by a `GodotWarning` and,
  on Python 3.11+, a note on the exception.
- **Export install rollback is sturdier, and its guarantee is stated exactly.** A failure to
  delete a new file during the rollback stopped the old files from being put back; every
  rollback step is now tried. A `manifest.json` is written before any file moves, so a killed
  process leaves a record of where the old files belong, and the next export warns about it.
  The docs now call this transactional replacement with recovery on exceptions, not
  crash-atomic.
- **Single-quoted paths in GDScript are references.** `preload('res://player.tscn')` was
  invisible to `references()`, `missing()`, exports and moves. Moves now rewrite only whole
  string literals equal to the moved path, keeping the quote style, so comments, other strings
  and paths that only share a prefix are left byte for byte.
- README: the tagline says Godot 4 with the supported minors (4.5 to 4.8) under it, the
  diagram no longer says 4.6, "three benchmark games" is now five games, and the class count is
  given per version. Other docs that still said 4.6 only were updated.

### Added: Godot 4.7 and 4.8 (2026-12-15)
- **Godot 4.7 and 4.8 are supported** (bindings `v4_7` and `v4_8`, generated from 4.7.2-stable
  and 4.8-stable). The full suite, with export and windowed tests, passes on both (427 passed),
  as it does on 4.6; 4.5.1 still passes apart from a known timing flake. `SUPPORTED_MINORS` is
  now 4.5 to 4.8; `gdweaver doctor`, the skill and the docs say so.
- **Property types on 4.8.** Godot 4.8's API dump lists every concrete subclass a resource
  property takes (`MeshInstance3D.mesh`: `QuadMesh,BoxMesh,...,Mesh`). The generator keeps the
  base class when the others all inherit from it, so the bindings and stubs match 4.6. The
  4.5 and 4.6 bindings come out unchanged.
- **`editor.open_scenes` on 4.8.** It now reads the tab roots. On 4.8,
  `EditorInterface.get_open_scenes()` lists the empty startup tab as `""` and keeps the old
  path after `save_scene_as()`.

### Fixed: stabilisation after an external review (2026-12-14)
- **Editor actions are all or nothing.** A step that failed left the editor's
  `EditorUndoRedoManager` inside an open action (`action_level > 0`), after which every history
  call failed. A step that failed while Godot ran it left the earlier steps applied in a
  half-done action. Steps are now checked before anything is sent (freed objects, missing
  methods), and an action that still fails in Godot is closed and undone. Both raise the new
  `ActionFailed`. Failure-injection tests cover both paths.
- **Closing the editor refuses unsaved tabs.** Leaving `gd.open_editor()`'s `with` block (or
  `editor.close()`) with unsaved tabs raises `UnsavedChanges` and leaves the editor open, so
  the work can still be saved. `discard_unsaved=True` (on `open_editor` or `close`) drops it.
  Before, the tabs were dropped silently.
- **Exports are all or nothing.** A refused or failed export no longer leaves behind the
  preset it added to `export_presets.cfg` (the file is restored byte for byte). Installing the
  build files no longer replaces them one by one: the old files are kept aside and put back if
  any install fails.
- **`renderer.capture_all()` freezes the content** while its three passes draw (new
  `renderer.frozen()`; `freeze=False` for the old behaviour). Before, a moving body could be in
  different places in the colour, depth and id images.
- **Paths in comments are not references.** A commented-out `preload("res://gone.tscn")` was
  reported by `missing()`, which made `export_project` refuse the project.
- **Geo: areas across the antimeridian.** `OsmData.bbox()` takes the shortest longitude span
  (west > east when crossing; new `lon_span` and `bbox_center`), so such an area is no longer
  refused as globe-wide.
- BINDING_COVERAGE.md lists the 17 bound editor classes (it said editor classes were not
  generated).

### Fixed: edge cases from a bug-testing pass (2026-12-14)
- `Basis.looking_at` / `Transform3D.looking_at` raise `ValueError` for a zero target, a zero up
  vector, or an up vector parallel to the view. Before, they silently returned a zero basis,
  where Godot errors. Godot's `is_zero_approx` (1e-5) decides "parallel", as in the engine.
- `renderer.frame(pitch=-90)` (or +90) picked +Y as up, which is parallel to a straight-down
  view; the top of the picture now points along the yaw direction.
- `editor.edit_scene()` normalises `res://./a.tscn`, `res://x/../a.tscn` and `res://a//b.tscn`.
  Before, it opened the tab but never matched the editor's path, so it waited about 90 frames
  and then raised a misleading "did not open".
- `visual.compare` on empty images gave `mean_diff = nan` and a numpy warning.
  `visual.depth_to_png(near=, far=)` with far <= near now raises, instead of giving a white
  image.
- `python -m gdweaver.bench --tier <typo>` silently ran nothing; unknown tiers and non-positive
  `--scale` are now refused.
- Geo: `LocalFrame` wraps longitude differences across the antimeridian. Before, 179.9 E and
  179.9 W ended up about 40,000 km apart. It also refuses non-finite origins and origins within
  1 degree of a pole.
- Geo: `terrain_grid` refuses `cell_size <= 0` and grids over 4097 x 4097 samples. Before, a
  large area meant a multi-gigabyte allocation.
- Geo: `load_osm` no longer crashes on nodes without coordinates, does not treat `building=no`
  as a building, and treats `building:levels <= 0` as unknown, not as a negative height.
- Geo: `from_array` refuses bounds with max <= min (division by zero in `sample`).

### Added: rendering and visual tests (0.6)
- **Render sessions**: `gd.open_project(path, render=True, window_size=(w, h))` runs the session
  with Godot's real renderer in a small window (capability `render`; vsync off). Headless
  sessions refuse picture calls with `RequiresCapability` and the fix.
- `project.renderer(size, transparent=False)` (`gdweaver.render.Renderer`): an offscreen
  SubViewport with its own World3D.
  - Showing content: `load(scene, scripts=False)`, `show(node)`.
  - Cameras: `look_at`, `use_camera`, `frame`, `studio`, `preview(asset)`.
  - Captures: `capture()` (sRGB colour), `capture_depth()` (linear metres, about 1e-6 relative),
    `capture_instances()` (exact object ids and a legend of node paths), `capture_all()`,
    `intrinsics()`.
  - Each capture waits for `RenderingServer.frame_post_draw`.
- `game.capture()` returns what a running game shows (render sessions).
- `gdweaver.visual`: PNG read and write with numpy only (every PNG filter), `compare` →
  `Diff` (max, mean, changed share, PSNR, diff image), and `assert_matches(image, golden,
  threshold, max_changed)`.
  - The first run writes the golden; `GDWEAVER_UPDATE_GOLDENS=1` rewrites it.
  - A failure writes `.actual` and `.diff` images and raises `ImageMismatch`.
  - Also `colorize_ids` and `depth_to_png`.
- Docs: `docs/rendering.md`.

### Added: scale (0.6)
- `python -m gdweaver.bench` (`gdweaver.bench.run`, `report`) measures, in tiers:
  - 1,000 nodes and 10,000 property writes and reads;
  - a 200,000-vertex ArrayMesh and 10,000 MultiMesh instances;
  - Python memory per proxy;
  - bridge traffic (round trips and bytes), peak RSS of Godot and Python, orphan nodes,
    and session startup (headless, render, editor).
  - Results before and after are in `docs/performance.md`.
- `geometry.mesh_arrays(mesh, surface)` and `geometry.fetch_numpy(obj, member, *args)` read
  packed arrays straight into numpy. `Batch.as_numpy(ref)` does the same inside a batch.
- `variant.packed_wire(type, array)` (`variant.Wire`): numpy data sent to Godot as raw bytes
  without per-element Python objects. The geometry helpers use it.
- The transport counts requests, bytes and JSON time (`session.conn.stats`).

### Changed: faster (0.6)
- Binding the objects created in a batch to their ids was quadratic: 10,000 nodes in one batch
  took 14.6 s. That step is now linear, and the batch takes 1.1 s.
- The bridge checks properties with a per-class table from `ClassDB` instead of building the
  object's property list on every `get`/`set`. Batched writes went from 65 to 32 µs, and
  batched reads from 56 to 22 µs.
- The geometry helpers send numpy arrays as raw bytes: a 200,000-vertex mesh is built in
  0.45 s (was 2.0 s), and 10,000 MultiMesh instances in 0.02 s (was 0.10 s). Packed vector
  arrays from numpy, and decoded ones, are built in bulk.

### Added: the Godot editor (0.7)
- `gd.open_editor(path, headless=True)` (`gdweaver.editor.Editor`, a `Project`) starts the
  real editor with the bridge inside it, headless or windowed. Nothing is installed in the
  project. The session is published once `EditorInterface` exists and the first scan has
  finished.
- Scene tabs: `edit_scene`, `create_scene`, `current_scene`, `open_scenes`, `save_scene`,
  `save_scene_as`, `save_all`, `reload_scene`, `close_scene`.
  - Saves are checked by loading them back.
  - `unsaved()` reports tabs whose scene differs from its file.
  - Closing a tab with changes needs `discard_unsaved=True`.
- `editor.selection`: the editor's selection. `set`, `add`, `remove` and `clear`, limited to
  nodes of the current scene.
- Undo and redo through `EditorUndoRedoManager`:
  - `editor.action(name)` is an all-or-nothing step with `set`, `call(..., undo=)`,
    `add_child` (owners set) and `remove` (index and owners restored on undo);
  - also `editor.set`, `editor.undo`, `editor.redo` and `editor.history()`.
- Viewports: `viewport_3d`, `viewport_2d`, `viewport_camera`, `show_screen`, and
  `capture_viewport` (windowed editor).
- `editor.files.move` and `editor.rescan`:
  - the editor rescans;
  - tabs the move touches are closed and reopened at their new paths;
  - tabs with unsaved changes block the move;
  - stock Godot checks the result.
- Editor bindings and stubs for 17 editor classes (`gd.bindings.EDITOR_BINDINGS`: `EditorInterface`,
  `EditorSelection`, `EditorUndoRedoManager`, `EditorFileSystem`, ...). Objects of classes the
  bindings lack (`EditorNode`) get the nearest bound ancestor; the bridge sends each class's
  ancestor chain once per session.
- Errors: `EditorOnly` (editor class or singleton outside an editor session), `NotInEditor`
  (`play()` in the editor), `RequiresCapability` now says how to get the capability.
- Bridge op `check_load` (capability `load.check`): load checks inside a running session.
- Docs: `docs/editor.md`.

### Added: GDWeaver Geo prototype (separate package, `geo/`)
- `gdweaver-geo` (`gdweaver_geo`):
  - reads OpenStreetMap XML (stdlib) and SRTM `.hgt` tiles (or any numpy grid);
  - projects to a local metric frame;
  - builds a Godot scene with terrain (mesh and heightmap collider), extruded buildings
    (trimesh collider) and road ribbons draped on the terrain.
- Synthetic sample data, and tests that run the scene in stock Godot with physics. The core
  does not depend on it. See `geo/README.md`.

### Fixed
- A temporary proxy used in a batch (`project.tree`, a method's return value) could be
  collected before the batch committed. Its release then reached the bridge before the
  operations, which failed with a stale handle. Batches now keep their proxies alive until
  commit.
- Setting an object property to `None` failed with "requested null, got null": the bridge's
  value check did not treat a null Object as equal to null.

### Engine facts found (Godot 4.6)
- `Image` formats: `RGBH` is 14 and `RGBAH` is 15. An HDR 2D viewport returns RGBH. Color
  instance-shader parameters are converted from sRGB to linear, so ids travel as an `int`
  instance uniform.
- The GPU shader compiler folds `unpackHalf2x16(packHalf2x16(x))` to `x`, so a depth split
  into half floats must round by hand.
- `EditorUndoRedoManager` has no `undo()`. Undo goes through
  `get_history_undo_redo(get_object_history_id(obj))`.
- `EditorInterface.save_scene()` in a headless editor logs an engine error while it makes the
  thumbnail, and in a windowed editor without focus its progress dialog logs one too. gdweaver
  saves with `save_scene_as(path, with_preview=False)`.
- `open_scene_from_path` for a tab that is already open switches tabs over the next frames
  (deferred), not at once.
- The editor runs in low-processor mode and draws only when something changes, so editor
  viewport captures force a draw (`RenderingServer.force_draw`).
- `ClassDB.class_has_property` does not exist in GDScript 4.6. Use
  `ClassDB.class_get_property_list`.

## 0.5.0a1: one name, existing projects, export, agents (built for PyPI; not uploaded yet)

### Changed (breaking)
- **Everything is named gdweaver.** The package `godot_sdk` is now `gdweaver` (`import gdweaver
  as gd`), the distribution is `gdweaver` (was `godot-sdk`), the base exception
  `GodotSDKError` is `GDWeaverError`, environment variables `GODOT_SDK_*` are `GDWEAVER_*`
  (`GDWEAVER_VISUAL_TESTS`, `GDWEAVER_LEDGER`, ...), the cache folder is `~/.cache/gdweaver`,
  the bridge is `gdweaver_bridge.gd`, and the session folder in a project is `.gdweaver/`.
  There are no aliases for the old names. Older entries below use the new names.
- The version comes from `gdweaver.__version__` (one place).

### Added
- `gdweaver.files` (`gd.project_files(path)`, `project.files`): `dependencies(path,
  recursive=)`, `references_to(path)`, `missing()`, `unreferenced()`, `uids()`, `uid_of()` and
  `move(src, dst)`. References come from `ext_resource` lines (path and UID), quoted `res://`
  strings in scenes, resources, scripts and shaders, and `project.godot`. For scenes and resources
  the graph equals Godot's `ResourceLoader.get_dependencies`. A move carries `.import`/`.uid`
  files, rewrites references and `.import` `source_file`, rescans with the editor and loads every
  scene, resource and script before and after. If anything that loaded before fails now, every
  change is undone (`MoveFailed`). Refused: existing destination, changed extension, binary
  holders, moves into themselves, and unsaved work in a session.
- `gdweaver.export` (`gd.export_project`, `project.export`, `gd.export_presets`,
  `gd.install_templates`): Linux, Windows and Web builds, debug builds and packs, with Godot's
  exporter. Checks before Godot runs: templates, broken references, main scene, an output
  inside the project, existing builds. Exports into a staging folder, then checks the exit code,
  errors (with the detail lines Godot prints under an error), expected files, no gdweaver
  residue, and runs the build headless (Linux, packs, and Windows under Wine when present).
- `gdweaver export`, `gdweaver templates [--download|--install]`, `gdweaver deps`, `gdweaver mv`,
  `gdweaver skill [--install DIR]`. `gdweaver doctor` reports export templates.
- Agent skill `gdweaver/skill/SKILL.md`, shipped in the wheel, with `tests/test_skill.py` (its
  build script runs; every API name, error and command in it exists).
- Package metadata for PyPI (readme, classifiers, URLs). The wheel was installed in clean
  Python 3.10 and 3.14 environments and 176 engine tests passed against each.
- Errors: `MoveFailed`, `ExportFailed` (`.log`), `ExportTemplatesMissing`.
- `gdweaver docs [topic]`: the documentation ships in the wheel (`gdweaver/docs/`).
- Usability benchmark (`docs/benchmarks.md`). A fresh agent with only the wheel and the skill
  built a coin game, moved a folder in an existing game and exported Linux and Web builds, each
  on its first attempt. The nine documentation gaps it reported were fixed.
- `project.EditorInterface` (and other editor singletons) raise a clear AttributeError, not a
  raw engine error.
- Tests: `tests/test_files.py` (6), `tests/test_export.py` (8), `tests/test_skill.py` (5),
  `test_qol.py::test_editor_singleton_is_refused_clearly`.

### Fixed
- AT-15 wrote an export preset with an empty options section, which makes Godot log
  `Cannot get keys from nonexistent section "preset.0.options"`, and did not check the export
  log for errors. The preset now has an option, and the test fails on any export error.

## 0.4 coverage and correctness (included in 0.5.0a1)

### Added
- Usage ledger (`gdweaver.ledger`). With `GDWEAVER_LEDGER=<dir>`, every committed batch
  records each `new`/`call`/`call_static`/`get`/`set` against the class that declares the member,
  with its outcome (ok, warned, failed). Operations after a failure and batches with an unknown
  outcome are not recorded; script members are counted separately as unresolved. Each Python
  process writes `ledger-<pid>.json`.
- `python -m gdweaver.verify --report-only [--ledger <dir>]` merges a ledger run and rewrites
  the report without running the engine.
  BINDING_COVERAGE.md gains a measured "Exercised through the bridge" section in place of the
  hand-written list of classes whose methods the tests call, and
  `bindings/<tag>.coverage.json.gz` holds one record per generated method and property.
- `tests/test_ledger.py` (6 tests).
- Property write round trip in `python -m gdweaver.verify`. On every class it creates, the
  verifier writes each read-write generated property with a value that differs from the one it
  read, reads it back, and writes the old value again. Results are match, adjusted, unchanged,
  error or crash, per property; `gdweaver/roundtrip.py` chooses the values from the type and the
  runtime range/enum/flags hints. BINDING_COVERAGE.md gains a "Property write round trip"
  section, and each property record in `coverage.json.gz` gets `write_roundtrip` counts.
- `tests/test_roundtrip.py` (11 tests).
- BINDING_COVERAGE.md lists the properties whose declared type the generator corrected.
- Math parity tests (`tests/test_math_parity.py`, 5 tests). Every public method, operator,
  constructor and constant of the local value types runs in Python and in Godot (through a
  GDScript built from the cases, so static calls and constants are covered too) on the same
  float32-exact inputs: 3,139 results, compared within 2e-5 of the result's size. Two guards
  fail when a value type gains a member without a parity case, or offers a member Godot's own
  type lacks (checked against `--dump-extension-api`).
- `Basis.get_euler(order)` supports all six Godot Euler orders (it raised for anything but YXZ).
- `Vector2i`/`Vector3i`/`Vector4i` support `%` (C remainder, as in Godot), and `Color` has
  `lerp`, `is_equal_approx` and `clamp(min=Color(0,0,0,0), max=Color(1,1,1,1))` of its own.

- Animation lab (`tests/test_lab_animation.py`, 11 tests). One scene authored from Python:
  value tracks (linear, cubic, discrete), a bezier track, position/rotation/scale tracks on
  Skeleton3D bones, a method track, linear and ping-pong loops, a BoneAttachment3D, a
  BlendSpace1D, a Blend2 blend tree, a state machine and root motion; plus a Tween sequence.
  Each test checks what moved: values at every seek time against the track's own
  interpolation (and against the keys where the answer is known), method calls in order at
  their key times, `animation_finished`, mixed values, the root-motion total against the
  track's 3 m. The scene is loaded back from the file first, and the last test runs it in stock
  Godot.
- Tile world lab (`tests/test_lab_tiles.py`, 15 tests). A TileSet with an imported atlas,
  physics, navigation and custom-data layers, a match-sides terrain set of 16 tiles and a
  scene-collection source, saved as `.tres`; TileMapLayers painted with `set_cell` and Godot's
  terrain solver; a GridMap with a saved MeshLibrary. Checks: every tile property after a
  reload, cell data and coordinates, the terrain tile chosen for five shapes (each cell's side
  bits are exactly its painted neighbours) and for a terrain path, a falling body stopping on
  the tiles, a navigation path that goes round a wall through its gap, scene tiles becoming
  nodes, ray hits on GridMap cells (and none through a hole or a shapeless item), and the level
  in stock Godot.
- `gd.TYPE_*` and `gd.OP_*`: the members of Godot's Variant.Type and Variant.Operator, global
  constants in GDScript (`ts.set_custom_data_layer_type(0, gd.TYPE_STRING)`). Typed as `int`
  in the stubs.
- `gd.Quaternion(axis, angle)`, `gd.Basis(axis, angle)` and `gd.Basis(quaternion)`, Godot's
  constructor overloads (they raised "x must be a number"). Parity cases added.

- `project.new_inherited_scene(path, base, name=None)`: a scene that inherits another (the
  editor's New Inherited Scene). The file stores only overrides and added nodes, and later
  changes to the base reach it. `open_scene` keeps inherited scenes inherited (`scene.inherits`
  names the base), and every save checks that the file still inherits it.
- `project.unsaved()`: what exists only in the engine, compared with the files. It lists
  scenes never saved or that re-save differently, `.tres` files saved with `project.save()` and
  changed since, authored node trees in no scene, and in-memory project settings missing
  from `project.godot`. A change undone counts as saved.
- `UnsavedChanges`, `ScriptInUse` errors; `new_scene(..., flatten=True)`.
- `tests/test_session_state.py` (15 tests).
- Godot 4.5 support: `bindings/v4_5` (generated from 4.5.1-stable), and the session picks the
  bindings that match its engine (`$GODOT_BIN` sets the default before the first session).
  The full suite passes on 4.5.1-stable as well as on 4.6-stable. New projects get the
  engine's version in `config/features` (it was always "4.6", and Godot 4.5 rewrote it on its
  first save, which the settings check reported as an unexpected change).

### Changed (restarts and saving; found by the session-state tests)
- `project.restart()` and `play(user_args=...)` with new arguments refuse with
  `UnsavedChanges` while `project.unsaved()` lists anything, and close nothing.
  `discard_unsaved=True` restarts anyway. Before, `restart()` dropped unsaved work silently,
  and `play()` only warned about authored trees that were never saved. Trees from
  `PackedScene.instantiate()`, scenes opened with `open_scene`, and changes made after a save
  were not counted at all.
- `project.new_scene(path, root)` refuses a root instanced from another scene file. Saving it
  makes a flat copy that no longer follows that file (from a script, `pack()` cannot make an
  inherited scene). The message offers `new_inherited_scene`, or `flatten=True` for a copy.
- `scripts.create(..., overwrite=True)` raises `ScriptInUse`, and writes nothing, when the new
  source changes `extends` to a class the script's users are not (Node3D to Control) and live
  objects or project files (scenes, resources, scripts, an autoload) use it. Before, it was
  accepted: Godot detached the script from live nodes, and saved scenes stopped loading in
  stock Godot ("Script inherits from native type 'Control', so it can't be assigned to an
  object of type 'Node3D'"). A base class of the old one is still allowed.

### Changed (local value math now matches Godot 4.6; found by the parity tests)
- An int vector times or divided by a float gives the float vector, as in Godot:
  `Vector2i(3, 4) * 0.5 == Vector2(1.5, 2.0)`. Before, `*` raised and `/` truncated silently
  (`Vector2i(-11, -6) / 2.5` gave `Vector2i(-4, -2)` instead of `Vector2(-4.4, -2.4)`).
  Integer division truncates toward zero exactly (it went through a float before).
- Vectors refuse operands of another vector type (`Vector2i + Vector2`, `Color + Vector4`)
  with a TypeError, as Godot does. Tuples are still accepted.
- Int vectors and Color no longer offer methods Godot's types lack (`dot`, `normalized`,
  `lerp`, `floor`, `round`, `is_equal_approx`... on int vectors; `length`, `dot`, `abs`,
  `min`, `normalized`... on Color), and Vector4 has no `limit_length`. The AttributeError names
  the conversion (`Godot's Vector3i has no normalized(); convert with Vector3(*v)`).

### Changed (saving resources; found by the tile lab)
- `project.save(resource, path)` makes a resource that belongs to no file the saved file's own
  (`resource_path` is set, as with the editor's Save), so scenes saved afterwards reference the
  file. Before, the resource kept an empty path, and every scene that used it embedded its own
  copy, contrary to the cookbook ("shared by every scene that uses it"). The tile lab found it.
  A resource that already belongs to a file is still written as a copy and keeps its path.
  `project.save` now returns `path` in both cases.

### Fixed (local value math; found by the parity tests)
- `is_normalized()` used a 1e-5 tolerance; Godot's is 0.001 on the squared length. Because
  `Basis.from_axis_angle` checks it, axes Godot accepts were refused.
- `Basis.get_euler()` orthonormalized the basis first, so scaled or skewed bases gave other
  angles than Godot's (which reads the matrix as it is).
- `-Color` negated the components; in Godot it is the inverted colour, `1 - c` (alpha too).
- `Color.to_html()` used Python's round-half-to-even: `2.5/255` gave `02`, Godot gives `03`.
- `clamp(lo, hi)` let the upper bound win where `lo > hi`; Godot's lower bound wins.
- `Plane()` defaulted to the normal (0, 1, 0); Godot's `Plane()` is all zero.
- `Quaternion.from_axis_angle` normalized a non-unit axis silently, where Godot refuses it
  and `Basis.from_axis_angle` already raised. It now raises ValueError too.

### Fixed
- The bridge encoded integers with `"%d"`, which Godot 4.5 formats wrongly for
  -9223372036854775808 (`--9223372036854775808`), so the client failed to decode it. It now uses
  `String.num_int64`. The 4.5.1 run found it.
- A refused settings write (`SettingsError`: Godot changed more of `project.godot` than asked)
  restored the file but left the refused values in the engine. Play sessions saw them, and the
  next unrelated settings write failed on them. The engine's values are now restored too (keys
  that did not exist are removed again).
- A failed `project.godot` save (a read-only file) raised a raw `EngineError`, and restoring the
  file then failed with `PermissionError`. It now raises `SettingsError` and restores the file
  and the engine's values.
- A script write that failed after the file was written (the engine refusing the reload) left
  the new file on disk. The old bytes, and the old source in the engine, are now put back, and a
  new file is removed.
- After `scene.save()`, Godot's resource cache still held the version of that scene loaded
  before. Scenes that instanced or inherited it later in the session got the old content. The
  save now refreshes the cached copy.
- An inherited scene that removed or renamed one of its base's nodes saved without error:
  Godot brought a removed node back on load, and saved a renamed one as a new node beside the
  original. The save check now also looks for nodes that appear only after loading, and refuses.
- `project.IP` and `project.NavigationServer2D` came back as plain `Object` proxies, so none of
  their generated methods could be called: Godot's instances are of classes ClassDB does not
  expose (`IPUnix`, `GodotNavigationServer2D`). Singletons now always get their own proxy class.
  The first ledger run found it (`get_maps` was recorded on Object).
- The bridge's `props` operation iterated `get_property_list()` without checking it. On
  `JavaObject` (outside Android) that returns null, and the bridge then stopped the batch without
  replying, so the caller waited out its timeout. It now fails the operation with the reason.
  The write round trip found it.
- 16 properties are declared in Godot 4.6's extension_api.json with a type that is a
  different kind of value from what their accessors use: `XRPose.transform` (String, really
  Transform3D), `XRPose.linear_velocity` / `angular_velocity` (String, really Vector3),
  `XRServer.world_origin` (Vector3, really Transform3D), `OpenXRMarkerTracker.bounds_size` and
  `OpenXRPlaneTracker.bounds_size` (int, really Vector2), six OpenXR action-map properties
  (one object, really an Array), `RenderSceneBuffersConfiguration.fsr_sharpness` /
  `texture_mipmap_bias` (bool, really float), `AudioEffectPitchShift.oversampling` (float,
  really int) and `WebSocketPeer.heartbeat_interval` (int, really float). The SDK refused
  correct values for them (`pose.transform = Transform3D(...)` raised "expects a str"), and
  the stubs had the wrong types. The generator now takes the accessor's type when the two are
  different kinds of value, keeps the declaration when they only differ in precision
  (String/StringName, Array/typed array, int/enum), and records each correction in the report.
  The write round trip found it.
- Verifier: an engine crash while creating a class skipped the retry in a fresh engine, so
  crashes that only happen after other classes counted as failures. The retry also opened a
  second engine on a project that was still locked by the first. Both are fixed.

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
- `gdweaver.geometry` (needs numpy): `array_mesh` (smooth or flat normals, UVs, colours,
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
- The `gdweaver` command (`python -m gdweaver`): `doctor` (checks the setup with a real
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
  - `python -m gdweaver.generate` builds `bindings/v4_6.json.gz` (lazy-loaded) and `v4_6.pyi` stubs from `extension_api.json`.
  - All 944 runtime classes, with enums as IntEnum/IntFlag, constants, signals, typed defaults and static methods.
  - `python -m gdweaver.verify` checks the bindings against ClassDB and writes BINDING_COVERAGE.md.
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
