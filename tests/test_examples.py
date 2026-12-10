"""The README examples run unchanged against the real engine, and their output runs in stock Godot."""
from __future__ import annotations

import importlib.util
import os

import pytest

import godot_sdk as gd
from conftest import GODOT, ROOT, needs_godot

pytestmark = needs_godot


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "examples" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_quickstart(tmp_path):
    d = _load("quickstart").build(tmp_path / "game", godot=GODOT)
    text = (d / "main.tscn").read_text()
    assert 'albedo_color = Color(0.627451, 0.4392157, 0.23529412, 1)' in text
    assert 'transform = Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 4, 0)' in text   # 3 + 1
    r = gd.run_project(d, frames=120, godot=GODOT)
    assert r.ok, r.output


@pytest.mark.skipif(not os.environ.get("GODOT_SDK_VISUAL_TESTS"),
                    reason="opens a window: set GODOT_SDK_VISUAL_TESTS=1 on a machine with a display")
def test_capture_frames_experimental(tmp_path):
    d = _load("quickstart").build(tmp_path / "game", godot=GODOT)
    frames = gd.engine.capture_frames(d, tmp_path / "frames", frames=10, godot=GODOT)
    assert len(frames) >= 10 and frames[0].read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
