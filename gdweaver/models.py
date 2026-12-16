"""Placing imported models (glTF, .blend, .fbx scenes) at a known size, standing on the floor.

Imported models come in whatever units, pivot and orientation their author used. `place()`
measures the model's geometry, scales it to the size you ask for, moves it so its pivot is
where you want it (by default the centre of its base, so position y=0 stands it on the floor)
and can add a simple collider. The result is a plain Node3D wrapper holding the instance, so
the scene keeps referring to the model file and a better version of the file is picked up
without rebuilding:

    from gdweaver import models
    bed = project.load("res://assets/bed.glb", gd.PackedScene)
    models.place(room, bed, name="Bed", position=(3, 0, -2), yaw=math.pi / 2,
                 size=(1.6, None, 2.1), collision="box")

    Bed (Node3D at position/yaw)            # what you move around
      Model (the instance, scaled + offset) # the model file, untouched
      Body (StaticBody3D + CollisionShape3D, when collision= is given)

`bounds(node)` is the measurement on its own: the box around every mesh under a Node3D, in the
node's space, for nodes that are only being authored (no tree, no global transforms needed).
"""
from __future__ import annotations

from typing import Any, Sequence

__all__ = ["bounds", "place", "ANCHORS"]

# Where the wrapper's origin sits on the model's box: (x, y, z) as 0 = min, 0.5 = centre, 1 = max.
ANCHORS = {
    "bottom": (0.5, 0.0, 0.5),   # base centre: stands on the floor at y = position.y
    "center": (0.5, 0.5, 0.5),
    "top": (0.5, 1.0, 0.5),      # hangs from the ceiling (chandeliers, lamps)
    "back": (0.5, 0.0, 1.0),     # base, back edge (+z): pushed against a wall behind it
    "front": (0.5, 0.0, 0.0),
}


def _gd() -> Any:
    import gdweaver
    return gdweaver


def bounds(node: Any, *, hidden: bool = False) -> Any:
    """AABB of the geometry under `node` (itself included), in `node`'s own space, or None when
    there is none. Hidden nodes are skipped unless hidden=True; particles never count (their
    box is a visibility margin, not geometry)."""
    r = node._s._one("bounds", node, hidden=hidden)
    return r["aabb"] if r["found"] else None


def _size(box: Any) -> tuple[float, float, float]:
    s = box.size
    return float(s.x), float(s.y), float(s.z)


def _scale(have: Sequence[float], want: Any, height: float | None, scale: float | None,
           stretch: bool) -> tuple[float, float, float]:
    if scale is not None:
        return (float(scale),) * 3
    if want is None and height is None:
        return (1.0, 1.0, 1.0)
    target = list(want) if want is not None else [None, None, None]
    if height is not None:
        target[1] = float(height)
    if len(target) != 3:
        raise ValueError("size is (x, y, z); use None for an axis that follows the others")
    factors = [None if t is None else float(t) / h if h > 1e-9 else None for t, h in zip(target, have)]
    given = [f for f in factors if f is not None]
    if not given:
        raise ValueError("size/height gives no axis the model has extent along")
    if stretch:
        u = min(given)
        return tuple(f if f is not None else u for f in factors)  # type: ignore[return-value]
    u = min(given)   # uniform: fit inside every axis given
    return (u, u, u)


def place(parent: Any, scene: Any, *, name: str | None = None,
          position: Sequence[float] = (0.0, 0.0, 0.0), yaw: float = 0.0, rotation: Sequence[float] | None = None,
          size: Sequence[float | None] | None = None, height: float | None = None, scale: float | None = None,
          stretch: bool = False, anchor: str | Sequence[float] = "bottom", model_yaw: float = 0.0,
          collision: str | None = None, collision_layer: int = 1, collision_mask: int = 0,
          shadows: bool | None = None, visibility_range: float | None = None, overlay: Any = None) -> Any:
    """Instance `scene` (a PackedScene or its res:// path) under `parent`, sized and anchored.
    Returns the wrapper.

    size=(x, y, z) in metres, None for an axis that follows: the model is scaled uniformly to
    fit inside every axis given (stretch=True scales each given axis to match exactly, the
    others by the smallest factor). height=h is size=(None, h, None). scale=k skips fitting.
    The size is measured after model_yaw, a turn applied to the model inside the wrapper to make
    its front face -Z (Godot's forward) when its author faced it elsewhere.
    anchor: a name in ANCHORS or (fx, fy, fz) fractions of the box; the wrapper's origin is that
    point of the scaled model. collision: None, "box" (one BoxShape3D of the scaled box, cheap
    and good for furniture) or "convex" (one convex hull per mesh). shadows=False turns shadow
    casting off for every mesh (small clutter); visibility_range sets visibility_range_end on
    every mesh (metres), so far clutter stops drawing. overlay=material sets material_overlay on
    every mesh: one shader drawn over the model's own materials (grime, wetness, a highlight),
    so downloaded assets can be weathered to match a game without editing their files. These
    change nodes inside the instance, so
    the saved scene gets Editable Children for it (with a GodotWarning) and keeps the overrides.
    On any error nothing is left under `parent`.
    """
    gd = _gd()
    if isinstance(scene, str):
        scene = parent._s._one("load", scene, "", False, "")
    if collision not in (None, "box", "convex"):
        raise ValueError("collision is None, 'box' or 'convex'")
    wrapper = parent.add(gd.Node3D(name=name or "Model", position=tuple(position)))
    try:
        _fill(gd, wrapper, scene, rotation, yaw, size, height, scale, stretch, anchor, model_yaw, collision,
              collision_layer, collision_mask, shadows, visibility_range, overlay)
    except BaseException:
        parent.remove_child(wrapper)   # nothing half-built stays in the scene
        wrapper.free()
        raise
    return wrapper


