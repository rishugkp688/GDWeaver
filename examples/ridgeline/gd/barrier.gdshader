shader_type spatial;
// Concrete barrier with painted bands; the colour alternates every few metres.

#include "res://shaders/noise.gdshaderinc"

uniform vec4 paint_a : source_color = vec4(0.88, 0.87, 0.84, 1.0);
uniform vec4 paint_b : source_color = vec4(0.75, 0.12, 0.08, 1.0);
uniform vec4 concrete : source_color = vec4(0.55, 0.54, 0.52, 1.0);
uniform float period = 8.0;

varying vec3 wpos;

void vertex() {
	wpos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	float n = rl_noise(wpos.xz * 4.0 + wpos.y * 3.0);
	float s = step(0.5, fract(UV.y / period));
	vec3 c = mix(paint_a.rgb, paint_b.rgb, s);
	// UV.x carries the height above the road: bare concrete near the ground.
	c = mix(concrete.rgb, c, smoothstep(0.12, 0.16, UV.x));
	ALBEDO = c * (0.9 + n * 0.15);
	ROUGHNESS = 0.85;
}
