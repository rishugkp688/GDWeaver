shader_type spatial;
render_mode unshaded, cull_disabled, blend_add, depth_draw_never;
// The updraft column: bright streaks scrolling upward, fading at the top and bottom.

uniform vec4 color : source_color = vec4(0.65, 1.0, 0.8, 1.0);
uniform float speed = 1.6;

void fragment() {
	float u = UV.x * 12.0;
	float streak = smoothstep(0.75, 1.0, sin(u + floor(UV.x * 12.0) * 1.7) * 0.5 + 0.5);
	float flow = fract(UV.y * 3.0 + TIME * speed + floor(UV.x * 12.0) * 0.37);
	float dash = smoothstep(0.0, 0.25, flow) * smoothstep(0.7, 0.35, flow);
	float fade = smoothstep(0.0, 0.15, UV.y) * smoothstep(1.0, 0.7, UV.y);
	ALBEDO = color.rgb;
	ALPHA = streak * dash * fade * 0.55 + fade * 0.04;
}
