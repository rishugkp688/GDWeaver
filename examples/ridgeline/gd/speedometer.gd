extends Control
## Round gauge: rev arc with a red zone, speed in km/h and the gear.

var speed_kmh := 0.0
var rpm := 0.0
var gear := 1
var font: Font = null

const START := deg_to_rad(135.0)
const SWEEP := deg_to_rad(270.0)


func _ready() -> void:
	font = get_theme_default_font()


func set_values(s: float, r: float, g: int) -> void:
	speed_kmh = s
	rpm = lerpf(rpm, r, 0.35)
	gear = g
	queue_redraw()


func _draw() -> void:
	var c := size / 2.0
	var radius := minf(size.x, size.y) / 2.0 - 8.0
	draw_circle(c, radius + 6.0, Color(0.02, 0.025, 0.035, 0.72))
	draw_arc(c, radius + 6.0, 0.0, TAU, 96, Color(1, 1, 1, 0.08), 2.0, true)
	# Track of the rev arc, the red zone, then the filled part.
	draw_arc(c, radius - 10.0, START, START + SWEEP, 96, Color(1, 1, 1, 0.1), 10.0, true)
	draw_arc(c, radius - 10.0, START + SWEEP * 0.85, START + SWEEP, 24, Color(0.9, 0.15, 0.1, 0.45), 10.0, true)
	var col := Color("#38bdf8").lerp(Color("#f97316"), clampf((rpm - 0.6) / 0.35, 0.0, 1.0))
	draw_arc(c, radius - 10.0, START, START + SWEEP * rpm, 96, col, 10.0, true)
	for k in 11:
		var a := START + SWEEP * k / 10.0
		var d := Vector2(cos(a), sin(a))
		draw_line(c + d * (radius - 24.0), c + d * (radius - 32.0 if k % 2 == 0 else radius - 28.0),
			Color(1, 1, 1, 0.55 if k % 2 == 0 else 0.3), 2.0, true)
	# Needle.
	var na := START + SWEEP * rpm
	var nd := Vector2(cos(na), sin(na))
	draw_line(c + nd * (radius - 40.0), c + nd * (radius - 16.0), Color("#f8fafc"), 4.0, true)
	var s := str(int(round(speed_kmh)))
	var fs := 64
	var w := font.get_string_size(s, HORIZONTAL_ALIGNMENT_CENTER, -1, fs).x
	draw_string(font, c + Vector2(-w / 2.0, radius * 0.52), s, HORIZONTAL_ALIGNMENT_LEFT, -1, fs, Color.WHITE)
	var unit := "KM/H"
	var uw := font.get_string_size(unit, HORIZONTAL_ALIGNMENT_CENTER, -1, 14).x
	draw_string(font, c + Vector2(-uw / 2.0, radius * 0.52 + 22.0), unit, HORIZONTAL_ALIGNMENT_LEFT, -1, 14, Color(1, 1, 1, 0.55))
	var g := "R" if gear < 0 else str(gear)
	var gw := font.get_string_size(g, HORIZONTAL_ALIGNMENT_CENTER, -1, 30).x
	draw_string(font, c + Vector2(-gw / 2.0, -radius * 0.3), g, HORIZONTAL_ALIGNMENT_LEFT, -1, 30, col)
