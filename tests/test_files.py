"""Project files against the real Godot binary: the reference graph matches Godot's own
ResourceLoader.get_dependencies, and moves keep the game working in stock Godot (or are undone)."""
from __future__ import annotations

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot, png_bytes, tree_snapshot
from gdweaver.errors import FileConflict, MoveFailed, UnsavedChanges
from gdweaver.files import godot_check_load

pytestmark = needs_godot

STATE = '''extends Node
var score := 7
'''
PLAYER = '''extends Node3D
const SPARK := preload("res://fx/spark.tscn")
func _ready() -> void:
	var s := SPARK.instantiate()
	add_child(s)
	print("PLAYER_READY spark=", s.name, " score=", GameState.score)
'''
MAIN = '''extends Node3D
func _ready() -> void:
	var tex: Texture2D = $Sprite.texture
	print("MAIN_READY tex=", tex.get_width(), " mat=", $Box.material_override.albedo_color.r8)
'''


def build(path):
    """main.tscn instances player.tscn (whose script preloads fx/spark.tscn, uses an autoload)
    and uses an imported PNG, a saved material and a script."""
    gd.create_project(path, godot=GODOT)
    (path / "art").mkdir()
    (path / "art" / "icon.png").write_bytes(png_bytes(8, 4))
    with gd.open_project(path, godot=GODOT) as project:
        project.scripts.create("res://game_state.gd", STATE)
        project.settings["autoload/GameState"] = "*res://game_state.gd"
        project.restart()
        spark = gd.Node3D(name="Spark")
        project.new_scene("res://fx/spark.tscn", spark).save()
        player = gd.Node3D(name="Player")
        player.script = project.scripts.create("res://player.gd", PLAYER)
        project.new_scene("res://player.tscn", player).save()
        mat = gd.StandardMaterial3D(albedo_color=gd.Color(51 / 255, 0, 0))
        project.save(mat, "res://materials/red.tres")
        root = gd.Node3D(name="Main")
        root.script = project.scripts.create("res://main.gd", MAIN)
        root.add(project.load("res://player.tscn").instantiate())
        root.add(gd.Sprite3D(name="Sprite", texture=project.load("res://art/icon.png")))
        root.add(gd.MeshInstance3D(name="Box", mesh=gd.BoxMesh(), material_override=project.load("res://materials/red.tres")))
        project.new_scene("res://main.tscn", root).save()
        project.settings["application/run/main_scene"] = "res://main.tscn"
        project.save(gd.StandardMaterial3D(), "res://materials/unused.tres")
    return path


@pytest.fixture
def game(tmp_path):
    return build(tmp_path / "game")


def same_but_new_uids(before, after):
    """Equal, except for .uid files Godot's editor scan writes for scripts that had none."""
    added = set(after) - set(before)
    assert all(a.endswith(".gd.uid") for a in added), added
    assert {k: v for k, v in after.items() if k not in added} == before


def stock_run(path):
    r = gd.run_project(path, frames=10, godot=GODOT)
    assert r.ok, r.output
    assert "PLAYER_READY spark=Spark score=7" in r.output, r.output
    assert "MAIN_READY tex=8 mat=51" in r.output, r.output
    return r


def test_graph_matches_godot(game):
    files = gd.project_files(game, godot=GODOT)
    resources = [files.res(f) for f in files.files() if f.suffix in (".tscn", ".tres")]
    check = godot_check_load(GODOT, game, [], deps=resources)
    assert set(check.dependencies) == set(resources)
    for res in resources:
        assert sorted(files.dependencies(res)) == sorted(check.dependencies[res]), res
    assert sorted(files.dependencies("res://main.tscn")) == sorted(
        ["res://main.gd", "res://player.tscn", "res://art/icon.png", "res://materials/red.tres"])
    # scripts: Godot lists no dependencies for them; the scan finds the preload
    assert files.dependencies("res://player.gd") == ["res://fx/spark.tscn"]
    assert set(files.dependencies("res://main.tscn", recursive=True)) >= {"res://fx/spark.tscn", "res://player.gd"}
    refs = files.references_to("res://player.tscn")
    assert [(r.source, r.kind) for r in refs] == [("res://main.tscn", "ext_resource")]
    auto = files.references_to("res://game_state.gd")
    assert [(r.source, r.kind) for r in auto] == [("res://project.godot", "autoload")]
    assert files.missing() == []
    assert files.unreferenced() == ["res://materials/unused.tres"]


