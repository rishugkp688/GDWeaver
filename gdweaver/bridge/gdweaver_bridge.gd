extends SceneTree
## gdweaver bridge (protocol 3). Run with:
##   godot --headless --path <project> --script <absolute path outside the project>
## Without --headless it has a real renderer ("render" capability); with --editor and
## GDWEAVER_ROLE=editor it runs inside the Godot editor ("editor" capability).
## Trusted local development tool: listens on 127.0.0.1 only and requires the
## per-session token passed in the GDWEAVER_TOKEN environment variable.
## The bridge is generic: it knows no engine classes, only the operations in _run_op.

const PROTOCOL := 3
const BASE_CAPABILITIES := ["object", "resource.save", "scene.save", "script.attach",
	"script.validate", "play", "input", "logger", "navigation.bake", "load.check"]
# Added at startup: "render" when a real renderer runs (not --headless), "editor" inside the editor.
var CAPABILITIES: Array = BASE_CAPABILITIES.duplicate()
const MAX_FRAME := 64 * 1024 * 1024          # bytes per incoming or outgoing frame
const BURST_USEC := 12000                    # most time per frame spent serving requests
const IDLE_WAIT_USEC := 3000                 # how long to wait for a follow-up request
const STRUCTS := {
	TYPE_VECTOR2: true, TYPE_VECTOR2I: true, TYPE_RECT2: true, TYPE_RECT2I: true,
	TYPE_VECTOR3: true, TYPE_VECTOR3I: true, TYPE_TRANSFORM2D: true, TYPE_VECTOR4: true,
	TYPE_VECTOR4I: true, TYPE_PLANE: true, TYPE_QUATERNION: true, TYPE_AABB: true,
	TYPE_BASIS: true, TYPE_TRANSFORM3D: true, TYPE_PROJECTION: true, TYPE_COLOR: true,
}
const PACKED_FLAT := {   # packed type -> components per element
	TYPE_PACKED_VECTOR2_ARRAY: 2, TYPE_PACKED_VECTOR3_ARRAY: 3,
	TYPE_PACKED_VECTOR4_ARRAY: 4, TYPE_PACKED_COLOR_ARRAY: 4,
}
const OP_CAPABILITY := {
	"new": "object", "call": "object", "call_static": "object", "vcall": "object",
	"get": "object", "set": "object", "props": "object", "singleton": "object",
	"tree": "object", "load": "object", "release": "object", "free": "object",
	"save": "resource.save", "save_scene": "scene.save", "validate_script": "script.validate",
	"wait_frames": "play", "flush": "play", "await_signal": "play", "node_info": "object",
	"orphans": "object", "bake_navigation": "navigation.bake", "bake_gi": "render", "bounds": "object", "register_uids": "object", "script_users": "object",
	"check_load": "load.check", "editor_bake": "editor",
}


class SdkLogger extends Logger:
	## Collects engine errors and warnings. Called from any thread, so guarded.
	var mutex := Mutex.new()
	var entries: Array = []
	const KINDS := ["error", "warning", "script", "shader"]

	func _log_error(function: String, file: String, line: int, code: String, rationale: String,
			_editor_notify: bool, error_type: int, script_backtraces: Array[ScriptBacktrace]) -> void:
		var bt := ""
		for b in script_backtraces:
			bt += b.format(0, 2)
		var e := {
			"thread": OS.get_thread_caller_id(), "function": function, "file": file,
			"line": line, "code": code, "message": rationale if not rationale.is_empty() else code,
			"kind": KINDS[error_type] if error_type < KINDS.size() else "error", "backtrace": bt,
		}
		mutex.lock()
		if entries.size() < 10000:
			entries.append(e)
		mutex.unlock()

	func take() -> Array:
		mutex.lock()
		var out := entries
		entries = []
		mutex.unlock()
		return out

	func put_back(old: Array) -> void:
		## Return entries taken by take() that an op did not handle, ahead of newer ones.
		mutex.lock()
		entries = old + entries
		mutex.unlock()


var _server := TCPServer.new()
var _peer: StreamPeerTCP = null
var _in := PackedByteArray()
var _out := PackedByteArray()
var _out_pos := 0
var _token := ""
var _authed := false
var _handles := {}          # instance id -> Object (strong ref keeps RefCounted alive)
var _known := {}            # instance id -> class name, for stale-handle messages
var _created := {}          # instance id -> true, for non-RefCounted objects the SDK created
var _saved_roots := {}      # instance id -> true, for nodes saved as a scene root
var _queue: Array = []
var _busy := false
var _quit := false
var _quit_code := 0
var _close_after_flush := false
var _decode_error := ""
var _waiters := {}          # waiter id -> Array of received argument lists
var _next_waiter := 1
var _logger := SdkLogger.new()
var _diagnostics: Array = []
var _main_thread := 0
var _role := "runtime"      # "editor" when the bridge runs inside the Godot editor
var _announced := false     # the port file is written (the editor waits until it is ready)
var _editor_frames := 0
var _start_ms := 0
var _startup_timeout_ms := 30000
var OUT_CAP := 64 * 1024 * 1024   # unsent bytes before the client counts as dead
# MultiMesh per-instance calls, redirected to `buffer` (see _mm_call). One MultiMesh is edited
# at a time in a member variable, so a loop of set_instance_* calls in a batch edits it in place.
var _mm: MultiMesh = null
var _mm_buf := PackedFloat32Array()
var _mm_dirty := false
const MM_METHODS := ["set_instance_transform", "set_instance_transform_2d", "set_instance_color",
	"set_instance_custom_data", "get_instance_transform", "get_instance_transform_2d",
	"get_instance_color", "get_instance_custom_data"]


func _initialize() -> void:
	_main_thread = OS.get_main_thread_id()
	OS.add_logger(_logger)
	Engine.max_fps = 120
	_start_ms = Time.get_ticks_msec()
	var t := OS.get_environment("GDWEAVER_STARTUP_TIMEOUT")
	if t.is_valid_int():
		_startup_timeout_ms = int(t) * 1000
	var cap := OS.get_environment("GDWEAVER_OUT_CAP")
	if cap.is_valid_int():
		OUT_CAP = int(cap)
	_token = OS.get_environment("GDWEAVER_TOKEN")
	if _token.is_empty():
		printerr("GDWEAVER_ERROR no token in GDWEAVER_TOKEN")
		_stop(2)
		return
	if OS.get_environment("GDWEAVER_ROLE") == "editor":
		_role = "editor"
		CAPABILITIES.append("editor")
	if DisplayServer.get_name() != "headless":
		CAPABILITIES.append("render")
		# The window is a work surface, not a display: with vsync a compositor that stops
		# presenting a hidden window would stall every frame (and every request).
		DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	var err := _server.listen(0, "127.0.0.1")
	if err != OK:
		printerr("GDWEAVER_ERROR listen failed: ", error_string(err))
		_stop(2)
		return
	if _role == "runtime":
		_announce()


func _announce() -> void:
	## Publish the port. In the editor this waits until the editor is up and its first
	## filesystem scan is done, so the first request finds EditorInterface ready.
	_announced = true
	_start_ms = Time.get_ticks_msec()
	var port := _server.get_local_port()
	var port_file := OS.get_environment("GDWEAVER_PORT_FILE")
	if not port_file.is_empty():
		var tmp := port_file + ".tmp"
		var f := FileAccess.open(tmp, FileAccess.WRITE)
		if f != null:
			f.store_string(str(port))
			f.close()
			DirAccess.rename_absolute(tmp, port_file)
	print("GDWEAVER_READY ", port)


func _stop(code: int) -> void:
	_quit = true
	_quit_code = code


func _editor_ready() -> bool:
	var ei = Engine.get_singleton("EditorInterface") if Engine.has_singleton("EditorInterface") else null
	if ei == null:
		return false
	var fs = ei.get_resource_filesystem()
	if fs == null or fs.is_scanning():
		_editor_frames = 0
		return false
	_editor_frames += 1
	return _editor_frames > 5      # a few quiet frames: deferred editor setup has run


func _process(_delta: float) -> bool:
	if not _announced and not _quit:
		if _editor_ready():
			_announce()
		elif Time.get_ticks_msec() - _start_ms > _startup_timeout_ms * 4:
			printerr("GDWEAVER_ERROR the editor did not become ready within %d s" % (_startup_timeout_ms * 4 / 1000))
			_stop(3)
		if _quit:
			quit(_quit_code)
		return _quit
	if _peer == null and _server.is_listening():
		if _server.is_connection_available():
			_peer = _server.take_connection()
			_peer.set_no_delay(true)
			_server.stop()  # one client per bridge process
		elif Time.get_ticks_msec() - _start_ms > _startup_timeout_ms:
			printerr("GDWEAVER_ERROR no client connected within %d s" % (_startup_timeout_ms / 1000))
			_stop(3)
	var t0 := Time.get_ticks_usec()
	var last := t0
	while true:
		if _peer != null:
			_peer.poll()
			var st := _peer.get_status()
			if st == StreamPeerTCP.STATUS_CONNECTED:
				_read()
				_flush()
			elif st == StreamPeerTCP.STATUS_NONE or st == StreamPeerTCP.STATUS_ERROR:
				_stop(0)  # client went away: nothing to deliver to
				break
		var did := false
		while not _busy and not _queue.is_empty() and not _close_after_flush:
			_dispatch(_queue.pop_front())
			did = true
		var now := Time.get_ticks_usec()
		if did:
			last = now
		# Conversation window: right after a reply, poll briefly for the client's next
		# request so back-to-back calls do not wait a whole frame each. Bounded per frame.
		if _busy or _quit or _close_after_flush or _peer == null or not _authed and not did:
			break
		if now - t0 > BURST_USEC or now - last > IDLE_WAIT_USEC:
			break
		OS.delay_usec(50)
	if _close_after_flush and _out_pos >= _out.size():
		_stop(_quit_code)
	if _quit:
		quit(_quit_code)
	return _quit


func _finalize() -> void:
	OS.remove_logger(_logger)
	_free_created()
	_handles.clear()
	print("GDWEAVER_BYE freed=%d" % _freed_at_exit)


var _freed_at_exit := 0


