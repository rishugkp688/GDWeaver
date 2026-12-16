# Test results (0.7.0a1)

## Unreleased 0.8 work (2026-12-16)

Full suite on Godot 4.8 with `GDWEAVER_VISUAL_TESTS=1`: **478 passed**, 0 failed, 0 skipped
(599 s). New: `tests/test_gi_bake.py` (3) and `tests/test_models.py` (3), which also pass on 4.6.
4.7.2 and 4.5.1 were not rerun for this change.

Editor bakes (2026-12-17): full suite on Godot 4.8 with `GDWEAVER_VISUAL_TESTS=1`: **484 passed**,
0 failed, 0 skipped (618 s). New: `tests/test_editor_bakes.py` (6: occluder bakes in the headless
editor, refusals, the editor's own errors, a windowed lightmap bake that lights a room after a
reload), which also passes 6/6 on 4.7.2, 4.6 and 4.5.1 (those full suites were not rerun). An
earlier full run had 2 failures caused by the new lightmap test (it recorded an unrelated
ResourceWarning; the editor it kept open then broke `test_objects::test_constructor_outside_session`);
the test was fixed before the run above. The baseline run before the change had one failure,
the known `test_benchmark_ridgeline::test_driving` braking flake (while other GPU work ran).

## Environment

- Engine: Godot v4.8.stable.official.6b1d9928d, v4.7.2.stable.official.ed1daf0bf,
  v4.6.stable.official.89cea1439 and v4.5.1.stable, the Linux x86_64 editor binaries, run
  headless, with a window for render and editor-window tests. The official export templates of
  4.6, 4.7.2 and 4.8 are installed (SHA-512 checked against the release's
  SHA512-SUMS.txt). Wine 11.23 runs the Windows builds.
- GPU: NVIDIA GTX 1650, Vulkan Forward+, Wayland.
- OS: Linux (CachyOS, kernel 7.3), Python 3.14.7, pytest 9.2.0, mypy 2.4.1.

## Full suite

    GODOT_BIN=/path/to/Godot_v4.6-stable_linux.x86_64 GDWEAVER_VISUAL_TESTS=1 .venv/bin/python -m pytest -q -rs

`testpaths` now includes `geo/tests`, the GDWeaver Geo prototype.

Results on 2026-12-15, after the third external review (49 new test cases; see CHANGELOG):
- **Godot 4.6-stable, full suite with `GDWEAVER_VISUAL_TESTS=1`: 472 passed, 0 skipped,
  0 failed** (631 s).
- The changed areas (`test_editor.py`, `test_files.py`, `test_export.py`, `test_skill.py`) on
  **4.8: 81 passed**. 4.7.2 and 4.5.1 were not rerun.
