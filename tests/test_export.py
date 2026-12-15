"""Exporting with Godot's own exporter, against the real binary and the official templates:
presets, the checks before Godot runs, the builds and running them."""
from __future__ import annotations

import os
import shutil

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot, tree_snapshot
from gdweaver import export as ex
from gdweaver.errors import ExportFailed, ExportTemplatesMissing, FileConflict, UnsavedChanges

pytestmark = needs_godot


def _templates() -> bool:
    return bool(GODOT) and all(not ex.missing_templates(GODOT, k, m) for k in ex.PLATFORMS
                               for m in ("release", "debug"))


needs_templates = pytest.mark.skipif(not _templates(), reason="Godot export templates are not installed "
                                     "(gdweaver templates --download)")

MAIN = '''extends Node2D
func _ready() -> void:
	print("BUILD_READY ", $Label.text, " ", OS.has_feature("template"))
'''


@pytest.fixture(scope="module")
def game(tmp_path_factory):
    path = tmp_path_factory.mktemp("export") / "game"
    with gd.open_project(path, create=True, name="Export Test", godot=GODOT) as project:
        root = gd.Node2D(name="Main")
        root.script = project.scripts.create("res://main.gd", MAIN)
        root.add(gd.Label(name="Label", text="hello"))
        project.new_scene("res://main.tscn", root).save()
        project.settings["application/run/main_scene"] = "res://main.tscn"
    return path


@pytest.fixture
def fresh(game, tmp_path):
    p = tmp_path / "game"
    shutil.copytree(game, p, ignore=shutil.ignore_patterns(".godot"))
    return p


def test_pack_without_templates(fresh, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "no_templates"))
    r = gd.export_project(fresh, "linux", tmp_path / "out" / "game.pck", mode="pack", godot=GODOT)
    assert r.preset_created and r.preset == "Linux"
    assert r.ran is True and "BUILD_READY hello" in r.run_output, r.run_output
    assert [f.name for f in r.files] == ["game.pck"]
    assert not list((tmp_path / "out").glob(".gdweaver-export-*"))
    # Godot read the preset we wrote without complaint (an empty options section logs an error)
    assert "ERROR" not in r.log, r.log
    with pytest.raises(ExportTemplatesMissing, match="gdweaver templates --download"):
        gd.export_project(fresh, "linux", tmp_path / "out2" / "game.x86_64", godot=GODOT)
    assert not (tmp_path / "out2").exists() or not any((tmp_path / "out2").iterdir())


@needs_templates
def test_linux_release_runs(fresh, tmp_path):
    out = tmp_path / "dist" / "game.x86_64"
    r = gd.export_project(fresh, "linux", out, godot=GODOT)
    assert sorted(f.name for f in r.files) == ["game.pck", "game.x86_64"]
    assert r.ran is True and "BUILD_READY hello true" in r.run_output, r.run_output
    assert (fresh / "export_presets.cfg").exists()
    # an existing build is never replaced silently
    before = out.read_bytes()
    with pytest.raises(FileConflict):
        gd.export_project(fresh, "linux", out, godot=GODOT)
    assert out.read_bytes() == before
    r2 = gd.export_project(fresh, "linux", out, mode="debug", overwrite=True, godot=GODOT)
    assert r2.ran is True and not r2.preset_created
    # debug template is bigger than release: the file was really replaced
    assert out.stat().st_size != len(before)


@needs_templates
def test_windows_and_web(fresh, tmp_path):
    r = gd.export_project(fresh, "windows", tmp_path / "win" / "game.exe", godot=GODOT)
    assert sorted(f.name for f in r.files) == ["game.exe", "game.pck"]
    assert r.output.read_bytes()[:2] == b"MZ"
    if shutil.which("wine"):
        assert r.ran is True and r.runner == "wine" and "BUILD_READY hello true" in r.run_output, r.run_output
    else:
        assert r.ran is None
    w = gd.export_project(fresh, "web", tmp_path / "web" / "index.html", godot=GODOT)
    names = {f.name for f in w.files}
    assert {"index.html", "index.js", "index.wasm", "index.pck"} <= names
    assert w.ran is None and "index.js" in w.output.read_text()
    presets = gd.export_presets(fresh).list()
    assert [(p.name, p.platform, p.runnable) for p in presets] == [
        ("Windows Desktop", "Windows Desktop", True), ("Web", "Web", True)]