func _free_created() -> int:
	## Frees SDK-created objects that nothing else owns: unparented nodes and plain Objects.
	var n := 0
	for id in _created.keys():
		var o = instance_from_id(id)
		if o == null:
			continue
		if o is Node:
			if o.get_parent() == null:
				o.free()
				n += 1
		elif not (o is RefCounted):
			o.free()
			n += 1
	_created.clear()
	_freed_at_exit += n
	return n


# --- framing ---------------------------------------------------------------

func _read() -> void:
	var n := _peer.get_available_bytes()
	if n > 0:
		var r: Array = _peer.get_partial_data(n)
		if r[0] == OK:
			_in.append_array(r[1])
	while _in.size() >= 4 and not _close_after_flush:
		var size := (_in[0] << 24) | (_in[1] << 16) | (_in[2] << 8) | _in[3]
		if size > MAX_FRAME:
			_fatal(null, -32600, "frame of %d bytes exceeds the %d byte limit" % [size, MAX_FRAME])
			return
		if _in.size() < 4 + size:
			return
		var text := _in.slice(4, 4 + size).get_string_from_utf8()
		_in = _in.slice(4 + size)
		var json := JSON.new()
		if json.parse(text) != OK or not (json.data is Dictionary):
			_fatal(null, -32700, "malformed frame: not a JSON object")
			return
		var msg: Dictionary = json.data
		var id = msg.get("id")
		if msg.get("jsonrpc") != "2.0" or not (id is float) or not (msg.get("method") is String):
			_fatal(id if (id is float) else null, -32600, "invalid request")
			return
		_queue.append(msg)


func _fatal(id, code: int, message: String) -> void:
	## Protocol violation: report once, then close. A desynchronised stream is never reused.
	_logger.take()
	printerr("GDWEAVER_ERROR ", message)
	_error(id, code, message)
	_queue.clear()
	_close_after_flush = true
	_quit_code = 4


func _send(obj: Dictionary) -> void:
	if _peer == null:
		return
	var bytes := JSON.stringify(obj).to_utf8_buffer()
	if bytes.size() > MAX_FRAME:
		bytes = JSON.stringify({"jsonrpc": "2.0", "id": obj.get("id"), "error": {
			"code": -32003, "message": "reply of %d bytes exceeds the frame limit" % bytes.size(),
			"data": null}}).to_utf8_buffer()
	if _out.size() - _out_pos + bytes.size() > OUT_CAP:
		# A command response must never be dropped silently: give up on the client.
		printerr("GDWEAVER_ERROR client is not reading; outgoing buffer over %d bytes" % OUT_CAP)
		_peer.disconnect_from_host()
		_stop(5)
		return
	var hdr := PackedByteArray([(bytes.size() >> 24) & 255, (bytes.size() >> 16) & 255,
		(bytes.size() >> 8) & 255, bytes.size() & 255])
	_out.append_array(hdr)
	_out.append_array(bytes)
	_flush()


func _flush() -> void:
	## Non-blocking: write what the socket accepts now, keep the rest for later frames.
	if _peer == null or _out_pos >= _out.size():
		return
	_peer.poll()
	if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return
	while _out_pos < _out.size():
		var chunk := _out.slice(_out_pos, mini(_out.size(), _out_pos + 1048576))
		var r: Array = _peer.put_partial_data(chunk)
		if r[0] != OK:
			_stop(0)
			return
		_out_pos += int(r[1])
		if int(r[1]) < chunk.size():
			break
	if _out_pos >= _out.size():
		_out = PackedByteArray()
		_out_pos = 0
	elif _out_pos > 16 * 1048576:
		_out = _out.slice(_out_pos)
		_out_pos = 0


func _reply(id, result: Dictionary) -> void:
	result["diagnostics"] = _take_diagnostics()
	_send({"jsonrpc": "2.0", "id": id, "result": result})


func _error(id, code: int, message: String, data = null) -> void:
	if data is Dictionary:
		data["diagnostics"] = _take_diagnostics()
	_send({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message, "data": data}})


func _take_diagnostics() -> Array:
	for e in _logger.take():
		_diagnostics.append(e)
	var out := _diagnostics
	_diagnostics = []
	return out


# --- dispatch ----------------------------------------------------------------

func _dispatch(req: Dictionary) -> void:
	_busy = true
	var id = req.get("id")
	var method: String = req.get("method")
	var params = req.get("params", {})
	if not (params is Dictionary):
		params = {}
	if not _authed:
		if method != "hello" or str(params.get("token", "")) != _token:
			_error(id, -32001, "authentication failed")
			_queue.clear()
			_close_after_flush = true
			_quit_code = 0
		elif int(params.get("protocol", 0)) != PROTOCOL:
			_error(id, -32002, "protocol mismatch: client %s, bridge %d" % [params.get("protocol"), PROTOCOL],
				{"bridge": PROTOCOL})
			_queue.clear()
			_close_after_flush = true
		else:
			_authed = true
			_reply(id, {
				"role": _role,
				"protocol": PROTOCOL,
				"engine": Engine.get_version_info(),
				"precision": "double" if OS.has_feature("double") else "single",
				"capabilities": CAPABILITIES,
				"pid": OS.get_process_id(),
			})
		_busy = false
		return
	match method:
		"batch":
			var ops = params.get("ops", [])
			for h in params.get("release", []):
				if h is String:
					_handles.erase(_dec_num(h))
			if not (ops is Array):
				_error(id, -32602, "ops must be a list")
			else:
				var out: Dictionary = await _run_batch(ops)
				if out["ok"]:
					_reply(id, {"results": out["results"], "warnings": out["warnings"]})
				else:
					_error(id, out["code"], out["message"], {"op_index": out["op_index"],
						"results": out["results"], "errors": out["errors"], "warnings": out["warnings"],
						"stale": out.get("stale")})
		"shutdown":
			_reply(id, {"ok": true, "freed": _free_created()})
			_close_after_flush = true
		"ping":
			_reply(id, {"ok": true})
		_:
			_error(id, -32601, "unknown method " + method)
	_busy = false


func _run_batch(ops: Array) -> Dictionary:
	var out: Dictionary = await _run_batch_ops(ops)
	_mm_flush()
	return out


func _run_batch_ops(ops: Array) -> Dictionary:
	var results: Array = []   # native values, for $r references
	var encoded: Array = []
	var warnings: Array = []
	for i in ops.size():
		var op = ops[i]
		if not (op is Dictionary):
			return _batch_fail(-32602, i, "operation must be an object", encoded, [], warnings)
		var kind := str(op.get("op", ""))
		if not OP_CAPABILITY.has(kind):
			return _batch_fail(-32601, i, "unknown op " + kind, encoded, [], warnings)
		if not CAPABILITIES.has(OP_CAPABILITY[kind]):
			return _batch_fail(-32004, i, "op %s requires capability %s" % [kind, OP_CAPABILITY[kind]],
				encoded, [], warnings)
		for e in _logger.take():
			_diagnostics.append(e)      # logged between ops: not caused by this op
		_stale = null
		var r: Array = await _run_op(op, results)
		# Encode inside the op's error window, so encoding problems are attributed to it.
		var enc_r = _enc(r[1]) if r[0] else null
		var errors: Array = []
		var waiting := kind in ["wait_frames", "await_signal"] and not bool(op.get("fail_on_error", false))
		for e in _logger.take():
			if e["thread"] != _main_thread:
				_diagnostics.append(e)  # worker thread: cannot be attributed to this op
			elif e["kind"] == "warning" or waiting:
				e["op_index"] = i
				if kind == "flush":
					e["deferred"] = true
				warnings.append(e)
			else:
				if kind == "flush":
					e["deferred"] = true
				errors.append(e)
		for w in (r[2] if r.size() > 2 else []):
			w["op_index"] = i
			warnings.append(w)
		if not r[0]:
			var code := -32020 if _stale != null else -32010
			return _batch_fail(code, i, r[1], encoded, errors, warnings)
		if not errors.is_empty():
			var msg: String = errors[0]["message"]
			return _batch_fail(-32011, i, "engine error: " + msg, encoded, errors, warnings)
		results.append(r[1])
		encoded.append(enc_r)
	return {"ok": true, "results": encoded, "warnings": warnings}


var _stale = null


func _batch_fail(code: int, i: int, msg: String, encoded: Array, errors: Array, warnings: Array) -> Dictionary:
	return {"ok": false, "code": code, "op_index": i, "message": msg, "results": encoded,
		"errors": errors, "warnings": warnings, "stale": _stale}


func _ok(v, warnings: Array = []) -> Array:
	return [true, v, warnings]


func _fail(msg: String) -> Array:
	return [false, msg]


func _arg(op: Dictionary, key: String, results: Array) -> Array:
	_decode_error = ""
	var v = _dec(op.get(key), results)
	if not _decode_error.is_empty():
		return _fail(_decode_error)
	return _ok(v)


func _target(op: Dictionary, results: Array) -> Array:
	var t := _arg(op, "target", results)
	if not t[0]:
		return t
	if typeof(t[1]) != TYPE_OBJECT or t[1] == null or not is_instance_valid(t[1]):
		return _fail("target is not a live object")
	return t


func _path_ok(op: Dictionary, path: String) -> bool:
	return path.begins_with("res://") or bool(op.get("allow_outside", false))


