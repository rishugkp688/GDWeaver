"""Animation lab: animations authored from Python, checked for what they do in the engine.

An AnimationPlayer whose play() returns without an error proves nothing. Each test here makes
the engine move something and checks where it ended up: values against the keys, method tracks
against the calls the script received, skeleton bones against the 3D tracks, blend nodes against
the mixed value, and root motion against the distance the track covers. The scene is saved,
loaded back and played; the last test runs it in stock Godot without the SDK.

Headless idle frames run at real-time delta, so every mixer and tween here uses the physics
callback and the tests advance whole physics ticks (60 per second)."""
from __future__ import annotations

import json
import re

import pytest

import godot_sdk as gd
from conftest import GODOT, needs_godot

pytestmark = needs_godot

A = gd.Animation
TICK = 1.0 / 60.0
PHYSICS = gd.AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_PHYSICS

# Records the method-track calls and, in the stock game, prints what the animation did.
ROOT = '''extends Node3D
var hits := []
var finished := []
var ticks := 0

func hit(n, tag) -> void:
	hits.append([n, tag, snappedf($AP.current_animation_position, 0.001)])

func _ready() -> void:
	$AP.animation_finished.connect(func(n): finished.append(str(n)))

func _physics_process(_delta: float) -> void:
	if not OS.get_cmdline_user_args().has("--report"):
		return
	ticks += 1
	if ticks in [30, 60, 90]:
		print("SAMPLE tick=%d x=%.4f visible=%s spine=%.4f" % [ticks, $Box.position.x, $Box.visible,
			$Skel.get_bone_pose_position(1).y])
	if ticks == 150:
		print("HITS ", JSON.stringify(hits))
		print("FINISHED ", JSON.stringify(finished))
'''


def _value(name: str, path: str, keys: list, length: float = 1.0, loop: int = 0) -> gd.Animation:
    a = A(length=length, loop_mode=loop)
    t = a.add_track(A.TYPE_VALUE)
    a.track_set_path(t, gd.NodePath(path))
    for time, v in keys:
        a.track_insert_key(t, time, v)
    return a


def _move() -> gd.Animation:
    """2 s: Box slides x 0 -> 4 (linear), hides at 1 s (discrete), spins on a bezier curve,
    the spine bone rises, the hip bone turns and grows, and two method keys call hit()."""
    a = A(length=2.0)
    t = a.add_track(A.TYPE_VALUE)
    a.track_set_path(t, gd.NodePath("Box:position"))
    a.track_insert_key(t, 0.0, gd.Vector3(0, 0, 0))
    a.track_insert_key(t, 2.0, gd.Vector3(4, 0, 0))
    t = a.add_track(A.TYPE_VALUE)
    a.track_set_path(t, gd.NodePath("Box:visible"))
    a.value_track_set_update_mode(t, A.UPDATE_DISCRETE)
    a.track_insert_key(t, 0.0, True)
    a.track_insert_key(t, 1.0, False)
    t = a.add_track(A.TYPE_VALUE)
    a.track_set_path(t, gd.NodePath("Box:scale"))
    a.track_set_interpolation_type(t, A.INTERPOLATION_CUBIC)
    for time, k in [(0.0, 1.0), (0.7, 2.5), (1.4, 0.5), (2.0, 1.0)]:
        a.track_insert_key(t, time, gd.Vector3(k, k, k))
    t = a.add_track(A.TYPE_BEZIER)
    a.track_set_path(t, gd.NodePath("Box:rotation:y"))
    a.bezier_track_insert_key(t, 0.0, 0.0, gd.Vector2(-0.1, 0), gd.Vector2(0.5, 2.0))
    a.bezier_track_insert_key(t, 2.0, 1.0, gd.Vector2(-0.5, -1.0), gd.Vector2(0.1, 0))
    t = a.add_track(A.TYPE_POSITION_3D)
    a.track_set_path(t, gd.NodePath("Skel:spine"))
    a.position_track_insert_key(t, 0.0, gd.Vector3(0, 1, 0))
    a.position_track_insert_key(t, 2.0, gd.Vector3(0, 3, 0))
    t = a.add_track(A.TYPE_ROTATION_3D)
    a.track_set_path(t, gd.NodePath("Skel:hip"))
    a.rotation_track_insert_key(t, 0.0, gd.Quaternion())
    a.rotation_track_insert_key(t, 2.0, gd.Quaternion(gd.Vector3(0, 1, 0), 1.2))
    t = a.add_track(A.TYPE_SCALE_3D)
    a.track_set_path(t, gd.NodePath("Skel:hip"))
    a.scale_track_insert_key(t, 0.0, gd.Vector3(1, 1, 1))
    a.scale_track_insert_key(t, 2.0, gd.Vector3(2, 1, 1))
    t = a.add_track(A.TYPE_METHOD)
    a.track_set_path(t, gd.NodePath("."))
    a.track_insert_key(t, 0.5, {"method": gd.StringName("hit"), "args": [1, "a"]})
    a.track_insert_key(t, 1.5, {"method": gd.StringName("hit"), "args": [2, "b"]})
    return a