@needs_templates
def test_refusals_before_godot_runs(fresh, tmp_path):
    with pytest.raises(ExportFailed, match="inside the project"):
        gd.export_project(fresh, "linux", fresh / "build" / "game.x86_64", godot=GODOT)
    with pytest.raises(ExportFailed, match=r"\.exe"):
        gd.export_project(fresh, "windows", tmp_path / "game.x86_64", godot=GODOT)
    with pytest.raises(ValueError, match="unknown platform"):
        gd.export_project(fresh, "android", tmp_path / "a.apk", godot=GODOT)
    (fresh / "loader.gd").write_text('extends Node\nfunc f():\n\treturn load("res://gone.tscn")\n')
    with pytest.raises(ExportFailed, match="gone.tscn"):
        gd.export_project(fresh, "linux", tmp_path / "a" / "game.x86_64", godot=GODOT)
    r = gd.export_project(fresh, "linux", tmp_path / "a" / "game.x86_64", allow_missing=True, godot=GODOT)
    assert r.ran is True
    (fresh / "loader.gd").unlink()
    cfg = (fresh / "project.godot").read_text()
    (fresh / "project.godot").write_text(cfg.replace('run/main_scene="res://main.tscn"\n', ""))
    with pytest.raises(ExportFailed, match="main scene"):
        gd.export_project(fresh, "linux", tmp_path / "b" / "game.x86_64", overwrite=True, godot=GODOT)


@needs_templates
def test_godot_failure_leaves_nothing(fresh, tmp_path):
    presets = gd.export_presets(fresh)
    presets.add("Linux RISC-V", "linux", options={"binary_format/architecture": "rv64"})
    out = tmp_path / "rv" / "game.rv64"
    with pytest.raises(ExportFailed) as e:
        gd.export_project(fresh, "linux", out, preset="Linux RISC-V", godot=GODOT)
    assert "No export template found" in str(e.value) and "linux_release.rv64" in str(e.value), str(e.value)
    assert list((tmp_path / "rv").iterdir()) == []         # no partial build, no staging folder


@needs_templates
def test_presets_are_kept(fresh, tmp_path):
    presets = gd.export_presets(fresh)
    presets.add("Mine", "linux", options={"binary_format/embed_pck": True})
    text = (fresh / "export_presets.cfg").read_text()
    presets.add("Web", "web")
    after = (fresh / "export_presets.cfg").read_text()
    assert after.startswith(text.rstrip("\n"))          # the first preset is unchanged
    with pytest.raises(FileConflict):
        presets.add("Mine", "linux")
    r = gd.export_project(fresh, "linux", tmp_path / "e" / "game.x86_64", preset="Mine", godot=GODOT)
    assert [f.name for f in r.files] == ["game.x86_64"] and r.ran is True     # pck embedded
    with pytest.raises(ExportFailed, match="no export preset named"):
        gd.export_project(fresh, "linux", tmp_path / "x" / "g.x86_64", preset="Nope", godot=GODOT)
    with pytest.raises(ExportFailed, match="is for Web"):
        gd.export_project(fresh, "linux", tmp_path / "x" / "g.x86_64", preset="Web", godot=GODOT)


@needs_templates
def test_export_in_session(fresh, tmp_path):
    with gd.open_project(fresh, godot=GODOT) as project:
        scene = project.open_scene("res://main.tscn")
        scene.root.find("Label").text = "changed"
        with pytest.raises(UnsavedChanges):
            project.export("linux", tmp_path / "s" / "game.x86_64")
        scene.save()
        r = project.export("linux", tmp_path / "s" / "game.x86_64")
    assert "BUILD_READY changed true" in r.run_output, r.run_output


