@tool
extends Control
## Small vector icons for the HUD: a heart (with a fill level), a gem and a crosshair.

@export_enum("heart", "gem", "cross") var shape := "heart":
	set(v):
		shape = v
		queue_redraw()
@export var fill := 1.0:
	set(v):
		fill = v
		queue_redraw()
@export var color := Color("#ff4d6a"):
	set(v):
		color = v
		queue_redraw()


func _draw() -> void:
	var s := size
	var c := s * 0.5
	match shape:
		"heart":
			var pts := PackedVector2Array()
			for k in 40:
				var t := TAU * k / 40.0
				var x := 16.0 * pow(sin(t), 3)
				var y := -(13.0 * cos(t) - 5.0 * cos(2 * t) - 2.0 * cos(3 * t) - cos(4 * t))
				pts.append(c + Vector2(x, y + 1.5) * (minf(s.x, s.y) / 36.0))
			var outline := pts.duplicate()
			outline.append(pts[0])
			draw_colored_polygon(pts, Color(0, 0, 0, 0.45))
			if fill > 0.0:
				var scaled := PackedVector2Array()
				for p in pts:
					scaled.append(c + (p - c) * 0.82)
				draw_colored_polygon(scaled, color if fill >= 1.0 else color.darkened(0.6))
			draw_polyline(outline, Color(1, 1, 1, 0.85), 2.0, true)
		"gem":
			var r := minf(s.x, s.y) * 0.45
			var pts := PackedVector2Array([c + Vector2(0, -r), c + Vector2(r * 0.8, -r * 0.25),
				c + Vector2(0, r), c + Vector2(-r * 0.8, -r * 0.25)])
			draw_colored_polygon(pts, color)
			draw_colored_polygon(PackedVector2Array([c + Vector2(0, -r), c + Vector2(r * 0.8, -r * 0.25),
				c + Vector2(0, -r * 0.1)]), color.lightened(0.45))
			pts.append(pts[0])
			draw_polyline(pts, Color(1, 1, 1, 0.9), 2.0, true)
		"cross":
			draw_circle(c, 2.5, Color(1, 1, 1, 0.95))
			draw_arc(c, 9.0, 0, TAU, 24, Color(1, 1, 1, 0.35), 1.5, true)
