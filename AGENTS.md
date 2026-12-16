# Rules for changing gdweaver (humans and coding agents)

## Non-negotiable

1. **Generated projects must not depend on the SDK.** Nothing from `gdweaver` may end up in
   a user's project after a session closes. `test_at10_no_sdk_residue` and
   `test_generated_files` check this. Godot stays the source of truth: never write `.tscn`
   or `.tres` text by hand when the engine can save it.
2. **Verify against the real binary.** Every engine-facing behaviour needs a test that runs
   `GODOT_BIN`. Mocks (`tests/test_unit.py`) test only the codec and transport.
3. **Never swallow errors.** Engine errors during an operation fail that operation. Do not
   add filters that hide Godot output. Improve the error message instead.
4. **Never weaken a test to make it pass.** Do not loosen assertions, swap a failing engine
   test for a mock, or mark it skipped. A skipped test is not a pass. Report skips with their reason.
5. **Never delete or overwrite user files.**
   - Writes refuse different existing content unless the caller passes `overwrite=True`.
   - Failed saves restore the previous bytes.
   - Cleanup removes only what the SDK created: `.gdweaver/`, its own temp files and freed objects.
6. **Existing projects: refuse rather than risk.** If an edit cannot be verified to round-trip,
   raise an actionable error. Do not widen coverage with unverified modifications.
7. **Shared imported resources are never edited silently.** Do not claim an instance override
   persists unless a test reopens it and runs it in stock Godot.
8. **No MCP dependency.** The transport is our own loopback JSON-RPC.
9. **Check the official documentation first.** Read the official docs for the Godot version
   you run (or the Python, numpy or Blender docs) before using or describing an API. Do not
   work from memory. Follow OFFICIAL_DOCS.md, which lists the sources and what to do when the
   docs and the engine disagree.

## Workflow

- Run `GODOT_BIN=... .venv/bin/python -m pytest -q` before and after a change. Update
  TEST_RESULTS.md with the real numbers.
- If you change `generate.py`:
  1. Run `python -m gdweaver.generate --godot $GODOT_BIN`.
  2. Run `python -m gdweaver.verify` to rewrite BINDING_COVERAGE.md.
  3. Run `pytest tests/test_bindings.py`, which includes the mypy stub check.
- Coverage numbers in BINDING_COVERAGE.md come from a ledger run (see docs/testing.md,
  "Measuring which engine API the tests exercise"). Do not write invocation counts by hand,
  and do not call an invoked method "verified": invocation is not checked behaviour.
- A property that **matched** in the verifier's write round trip has a setter and getter that
  agree on a fresh object. Say that, not that the property "works": what it does is untested.
- Local value math (`variant.py`) must give Godot's answer. A new method or operator on a
  value type needs a case in `tests/test_math_parity.py` (the test fails without one), and a
  member Godot's type lacks does not belong on the Python type (`PY_ONLY` lists the helpers
  that are allowed, with the reason).
- Subsystem coverage comes from feature labs (`tests/test_lab_*.py`). A lab test makes the
  engine do something and checks the result (a value at a time, a tile chosen, a body that
  landed), loads the saved files back, and the lab ends with a stock run. Record what a lab does
  not cover in KNOWN_LIMITATIONS.md instead of implying it.
- Multi-file operations (moves, exports) are all or nothing: work in a staging place or keep the
  old bytes, check the result with stock Godot, and put everything back on any failure. A test
  compares the project snapshot before and after a refused or failed operation.
- A user-visible API change also updates `gdweaver/skill/SKILL.md`. `tests/test_skill.py` runs
  its build script and fails on any name, error or command in it that does not exist.
- The package, import, command, cache folder (`~/.cache/gdweaver`), temporary project folder
  (`.gdweaver/`) and environment variables (`GDWEAVER_*`) all use the one name, gdweaver.
- If you change the bridge, check that it compiles:
  `godot --headless --path <proj> --check-only --script res://.gdweaver/bridge.gd` (see HANDOFF.md).
- Engine assumptions belong in tests, not comments. When an experiment disproves one, write
  it down in KNOWN_LIMITATIONS.md and CHANGELOG.md.
- The wire protocol is versioned (`PROTOCOL` in `runtime.py` and the bridge). Change both
  together, and keep the decoder accepting the older forms where it costs nothing.
- Use status words precisely: implemented, verified, partial, unsupported, blocked, design-only.

## Where things are

| Layer | File |
| --- | --- |
| Authoring API | `gdweaver/project.py` |
| Proxies, classes, bound views, batches | `gdweaver/objects.py` |
| Session, batch state machine, error mapping | `gdweaver/runtime.py` |
| Wire codec / transport / launcher | `variant.py`, `transport.py`, `engine.py` |
| Bridge (GDScript, runs inside Godot) | `gdweaver/bridge/gdweaver_bridge.gd` |
| Bindings generator and verifier | `generate.py`, `verify.py` (write round-trip values: `roundtrip.py`), `bindings/` |
| numpy helpers (meshes, terrain, MultiMesh, images, curves) | `gdweaver/geometry.py` |
| `gdweaver` command | `gdweaver/cli.py` |
| Reference graph and moves | `gdweaver/files.py` |
| Export presets, templates, builds | `gdweaver/export.py` |
| Agent skill | `gdweaver/skill/SKILL.md` (checked by `tests/test_skill.py`) |
| Render sessions and captures; golden images | `gdweaver/render.py`, `gdweaver/visual.py` |
| Editor sessions (tabs, selection, undo, editor-only bakes) | `gdweaver/editor.py` |
| Placing imported models | `gdweaver/models.py` |
| Scale benchmark | `gdweaver/bench.py` |
| Usage ledger | `gdweaver/ledger.py` |
| Exceptions | `gdweaver/errors.py` |
| Feature labs (animation, tiles) | `tests/test_lab_animation.py`, `tests/test_lab_tiles.py` |
| Rendering, editor, bakes, models tests | `tests/test_render.py`, `test_visual.py`, `test_editor.py`, `test_gi_bake.py`, `test_editor_bakes.py`, `test_models.py` |
| User documentation | `docs/` (update it with any user-visible change) |
