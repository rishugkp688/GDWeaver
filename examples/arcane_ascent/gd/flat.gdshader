shader_type spatial;
// Low-poly look: one normal per triangle, taken from screen-space derivatives.
// Vertex and MultiMesh instance colours are sRGB and multiply `albedo`. `tint` and `flash`
// are per instance, so enemies can be recoloured and flash when hit without unique materials.

uniform vec4 albedo : source_color = vec4(1.0);
uniform float roughness : hint_range(0.0, 1.0) = 0.9;
uniform float metallic : hint_range(0.0, 1.0) = 0.0;
uniform vec4 emission : source_color = vec4(0.0, 0.0, 0.0, 1.0);
uniform float emission_energy = 0.0;
uniform float rim = 0.0;
instance uniform vec4 tint : source_color = vec4(1.0);
instance uniform float flash = 0.0;

void fragment() {
	NORMAL = normalize(cross(dFdy(VERTEX), dFdx(VERTEX)));
	vec3 vc = pow(COLOR.rgb, vec3(2.2));
	vec3 base = albedo.rgb * vc * tint.rgb;
	ALBEDO = mix(base, vec3(1.0, 0.95, 0.9), flash);
	ROUGHNESS = roughness;
	METALLIC = metallic;
	float fres = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 3.0) * rim;
	EMISSION = emission.rgb * tint.rgb * emission_energy + vec3(1.0, 0.85, 0.7) * flash * 0.8 + base * fres;
}
