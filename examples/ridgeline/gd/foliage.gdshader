shader_type spatial;
// Trees: colour per MultiMesh instance, light coming through the leaves, a gentle sway.

render_mode cull_disabled;

uniform vec4 albedo : source_color = vec4(0.18, 0.32, 0.14, 1.0);
uniform float sway = 0.04;
uniform float translucency = 0.5;

void vertex() {
	vec3 world = (MODEL_MATRIX * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
	float t = TIME * 1.3 + world.x * 0.07 + world.z * 0.05;
	VERTEX.x += sin(t) * sway * VERTEX.y;
	VERTEX.z += cos(t * 0.8) * sway * 0.6 * VERTEX.y;
}

void fragment() {
	float shade = 0.75 + 0.25 * clamp(UV.y, 0.0, 1.0);
	ALBEDO = albedo.rgb * COLOR.rgb * shade;
	ROUGHNESS = 0.9;
	SPECULAR = 0.15;
	BACKLIGHT = albedo.rgb * COLOR.rgb * translucency;
}