def _fill(gd, wrapper, scene, rotation, yaw, size, height, scale, stretch, anchor, model_yaw, collision,
          collision_layer, collision_mask, shadows, visibility_range, overlay=None) -> None:
    import math
    if rotation is not None:
        wrapper.rotation = tuple(rotation)
    elif yaw:
        wrapper.rotation = (0.0, float(yaw), 0.0)
    model = wrapper.add(scene.instantiate(), name="Model")
    if model_yaw:
        model.rotation = (0.0, float(model_yaw), 0.0)
    box = bounds(wrapper)
    if box is None:
        raise ValueError(f"{scene!r} has no geometry to measure")
    have = _size(box)
    k = _scale(have, size, height, scale, stretch)
    fx, fy, fz = ANCHORS[anchor] if isinstance(anchor, str) else tuple(anchor)
    p, s = box.position, box.size
    pivot = (float(p.x) + fx * float(s.x), float(p.y) + fy * float(s.y), float(p.z) + fz * float(s.z))
    # diag(k) * R(model_yaw): the box was measured in the wrapper's axes, so the scale is too;
    # then the pivot (scaled with everything) is moved to the wrapper's origin.
    c, sn = math.cos(model_yaw), math.sin(model_yaw)
    model.transform = gd.Transform3D(
        gd.Basis(gd.Vector3(c * k[0], 0, -sn * k[2]), gd.Vector3(0, k[1], 0), gd.Vector3(sn * k[0], 0, c * k[2])),
        gd.Vector3(-pivot[0] * k[0], -pivot[1] * k[1], -pivot[2] * k[2]))
    if shadows is not None or visibility_range is not None or overlay is not None:
        for mi in model.find_children("*", "GeometryInstance3D", True, False):
            if overlay is not None:
                mi.material_overlay = overlay
            if shadows is not None:
                mi.cast_shadow = 1 if shadows else 0
            if visibility_range is not None:
                mi.visibility_range_end = float(visibility_range)
    if collision is not None:
        body = wrapper.add(gd.StaticBody3D(name="Body", collision_layer=collision_layer,
                                           collision_mask=collision_mask))
        if collision == "box":
            sz = tuple(float(s_) * kk for s_, kk in zip(have, k))
            center = tuple((float(pp) + 0.5 * float(ss) - pv) * kk
                           for pp, ss, pv, kk in zip((p.x, p.y, p.z), (s.x, s.y, s.z), pivot, k))
            body.add(gd.CollisionShape3D(name="Shape", shape=gd.BoxShape3D(size=sz), position=center))
        elif collision == "convex":
            import numpy as np
            meshes = [m for m in model.find_children("*", "MeshInstance3D", True, False)
                      if m.mesh is not None and _shown(m, model)]
            for i, mi in enumerate(meshes):
                hull = mi.mesh.create_convex_shape(True, False)   # simplify=True shrinks the hull
                # Bake the (scaled) transform into the points: scaled collision shapes misbehave.
                xf = _relative(wrapper, mi)
                b_ = xf.basis
                m3 = np.array([[b_.x.x, b_.y.x, b_.z.x], [b_.x.y, b_.y.y, b_.z.y], [b_.x.z, b_.y.z, b_.z.z]], float)
                pts = np.array([[q.x, q.y, q.z] for q in hull.points], float) @ m3.T + \
                    np.array([xf.origin.x, xf.origin.y, xf.origin.z])
                body.add(gd.CollisionShape3D(name=f"Hull{i}", shape=gd.ConvexPolygonShape3D(
                    points=gd.PackedVector3Array(pts.astype(np.float32)))))



def _shown(node: Any, top: Any) -> bool:
    cur = node
    while cur is not None:
        if not cur.visible:
            return False
        if cur == top:
            return True
        cur = cur.get_parent()
    return True


def _relative(top: Any, node: Any) -> Any:
    """node's transform in top's space (both authored, top an ancestor)."""
    xf = node.transform
    cur = node.get_parent()
    while cur is not None and cur != top:
        xf = cur.transform * xf
        cur = cur.get_parent()
    return xf
