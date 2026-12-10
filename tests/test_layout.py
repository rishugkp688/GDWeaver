"""Control layout modes against the real Godot binary.

Godot reads Control.layout_mode back from the parent, not from what was set: 3 (uncontrolled)
with no parent Control, 2 under a Container, otherwise the stored mode (Control::_get_layout_mode).
These tests pin down what that means for authoring:

- set_anchors_preset() on a Control with no parent Control (scene root, under a CanvasLayer,
  Node2D, Node3D or SubViewport, or not yet added) gives no warning, and the stored Anchors mode is
  kept for when the node is later put under a Control;
- children of Containers need no layout_mode from the author: Godot saves 2 for them;
- the real editor re-saves every case unchanged, and the stock game lays them out;
- warnings that point at real mistakes are still given.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import warnings

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot
from godot_sdk.runtime import GodotWarning

pytestmark = needs_godot

P = gd.Control
SCENES = ["hud.tscn", "menu.tscn", "world.tscn", "card.tscn", "deck.tscn"]


def _build(project) -> None:
    """Every parent context, with presets applied before and after parenting. Any GodotWarning
    raised while building fails the test."""
    # A Control scene root with nested controls and containers.
    menu = gd.Control(name="Menu")
    menu.set_anchors_preset(P.PRESET_FULL_RECT)
    menu.add(gd.Control(name="Plain"))                               # Position mode, no preset
    after = menu.add(gd.Control(name="PresetAfterAdd"))
    after.set_anchors_preset(P.PRESET_CENTER)
    before = gd.Control(name="PresetBeforeAdd")
    before.set_anchors_preset(P.PRESET_BOTTOM_RIGHT)
    menu.add(before)
    top_left = menu.add(gd.Control(name="TopLeft"))
    top_left.set_anchors_preset(P.PRESET_TOP_LEFT)
    box = menu.add(gd.VBoxContainer(name="Box"))
    box.set_anchors_preset(P.PRESET_CENTER)
    box.add(gd.Label(name="Title", text="TITLE"))
    early = gd.Button(name="Play", text="Play")                     # configured before adding
    early.custom_minimum_size = gd.Vector2(200, 40)
    box.add(early)
    row = box.add(gd.HBoxContainer(name="Row"))
    row.add(gd.Button(name="Left", text="<"))
    row.add(gd.Button(name="Right", text=">"))
    margin = box.add(gd.MarginContainer(name="Margin"))
    margin.add(gd.ColorRect(name="Swatch", custom_minimum_size=gd.Vector2(50, 20)))
    grid = box.add(gd.GridContainer(name="Grid", columns=2))
    for i in range(4):
        grid.add(gd.Label(name=f"Cell{i}", text=str(i)))
    panel = box.add(gd.PanelContainer(name="Panel"))
    panel.add(gd.Label(name="Inside", text="inside"))
    project.new_scene("res://menu.tscn", menu).save()

    # Controls straight under a CanvasLayer (the case from the HOLLOW CREEK review).
    hud = gd.CanvasLayer(name="HUD")
    bar = hud.add(gd.Control(name="TopBar"))
    bar.set_anchors_and_offsets_preset(P.PRESET_CENTER_TOP)
    full = gd.Control(name="Full")
    full.set_anchors_preset(P.PRESET_FULL_RECT)
    hud.add(full)
    hud.add(gd.Label(name="Loose", text="loose"))
    # Control subclasses straight under the CanvasLayer: their layout_mode equals the class
    # default, so Godot does not write it (the editor writes the same file).
    frame = hud.add(gd.MarginContainer(name="Frame"))
    frame.set_anchors_preset(P.PRESET_FULL_RECT)
    frame.add(gd.Label(name="Corner", text="corner", size_flags_vertical=gd.Control.SIZE_SHRINK_END))
    tint = gd.ColorRect(name="Tint", color=gd.Color(0, 0, 0, 0.2))
    tint.set_anchors_and_offsets_preset(P.PRESET_BOTTOM_WIDE)
    hud.add(tint)
    centre = full.add(gd.CenterContainer(name="Centre"))
    centre.set_anchors_preset(P.PRESET_FULL_RECT)
    centre.add(gd.Label(name="Big", text="BIG"))
    project.new_scene("res://hud.tscn", hud).save()

    # Controls under non-Control nodes.
    world = gd.Node3D(name="World")
    w = world.add(gd.Control(name="Under3D"))
    w.set_anchors_preset(P.PRESET_FULL_RECT)
    n2 = world.add(gd.Node2D(name="Flat"))
    f = n2.add(gd.Control(name="Under2D"))
    f.set_anchors_preset(P.PRESET_CENTER)
    sv = world.add(gd.SubViewport(name="View"))
    s = sv.add(gd.Control(name="UnderViewport"))
    s.set_anchors_preset(P.PRESET_FULL_RECT)
    project.new_scene("res://world.tscn", world).save()

    # A UI sub-scene (root preset FULL_RECT, saved as mode 3) instanced into a Container.
    card = gd.PanelContainer(name="Card")
    card.set_anchors_preset(P.PRESET_FULL_RECT)
    card.add(gd.Label(name="Name", text="card"))
    project.new_scene("res://card.tscn", card).save()
    deck = gd.Control(name="Deck")
    deck.set_anchors_preset(P.PRESET_FULL_RECT)
    cards = deck.add(gd.HBoxContainer(name="Cards"))
    cards.set_anchors_preset(P.PRESET_CENTER)
    packed = project.load("res://card.tscn", gd.PackedScene)
    for i in range(3):
        cards.add(packed.instantiate(), name=f"Card{i}")
    loose = deck.add(packed.instantiate(), name="LooseCard")          # under a plain Control
    loose.set_anchors_preset(P.PRESET_CENTER)
    project.new_scene("res://deck.tscn", deck).save()
    project.settings["application/run/main_scene"] = "res://hud.tscn"


@pytest.fixture(scope="module")
def ui_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("layout") / "ui"
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)
        with gd.open_project(d, create=True, godot=GODOT) as project:
            _build(project)
    return d


def _node_block(text: str, name: str) -> str:
    m = re.search(r'^\[node name="' + re.escape(name) + r'"[^\n]*\]\n(.*?)(?=^\[|\Z)', text, re.M | re.S)
    assert m, f"no node {name}"
    return m.group(1)


def _mode(text: str, name: str) -> int | None:
    m = re.search(r"^layout_mode = (\d+)$", _node_block(text, name), re.M)
    return int(m.group(1)) if m else None


def test_no_warnings_while_building(ui_dir):
    # The fixture turns GodotWarning into an error; getting here means none was raised.
    assert all((ui_dir / s).exists() for s in SCENES)


def test_saved_layout_modes(ui_dir):
    menu = (ui_dir / "menu.tscn").read_text()
    assert _mode(menu, "Menu") == 3                       # scene root: no parent Control
    assert _mode(menu, "Plain") is None                   # Position mode is the default
    for n in ("PresetAfterAdd", "PresetBeforeAdd", "TopLeft", "Box"):
        assert _mode(menu, n) == 1, n                     # Anchors, kept even when set before add
    for n in ("Title", "Play", "Row", "Left", "Right", "Margin", "Swatch", "Grid", "Cell0", "Cell3",
              "Panel", "Inside"):
        assert _mode(menu, n) == 2, n                     # container children: 2, never set by hand
    hud = (ui_dir / "hud.tscn").read_text()
    for n in ("TopBar", "Full"):
        assert _mode(hud, n) == 3, n                      # under a CanvasLayer
    assert _mode(hud, "Loose") is None
    assert _mode(hud, "Centre") == 1 and _mode(hud, "Big") == 2
    assert "anchors_preset = 5" in _node_block(hud, "TopBar")
    for n, preset in (("Frame", 15), ("Tint", 12)):
        assert _mode(hud, n) is None, n                   # equals the subclass default: not written
        assert f"anchors_preset = {preset}" in _node_block(hud, n)
    assert _mode(hud, "Corner") == 2
    world = (ui_dir / "world.tscn").read_text()
    for n in ("Under3D", "Under2D", "UnderViewport"):
        assert _mode(world, n) == 3, n
    assert _mode((ui_dir / "card.tscn").read_text(), "Card") is None   # subclass root: default 3
    deck = (ui_dir / "deck.tscn").read_text()
    for i in range(3):
        assert _mode(deck, f"Card{i}") == 2               # instance override inside a Container
    assert _mode(deck, "LooseCard") == 1


def _editor_resave(src, dst, scenes):
    from test_acceptance import RESAVE_PLUGIN
    shutil.copytree(src, dst)
    plug = dst / "addons" / "sdk_resave"
    plug.mkdir(parents=True)
    (plug / "plugin.cfg").write_text('[plugin]\nname="sdk_resave"\ndescription=""\nauthor=""\n'
                                     'version="1"\nscript="plugin.gd"\n')
    (plug / "plugin.gd").write_text(RESAVE_PLUGIN)
    with open(dst / "project.godot", "a") as f:
        f.write('\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/sdk_resave/plugin.cfg")\n')
    subprocess.run([GODOT, "--headless", "--editor", "--path", str(dst), "--import"], capture_output=True, timeout=300)
    before = {n: (dst / n).read_text() for n in scenes}
    r = subprocess.run([GODOT, "--headless", "--editor", "--path", str(dst)], capture_output=True, text=True,
                       timeout=300, env=dict(os.environ, SDK_RESAVE_SCENES=",".join("res://" + n for n in scenes)))
    return before, r.stdout + r.stderr


def test_editor_resaves_unchanged(ui_dir, tmp_path):
    """The real editor re-derives layout_mode for every node when it saves: any value the SDK
    left out or got wrong would show up here."""
    from test_acceptance import _strip_uids
    copy = tmp_path / "resave"
    before, log = _editor_resave(ui_dir, copy, SCENES)
    for n in SCENES:
        assert f"SDK_RESAVED res://{n} OK" in log, log
        assert _strip_uids((copy / n).read_text()) == _strip_uids(before[n]), n


def test_stock_game_runs(ui_dir):
    for scene in ("res://hud.tscn", "res://menu.tscn", "res://deck.tscn", "res://world.tscn"):
        r = gd.run_project(ui_dir, scene, frames=10, godot=GODOT)
        assert r.ok, (scene, r.output)


@pytest.fixture
def project(ui_dir, tmp_path):
    d = tmp_path / "play"
    shutil.copytree(ui_dir, d)
    with gd.open_project(d, godot=GODOT) as p:
        yield p


def test_layout_at_runtime(project):
    """The saved modes lay out as intended in a running game."""
    s = project.session
    with project.play("res://hud.tscn") as game:
        game.advance(3)
        vp = s.call(game.scene, "get_viewport")
        size = s.call(vp, "get_visible_rect").size
        full = game.find("Full")
        assert s.call(full, "get_rect").size == size      # FULL_RECT under a CanvasLayer fills the screen
        bar = game.find("TopBar")
        assert abs(bar.position.x + bar.size.x / 2 - size.x / 2) <= 1 and bar.position.y == 0
        frame = game.find("Frame")
        assert s.call(frame, "get_rect").size == size     # subclass under a CanvasLayer still fills it
        corner = s.call(game.find("Corner"), "get_global_rect")
        assert corner.position.y + corner.size.y == size.y
        tint = game.find("Tint")
        assert tint.size.x == size.x and tint.position.y + tint.size.y == size.y
        big = game.find("Big")
        r = s.call(big, "get_global_rect")
        assert abs(r.position.x + r.size.x / 2 - size.x / 2) <= 1     # centred by the CenterContainer
    with project.play("res://menu.tscn") as game:
        game.advance(3)
        ys = [game.find(n).position.y for n in ("Title", "Play", "Row", "Margin", "Grid", "Panel")]
        assert ys == sorted(ys) and len(set(ys)) == len(ys)            # stacked by the VBoxContainer
        assert game.find("Play").size.x >= 200
        assert game.find("Right").position.x > game.find("Left").position.x
    with project.play("res://deck.tscn") as game:
        game.advance(3)
        xs = [game.find(f"Card{i}").position.x for i in range(3)]
        assert xs == sorted(xs) and len(set(xs)) == 3


def test_reparenting_keeps_stored_anchor_mode(project):
    s = project.session
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)
        hud = gd.CanvasLayer(name="H")
        c = hud.add(gd.Control(name="C"))
        c.set_anchors_preset(P.PRESET_CENTER)
        assert c.layout_mode == 3                         # reported from the parent
        holder = gd.Control(name="Holder")
        s.call(hud, "remove_child", c)
        holder.add(c)
        assert c.layout_mode == 1                         # the stored Anchors mode
        box = holder.add(gd.VBoxContainer(name="Box"))
        s.call(holder, "remove_child", c)
        box.add(c)
        assert c.layout_mode == 2
        hud.free()
        holder.free()


def test_editing_an_opened_ui_scene(project):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)
        scene = project.open_scene("res://menu.tscn")
        box = scene.root.find("Box")
        box.add(gd.Label(name="Added", text="new"))
        extra = gd.Control(name="Extra")
        extra.set_anchors_preset(P.PRESET_BOTTOM_LEFT)
        scene.root.add(extra)
        scene.save()
    text = project.abspath("res://menu.tscn").read_text()
    assert _mode(text, "Added") == 2 and _mode(text, "Extra") == 1


def test_real_mistakes_still_warn(project):
    box = gd.VBoxContainer(name="Box")
    child = box.add(gd.Label(name="L", text="x"))
    with pytest.warns(GodotWarning, match="inside the VBoxContainer Box.*always 2"):
        child.set_anchors_preset(P.PRESET_CENTER)
    with pytest.warns(GodotWarning, match="inside the VBoxContainer Box"):
        child.layout_mode = 1
    loose = gd.Control(name="Loose")
    with pytest.warns(GodotWarning, match=r"2 \(Container\) only applies under a Container"):
        loose.layout_mode = 2
    parent = gd.Control(name="Parent")
    anchored = parent.add(gd.Control(name="Anchored"))
    anchored.set_anchors_preset(P.PRESET_CENTER)
    with warnings.catch_warnings():
        warnings.simplefilter("error", GodotWarning)
        anchored.layout_mode = 0                          # Position mode: Godot resets the anchors
        assert anchored.layout_mode == 0 and anchored.anchors_preset == 0
        assert anchored.anchor_right == 0.0
        child.layout_mode = 2                             # matches what the Container gives
        gd.Control(name="Free").layout_mode = 1           # stored for later: no warning
    for n in (box, loose, parent):
        n.free()
