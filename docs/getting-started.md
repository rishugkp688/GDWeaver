# Getting started

GDWeaver builds Godot 4 projects (4.5, 4.6, 4.7 or 4.8) from Python. You write a build script; running it produces
an ordinary Godot project that the stock editor opens and the stock binary runs. This page
takes you from install to a playable game in about five minutes.

## 1. Install

You need Python 3.10+ and the **standard** (not .NET) Godot editor binary, version 4.5, 4.6, 4.7 or 4.8, from
[godotengine.org](https://godotengine.org/download).

```bash
python -m venv .venv
.venv/bin/pip install -e '.[numpy]'          # from a checkout; numpy is optional, gdweaver.geometry needs it
export GODOT_BIN=/path/to/Godot_v4.8-stable_linux.x86_64
```

GDWeaver is not on PyPI yet. Install it from a checkout as above (`'.[dev]'` adds the test
tools), or from a wheel built with `pip wheel . --no-deps -w dist`.

The Godot binary is found from, in order: the `godot=` argument, the `GODOT_BIN` environment
variable, then `godot` or `godot4` on `PATH`.

## 2. Check the setup

```bash
gdweaver doctor
```

`doctor` checks Python, the Godot binary and its version, numpy, the display (needed only
for screenshots and windowed play), and then starts a real session, saves a scene and runs it
in stock Godot. Every failed check prints the fix. `gdweaver doctor --quick` skips the session.

## 3. Your first project

```bash
gdweaver new my_game
```

This writes `my_game/build.py` and runs it, which generates `my_game/game/`: a scene with
ground, a capsule player you can walk with the arrow keys, a light, a camera and a sky. The
script ends with a play-test that presses a key and checks that the player moved.

```bash
gdweaver play my_game/game        # play it in a window
gdweaver edit my_game/game        # or open it in the Godot editor
```

## 4. The workflow

The build script is the source of truth; the generated folder is build output.

1. Edit `build.py`.
2. Run `python build.py`. It rebuilds `game/` from scratch and play-tests it.
3. Play or open the result.

A minimal build script:

```python
import gdweaver as gd

with gd.open_project("game", create=True) as project:      # starts a headless Godot
    root = gd.Node3D(name="Main")
    root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), position=(0, 1, 0)))
    root.add(gd.Camera3D(transform=gd.Transform3D(origin=(0, 2, 5)).looking_at((0, 1, 0))))
    project.new_scene("res://main.tscn", root).save()        # Godot saves, reloads and compares
    project.settings["application/run/main_scene"] = "res://main.tscn"
```

Everything you create is a real Godot object living in that engine process. `gd.Node3D`,
`gd.BoxMesh` and the other runtime classes (944 on 4.6, 985 on 4.8) are generated from Godot's own API, with the same
property and method names as in GDScript and the docs. Your IDE autocompletes them from the
bundled `.pyi` stubs.

## 5. Where to go next

- [Concepts](concepts.md): sessions, proxies, value semantics, saving, and the safety checks.
- [Cookbook](cookbook.md): scenes, resources, scripts, signals, input, UI, navigation and
  editing existing projects, as short recipes.
- [Python data](python-data.md): numpy arrays to meshes, terrain, MultiMesh forests, images and
  curves, and importing assets made by other Python libraries.
- [Testing](testing.md): play-testing from pytest, stock-binary runs, screenshots and CI.
- [Troubleshooting](troubleshooting.md): every error type, what causes it and the fix.
- The examples: `examples/island` (numpy terrain), `examples/platformer`, `examples/dungeon`,
  `examples/hollow_creek` (FPS), `examples/ridgeline` (racing) and `examples/arcane_ascent`
  (a 3D platformer with spells).

## Command reference

| Command | What it does |
| --- | --- |
| `gdweaver doctor [--quick]` | Check the setup, with a real session unless `--quick` |
| `gdweaver new <folder>` | Write a starter `build.py` and build it (`--no-build` to only write) |
| `gdweaver play <project> [--scene res://x.tscn] [-- args]` | Play in a window with stock Godot |
| `gdweaver edit <project>` | Open the Godot editor |
| `gdweaver run <project> [--frames N]` | Run headless; exit code 1 on any engine error |
| `gdweaver import <project> [--force]` | Run Godot's import step for new or changed assets |
| `gdweaver screenshot <project> --at 1 3 [--out dir]` | PNGs at game times (needs a display) |
| `gdweaver export <project> [--platform linux\|windows\|web ...] [--mode release\|debug\|pack]` | Export a build and check that it runs (`--output`, `--preset`, `--overwrite`, `--no-run`, `--allow-missing`) |
| `gdweaver recover [folder] [--restore ID \| --discard ID] [--force]` | List exports killed mid-install and restore or drop the previous build |
| `gdweaver templates [--download \| --install file.tpz]` | Show or install Godot's export templates |
| `gdweaver deps <project> [res://path] [--references] [--recursive] [--missing] [--unused]` | What a file uses, what uses it, broken references, unused files |
| `gdweaver mv <project> <res://src> <res://dst> [--no-verify]` | Move a file or folder and rewrite every reference to it |
| `gdweaver docs [topic]` | Print a documentation page (no topic lists them) |
| `gdweaver skill [--install DIR] [--overwrite]` | Print the coding-agent skill, or install it as DIR/gdweaver/SKILL.md |

`python -m gdweaver ...` is the same command. Every command takes `--godot <binary>`.

## Ship it

```bash
gdweaver templates --download                       # once: Godot's export templates (about 1.2 GB)
gdweaver export my_game/game --platform linux --platform web
```

Each build goes to `dist/<platform>/`. GDWeaver checks the templates, the references and the
main scene before Godot exports, then runs the Linux build headless and reports whether it
ran cleanly. See [Cookbook: exporting a build](cookbook.md#exporting-a-build).