def test_missing_and_uid_resolution(game):
    gd.engine.run_import(GODOT, game, force=True)     # the editor's scan writes the scripts' .uid files
    (game / "loader.gd").write_text('extends Node\nfunc go():\n\treturn load("res://levels/gone.tscn")\n'
                                    'func dyn(n):\n\treturn load("res://levels/%d.tscn" % n)\n')
    files = gd.project_files(game)
    assert [(r.source, r.target, r.line) for r in files.missing()] == [
        ("res://loader.gd", "res://levels/gone.tscn", 3)]
    # an editor-style reference: stale path, UID known -> resolved, as Godot does
    uid = (game / "player.gd.uid").read_text().strip()
    (game / "holder.tscn").write_text(
        f'[gd_scene format=3]\n\n[ext_resource type="Script" uid="{uid}" path="res://old/player.gd" id="1"]\n\n'
        '[node name="H" type="Node3D"]\nscript = ExtResource("1")\n')
    refs = [r for r in files.references_to("res://player.gd") if r.source == "res://holder.tscn"]
    assert len(refs) == 1 and refs[0].stale and refs[0].written_path == "res://old/player.gd"
    assert all(r.source != "res://holder.tscn" for r in files.missing())
    check = godot_check_load(GODOT, game, ["res://holder.tscn"])
    assert check.ok == ["res://holder.tscn"], check.log          # Godot agrees: it loads by UID


def test_move_file_and_folder(game):
    gd.engine.run_import(GODOT, game, force=True)
    files = gd.project_files(game, godot=GODOT)
    uid_png = files.uid_of("res://art/icon.png")
    uid_gd = files.uid_of("res://player.gd")
    assert uid_png and uid_gd
    rep = files.move("res://player.tscn", "res://characters/player.tscn")
    assert rep.verified and rep.rewritten == ["res://main.tscn"] and rep.references == 1
    assert not (game / "player.tscn").exists() and (game / "characters" / "player.tscn").exists()
    rep = files.move("res://art", "res://assets/art")          # PNG + its .import
    assert rep.moved == [("res://art/icon.png", "res://assets/art/icon.png")]
    assert not (game / "art").exists()
    assert files.uid_of("res://assets/art/icon.png") == uid_png
    assert 'source_file="res://assets/art/icon.png"' in (game / "assets/art/icon.png.import").read_text()
    rep = files.move("res://player.gd", "res://characters/player.gd")    # with its .uid
    assert files.uid_of("res://characters/player.gd") == uid_gd
    files.move("res://fx/spark.tscn", "res://characters/fx/spark.tscn")  # preloaded by a script
    assert 'preload("res://characters/fx/spark.tscn")' in (game / "characters/player.gd").read_text()
    files.move("res://game_state.gd", "res://autoload/game_state.gd")  # an autoload
    assert '"*res://autoload/game_state.gd"' in (game / "project.godot").read_text()
    files.move("res://main.tscn", "res://scenes/main.tscn")            # the main scene
    assert files.missing() == []
    stock_run(game)


