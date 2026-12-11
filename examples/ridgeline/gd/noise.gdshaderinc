// Hash-based value noise shared by the world shaders. Locals carry an rl_ prefix: Godot
// resolves a bare local that shares a name with the including shader's uniform to the uniform.
float rl_hash(vec2 rl_p) {
	rl_p = fract(rl_p * vec2(123.34, 456.21));
	rl_p += dot(rl_p, rl_p + 45.32);
	return fract(rl_p.x * rl_p.y);
}

float rl_noise(vec2 rl_p) {
	vec2 rl_i = floor(rl_p);
	vec2 rl_f = fract(rl_p);
	vec2 rl_u = rl_f * rl_f * (3.0 - 2.0 * rl_f);
	float rl_a = rl_hash(rl_i);
	float rl_b = rl_hash(rl_i + vec2(1.0, 0.0));
	float rl_c = rl_hash(rl_i + vec2(0.0, 1.0));
	float rl_d = rl_hash(rl_i + vec2(1.0, 1.0));
	return mix(mix(rl_a, rl_b, rl_u.x), mix(rl_c, rl_d, rl_u.x), rl_u.y);
}

float rl_fbm(vec2 rl_p) {
	float rl_s = 0.0;
	float rl_amp = 0.5;
	for (int rl_k = 0; rl_k < 5; rl_k++) {
		rl_s += rl_noise(rl_p) * rl_amp;
		rl_p = rl_p * 2.03 + vec2(17.1, 9.2);
		rl_amp *= 0.5;
	}
	return rl_s;
}
