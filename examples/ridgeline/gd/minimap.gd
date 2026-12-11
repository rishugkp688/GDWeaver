extends Control
## Track outline with a dot per car; the player's car is drawn last and larger.

var race = null
var _poly := PackedVector2Array()
var _scale := 1.0
var _offset := Vector2.ZERO


func setup(r) -> void:
	race = r
	resized.connect(_layout)
	_layout.call_deferred()


func _layout() -> void:
	if race == null or size.x < 10.0:
		return
	var pts: PackedVector3Array = race.track.points
	var lo := Vector2(INF, INF)
	var hi := Vector2(-INF, -INF)
	for p in pts:
		lo = lo.min(Vector2(p.x, p.z))
		hi = hi.max(Vector2(p.x, p.z))
	var pad := 16.0
	_scale = minf((size.x - pad * 2.0) / (hi.x - lo.x), (size.y - pad * 2.0) / (hi.y - lo.y))
	_offset = size / 2.0 - (lo + hi) / 2.0 * _scale
	_poly.clear()
	for i in range(0, pts.size(), 3):
		_poly.append(_map(pts[i]))
	_poly.append(_poly[0])
	queue_redraw()


func _map(p: Vector3) -> Vector2:
	return Vector2(p.x, p.z) * _scale + _offset


func _process(_delta: float) -> void:
	queue_redraw()


func _draw() -> void:
	if race == null or _poly.size() < 2:
		return
	draw_polyline(_poly, Color(0, 0, 0, 0.55), 9.0, true)
	draw_polyline(_poly, Color(1, 1, 1, 0.75), 4.0, true)
	var start := _map(race.track.point(0))
	var r: Vector3 = race.track.right(0)
	var rn := Vector2(r.x, r.z) * 7.0
	draw_line(start - rn, start + rn, Color("#facc15"), 3.0, true)
	for car in race.cars:
		if car == race.player:
			continue
		draw_circle(_map(car.global_position), 5.5, Color(0, 0, 0, 0.6))
		draw_circle(_map(car.global_position), 4.0, car.paint.lightened(0.15))
	var pp := _map(race.player.global_position)
	draw_circle(pp, 8.0, Color.WHITE)
	draw_circle(pp, 5.5, race.player.paint)
