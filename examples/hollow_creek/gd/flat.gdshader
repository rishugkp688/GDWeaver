shader_type spatial;
// Low-poly look: one normal per triangle, taken from screen-space derivatives.
// `tint` and `flash` are per-instance so zombies can vary and flash when hit
// without unique materials.

uniform vec4 albedo : source_color = vec4(1.0);
uniform float roughness : hint_range(0.0, 1.0) = 0.9;
uniform float metallic : hint_range(0.0, 1.0) = 0.0;
uniform vec4 emission : source_color = vec4(0.0, 0.0, 0.0, 1.0);
uniform float emission_energy = 0.0;
instance uniform vec4 tint : source_color = vec4(1.0);
instance uniform float flash = 0.0;

void fragment() {
	NORMAL = normalize(cross(dFdy(VERTEX), dFdx(VERTEX)));
	vec3 base = albedo.rgb * COLOR.rgb * tint.rgb;
	ALBEDO = mix(base, vec3(1.0, 0.92, 0.85), flash);
	ROUGHNESS = roughness;
	METALLIC = metallic;
	EMISSION = emission.rgb * tint.rgb * emission_energy + vec3(1.0, 0.3, 0.2) * flash * 0.6;
}
