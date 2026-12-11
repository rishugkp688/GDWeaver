extends Node3D
## Runs a race: grid, intro, start lights, laps, positions, finish and results.

const Car := preload("res://scripts/car.gd")

const CAR := preload("res://scenes/car.tscn")
const GRID_FIRST := 10.0
const GRID_GAP := 8.0
const GRID_LANE := 3.2
const PLAYER_SLOT := 4
## Fictional rivals: name, number, paint, stripe, relative pace.
const RIVALS := [
	["M. Okafor", 7, Color("#0b5394"), Color("#f2f2f2"), 1.0],
	["L. Brandt", 22, Color("#e8e8e8"), Color("#c1121f"), 0.985],
	["K. Sato", 4, Color("#16a34a"), Color("#f5f5f5"), 0.97],
	["A. Novak", 31, Color("#111111"), Color("#f59e0b"), 0.975],
	["R. Ortega", 12, Color("#ea580c"), Color("#1f2937"), 0.955],
]

enum State { INTRO, COUNTDOWN, RACING, DONE }

var state := State.INTRO
var timer := 0.0
var race_time := 0.0
var go_delay := 0.0
var total_laps := 3
var cars: Array[Car] = []
var player: Car = null
var order: Array[Car] = []
var finish_order: Array[Car] = []
var results_shown := false
var capture_timer := 4.0
var capture_index := 0

@onready var track = $Track
@onready var camera = $ChaseCamera
@onready var hud = $HUD


func _ready() -> void:
	get_tree().paused = false
	total_laps = Game.laps
	var rivals := RIVALS.duplicate()
	var slot := 0
	for k in 6:
		var car: Car = CAR.instantiate()
		car.track = track
		car.total_laps = total_laps
		if k == PLAYER_SLOT:
			var p := Game.paint_info()
			car.driver = "player"
			car.driver_name = "You"
			car.number = 1
			car.paint = p.paint
			car.stripe = p.stripe
			car.stripe_width = 0.16
			car.pace = 1.0
			player = car
		else:
			var r: Array = rivals[slot]
			slot += 1
			car.driver = "ai"
			car.driver_name = r[0]
			car.number = r[1]
			car.paint = r[2]
			car.stripe = r[3]
			# Never the same colour as the player's car.
			var mine: Color = Game.paint_info().paint
			if Vector3(car.paint.r - mine.r, car.paint.g - mine.g, car.paint.b - mine.b).length() < 0.3:
				car.paint = Color("#7c3aed") if mine.b < 0.5 else Color("#dc2626")
			car.stripe_width = 0.12 if k % 2 == 0 else 0.0
			car.pace = Game.ai_pace() * r[4]
		var back := int((GRID_FIRST + GRID_GAP * k) / track.step)
		var lane := -GRID_LANE if k % 2 == 0 else GRID_LANE
		car.transform = track.transform_at(-back, lane, 0.15)
		car.name = "Car%d" % (k + 1)
		$Cars.add_child(car)
		car.lap_completed.connect(_on_lap)
		car.finished_race.connect(_on_finished)
		cars.append(car)
	for car in cars:
		if car != player:
			car.get_node("Tag").visible = true
	camera.target = player
	camera.start_intro(3.0)
	hud.setup(self)
	$PauseMenu.restart_requested.connect(Game.start_race)
	$Results.visible = false
	timer = 2.4
	_rank()
	print("RACE_LOADED laps=%d cars=%d" % [total_laps, cars.size()])


func _physics_process(delta: float) -> void:
	match state:
		State.INTRO:
			timer -= delta
			if timer <= 0.0:
				state = State.COUNTDOWN
				timer = 0.0
				go_delay = 4.0 + randf_range(0.3, 0.9)
		State.COUNTDOWN:
			timer += delta
			var lit := mini(int(timer / 0.8) + 1, 5)
			track.set_start_lights(lit, false)
			hud.set_lights(lit, false)
			if timer >= go_delay:
				_go()
		State.RACING, State.DONE:
			race_time += delta
			timer += delta
			if timer > 2.0 and timer < 3.0:
				track.set_start_lights(0, false)
				hud.set_lights(0, false)
	for car in cars:
		car.race_time = race_time
	_rank()
	if state == State.DONE and not results_shown:
		timer += delta
		if timer > 4.0 or finish_order.size() == cars.size():
			_show_results()
	_test_capture(delta)


func _go() -> void:
	state = State.RACING
	timer = 0.0
	race_time = 0.0
	track.set_start_lights(5, true)
	hud.set_lights(5, true)
	hud.flash("GO!", Color("#4ade80"))
	for car in cars:
		car.controls_enabled = true
		car.last_cross = 0.0
	print("RACE_STARTED")


func _unhandled_input(event: InputEvent) -> void:
	if event.is_action_pressed("camera"):
		camera.cycle_view()
	elif event.is_action_pressed("pause") and not results_shown:
		$PauseMenu.open()
		get_viewport().set_input_as_handled()


func _rank() -> void:
	order = cars.duplicate()
	order.sort_custom(func(a: Car, b: Car) -> bool:
		if a.finished != b.finished:
			return a.finished
		if a.finished:
			return a.finish_time < b.finish_time
		return a.progress > b.progress)
	for i in order.size():
		order[i].position_in_race = i + 1
		var tag: Label3D = order[i].get_node("Tag")
		tag.text = "P%d  %s" % [i + 1, order[i].driver_name]


func _on_lap(car: Car, lap: int, lap_time: float) -> void:
	if car == player:
		print("LAP %d %.3f" % [lap, lap_time])
		hud.lap_done(lap, lap_time, total_laps)


func _on_finished(car: Car) -> void:
	finish_order.append(car)
	if car == player:
		state = State.DONE
		timer = 0.0
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
		hud.flash("FINISH  P%d" % car.position_in_race, Color("#facc15"))
		camera.view = 1 if camera.view == 2 else camera.view
		print("PLAYER_FINISHED position=%d time=%.3f" % [car.position_in_race, car.finish_time])


func _show_results() -> void:
	results_shown = true
	var rows: Array = []
	var leader_time := 0.0
	for i in order.size():
		var car := order[i]
		var t: float = car.finish_time
		if not car.finished:
			# Estimate the rest of the race from its average pace so far.
			var n: int = track.count()
			var done: float = maxf(car.progress - n, 1.0)
			var todo: float = total_laps * n - done
			t = race_time + todo * (race_time / done)
		if i == 0:
			leader_time = t
		rows.append({"pos": i + 1, "name": car.driver_name, "number": car.number, "time": t,
			"gap": t - leader_time, "best": car.best_lap, "player": car == player,
			"color": car.paint, "finished": car.finished})
	var rec: Dictionary = Game.record(player.position_in_race, player.finish_time, player.best_lap)
	Game.result = {"rows": rows, "position": player.position_in_race, "time": player.finish_time,
		"best_lap": player.best_lap, "record": rec}
	hud.visible = false
	$Results.show_results(Game.result)
	print("RESULTS position=%d" % player.position_in_race)


func _test_capture(delta: float) -> void:
	if Game.capture_dir == "" or state == State.INTRO:
		return
	capture_timer -= delta
	if capture_timer <= 0.0:
		capture_timer = 6.0
		capture_index += 1
		if capture_index % 3 == 0:
			camera.cycle_view()
		Game.capture("race_%02d" % capture_index)
		print("FPS ", Engine.get_frames_per_second())
