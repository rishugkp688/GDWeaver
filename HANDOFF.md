# gdweaver – M0 handoff

> **Historical (M0).** M0.5 and M1 are complete in 0.2.0.dev0: B-01…B-09 below are fixed,
> and the bound-vector caution is implemented and covered by VB-01…VB-07. For the current
> state see README.md, CHANGELOG.md, KNOWN_LIMITATIONS.md and TEST_RESULTS.md. The commands
> below still work, but the requirements are current in README.md (Godot 4.5 to 4.8).

**Status:** architecture locked (10 Dec 2026). Design changes paused until M0 results are in.
Design doc, roadmap, assumptions register and official references:
https://claude.ai/artifact/EG484hNhojKJgAxkoTaUoB

**Product success criterion:** Python creates a playable Godot game, and that game opens and
runs in an unmodified Godot editor without this library.

**What M0 proves:** the GDScript bridge compiles and starts in real Godot 4.6, Python connects
securely, creates real objects, builds and saves a 3D scene with a gameplay script, shuts the
bridge down, and the scene reopens and runs in stock Godot.

Nothing here has run on a real engine yet. Only `tests/test_unit.py` (22 tests, no Godot) passed.

---

## Requirements

- Godot **4.6.x** standard (not .NET) editor binary. On Windows use the `_console.exe` build.
- Python 3.10 or newer.

## Commands

Run from the unzipped `gdweaver` folder. Steps stop at the first failure; send back the output.

### 1. Set up

macOS / Linux:

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -e . pytest
    export GODOT_BIN=/path/to/godot          # macOS: /Applications/Godot.app/Contents/MacOS/Godot
    "$GODOT_BIN" --version                   # expect 4.6.x.stable...

Windows (PowerShell):

    py -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -e . pytest
    $env:GODOT_BIN = "C:\path\to\Godot_v4.6.x-stable_win64_console.exe"
    & $env:GODOT_BIN --version

### 2. Python side (no Godot needed)

    python -m pytest tests/test_unit.py -q            # expect: 22 passed

### 3. Does the bridge compile? (check-only, nothing runs)

macOS / Linux:

    mkdir -p tests/fixtures/poc_project/.gdweaver
    cp gdweaver/bridge/gdweaver_bridge.gd tests/fixtures/poc_project/.gdweaver/bridge.gd
    "$GODOT_BIN" --headless --path tests/fixtures/poc_project --check-only --script res://.gdweaver/bridge.gd; echo "exit=$?"
    rm -rf tests/fixtures/poc_project/.gdweaver

Windows (PowerShell):

    New-Item -ItemType Directory -Force tests\fixtures\poc_project\.gdweaver | Out-Null
    Copy-Item gdweaver\bridge\gdweaver_bridge.gd tests\fixtures\poc_project\.gdweaver\bridge.gd
    & $env:GODOT_BIN --headless --path tests\fixtures\poc_project --check-only --script res://.gdweaver/bridge.gd; "exit=$LASTEXITCODE"
    Remove-Item -Recurse tests\fixtures\poc_project\.gdweaver

Expect `exit=0` and no `SCRIPT ERROR` lines. Any parse error here is bug B-00; send it.

### 4. Acceptance tests (AT-01, AT-03 to AT-12, AT-14)

    python -m pytest tests/test_acceptance.py -v -x --tb=long 2>&1 | tee m0-results.txt

(PowerShell: `... 2>&1 | Tee-Object m0-results.txt`)

### 5. The product check, by hand

macOS / Linux:

    cp -r tests/fixtures/poc_project /tmp/poc_game
    python examples/poc.py /tmp/poc_game
    "$GODOT_BIN" --editor --path /tmp/poc_game        # unmodified editor; open main.tscn, press F6

Windows: copy `tests\fixtures\poc_project` to e.g. `C:\temp\poc_game`, then
`python examples\poc.py C:\temp\poc_game` and `& $env:GODOT_BIN --editor --path C:\temp\poc_game`.

Pass: the editor opens the project with no errors in the Output panel; `main.tscn` shows the
box, sphere, floor, light, camera, prop instance and Player; running it rotates the Player and
prints `PLAYER_ROTATION` in the Output panel. No `.gdweaver` folder remains.

