# GDWeaver documentation

1. [Getting started](getting-started.md): install, `gdweaver doctor`, a first project, the command reference.
2. [Concepts](concepts.md): how it works, proxies, values, batches, saving and safety rules.
3. [Cookbook](cookbook.md): recipes for scenes, prefabs, materials, scripts, signals, input, UI, navigation, existing projects, moving files and exporting builds.
4. [Python data](python-data.md): numpy arrays to meshes, terrain, MultiMesh, images and curves; importing assets from other libraries.
5. [Testing](testing.md): play-tests, stock runs, screenshots and CI.
6. [Rendering](rendering.md): render sessions, colour/depth/instance-id captures, visual regression tests.
7. [Editor](editor.md): driving the Godot editor: scene tabs, selection, undo and redo, viewports, moves with tabs open.
8. [Performance](performance.md): the scale benchmark, its results, and how to write fast builds.
9. [Troubleshooting](troubleshooting.md): errors, causes and fixes.
10. [Benchmarks](benchmarks.md): whether a newcomer (agent or developer) can use GDWeaver from the docs alone, and the results so far.

The Godot class reference applies as is: every class, property, method, enum and constant
has the same name in Python (`gd.CharacterBody3D`, `body.move_and_slide()`, `gd.KEY_SPACE`).

For coding agents: `gdweaver skill` prints a SKILL.md that sums up the API, the rules and the
errors (`gdweaver skill --install .claude/skills` installs it).
