# Check the official documentation first (humans and coding agents)

This rule applies to every change in this repository and to every game, tool or asset
pipeline built with it. It is not optional.

## The rule

1. **Look it up before you write it.** Before using, wrapping or describing an engine class,
   method, property, signal, setting, command-line flag, file format or library function,
   read its official documentation. Do not work from memory, from a blog post, a forum
   answer or another AI's output. APIs change between versions, and memory is often a
   version or two behind.
2. **Use the docs for the version you actually run.** gdweaver supports Godot 4.5 to 4.8
   (4.8 is the default). Open the docs page for that version, not `latest`, which tracks
   unreleased `master`. Check the version with `$GODOT_BIN --version`.
3. **The binary beats the web page.** If the docs and the engine disagree, the engine wins.
   Write a test against `GODOT_BIN` that shows the real behaviour, and record the
   disagreement in KNOWN_LIMITATIONS.md (rule 2 and the "engine assumptions" rule in AGENTS.md).
4. **Cite what you used.** When a change depends on documented behaviour, put the docs URL
   in the commit message, the CHANGELOG entry or a comment next to the code. HANDOFF.md
   has a list of the pages used so far; add new ones there.
5. **If you cannot find it in the docs, say so.** Write "undocumented" and verify it with a
   test, or read the engine source at the matching tag. Do not present a guess as fact.

## Official sources, in order of preference

### Godot

| What | Where |
| --- | --- |
| Class reference for the exact binary | `$GODOT_BIN --doctool <empty_dir> --headless` writes the class reference XML for that build to `<empty_dir>/doc/classes/` (for example `Node3D.xml`). It is the most exact source, because it comes from the binary you test against. |
| Online manual and class reference | `https://docs.godotengine.org/en/<version>/`, for example `/en/4.6/classes/class_node3d.html`. `/en/stable/` is the latest release. |
| Command line | `https://docs.godotengine.org/en/<version>/tutorials/editor/command_line_tutorial.html` |
| Release notes and migration | `https://godotengine.org/releases/` and the "Upgrading from Godot 4.x" pages in the manual |
| Engine source (when the docs are silent) | `https://github.com/godotengine/godot`, at the tag for your version (e.g. `4.6-stable`) |
| Bug reports and known engine issues | `https://github.com/godotengine/godot/issues` |

### Python and tooling

| What | Where |
| --- | --- |
| Python (3.10+) | `https://docs.python.org/3/` (pick the version in the page header) |
| numpy | `https://numpy.org/doc/stable/` |
| pytest | `https://docs.pytest.org/` |
| mypy | `https://mypy.readthedocs.io/` |
| Packaging (pyproject, setuptools) | `https://packaging.python.org/` and `https://setuptools.pypa.io/` |

### Assets and formats (asset_studio, model placement)

| What | Where |
| --- | --- |
| Blender Python API (`bpy`) | `https://docs.blender.org/api/current/` (or the version you run) |
| Blender manual | `https://docs.blender.org/manual/en/latest/` |
| glTF 2.0 | `https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html` |
| Godot 3D import | the manual's "Importing 3D scenes" pages for your version |

## For agents, in practice

- Fetch the page and read the relevant section before writing code that depends on it. If
  you have no web access, use `--doctool` output or the engine source at the matching tag.
- Prefer the docs over your own recollection even when you feel sure. "I remember this
  method" is not a source.
- When you write user documentation in `docs/` or `gdweaver/skill/SKILL.md`, link Godot
  names to their class reference page.
- When you report a finding, say where it came from: the docs (with URL), the source (with
  file and tag), or a test you ran.
