# Benchmarks: can someone new use GDWeaver?

These benchmarks measure whether a newcomer can do real work with GDWeaver from its
documentation alone. The newcomer is a coding agent or a developer who has not seen the source.
They are not performance benchmarks.

## The tasks

Run with the installed wheel, Godot 4.6 and the export templates. The participant gets the skill
(`gdweaver skill`), the docs (`gdweaver docs`), `--help` and docstrings. Reading the package
source is not allowed. Needing it counts as a documentation gap.

| Task | What has to happen | Pass when |
| --- | --- | --- |
| T1 New game | A `build.py` that makes a 2D game: a player on WASD/arrow keys, three coins to collect, a "Score: N" label. A play-test inside the build holds right until the label reads "Score: 3" | The build's assertion passes and `gd.run_project` reports no engine errors |
| T2 Existing project | On a game the participant did not write (a HOLLOW CREEK copy): report broken references, list unreferenced files, move `res://scenes/zombies` to `res://enemies`, list what refers to `res://enemies/walker.tscn` | No references are missing after the move, and the menu and the game scene both run in stock Godot without errors |
| T3 Export | Linux release and Web builds of the T1 game | The Linux build ran headless without errors; the Web build has its files |

Record for each task: pass or fail with the output that proves it, time, attempts, every error
message, and every place where the docs were missing, wrong or unclear.

## Results

### Agent run 1 (2026-12-14, 0.5.0a1 wheel)

One fresh coding agent ran with the rules above. It was a general-purpose Claude agent with no
context from the GDWeaver work.

| Task | Result | Time | Attempts | gdweaver errors |
| --- | --- | --- | --- | --- |
| T1 | pass ("Score: 3"; stock run `errors=[]`) | 30 s | 1 | 0 |
| T2 | pass (6 references rewritten in 2 files; menu and game scenes ran cleanly before and after) | 56 s | 1 | 0 |
| T3 | pass (Linux: ran headless without errors; Web: 9 files) | 11 s | 1 | 0 |

The agent found nine documentation gaps. Each one was fixed in the skill and the docs before
release:

1. The skill pointed at `docs/` "in the repository", which cannot be reached offline. The docs
   now ship in the wheel, and `gdweaver docs [topic]` prints them.
2. There was no row on connecting signals so the connection is saved. Rows for signals and
   persistent groups were added.
3. It did not say what `game.find()` returns: a live proxy, `NodeNotFound` once the node is
   gone, `is_valid()` on a held proxy.
4. The fields of `Reference` and `MoveReport` were not documented, including that a
   `preload()` is reported as `kind="string"`.
5. The Web export result (`ran=None`, "not run on this machine") read like a partial failure.
   The skill now says what is checked for Web builds and that a missing file raises.
6. `export_presets.cfg` is written into the project, which a regenerating `build.py` deletes.
   The skill now says so and shows how to create the preset in the build.
7. `overwrite=True` for re-exports was not mentioned.
8. `run_project(scene=...)` was not mentioned. Without it, a stock run of a game whose main
   scene is a menu does not exercise gameplay.
9. The skill's example build script depended on the working directory. It now uses
   `Path(__file__)`.

What this run shows and what it does not: one agent, one run, on tasks the authors chose. It
shows that the documented API is enough for these tasks without the source. It does not
measure how often agents succeed (that needs repeated runs and other models), harder tasks, or
how human developers fare.

### Developer runs

Not run yet. They need people who have not used GDWeaver. Use the same three tasks and the same
record, and add a short interview: "What did you expect that was not there?"
