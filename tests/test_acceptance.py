"""PoC acceptance tests. Need a real Godot 4.6+ editor binary in GODOT_BIN.

    GODOT_BIN=/path/to/godot pytest tests/test_acceptance.py -v
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from gdweaver import engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))

GODOT = os.environ.get("GODOT_BIN") or shutil.which("godot") or shutil.which("godot4")
pytestmark = pytest.mark.skipif(not GODOT, reason="no Godot binary: set GODOT_BIN")

FIXTURE = ROOT / "tests" / "fixtures" / "poc_project"


def _errors(log: str) -> list[str]:
    return [l for l in log.splitlines() if "ERROR" in l and "GDWEAVER" not in l]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """Copy the fixture, run the PoC through the bridge, shut the bridge down."""
    import poc
    from gdweaver import launch

    project = tmp_path_factory.mktemp("proj") / "game"
    shutil.copytree(FIXTURE, project)
    godot_cfg = _sha(project / "project.godot")
    (project / "materials").mkdir()

    s = launch(project, godot=GODOT)
    assert not (project / ".gdweaver").exists(), "bridge files must stay outside the project"
    state = {"project": project, "session": s, "project_godot_sha": godot_cfg}
    poc.build_prop(s)
    state["main"] = poc.build_main(s)
    yield state
    if not s.closed:
        s.close()


def test_at01_handshake(built):
    s = built["session"]
    assert s.info["role"] == "runtime"
    assert s.engine_version[:2] in engine.SUPPORTED_MINORS
    assert {"scene.save", "script.attach", "play"} <= set(s.capabilities)


def test_at01_bad_token_rejected(tmp_path):
    from gdweaver.runtime import _abort, start_bridge
    from gdweaver.transport import BridgeError, Connection
    project = tmp_path / "game"
    shutil.copytree(FIXTURE, project)
    proc, port, _token, log, _, run_dir, lock, _ = start_bridge(project, godot=GODOT)
    c = Connection("127.0.0.1", port)
    try:
        with pytest.raises(BridgeError, match="authentication failed"):
            c.call("hello", {"token": "wrong", "protocol": 2})
        assert proc.wait(timeout=15) == 0, "\n".join(log)
    finally:
        c.close()
        _abort(proc, run_dir, lock)


def test_at02_capability_gating(built):
    from gdweaver.errors import RequiresCapability
    s = built["session"]
    assert not s.closed
    project = built["project"]
    before = {p: p.stat().st_mtime_ns for p in project.rglob("*") if p.is_file() and ".godot" not in p.parts}
    with pytest.raises(RequiresCapability, match="'import'"):
        s.reimport("res://scripts/player.gd")
    with pytest.raises(RequiresCapability, match="'fs.move'"):
        s.move("res://main.tscn", "res://moved.tscn")
    after = {p: p.stat().st_mtime_ns for p in project.rglob("*") if p.is_file() and ".godot" not in p.parts}
    assert after == before


def test_at03_one_batch_scene(built):
    m = built["main"]
    assert m["saved"] == "res://main.tscn"
    assert (built["project"] / "main.tscn").exists()


def test_at04_ownership_and_instance(built):
    tscn = (built["project"] / "main.tscn").read_text()
    for name in ["Box", "Sphere", "Sun", "Camera", "Env", "Floor", "Shape", "Prop", "Player"]:
        assert f'[node name="{name}"' in tscn, name
    assert 'path="res://prop.tscn"' in tscn
    assert "instance=ExtResource(" in tscn
    assert "PropMesh" not in tscn, "sub-scene was flattened"


def test_at05_variant_fidelity_after_reload(built, tmp_path):
    from gdweaver import Vector3, launch
    import poc
    # A copy: the first session still holds the project's single-writer lock.
    project = tmp_path / "reload"
    shutil.copytree(built["project"], project)
    s2 = launch(project, godot=GODOT)
    try:
        with s2.batch() as b:
            inst = b.call(b.load("res://main.tscn"), "instantiate")
            cam = b.call(inst, "get_node", "Camera")
            xf = b.get(cam, "transform")
            player = b.call(inst, "get_node", "Player")
            speed = b.get(player, "speed")
            box = b.call(inst, "get_node", "Box")
            pos = b.get(box, "position")
            b.free(inst)
        assert xf.value == poc.CAMERA_XFORM
        assert speed.value == pytest.approx(poc.PLAYER_SPEED)
        assert pos.value == Vector3(-1.5, 0.5, 0.0)
    finally:
        s2.close()


def test_at06_resources(built):
    tscn = (built["project"] / "main.tscn").read_text()
    assert 'path="res://materials/blue.tres"' in tscn
    assert '[sub_resource type="StandardMaterial3D"' in tscn
    assert (built["project"] / "materials" / "blue.tres").exists()


def test_at07_lifetimes(built):
    from gdweaver import BatchError
    m = built["main"]
    assert m["orphans_after_free"] == 0
    s = built["session"]
    h = s.new("Node3D")
    with s.batch() as b:
        b.free(h)
    with pytest.raises(BatchError, match="stale handle"):
        s.get(h, "name")


def test_at08_script_attached(built):
    tscn = (built["project"] / "main.tscn").read_text()
    assert 'path="res://scripts/player.gd"' in tscn
    assert "speed = 2.5" in tscn


def test_at09_gameplay_in_session(built):
    s = built["session"]
    with s.batch() as b:
        inst = b.call(b.load("res://main.tscn"), "instantiate")
        root = b.get(b.tree(), "root")
        b.call(root, "add_child", inst)
        player = b.call(inst, "get_node", "Player")
        got = b.await_signal(player, "spun", 600)
        rot = b.get(player, "rotation")
        b.free(inst)
    angle = got.value[0]
    assert angle > 0.0
    assert rot.value.y == pytest.approx(angle)


@pytest.fixture(scope="module")
def clean(built, tmp_path_factory):
    """Shut the bridge down, then copy the project to a clean folder."""
    code = built["session"].close()
    assert code == 0
    assert not (built["project"] / ".gdweaver").exists()
    clean = tmp_path_factory.mktemp("clean") / "game"
    shutil.copytree(built["project"], clean, ignore=shutil.ignore_patterns(".godot"))
    return clean


def test_at10_no_sdk_residue(clean):
    assert not (clean / ".gdweaver").exists()
    for p in clean.rglob("*"):
        if p.is_file() and p.suffix in {".tscn", ".tres", ".gd", ".godot", ".cfg"}:
            assert "gdweaver" not in p.read_text(errors="replace"), p


def test_at11_stock_editor_opens(clean):
    r = subprocess.run([GODOT, "--headless", "--editor", "--path", str(clean), "--import"],
                       capture_output=True, text=True, timeout=300)
    log = r.stdout + r.stderr
    assert r.returncode == 0, log
    assert not _errors(log), log


def test_at12_stock_game_runs(clean):
    r = subprocess.run([GODOT, "--headless", "--path", str(clean), "res://main.tscn",
                        "--quit-after", "120"], capture_output=True, text=True, timeout=120)
    log = r.stdout + r.stderr
    assert r.returncode == 0, log
    assert "PLAYER_ROTATION" in log, log
    assert not _errors(log), log


RESAVE_PLUGIN = """@tool
extends EditorPlugin

