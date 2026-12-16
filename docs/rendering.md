# Rendering, captures and visual regression tests

A normal session runs Godot headless, with a renderer that draws nothing. For pictures, open
a **render session**. It is the same engine with its real renderer (Vulkan or OpenGL), in a
small window:

```python
import gdweaver as gd

with gd.open_project("game", render=True, window_size=(640, 360)) as project:
    r = project.renderer(size=(640, 360))
    r.load("res://world.tscn")                 # a copy of the scene, without its scripts
    r.look_at(eye=(8, 6, 8), target=(0, 0, 0), fov=60)
    rgb = r.capture()                          # (360, 640, 3) uint8: what the game shows
    depth = r.capture_depth()                  # (360, 640) float32: metres along the view axis
    ids, legend = r.capture_instances()        # (360, 640) int32 and {id: "World/House/Door"}
```

A render session needs a display and a GPU, plus numpy. It starts in about 1 s (a headless
session takes 0.2 s). Everything else in the session works as usual: authoring, saving,
`project.play()`. A headless session raises `RequiresCapability` with the fix (`render=True`)
when it is asked for a picture.

## The renderer

`project.renderer(size, transparent=False)` adds an offscreen `SubViewport` with its own
`World3D` to the session. Nothing it shows touches the project's files or a running game.
Each capture waits until Godot has drawn the frame (`RenderingServer.frame_post_draw`), so a
capture shows the current state, never an earlier frame. Close it with `r.close()` or a `with`
block; the session's end frees it too.

| Call | What it does |
| --- | --- |
| `r.load("res://x.tscn", scripts=False)` | Shows a scene. Without scripts by default, so game code does not run (`scripts=True` runs `_ready`/`_process`) |
| `r.show(node)` | Shows a copy of a node you built |
| `r.look_at(eye, target, fov=, near=, far=, orthographic_size=)` | The renderer's own camera |
| `r.use_camera("Player/Camera3D")` | A camera from the shown scene instead |
| `r.frame(yaw=, pitch=, fov=)` | Fits everything shown in view |
| `r.studio()` | Neutral sun, fill light and background, for scenes without their own lighting |
| `r.preview("res://models/tree.glb")` | Frames and renders a scene, a Mesh or a Material (on a sphere) |
| `r.capture()` | Colour: `(h, w, 3)` uint8 sRGB, `(h, w, 4)` with `transparent=True` |
| `r.capture_depth()` | Linear depth in metres, `inf` where nothing was drawn |
| `r.capture_instances()` | Per-pixel object ids, 0 for nothing, with `legend[id]` = node path |
| `r.capture_all()` | `rgb`, `depth`, `ids` and `legend` of the same moment, from one camera (content frozen while the passes draw) |
| `with r.frozen():` | Holds the content still (process mode Disabled) between captures of your own |
| `r.intrinsics()` | Pinhole `fx, fy, cx, cy` in pixels, matching Godot's `keep_aspect` |

The depth and id passes use the camera's own transform and projection. They replace the
environment with a neutral one (no fog, glow, tonemapping or exposure), so the numbers are
exact rather than looking right:

- Depth is reconstructed from the depth buffer with the inverse projection. It is accurate to
  about 1e-6 relative. Transparent surfaces write no depth, so the depth pass sees through them.
- Ids are exact integers. Every `GeometryInstance3D` gets one (meshes, CSG, sprites, particles,
  MultiMesh: all instances of one MultiMesh share an id). The pass draws a flat replacement
  material, so vertex animation in an object's own shader and alpha cut-outs are not reproduced.

## The game's own window

In a render session, `game.capture()` returns what the running game shows:

```python
with gd.open_project("game", render=True, window_size=(800, 450)) as project:
    with project.play() as game:
        game.seconds(1.0)
        frame = game.capture()                 # (450, 800, 3) uint8
```

## Visual regression tests

`gdweaver.visual` compares pictures with saved goldens. It needs numpy only (no Pillow), and
it reads and writes PNG.

```python
from gdweaver import visual

def test_title_screen(project):                 # a render session
    with project.renderer((640, 360)) as r:
        r.load("res://title.tscn")
        r.use_camera("Camera3D")
        visual.assert_matches(r.capture(), "goldens/title.png", threshold=2, max_changed=0.001)
```

- The first run writes the golden and passes. Review the image and commit it.
- When a later run differs by more than `threshold` (0..255 per channel) on more than
  `max_changed` of the pixels, `ImageMismatch` (an `AssertionError`) is raised. It writes
  `title.actual.png` and `title.diff.png` next to the golden and reports the PSNR and the
  changed share.
- `GDWEAVER_UPDATE_GOLDENS=1 pytest` rewrites goldens after an intended change.
- Float images (depth) are stored as `.npy` and compared with the same rules.
- `visual.compare(a, b)` returns a `Diff` (`max_diff`, `mean_diff`, `changed`, `psnr`,
  `diff_image`) without asserting anything.