func _run_op(op: Dictionary, results: Array) -> Array:
	var kind := str(op.get("op", ""))
	if _mm != null and not (kind == "call" and str(op.get("method", "")) in MM_METHODS):
		_mm_flush()
	match kind:
		"new":
			var cls := str(op.get("class", ""))
			if not ClassDB.class_exists(cls):
				return _fail("unknown class " + cls)
			if not ClassDB.can_instantiate(cls):
				return _fail("class cannot be instantiated: " + cls)
			var o: Object = ClassDB.instantiate(cls)
			if o == null:
				return _fail("could not instantiate " + cls)
			if not (o is RefCounted):
				_created[o.get_instance_id()] = true
			return _ok(o)
		"call":
			var t := _target(op, results)
			if not t[0]:
				return t
			var method := str(op.get("method", ""))
			if not t[1].has_method(method):
				return _fail("%s has no method %s" % [t[1].get_class(), method])
			var a := _arg(op, "args", results)
			if not a[0]:
				return a
			var args: Array = a[1] if a[1] is Array else []
			if t[1] is MultiMesh and method in MM_METHODS:
				return _mm_call(t[1], method, args)
			var res = t[1].callv(method, args)
			if res is Object and res != null and not (res is RefCounted) and method in ["instantiate", "duplicate"]:
				_created[res.get_instance_id()] = true
			return _ok(res)
		"call_static":
			var cls := str(op.get("class", ""))
			var method := str(op.get("method", ""))
			if not ClassDB.class_has_method(cls, method):
				return _fail("%s has no static method %s" % [cls, method])
			var a := _arg(op, "args", results)
			if not a[0]:
				return a
			return _ok(ClassDB.callv("class_call_static", [StringName(cls), StringName(method)] + (a[1] as Array)))
		"vcall":
			# Method or operator on a builtin value, through Expression (no per-type code).
			var a := _arg(op, "args", results)
			if not a[0]:
				return a
			var v := _arg(op, "value", results)
			if not v[0]:
				return v
			var names := ["v"]
			var inputs := [v[1]]
			var expr := str(op.get("expr", ""))
			if expr.is_empty():
				var method := str(op.get("method", ""))
				if not method.is_valid_identifier():
					return _fail("bad method name")
				var parts := []
				for k in (a[1] as Array).size():
					names.append("a%d" % k)
					parts.append("a%d" % k)
				expr = "v.%s(%s)" % [method, ", ".join(parts)]
			else:
				for k in (a[1] as Array).size():
					names.append("a%d" % k)
			inputs.append_array(a[1])
			var e := Expression.new()
			if e.parse(expr, names) != OK:
				return _fail("expression error: " + e.get_error_text())
			var res = e.execute(inputs, null, false)
			if e.has_execute_failed():
				return _fail("expression failed: " + e.get_error_text())
			return _ok(res)
		"get":
			var t := _target(op, results)
			if not t[0]:
				return t
			var prop := str(op.get("prop", ""))
			if not _has_prop(t[1], prop):
				return _fail("%s has no property %s" % [t[1].get_class(), prop])
			return _ok(t[1].get_indexed(prop) if prop.contains(":") else t[1].get(prop))
		"set":
			var t := _target(op, results)
			if not t[0]:
				return t
			var prop := str(op.get("prop", ""))
			if not _has_prop(t[1], prop):
				return _fail("%s has no property %s" % [t[1].get_class(), prop])
			var a := _arg(op, "value", results)
			if not a[0]:
				return a
			var check := bool(op.get("check", true))
			var indexed := prop.contains(":")
			var before = (t[1].get_indexed(prop) if indexed else t[1].get(prop)) if check else null
			if indexed:
				t[1].set_indexed(prop, a[1])
			else:
				t[1].set(prop, a[1])
			if not check:
				return _ok(null)
			var actual = t[1].get_indexed(prop) if indexed else t[1].get(prop)
			if _same(actual, a[1]):
				return _ok(null)
			# Unchanged after a set means rejected, except for numbers and vectors, which the
			# engine may clamp to the value they already had.
			var unchanged := _same(actual, before) and not _both_numeric(actual, a[1]) and not STRUCTS.has(typeof(actual))
			if prop == "script" or unchanged or typeof(actual) != typeof(a[1]) and not _both_numeric(actual, a[1]) and not _both_text(actual, a[1]):
				return _fail("%s.%s did not accept the value: requested %s, got %s" % [
					t[1].get_class(), prop, _show(a[1]), _show(actual)])
			if prop == "layout_mode" and t[1] is Control and typeof(a[1]) == TYPE_INT:
				var note = _layout_mode_note(t[1], a[1])
				if note is String and note == "":
					return _ok(null)
				if note is String:
					return _ok(null, [{"kind": "adjusted", "message": note, "requested": _enc(a[1]), "actual": _enc(actual)}])
			return _ok(null, [{"kind": "adjusted", "message": "%s.%s adjusted by the engine: requested %s, got %s" % [
				t[1].get_class(), prop, _show(a[1]), _show(actual)],
				"requested": _enc(a[1]), "actual": _enc(actual)}])
		"props":
			var t := _target(op, results)
			if not t[0]:
				return t
			var out := []
			var plist = t[1].get_property_list()
			if not plist is Array:
				# JavaObject outside Android returns null; iterating it stops the batch with no reply.
				return _fail("%s.get_property_list() returned %s, not an Array" % [t[1].get_class(), type_string(typeof(plist))])
			for d in plist:
				out.append({"name": d["name"], "type": d["type"], "class_name": str(d["class_name"]),
					"usage": d["usage"], "hint": d["hint"], "hint_string": d["hint_string"]})
			return _ok(out)
		"singleton":
			var sname := str(op.get("name", ""))
			if not Engine.has_singleton(sname):
				return _fail("no singleton " + sname)
			return _ok(Engine.get_singleton(sname))
		"tree":
			return _ok(self)
		"load":
			var path := str(op.get("path", ""))
			var mode := ResourceLoader.CACHE_MODE_IGNORE if bool(op.get("fresh", false)) else ResourceLoader.CACHE_MODE_REUSE
			match str(op.get("cache", "")):
				"replace": mode = ResourceLoader.CACHE_MODE_REPLACE
				"ignore": mode = ResourceLoader.CACHE_MODE_IGNORE
				"reuse": mode = ResourceLoader.CACHE_MODE_REUSE
			if not ResourceLoader.exists(path):
				return _fail("no resource at " + path)
			var res := ResourceLoader.load(path, str(op.get("type_hint", "")), mode)
			if res == null:
				return _fail("could not load " + path)
			return _ok(res)
		"save":
			var t := _target(op, results)
			if not t[0]:
				return t
			if not (t[1] is Resource):
				return _fail("target is not a Resource")
			var path := str(op.get("path", ""))
			if not _path_ok(op, path):
				return _fail("refusing to save outside res://: " + path)
			var res: Resource = t[1]
			var e := ResourceSaver.save(res, path)
			if e != OK:
				return _fail("save %s failed: %s" % [path, error_string(e)])
			var back := ResourceLoader.load(path, "", ResourceLoader.CACHE_MODE_IGNORE)
			if back == null or back.get_class() != res.get_class():
				return _fail("save %s: the file does not load back as %s" % [path, res.get_class()])
			# Like the editor's Save: a resource of no file becomes this file's resource, so the
			# scenes saved later reference it instead of embedding a copy. A resource that already
			# belongs to another file (or is a sub-resource of one) is saved as a copy and keeps
			# its path. take_over_path replaces an older cached load of the same file.
			if res.resource_path.is_empty() or res.resource_path == path:
				res.take_over_path(path)
			return _ok(res.resource_path if res.resource_path == path else "")
		"save_scene":
			return _save_scene(op, results)
		"validate_script":
			var gs := GDScript.new()
			gs.source_code = str(op.get("source", ""))
			var e := gs.reload()
			# Parse errors are expected results here, not op failures: take them from the logger.
			var found := []
			for entry in _logger.take():
				if entry["thread"] == _main_thread and entry["kind"] != "warning":
					found.append({"line": entry["line"], "message": entry["message"]})
				else:
					_diagnostics.append(entry)
			return _ok({"ok": e == OK and found.is_empty(), "error": error_string(e), "errors": found,
				"base": gs.get_instance_base_type() if e == OK else ""})
		"free":
			var t := _target(op, results)
			if not t[0]:
				return t
			var o: Object = t[1]
			var oid := o.get_instance_id()
			_handles.erase(oid)
			_created.erase(oid)
			if o is RefCounted:
				return _ok(null)  # dropped from the handle table; freed when unreferenced
			o.free()
			return _ok(null)
		"release":
			for h in op.get("targets", []):
				if h is Dictionary and h.has("$h") and h["$h"] is String:
					_handles.erase(_dec_num(h["$h"]))
			return _ok(null)
		"orphans":
			var cnt := 0
			var unsaved := 0
			var ids := []
			var names := []
			for id in _created.keys():
				var o = instance_from_id(id)
				if o is Node and o.get_parent() == null:
					cnt += 1
					if not _saved_roots.has(id):
						unsaved += 1
						ids.append(str(id))
						names.append(str(o.name) if str(o.name) != "" else o.get_class())
			return _ok({"created_unparented": cnt, "unsaved_roots": unsaved, "handles": _handles.size(),
				"unsaved_root_ids": ids, "unsaved_root_names": names,
				"orphan_nodes": int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))})
		"script_users":
			# Live objects whose script is the one at `path`: every object Python holds, the
			# trees they are in, and the running tree.
			var path := str(op.get("path", ""))
			var seen := {}
			var users := []
			var tops := [get_root()]
			for id in _handles.keys():
				var o = instance_from_id(id)
				if o == null:
					continue
				if o is Node:
					var top: Node = o
					while top.get_parent() != null:
						top = top.get_parent()
					tops.append(top)
				elif o is Object and _uses_script(o, path) and not seen.has(id):
					seen[id] = true
					users.append(o.get_class())
			for top in tops:
				_script_users(top, path, seen, users)
			return _ok(users)
		"wait_frames":
			var physics := bool(op.get("physics", false))
			for k in int(op.get("n", 1)):
				if physics:
					await physics_frame
				else:
					await process_frame
			return _ok(null)
		"flush":
			await process_frame
			await process_frame
			return _ok(null)
		"await_signal":
			var t := _target(op, results)
			if not t[0]:
				return t
			var sig := str(op.get("signal", ""))
			if not t[1].has_signal(sig):
				return _fail("%s has no signal %s" % [t[1].get_class(), sig])
			var wid := _next_waiter
			_next_waiter += 1
			_waiters[wid] = []
			var cb := Callable(self, "_on_signal").bind(wid)
			t[1].connect(sig, cb)
			var frames := int(op.get("max_frames", 600))
			for k in frames:
				if not _waiters[wid].is_empty():
					break
				await process_frame
			if is_instance_valid(t[1]) and t[1].is_connected(sig, cb):
				t[1].disconnect(sig, cb)
			var got: Array = _waiters[wid]
			_waiters.erase(wid)
			if got.is_empty():
				return _fail("signal %s not emitted within %d frames" % [sig, frames])
			return _ok(got[0])
		"bake_navigation":
			var t := _target(op, results)
			if not t[0]:
				return t
			return await _bake_navigation(t[1])
		"register_uids":
			# Files imported by another process (project.import_files) got UIDs this engine has
			# never seen; without them every load of a scene that names one warns "invalid UID".
			var added := 0
			for pair in op.get("uids", []):
				var id := ResourceUID.text_to_id(pair[0])
				if id == ResourceUID.INVALID_ID:
					continue
				if not ResourceUID.has_id(id):
					ResourceUID.add_id(id, pair[1])
					added += 1
				elif ResourceUID.get_id_path(id) != pair[1]:
					ResourceUID.set_id(id, pair[1])
					added += 1
			return _ok(added)
		"bounds":
			var t := _target(op, results)
			if not t[0]:
				return t
			if not (t[1] is Node3D):
				return _fail("bounds needs a Node3D, not %s" % t[1].get_class())
			var acc := [false, AABB()]
			if t[1] is GeometryInstance3D and not (t[1] is GPUParticles3D or t[1] is CPUParticles3D):
				acc = [true, t[1].get_aabb()]
			_bounds(t[1], Transform3D.IDENTITY, bool(op.get("hidden", false)), acc)
			return _ok({"found": acc[0], "aabb": acc[1]})
		"bake_gi":
			var t := _target(op, results)
			if not t[0]:
				return t
			return await _bake_gi(t[1], bool(op.get("debug", false)))
		"editor_bake":
			var t := _target(op, results)
			if not t[0]:
				return t
			return await _editor_bake(t[1], str(op.get("kind", "")), str(op.get("path", "")),
				bool(op.get("overwrite", false)))
		"check_load":
			return _ok(_check_load(op.get("paths", []), op.get("deps", [])))
		"node_info":
			var t := _target(op, results)
			if not t[0]:
				return t
			if not (t[1] is Node):
				return _fail("target is not a Node")
			var n: Node = t[1]
			return _ok({"name": n.name, "class": n.get_class(), "in_tree": n.is_inside_tree(),
				"path": str(n.get_path()) if n.is_inside_tree() else "",
				"parent": n.get_parent(), "owner": n.owner, "scene_file_path": n.scene_file_path,
				"children": n.get_children()})
	return _fail("unknown op " + kind)


