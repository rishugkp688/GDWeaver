extends RefCounted
## Helpers for the flat shader's per-instance `flash` and `tint` uniforms (preload it).


static func meshes(root: Node) -> Array[MeshInstance3D]:
	var out: Array[MeshInstance3D] = []
	for n in root.find_children("*", "MeshInstance3D", true, false):
		out.append(n as MeshInstance3D)
	return out


static func pulse(root: Node, strength := 1.0, time := 0.25) -> void:
	for m in meshes(root):
		m.set_instance_shader_parameter("flash", strength)
		root.create_tween().tween_method(
			func(v: float) -> void:
				if is_instance_valid(m):
					m.set_instance_shader_parameter("flash", v), strength, 0.0, time)


static func tint(root: Node, c: Color) -> void:
	for m in meshes(root):
		m.set_instance_shader_parameter("tint", c)
