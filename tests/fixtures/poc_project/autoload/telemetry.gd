extends Node
## Touches the scene tree every frame, to check it coexists with the bridge.

var frames := 0


func _ready() -> void:
	print("AUTOLOAD_READY Telemetry")


func _process(_delta: float) -> void:
	frames += 1
