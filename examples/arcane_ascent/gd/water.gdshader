shader_type spatial;
render_mode cull_disabled;
// Faceted sky-lake water: gentle vertex waves, flat-shaded facets, depth-tinted colour,
// a bright rim of foam where the water meets the shore (by distance from the centre).

uniform vec4 shallow : source_color = vec4(0.35, 0.85, 0.9, 1.0);
uniform vec4 deep : source_color = vec4(0.10, 0.38, 0.62, 1.0);
uniform vec4 foam : source_color = vec4(0.92, 0.98, 1.0, 1.0);
uniform vec2 radii = vec2(7.0, 12.0);
uniform float wave = 0.12;

varying float edge;

void vertex() {
	float t = TIME * 1.3;
	VERTEX.y += (sin(VERTEX.x * 0.9 + t) + cos(VERTEX.z * 0.7 + t * 1.2)) * wave * 0.5;
	edge = length(VERTEX.xz / radii);
}

void fragment() {
	NORMAL = normalize(cross(dFdy(VERTEX), dFdx(VERTEX)));
	vec3 col = mix(deep.rgb, shallow.rgb, smoothstep(0.35, 0.95, edge));
	col = mix(col, foam.rgb, smoothstep(0.9, 0.99, edge));
	ALBEDO = col;
	ROUGHNESS = 0.08;
	METALLIC = 0.1;
	SPECULAR = 0.7;
	ALPHA = 0.88;
}
