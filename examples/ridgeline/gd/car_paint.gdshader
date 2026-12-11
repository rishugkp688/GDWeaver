shader_type spatial;
// Metallic car paint with a clear coat. `paint` and `stripe` are per-instance, so all cars
// share one material; the stripe runs down the middle of the car in object space.

instance uniform vec4 paint : source_color = vec4(0.8, 0.1, 0.1, 1.0);
instance uniform vec4 stripe : source_color = vec4(0.95, 0.95, 0.95, 1.0);
instance uniform float stripe_width = 0.0;
uniform float metallic = 0.55;
uniform float roughness = 0.3;

varying vec3 obj;

void vertex() {
	obj = VERTEX;
}

void fragment() {
	float s = 0.0;
	if (stripe_width > 0.0) {
		float w = fwidth(obj.x);
		float band = smoothstep(stripe_width + w, stripe_width - w, abs(abs(obj.x) - stripe_width * 1.6));
		s = band * step(0.55, obj.y);
	}
	ALBEDO = mix(paint.rgb, stripe.rgb, s);
	METALLIC = metallic;
	ROUGHNESS = roughness;
	CLEARCOAT = 1.0;
	CLEARCOAT_ROUGHNESS = 0.06;
}
