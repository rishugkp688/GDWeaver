"""Generated engine bindings, loaded lazily.

Each supported Godot minor version has `vMAJOR_MINOR.json.gz` (class metadata generated
from the engine's extension_api.json by `python -m gdweaver.generate`) and a `.pyi` stub.
Proxy classes are built from the metadata on first use, so `import gdweaver` stays fast.
"""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT = "v4_6"

# Editor classes with Python bindings (0.7). They exist only inside the editor, so their
# objects reach Python only in a session from gd.open_editor(); the other editor classes
# (importers, export platforms, plugin bases, inspector widgets) are left out on purpose and
# their objects arrive as the nearest class that is bound (EditorNode as Node).
EDITOR_BINDINGS = frozenset({
    "EditorInterface", "EditorSelection", "EditorUndoRedoManager", "EditorFileSystem",
    "EditorFileSystemDirectory", "EditorResourcePreview", "EditorSettings", "EditorPaths",
    "EditorInspector", "EditorToaster", "EditorCommandPalette", "EditorDock", "FileSystemDock",
    "ScriptEditor", "ScriptEditorBase", "EditorFeatureProfile", "EditorExportPreset",
})
_active: str | None = None      # the tag this process uses; fixed once classes are built from it
_used = False


def active() -> str:
    """The tag in use. Before any session, the version of $GODOT_BIN when it is set and has
    bindings (so code that builds classes before opening a project gets the right ones),
    otherwise DEFAULT."""
    global _active
    if _active is None:
        _active = DEFAULT
        import os
        binary = os.environ.get("GODOT_BIN")
        if binary:
            try:
                from ..engine import engine_version
                tag = tag_for(engine_version(binary)[0])
                if (HERE / f"{tag}.json.gz").exists():
                    _active = tag
            except Exception:
                pass                     # a bad GODOT_BIN is reported when a session starts
    return _active


def select(tag: str) -> None:
    """Use the bindings for `tag` (a Godot minor version) in this process. Called when a
    session starts. Engine classes are built from the bindings on first use and shared by
    every session, so one process works with one Godot minor version: selecting another after
    classes were built raises RuntimeError."""
    global _active
    if not (HERE / f"{tag}.json.gz").exists():
        raise ImportError(f"no generated bindings {tag}; run: python -m gdweaver.generate --godot <binary>")
    if tag != active() and _used:
        raise RuntimeError(f"this process already uses the {active()} bindings; a session on Godot "
                           f"{tag[1:].replace('_', '.')} needs its own Python process")
    _active = tag


def metadata(tag: str | None = None) -> dict:
    """Class metadata for `tag` (default: the bindings this process uses)."""
    global _used
    if tag is None:
        _used = True
        tag = active()
    return _load(tag)


@lru_cache(maxsize=None)
def _load(tag: str) -> dict:
    p = HERE / f"{tag}.json.gz"
    if not p.exists():
        raise ImportError(f"no generated bindings {tag}; run: python -m gdweaver.generate --godot <binary>")
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def available() -> list[str]:
    return sorted(p.name[: -len(".json.gz")] for p in HERE.glob("v*_*.json.gz"))


def tag_for(version: tuple[int, int, int] | tuple[int, int]) -> str:
    return f"v{version[0]}_{version[1]}"