func _enter_tree() -> void:
	_run.call_deferred()

func _run() -> void:
	for i in 30:
		await get_tree().process_frame
	for p in OS.get_environment("SDK_RESAVE_SCENES").split(",", false):
		EditorInterface.open_scene_from_path(p)
		for i in 5:
			await get_tree().process_frame
		print("SDK_RESAVED ", p, " ", error_string(EditorInterface.save_scene()))
	get_tree().quit()
"""


def _strip_uids(text: str) -> list[str]:
    import re
    return [re.sub(r' uid="uid://[a-z0-9]+"', "", l) for l in text.splitlines()]


def test_at13_resave_stability(clean, tmp_path):
    """Open and re-save the scene in the real (unmodified) editor, driven by a test-only
    plugin added to a throwaway copy of the project; only UID attributes may change."""
    copy = tmp_path / "resave"
    shutil.copytree(clean, copy)
    plug = copy / "addons" / "sdk_resave"
    plug.mkdir(parents=True)
    (plug / "plugin.cfg").write_text('[plugin]\nname="sdk_resave"\ndescription=""\nauthor=""\n'
                                     'version="1"\nscript="plugin.gd"\n')
    (plug / "plugin.gd").write_text(RESAVE_PLUGIN)
    with open(copy / "project.godot", "a") as f:
        f.write('\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/sdk_resave/plugin.cfg")\n')
    subprocess.run([GODOT, "--headless", "--editor", "--path", str(copy), "--import"],
                   capture_output=True, timeout=300)
    scenes = ["main.tscn", "prop.tscn"]
    before = {n: (copy / n).read_text() for n in scenes}
    r = subprocess.run([GODOT, "--headless", "--editor", "--path", str(copy)], capture_output=True,
                       text=True, timeout=300, env=dict(os.environ, SDK_RESAVE_SCENES=",".join(
                           "res://" + n for n in scenes)))
    log = r.stdout + r.stderr
    for n in scenes:
        assert f"SDK_RESAVED res://{n} OK" in log, log
        after = (copy / n).read_text()
        assert _strip_uids(after) == _strip_uids(before[n]), (n, before[n], after)


def test_at14_autoloads(built, clean):
    assert _sha(clean / "project.godot") == built["project_godot_sha"]
    r = subprocess.run([GODOT, "--headless", "--path", str(clean), "res://main.tscn",
                        "--quit-after", "60"], capture_output=True, text=True, timeout=120)
    log = r.stdout + r.stderr
    assert "AUTOLOAD_READY GameState" in log and "AUTOLOAD_READY Telemetry" in log, log
    bridge_log = "\n".join(built["session"].log)
    assert "AUTOLOAD_READY GameState" in bridge_log, bridge_log


EXPORT_PRESETS = """[preset.0]

name="Linux"
platform="Linux"
runnable=true
export_filter="all_resources"
include_filter=""
exclude_filter=""
export_path=""

[preset.0.options]

binary_format/embed_pck=false
"""


def test_at15_export_clean(clean, tmp_path):
    """A pack-only export (no export templates needed) runs and contains no bridge code."""
    copy = tmp_path / "export"
    shutil.copytree(clean, copy)
    (copy / "export_presets.cfg").write_text(EXPORT_PRESETS)
    pck = tmp_path / "game.pck"
    r = subprocess.run([GODOT, "--headless", "--path", str(copy), "--export-pack", "Linux", str(pck)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and pck.exists(), r.stdout + r.stderr
    # Godot logs an error (and still exports) when the options section is empty; none allowed
    assert not _errors(r.stdout + r.stderr), r.stdout + r.stderr
    data = pck.read_bytes()
    for needle in (b"gdweaver", b"GDWEAVER", b"bridge.gd"):
        assert needle not in data, needle
    assert b"res://main.tscn" in data or b"main.tscn" in data
    run = subprocess.run([GODOT, "--headless", "--main-pack", str(pck), "res://main.tscn",
                          "--quit-after", "120"], capture_output=True, text=True, timeout=120,
                         cwd=tmp_path)
    log = run.stdout + run.stderr
    assert run.returncode == 0 and "PLAYER_ROTATION" in log, log
    assert not _errors(log), log
