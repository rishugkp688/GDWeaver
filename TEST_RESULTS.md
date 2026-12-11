# Test results (0.4 in progress)

## Environment

- Engine: Godot v4.6.stable.official.89cea1439, the Linux x86_64 editor binary run headless.
  A windowed run was used only for the capture experiment.
- OS: Linux (CachyOS, kernel 7.3), Python 3.14.7, pytest 9.2.0, mypy 2.4.1.

## Full suite

    GODOT_BIN=/path/to/Godot_v4.6-stable_linux.x86_64 .venv/bin/python -m pytest -v -rs

**279 passed, 0 skipped, 0 failed** in 399 s (2026-12-12, with `GODOT_SDK_VISUAL_TESTS=1` and
`GODOT_SDK_LEDGER` set), after adding the usage ledger, `tests/test_ledger.py` (6 tests) and the
singleton proxy fix. Before those changes the same tree gave 271 passed and 2 skipped (the two
visual tests, without `GODOT_SDK_VISUAL_TESTS`). That ledger run is the source of the
"Exercised through the bridge" numbers in BINDING_COVERAGE.md: 127 of 14,462 generated methods
invoked from Python, 322 of 3,973 writable properties set, 104 of 835 instantiable classes created.

The run before: **273 passed, 0 skipped, 0 failed** in 397 s (2026-12-11, with `GODOT_SDK_VISUAL_TESTS=1`), after
adding the ARCANE ASCENT example and its 9 tests; no SDK code changed. The previous full run:
**264 passed, 0 skipped, 0 failed** in 491 s, with `GODOT_SDK_VISUAL_TESTS=1` on a machine with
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
`GODOT_SDK_VISUAL_TESTS=1` on a machine with a display (Wayland), after the HOLLOW CREEK MultiMesh fix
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
| test_bindings.py | 23 | passed | Generated metadata, lazy import, class factory, defaults, coercion, stubs, BG-04 mypy |
| test_authoring.py | 12 | passed | Scripts, settings, scene open/edit/save, signals in stock Godot, play-testing, embedded-copy and group refusal, imported-material guard (M-01/M-02/M-09/M-10) |
| test_benchmark_platformer.py | 6 | passed | Platformer generated, imported, re-saved unchanged by the editor, won by autopilot in stock Godot, play-tested |
| test_benchmark_dungeon.py | 7 | passed | 3D dungeon generated, autopilot route checked, imported, 7 scenes re-saved unchanged by the editor, cleared by autopilot in stock Godot (5 gems, key, door, 2 slimes, exit), play-tested |
| test_benchmark_hollow_creek.py | 8 | passed | 3D zombie shooter generated with a pre-baked navmesh (identical to a runtime bake), no unexpected build warnings, play-tested with `user_args`, imported, 18 scenes re-saved unchanged by the editor, autopilot wins waves 5-6 in stock Godot, play-tested (movement, headshot kill, damage, death screen) |
| test_benchmark_arcane_ascent.py | 9 | passed | 3D spell platformer: the build's jump-reachability check (and that it rejects a too-wide chasm), the jump model checked against the engine, no unexpected build warnings, MultiMesh buffers saved, imported, 26 scenes re-saved unchanged by the editor, autopilot runs menu -> summit screen in stock Godot with real damage and no falls, start at checkpoint 3, play-tested (movement, double jump, braziers raising stones, slime kill, locked/unlocked Frost, ice raft, falling in the lake, Wind Dash, gems, finish) |
| test_benchmark_ridgeline.py | 9 | passed | 3D racing game: glancing barrier hits stay upright, track geometry limits, no unexpected build warnings, every saved MultiMesh carries its instance buffer, imported, 8 scenes re-saved unchanged by the editor, autopilot finishes a 2-lap race to the results screen in stock Godot, play-tested (start lights, throttle, steering, braking, reset, rivals racing, pause, quality presets) |
| test_dx.py | 11 | passed | Script methods on proxies (arguments, defaults, keywords, inherited, batch, play), `scripts.deferred()` (out-of-order preloads, unsaved-preload report, real errors kept), screenshot refusal and pixel-checked screenshots at game times (window test, opt-in) |
| test_layout.py | 8 | passed | Control layout modes in every parent context: no false warnings, saved `layout_mode` values, editor re-save unchanged, stock run, runtime layout, reparenting, opened-scene edits, warnings that remain for real mistakes |
| test_navigation.py | 9 | passed | Baking navigation while authoring: no game code runs, nothing left behind, same mesh as Godot's own bake of the saved scene in a running game (colliders, instanced sub-scenes, CSG, groups, region as root, 2D), path around a wall in the stock game, an unbaked control, errors and warnings |
| test_user_args.py | 6 | passed | `user_args` for play sessions (autoload sees them at startup, spaces and `=` kept, same args do not restart, new args restart with an accurate warning, empty list clears), `open_project`/`restart`, stock runs, type checks |
| test_python_data.py | 11 | passed | Packed arrays through the engine (exact int64/float64, float32 rounding, 50,000 vectors), numpy properties, MultiMesh instance calls kept and saved and read by the stock binary, 2D and defaults, refusals, `save_image` (PNG, EXR), terrain collider at the array's heights (raycasts), mesh normals and validation, MultiMesh helper, images, curves, editor re-save of a generated scene |
| test_example_island.py | 3 | passed | numpy island built and play-tested, stock run with no errors, editor re-save unchanged |
| test_cli.py | 5 | passed | `gdweaver doctor` (real session; missing binary), `new` builds a starter that runs, `run` reports engine errors, `import` |
| test_qol.py | 3 | passed | `input_actions` from names (keys, mouse, joypad, axes, suggestions), `import_files` of a glTF mid-session, `wait_for_navigation` |
| test_examples.py | 2 | passed | Quickstart, and the Movie Maker capture test (window test, opt-in with `GODOT_SDK_VISUAL_TESTS=1`) |

The two window tests (`test_capture_frames_experimental`, `test_screenshot_at_times`) ran and
passed in this run. In a run without `GODOT_SDK_VISUAL_TESTS=1` they are skipped, and a skip is
**not** a pass.

## Other checks run

| Check | Command | Result |
| --- | --- | --- |
| Bridge compiles (check-only) | `godot --headless --path <proj> --check-only --script res://.godot_sdk/bridge.gd` | exit 0, no errors |
| Bindings vs engine | `python -m godot_sdk.verify` | 944/944 classes name-verified; 791/807 instantiable classes created with all 17,887 property reads. The 16 failures are engine-expected (BINDING_COVERAGE.md). |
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

Disproved or corrected:

- Autoload names are **not** usable by newly compiled scripts in a running session; a restart is needed.
- `Control.set_anchors_preset` from code does **not** match what the editor saves: the editor also
  switches `layout_mode` and the grow directions. The SDK helper does both, and the editor re-save test passes.
- Movie Maker does **not** work with `--headless` in 4.6 (crash).
- Groups added without `persistent=true` are dropped on save. This is engine behaviour, now caught.