@needs_templates
def test_cli_export_and_files(fresh, tmp_path, capsys, monkeypatch):
    from gdweaver.cli import main
    monkeypatch.chdir(tmp_path)
    assert main(["export", str(fresh), "--platform", "linux", "--platform", "web", "--godot", GODOT]) == 0
    out = capsys.readouterr().out
    assert "ran headless without errors" in out and "added the preset" in out
    assert (tmp_path / "dist" / "linux" / "Export_Test.x86_64").exists()
    assert (tmp_path / "dist" / "web" / "Export_Test.html").exists()
    assert main(["export", str(fresh), "--platform", "linux", "--godot", GODOT]) == 1   # exists
    assert "already exist" in capsys.readouterr().err
    assert main(["deps", str(fresh), "res://main.tscn"]) == 0
    assert capsys.readouterr().out.split() == ["res://main.gd"]
    assert main(["deps", str(fresh), "--missing"]) == 0
    before = tree_snapshot(fresh)
    assert main(["mv", str(fresh), "res://main.gd", "res://scripts/main.gd", "--godot", GODOT]) == 0
    assert "updated res://main.tscn" in capsys.readouterr().out
    assert tree_snapshot(fresh) != before
    assert gd.run_project(fresh, frames=5, godot=GODOT).ok


@needs_templates
def test_refused_or_failed_exports_leave_presets_alone(fresh, tmp_path, monkeypatch):
    # no preset yet: a refused export must not leave the one it would have created
    assert not (fresh / "export_presets.cfg").exists()
    (fresh / "loader.gd").write_text('extends Node\nfunc f():\n\treturn load("res://gone.tscn")\n')
    with pytest.raises(ExportFailed, match="gone.tscn"):
        gd.export_project(fresh, "linux", tmp_path / "a" / "game.x86_64", godot=GODOT)
    assert not (fresh / "export_presets.cfg").exists()
    (fresh / "loader.gd").unlink()
    # an existing file is kept byte for byte when Godot's export fails
    gd.export_presets(fresh).add("Mine", "linux")
    before = (fresh / "export_presets.cfg").read_bytes()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "no_templates"))
    with pytest.raises(ExportTemplatesMissing):
        gd.export_project(fresh, "windows", tmp_path / "w" / "game.exe", godot=GODOT)
    assert (fresh / "export_presets.cfg").read_bytes() == before


@needs_templates
def test_a_failed_install_puts_the_old_build_back(fresh, tmp_path, monkeypatch):
    out = tmp_path / "dist" / "game.x86_64"
    gd.export_project(fresh, "linux", out, godot=GODOT)
    old = {f.name: f.read_bytes() for f in out.parent.iterdir()}
    assert sorted(old) == ["game.pck", "game.x86_64"]
    main = fresh / "main.tscn"                 # a different game, so every new file differs
    main.write_text(main.read_text().replace('text = "hello"', 'text = "changed"'))
    real = os.replace
    calls = []

    def flaky(src, dst):               # the second build file cannot be installed
        if "gdweaver-export-" in str(src) and ".gdweaver-export-old-" not in str(src) \
                and ".gdweaver-export-old-" not in str(dst):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError("disk full (injected)")
        return real(src, dst)
    monkeypatch.setattr(ex.os, "replace", flaky)
    with pytest.raises(OSError, match="injected"):
        gd.export_project(fresh, "linux", out, mode="debug", overwrite=True, godot=GODOT)
    assert len(calls) == 2
    assert {f.name: f.read_bytes() for f in out.parent.iterdir()} == old   # old build, no leftovers