### 6. Send back

`m0-results.txt`, the `--version` line, your OS, the step-3 output, and for step 5 any errors
from the editor's Output panel (a screenshot is fine).

---

## Known bugs in this prototype (not fixed on purpose: M0 first)

| ID | Bug | Where | Effect |
| --- | --- | --- | --- |
| B-01 | Sends use `put_data`, which blocks until sent (StreamPeer docs) | bridge `_send` | A slow Python reader can freeze the game loop |
| B-02 | Signal handler takes at most 4 args | bridge `_on_signal` | Signals with more args fail to connect |
| B-03 | Typed object arrays lose their element type | bridge `_enc` | `Array[Node]` comes back untyped |
| B-04 | `PackedInt64Array` values above 2^53 lose precision (json.cpp parses numbers as floats) | codec, both sides | Silent corruption of large int64s |
| B-05 | No engine error capture | bridge | An op can report success when Godot only printed an error |
| B-06 | No frame size limit, no protocol version check, reply ids not matched | transport | Malformed input not rejected cleanly |
| B-07 | No startup timeout; no automatic import step | bridge, launcher | Bridge waits forever if no client; projects needing imported assets fail on a fresh clone (the PoC fixture has none) |
| B-08 | Bridge copied into `<project>/.gdweaver/` | launcher | Left behind if Python is killed with -9 |
| B-09 | AT-02, AT-13, AT-15 not implemented | tests | Capability gating, re-save stability and export not covered |

## Assumptions M0 settles first

From the register in the design doc (full list there, A-01 to A-14 and M-01 to M-10):

- **A-01** `res://` is writable when the editor binary runs a project folder headless (AT-03)
- **A-02** a script attached at runtime saves as an external reference and reopens cleanly (AT-08, AT-11, AT-12)
- **A-03** autoloads run under the `--script` bridge (documented in main.cpp; AT-14)
- **A-11** full-precision JSON keeps 64-bit floats exact (AT-05)

## Caution for M1: property-bound vectors change reference semantics

The M1 design makes `node.position` return a vector bound to that property, so
`node.position.y += 1` writes back as in GDScript. This changes reference semantics:

- `p = node.position; p.y = 2` **moves the node**. In GDScript `var p = position` is a copy.
- `a.position = b.position` must copy the value, not share the binding.

These must be documented in the API docs and tested explicitly (VB-01 to VB-07 in the design
doc) before bound vectors ship. If any fail, fall back to plain values with explicit reassignment.

## Official references used

- PackedScene: https://docs.godotengine.org/en/latest/classes/class_packedscene.html
- JSON: https://docs.godotengine.org/en/stable/classes/class_json.html
- Command line: https://docs.godotengine.org/en/latest/tutorials/editor/command_line_tutorial.html
- StreamPeer: https://raw.githubusercontent.com/godotengine/godot/4.6/doc/classes/StreamPeer.xml
- Logger: https://raw.githubusercontent.com/godotengine/godot/4.6/doc/classes/Logger.xml
- Array: https://raw.githubusercontent.com/godotengine/godot/4.6/doc/classes/Array.xml
- ProjectSettings: https://raw.githubusercontent.com/godotengine/godot/4.6/doc/classes/ProjectSettings.xml
- Resource / MeshInstance3D / GeometryInstance3D: https://raw.githubusercontent.com/godotengine/godot/4.6/doc/classes/
- json.cpp: https://raw.githubusercontent.com/godotengine/godot/4.6/core/io/json.cpp
- main.cpp: https://raw.githubusercontent.com/godotengine/godot/4.6/main/main.cpp
- editor_file_system.cpp: https://raw.githubusercontent.com/godotengine/godot/4.6/editor/file_system/editor_file_system.cpp
- editor_export_platform.cpp: https://raw.githubusercontent.com/godotengine/godot/4.6/editor/export/editor_export_platform.cpp
- GDScript variadic functions (4.5): https://docs.godotengine.org/fr/4.5/_sources/tutorials/scripting/gdscript/gdscript_basics.rst.txt
- Import configuration: https://docs.godotengine.org/en/stable/tutorials/assets_pipeline/importing_3d_scenes/import_configuration.html