def _walk() -> gd.Animation:
    a = A(length=1.0)
    t = a.add_track(A.TYPE_POSITION_3D)
    a.track_set_path(t, gd.NodePath("Skel:root"))
    a.position_track_insert_key(t, 0.0, gd.Vector3(0, 0, 0))
    a.position_track_insert_key(t, 1.0, gd.Vector3(0, 0, 3))
    return a


def _build(project) -> None:
    root = gd.Node3D(name="Root")
    root.script = project.scripts.create("res://root.gd", ROOT)
    root.add(gd.Node3D(name="Box"))
    root.add(gd.Node3D(name="Box2"))
    skel = root.add(gd.Skeleton3D(name="Skel"))
    for name, parent, rest in [("root", -1, (0, 0, 0)), ("spine", 0, (0, 1, 0)), ("hip", 0, (0, 0.5, 0))]:
        i = skel.add_bone(name)
        skel.set_bone_parent(i, parent)
        skel.set_bone_rest(i, gd.Transform3D(gd.Basis(), gd.Vector3(*rest)))
        skel.set_bone_pose_position(i, gd.Vector3(*rest))
    skel.add(gd.BoneAttachment3D(name="Hand", bone_name="spine"))

    lib = gd.AnimationLibrary()
    lib.add_animation("move", _move())
    lib.add_animation("walk", _walk())
    lib.add_animation("ten", _value("ten", "Box2:position:x", [(0, 10.0), (1, 10.0)]))
    lib.add_animation("twenty", _value("twenty", "Box2:position:x", [(0, 20.0), (1, 20.0)]))
    lib.add_animation("loop", _value("loop", "Box2:position:y", [(0, 0.0), (1, 1.0)], loop=A.LOOP_LINEAR))
    lib.add_animation("pingpong", _value("pingpong", "Box2:position:z", [(0, 0.0), (1, 1.0)],
                                         loop=A.LOOP_PINGPONG))
    ap = root.add(gd.AnimationPlayer(name="AP", callback_mode_process=PHYSICS, autoplay="move"))
    ap.add_animation_library("", lib)

    # A 1D blend space between "ten" and "twenty".
    bs = gd.AnimationNodeBlendSpace1D()
    bs.add_blend_point(gd.AnimationNodeAnimation(animation="ten"), 0.0)
    bs.add_blend_point(gd.AnimationNodeAnimation(animation="twenty"), 1.0)
    space = root.add(gd.AnimationTree(name="Space", tree_root=bs, anim_player=gd.NodePath("../AP"),
                                      active=False, callback_mode_process=PHYSICS))
    project.session.set(space, "parameters/blend_position", 0.25)
    # A blend tree: Blend2 of the same two.
    bt = gd.AnimationNodeBlendTree()
    bt.add_node("a", gd.AnimationNodeAnimation(animation="ten"))
    bt.add_node("b", gd.AnimationNodeAnimation(animation="twenty"))
    bt.add_node("mix", gd.AnimationNodeBlend2())
    bt.connect_node("mix", 0, "a")
    bt.connect_node("mix", 1, "b")
    bt.connect_node("output", 0, "mix")
    mix = root.add(gd.AnimationTree(name="Mix", tree_root=bt, anim_player=gd.NodePath("../AP"),
                                    active=False, callback_mode_process=PHYSICS))
    project.session.set(mix, "parameters/mix/blend_amount", 0.5)
    # A state machine: Start -> ten automatically, ten -> twenty on travel().
    sm = gd.AnimationNodeStateMachine()
    sm.add_node("ten", gd.AnimationNodeAnimation(animation="ten"))
    sm.add_node("twenty", gd.AnimationNodeAnimation(animation="twenty"))
    T = gd.AnimationNodeStateMachineTransition
    sm.add_transition("Start", "ten", T(advance_mode=T.ADVANCE_MODE_AUTO))
    sm.add_transition("ten", "twenty", T(xfade_time=0.0))
    root.add(gd.AnimationTree(name="States", tree_root=sm, anim_player=gd.NodePath("../AP"),
                              active=False, callback_mode_process=PHYSICS))
    # Root motion: the walk's root-bone track is extracted, not applied.
    root.add(gd.AnimationTree(name="Walker", tree_root=gd.AnimationNodeAnimation(animation="walk"),
                              anim_player=gd.NodePath("../AP"), active=False, callback_mode_process=PHYSICS,
                              root_motion_track=gd.NodePath("Skel:root")))
    project.new_scene("res://anim.tscn", root).save()


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    with gd.open_project(tmp_path_factory.mktemp("anim") / "game", create=True, godot=GODOT) as p:
        _build(p)
        yield p


