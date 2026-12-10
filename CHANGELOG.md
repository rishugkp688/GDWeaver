# Changelog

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
