extends Node
## Plays the level by itself with `-- --autopilot`: it follows the Route markers (Marker3D
## children of the level's Route node, built by build.py), pressing the same virtual
## buttons a player would (move, jump, double jump, dash, cast). Each marker's metadata
## says what to do there:
##   do = "walk" | "jump" | "air" | "rise" | "cast" | "wait_platform" | "wait"
##   jump/air: dj (double jump allowed), dash (dash allowed), cp (checkpoint index here)
##   cast: spell, target (path from the level), until ("lit" | "dead" | "frozen" | "")
##   wait_platform: platform (path), near (Vector3), tol
## If the mage falls, it resumes from the last marker of the checkpoint it respawned at.

var level
var player
var route: Array = []
var i := 0
var phase := 0
var state_t := 0.0
var scan_t := 0.0
var fallback := false  # a jump landed off target: walk the rest of the way


func _ready() -> void:
	level = get_parent()
	if not Game.autopilot:
		set_physics_process(false)
		return
	player = level.get_node("Player")
	route = level.get_node("Route").get_children()
	level.respawned.connect(_on_respawned)
	# Starting at a later checkpoint skips the route up to it.
	if Game.start_checkpoint > 0:
		for k in route.size():
			if int(route[k].get_meta("cp", -1)) == Game.start_checkpoint:
				i = k + 1
	print("AUTOPILOT route=", route.size(), " from=", i)


func _on_respawned(_reason: String) -> void:
	print("AUTOPILOT_FELL at ", i, " ", route[mini(i, route.size() - 1)].name)
	var cp: int = level.checkpoint.index
	i = 0
	for k in route.size():
		if int(route[k].get_meta("cp", -1)) == cp:
			i = k + 1
	phase = 0
	state_t = 0.0
	fallback = false


func _physics_process(delta: float) -> void:
	player.ai_move = Vector3.ZERO
	if player.frozen or level.done or i >= route.size():
		player.ai_jump_held = false
		return
	var m: Node3D = route[i]
	var act: String = m.get_meta("do", "walk")
	state_t += delta
	match act:
		"walk":
			_steer(m.global_position, true)
			_shoot_nearby(delta)
			if _flat(m.global_position) < 0.7:
				_next()
		"jump", "air":
			if fallback:
				_steer(m.global_position, true)
				if _flat(m.global_position) < 0.7:
					_next()
			else:
				_jump(m, act == "jump")
		"rise":
			_steer(m.global_position, true)
			if player.global_position.y >= m.global_position.y:
				_next()
		"cast":
			_cast(m)
		"wait_platform":
			if not m.get_meta("stay", false):
				_steer(m.global_position, true)
			var plat := level.get_node(NodePath(m.get_meta("platform"))) as Node3D
			if plat.global_position.distance_to(m.get_meta("near")) < float(m.get_meta("tol", 0.6)):
				_next()
		"wait":
			_steer(m.global_position, true)
			if state_t >= float(m.get_meta("t", 1.0)):
				_next()
	if state_t > 25.0:
		push_error("autopilot stuck at marker %s" % m.name)
		_next()


func _next() -> void:
	i += 1
	phase = 0
	state_t = 0.0
	fallback = false
	player.ai_jump_held = false
	if i < route.size() and route[i].has_meta("shot"):
		_shot(route[i].get_meta("shot"), float(route[i].get_meta("shot_delay", 0.3)))


func _shot(shot_name: String, delay: float) -> void:
	await get_tree().create_timer(delay).timeout
	Game.capture(shot_name)


func _flat(p: Vector3) -> float:
	var d: Vector3 = p - player.global_position
	d.y = 0.0
	return d.length()


func _steer(target: Vector3, brake: bool) -> void:
	var d: Vector3 = target - player.global_position
	d.y = 0.0
	var dist: float = d.length()
	if dist < 0.15:
		player.ai_move = Vector3.ZERO
		return
	var s := clampf(dist / 1.2, 0.25, 1.0) if brake else 1.0
	player.ai_move = d / dist * s