def test_install_rollback_survives_a_failing_cleanup_and_leaves_a_manifest(tmp_path, monkeypatch):
    """_install alone (no Godot): a new file that cannot be removed during the rollback does
    not stop the old files from going back, and the files a crash would strand are listed in
    a manifest written before anything moves."""
    import json
    from pathlib import Path
    stage, out = tmp_path / "stage", tmp_path / "out"
    stage.mkdir(), out.mkdir()
    (out / "b.pck").write_bytes(b"old b")
    (out / "c.so").write_bytes(b"old c")
    produced = []
    for n in ("a.x86_64", "b.pck", "c.so"):
        (stage / n).write_bytes(b"new " + n.encode())
        produced.append(stage / n)
    final = [out / f.name for f in produced]
    real_replace, real_unlink = os.replace, Path.unlink
    seen = {}

    def replace(src, dst):
        if not seen:                            # before the first move: the manifest is on disk
            (aside,) = ex._interrupted_installs(out)
            seen["manifest"] = json.loads((aside / "manifest.json").read_text())
        if str(src) == str(stage / "c.so"):          # installing c.so fails
            raise OSError("disk full (injected)")
        return real_replace(src, dst)

    def unlink(self, missing_ok=False):
        if self.name == "a.x86_64":
            raise PermissionError("busy (injected)")
        return real_unlink(self, missing_ok=missing_ok)
    monkeypatch.setattr(ex.os, "replace", replace)
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(ExportFailed, match="rollback was incomplete") as info:
        ex._install(produced, final)
    assert "a.x86_64 is from the failed build" in str(info.value)
    assert (out / "b.pck").read_bytes() == b"old b" and (out / "c.so").read_bytes() == b"old c"
    paths = {f["path"]: f["replaced"] for f in seen["manifest"]["files"]}
    assert paths == {str(out / "a.x86_64"): False, str(out / "b.pck"): True, str(out / "c.so"): True}
    # a successful install leaves no aside folder behind
    monkeypatch.setattr(ex.os, "replace", real_replace)
    monkeypatch.setattr(Path, "unlink", real_unlink)
    (out / "a.x86_64").unlink()
    for f in produced:
        f.write_bytes(b"new " + f.name.encode())
    ex._install(produced[:2], final[:2])
    assert ex._interrupted_installs(out) == [] and (out / "b.pck").read_bytes() == b"new b.pck"


def _killed_install(tmp_path, monkeypatch, *, die_at=4):
    """An install of a.x86_64, b.pck, c.so over an old build (b.pck, c.so) that stops dead at
    the die_at-th file move, as a killed process would: from then on nothing moves or is
    deleted, so the rollback cannot run. The default leaves a and b new, c old, old b aside."""
    from pathlib import Path
    stage, out = tmp_path / "stage", tmp_path / "out"
    stage.mkdir(parents=True), out.mkdir()
    (out / "b.pck").write_bytes(b"old b")
    (out / "c.so").write_bytes(b"old c")
    produced = []
    for n in ("a.x86_64", "b.pck", "c.so"):
        (stage / n).write_bytes(b"new " + n.encode())
        produced.append(stage / n)
    real = os.replace
    calls = []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) >= die_at:
            raise OSError("killed (simulated)")
        return real(src, dst)

    def dead(*a, **k):
        raise OSError("killed (simulated)")
    monkeypatch.setattr(ex.os, "replace", replace)
    monkeypatch.setattr(Path, "unlink", dead)
    monkeypatch.setattr(Path, "rmdir", dead)
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: None)
    with pytest.raises(BaseException):
        ex._install(produced, [out / f.name for f in produced])
    monkeypatch.undo()
    return out


def test_recover_restores_the_previous_build(tmp_path, monkeypatch, capsys):
    """After a kill mid-install, `gdweaver recover` lists it and --restore puts the old build
    back exactly (files the new build added are removed); the next listing is empty."""
    from gdweaver import cli
    out = _killed_install(tmp_path, monkeypatch)
    assert (out / "a.x86_64").exists() and (out / "b.pck").read_bytes() == b"new b.pck"   # mixed
    (x,) = gd.interrupted_exports(tmp_path)
    assert x.output == out.resolve() and [p.name for p in x.kept_old] == ["b.pck"]
    assert cli.main(["recover", str(tmp_path), "--list"]) == 1
    assert x.id in capsys.readouterr().out
    assert cli.main(["recover", str(tmp_path), "--restore", x.id]) == 0
    assert sorted(f.name for f in out.iterdir()) == ["b.pck", "c.so"]
    assert (out / "b.pck").read_bytes() == b"old b" and (out / "c.so").read_bytes() == b"old c"
    assert gd.interrupted_exports(tmp_path) == [] and cli.main(["recover", str(tmp_path)]) == 0