def _close(a, b, tol: float = 1e-4) -> bool:
    if isinstance(a, (int, float)):
        return abs(a - b) <= tol * max(1.0, abs(b))
    return all(abs(x - y) <= tol * max(1.0, abs(y)) for x, y in zip(a, b))


def _play(game, name: str, paused: bool = False):
    """Play `name` on the AnimationPlayer with the trees off. paused: for seek() tests, so no
    frame between a seek and the reads that follow moves the animation on."""
    ap = game.find("AP")
    for t in ["Space", "Mix", "States", "Walker"]:
        game.find(t).active = False
    ap.stop()
    ap.play(name)
    if paused:
        ap.pause()
    return ap


def test_tracks_survive_save_and_load(project):
    s = project.session
    scene = s.load("res://anim.tscn", fresh=True)
    root = scene.instantiate()
    ap = root.find("AP")
    assert sorted(ap.get_animation_list()) == ["loop", "move", "pingpong", "ten", "twenty", "walk"]
    assert ap.autoplay == "move" and ap.callback_mode_process == PHYSICS
    move = ap.get_animation("move")
    want = [(A.TYPE_VALUE, "Box:position"), (A.TYPE_VALUE, "Box:visible"), (A.TYPE_VALUE, "Box:scale"),
            (A.TYPE_BEZIER, "Box:rotation:y"), (A.TYPE_POSITION_3D, "Skel:spine"),
            (A.TYPE_ROTATION_3D, "Skel:hip"), (A.TYPE_SCALE_3D, "Skel:hip"), (A.TYPE_METHOD, ".")]
    assert [(move.track_get_type(i), str(move.track_get_path(i))) for i in range(move.get_track_count())] == want
    assert move.length == 2.0
    assert move.value_track_get_update_mode(1) == A.UPDATE_DISCRETE
    assert move.track_get_interpolation_type(2) == A.INTERPOLATION_CUBIC
    assert [move.track_get_key_time(2, k) for k in range(4)] == pytest.approx([0.0, 0.7, 1.4, 2.0])
    assert move.track_get_key_value(0, 1) == gd.Vector3(4, 0, 0)
    assert move.method_track_get_name(7, 1) == "hit" and list(move.method_track_get_params(7, 1)) == [2, "b"]
    assert _close(move.bezier_track_get_key_out_handle(3, 0), (0.5, 2.0))
    assert ap.get_animation("loop").loop_mode == A.LOOP_LINEAR
    assert ap.get_animation("pingpong").loop_mode == A.LOOP_PINGPONG
    skel = root.find("Skel")
    assert [skel.get_bone_name(i) for i in range(skel.get_bone_count())] == ["root", "spine", "hip"]
    assert [skel.get_bone_parent(i) for i in range(3)] == [-1, 0, 0]
    assert skel.get_bone_rest(1).origin == gd.Vector3(0, 1, 0)
    assert s.get(root.find("Space"), "parameters/blend_position") == 0.25
    assert s.get(root.find("Mix"), "parameters/mix/blend_amount") == 0.5
    assert str(root.find("Walker").root_motion_track) == "Skel:root"
    root.free()


