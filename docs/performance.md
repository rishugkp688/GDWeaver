# Performance and scale

## Measuring

```bash
python -m gdweaver.bench                      # the tiers below, about 10 s
python -m gdweaver.bench --scale 0.1          # a quick check
python -m gdweaver.bench --editor --render --json bench.json
```

Each tier builds something of a fixed size in a fresh temporary project and measures:

- wall time;
- traffic over the bridge (round trips and bytes each way);
- peak memory of the Godot process and of Python;
- Python memory per object proxy;
- orphaned nodes after cleanup;
- session startup.

The numbers belong to the machine that ran them. Use them to compare versions and spot
regressions, not as promises.

## Results

Linux x86_64, Godot 4.6-stable, Python 3.14, GTX 1650. Each column is one run of
`python -m gdweaver.bench` against the 0.5 code (git HEAD of 0.5.0a1) and against 0.7.

| Step | Size | 0.5 | 0.7 |
| --- | ---: | ---: | ---: |
| Nodes created one by one | 100 | 0.049 s (0.49 ms each) | 0.039 s (0.39 ms each) |
| Nodes created in one batch | 1,000 | 0.302 s | 0.114 s |
| Nodes created in one batch | 10,000 | 14.6 s | 1.10 s |
| Save, then load + instantiate the scene | 1,100 nodes | 0.125 s + 0.012 s | 0.127 s + 0.011 s |
| Property writes, batched | 10,000 | 0.649 s (65 µs each) | 0.325 s (32 µs each) |
| Property reads, batched | 10,000 | 0.557 s (56 µs each) | 0.220 s (22 µs each) |
| Property writes, one by one | 100 | 255 µs each | 176 µs each |
| ArrayMesh from numpy | 199,809 vertices | 1.99 s | 0.45 s |
| Mesh surface read back, packed lists | 199,809 vertices | 1.00 s | 0.77 s |
| Mesh surface read back, numpy (`mesh_arrays`) | 199,809 vertices | (not available) | 0.24 s |
| MultiMesh from numpy | 10,000 instances | 0.103 s | 0.020 s |
| Fetch object proxies | 10,000 | 0.28 s, 642 B each | 0.31 s, 642 B each |
| Whole benchmark | | 16.7 s | 8.5 s |

- Orphan nodes after each tier: 0 in both versions.
- Godot's peak RSS was about 346 MiB for the run, and Python's about 284 MiB. Most of that is
  the 200,000-vertex mesh held in both processes.
- Session startup: headless runtime 0.2 s, render runtime 0.7 to 1.1 s, headless editor 2.0 s.

The read-back time varies between runs (0.77 s alone, up to 1.6 s late in a full run) because
it creates 600,000 Python objects and the garbage collector runs. The numpy path creates none.

## What changed in 0.7

- **Placeholders bind in linear time.** Objects created inside a batch are bound to their real
  ids when the batch commits. That step was quadratic: 10,000 nodes in one batch took 14.6 s,
  and 12.8 s of it was spent there. It now takes one pass.
- **Property checks use ClassDB.** Each `get`/`set` checked that the property exists by
  building the object's whole property list. Engine-class properties are now looked up in a
  per-class table from `ClassDB`. Script and dynamic properties (`shader_parameter/...`,
  `metadata/...`) still use the instance's list.
- **numpy goes to Godot as raw bytes.** The geometry helpers (`array_mesh`, `heightmap_mesh`,
  `terrain`, `multimesh`, `heightmap_shape`) send their arrays as little-endian float32/int32
  bytes straight from numpy. Before, every vertex became a Python `Vector3` first. Godot
  rounds the values to float32 exactly as before.
- **numpy comes back as numpy.** `geometry.mesh_arrays(mesh)` returns a surface as named numpy
  arrays. `geometry.fetch_numpy(obj, member, *args)` reads any property, or calls any method,
  with packed arrays in the result decoded straight to numpy.
- **Faster packed lists.** `gd.PackedVector3Array(numpy_array)` and decoded vector arrays build
  their elements in bulk.

## Writing fast builds

- Put loops that create many nodes or set many properties in `with project.batch():`. That is
  one round trip instead of one per call: about 0.1 ms per node instead of 0.4 ms.
- Build geometry in numpy and pass the arrays to `gdweaver.geometry`. Do not build
  `gd.Vector3` lists in Python loops.
- Read large arrays with `geometry.mesh_arrays` or `geometry.fetch_numpy`.
- One `MultiMeshInstance3D` draws thousands of copies of a mesh with one node. 10,000 instances
  cost 0.02 s to build and 626 KiB on disk.
- A proxy costs about 640 bytes of Python memory, and Godot keeps each object a proxy refers to
  alive. Drop references you no longer need, or free nodes you are done with
  (`node.free()`), in long builds.
