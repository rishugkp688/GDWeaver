shader_type spatial;
// Grass, dry grass, gravel near the track (vertex colour red), rock on slopes, sand at the
// waterline and snow on the peaks, all from world position: no textures.

#include "res://shaders/noise.gdshaderinc"

uniform vec4 grass : source_color = vec4(0.25, 0.37, 0.13, 1.0);
uniform vec4 grass_dark : source_color = vec4(0.14, 0.25, 0.09, 1.0);
uniform vec4 grass_dry : source_color = vec4(0.52, 0.48, 0.24, 1.0);
uniform vec4 gravel : source_color = vec4(0.52, 0.47, 0.40, 1.0);
uniform vec4 rock : source_color = vec4(0.40, 0.38, 0.36, 1.0);
uniform vec4 sand : source_color = vec4(0.66, 0.58, 0.42, 1.0);
uniform vec4 snow : source_color = vec4(0.92, 0.93, 0.97, 1.0);
uniform float water_level = -3.0;
uniform float snow_line = 150.0;

varying vec3 wpos;
varying vec3 wnorm;

void vertex() {
	wpos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	wnorm = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

void fragment() {
	vec2 p = wpos.xz;
	float big = rl_fbm(p * 0.012);
	float mid = rl_fbm(p * 0.08);
	float fine = rl_noise(p * 1.7) * 0.5 + rl_noise(p * 6.0) * 0.5;
	vec3 g = mix(grass_dark.rgb, grass.rgb, smoothstep(0.3, 0.7, mid));
	g = mix(g, grass_dry.rgb, smoothstep(0.55, 0.75, big) * 0.75);
	g *= 0.82 + fine * 0.3;
	float rough = 0.95;
	// Gravel traps and dirt beside the barriers.
	float grav = clamp(COLOR.r + (mid - 0.5) * 0.6, 0.0, 1.0);
	g = mix(g, gravel.rgb * (0.85 + fine * 0.3), smoothstep(0.35, 0.65, grav));
	// Rock where it is steep.
	float slope = 1.0 - wnorm.y;
	float r = smoothstep(0.22, 0.4, slope + (mid - 0.5) * 0.25);
	g = mix(g, rock.rgb * (0.75 + fine * 0.4), r);
	// Sand along the lake shore.
	g = mix(g, sand.rgb * (0.9 + fine * 0.15), 1.0 - smoothstep(water_level + 0.6, water_level + 2.2, wpos.y));
	// Snow on the peaks.
	float sn = smoothstep(snow_line - 25.0, snow_line + 10.0, wpos.y + (mid - 0.5) * 60.0) * smoothstep(0.55, 0.3, slope);
	g = mix(g, snow.rgb, sn);
	ALBEDO = g;
	ROUGHNESS = mix(rough, 0.6, sn);
	SPECULAR = 0.2;
}
