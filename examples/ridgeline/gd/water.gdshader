shader_type spatial;
// Lake: dark glassy water with moving ripples; reflections come from the sky and SSR.

#include "res://shaders/noise.gdshaderinc"

uniform vec4 deep : source_color = vec4(0.03, 0.10, 0.13, 1.0);
uniform float ripple = 0.35;

varying vec3 wpos;

void vertex() {
	wpos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

float h(vec2 p) {
	return rl_noise(p * 0.35 + TIME * vec2(0.08, 0.05)) * 0.6 + rl_noise(p * 1.1 - TIME * vec2(0.12, -0.07)) * 0.4;
}

void fragment() {
	vec2 p = wpos.xz;
	float e = 0.1;
	float hx = h(p + vec2(e, 0.0)) - h(p - vec2(e, 0.0));
	float hz = h(p + vec2(0.0, e)) - h(p - vec2(0.0, e));
	vec3 n = normalize(vec3(-hx * ripple / e, 1.0, -hz * ripple / e));
	NORMAL = normalize((VIEW_MATRIX * vec4(n, 0.0)).xyz);
	ALBEDO = deep.rgb;
	ROUGHNESS = 0.03;
	METALLIC = 0.0;
	SPECULAR = 0.6;
}
