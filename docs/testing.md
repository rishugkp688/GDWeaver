# Testing games from Python

GDWeaver gives you three ways to check a game, from fastest to most faithful:

1. **Play-tests inside the session** (`project.play`). These drive the running game frame by
   frame and assert on any node.
2. **Stock runs** (`project.run`, `gdweaver run`). The unmodified binary runs the saved
   project headless, with no SDK code in it, and every engine error is reported.
3. **Screenshots** (`project.screenshot`, `gdweaver screenshot`). Real rendered frames at fixed
   game times, for visual checks. These need a display and a GPU.

## Play-tests

```python
def test_player_jumps(tmp_path):
    build(tmp_path / "game")                         # your build script's function
    with gd.open_project(tmp_path / "game") as project:
        with project.play("res://main.tscn", user_args=["--seed=4"]) as game:
            player = game.find("Player")
            game.advance(5, physics=True)            # let it land
            y0 = player.position.y
            game.press("jump")
            game.seconds(0.2)
            game.release("jump")
            assert player.position.y > y0 + 0.5
```

| `game.` | What it does |
| --- | --- |
| `advance(frames, physics=False)` | Run process (or physics) frames |
| `seconds(t)` | Run about `t` seconds of physics ticks |
| `press(action, strength=1)` / `release(action)` | Hold or let go of an input action (released automatically at the end) |
| `wait_for(node, "signal", timeout_frames=600)` | Run until the signal fires; returns its arguments |
| `wait_for_navigation(max_frames=120)` | Run until every navigation map has synced its regions |
| `find(path)` / `scene` / `root` / `tree` | The running game's nodes |

Script variables and methods work on running nodes too: `race.vars.state`,
`player.take_damage(10)`. Engine errors logged while frames advance raise `EngineError`, so
a broken script fails the test instead of passing silently.

`user_args` are what game code reads from `OS.get_cmdline_user_args()`, which is handy for
seeds, test modes or autopilots (`-- --autopilot` in the examples). New arguments restart the
engine, because Godot reads them at startup.

## Stock runs

```python
r = project.run("res://main.tscn", frames=600, user_args=["--autopilot"])
assert r.ok, r.output             # ok = exit code 0 and no ERROR / SCRIPT ERROR lines
assert "VICTORY" in r.output      # anything the game prints
```

`gd.run_project(path, ...)` does the same without an open session. `gdweaver run` is the
command-line form, and its exit code is 1 on any engine error.

A pattern used by every example game is an autopilot. The game accepts `--autopilot`, plays
itself, and prints a result line, so a stock run proves the whole game loop works without the
SDK.

## Screenshots

```python
shots = project.screenshot("res://main.tscn", at_seconds=[0.5, 3.0], out_dir="shots")
```

The stock binary renders through Godot's Movie Maker at a fixed frame rate, so a game time
always maps to the same frame and the shots are repeatable. Only the requested frames are
kept. This needs a display and a GPU. Godot 4.6 crashes when Movie Maker runs with
`--headless`, so it cannot run on a display-less CI machine without a virtual display such as
Xvfb.

## Checking that the editor accepts your output

The strongest check is that the real editor opens a generated scene and re-saves it
unchanged. The test suite does this for every example (see `test_editor_resave_is_stable` in
`tests/test_example_island.py` for a self-contained version to copy).

## Running the SDK's own tests

```bash
GODOT_BIN=/path/to/godot .venv/bin/python -m pytest -q
GODOT_SDK_VISUAL_TESTS=1 ...      # also run the two tests that open a window
```

Every engine test runs the real binary. A full run takes about six minutes.

### Measuring which engine API the tests exercise

The usage ledger records every generated method call, property read and write and object
creation that passes through the bridge, against the class that declares the member:

```bash
GODOT_SDK_LEDGER=/tmp/ledger GODOT_BIN=... .venv/bin/python -m pytest -q
.venv/bin/python -m godot_sdk.verify --report-only --ledger /tmp/ledger
# -> bindings/v4_6.ledger.json, BINDING_COVERAGE.md, bindings/v4_6.coverage.json.gz
```

Start from an empty folder: every file in it is merged. "Invoked" means Godot accepted the
call; it does not mean the result was checked. GDScript running inside a game is not seen.
The same variable works for your own project's tests if you want to know what they touch.

## CI

- Cache the Godot binary by version and set `GODOT_BIN`.
- Authoring and play-tests are headless, so no display is needed.
- Screenshots need a display. On Linux, `xvfb-run` with Mesa's software renderer is the
  usual approach (not tested here), or skip them.
- Make `gdweaver doctor` the first step: it fails fast with the fix when the setup is wrong.