func _check_load(paths: Array, deps: Array) -> Dictionary:
	## Load each path bypassing the cache (scenes are also instantiated, scripts must compile)
	## and report, as files.godot_check_load does from a separate process. Errors logged while
	## loading are results here, not failures of the operation.
	var ok := []
	var failed := {}
	var errors := []
	for e in _logger.take():
		_diagnostics.append(e)
	for p in paths:
		p = str(p)
		var why := ""
		var is_script := false
		if not ResourceLoader.exists(p):
			why = "missing"
		else:
			var r = ResourceLoader.load(p, "", ResourceLoader.CACHE_MODE_IGNORE_DEEP)   # dependencies from disk too
			if r == null:
				why = "load() returned null"
			elif r is PackedScene:
				var n = r.instantiate()
				if n == null:
					why = "instantiate"
				else:
					n.free()
			elif p.ends_with(".gd") and r is GDScript:
				is_script = true
				# Inside the editor scripting is off, so can_instantiate() is false for every
				# script that is not @tool: there, only the errors logged while compiling count.
				if _role != "editor" and not r.can_instantiate() and not r.is_abstract():
					why = "does not compile"
		var logged := 0
		for e in _logger.take():
			if e["thread"] == _main_thread and e["kind"] != "warning":
				errors.append("%s: %s (%s:%d)" % [p, e["message"], e["file"], e["line"]])
				logged += 1
			else:
				_diagnostics.append(e)
		if is_script and why.is_empty() and logged > 0:
			why = "does not compile"
		if why.is_empty():
			ok.append(p)
		else:
			failed[p] = why
	var dep := {}
	for p in deps:
		var lst := []
		for d in ResourceLoader.get_dependencies(str(p)):
			lst.append(str(d).get_slice("::", str(d).get_slice_count("::") - 1))
		dep[str(p)] = lst
	return {"ok": ok, "failed": failed, "errors": errors, "dependencies": dep}


func _on_signal(...args: Array) -> void:
	# Variadic (GDScript 4.5+): any argument count, nulls kept. The waiter id is bound last.
	var wid = args.pop_back()
	if _waiters.has(wid):
		_waiters[wid].append(args)


# --- scenes --------------------------------------------------------------------

func _save_scene(op: Dictionary, results: Array) -> Array:
	var t := _target(op, results)
	if not t[0]:
		return t
	if not (t[1] is Node):
		return _fail("target is not a Node")
	var root: Node = t[1]
	var path := str(op.get("path", ""))
	if not _path_ok(op, path):
		return _fail("refusing to save outside res://: " + path)
	var warnings := []
	_own(root, root)
	# Changes to the original children of an instanced scene are only saved when the
	# instance has editable children. Detect them instead of losing them silently.
	var problems := []
	_check_instances(root, root, str(op.get("editable", "auto")), problems, warnings)
	if not problems.is_empty():
		return _fail("scene cannot be saved without losing content: " + "; ".join(problems))
	var ps := PackedScene.new()
	var e := ps.pack(root)
	if e != OK:
		return _fail("pack failed: " + error_string(e))
	# Keep the previous file so a save that fails verification leaves the disk as it was.
	var had_file := FileAccess.file_exists(path)
	var previous := FileAccess.get_file_as_bytes(path) if had_file else PackedByteArray()
	e = ResourceSaver.save(ps, path)
	if e != OK:
		_restore(path, had_file, previous)
		return _fail("save %s failed: %s" % [path, error_string(e)])
	# Post-condition: reload from disk, bypassing the cache, and compare with the live tree.
	var back := ResourceLoader.load(path, "", ResourceLoader.CACHE_MODE_IGNORE)
	if not (back is PackedScene):
		_restore(path, had_file, previous)
		return _fail("save %s: the file does not load back as a PackedScene" % path)
	var inst: Node = back.instantiate()
	if inst == null:
		_restore(path, had_file, previous)
		return _fail("save %s: the saved scene does not instantiate" % path)
	var diffs := []
	_save_path = path
	_save_scene_file = root.scene_file_path   # an opened scene's own sub-resources are fine
	_state_cache.clear()
	_compare_nodes(root, inst, root, ".", diffs)
	inst.free()
	var want := _persistent_connections(root, root)
	var got: int = back.get_state().get_connection_count()
	if want != got:
		diffs.append("%d persistent signal connections in the tree, %d saved" % [want, got])
	if not diffs.is_empty():
		_restore(path, had_file, previous)
		return _fail("saved scene %s differs from the authored tree (the file was left as before): %s" % [
			path, "; ".join(diffs.slice(0, 10))])
	var inherits := str(op.get("inherits", ""))
	if not inherits.is_empty():
		var base_state = back.get_state().get_base_scene_state()
		var got_base := str(base_state.get_path()) if base_state != null else ""
		if got_base != inherits:
			_restore(path, had_file, previous)
			return _fail("saved scene %s no longer inherits %s (saved as %s; the file was left as before)" % [
				path, inherits, "a flat copy" if got_base.is_empty() else "inheriting " + got_base])
	if bool(op.get("track", true)):
		_saved_roots[t[1].get_instance_id()] = true
	if path.begins_with("res://") and ResourceLoader.has_cached(path):
		# The cache still holds the version loaded before this save: without this, scenes
		# that instance or inherit this one later in the session get the old content.
		ResourceLoader.load(path, "", ResourceLoader.CACHE_MODE_REPLACE)
	return _ok(path, warnings)


func _uses_script(o: Object, path: String) -> bool:
	var sc = o.get_script()
	return sc is Script and sc.resource_path == path


func _script_users(n: Node, path: String, seen: Dictionary, users: Array) -> void:
	var id := n.get_instance_id()
	if seen.has(id):
		return
	seen[id] = true
	if _uses_script(n, path):
		users.append(str(n.get_path()) if n.is_inside_tree() else str(n.name))
	for c in n.get_children(true):
		_script_users(c, path, seen, users)


func _persistent_connections(n: Node, root: Node) -> int:
	## Connections PackedScene saves for this scene: CONNECT_PERSIST, between nodes of the
	## scene, minus those that already come from an instanced sub-scene's own file.
	var c := 0
	var inst := _instance_of(n, root)
	for sig in n.get_signal_list():
		for conn in n.get_signal_connection_list(sig["name"]):
			var tgt = conn["callable"].get_object()
			if not (conn["flags"] & CONNECT_PERSIST) or not (tgt is Node):
				continue
			if not (tgt == root or tgt.owner == root or _instance_of(tgt, root) != null):
				continue
			if not (n == root or n.owner == root or inst != null):
				continue
			if inst != null and _instance_of(tgt, root) == inst and _in_scene_state(inst, n, sig["name"], tgt, conn["callable"].get_method()):
				continue
			c += 1
	for ch in n.get_children():
		c += _persistent_connections(ch, root)
	return c


func _instance_of(n: Node, root: Node) -> Node:
	## The instanced sub-scene root `n` belongs to (itself or its owner), or null.
	if n != root and not n.scene_file_path.is_empty():
		return n
	if n.owner != null and n.owner != root and not n.owner.scene_file_path.is_empty():
		return n.owner
	return null


var _state_cache := {}


func _in_scene_state(inst: Node, src: Node, sig: String, tgt: Node, method: String) -> bool:
	if not _state_cache.has(inst.scene_file_path):
		var ps = ResourceLoader.load(inst.scene_file_path)
		var found := {}
		if ps is PackedScene:
			var st: SceneState = ps.get_state()
			for i in st.get_connection_count():
				found["%s|%s|%s|%s" % [st.get_connection_source(i), st.get_connection_signal(i),
					st.get_connection_target(i), st.get_connection_method(i)]] = true
		_state_cache[inst.scene_file_path] = found
	var key := "%s|%s|%s|%s" % [inst.get_path_to(src), sig, inst.get_path_to(tgt), method]
	return _state_cache[inst.scene_file_path].has(key)


func _is_internal(n: Node, root: Node) -> bool:
	## True for the original nodes of an instanced sub-scene (owned by the instance).
	var o := n.owner
	return o != null and o != root and o.is_ancestor_of(n) and not o.scene_file_path.is_empty()


