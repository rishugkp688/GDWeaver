shader_type spatial;
// Red and white kerbs, striped along the lap.

uniform vec4 red : source_color = vec4(0.72, 0.08, 0.06, 1.0);
uniform vec4 white : source_color = vec4(0.92, 0.92, 0.9, 1.0);
uniform float stripe = 1.6;

void fragment() {
	float s = step(0.5, fract(UV.y / (stripe * 2.0)));
	ALBEDO = mix(red.rgb, white.rgb, s);
	ROUGHNESS = 0.55;
	SPECULAR = 0.4;
}
