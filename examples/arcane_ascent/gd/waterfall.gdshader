shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never;
// A waterfall ribbon pouring off the lake into the clouds: scrolling bands that thin out.

uniform vec4 color : source_color = vec4(0.6, 0.9, 1.0, 1.0);
uniform vec4 light : source_color = vec4(1.0, 1.0, 1.0, 1.0);

void fragment() {
	float band = fract(UV.y * 4.0 - TIME * 1.8 + sin(UV.x * 9.0) * 0.15);
	float streak = step(0.55, fract(UV.x * 7.0 + sin(UV.y * 3.0) * 0.2));
	vec3 c = mix(color.rgb, light.rgb, smoothstep(0.6, 0.95, band) * 0.7 + streak * 0.15);
	ALBEDO = c;
	ALPHA = (1.0 - smoothstep(0.55, 1.0, UV.y)) * 0.85;
}
