"""The agent skill (gdweaver/skill/SKILL.md) stays true: its build script runs, and every API
name, error and command it mentions exists."""
from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver import cli, errors
from gdweaver.files import ProjectFiles
from gdweaver.project import Game, Project

SKILL = (cli.skill_source() / "SKILL.md").read_text("utf-8")


def _blocks(lang: str) -> list[str]:
    return re.findall(rf"```{lang}\n(.*?)```", SKILL, re.S)


def test_frontmatter():
    m = re.match(r"---\nname: gdweaver\ndescription: (.+?)\n---\n", SKILL)
    assert m and 100 < len(m.group(1)) < 1024


def test_names_exist():
    text = SKILL
    for name in set(re.findall(r"\bgd\.([A-Za-z_][A-Za-z0-9_]*)", text)):
        assert hasattr(gd, name), f"gd.{name}"
    for cls in ("Mesh",):   # gd.Mesh.PRIMITIVE_TRIANGLES
        assert hasattr(getattr(gd, cls), "PRIMITIVE_TRIANGLES")
    unstarted = Project(cli.Path("."))           # __init__ only records; nothing starts
    for name in set(re.findall(r"\bproject\.([a-z_]+)\b", text)) - {"godot"}:   # not project.godot
        assert hasattr(Project, name) or name in vars(unstarted), f"project.{name}"
    for name in set(re.findall(r"\bproject\.([A-Z][A-Za-z]+)\b", text)):   # singletons
        assert name in gd.bindings.metadata()["classes"], name
    for name in set(re.findall(r"\bfiles\.([a-z_]+)\(", text)):
        assert hasattr(ProjectFiles, name), f"files.{name}"
    for name in set(re.findall(r"\bgame\.([a-z_]+)\(", text)):
        assert hasattr(Game, name), f"game.{name}"
    for name in set(re.findall(r"`([A-Z][A-Za-z]+(?:Error|Failed|Missing|Changes|Locked|Engine|Edit|Committed|Tree|Conflict))\b", text)):
        assert hasattr(errors, name), name
    geometry = re.search(r"`gdweaver.geometry`: (.+?) \|", text).group(1)
    import gdweaver.geometry as geo
    for name in re.findall(r"`([a-z_0-9]+)`", geometry):
        assert hasattr(geo, name), f"geometry.{name}"
    commands = set(re.findall(r"`gdweaver ([a-z]+)", text)) | {
        m for b in _blocks("bash") for m in re.findall(r"^gdweaver ([a-z]+)", b, re.M)}
    parser_cmds = {"doctor", "new", "play", "run", "edit", "import", "screenshot", "export",
                   "templates", "deps", "mv", "skill", "docs"}
    assert commands and commands <= parser_cmds, commands - parser_cmds
    for cmd in parser_cmds:     # the parser really has them
        with pytest.raises(SystemExit) as e:
            cli.main([cmd, "--help"])
        assert e.value.code == 0


@needs_godot
def test_build_script_runs(tmp_path):
    script = next(b for b in _blocks("python") if "shutil.rmtree(GAME)" in b)
    (tmp_path / "build.py").write_text(script)
    r = subprocess.run([sys.executable, "build.py"], cwd=tmp_path, capture_output=True, text=True,
                       timeout=300, env=dict(os.environ, GODOT_BIN=GODOT))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "game" / "main.tscn").exists()


def test_install(tmp_path, capsys):
    assert cli.main(["skill", "--install", str(tmp_path / "skills")]) == 0
    target = tmp_path / "skills" / "gdweaver" / "SKILL.md"
    assert target.read_text("utf-8") == SKILL
    assert cli.main(["skill", "--install", str(tmp_path / "skills")]) == 0     # same content: fine
    target.write_text("mine")
    assert cli.main(["skill", "--install", str(tmp_path / "skills")]) == 1
    assert target.read_text() == "mine"
    assert cli.main(["skill", "--install", str(tmp_path / "skills"), "--overwrite"]) == 0
    capsys.readouterr()
    assert cli.main(["skill"]) == 0
    assert capsys.readouterr().out.startswith("---\nname: gdweaver")


def test_docs_are_shipped_and_named_topics_exist(capsys):
    topics = cli.doc_topics()
    named = re.search(r"pages shipped with the package \((.+?)\)", SKILL, re.S).group(1)
    for t in re.split(r",\s*", named.replace("\n", " ")):
        assert t.strip() in topics, t
    assert cli.main(["docs", "cookbook"]) == 0
    assert "## Exporting a build" in capsys.readouterr().out
    assert cli.main(["docs", "nope"]) == 1
    assert cli.main(["docs"]) == 0 and "troubleshooting" in capsys.readouterr().out