func _own(n: Node, root: Node) -> void:
	## Authored nodes are owned by the root; original nodes of instances keep their owner,
	## so the instance is saved as a reference, not flattened. New children added under an
	## instance are authored nodes and get the root as owner.
	for c in n.get_children():
		if not _is_internal(c, root):
			c.owner = root
		_own(c, root)


func _check_instances(n: Node, root: Node, mode: String, problems: Array, warnings: Array) -> void:
	for c in n.get_children():
		var is_instance := not c.scene_file_path.is_empty() and not _is_internal(c, root)
		if not is_instance or root.is_editable_instance(c):
			_check_instances(c, root, mode, problems, warnings)
			continue
		var ps = ResourceLoader.load(c.scene_file_path)
		if not (ps is PackedScene):
			problems.append("instance %s: cannot load %s" % [root.get_path_to(c), c.scene_file_path])
			continue
		var fresh: Node = ps.instantiate()
		var diffs := []
		_compare_internal(c, fresh, c, fresh, diffs)
		fresh.free()
		var removed := diffs.filter(func(d): return d.begins_with("REMOVED "))
		if not removed.is_empty():
			problems.append("instance %s: %s (removing nodes of an instanced scene cannot be saved)" % [
				root.get_path_to(c), "; ".join(removed.map(func(d): return d.substr(8)))])
			_check_instances(c, root, mode, problems, warnings)
			continue
		if not diffs.is_empty():
			if mode == "auto":
				root.set_editable_instance(c, true)
				warnings.append({"kind": "editable_instance", "message":
					"instance %s now has editable children so changes to its original nodes are saved (%s)" % [
						root.get_path_to(c), "; ".join(diffs.slice(0, 5))]})
			else:
				problems.append("instance %s has changed original nodes (%s)" % [
					root.get_path_to(c), "; ".join(diffs.slice(0, 5))])
		_check_instances(c, root, mode, problems, warnings)


func _compare_internal(live: Node, fresh: Node, live_inst: Node, fresh_inst: Node, diffs: Array) -> void:
	for fc in fresh.get_children():
		if fc.owner != fresh_inst:
			continue
		var p := fresh_inst.get_path_to(fc)
		var lc := live_inst.get_node_or_null(p)
		if lc == null:
			diffs.append("REMOVED original node %s was removed" % p)
			continue
		_compare_props(lc, fc, str(p), diffs)
		_compare_internal(lc, fc, live_inst, fresh_inst, diffs)


func _compare_nodes(live: Node, loaded: Node, root: Node, p: String, diffs: Array) -> void:
	if live.get_class() != loaded.get_class():
		diffs.append("%s is %s, saved as %s" % [p, live.get_class(), loaded.get_class()])
		return
	_compare_props(live, loaded, p, diffs)
	var lg := _user_groups(live)
	var sg := _user_groups(loaded)
	if lg != sg:
		diffs.append("%s groups are %s, saved as %s (use add_to_group(name, true) for groups that should be saved)" % [p, lg, sg])
	for c in live.get_children():
		var lc := loaded.get_node_or_null(NodePath(c.name))
		var cp: String = str(c.name) if p == "." else p + "/" + str(c.name)
		if lc == null:
			diffs.append("node %s missing after save" % cp)
			continue
		_compare_nodes(c, lc, root, cp, diffs)
	for lc in loaded.get_children():
		if live.get_node_or_null(NodePath(lc.name)) == null:
			var lp: String = str(lc.name) if p == "." else p + "/" + str(lc.name)
			diffs.append("node %s comes back after save: it belongs to the inherited or instanced scene, and a scene cannot remove or rename the nodes it inherits" % lp)


func _user_groups(n: Node) -> Array:
	var g := []
	for name in n.get_groups():
		if not str(name).begins_with("_"):
			g.append(str(name))
	g.sort()
	return g


var _save_path := ""
var _save_scene_file := ""


func _restore(path: String, had_file: bool, previous: PackedByteArray) -> void:
	if had_file:
		var f := FileAccess.open(path, FileAccess.WRITE)
		if f != null:
			f.store_buffer(previous)
			f.close()
	else:
		DirAccess.remove_absolute(ProjectSettings.globalize_path(path))


func _compare_props(a: Object, b: Object, p: String, diffs: Array) -> void:
	for d in a.get_property_list():
		if not (d["usage"] & PROPERTY_USAGE_STORAGE):
			continue
		var name: String = d["name"]
		if name in ["owner", "unique_name_in_owner", "scene_file_path"]:
			continue
		var av = a.get(name)
		if av is Resource and av.resource_path.contains("::") and not _save_path.is_empty():
			# A sub-resource of another file (an imported model's mesh, another scene's
			# material) must stay a reference; saving an embedded copy breaks reimport.
			var src: String = av.resource_path.get_slice("::", 0)
			var bv = b.get(name)
			if src != _save_path and src != _save_scene_file and (not (bv is Resource) or bv.resource_path != av.resource_path):
				diffs.append("%s:%s would be saved as an embedded copy of %s (instance the scene with " % [
					p, name, av.resource_path] + "PackedScene.GEN_EDIT_STATE_INSTANCE so only overrides are saved)")
				continue
		if name == "anchors_preset" and a is Control and _same_anchors(a, b):
			# The preset is a label for the four anchors, which are compared on their own. A
			# Control subclass with no parent Control (a scene root, a child of a CanvasLayer) has
			# its layout_mode equal to the class default, so it is not written, and outside the
			# editor it reads back as preset 0 after loading. The editor writes, loads and keeps
			# the same file.
			continue
		if not _same(a.get(name), b.get(name), 2):
			diffs.append("%s:%s is %s, saved as %s" % [p, name, _show(a.get(name)), _show(b.get(name))])


func _same_anchors(a: Control, b: Control) -> bool:
	for s in [SIDE_LEFT, SIDE_TOP, SIDE_RIGHT, SIDE_BOTTOM]:
		if a.get_anchor(s) != b.get_anchor(s):
			return false
	return true


func _both_numeric(a, b) -> bool:
	return typeof(a) in [TYPE_INT, TYPE_FLOAT] and typeof(b) in [TYPE_INT, TYPE_FLOAT]


func _both_text(a, b) -> bool:
	const T := [TYPE_STRING, TYPE_STRING_NAME, TYPE_NODE_PATH]
	return typeof(a) in T and typeof(b) in T


# Baking a navigation region that is only being authored. Godot parses source geometry
# with global transforms, so the region must be inside a SceneTree. The authored tree is not
# put there (its scripts would run): a copy without scripts (Node.DUPLICATE_GROUPS only: no
# scripts, no signals, no re-instancing of sub-scenes) of the whole authored tree is added
# under the root for two frames (so CSG and other deferred geometry is built), the copy of
# the region is baked synchronously, and the copy is freed. The copy shares the region's
# NavigationMesh / NavigationPolygon resource, so the result lands in the authored scene.
func _bake_navigation(region: Object) -> Array:
	var is3d := region is NavigationRegion3D
	if not is3d and not (region is NavigationRegion2D):
		return _fail("%s is not a NavigationRegion3D or NavigationRegion2D" % region.get_class())
	var res: Resource = region.navigation_mesh if is3d else region.navigation_polygon
	if res == null:
		return _fail("%s has no %s to bake into" % [region.name, "navigation_mesh" if is3d else "navigation_polygon"])
	var target: Node = region
	var copy: Node = null
	if not region.is_inside_tree():
		var top: Node = region
		while top.get_parent() != null:
			top = top.get_parent()
		var rel := top.get_path_to(region)
		copy = top.duplicate(Node.DUPLICATE_GROUPS)
		get_root().add_child(copy)
		target = copy.get_node(rel)
		var copied: Resource = target.navigation_mesh if is3d else target.navigation_polygon
		if copied != res:
			_release_copy(copy)
			return _fail("the copy of %s does not share its navigation resource" % region.name)
		# Two frames, as the flush op: CSG queues its mesh rebuild as a deferred call on entering
		# the tree, which runs after the first process_frame signal.
		await process_frame
		await process_frame
	if is3d:
		target.bake_navigation_mesh(false)
	else:
		target.bake_navigation_polygon(false)
	var via_copy := copy != null
	if via_copy:
		_release_copy(copy)   # a freed Object compares equal to null: use via_copy from here
	return _ok({"polygons": res.get_polygon_count(), "vertices": res.get_vertices().size(), "in_tree": not via_copy})


# The box around every mesh-like GeometryInstance3D below `node`, in `node`'s own space (its
# transform is not applied; children's are). Particles are skipped: their AABB is a visibility
# box, not geometry. Works on authored nodes outside the tree (no global transforms needed).
func _bounds(node: Node, xf: Transform3D, hidden: bool, acc: Array) -> void:
	for child in node.get_children():
		if not (child is Node3D):
			continue
		if not hidden and not child.visible:
			continue
		var cxf: Transform3D = xf * child.transform
		if child is GeometryInstance3D and not (child is GPUParticles3D or child is CPUParticles3D):
			var box: AABB = cxf * child.get_aabb()
			if box.size != Vector3.ZERO or child.get_aabb().size != Vector3.ZERO:
				acc[1] = acc[1].merge(box) if acc[0] else box
				acc[0] = true
		_bounds(child, cxf, hidden, acc)


# VoxelGI bakes need the real renderer: the distance field is read back from the GPU, so a
# headless bake produces data that cannot be saved. As with navigation, an authored (not in a
# tree) VoxelGI is baked through a script-less copy of its whole tree, added under the root for
# two frames. VoxelGI.bake() makes a new VoxelGIData, so the settings of the data already on
# the node (energy, bias, propagation, ...) are copied onto it before it is assigned.
const _GI_DATA_PROPS := ["dynamic_range", "energy", "bias", "normal_bias", "propagation",
	"interior", "use_two_bounces"]