func _jump(m: Node3D, take_off: bool) -> void:
	var target := m.global_position
	var on_floor: bool = player.is_on_floor()
	if phase == 0:
		if take_off:
			if not on_floor:
				_steer(target, false)
				if state_t > 1.5:
					phase = 1  # already airborne (e.g. walked off): just steer
				return
			# Run up to the edge (or into range) before jumping.
			if _flat(target) > float(m.get_meta("takeoff", 4.2)) and not _edge_ahead(target) and state_t < 6.0:
				_steer(target, false)
				return
			player.ai_jump = true
		player.ai_jump_held = true
		phase = 1
		state_t = 0.0
		_steer(target, false)
		return
	var dist := _flat(target)
	_steer(target, dist < 1.0)
	var vy: float = player.velocity.y
	var below: bool = player.global_position.y < target.y + 0.4
	if phase == 1 and not on_floor and vy < 1.0 and bool(m.get_meta("dj", true)) and player.air_jumps > 0 \
			and (below or dist > 3.0) and dist > 1.2:
		player.ai_jump = true
		phase = 2
	elif phase >= 1 and not on_floor and vy < 0.5 and bool(m.get_meta("dash", false)) \
			and player.air_jumps == 0 and player.air_dashes > 0 and dist > 2.5 and phase != 3:
		player.ai_dash = true
		phase = 3
	if on_floor and state_t > 0.2:
		if dist < 1.6 and absf(player.global_position.y - target.y) < 1.2:
			_next()
		else:
			fallback = true  # landed short or long, but on solid ground


func _cast(m: Node3D) -> void:
	var target = null
	if m.has_meta("target"):
		target = level.get_node_or_null(NodePath(m.get_meta("target")))
	var until: String = m.get_meta("until", "")
	if target == null and until != "":
		_next()  # already gone (killed on the way)
		return
	var aim := m.global_position
	if target:
		aim = target.global_position + Vector3(0, float(m.get_meta("aim_y", 0.6)), 0)
		if target is CharacterBody3D:
			aim = target.global_position + Vector3(0, 0.5, 0)
	match until:
		"lit":
			if target.lit:
				_next()
				return
		"dead":
			if target.dead:
				_next()
				return
		"frozen":
			if target.is_frozen():
				_next()
				return
		_:
			if phase == 1 and state_t > 0.35:
				_next()
				return
	if phase == 0 or until != "":
		player.ai_aim = aim
		if player.cooldown <= 0.0 and player.mana >= player.SPELLS[m.get_meta("spell")].mana:
			player.ai_cast = m.get_meta("spell")
			if phase == 0:
				phase = 1
				state_t = 0.0


func _shoot_nearby(delta: float) -> void:
	scan_t -= delta
	if scan_t > 0.0 or player.mana < 40.0 or player.cooldown > 0.0:
		return
	scan_t = 0.3
	var best = null
	var best_d := 11.0
	var enemies: Array = get_tree().get_nodes_in_group("enemies")
	for e in enemies:
		if e.dead or e.is_frozen():
			continue
		var d: float = (e.global_position - player.global_position).length()
		if d < best_d and absf(e.global_position.y - player.global_position.y) < 3.0:
			best = e
			best_d = d
	if best:
		player.ai_aim = best.global_position + Vector3(0, 0.5 if best is CharacterBody3D else 1.4, 0)
		player.ai_cast = "fire"


## True when there is no ground just ahead of the mage, towards `target`.
func _edge_ahead(target: Vector3) -> bool:
	var d: Vector3 = target - player.global_position
	d.y = 0.0
	var from: Vector3 = player.global_position + d.normalized() * 0.75 + Vector3(0, 0.5, 0)
	var q := PhysicsRayQueryParameters3D.create(from, from + Vector3(0, -2.0, 0), 1, [player.get_rid()])
	return player.get_world_3d().direct_space_state.intersect_ray(q).is_empty()