- New tests: `test_editor.py::test_recovery_never_replaces_the_exception_and_never_reuses_a_folder`;
  `test_files.py::test_rewritten_literals_escape_and_round_trip` (35 cases),
  `test_raw_and_escaped_gdscript_literals`, `test_moves_to_paths_with_quotes_load_in_godot`;
  `test_export.py::test_recover_restores_the_previous_build`,
  `test_recover_refuses_to_overwrite_a_later_build_and_can_discard`,
  `test_an_install_in_progress_is_not_reported_as_interrupted`,
  `test_concurrent_exports_into_one_folder` (four processes; before the fix three of four
  failed with `FileNotFoundError`, and a fresh project's preset creation raced).

Results on 2026-12-15, after the second external review (3 new tests; see CHANGELOG):
- **Godot 4.6-stable, full suite with `GDWEAVER_VISUAL_TESTS=1`: 430 passed, 0 skipped,
  0 failed** (622 s).
- The changed areas (`test_editor.py`, `test_files.py`, `test_export.py`, `test_skill.py`,
  with visual tests) on the other engines: **4.8: 39 passed; 4.7.2: 39 passed; 4.5.1:
  30 passed, 9 skipped** (export templates, as before). The full suite was not rerun on those three.
- New tests, each failing on the old code (reproduced by hand first):
  - `test_editor.py::test_failed_actions_cannot_be_redone_and_every_kind_is_undone`: redo
    after a failed action, a resource-only action, an action merged into an earlier step, and
    an action whose undo also fails.
  - `test_editor.py::test_closing_the_editor_protects_unsaved_tabs` (extended): an exception in
    the block keeps the editor open with its unsaved tab, writes a recovery copy outside the
    project, and still closes when nothing is unsaved.
  - `test_export.py::test_install_rollback_survives_a_failing_cleanup_and_leaves_a_manifest`.
  - `test_files.py::test_single_quoted_paths_and_moves_keep_other_text`.

Results on 2026-12-15, after adding Godot 4.7 and 4.8 (all with `GDWEAVER_VISUAL_TESTS=1`):
- **Godot 4.8-stable: 427 passed, 0 skipped, 0 failed** (562 s).
- **Godot 4.7.2-stable: 427 passed, 0 skipped, 0 failed** (574 s).
- **Godot 4.6-stable: 427 passed, 0 skipped, 0 failed** (587 s).
- **Godot 4.5.1-stable: 417 passed, 9 skipped, 1 failed** (554 s). The 9 skips are the export
  tests (no 4.5 templates). The failure was `test_benchmark_ridgeline.py::test_driving`: the
  car lost 9.1 m/s in one second of braking where the test asks for 10. It passed 3 runs out of
  3 when rerun alone, and nothing in this change touches it: a timing flake, not a 4.5 bug.

The first 4.8 run, before the fixes below, gave 4 failures: two bindings tests (the class-count
table, and 4.8's subclass lists in property types) and two editor tests (`open_scenes` on 4.8).

Results on 2026-12-14, after the stabilisation pass (9 new tests; see CHANGELOG):
- **Godot 4.6-stable, with `GDWEAVER_VISUAL_TESTS=1`: 427 passed, 0 skipped, 0 failed** (582 s).
  The same command on the tree before the pass gave 418 passed (553 s).
- **Godot 4.5.1-stable, the full suite with `GDWEAVER_VISUAL_TESTS=1`: 418 passed, 9 skipped,
  0 failed** (558 s). The 9 skips are export tests that need export templates; only 4.6's are
  installed. Every visual test ran on 4.5.1 too.

New tests in the stabilisation pass. The two export tests were run against the old
`export.py` and fail there; the editor-action bug was reproduced by hand on the old code
(the undo manager stayed inside an open action); the others test new behaviour:
- `test_export.py`: a refused export leaves no preset behind, and a failed one keeps
  `export_presets.cfg` byte for byte; an install that fails on its second file (injected
  `OSError`) leaves the earlier build exactly as it was.
- `test_editor.py`: a compound action whose second step is invalid, both refused before
  sending and failing inside Godot (validation switched off), leaves the scene and the history
  as they were, and later actions, undo and redo still work; a freed node is refused; closing
  the editor with an unsaved tab raises and keeps the editor open.
- `test_render.py`: `capture_all()` on a body moving at 30 m/s gives matching colour, depth
  and id masks when frozen, and mismatched ones with `freeze=False`.
- `test_files.py`: paths in GDScript, shader and project.godot comments are not references.
- `geo/tests`: an OSM area across the antimeridian gets a 1 km bounding box, not a global one.

The 10 warnings are expected: 3 probe warnings in test_b05, and autoload-restart notices from
the test_files game that test_editor reuses.

New tests in 0.6 and 0.7:
- `test_render.py` (13)
- `test_visual.py` (14)
- `test_editor.py` (10)
- `test_scale.py` (7)
- `geo/tests/test_geo.py` (6)
- 2 in `test_objects.py`: a temporary proxy in a batch; setting an object property to None.
  Both fail on the 0.5 code.

Changed tests:
- `test_objects.py::test_inheritance_matches_godot` and
  `test_qol.py::test_editor_singleton_is_refused_clearly` now expect editor classes to be
  bound and editor singletons to raise `EditorOnly`.

Before these changes, the same tree gave 358 passed on 4.6.

Bindings: after the generator change (stubs for 17 editor classes), `python -m gdweaver.generate`
ran for 4.6 and 4.5.1, and `python -m gdweaver.verify` verified 792 of 807 instantiable classes.
The coverage numbers moved slightly: 3,652 properties matched, against 3,647 before.
`tests/test_bindings.py`, which includes the mypy stub check, gave 24 passed.

Checks of the new code against the real engine, including failures it should catch:
- **Rendering:**
  - colour captures are compared with expected colours;
  - depth is compared with analytic distances to planes and boxes;
  - every pixel's instance id is checked against the geometry;
  - a headless session refuses captures with the fix.
- **Editor:**
  - undo and redo restore positions, child order and owners;
  - a closed tab and a restart refuse unsaved changes;
  - a move Godot's check rejects (a relative preload) is undone while tabs are open;
  - selection gizmos show up in, and disappear from, the windowed editor's viewport capture.
- **Scale:**
  - the fast paths (raw numpy arrays, numpy decode) give exactly what the slow paths give;
  - a benchmark run leaves 0 orphan nodes.
  - Timings are in docs/performance.md and are not asserted.
- **Geo:**
  - a sample town is built, saved and run in stock Godot;
  - a ball dropped on a roof stops on the roof (trimesh collider), and one dropped near the
    road stops on the terrain (heightmap collider);
  - a self-intersecting footprint and a multipolygon are skipped and counted.

## Earlier run (0.5.0a1)

**358 passed, 0 skipped, 0 failed** on Godot 4.6-stable (507 s), and **351 passed, 7 skipped,
0 failed** on 4.5.1-stable (479 s), on 2026-12-14.

## Installed wheel (0.7.0a1)

`python -m build` and `twine check` pass for `gdweaver-0.7.0a1` (sdist and wheel, now in
`dist/`). The wheel contains the render, editor, bench and visual modules, the docs and the
skill. It was installed with `[dev]` into clean venvs on Python 3.10.22 and 3.14.10, outside the
source tree, and a copy of `tests/` was run against it with `GDWEAVER_VISUAL_TESTS=1` on Godot
4.6: **333 passed, 0 failed** on each version. Left out: the game benchmarks and examples, and
`test_bindings.py` (they need the source tree). `test_acceptance.py` errors on import because it
loads the `poc` example script from the source tree; it is not a wheel failure.
`gdweaver doctor` from the wheel reported "all good".

## Installed wheel (0.5.0a1)

`python -m build` and `twine check` pass for `gdweaver-0.5.0a1` (sdist and wheel). The wheel
was installed with `[dev]` into clean venvs on Python 3.10.22 and 3.14.10, outside the source
tree. `gdweaver doctor` reported "all good". 176 engine tests (unit, CLI, files, export, skill,
authoring, objects, session state, math parity, Python data, both labs), run from a copy of
`tests/`, passed on each version.

## Usability benchmark

See docs/benchmarks.md: a fresh agent passed the three tasks on the first attempt each. Its
documentation findings were fixed.

## Earlier runs

The 0.4 run: **338 passed, 0 skipped, 0 failed** on 4.6 and 4.5.1 (2026-12-12); see CHANGELOG.

The run before: **323 passed, 0 skipped, 0 failed** in 399 s (2026-12-12, with `GDWEAVER_VISUAL_TESTS=1` and
`GDWEAVER_LEDGER` set, run with `-rfEs` so a failure would be named), after adding the
animation lab (`tests/test_lab_animation.py`, 11 tests), the tile world lab
(`tests/test_lab_tiles.py`, 15 tests), `test_saved_resource_is_referenced_not_copied` and
`test_variant_type_and_operator_constants`, and the fixes they led to (`project.save` path
ownership, `gd.TYPE_*`/`gd.OP_*`, the Quaternion/Basis constructor overloads). A second full run
without the ledger also gave 323 passed, 0 failed (401 s). Each lab file passed 3 runs in a row
on its own. Deliberately broken versions failed as they should:
swapped terrain peering bits (5 tile tests fail), a navigable wall tile (2), a solid GridMap
post (1), no root-motion track and no discrete update mode (4 animation tests). Ledger numbers
from this run: 261 of 14,462 generated methods invoked (was 128), 347 of 3,973 writable
properties set, 125 of 835 instantiable classes created, 161 of 944 classes with a member
exercised. The baseline before these changes gave 295 passed, 0 failed; the bridge `save`
change was made while it ran, so its later tests used the new bridge.

The run before: **295 passed, 0 skipped, 0 failed** in 400 s (2026-12-12, with `GDWEAVER_VISUAL_TESTS=1`), after
adding `tests/test_math_parity.py` (5 tests) and the local value-math fixes it led to (CHANGELOG,
"Changed" and "Fixed"). The run just before it, on the same tree with `GDWEAVER_LEDGER` set,
gave 294 passed and **1 failed**; that test passed when rerun on its own, and the run did not
record its name, so it is an unidentified flake (the suspect is
test_stock_game_autopilot_wins_without_sdk, seen once before). That ledger run is the source
of the BINDING_COVERAGE.md numbers before the labs.

The run before: **290 passed, 0 skipped, 0 failed** in 396 s (2026-12-12, with `GDWEAVER_VISUAL_TESTS=1` and
`GDWEAVER_LEDGER` set), after adding the property write round trip to the verifier,
`tests/test_roundtrip.py` (11 tests), the property-type corrections in the generator and the
bridge `props` fix. The verifier sweep inside test_roundtrip is kept out of the ledger
(`ledger.paused()`). Ledger numbers from this run: 127 of 14,462 generated methods invoked,
325 of 3,973 writable properties set, 107 of 835 instantiable classes created.

The run before: **279 passed, 0 skipped, 0 failed** in 399 s (2026-12-12, with `GDWEAVER_VISUAL_TESTS=1` and
`GDWEAVER_LEDGER` set), after adding the usage ledger, `tests/test_ledger.py` (6 tests) and the
singleton proxy fix. Before those changes the same tree gave 271 passed and 2 skipped (the two
visual tests, without `GDWEAVER_VISUAL_TESTS`). That ledger run is the source of the
"Exercised through the bridge" numbers in BINDING_COVERAGE.md: 127 of 14,462 generated methods
invoked from Python, 322 of 3,973 writable properties set, 104 of 835 instantiable classes created.

The run before: **273 passed, 0 skipped, 0 failed** in 397 s (2026-12-11, with `GDWEAVER_VISUAL_TESTS=1`), after
adding the ARCANE ASCENT example and its 9 tests; no SDK code changed. The previous full run:
**264 passed, 0 skipped, 0 failed** in 491 s, with `GDWEAVER_VISUAL_TESTS=1` on a machine with
a display (Wayland), after the 0.3 changes (protocol 3, MultiMesh redirection, geometry helpers,
CLI, the navigation wait and the RIDGELINE roll stabiliser). The run before the last edits
(input actions, typing fixes and docs) gave 261 passed, 0 failed.

The baseline run before these changes stopped at 1 failure in 148 tests:
`test_bake_mesh_geometry_with_csg` found no navigation path. Rerunning that test alone passed
2 of 3 times. The cause is Godot 4.6's asynchronous navigation-map sync: the test queried after a
fixed 3 physics frames, and the map was sometimes still empty (traced frame by frame: region
iteration 0 at frame 1, map rebuilt with it at frame 3). A first fix that waited for the map's
iteration id to stop changing made it worse (it returned while the map was still empty). The
fix in `game.wait_for_navigation()` waits until every region has synced and the map has
rebuilt after that. `tests/test_navigation.py` then passed 8 of 8 runs.

RIDGELINE barrier hits, measured with a bench script (player car placed 3.5 m from the centre
line at 50/70/90/110 km/h, heading 8/15/25 degrees into the barrier, both sides, throttle held,
peak tilt over 2 s): before, up to 54 degrees (about 50 at 70 km/h and 15 degrees). With the roll
stabiliser at 8/3 per kg, up to 42. At 20/6, up to 22. At 30/8 (shipped), up to 17. All of the
tilt was roll; pitch stayed under 8 degrees. `test_barrier_hits_stay_upright` checks 70/15 and
90/25 on both sides stay under 30 degrees, and that the car reached the barrier.

Earlier notes (0.2):

**237 passed, 0 skipped, 0 failed** in 278 s and again in 277 s (two full runs in a row), with
`GDWEAVER_VISUAL_TESTS=1` on a machine with a display (Wayland), after the HOLLOW CREEK MultiMesh fix
and the RIDGELINE roll-over fix (2026-12-11). Without that variable the two window tests are skipped.

Between those fixes, two full runs gave 236 passed, 1 failed: `test_driving` (RIDGELINE) at its
braking check. Braking was not the cause. Logging the car showed it had rolled onto its side
before the brakes went on: at about 21 m/s, full left lock lifted both left wheels within 0.2 s;
the car crossed the road on two wheels, climbed the barrier and slid on its side, where neither
the wheel brakes nor the grounded-only brake force act. The roll came from a centre of mass set
too high (y = 0.36) for tyres that hold about 1.9 g, and from a 0.07 rad floor on the speed-limited
steering angle, which above about 27 m/s let full lock ask for more than 1.9 g (about 5 g at
45 m/s). The car was on the edge of tipping, and its speed when the test steered varies from run
to run with the random start-light delay (20.9-22.6 m/s in the logged runs), so the outcome varied;
the earlier passing runs were not logged.

A bench script (full lock for 0.6 s from 12 to 45 m/s, rivals removed) measured peak roll of
18-169 degrees with wheels lifting at every speed before the fix, and 2.5-3.7 degrees with all four
wheels down after it (centre of mass y = 0.15, steering floor 0.02 rad). `test_driving` now asserts
that the car stays within about 11 degrees of upright through a right-then-left steer (it measured
21 degrees on the old car), and turns right first, because the player starts left of the centre
line and the old left turn ran it into the barrier before the braking check. Its other assertions
are unchanged. After the fix: the RIDGELINE file passed 6 of 6 runs, and both full runs passed.

One earlier full run on the same code had 1 failure: `test_stock_game_autopilot_wins_without_sdk`
(HOLLOW CREEK in the stock binary). Its output was not kept. It did not happen again in the next
full run, two runs of that test file, or four runs of the same command by hand, all of which won
waves 5-6 with no errors. It is treated as an intermittent game-side failure that has not been
explained yet.

`test_gameplay` (HOLLOW CREEK) also failed once in a full run: the pistol headshot missed. Measured
over 50 repeats of its scenario, the old fixed aim missed about one shot in twenty on both the
previous build and the current one (2/25 and 1/25). The game's random spread, camera shake and
the zombie's facing move the head hitbox, so the miss rate did not come from the navmesh change.
The test now aims at the hitbox's actual position, as the game's autopilot does: 50/50 kills.
Its assertions (one kill, one headshot, score 150, 11 rounds left) are unchanged.
The older full log, from before tests/test_dx.py was added, is in `docs/evidence/pytest-full.txt`.

| File | Tests | Result | What it covers |
| --- | ---: | --- | --- |
| test_unit.py | 53 | passed | Codec (including raw packed arrays, float32 rounding and numpy input) and transport against a fake bridge (no engine) |
| test_acceptance.py | 16 | passed | AT-01…AT-15, including AT-02 capability gating, AT-13 editor re-save stability and AT-15 export |
| test_hardening.py | 42 | passed | B-01…B-09 and scene ownership |
| test_objects.py | 30 | passed | OL-01…OL-07, VB-01…VB-07 and the extra value-semantics scenarios, batches, NotInSceneTree |
| test_bindings.py | 24 | passed | Generated metadata, TYPE_*/OP_* constants, lazy import, class factory, defaults, coercion, stubs, BG-04 mypy |
| test_authoring.py | 13 | passed | Scripts, settings, scene open/edit/save, saved resources referenced (not copied) by later scenes, signals in stock Godot, play-testing, embedded-copy and group refusal, imported-material guard (M-01/M-02/M-09/M-10) |
| test_benchmark_platformer.py | 6 | passed | Platformer generated, imported, re-saved unchanged by the editor, won by autopilot in stock Godot, play-tested |
| test_benchmark_dungeon.py | 7 | passed | 3D dungeon generated, autopilot route checked, imported, 7 scenes re-saved unchanged by the editor, cleared by autopilot in stock Godot (5 gems, key, door, 2 slimes, exit), play-tested |
| test_benchmark_hollow_creek.py | 8 | passed | 3D zombie shooter generated with a pre-baked navmesh (identical to a runtime bake), no unexpected build warnings, play-tested with `user_args`, imported, 18 scenes re-saved unchanged by the editor, autopilot wins waves 5-6 in stock Godot, play-tested (movement, headshot kill, damage, death screen) |
| test_benchmark_arcane_ascent.py | 9 | passed | 3D spell platformer: the build's jump-reachability check (and that it rejects a too-wide chasm), the jump model checked against the engine, no unexpected build warnings, MultiMesh buffers saved, imported, 26 scenes re-saved unchanged by the editor, autopilot runs menu -> summit screen in stock Godot with real damage and no falls, start at checkpoint 3, play-tested (movement, double jump, braziers raising stones, slime kill, locked/unlocked Frost, ice raft, falling in the lake, Wind Dash, gems, finish) |
| test_benchmark_ridgeline.py | 9 | passed | 3D racing game: glancing barrier hits stay upright, track geometry limits, no unexpected build warnings, every saved MultiMesh carries its instance buffer, imported, 8 scenes re-saved unchanged by the editor, autopilot finishes a 2-lap race to the results screen in stock Godot, play-tested (start lights, throttle, steering, braking, reset, rivals racing, pause, quality presets) |
| test_dx.py | 11 | passed | Script methods on proxies (arguments, defaults, keywords, inherited, batch, play), `scripts.deferred()` (out-of-order preloads, unsaved-preload report, real errors kept), screenshot refusal and pixel-checked screenshots at game times (window test, opt-in) |
| test_layout.py | 8 | passed | Control layout modes in every parent context: no false warnings, saved `layout_mode` values, editor re-save unchanged, stock run, runtime layout, reparenting, opened-scene edits, warnings that remain for real mistakes |
| test_navigation.py | 9 | passed | Baking navigation while authoring: no game code runs, nothing left behind, same mesh as Godot's own bake of the saved scene in a running game (colliders, instanced sub-scenes, CSG, groups, region as root, 2D), path around a wall in the stock game, an unbaked control, errors and warnings |
| test_session_state.py | 15 | passed | `project.unsaved()` (scenes by content, opened scenes, trees, saved .tres, in-memory settings), restart refusal and `discard_unsaved`, settings rollback (refused write, read-only project.godot), script `extends` guard (live users, saved scene), failed script write restored, inherited scenes (create, base changes reach it, open/edit/save, three levels, stock run, removed/renamed nodes refused, inheritance checked), instance root refused, scene cache refreshed after save |
| test_user_args.py | 6 | passed | `user_args` for play sessions (autoload sees them at startup, spaces and `=` kept, same args do not restart, new args restart, and refuse with `UnsavedChanges` while work is unsaved, empty list clears), `open_project`/`restart`, stock runs, type checks |
| test_math_parity.py | 5 | passed | Local value math against the engine: 3,139 results (every public method, operator, constructor and constant of the 16 value types, random float32-exact inputs plus ties, gimbal-lock bases and thresholds) agree within 2e-5 of the result's size; every member has a case; no member Godot's builtin lacks; refusals match Godot's; int/float promotion |
| test_python_data.py | 11 | passed | Packed arrays through the engine (exact int64/float64, float32 rounding, 50,000 vectors), numpy properties, MultiMesh instance calls kept and saved and read by the stock binary, 2D and defaults, refusals, `save_image` (PNG, EXR), terrain collider at the array's heights (raycasts), mesh normals and validation, MultiMesh helper, images, curves, editor re-save of a generated scene |
| test_example_island.py | 3 | passed | numpy island built and play-tested, stock run with no errors, editor re-save unchanged |
| test_cli.py | 5 | passed | `gdweaver doctor` (real session; missing binary), `new` builds a starter that runs, `run` reports engine errors, `import` |
| test_qol.py | 3 | passed | `input_actions` from names (keys, mouse, joypad, axes, suggestions), `import_files` of a glTF mid-session, `wait_for_navigation` |
| test_examples.py | 2 | passed | Quickstart, and the Movie Maker capture test (window test, opt-in with `GDWEAVER_VISUAL_TESTS=1`) |
| test_lab_animation.py | 11 | passed | Animation lab: every track type after a reload (value linear/cubic/discrete, bezier, bone position/rotation/scale, method), values at seek times against the tracks' interpolation and the keys, BoneAttachment3D, method calls and `animation_finished` in time, loop and ping-pong, BlendSpace1D and Blend2 values, state machine travel, root motion total, Tween sequence, authoring-time playback saved (engine fact), stock run |
| test_lab_tiles.py | 15 | passed | Tile world lab: TileSet after a reload (layers, terrain set, 16 peering-bit tiles, collision and navigation polygons, custom data, scene source), scenes reference the saved .tres, cells and coordinates, terrain solver on 5 shapes and a path, falling body lands on tiles, navigation path round the wall, scene tiles as nodes, GridMap reload and ray collision, stock run |

The two window tests (`test_capture_frames_experimental`, `test_screenshot_at_times`) ran and
passed in this run. In a run without `GDWEAVER_VISUAL_TESTS=1` they are skipped, and a skip is
**not** a pass.

## Other checks run

| Check | Command | Result |
| --- | --- | --- |
| Bridge compiles (check-only) | `godot --headless --path <proj> --check-only --script res://.gdweaver/bridge.gd` | exit 0, no errors |
| Bindings vs engine | `python -m gdweaver.verify` (15 s) | 944/944 classes name-verified; 792/807 instantiable classes created, every property read, then freed. The 15 failures are engine-expected (BINDING_COVERAGE.md). Write round trip: 3,647 of 3,973 read-write properties match on every class tested, 70 adjusted or unchanged, 51 refused with an engine error, 205 not written (no test value, or on no creatable class). 16,968 writes, 0 crashes. |
| Stub typing | part of test_bindings (BG-04) | stubs: 0 errors; good script passes; bad script gets the expected errors |
| Wheel contents | `pip wheel . && unzip -l` | bridge, `v4_6.json.gz`, `v4_6.pyi`, report, `py.typed` included |
| Legacy low-level example | `python examples/poc.py <copy of fixture>` | saved `res://main.tscn`, 59 ops, 0 orphans after free |
| Platformer in a stock window | Movie Maker, 150 frames | frames 29 and 129 inspected: HUD 0/5 then 1/5, player, platforms and coins drawn (`docs/evidence/`) |
| HOLLOW CREEK in a stock window | `godot --path <game> -- --autopilot --capture=<dir>` | menu, settings, how-to, pause, HUD and win screens inspected (`docs/evidence/hollow_creek_*.png`) |
| RIDGELINE in a stock window | `godot --path <game> -- --autopilot --laps=2 --capture=<dir>` | menu, garage, race setup, all three cameras, HUD and results inspected; 55-60 fps on High (GTX 1650) (`docs/evidence/ridgeline_*.png`) |
| ARCANE ASCENT in a stock window | `godot --path <game> -- --autopilot --capture=<dir>` | menu, how-to, settings, braziers, lake rafts, dash, updraft, spiral, checkpoints and summit screens inspected; 59 fps average (GTX 1650) (`docs/evidence/arcane_ascent_*.png`) |
| Movie Maker headless | `godot --headless --write-movie ...` | **crash (segfault) in Godot 4.6**; recorded as an engine limitation |

## Engine assumptions

Verified (each by a test or an experiment named here):

- `Object.set_indexed` writes nested components: `position:y`, `transform:origin:x`,
  `transform:basis:x:y`, `modulate:g`, `size:x` (test_objects VB-*).
- `CONNECT_PERSIST` connections are packed and run in stock Godot (test_signals_persist_and_run_in_stock_godot).
- `PackedScene.instantiate(GEN_EDIT_STATE_INSTANCE)` makes `pack()` store only overrides.
  With the old default, imported sub-resources are embedded silently (test_save_refuses_embedded_copy_and_keeps_old_file).
- Imported `.gltf` loads as a PackedScene at runtime (M-02). Material provenance shows as
  `res://x.gltf::...` (M-09). A surface override in an editable instance persists and runs (M-01/M-10).
- `ProjectSettings.save` rewrites only the header comment and `config/features` besides the edited keys
  (test_settings_only_edited_lines_change).
- Re-packing an unchanged scene is byte-identical except for random ext_resource ids and `unique_id`.
- `ClassDB.class_call_static` works for true static methods.
- An AnimationPlayer outside a tree applies its tracks on `play()` + `seek(t, true)`, `stop()`
  does not undo it, and the values are saved (test_playing_while_authoring_is_saved).
- The first physics tick after `play()` applies time 0 without advancing (test_playback_in_time_calls_methods_and_finishes, test_loop_modes).
- TileMapLayer terrain functions (`set_cells_terrain_connect`/`_path`) work on a layer that is
  not in a tree (test_terrain_connect_matches_neighbours).

Disproved or corrected:

- Autoload names are **not** usable by newly compiled scripts in a running session; a restart is needed.
- `Control.set_anchors_preset` from code does **not** match what the editor saves: the editor also
  switches `layout_mode` and the grow directions. The SDK helper does both, and the editor re-save test passes.
- Movie Maker does **not** work with `--headless` in 4.6 (crash).
- `ResourceSaver.save()` does **not** give a resource of no file the saved path (flags 0), so
  scenes embedded copies of resources saved with `project.save()`. The bridge now takes the path
  over (test_saved_resource_is_referenced_not_copied).
- A finished Tween is still `is_valid()` a few ticks after `finished` (the lab checks `is_running()`).
- Groups added without `persistent=true` are dropped on save. This is engine behaviour, now caught.