func _bake_gi(gi: Object, debug: bool) -> Array:
	if not (gi is VoxelGI):
		return _fail("%s is not a VoxelGI" % gi.get_class())
	if DisplayServer.get_name() == "headless":
		return _fail("baking VoxelGI needs the real renderer (render=True)")
	var old: VoxelGIData = gi.data
	var target: Node = gi
	var copy: Node = null
	if not gi.is_inside_tree():
		var top: Node = gi
		while top.get_parent() != null:
			top = top.get_parent()
		var rel := top.get_path_to(gi)
		copy = top.duplicate(Node.DUPLICATE_GROUPS)
		get_root().add_child(copy)
		target = copy.get_node(rel)
		await process_frame
		await process_frame
	var t0 := Time.get_ticks_msec()
	target.bake(null, debug)
	var ms := Time.get_ticks_msec() - t0
	var data: VoxelGIData = target.data
	if copy != null:
		_release_copy(copy)
	if data == null:
		return _fail("VoxelGI.bake() produced no data")
	if old != null:
		for p in _GI_DATA_PROPS:
			data.set(p, old.get(p))
	gi.data = data
	# 16 bytes of data per cell; a bake that found nothing still has its root cell.
	var cells := data.get_data_cells().size() / 16
	return _ok({"data": data, "ms": ms, "octree_bytes": data.get_octree_cells().size(), "cells": cells,
		"bounds": data.get_bounds(), "empty": cells <= 1})


func _release_copy(copy: Node) -> void:
	if copy.get_parent() != null:
		copy.get_parent().remove_child(copy)
	copy.free()



# --- editor bakes: LightmapGI and OccluderInstance3D (editor role only) ---------------------
# Godot binds no bake method for these: LightmapGI::bake and OccluderInstance3D::bake_scene are
# called only by their editor plugins. Each plugin owns a Bake button in the 3D toolbar whose
# child file dialog calls the plugin's _bake_select_file(path) through file_selected. The
# plugin is found through the button's `pressed -> _bake` connection (not its translated
# label), made to edit the node with EditorInterface.edit_node, and the bake runs by emitting
# file_selected with the save path: the same code path as the Bake button plus the dialog.
const _BAKE := {
	"lightmap": {"node": "LightmapGI", "plugin": "LightmapGIEditorPlugin", "ext": "lmbake", "prop": "light_data"},
	"occluder": {"node": "OccluderInstance3D", "plugin": "OccluderInstance3DEditorPlugin", "ext": "occ", "prop": "occluder"},
}

func _editor_bake(node: Object, kind: String, path: String, overwrite: bool) -> Array:
	if not _BAKE.has(kind):
		return _fail("unknown bake kind %s" % kind)
	var k: Dictionary = _BAKE[kind]
	if not node.is_class(k["node"]):
		return _fail("%s is a %s, not a %s" % [node, node.get_class(), k["node"]])
	var ei = Engine.get_singleton("EditorInterface")
	var scene_root: Node = ei.get_edited_scene_root()
	if scene_root == null or not (node == scene_root or scene_root.is_ancestor_of(node)):
		return _fail("%s is not in the scene of the current tab: open its scene with editor.edit_scene() first" % node.name)
	var old: Resource = node.get(k["prop"])
	var old_path := ""
	if old != null and old.resource_path.begins_with("res://") and not old.resource_path.contains("::"):
		old_path = old.resource_path
	if path.is_empty():
		path = old_path
	if path.is_empty():
		if scene_root.scene_file_path.is_empty():
			return _fail("the scene has no file yet, so there is no default save path: save the scene first or pass path=")
		path = scene_root.scene_file_path.get_basename() + "." + k["ext"]
	if not path.begins_with("res://") or path.get_extension() != k["ext"]:
		return _fail("the %s bake path must be a res:// path ending in .%s, not %s" % [kind, k["ext"], path])
	var guarded := [path]
	if kind == "lightmap":
		guarded.append(path.get_basename() + ".exr")     # the lightmap texture LightmapGI writes next to it
	if path != old_path and not overwrite:
		for g in guarded:
			if FileAccess.file_exists(g):
				return _fail("%s exists and is not this node's baked data: pass overwrite=True to replace it" % g)
	var button: BaseButton = null
	var dialog: Window = null
	for d in ei.get_base_control().find_children("*", "EditorFileDialog", true, false):
		var b = d.get_parent()
		if b is BaseButton:
			for c in b.get_signal_connection_list("pressed"):
				var o = c["callable"].get_object()
				if o != null and o.get_class() == k["plugin"]:
					button = b
					dialog = d
	if dialog == null:
		return _fail("the editor's %s bake tool was not found (%s has no Bake button with a file dialog in this Godot version)" % [kind, k["plugin"]])
	ei.edit_node(node)
	await process_frame
	await process_frame
	if button.disabled:
		var why: String = button.tooltip_text if not button.tooltip_text.is_empty() else "its Bake button is disabled"
		var hint := " (open the editor with its window: gd.open_editor(path, headless=False))" if DisplayServer.get_name() == "headless" else ""
		return _fail("the editor cannot bake %s here: %s%s" % [kind, why, hint])
	var mtime_before := FileAccess.get_modified_time(path) if FileAccess.file_exists(path) else 0
	var shown_before := {}
	for w in get_root().find_children("*", "AcceptDialog", true, false):
		if w.visible:
			shown_before[w] = true
	var t0 := Time.get_ticks_msec()
	dialog.file_selected.emit(path)
	var ms := Time.get_ticks_msec() - t0
	# Godot bug (4.5 to 4.8, main.cpp): with a --script main loop, the editor constructs a
	# SceneTree first, which keeps SceneTree::singleton after the script's tree replaces it.
	# ProgressDialog::_reparent_and_show reads that tree's root, which is in no tree, and logs
	# "current_window is null" at each progress step. Only the progress window is affected.
	var keep: Array = []
	var bug := 0
	for e in _logger.take():
		if e["thread"] == _main_thread and str(e["file"]).ends_with("progress_dialog.cpp") \
				and str(e["function"]) == "_reparent_and_show":
			bug += 1
		else:
			keep.append(e)
	_logger.put_back(keep)
	var messages: Array = []
	for w in get_root().find_children("*", "AcceptDialog", true, false):
		if w.visible and not shown_before.has(w) and w != dialog:
			messages.append(w.dialog_text)
			w.hide()
	if dialog.visible:
		dialog.hide()
		messages.append("the editor asked for a save path")
	var res: Resource = node.get(k["prop"])
	if not messages.is_empty():
		# OccluderInstance3D::bake_scene clears the node's occluder before saving and does not
		# put it back when the save fails: restore what the node had.
		if res != old:
			node.set(k["prop"], old)
		return _fail("the editor's %s bake failed: %s" % [kind, " / ".join(messages).replace("\n", " ")])
	# A re-bake may update the node's resource in place (OccluderInstance3D reuses its
	# ArrayOccluder3D), so what proves the bake is the resource's path and a newly written file.
	var written := FileAccess.file_exists(path) and (mtime_before == 0 or FileAccess.get_modified_time(path) >= mtime_before)
	if res == null or res.resource_path != path or not written:
		if res != old:
			node.set(k["prop"], old)
		return _fail("the %s bake reported no error, but %s.%s is %s (path %s), not a resource saved at %s" % [
			kind, node.name, k["prop"], res, res.resource_path if res != null else "-", path])
	ei.mark_scene_as_unsaved()
	var info := {"path": path, "ms": ms, k["prop"]: res}
	if kind == "lightmap":
		info["users"] = res.get_user_count()
		info["textures"] = res.lightmap_textures.size()
	else:
		info["vertices"] = res.vertices.size()
		info["triangles"] = res.indices.size() / 3
	var warns: Array = []
	if bug > 0:
		warns.append({"kind": "engine_bug", "message": ("the %s bake succeeded (checked), but Godot logged %d " +
			"'current_window is null' errors from its progress window: a Godot bug when the editor runs with a " +
			"--script main loop (main.cpp leaves SceneTree::singleton on a discarded tree). Only the progress " +
			"window is affected.") % [kind, bug]})
	return _ok(info, warns)

# Control.layout_mode reads back from the parent, not from what was set (Control::_get_layout_mode):
# 3 (uncontrolled) with no parent Control, 2 (container) under a Container, otherwise the stored
# mode. Godot still stores the requested 0/1 when there is no parent Control and uses it once the
# node is under one, so that read-back is not an adjustment. Returns "" (no warning), a specific
# warning, or null (use the generic warning).
func _layout_mode_note(c: Control, requested: int):
	var pc := c.get_parent_control()
	if pc == null:
		if requested == 0 or requested == 1:
			return ""
		return ("%s.layout_mode: %d (Container) only applies under a Container; %s has no parent Control, " +
			"so Godot reports 3 (uncontrolled)") % [c.get_class(), requested, c.name]
	if pc is Container:
		return ("%s.layout_mode: %s is inside the %s %s, which positions its children, so layout_mode is " +
			"always 2 there and %d is ignored, as are anchors and offsets set on it") % [
			c.get_class(), c.name, pc.get_class(), pc.name, requested]
	return null


func _is_null(v) -> bool:
	return typeof(v) == TYPE_NIL or (typeof(v) == TYPE_OBJECT and v == null)


func _same(a, b, depth: int = 0) -> bool:
	if _is_null(a) or _is_null(b):
		# An object property set to null reads back as a null Object, not as NIL.
		return _is_null(a) and _is_null(b)
	if _both_numeric(a, b):
		return a == b or is_equal_approx(float(a), float(b)) or (is_nan(float(a)) and is_nan(float(b)))
	if _both_text(a, b):
		return str(a) == str(b)
	if typeof(a) != typeof(b):
		return false
	match typeof(a):
		TYPE_OBJECT:
			if a == null or b == null:
				return a == b
			if a == b:
				return true
			if a.get_class() != b.get_class():
				return false
			if a is Resource:
				if not a.resource_path.is_empty() and not a.resource_path.contains("::"):
					return a.resource_path == b.resource_path
				if depth <= 0:
					return true
				var d := []
				_compare_props(a, b, "", d)
				return d.is_empty()
			return true
		TYPE_ARRAY:
			if a.size() != b.size():
				return false
			for i in a.size():
				if not _same(a[i], b[i], depth):
					return false
			return true
		TYPE_DICTIONARY:
			if a.size() != b.size():
				return false
			for k in a:
				if not b.has(k) or not _same(a[k], b[k], depth):
					return false
			return true
	if a == b:
		return true
	if STRUCTS.has(typeof(a)) and typeof(a) not in [TYPE_VECTOR2I, TYPE_VECTOR3I, TYPE_VECTOR4I, TYPE_RECT2I, TYPE_PROJECTION]:
		return a.is_equal_approx(b)
	return str(a) == str(b)


