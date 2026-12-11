"""examples/island/build.py: numpy terrain, erosion, forests and an EXR heightmap, played in the
build script and then checked in the stock binary and the stock editor."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess

import pytest

from conftest import GODOT, ROOT, needs_godot

pytestmark = needs_godot
pytest.importorskip("numpy")


@pytest.fixture(scope="module")
def game_dir(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("island_build", ROOT / "examples" / "island" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    d = tmp_path_factory.mktemp("island") / "game"
    mod.build(d, godot=GODOT)           # includes its own play-test: the player lands on the terrain
    return d


def test_generated_files(game_dir):
    text = (game_dir / "island.tscn").read_text()
    assert "HeightMapShape3D" in text and text.count("MultiMeshInstance3D") == 2
    assert (game_dir / "terrain" / "height.exr").exists() and (game_dir / "terrain" / "height.exr.import").exists()
    assert not (game_dir / ".godot_sdk").exists()


def test_stock_game_runs_cleanly(game_dir):
    r = subprocess.run([GODOT, "--headless", "--path", str(game_dir), "--quit-after", "120"],
                       capture_output=True, text=True, timeout=120)
    errors = [l for l in (r.stdout + r.stderr).splitlines() if l.startswith(("ERROR", "SCRIPT ERROR"))]
    assert r.returncode == 0 and not errors, errors


def test_editor_resave_is_stable(game_dir, tmp_path):
    from test_acceptance import RESAVE_PLUGIN, _strip_uids
    copy = tmp_path / "resave"
    shutil.copytree(game_dir, copy)
    plug = copy / "addons" / "sdk_resave"
    plug.mkdir(parents=True)
    (plug / "plugin.cfg").write_text('[plugin]\nname="sdk_resave"\ndescription=""\nauthor=""\n'
                                     'version="1"\nscript="plugin.gd"\n')
    (plug / "plugin.gd").write_text(RESAVE_PLUGIN)
    with open(copy / "project.godot", "a") as f:
        f.write('\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/sdk_resave/plugin.cfg")\n')
    subprocess.run([GODOT, "--headless", "--editor", "--path", str(copy), "--import"], capture_output=True, timeout=300)
    before = (copy / "island.tscn").read_text()
    r = subprocess.run([GODOT, "--headless", "--editor", "--path", str(copy)], capture_output=True, text=True,
                       timeout=300, env=dict(os.environ, SDK_RESAVE_SCENES="res://island.tscn"))
    assert "SDK_RESAVED res://island.tscn OK" in r.stdout + r.stderr, r.stdout + r.stderr
    assert _strip_uids((copy / "island.tscn").read_text()) == _strip_uids(before)