- `visual.colorize_ids(ids)` and `visual.depth_to_png(depth)` turn data passes into pictures
  you can inspect.

GPU drivers differ slightly in filtering and anti-aliasing, so goldens are only valid for the
machine (or CI runner image) that made them. Keep a small `threshold` instead of demanding
identical bytes, and store goldens per platform when you test on more than one.

## Datasets

`capture_all()` gives aligned colour, depth and instance ids, with `intrinsics()` for the
camera. The three passes are drawn one after the other, so the content is frozen while they
draw (`freeze=True`, the default): scripts, physics bodies, AnimationPlayers, Tweens and
particles stand still, and a moving object is in the same place in all three. Nodes set to
process Always, and shaders animated with `TIME`, still move: Godot has no clock per
viewport. Together they make labelled images for computer-vision work:

```python
for i, yaw in enumerate(range(0, 360, 30)):
    r.frame(yaw=yaw, pitch=-20)
    shot = r.capture_all()
    visual.write_png(f"out/{i}_rgb.png", shot["rgb"])
    visual.save(f"out/{i}_depth.npy", shot["depth"])
    visual.write_png(f"out/{i}_ids.png", visual.colorize_ids(shot["ids"]))
```

## Baked global illumination

`VoxelGI.bake()` works while authoring, so a game ships with its bounced light already baked,
the way `bake_navigation_mesh()` ships a navmesh. It needs a render session: Godot reads the
distance field back from the GPU, and a headless bake gives data that cannot be saved.

```python
with gd.open_project("game", render=True) as project:
    gi = level.add(gd.VoxelGI(name="GI", size=(30, 4.5, 32), subdiv=gd.VoxelGI.SUBDIV_64,
                              data=gd.VoxelGIData(energy=0.9, interior=True)))
    info = gi.bake()                              # {"ms", "cells", "octree_bytes", "bounds", "empty", "data"}
    project.save(gi.data, "res://gi/level.res")   # binary, a few MB: keep it out of the .tscn
    project.new_scene("res://level.tscn", level).save()
```

- The node is baked through a script-less copy of its whole scene, so game code never runs.
- `bake()` makes new data; the settings of the data it replaces (energy, bias, propagation,
  interior, two bounces, dynamic range) are kept.
- Only geometry is baked (meshes with `gi_mode` Static inside `size`). Lights are added at run
  time, so flickering lamps and a moving flashlight still bounce.
- A bake that finds no geometry returns `empty: True` and warns.
- Several qualities can be shipped: bake once per `subdiv`, save each, and assign the one the
  player picks to `gi.data` at run time. With the dummy renderer (`--headless`)
  `get_octree_cells()` is empty even for good data.
- Cost on a GTX 1650 (Ashgrove, 1600x900, half-resolution GI): `SUBDIV_64` was close to free,
  `SUBDIV_128` cost about a third of the frame rate. SDFGI added little indoors.
- For LightmapGI, see below.

## Lightmaps and occlusion culling (editor bakes)

Godot binds no bake method for `LightmapGI` or `OccluderInstance3D`: only their editor plugins
can bake them. `gd.open_editor()` runs those plugins, exactly as the Bake Lightmaps and Bake
Occluders buttons do:

```python
with gd.open_editor("game", headless=False) as editor:   # lightmaps need the GPU: a window
    root = editor.edit_scene("res://level.tscn")           # the node must be in the current tab
    info = editor.bake_lightmaps(root.find("LightmapGI"))  # {"path", "ms", "light_data", "users", "textures"}
    occ = editor.bake_occluders(root.find("Occluder"))     # {"path", "ms", "occluder", "vertices", "triangles"}
    editor.save_scene()                                    # the scene now refers to the baked files
```

- Lightmapped meshes need UV2 (`BoxMesh(add_uv2=True)`, or Meshes > Light Baking: Static
  Lightmaps when importing) and `gi_mode` Static. `users` is how many meshes were baked.
- The data goes to `path` (`.lmbake` with an `.exr` next to it, or `.occ`). By default that is
  the node's current data file, else the scene's path with the new extension, as in the editor.
  A file that is not the node's own data is replaced only with `overwrite=True`.
- The editor's own errors (no UV2, a folder that does not exist, data from another scene) are
  raised with the editor's text, and the node keeps its previous data.
- Occluder bakes also run in the headless editor; lightmap bakes are refused there with the
  reason the editor gives (its Bake button is disabled without a GPU).
- The bake blocks for its whole duration (`timeout=`, 30 minutes for lightmaps by default).
- Godot 4.5 to 4.8 log `current_window is null` from the editor's progress window when the
  editor runs with a `--script` main loop, as gdweaver's does: `main.cpp` keeps
  `SceneTree::singleton` on a discarded tree. Only the progress window is affected; the bake is
  checked, and those errors become one `GodotWarning` that says so.

## The editor's viewports

A windowed editor (`gd.open_editor(path, headless=False)`) can capture its 3D and 2D views,
gizmos and selection included: `editor.capture_viewport("3d")`. See [editor.md](editor.md).
