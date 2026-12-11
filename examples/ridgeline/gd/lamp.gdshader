shader_type spatial;
// Glowing lamps: head and tail lights, start lights. Colour and strength are per instance.

instance uniform vec4 glow : source_color = vec4(1.0, 0.1, 0.05, 1.0);
instance uniform float energy = 2.0;

void fragment() {
	ALBEDO = glow.rgb * 0.25;
	EMISSION = glow.rgb * energy;
	ROUGHNESS = 0.25;
}