def test_seek_applies_every_track_type(project):
    """At each time, every animated property equals what the track itself interpolates."""
    with project.play("res://anim.tscn") as game:
        ap = _play(game, "move", paused=True)
        move = ap.get_animation("move")
        box, skel = game.find("Box"), game.find("Skel")
        for t in [0.0, 0.3, 0.5, 0.99, 1.0, 1.37, 1.8, 2.0]:
            ap.seek(t, True)
            assert _close(box.position, move.value_track_interpolate(0, t)), t
            assert _close(box.position, (2 * t, 0, 0)), t                  # linear keys 0 -> 4 over 2 s
            assert box.visible == (t < 1.0), t                             # discrete key at 1 s
            assert _close(box.scale, move.value_track_interpolate(2, t)), t
            assert _close(box.rotation.y, move.bezier_track_interpolate(3, t)), t
            assert _close(skel.get_bone_pose_position(1), move.position_track_interpolate(4, t)), t
            assert _close(skel.get_bone_pose_rotation(2), move.rotation_track_interpolate(5, t)), t
            assert _close(skel.get_bone_pose_scale(2), move.scale_track_interpolate(6, t)), t
        # The cubic and bezier tracks really curve: they are not the straight line between keys.
        ap.seek(0.35, True)
        assert abs(box.scale.x - 1.75) > 0.02                              # linear: halfway 1 -> 2.5
        assert abs(box.rotation.y - 0.35 / 2) > 0.05
        # The quaternion key is the axis-angle rotation: halfway is half the angle.
        ap.seek(1.0, True)
        assert _close(skel.get_bone_pose_rotation(2), gd.Quaternion(gd.Vector3(0, 1, 0), 0.6))


def test_bone_attachment_follows_the_bone(project):
    with project.play("res://anim.tscn") as game:
        ap = _play(game, "move", paused=True)
        skel, hand = game.find("Skel"), game.find("Hand")
        for t in [0.0, 1.0, 2.0]:
            ap.seek(t, True)
            game.advance(2, physics=True)                                  # the attachment updates on the next frame
            bone = skel.global_transform * skel.get_bone_global_pose(1)
            assert _close(hand.global_position, bone.origin), t
            assert _close(hand.global_position, (0, 1 + t, 0)), t


def test_playback_in_time_calls_methods_and_finishes(project):
    with project.play("res://anim.tscn") as game:
        root = game.scene
        root.vars.hits = []
        root.vars.finished = []
        ap = _play(game, "move")
        # Godot fact: the first tick after play() applies time 0 and does not advance, so
        # after n ticks the animation is at (n - 1) ticks.
        game.advance(61, physics=True)
        assert _close(ap.current_animation_position, 1.0, 1e-6)
        assert _close(game.find("Box").position.x, 2.0, 1e-5)
        assert not game.find("Box").visible
        game.advance(70, physics=True)
        hits = [list(h) for h in root.vars.hits]
        assert [h[:2] for h in hits] == [[1, "a"], [2, "b"]]               # once each, in order
        assert _close(hits[0][2], 0.5, 0.02) and _close(hits[1][2], 1.5, 0.02)
        assert list(root.vars.finished) == ["move"]
        assert not ap.is_playing() and _close(game.find("Box").position.x, 4.0)


def test_loop_modes(project):
    with project.play("res://anim.tscn") as game:
        box2 = game.find("Box2")
        ap = _play(game, "loop")
        game.advance(76, physics=True)                                     # 1.25 s (see above)
        assert _close(ap.current_animation_position, 0.25, 1e-6)           # wrapped
        assert _close(box2.position.y, 0.25, 1e-5) and ap.is_playing()
        ap = _play(game, "pingpong")
        game.advance(76, physics=True)
        assert _close(ap.current_animation_position, 0.75, 1e-6)           # on the way back
        assert _close(box2.position.z, 0.75, 1e-5) and ap.is_playing()


def test_blend_space_and_blend2_mix_values(project):
    s = project.session
    with project.play("res://anim.tscn") as game:
        _play(game, "ten").stop()
        box2 = game.find("Box2")
        space = game.find("Space")
        space.active = True
        for pos, x in [(0.25, 12.5), (0.0, 10.0), (1.0, 20.0), (0.6, 16.0)]:
            s.set(space, "parameters/blend_position", pos)
            game.advance(2, physics=True)
            assert _close(box2.position.x, x), pos
        space.active = False
        mix = game.find("Mix")
        mix.active = True
        game.advance(2, physics=True)
        assert _close(box2.position.x, 15.0)                               # saved blend_amount 0.5
        s.set(mix, "parameters/mix/blend_amount", 0.9)
        game.advance(2, physics=True)
        assert _close(box2.position.x, 19.0)


def test_state_machine_travel(project):
    s = project.session
    with project.play("res://anim.tscn") as game:
        _play(game, "ten").stop()
        states = game.find("States")
        states.active = True
        game.advance(3, physics=True)
        playback = s.get(states, "parameters/playback")
        assert playback.get_current_node() == "ten"                        # auto transition from Start
        assert _close(game.find("Box2").position.x, 10.0)
        playback.travel("twenty")
        game.advance(3, physics=True)
        assert playback.get_current_node() == "twenty"
        assert _close(game.find("Box2").position.x, 20.0)
        assert list(playback.get_travel_path()) == []