def test_move_refusals_leave_everything(game):
    files = gd.project_files(game, godot=GODOT)
    before = tree_snapshot(game)
    with pytest.raises(FileConflict):
        files.move("res://player.tscn", "res://main.tscn")
    with pytest.raises(MoveFailed, match="extension"):
        files.move("res://player.tscn", "res://player.scn")
    with pytest.raises(MoveFailed, match="update_references=False"):
        files.move("res://player.tscn", "res://p2.tscn", update_references=False)
    with pytest.raises(MoveFailed, match="itself"):
        files.move("res://fx", "res://fx/inner")
    assert tree_snapshot(game) == before
    # a relative preload is invisible to the scan; Godot's check after the move catches the
    # script that no longer compiles, and the move is undone
    (game / "materials" / "tint.gd").write_text('extends Node\nconst M := preload("red.tres")\n')
    assert files.references_to("res://materials/red.tres") == [
        r for r in files.references_to("res://materials/red.tres") if r.source != "res://materials/tint.gd"]
    before = tree_snapshot(game)
    with pytest.raises(MoveFailed, match="tint.gd"):
        files.move("res://materials/red.tres", "res://materials/crimson.tres")
    same_but_new_uids(before, tree_snapshot(game))
    # a file that was already broken does not block a move it has nothing to do with
    (game / "broken.gd").write_text("extends Node\nfunc f(:\n")
    rep = files.move("res://fx/spark.tscn", "res://fx/sparks/spark.tscn")
    assert rep.verified
    (game / "broken.gd").unlink()
    stock_run(game)      # the rescan after the undo left Godot's caches right


def test_binary_holder_refused(game):
    with gd.open_project(game, godot=GODOT) as project:
        scene = project.load("res://player.tscn")
        project.save(scene, "res://player_copy.scn")
    files = gd.project_files(game, godot=GODOT)
    assert any(r.kind == "binary" and r.source == "res://player_copy.scn"
               for r in files.references_to("res://player.gd"))
    before = tree_snapshot(game)
    with pytest.raises(MoveFailed, match="binary"):
        files.move("res://player.gd", "res://p.gd")
    assert tree_snapshot(game) == before


def test_move_in_session(game):
    with gd.open_project(game, godot=GODOT) as project:
        scene = project.open_scene("res://main.tscn")
        scene.root.add(gd.Node3D(name="Extra"))
        with pytest.raises(UnsavedChanges):
            project.files.move("res://player.tscn", "res://characters/player.tscn")
        scene.save()
        rep = project.files.move("res://player.tscn", "res://characters/player.tscn")
        assert rep.verified
        main = project.load("res://main.tscn").instantiate()   # the restarted session sees the move
        assert main.find("Player").scene_file_path == "res://characters/player.tscn"
        main.free()
    stock_run(game)


def test_paths_in_comments_are_not_references(tmp_path):
    """A commented-out preload of a deleted file is not a missing reference (it would
    otherwise block exports), in scripts, shaders and project.godot."""
    (tmp_path / "project.godot").write_text('config_version=5\n\n[application]\n\n'
                                           '; run/main_scene="res://old_main.tscn"\nrun/main_scene="res://a.gd"\n')
    (tmp_path / "a.gd").write_text('extends Node\n# const OLD := preload("res://gone.tscn")\n'
                                   'const B := preload("res://b.gd")  # was "res://old_b.gd"\n'
                                   'var s := "# not a comment" + "res://missing_in_string.tscn"\n'
                                   '## doc: see "res://gone_doc.tscn"\n')
    (tmp_path / "b.gd").write_text("extends Node\n")
    (tmp_path / "s.gdshader").write_text('shader_type spatial;\n// #include "res://gone.gdshaderinc"\n'
                                         '/* "res://gone2.gdshaderinc" */\n')
    files = gd.project_files(tmp_path)
    missing = sorted(r.target for r in files.missing())
    assert missing == ["res://missing_in_string.tscn"]
    assert files.dependencies("res://a.gd") == ["res://b.gd", "res://missing_in_string.tscn"]


def test_single_quoted_paths_and_moves_keep_other_text(game):
    """GDScript's single-quoted preload('res://...') is a reference (found, reported missing,
    rewritten by a move in its own quote style). A move changes only the moved path's
    literals: comments, longer paths that share a prefix and paths inside other strings stay
    byte for byte, and the game still runs in stock Godot."""
    gd.engine.run_import(GODOT, game, force=True)
    script = game / "player.gd"
    script.write_text(PLAYER.replace('preload("res://fx/spark.tscn")', "preload('res://fx/spark.tscn')")
                      + "# was preload('res://fx/spark.tscn') before\n"
                      + "var note := \"say 'res://fx/spark.tscn' here\"\n"
                      + "var other := 'res://fx/spark.tscn.bak'\n"
                      + "var also := \"res://fx/sparks.tscn\"\n")
    files = gd.project_files(game, godot=GODOT)
    deps = files.dependencies("res://player.gd")
    assert "res://fx/spark.tscn" in deps and "res://fx/spark.tscn.bak" in deps
    before = script.read_text()
    rep = files.move("res://fx/spark.tscn", "res://vfx/spark.tscn")
    assert rep.verified and "res://player.gd" in rep.rewritten
    after = script.read_text()
    assert "preload('res://vfx/spark.tscn')" in after
    assert after == before.replace("preload('res://fx/spark.tscn')\nfunc", "preload('res://vfx/spark.tscn')\nfunc")
    assert [r.target for r in files.missing()] == ["res://fx/spark.tscn.bak", "res://fx/sparks.tscn"]
    stock_run(game)


