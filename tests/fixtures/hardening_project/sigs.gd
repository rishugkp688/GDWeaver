extends Node
## Fixture for signal, container, error-capture and threading tests.

signal s0
signal s1(a)
signal s4(a, b, c, d)
signal s6(a, b, c, d, e, f)
signal s8(a, b, c, d, e, f, g, h)

@export var nodes: Array[Node] = []
@export var counts: Dictionary[String, int] = {}
@export var grid: Array[Array] = []
@export var speed: float = 1.0
var _thread: Thread


func take(items: Array[Node]) -> int:
	return items.size()


func echo(v: Variant) -> Variant:
	return v


func warn() -> int:
	push_warning("SIGS_WARNING")
	return 7


func boom() -> int:
	push_error("SIGS_BOOM")
	return 1


func deferred_boom() -> void:
	call_deferred("boom")


func thread_boom() -> void:
	_thread = Thread.new()
	_thread.start(func(): push_error("SIGS_THREAD_BOOM"))
	_thread.wait_to_finish()


func make_lambda() -> Callable:
	return func(): pass
