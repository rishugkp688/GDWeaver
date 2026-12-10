extends Control
## Dynamic crosshair (gap follows weapon spread), hit markers and damage-direction arcs.

var spread := 1.0
var ads := 0.0
var hidden_amount := 0.0
var px_per_degree := 10.0
var hit_time := 0.0
var hit_kill := false
var hit_head := false
var damage_marks: Array = []  # [angle, life]
var alpha := 1.0


func _process(delta: float) -> void:
	hit_time = maxf(hit_time - delta, 0.0)
	for m in damage_marks:
		m[1] -= delta
	damage_marks = damage_marks.filter(func(m: Array) -> bool: return m[1] > 0.0)
	alpha = move_toward(alpha, 1.0 - hidden_amount, delta * 8.0)
	queue_redraw()


func hit(kill: bool, headshot: bool) -> void:
	hit_time = 0.28 if kill else 0.16
	hit_kill = kill
	hit_head = headshot


func add_damage(angle: float) -> void:
	damage_marks.append([angle, 1.2])


func _draw() -> void:
	var gap := 6.0 + spread * px_per_degree
	var length := 10.0
	var line_alpha := alpha * (1.0 - ads)
	var col := Color(1, 1, 1, 0.92 * line_alpha)
	var shadow := Color(0, 0, 0, 0.55 * line_alpha)
	for d in [Vector2.UP, Vector2.DOWN, Vector2.LEFT, Vector2.RIGHT]:
		draw_line(d * gap, d * (gap + length), shadow, 4.0)
		draw_line(d * gap, d * (gap + length), col, 2.0)
	draw_circle(Vector2.ZERO, 2.5, Color(0, 0, 0, 0.5 * alpha))
	draw_circle(Vector2.ZERO, 1.5, Color(1, 1, 1, 0.95 * alpha))
	if hit_time > 0.0:
		var a := clampf(hit_time / 0.16, 0.0, 1.0)
		var hc := Color(1, 1, 1, a)
		if hit_kill:
			hc = Color(1.0, 0.25, 0.18, a)
		if hit_head:
			hc = Color(1.0, 0.72, 0.15, a)
		var s := 7.0 + (1.0 - a) * 4.0
		for d in [Vector2(1, 1), Vector2(-1, 1), Vector2(1, -1), Vector2(-1, -1)]:
			draw_line(d * s, d * (s + 8.0), Color(0, 0, 0, a * 0.5), 4.5)
			draw_line(d * s, d * (s + 8.0), hc, 2.5)
	for m in damage_marks:
		var ang: float = m[0] - PI / 2.0
		var life: float = clampf(m[1], 0.0, 1.0)
		draw_arc(Vector2.ZERO, 120.0, ang - 0.32, ang + 0.32, 18, Color(0.95, 0.12, 0.08, 0.85 * life), 7.0)
