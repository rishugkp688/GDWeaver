"""gdweaver: Python authoring and automation for native Godot projects.

    import gdweaver as gd
    with gd.open_project("my_game", create=True) as project:
        scene = project.new_scene("res://main.tscn", root=gd.Node3D(name="Main"))
        scene.root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), position=(0, 1, 0)))
        scene.save()

Engine classes (gd.Node3D, gd.BoxMesh, ...) come from bindings generated from Godot's own
extension_api.json and are built on first use. Trusted local development tool: see README.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import errors, variant
from .engine import RunResult, run_project, screenshot
from .export import (ExportPresets, ExportResult, InterruptedExport, discard_interrupted_export, export_presets,
                     export_project, install_templates, interrupted_exports, restore_interrupted_export)
from .files import MoveReport, ProjectFiles, Reference, project_files
from .errors import *  # noqa: F401,F403
from .objects import BoundSignal, GodotObject, Vars, get_class
from .project import Game, Project, Scene, create_project, open_project
from .editor import Editor, open_editor
from .runtime import Batch, BatchState, GodotWarning, Ref, Session, launch
from .variant import (AABB, RID, Basis, Callable, Color, Handle, NodePath, PackedByteArray,
                      PackedColorArray, PackedFloat32Array, PackedFloat64Array, PackedInt32Array,
                      PackedInt64Array, PackedStringArray, PackedVector2Array, PackedVector3Array,
                      PackedVector4Array, Plane, Projection, Quaternion, Rect2, Rect2i, StringName,
                      Transform2D, Transform3D, TypedArray, TypedDict, Vector2, Vector2i, Vector3,
                      Vector3i, Vector4, Vector4i)

__version__ = "0.7.0a1"

if TYPE_CHECKING:
    from .bindings.v4_6 import *  # noqa: F401,F403  (generated stubs)


def __getattr__(name: str) -> Any:
    """Engine classes, global enums (gd.Key) and global constants (gd.KEY_SPACE), lazily."""
    if name.startswith("_"):
        raise AttributeError(name)
    from . import bindings, objects
    meta = bindings.metadata()
    if name in meta["classes"]:
        cls = get_class(name)
        globals()[name] = cls
        return cls
    enums = objects._global_enums()
    if name in enums:
        return enums[name]
    try:
        return objects.global_constant(name)
    except AttributeError:
        pass
    import difflib
    m = difflib.get_close_matches(name, list(meta["classes"]), n=1)
    raise AttributeError(f"module 'gdweaver' has no attribute '{name}'" + (f"; did you mean '{m[0]}'?" if m else ""))
