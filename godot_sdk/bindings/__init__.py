"""Generated engine bindings, loaded lazily.

Each supported Godot minor version has `vMAJOR_MINOR.json.gz` (class metadata generated
from the engine's extension_api.json by `python -m godot_sdk.generate`) and a `.pyi` stub.
Proxy classes are built from the metadata on first use, so `import godot_sdk` stays fast.
"""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT = "v4_6"


@lru_cache(maxsize=None)
def metadata(tag: str = DEFAULT) -> dict:
    p = HERE / f"{tag}.json.gz"
    if not p.exists():
        raise ImportError(f"no generated bindings {tag}; run: python -m godot_sdk.generate --godot <binary>")
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def available() -> list[str]:
    return sorted(p.name[: -len(".json.gz")] for p in HERE.glob("v*_*.json.gz"))


def tag_for(version: tuple[int, int, int] | tuple[int, int]) -> str:
    return f"v{version[0]}_{version[1]}"