def test_recover_refuses_to_overwrite_a_later_build_and_can_discard(tmp_path, monkeypatch):
    out = _killed_install(tmp_path, monkeypatch)
    (out / "b.pck").write_bytes(b"a later export")      # neither the old nor the killed build
    (x,) = gd.interrupted_exports(out)
    with pytest.raises(ExportFailed, match="not from the interrupted export"):
        gd.restore_interrupted_export(out, x.id)
    assert (out / "b.pck").read_bytes() == b"a later export" and gd.interrupted_exports(out)
    assert [p.name for p in gd.discard_interrupted_export(out, x.id)] == ["b.pck"]
    assert gd.interrupted_exports(out) == [] and (out / "b.pck").read_bytes() == b"a later export"
    with pytest.raises(ExportFailed, match="no interrupted export"):
        gd.restore_interrupted_export(out, x.id)
    out2 = _killed_install(tmp_path / "again", monkeypatch)
    (out2 / "b.pck").write_bytes(b"a later export")
    (y,) = gd.interrupted_exports(out2)
    gd.restore_interrupted_export(out2, y.id, force=True)
    assert (out2 / "b.pck").read_bytes() == b"old b" and not (out2 / "a.x86_64").exists()


def test_an_install_in_progress_is_not_reported_as_interrupted(tmp_path):
    """While another process holds the output folder's lock (an install running), its aside
    folder is not listed as interrupted, and a second install waits for the lock."""
    import subprocess
    import sys
    import textwrap
    import time
    out = tmp_path / "out"
    out.mkdir()
    (out / (ex.ASIDE_PREFIX + "busy")).mkdir()
    (out / (ex.ASIDE_PREFIX + "busy") / "manifest.json").write_text('{"files": []}')
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import time, gdweaver.export as ex
        from pathlib import Path
        with ex._wait_lock(Path({str(out.resolve())!r}), "output folder", 10):
            print("held", flush=True)
            time.sleep(1.5)
        """)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        assert gd.interrupted_exports(out) == []
        t0 = time.monotonic()
        with ex._wait_lock(out.resolve(), "output folder", 10):
            assert time.monotonic() - t0 > 0.5          # waited for the holder
        assert [x.id for x in gd.interrupted_exports(out)] == ["busy"]
        with pytest.raises(ExportFailed, match="waited"):
            holder2 = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
                import time, gdweaver.export as ex
                from pathlib import Path
                with ex._wait_lock(Path({str(out.resolve())!r}), "output folder", 10):
                    print("held", flush=True)
                    time.sleep(3)
                """)], stdout=subprocess.PIPE, text=True)
            assert holder2.stdout.readline().strip() == "held"
            with ex._wait_lock(out.resolve(), "output folder", 0.3):
                pass
    finally:
        holder.wait(10)


@needs_templates
def test_concurrent_exports_into_one_folder(fresh, tmp_path):
    """Four processes export the same project into one output folder at once, with each
    install slowed down so they would overlap: every export succeeds, one after another, and
    the folder holds one complete build with nothing left aside."""
    import subprocess
    import sys
    import textwrap
    out = tmp_path / "dist" / "game.x86_64"
    code = textwrap.dedent(f"""
        import os, time, gdweaver as gd, gdweaver.export as ex
        real = os.replace
        class Slow:
            def __getattr__(self, n): return getattr(os, n)
            def replace(self, a, b): time.sleep(0.3); return real(a, b)
        ex.os = Slow()
        gd.export_project({str(fresh)!r}, "linux", {str(out)!r}, overwrite=True, run=False, godot={GODOT!r})
        print("EXPORT_OK")
        """)
    procs = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True) for _ in range(4)]
    logs = [p.communicate(timeout=600)[0] for p in procs]
    assert all("EXPORT_OK" in log for log in logs), "\n".join(logs)
    assert sorted(f.name for f in out.parent.iterdir()) == ["game.pck", "game.x86_64"]
    r = subprocess.run([str(out), "--headless", "--quit-after", "5"], capture_output=True, text=True, timeout=60)
    assert "BUILD_READY hello" in r.stdout + r.stderr
