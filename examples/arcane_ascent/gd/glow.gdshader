shader_type spatial;
render_mode unshaded;
// Pure glowing colour for magic: spell cores, gems, runes. `tint` is per instance.

uniform vec4 color : source_color = vec4(1.0);
uniform float energy = 2.5;
instance uniform vec4 tint : source_color = vec4(1.0);
instance uniform float flash = 0.0;

void fragment() {
	ALBEDO = color.rgb * tint.rgb * energy + vec3(flash);
}
