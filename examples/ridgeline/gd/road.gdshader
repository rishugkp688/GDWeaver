shader_type spatial;
// Asphalt with painted lines. UV.x is the signed distance right of the centre line (m),
// UV.y the distance along the lap (m), so markings line up with the race logic.

#include "res://shaders/noise.gdshaderinc"

uniform vec4 asphalt : source_color = vec4(0.19, 0.19, 0.2, 1.0);
uniform vec4 asphalt_light : source_color = vec4(0.3, 0.295, 0.29, 1.0);
uniform vec4 paint : source_color = vec4(0.9, 0.9, 0.88, 1.0);
uniform float half_width = 7.0;
uniform float lap_length = 1800.0;
uniform float grid_slots = 6.0;
uniform float grid_first = 10.0;
uniform float grid_gap = 8.0;
uniform float grid_lane = 3.2;

varying vec3 wpos;

void vertex() {
	wpos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

float band(float x, float a, float b) {
	float w = fwidth(x) * 0.75;
	return smoothstep(a - w, a + w, x) - smoothstep(b - w, b + w, x);
}

void fragment() {
	float u = UV.x;
	float v = UV.y;
	vec2 p = wpos.xz;
	float grain = rl_noise(p * 9.0) * 0.6 + rl_noise(p * 31.0) * 0.4;
	float patches = rl_fbm(p * 0.06);
	vec3 col = mix(asphalt.rgb, asphalt_light.rgb, smoothstep(0.35, 0.75, patches) * 0.7);
	col *= 0.86 + grain * 0.28;
	// Rubber laid down on the racing line.
	float rubber = (1.0 - smoothstep(1.5, 4.5, abs(u - sin(v * 0.01) * 2.0))) * 0.35;
	col *= 1.0 - rubber * 0.45;
	float rough = 0.78 - rubber * 0.18 + (grain - 0.5) * 0.12;
	// Edge lines.
	float m = band(abs(u), half_width - 0.55, half_width - 0.3);
	// Start/finish: a checkered band just past the line.
	if (v < 2.0) {
		float c = mod(floor(u / 0.5) + floor(v / 0.5), 2.0);
		col = mix(vec3(0.05), vec3(0.92), c);
		m = 0.0;
	}
	// Grid boxes behind the line.
	float back = lap_length - v;
	for (float k = 0.0; k < grid_slots; k += 1.0) {
		float d = grid_first + grid_gap * k - 2.6;
		float lane = (mod(k, 2.0) < 0.5) ? -grid_lane : grid_lane;
		float bar = band(back, d - 0.12, d + 0.12) * band(u, lane - 1.3, lane + 1.3);
		float side = band(back, d, d + 1.6) * (band(u, lane - 1.3, lane - 1.15) + band(u, lane + 1.15, lane + 1.3));
		m = max(m, max(bar, side));
	}
	col = mix(col, paint.rgb * (0.85 + grain * 0.15), m);
	ALBEDO = col;
	ROUGHNESS = mix(rough, 0.6, m);
	SPECULAR = 0.35;
}
