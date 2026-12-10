extends Node
## Counts frames, and can log an unrelated error every 10 frames (background noise).

var frames := 0
var noisy := false


func _process(_delta: float) -> void:
	frames += 1
	if noisy and frames % 10 == 0:
		push_error("PROBE_BACKGROUND_ERROR %d" % frames)
