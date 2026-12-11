"""The gdweaver command: doctor, new (starter project with its own play-test), run, import."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from godot_sdk import cli
from conftest import GODOT, needs_godot

pytestmark = needs_godot


def gdw(*args, cwd=None):
    return subprocess.run([sys.executable, "-m", "godot_sdk", *args], capture_output=True, text=True,
                          cwd=cwd, env=dict(os.environ, GODOT_BIN=GODOT), timeout=300)


def test_doctor_runs_a_real_session():
    r = gdw("doctor")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "session started, scene saved and run in stock Godot" in r.stdout and "all good" in r.stdout


def test_doctor_reports_a_missing_binary(tmp_path):
    r = subprocess.run([sys.executable, "-m", "godot_sdk", "doctor", "--godot", str(tmp_path / "nope")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "FAIL" in r.stdout and "GODOT_BIN" in r.stdout


def test_new_builds_a_starter_that_runs(tmp_path):
    r = gdw("new", str(tmp_path / "demo"))
    assert r.returncode == 0, r.stdout + r.stderr
    game = tmp_path / "demo" / "game"
    assert (tmp_path / "demo" / "build.py").exists() and (game / "main.tscn").exists()
    assert not (game / ".godot_sdk").exists()                 # nothing of the SDK left behind
    r = gdw("run", str(game), "--frames", "20")
    assert r.returncode == 0, r.stdout + r.stderr
    r = gdw("new", str(tmp_path / "demo"))
    assert r.returncode == 1 and "not empty" in r.stderr
    r = gdw("import", str(game))
    assert r.returncode == 0 and "nothing to import" in r.stdout


def test_run_reports_engine_errors(tmp_path):
    proj = tmp_path / "broken"
    proj.mkdir()
    (proj / "project.godot").write_text('config_version=5\n[application]\nrun/main_scene="res://missing.tscn"\n')
    r = gdw("run", str(proj), "--frames", "5")
    assert r.returncode == 1


def test_cli_rejects_a_folder_without_project(tmp_path):
    with pytest.raises(SystemExit, match="no project.godot"):
        cli.main(["run", str(tmp_path)])
