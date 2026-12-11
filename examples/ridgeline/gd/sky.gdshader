shader_type sky;
// Golden-hour sky: gradient, sun disc with a wide glow, and a layer of soft clouds.

#include "res://shaders/noise.gdshaderinc"

uniform vec3 zenith : source_color = vec3(0.16, 0.30, 0.56);
uniform vec3 horizon : source_color = vec3(0.98, 0.70, 0.46);
uniform vec3 ground : source_color = vec3(0.22, 0.20, 0.20);
uniform vec3 cloud_lit : source_color = vec3(1.0, 0.80, 0.62);
uniform vec3 cloud_shade : source_color = vec3(0.42, 0.40, 0.52);
uniform float cloud_cover = 0.52;
uniform float sun_size = 0.9995;
uniform float glow = 6.0;

void sky() {
	vec3 d = EYEDIR;
	float h = d.y;
	vec3 col = mix(horizon, zenith, pow(clamp(h, 0.0, 1.0), 0.55));
	col = mix(col, ground, smoothstep(0.0, -0.08, h));
	vec3 sun_dir = LIGHT0_DIRECTION;
	float sd = max(dot(d, sun_dir), 0.0);
	// Warm haze around the sun and along the horizon.
	col += LIGHT0_COLOR * 0.35 * pow(sd, glow) * (1.0 - clamp(h * 2.0, 0.0, 1.0));
	col += LIGHT0_COLOR * 0.25 * pow(sd, 64.0);
	if (h > 0.0) {
		vec2 uv = d.xz / (h + 0.12) * 1.4;
		float n = rl_fbm(uv + vec2(3.0, 1.5));
		float n2 = rl_fbm(uv * 2.7 + vec2(-1.3, 7.0));
		float c = smoothstep(cloud_cover, cloud_cover + 0.25, n * 0.75 + n2 * 0.35);
		c *= smoothstep(0.0, 0.12, h);
		float lit = clamp(0.35 + 0.65 * pow(sd, 3.0) + (n2 - 0.5), 0.0, 1.0);
		vec3 cc = mix(cloud_shade, cloud_lit * LIGHT0_COLOR, lit);
		col = mix(col, cc, c * 0.92);
		sd *= 1.0 - c * 0.85;
	}
	float disc = smoothstep(sun_size, sun_size + 0.0003, sd);
	col += LIGHT0_COLOR * disc * 18.0;
	COLOR = col;
}
