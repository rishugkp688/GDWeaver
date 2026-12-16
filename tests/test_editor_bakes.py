"""Editor-only bakes: LightmapGI and OccluderInstance3D have no bake method outside the editor,
so editor.bake_lightmaps() / editor.bake_occluders() run their editor plugins. Occluder bakes
run in the headless editor; lightmap bakes need the editor window (GDWEAVER_VISUAL_TESTS=1)."""
from __future__ import annotations

import os
import warnings

import pytest

import gdweaver as gd
from conftest import GODOT, needs_godot
from gdweaver.errors import GDWeaverError
from gdweaver.runtime import GodotWarning

pytestmark = needs_godot
visual_only = pytest.mark.skipif(not os.environ.get("GDWEAVER_VISUAL_TESTS"),
                                 reason="opens a window: set GDWEAVER_VISUAL_TESTS=1 on a machine with a display")


def _room(lightmap: bool = True, occluder: bool = True):
    """A closed 6x3x6 m white room (meshes with UV2) lit by one spot aimed at the floor, and a
    camera looking at the north wall, which the spot does not reach: what it sees there is
    bounced light (from a lightmap) or nothing."""
    root = gd.Node3D(name="Room")
    white = gd.StandardMaterial3D(albedo_color=gd.Color(0.9, 0.9, 0.9))
    for name, size, pos in [("Floor", (6, 0.2, 6), (0, -0.1, 0)), ("Ceiling", (6, 0.2, 6), (0, 3.1, 0)),
                            ("N", (6, 3, 0.2), (0, 1.5, -3.1)), ("S", (6, 3, 0.2), (0, 1.5, 3.1)),
                            ("E", (0.2, 3, 6), (3.1, 1.5, 0)), ("W", (0.2, 3, 6), (-3.1, 1.5, 0))]:
        root.add(gd.MeshInstance3D(name=name, mesh=gd.BoxMesh(size=size, material=white, add_uv2=True),
                                   position=pos))
    spot = root.add(gd.SpotLight3D(name="Spot", position=(0, 2.9, 2), light_energy=12, spot_range=8,
                                   spot_angle=25))
    spot.rotation = (-1.5707, 0, 0)
    env = gd.Environment(background_mode=gd.Environment.BG_COLOR, background_color=gd.Color(0, 0, 0),
                         ambient_light_source=gd.Environment.AMBIENT_SOURCE_COLOR,
                         ambient_light_color=gd.Color(0, 0, 0), ambient_light_energy=0.0)
    root.add(gd.WorldEnvironment(name="Env", environment=env))
    cam = root.add(gd.Camera3D(name="Cam", position=(0, 1.5, 2.5), current=True))
    cam.rotation = (0, 0, 0)
    if lightmap:
        root.add(gd.LightmapGI(name="LM", quality=gd.LightmapGI.BAKE_QUALITY_LOW, bounces=3))
    if occluder:
        root.add(gd.OccluderInstance3D(name="Occ"))
    return root


def _make(path, **kw):
    with gd.open_project(path, create=True, godot=GODOT) as project:
        project.new_scene("res://room.tscn", _room(**kw)).save()
        project.new_scene("res://other.tscn", _room(**kw)).save()


def test_occluder_bake_in_the_headless_editor(tmp_path):
    p = tmp_path / "p"
    _make(p)
    with gd.open_editor(p, godot=GODOT) as editor:
        root = editor.edit_scene("res://room.tscn")
        occ = root.get_node("Occ")
        info = editor.bake_occluders(occ)
        assert info["path"] == "res://room.occ"
        # 6 boxes, 8 corners and 12 triangles each (the bake simplifies nothing that small away)
        assert info["vertices"] >= 6 * 8 and info["triangles"] >= 6 * 12
        assert occ.occluder._path == "res://room.occ"
        assert editor.unsaved()          # the tab is marked unsaved, as after the button
        editor.save_scene()
        # A second bake goes to the same file (the node's own data) without overwrite=True.
        again = editor.bake_occluders(occ)
        assert again["path"] == "res://room.occ" and again["vertices"] == info["vertices"]
        editor.save_scene()
    assert 'path="res://room.occ"' in (p / "room.tscn").read_text()
    assert (p / "room.occ").stat().st_size > 0

    # The baked occluder loads back in a plain session with its geometry.
    with gd.open_project(p, godot=GODOT) as project:
        root = project.load("res://room.tscn").instantiate()
        occ = root.get_node("Occ").occluder
        assert occ.get_class() == "ArrayOccluder3D" and len(occ.vertices) == info["vertices"]
        root.free()