@pytest.mark.parametrize("kind,quote", [("gd", '"'), ("gd", "'"), ("gd", '"""'), ("gd", "'''"),
                                        (None, '"'), ("cfg", '"'), ("shader", '"')])
@pytest.mark.parametrize("target", ['res://a "b".tscn', "res://it's.tscn", "res://back\\slash.tscn",
                                    "res://ünï/çødé ✓.tscn", "res://mixed \"'\\ é.tscn"])
def test_rewritten_literals_escape_and_round_trip(kind, quote, target):
    """A rewrite writes the new path so that it reads back as that path, in every quote style
    and format, whatever quotes, backslashes or non-ASCII characters it holds; and a second
    move from that escaped literal finds it again."""
    from gdweaver.files import _rewrite, _string_paths
    if kind in (None, "cfg", "shader") and quote != '"':
        pytest.skip("only GDScript has other quote styles")
    text = f"x = preload({quote}res://old.tscn{quote})  # res://old.tscn\ny = {quote}res://old.tscn.bak{quote}\n"
    out, n = _rewrite(text, lambda p: target if p == "res://old.tscn" else None, kind)
    assert n == 1 and out.endswith(f"  # res://old.tscn\ny = {quote}res://old.tscn.bak{quote}\n")
    assert [p for *_, p in _string_paths(out, kind, [])] == [target, "res://old.tscn.bak"]
    back, n = _rewrite(out, lambda p: "res://old.tscn" if p == target else None, kind)
    assert n == 1 and back == text


def test_raw_and_escaped_gdscript_literals():
    """r"..." is read as written; one that cannot hold the new path becomes an ordinary
    literal. An escaped literal (\\u00e9, \\") names the decoded file."""
    from gdweaver.files import _rewrite, _string_paths
    assert [p for *_, p in _string_paths('a = r"res://x\\y.tscn"\nb = "res://\\u00e9\\"q.tscn"', "gd", [])] \
        == ["res://x\\y.tscn", 'res://é"q.tscn']
    move = {"res://a.tscn": "res://b.tscn", "res://c.tscn": 'res://d"e.tscn'}.get
    out, n = _rewrite('p = r"res://a.tscn"\nq = r"res://c.tscn"\nvar r = "rr"\n', move, "gd")
    assert n == 2 and out == 'p = r"res://b.tscn"\nq = "res://d\\"e.tscn"\nvar r = "rr"\n'


def test_moves_to_paths_with_quotes_load_in_godot(game):
    """A move to a folder whose name holds both quote kinds and non-ASCII letters: Godot loads
    every rewritten file (verify=True rolls back otherwise), single- and double-quoted
    preloads included, and the game still runs."""
    gd.engine.run_import(GODOT, game, force=True)
    script = game / "player.gd"
    script.write_text(PLAYER + "const SPARK2 := preload('res://fx/spark.tscn')\n")
    files = gd.project_files(game, godot=GODOT)
    dst = 'res://fx/it\'s "ok" é/spark.tscn'
    rep = files.move("res://fx/spark.tscn", dst)
    assert rep.verified and "res://player.gd" in rep.rewritten
    text = script.read_text()
    assert 'preload("res://fx/it\'s \\"ok\\" é/spark.tscn")' in text
    assert "preload('res://fx/it\\'s \"ok\" é/spark.tscn')" in text
    assert files.missing() == [] and dst in files.dependencies("res://player.gd")
    stock_run(game)