func _show(v) -> String:
	if v is Object:
		if v == null:
			return "null"
		if v is Resource and not v.resource_path.is_empty():
			return "%s(%s)" % [v.get_class(), v.resource_path]
		return v.get_class()
	return var_to_str(v).left(200)


var _class_props := {}   # engine class -> {property name: true}, from ClassDB


func _has_prop(o: Object, p: String) -> bool:
	## For an indexed path such as "transform:origin:y" the property is the first part.
	p = p.get_slice(":", 0)
	# Engine-class properties: a ClassDB lookup. Script, dynamic (shader_parameter/...,
	# metadata/...) and unregistered-class properties: the instance's own list.
	var cls := o.get_class()
	var known = _class_props.get(cls)
	if known == null:
		known = {}
		if ClassDB.class_exists(cls):
			for d in ClassDB.class_get_property_list(cls):
				known[d["name"]] = true
		_class_props[cls] = known
	if known.has(p):
		return true
	for d in o.get_property_list():
		if d["name"] == p:
			return true
	return false


# --- variants ------------------------------------------------------------------
# Wire format (protocol 3): ints "i:<decimal>", floats "d:<int64 bit pattern>" (exact,
# includes NaN and infinity), strings "s:", StringName "sn:", NodePath "np:"; structs
# {"type", "args"} with every number tagged; numeric packed arrays {"type", "raw"} as base64 of
# their little-endian bytes (vector and colour arrays add "f": bytes per component);
# PackedByteArray as base64;
# typed containers carry their element types; objects travel as handles {"$h": id}.

func _wrap(o: Object) -> Dictionary:
	var id := o.get_instance_id()
	_handles[id] = o
	_known[id] = o.get_class()
	var kind := "node" if o is Node else ("ref" if o is RefCounted else "obj")
	var cls := o.get_class()
	var h := {"$h": "i:" + String.num_int64(id), "class": cls, "kind": kind}
	if not _chain_sent.has(cls):
		# First handle of this class in the session: its ancestors, so Python can bind an
		# object of a class its bindings lack (EditorNode, IPUnix) as the nearest one it has.
		_chain_sent[cls] = true
		h["chain"] = _ancestors(o, cls)
	if o is Resource and not o.resource_path.is_empty():
		h["path"] = o.resource_path
	var s = o.get_script()
	if s is Script:
		var g := str(s.get_global_name())
		if not g.is_empty():
			h["script_class"] = g
		if not s.resource_path.is_empty():
			h["script"] = s.resource_path
	return h


var _chain_sent := {}


func _ancestors(o: Object, cls: String) -> Array:
	var out := []
	var p := cls
	if not ClassDB.class_exists(p):
		# Not registered at all: the deepest registered class the object is.
		var depth := -1
		for c in ClassDB.get_class_list():
			if o.is_class(c):
				var d := 0
				var q := String(c)
				while not q.is_empty():
					d += 1
					q = ClassDB.get_parent_class(q)
				if d > depth:
					depth = d
					p = c
		out.append(p)
	p = ClassDB.get_parent_class(p) if out.is_empty() else ClassDB.get_parent_class(out[0])
	while not p.is_empty():
		out.append(p)
		p = ClassDB.get_parent_class(p)
	return out


func _enc_num(v) -> String:
	if typeof(v) == TYPE_INT:
		return "i:" + String.num_int64(v)   # 4.5 formats INT64_MIN with "%d" as "--9..."
	var pb := PackedByteArray()
	pb.resize(8)
	pb.encode_double(0, float(v))
	return "d:" + String.num_int64(pb.decode_s64(0))


func _dec_num(v):
	if v is String:
		if v.begins_with("i:"):
			return v.substr(2).to_int()
		if v.begins_with("d:"):
			var pb := PackedByteArray()
			pb.resize(8)
			pb.encode_s64(0, v.substr(2).to_int())
			return pb.decode_double(0)
	if v is float:
		return v
	_decode_error = "expected a tagged number, got %s" % str(v)
	return 0


func _type_desc(builtin: int, cls: StringName, script) -> Dictionary:
	var d := {"b": builtin, "c": str(cls)}
	if script is Script:
		d["s"] = script.resource_path
		if script.resource_path.is_empty():
			d["anonymous_script"] = true
	return d


func _enc(v):
	match typeof(v):
		TYPE_NIL, TYPE_BOOL:
			return v
		TYPE_INT, TYPE_FLOAT:
			return _enc_num(v)
		TYPE_STRING:
			return "s:" + v
		TYPE_STRING_NAME:
			return "sn:" + v
		TYPE_NODE_PATH:
			return "np:" + str(v)
		TYPE_OBJECT:
			if v == null or not is_instance_valid(v):
				return null
			return _wrap(v)
		TYPE_ARRAY:
			var out := []
			for e in v:
				out.append(_enc(e))
			if v.is_typed():
				return {"type": "Array", "of": _type_desc(v.get_typed_builtin(), v.get_typed_class_name(),
					v.get_typed_script()), "args": out}
			return out
		TYPE_DICTIONARY:
			var args := []
			for k in v:
				args.append(_enc(k))
				args.append(_enc(v[k]))
			var d := {"type": "Dictionary", "args": args}
			if v.is_typed():
				d["key"] = _type_desc(v.get_typed_key_builtin(), v.get_typed_key_class_name(), v.get_typed_key_script())
				d["value"] = _type_desc(v.get_typed_value_builtin(), v.get_typed_value_class_name(), v.get_typed_value_script())
			return d
		TYPE_PACKED_BYTE_ARRAY:
			# raw_to_base64 logs an engine error for empty input: encode that case directly.
			return {"type": "PackedByteArray", "b64": Marshalls.raw_to_base64(v) if not v.is_empty() else ""}
		TYPE_PACKED_INT32_ARRAY, TYPE_PACKED_INT64_ARRAY, TYPE_PACKED_FLOAT32_ARRAY, TYPE_PACKED_FLOAT64_ARRAY:
			return {"type": type_string(typeof(v)), "raw": _b64(v.to_byte_array())}
		TYPE_PACKED_STRING_ARRAY:
			return {"type": "PackedStringArray", "args": Array(v)}
		TYPE_RID:
			return {"type": "RID", "id": "i:" + String.num_int64(v.get_id())}
		TYPE_CALLABLE:
			var c: Callable = v
			if c.is_standard() and c.get_object() != null and is_instance_valid(c.get_object()) and c.get_bound_arguments_count() == 0:
				return {"type": "Callable", "object": _wrap(c.get_object()), "method": "sn:" + str(c.get_method())}
			return {"type": "Callable", "opaque": str(v)}
		TYPE_SIGNAL:
			return {"type": "Signal", "opaque": str(v)}
	if PACKED_FLAT.has(typeof(v)):
		# Colours are always 32-bit floats; vectors use real_t (64-bit in double builds).
		var f := 4 if typeof(v) == TYPE_PACKED_COLOR_ARRAY or not OS.has_feature("double") else 8
		return {"type": type_string(typeof(v)), "f": f, "raw": _b64(v.to_byte_array())}
	if STRUCTS.has(typeof(v)):
		var n = JSON.from_native(v)
		var out := []
		for e in n["args"]:
			out.append(_enc_num(e))
		return {"type": n["type"], "args": out}
	return {"type": type_string(typeof(v)), "opaque": str(v)}


var _TYPE_BY_NAME := {}


func _type_id(name: String) -> int:
	if _TYPE_BY_NAME.is_empty():
		for t in TYPE_MAX:
			_TYPE_BY_NAME[type_string(t)] = t
	return _TYPE_BY_NAME.get(name, -1)


func _desc_args(d) -> Array:
	## [builtin, class_name, script] for typed container constructors.
	if not (d is Dictionary):
		_decode_error = "bad container element type"
		return [TYPE_NIL, &"", null]
	var script = null
	var sp := str(d.get("s", ""))
	if bool(d.get("anonymous_script", false)):
		_decode_error = "cannot send a container typed with a script that has no file"
		return [TYPE_NIL, &"", null]
	var cls := StringName(str(d.get("c", "")))
	if not sp.is_empty():
		script = load(sp)
		if not (script is Script):
			_decode_error = "cannot load element script " + sp
			return [TYPE_NIL, &"", null]
		cls = script.get_instance_base_type()
	return [int(d.get("b", 0)), cls, script]