def test_bake_refusals(tmp_path):
    p = tmp_path / "p"
    _make(p)
    (p / "elsewhere.occ").write_bytes(b"user data")
    with gd.open_editor(p, godot=GODOT, discard_unsaved=True) as editor:
        other = editor.edit_scene("res://other.tscn")
        root = editor.edit_scene("res://room.tscn")
        before = {f.name: f.read_bytes() for f in p.iterdir() if f.is_file()}
        # Not the scene of the current tab.
        with pytest.raises(GDWeaverError, match=r"not in the scene of the current tab"):
            editor.bake_occluders(other.get_node("Occ"))
        # Wrong node type, wrong extension, not res://.
        with pytest.raises(GDWeaverError, match=r"not a OccluderInstance3D"):
            editor.bake_occluders(root.get_node("Floor"))
        with pytest.raises(GDWeaverError, match=r"ending in \.occ"):
            editor.bake_occluders(root.get_node("Occ"), "res://x.res")
        with pytest.raises(GDWeaverError, match=r"res:// path"):
            editor.bake_occluders(root.get_node("Occ"), "/tmp/x.occ")
        with pytest.raises(TypeError):
            editor.bake_occluders("Occ")          # type: ignore[arg-type]
        # A file that is not the node's data is never replaced without overwrite=True.
        with pytest.raises(GDWeaverError, match=r"elsewhere\.occ exists .* overwrite=True"):
            editor.bake_occluders(root.get_node("Occ"), "res://elsewhere.occ")
        # Lightmaps need the GPU: the headless editor's Bake button is disabled, and that is said.
        with pytest.raises(GDWeaverError, match=r"cannot bake lightmap here: .*headless=False"):
            editor.bake_lightmaps(root.get_node("LM"))
        after = {f.name: f.read_bytes() for f in p.iterdir() if f.is_file()}
        assert after == before
        assert root.get_node("Occ").occluder is None
        # With overwrite=True the file is replaced by the bake.
        info = editor.bake_occluders(root.get_node("Occ"), "res://elsewhere.occ", overwrite=True)
        assert info["path"] == "res://elsewhere.occ"
    assert (p / "elsewhere.occ").read_bytes() != b"user data"


def test_custom_paths_and_the_editors_own_errors(tmp_path):
    p = tmp_path / "p"
    _make(p, lightmap=False)
    (p / "baked").mkdir()
    with gd.open_editor(p, godot=GODOT, discard_unsaved=True) as editor:
        root = editor.edit_scene("res://room.tscn")
        occ = root.get_node("Occ")
        # The editor's own failure (it cannot write into a missing folder) comes back as its text.
        with pytest.raises(GDWeaverError, match=r"occluder bake failed: Could not save"):
            editor.bake_occluders(occ, "res://missing/room.occ")
        assert occ.occluder is None
        info = editor.bake_occluders(occ, "res://baked/room.occ")
        assert info["path"] == "res://baked/room.occ" and (p / "baked" / "room.occ").exists()
        # With no path the next bake reuses the node's own file, not the scene's default.
        assert editor.bake_occluders(occ)["path"] == "res://baked/room.occ"
        assert not (p / "room.occ").exists()
        # Godot clears the node's occluder before saving and leaves it cleared when the save
        # fails; gdweaver puts the baked one back.
        with pytest.raises(GDWeaverError, match=r"Could not save"):
            editor.bake_occluders(occ, "res://missing/again.occ")
        assert occ.occluder is not None and occ.occluder._path == "res://baked/room.occ"
        assert len(occ.occluder.vertices) == info["vertices"]


def test_the_project_api_has_no_editor_bakes(tmp_path):
    """Outside the editor these bakes cannot run: the helpers exist only on editor sessions."""
    with gd.open_project(tmp_path / "p", create=True, godot=GODOT) as project:
        assert not hasattr(project, "bake_lightmaps") and not hasattr(project, "bake_occluders")


@visual_only
def test_lightmap_bake_lights_the_room(tmp_path):
    p = tmp_path / "p"
    with gd.open_project(p, create=True, godot=GODOT) as project:
        project.new_scene("res://room.tscn", _room(occluder=False)).save()
        project.new_scene("res://dark.tscn", _room(lightmap=False, occluder=False)).save()
    with gd.open_editor(p, godot=GODOT, headless=False, window_size=(1024, 640)) as editor:
        root = editor.edit_scene("res://room.tscn")
        lm = root.get_node("LM")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            info = editor.bake_lightmaps(lm)
        # The Godot --script main-loop bug, if it shows, is one explained warning, not errors.
        for w in caught:
            if issubclass(w.category, GodotWarning):
                assert "succeeded (checked)" in str(w.message), w.message
        assert info["path"] == "res://room.lmbake"
        assert info["users"] == 6 and info["textures"] >= 1 and info["ms"] > 0
        assert lm.light_data._path == "res://room.lmbake"
        editor.save_scene()
    assert 'path="res://room.lmbake"' in (p / "room.tscn").read_text()
    assert (p / "room.lmbake").stat().st_size > 1000 and (p / "room.exr").exists()

    # A new session: the north wall, which the spot never reaches, now shows baked bounce light.
    with gd.open_project(p, godot=GODOT, render=True) as project:
        means = {}
        with project.renderer(size=(160, 90)) as r:
            for name in ("room", "dark"):
                r.load(f"res://{name}.tscn")
                r.use_camera("Cam")
                means[name] = float(r.capture()[10:50, 30:130].mean())
        assert means["room"] > means["dark"] + 8, means


@visual_only
def test_a_lightmap_bake_without_uv2_reports_the_editors_reason(tmp_path):
    p = tmp_path / "p"
    with gd.open_project(p, create=True, godot=GODOT) as project:
        root = _room(occluder=False)
        for m in root.find_all(gd.MeshInstance3D):
            m.mesh.add_uv2 = False
        project.new_scene("res://room.tscn", root).save()
    with gd.open_editor(p, godot=GODOT, headless=False, discard_unsaved=True) as editor:
        root = editor.edit_scene("res://room.tscn")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", GodotWarning)
            with pytest.raises(GDWeaverError, match=r"lightmap bake failed: No meshes with lightmapping support"):
                editor.bake_lightmaps(root.get_node("LM"))
        assert root.get_node("LM").light_data is None
    assert not (p / "room.lmbake").exists()
