extends Node3D
## The circuit. The build bakes the centre line, the AI's target speeds and racing line into
## these arrays; race logic, the AI and the minimap read them. Sample 0 is the start line and
## samples are `step` metres apart, in race direction.

@export var points := PackedVector3Array()
@export var speeds := PackedFloat32Array()
@export var lines := PackedFloat32Array()
@export var step := 2.0
@export var half_width := 7.0

var lap_length := 0.0


func _ready() -> void:
	lap_length = points.size() * step
	set_start_lights(0, false)
	print("TRACK_READY samples=%d length=%d" % [points.size(), int(lap_length)])


func count() -> int:
	return points.size()


func point(i: int) -> Vector3:
	return points[posmod(i, points.size())]


func tangent(i: int) -> Vector3:
	var d := point(i + 1) - point(i - 1)
	d.y = 0.0
	return d.normalized()


func right(i: int) -> Vector3:
	var t := tangent(i)
	return Vector3(-t.z, 0.0, t.x)


## Index of the nearest sample, searched around `hint` first (cheap) and over the whole lap
## when the hint is far off.
func nearest(pos: Vector3, hint: int = -1) -> int:
	var n := points.size()
	var best := -1
	var best_d := INF
	if hint >= 0:
		for k in range(-12, 13):
			var i := posmod(hint + k, n)
			var d := _flat_dist2(points[i], pos)
			if d < best_d:
				best_d = d
				best = i
		if best_d < 400.0:
			return best
	for i in n:
		var d := _flat_dist2(points[i], pos)
		if d < best_d:
			best_d = d
			best = i
	return best


## Fractional position along the lap (in samples) of a point near sample i.
func progress_at(pos: Vector3, i: int) -> float:
	var t := tangent(i)
	var rel := pos - point(i)
	return float(i) + clampf((rel.x * t.x + rel.z * t.z) / step, -0.5, 0.5)


## Signed distance right of the centre line.
func lateral(pos: Vector3, i: int) -> float:
	var rel := pos - point(i)
	var r := right(i)
	return rel.x * r.x + rel.z * r.z


## A car-facing transform (+Z forward, as VehicleBody3D drives) at sample i, `side` metres right.
func transform_at(i: int, side: float = 0.0, lift: float = 0.0) -> Transform3D:
	var fwd := tangent(i)
	var p := point(i) + right(i) * side + Vector3.UP * lift
	var basis := Basis(Vector3.UP.cross(fwd).normalized(), Vector3.UP, fwd)
	return Transform3D(basis, p)


func _flat_dist2(a: Vector3, b: Vector3) -> float:
	return (a.x - b.x) * (a.x - b.x) + (a.z - b.z) * (a.z - b.z)


## Start gantry: `lit` red lamps on; `go` turns them all green.
func set_start_lights(lit: int, go: bool) -> void:
	var lamps := get_node_or_null("StartGantry/Lamps")
	if lamps == null:
		return
	for k in lamps.get_child_count():
		var lamp: MeshInstance3D = lamps.get_child(k)
		var on := go or k < lit
		var col := Color(0.2, 1.0, 0.35) if go else Color(1.0, 0.08, 0.04)
		lamp.set_instance_shader_parameter("glow", col if on else Color(0.06, 0.02, 0.02))