func _dec(v, results: Array):
	if v is String:
		if v.begins_with("s:"):
			return v.substr(2)
		if v.begins_with("sn:"):
			return StringName(v.substr(3))
		if v.begins_with("np:"):
			return NodePath(v.substr(3))
		if v.begins_with("i:") or v.begins_with("d:"):
			return _dec_num(v)
		_decode_error = "untagged string on the wire: " + v.left(40)
		return null
	if v is Array:
		var out := []
		for e in v:
			out.append(_dec(e, results))
		return out
	if v is Dictionary:
		if v.has("$h"):
			var id: int = _dec_num(v["$h"]) if v["$h"] is String else int(v["$h"])
			if not _handles.has(id) or not is_instance_valid(_handles[id]):
				_stale = {"handle": id, "class": _known.get(id, str(v.get("class", "")))}
				_decode_error = "stale handle %d (%s was freed or released)" % [id, _stale["class"]]
				return null
			return _handles[id]
		if v.has("$r"):
			var i := int(v["$r"])
			if i < 0 or i >= results.size():
				_decode_error = "bad result reference %d" % i
				return null
			return results[i]
		var t := str(v.get("type", ""))
		if v.has("opaque"):
			_decode_error = "%s values cannot be sent to the engine" % t
			return null
		match t:
			"RID":
				return rid_from_int64(_dec_num(v.get("id", "i:0")))
			"Callable":
				var obj = _dec(v.get("object"), results)
				var m = _dec(v.get("method", "sn:"), results)
				if not _decode_error.is_empty():
					return null
				if not (obj is Object) or obj == null:
					_decode_error = "Callable needs a live object"
					return null
				return Callable(obj, StringName(m))
			"Array":
				var out := []
				for e in v.get("args", []):
					out.append(_dec(e, results))
				if v.has("of"):
					var da := _desc_args(v["of"])
					if not _decode_error.is_empty():
						return null
					return Array(out, da[0], da[1], da[2])
				return out
			"Dictionary":
				var d := {}
				var a: Array = v.get("args", [])
				if a.size() % 2 != 0:
					_decode_error = "dictionary needs key/value pairs"
					return null
				for j in range(0, a.size(), 2):
					d[_dec(a[j], results)] = _dec(a[j + 1], results)
				if v.has("key"):
					var dk := _desc_args(v["key"])
					var dv := _desc_args(v["value"])
					if not _decode_error.is_empty():
						return null
					return Dictionary(d, dk[0], dk[1], dk[2], dv[0], dv[1], dv[2])
				return d
			"PackedByteArray":
				return Marshalls.base64_to_raw(str(v.get("b64", "")))
			"PackedStringArray":
				return PackedStringArray(v.get("args", []))
		var tid := _type_id(t)
		if tid < 0:
			_decode_error = "unknown type " + t
			return null
		if v.has("raw"):
			return _dec_raw(tid, t, v)
		var nums := []
		for e in v.get("args", []):
			nums.append(_dec_num(e))
		if not _decode_error.is_empty():
			return null
		match tid:
			TYPE_PACKED_INT32_ARRAY:
				return PackedInt32Array(nums)
			TYPE_PACKED_INT64_ARRAY:
				return PackedInt64Array(nums)
			TYPE_PACKED_FLOAT32_ARRAY:
				return PackedFloat32Array(nums)
			TYPE_PACKED_FLOAT64_ARRAY:
				return PackedFloat64Array(nums)
		if PACKED_FLAT.has(tid):
			var w: int = PACKED_FLAT[tid]
			if nums.size() % w != 0:
				_decode_error = "%s needs a multiple of %d numbers" % [t, w]
				return null
			var out = type_convert([], tid)
			for k in range(0, nums.size(), w):
				match tid:
					TYPE_PACKED_VECTOR2_ARRAY: out.append(Vector2(nums[k], nums[k + 1]))
					TYPE_PACKED_VECTOR3_ARRAY: out.append(Vector3(nums[k], nums[k + 1], nums[k + 2]))
					TYPE_PACKED_VECTOR4_ARRAY: out.append(Vector4(nums[k], nums[k + 1], nums[k + 2], nums[k + 3]))
					TYPE_PACKED_COLOR_ARRAY: out.append(Color(nums[k], nums[k + 1], nums[k + 2], nums[k + 3]))
			return out
		if STRUCTS.has(tid):
			var r = JSON.to_native({"type": t, "args": nums})
			if typeof(r) != tid:
				_decode_error = "bad %s value" % t
				return null
			return r
		_decode_error = "unsupported type " + t
		return null
	return v  # null, bool


func _b64(b: PackedByteArray) -> String:
	# raw_to_base64 logs an engine error for empty input.
	return Marshalls.raw_to_base64(b) if not b.is_empty() else ""


func _dec_raw(tid: int, t: String, v: Dictionary):
	var b := Marshalls.base64_to_raw(str(v["raw"])) if not str(v["raw"]).is_empty() else PackedByteArray()
	match tid:
		TYPE_PACKED_INT32_ARRAY:
			return b.to_int32_array()
		TYPE_PACKED_INT64_ARRAY:
			return b.to_int64_array()
		TYPE_PACKED_FLOAT32_ARRAY:
			return b.to_float32_array()
		TYPE_PACKED_FLOAT64_ARRAY:
			return b.to_float64_array()
	if not PACKED_FLAT.has(tid):
		_decode_error = "%s cannot travel as raw bytes" % t
		return null
	var w: int = PACKED_FLAT[tid]
	var f := int(v.get("f", 4))
	if f != 4 and f != 8 or b.size() % (w * f) != 0:
		_decode_error = "%s: %d bytes is not a whole number of %d x %d-byte elements" % [t, b.size(), w, f]
		return null
	var native := 4 if tid == TYPE_PACKED_COLOR_ARRAY or not OS.has_feature("double") else 8
	if f == native:
		match tid:
			TYPE_PACKED_VECTOR2_ARRAY: return b.to_vector2_array()
			TYPE_PACKED_VECTOR3_ARRAY: return b.to_vector3_array()
			TYPE_PACKED_VECTOR4_ARRAY: return b.to_vector4_array()
			TYPE_PACKED_COLOR_ARRAY: return b.to_color_array()
	var nums = b.to_float32_array() if f == 4 else b.to_float64_array()
	var out = type_convert([], tid)
	for k in range(0, nums.size(), w):
		match tid:
			TYPE_PACKED_VECTOR2_ARRAY: out.append(Vector2(nums[k], nums[k + 1]))
			TYPE_PACKED_VECTOR3_ARRAY: out.append(Vector3(nums[k], nums[k + 1], nums[k + 2]))
			TYPE_PACKED_VECTOR4_ARRAY: out.append(Vector4(nums[k], nums[k + 1], nums[k + 2], nums[k + 3]))
			TYPE_PACKED_COLOR_ARRAY: out.append(Color(nums[k], nums[k + 1], nums[k + 2], nums[k + 3]))
	return out


# --- MultiMesh instances ----------------------------------------------------------
# The headless (dummy) renderer that sessions run on drops MultiMesh per-instance data:
# set_instance_transform() and set_instance_color() do nothing and the scene saves no instances.
# The `buffer` property is kept and saved, so instance calls from Python edit the buffer:
# per instance 12 floats for a 3D transform (rows of [basis | origin]) or 8 for 2D, then 4 for
# the colour and 4 for custom data when enabled. Instances never set are identity transforms,
# white and zero custom data. Calls made by game scripts in a play session are not redirected.

func _mm_layout(mm: MultiMesh) -> Array:
	var t := 12 if mm.transform_format == MultiMesh.TRANSFORM_3D else 8
	var c := 4 if mm.use_colors else 0
	return [t + c + (4 if mm.use_custom_data else 0), t, t + c]


func _mm_load(mm: MultiMesh) -> void:
	if _mm == mm:
		return
	_mm_flush()
	var lay := _mm_layout(mm)
	var stride: int = lay[0]
	var n := mm.instance_count
	_mm_buf = mm.buffer
	if _mm_buf.size() != n * stride:
		_mm_buf = PackedFloat32Array()
		_mm_buf.resize(n * stride)
		for i in n:
			var o := i * stride
			if stride >= 12 and lay[1] == 12:
				_mm_buf[o] = 1.0
				_mm_buf[o + 5] = 1.0
				_mm_buf[o + 10] = 1.0
			else:
				_mm_buf[o] = 1.0
				_mm_buf[o + 5] = 1.0
			if mm.use_colors:
				for k in 4:
					_mm_buf[o + lay[1] + k] = 1.0
	_mm = mm
	_mm_dirty = false


func _mm_flush() -> void:
	if _mm != null and _mm_dirty and is_instance_valid(_mm):
		_mm.buffer = _mm_buf
	_mm = null
	_mm_buf = PackedFloat32Array()
	_mm_dirty = false


func _mm_call(mm: MultiMesh, method: String, args: Array) -> Array:
	var is3d := mm.transform_format == MultiMesh.TRANSFORM_3D
	var want := 2 if method.begins_with("set_") else 1
	if args.size() != want or typeof(args[0]) != TYPE_INT:
		return _fail("MultiMesh.%s expects %d argument(s), the first an instance index" % [method, want])
	var i: int = args[0]
	if i < 0 or i >= mm.instance_count:
		return _fail("MultiMesh.%s: instance %d is out of range (instance_count is %d; set instance_count first)" % [
			method, i, mm.instance_count])
	if method.ends_with("_transform") and not is3d or method.ends_with("_2d") and is3d:
		return _fail("MultiMesh.%s does not match transform_format %s" % [method, "TRANSFORM_3D" if is3d else "TRANSFORM_2D"])
	if method.ends_with("_color") and not mm.use_colors:
		return _fail("MultiMesh.%s needs use_colors = true (set it before instance_count)" % method)
	if method.ends_with("_custom_data") and not mm.use_custom_data:
		return _fail("MultiMesh.%s needs use_custom_data = true (set it before instance_count)" % method)
	_mm_load(mm)
	var lay := _mm_layout(mm)
	var o: int = i * int(lay[0])
	var v = args[1] if want == 2 else null
	match method:
		"set_instance_transform":
			if typeof(v) != TYPE_TRANSFORM3D:
				return _fail("MultiMesh.set_instance_transform expects a Transform3D")
			var b: Basis = v.basis
			var rows := [b.x.x, b.y.x, b.z.x, v.origin.x, b.x.y, b.y.y, b.z.y, v.origin.y,
				b.x.z, b.y.z, b.z.z, v.origin.z]
			for k in 12:
				_mm_buf[o + k] = rows[k]
		"set_instance_transform_2d":
			if typeof(v) != TYPE_TRANSFORM2D:
				return _fail("MultiMesh.set_instance_transform_2d expects a Transform2D")
			var rows := [v.x.x, v.y.x, 0.0, v.origin.x, v.x.y, v.y.y, 0.0, v.origin.y]
			for k in 8:
				_mm_buf[o + k] = rows[k]
		"set_instance_color", "set_instance_custom_data":
			if typeof(v) != TYPE_COLOR:
				return _fail("MultiMesh.%s expects a Color" % method)
			var off: int = lay[1] if method == "set_instance_color" else lay[2]
			_mm_buf[o + off] = v.r
			_mm_buf[o + off + 1] = v.g
			_mm_buf[o + off + 2] = v.b
			_mm_buf[o + off + 3] = v.a
		"get_instance_transform":
			var r := _mm_buf.slice(o, o + 12)
			return _ok(Transform3D(Vector3(r[0], r[4], r[8]), Vector3(r[1], r[5], r[9]),
				Vector3(r[2], r[6], r[10]), Vector3(r[3], r[7], r[11])))
		"get_instance_transform_2d":
			var r := _mm_buf.slice(o, o + 8)
			return _ok(Transform2D(Vector2(r[0], r[4]), Vector2(r[1], r[5]), Vector2(r[3], r[7])))
		"get_instance_color", "get_instance_custom_data":
			var off: int = lay[1] if method == "get_instance_color" else lay[2]
			return _ok(Color(_mm_buf[o + off], _mm_buf[o + off + 1], _mm_buf[o + off + 2], _mm_buf[o + off + 3]))
	if want == 2:
		_mm_dirty = true
	return _ok(null)