def test_root_motion_is_extracted(project):
    """Over the 1 s walk the root-motion deltas add up to the track's 3 m, and the root bone
    itself stays at its rest position (the motion is handed to the game, not applied)."""
    with project.play("res://anim.tscn") as game:
        _play(game, "ten").stop()
        walker = game.find("Walker")
        walker.active = True
        total = gd.Vector3()
        for _ in range(70):
            game.advance(1, physics=True)
            total = total + walker.get_root_motion_position()
        assert _close(total, (0, 0, 3.0), 1e-3)
        assert _close(game.find("Skel").get_bone_pose_position(0), (0, 0, 0))


def test_tween_sequence(project):
    s = project.session
    T = gd.Tween
    # Tween.interpolate_value is the easing function: linear is start + change * t / duration.
    assert _close(s.call_static("Tween", "interpolate_value", 2.0, 6.0, 0.25, 1.0, T.TRANS_LINEAR, T.EASE_IN), 3.5)
    with project.play("res://anim.tscn") as game:
        _play(game, "ten").stop()
        box2 = game.find("Box2")
        box2.position = gd.Vector3()
        tween = s.call(project.tree, "create_tween")
        tween.set_process_mode(T.TWEEN_PROCESS_PHYSICS)
        tween.tween_property(box2, "position:z", 5.0, 0.5).set_trans(T.TRANS_LINEAR)
        tween.tween_property(box2, "position:x", 2.0, 0.5).set_trans(T.TRANS_SINE).set_ease(T.EASE_IN_OUT)
        game.advance(15, physics=True)                                     # 0.25 s
        assert _close(box2.position.z, 2.5, 1e-3) and box2.position.x == 0
        game.advance(30, physics=True)                                     # 0.75 s
        assert box2.position.z == 5.0
        assert _close(box2.position.x, s.call_static("Tween", "interpolate_value", 0.0, 2.0, 0.25, 0.5,
                                                    T.TRANS_SINE, T.EASE_IN_OUT), 1e-3)
        game.wait_for(tween, "finished")
        assert box2.position.x == 2.0 and not tween.is_running()


def test_playing_while_authoring_is_saved(project):
    """Godot fact: an AnimationPlayer outside a tree applies tracks on seek(update=True), and
    stop() does not put the values back, so whatever the animation set is saved with the scene.
    (The editor avoids this with a RESET animation and reset_on_save; outside the editor
    nothing does.)"""
    s = project.session
    root = gd.Node3D(name="Root")
    box = root.add(gd.Node3D(name="Box"))
    ap = root.add(gd.AnimationPlayer(name="AP"))
    lib = gd.AnimationLibrary()
    lib.add_animation("ten", _value("ten", "Box:position:x", [(0, 10.0), (1, 10.0)]))
    ap.add_animation_library("", lib)
    ap.play("ten")
    ap.seek(0.5, True)
    ap.stop()
    assert not s.call(root, "is_inside_tree") and box.position.x == 10.0
    project.new_scene("res://leak.tscn", root).save()
    saved = s.load("res://leak.tscn", fresh=True).instantiate()
    assert saved.find("Box").position.x == 10.0
    saved.free()


def test_stock_game_plays_the_animation(project):
    """The saved scene in stock Godot: autoplay starts "move", values follow the keys, the
    method keys fire once each, and animation_finished arrives."""
    r = project.run("res://anim.tscn", frames=200, user_args=["--report"], extra_args=["--fixed-fps", "60"])
    assert r.ok, r.output
    samples = {int(m[0]): m for m in re.findall(r"SAMPLE tick=(\d+) x=([\d.-]+) visible=(\w+) spine=([\d.-]+)", r.output)}
    assert sorted(samples) == [30, 60, 90], r.output
    for tick, (_, x, visible, spine) in samples.items():
        t = float(x) / 2                                                   # x = 2 t
        assert abs(t - tick * TICK) <= 2 * TICK, (tick, x)
        assert (visible == "true") == (t < 1.0 - 1e-6), (tick, visible)
        assert _close(float(spine), 1 + t, 1e-3), (tick, spine)            # spine y 1 -> 3 over 2 s
    hits = re.search(r"HITS (.*)", r.output)
    assert hits and [h[:2] for h in json.loads(hits.group(1))] == [[1, "a"], [2, "b"]], r.output
    assert 'FINISHED ["move"]' in r.output
