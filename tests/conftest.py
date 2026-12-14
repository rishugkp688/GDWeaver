"""Shared helpers for engine tests. Engine tests need GODOT_BIN pointing at Godot 4.5 to 4.8."""
from __future__ import annotations

import os
import shutil
import struct
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
GODOT = os.environ.get("GODOT_BIN") or shutil.which("godot") or shutil.which("godot4")

needs_godot = pytest.mark.skipif(not GODOT, reason="no Godot binary: set GODOT_BIN")


def copy_fixture(name: str, dest: Path) -> Path:
    shutil.copytree(FIXTURES / name, dest)
    return dest


def png_bytes(w: int, h: int, rgb: tuple[int, int, int] = (200, 50, 50)) -> bytes:
    """A valid RGB PNG, without third-party packages."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def tree_snapshot(project: Path, ignore_godot: bool = True) -> dict[str, bytes]:
    out = {}
    for p in sorted(project.rglob("*")):
        rel = p.relative_to(project)
        if ignore_godot and rel.parts and rel.parts[0] == ".godot":
            continue
        if p.is_file():
            out[str(rel)] = p.read_bytes()
    return out


def gltf_text(color=(0.8, 0.2, 0.2, 1.0), mesh_name="Body") -> str:
    """A valid glTF 2.0 file: one triangle mesh node with one named material, buffer inline."""
    import base64
    import json
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    idx = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
    buf = pos + idx
    return json.dumps({
        "asset": {"version": "2.0"},
        "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"name": mesh_name, "mesh": 0}],
        "meshes": [{"name": "Tri", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
        "materials": [{"name": "Paint", "pbrMetallicRoughness": {"baseColorFactor": list(color)}}],
        "buffers": [{"byteLength": len(buf), "uri": "data:application/octet-stream;base64," + base64.b64encode(buf).decode()}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"}],
    })
