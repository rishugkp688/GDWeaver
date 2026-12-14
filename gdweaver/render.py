"""Rendering in a session: colour, depth and instance-id captures from any camera.

    with gd.open_project("game", render=True) as project:      # a real renderer (a window)
        r = project.renderer(size=(640, 360))
        r.load("res://world.tscn")                              # a copy, no game code runs
        r.look_at(eye=(8, 6, 8), target=(0, 0, 0), fov=60)
        rgb = r.capture()                    # (360, 640, 3) uint8, what the game would show
        depth = r.capture_depth()            # (360, 640) float32 metres along the view axis
        ids, legend = r.capture_instances()  # (360, 640) int32; legend[id] = node path

The renderer is a SubViewport with its own World3D inside the session's engine, so what it
renders never touches the project's files or a running game. Each capture waits for the
renderer to draw the frame (RenderingServer.frame_post_draw), so the result is the current
state of the content, not an earlier frame.

Needs a session with the "render" capability (gd.open_project(..., render=True), which opens
a small window: a display and a GPU) and numpy.
"""
from __future__ import annotations

import contextlib
import math
from typing import TYPE_CHECKING, Any, Iterable, Iterator

from .errors import GDWeaverError, RequiresCapability
from .objects import GodotObject, ProxyBatch, get_class

if TYPE_CHECKING:  # pragma: no cover
    import numpy as np
    from .project import Project

# Image.Format values (core/io/image.h): format -> (numpy dtype, channels)
_FORMATS = {
    0: ("u1", 1),    # L8
    3: ("u1", 2),    # RG8
    4: ("u1", 3),    # RGB8
    5: ("u1", 4),    # RGBA8
    8: ("f4", 1),    # RF
    9: ("f4", 2),    # RGF
    10: ("f4", 3),   # RGBF
    11: ("f4", 4),   # RGBAF
    12: ("f2", 1),   # RH
    13: ("f2", 2),   # RGH
    14: ("f2", 3),   # RGBH
    15: ("f2", 4),   # RGBAH
}
FORMAT_RGBA8 = 5

DEPTH_SHADER = """shader_type spatial;
render_mode unshaded, fog_disabled, depth_test_disabled, depth_draw_never, cull_disabled,
	shadows_disabled, ambient_light_disabled;
// gdweaver depth pass: a full-screen quad that writes the linear view depth of each pixel.
// The viewport is HDR (16-bit floats), so the depth is split into a half-float part (red)
// and the remainder (green) to keep about 1e-6 relative precision (depths up to 65504 m).
uniform sampler2D depth_texture : hint_depth_texture, filter_nearest, repeat_disable;
void vertex() {
	POSITION = vec4(VERTEX.xy, 1.0, 1.0);
}
void fragment() {
	float d = textureLod(depth_texture, SCREEN_UV, 0.0).x;
	vec4 view = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, d, 1.0);
	float z = -view.z / view.w;
	// Round down to the half-float grid by hand: unpackHalf2x16(packHalf2x16(z)) is folded to
	// z by some GPU compilers. hi has 11 significant bits, so a half holds it exactly, and the
	// remainder is never negative (the tonemap pass would clamp it).
	float step = exp2(floor(log2(max(z, 1e-4))) - 10.0);
	float hi = floor(z / step) * step;
	ALBEDO = d <= 0.0 ? vec3(-1.0, 0.0, 0.0) : vec3(hi, z - hi, 0.0);
}
"""

ID_SHADER = """shader_type spatial;
render_mode unshaded, fog_disabled, shadows_disabled, ambient_light_disabled;
// gdweaver instance-id pass: every GeometryInstance3D draws its id as two 11-bit integers,
// which 16-bit floats hold exactly. An int instance uniform is used because Color
// parameters are converted from sRGB on the way to the shader.
instance uniform int gdw_id = 0;
void fragment() {
	ALBEDO = vec3(float(gdw_id & 2047), float((gdw_id >> 11) & 2047), 0.0);
}
"""

MAX_IDS = (1 << 22) - 1


def _np() -> Any:
    try:
        import numpy as np
    except ImportError:  # pragma: no cover
        raise ImportError("captures are numpy arrays: pip install numpy") from None
    return np


def image_to_numpy(image: GodotObject) -> "np.ndarray":
    """A gd.Image as a numpy array: (h, w, channels) uint8 for 8-bit formats (no channel axis
    for one channel), float32 for half and float formats. Compressed and packed formats are
    converted to RGBA8 first (in the engine)."""
    np = _np()
    s = image._s
    with ProxyBatch(s) as b:
        rw = b.call(image, "get_width")
        rh = b.call(image, "get_height")
        rf = b.call(image, "get_format")
    w, h, f = int(rw.value), int(rh.value), int(rf.value)
    if w == 0 or h == 0:
        raise GDWeaverError("the image is empty (a viewport that never drew returns an empty image)")
    if f not in _FORMATS:
        image = s.call(image, "duplicate")
        s.call(image, "convert", FORMAT_RGBA8)
        f = FORMAT_RGBA8
    dtype, ch = _FORMATS[f]
    data = bytes(s.call(image, "get_data"))
    a = np.frombuffer(data, dtype).reshape(h, w, ch) if ch > 1 else np.frombuffer(data, dtype).reshape(h, w)
    return a.copy() if dtype == "u1" else a.astype(np.float32)


def wait_for_draw(session: Any, frames: int = 1) -> None:
    """Return after the renderer has drawn `frames` more frames (frame_post_draw).

    The editor runs in low-processor mode and draws only when something changed, so there a
    frame is processed (pending updates apply) and then drawn with RenderingServer.force_draw,
    which returns once every viewport has rendered."""
    rs = session.singleton("RenderingServer")
    for _ in range(max(1, int(frames))):
        if session.role == "editor":
            session._one("wait_frames", 1)
            session.call(rs, "force_draw", True, 0.0)
        else:
            session._one("await_signal", rs, "frame_post_draw", 120, False)


class Renderer:
    """project.renderer(): an offscreen 3D (and 2D) view inside the session. See the module
    docstring. Close it (or use `with`) to free its viewport; the session's end frees it too."""

    def __init__(self, project: "Project", size: tuple[int, int] = (640, 360), *,
                 transparent: bool = False, settle_frames: int = 2):
        s = project.session
        if not s.renders:
            raise RequiresCapability("render", "project.renderer()")
        self.project = project
        self.s = s
        self.settle_frames = int(settle_frames)
        self._closed = False
        self._content: GodotObject | None = None
        self._studio: GodotObject | None = None
        self._camera: GodotObject | None = None     # the renderer's own camera (look_at)
        self._use: GodotObject | None = None        # the camera captures use
        self._depth_mat: GodotObject | None = None
        self._id_mat: GodotObject | None = None
        self._plain_env: GodotObject | None = None
        self._plain_attr: GodotObject | None = None
        gd = get_class
        with ProxyBatch(s):
            vp = gd("SubViewport")(name="GDWeaverRenderer", own_world_3d=True, transparent_bg=bool(transparent),
                                   msaa_3d=0, msaa_2d=0, screen_space_aa=0, use_taa=False, use_debanding=False,
                                   render_target_update_mode=0, render_target_clear_mode=0)
            vp.size = tuple(int(x) for x in size)
            root = s._op("get", project.tree, "root")
            s._op("call", root, "add_child", vp)
            content = gd("Node")(name="Content")
            s._op("call", vp, "add_child", content)
        self.viewport = vp
        self._content = content

    # lifecycle -----------------------------------------------------------------------------
    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        s = self.s
        if s.closed or s.dead:
            return
        self.viewport.queue_free()
        s._one("wait_frames", 1)

    def __enter__(self) -> "Renderer":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _check(self) -> None:
        if self._closed:
            raise GDWeaverError("this renderer is closed")
        self.project.session

    @property
    def size(self) -> tuple[int, int]:
        v = self.viewport.size
        return int(v.x), int(v.y)

    @size.setter
    def size(self, wh: tuple[int, int]) -> None:
        self.viewport.size = tuple(int(x) for x in wh)

    # content -------------------------------------------------------------------------------
    @property
    def content(self) -> GodotObject:
        """The node that holds what is rendered (children are free to edit: it is a copy)."""
        assert self._content is not None
        return self._content

    def clear(self) -> None:
        """Remove everything loaded or shown (the renderer's own camera stays)."""
        self._check()
        s = self.s
        kids = s.call(self.content, "get_children")
        with ProxyBatch(s):
            for k in kids:
                s._op("call", self.content, "remove_child", k)
                s._op("call", k, "queue_free")
        if self._studio is not None:
            self._studio.queue_free()
            self._studio = None
        if self._use is not None and self._use is not self._camera:
            self._use = None
        s._one("wait_frames", 1)

    def load(self, scene: str, *, scripts: bool = False, clear: bool = True) -> GodotObject:
        """Instance a saved scene into the renderer and return its root.

        scripts=False (the default) renders a copy without scripts (Node.duplicate with
        DUPLICATE_GROUPS only), so no game code runs and the picture is repeatable; what
        scripts would build at runtime is then missing. scripts=True instances the scene as
        the game does, and its scripts run (_ready, _process) while the renderer draws."""
        self._check()
        if clear:
            self.clear()
        ps = self.project.load(scene, get_class("PackedScene"))
        return self._add(self.s.call(ps, "instantiate", 0), scripts)

    def show(self, node: GodotObject, *, clear: bool = True) -> GodotObject:
        """Render a script-free copy of an authored node tree (scene.root, a node made in
        Python); the tree itself is not moved or changed. Returns the copy."""
        self._check()
        if clear:
            self.clear()
        copy = self.s.call(node, "duplicate", 2)   # DUPLICATE_GROUPS: no scripts, no signals
        return self._add(copy, True)

    def _add(self, node: GodotObject, keep: bool) -> GodotObject:
        s = self.s
        if not keep:
            plain = s.call(node, "duplicate", 2)
            node.free()
            node = plain
        s.call(self.content, "add_child", node)
        if self._use is not None and self._use is not self._camera:
            self._use = None
        s._one("wait_frames", 2)       # deferred geometry (CSG) and _ready run
        return node

    # cameras -------------------------------------------------------------------------------
    def look_at(self, eye: Iterable[float], target: Iterable[float] = (0, 0, 0), *,
                up: Iterable[float] = (0, 1, 0), fov: float = 70.0, near: float = 0.05,
                far: float = 4000.0, orthographic_size: float | None = None) -> GodotObject:
        """Point the renderer's own camera from eye to target and use it for captures. fov is
        the vertical field of view in degrees; orthographic_size switches to an orthographic
        camera of that height in metres. Returns the Camera3D."""
        self._check()
        from .variant import Transform3D, Vector3
        s = self.s
        e, t, u = Vector3(*eye), Vector3(*target), Vector3(*up)
        if (t - e).length() < 1e-9:
            raise ValueError("look_at: eye and target are the same point")
        xf = Transform3D(origin=e).looking_at(t, u)
        if self._camera is None:
            self._camera = get_class("Camera3D")(name="GDWeaverCamera")
            s.call(self.viewport, "add_child", self._camera)
        cam = self._camera
        with ProxyBatch(s):
            s._op("set", cam, "transform", xf)
            s._op("set", cam, "fov", float(fov))
            s._op("set", cam, "near", float(near))
            s._op("set", cam, "far", float(far))
            if orthographic_size is not None:
                s._op("set", cam, "projection", 1)
                s._op("set", cam, "size", float(orthographic_size))
            else:
                s._op("set", cam, "projection", 0)
        self._use = cam
        return cam

    def use_camera(self, camera: "str | GodotObject") -> GodotObject:
        """Capture through a camera of the content: a Camera3D node, or its path below the
        content ("World/Cameras/Overview", or a bare name found anywhere below)."""
        self._check()
        if isinstance(camera, str):
            kids = self.s.call(self.content, "get_children")
            cam = None
            for k in kids:
                try:
                    cam = k.find(camera, get_class("Camera3D"))
                    break
                except Exception:
                    continue
            if cam is None:
                raise GDWeaverError(f"no Camera3D {camera!r} in what the renderer shows")
            camera = cam
        if not isinstance(camera, get_class("Camera3D")):
            raise TypeError(f"{camera!r} is not a Camera3D")
        assert isinstance(camera, GodotObject)
        self._use = camera
        return camera

    def _active_camera(self, camera: Any) -> GodotObject:
        if camera is not None:
            self.use_camera(camera)
        cam = self._use
        if cam is None:
            cam = self.s.call(self.viewport, "get_camera_3d")
        if cam is None:
            raise GDWeaverError("nothing to look through: the content has no current Camera3D. "
                                "Call renderer.look_at(eye, target) or pass camera='<path>'")
        self.s.call(cam, "make_current")
        return cam

    # drawing -------------------------------------------------------------------------------
    def _draw(self) -> None:
        s = self.s
        s.set(self.viewport, "render_target_update_mode", 1)   # UPDATE_ONCE
        wait_for_draw(s, self.settle_frames)

    def _viewport_image(self) -> "np.ndarray":
        img = self.s.call(self.s.call(self.viewport, "get_texture"), "get_image")
        if img is None:
            raise GDWeaverError("the viewport returned no image (is the window minimised?)")
        return image_to_numpy(img)

    def capture(self, camera: "str | GodotObject | None" = None) -> "np.ndarray":
        """The picture as the game would show it: (h, w, 3) uint8 sRGB, or (h, w, 4) with
        alpha for a transparent renderer."""
        self._check()
        self._active_camera(camera)
        s = self.s
        with ProxyBatch(s):
            s._op("set", self.viewport, "use_hdr_2d", False)
            s._op("set", self.viewport, "scaling_3d_scale", 1.0)
        self._draw()
        a = self._viewport_image()
        if not bool(self.viewport.transparent_bg):
            a = a[..., :3]
        return a

    def _plain_pass(self, cam: GodotObject) -> tuple[Any, Any]:
        """A neutral environment for data passes: no tonemapping, fog, glow or exposure."""
        s = self.s
        if self._plain_env is None:
            gd = get_class
            with ProxyBatch(s):
                self._plain_env = gd("Environment")(background_mode=1, background_color=(0, 0, 0, 0),
                                                    tonemap_mode=0, tonemap_exposure=1.0, glow_enabled=False,
                                                    fog_enabled=False, volumetric_fog_enabled=False,
                                                    ssao_enabled=False, ssil_enabled=False, ssr_enabled=False,
                                                    sdfgi_enabled=False, adjustment_enabled=False,
                                                    ambient_light_source=1)
                self._plain_attr = gd("CameraAttributesPractical")(auto_exposure_enabled=False,
                                                                   exposure_multiplier=1.0,
                                                                   dof_blur_far_enabled=False,
                                                                   dof_blur_near_enabled=False)
        with ProxyBatch(s) as b:
            env = b.get(cam, "environment")
            attr = b.get(cam, "attributes")
            s._op("set", cam, "environment", self._plain_env)
            s._op("set", cam, "attributes", self._plain_attr)
            s._op("set", self.viewport, "use_hdr_2d", True)
            s._op("set", self.viewport, "scaling_3d_scale", 1.0)
        return env.value, attr.value

    def _restore_camera(self, cam: GodotObject, saved: tuple[Any, Any]) -> None:
        s = self.s
        with ProxyBatch(s):
            s._op("set", cam, "environment", saved[0])
            s._op("set", cam, "attributes", saved[1])
            s._op("set", self.viewport, "use_hdr_2d", False)

    def capture_depth(self, camera: "str | GodotObject | None" = None) -> "np.ndarray":
        """Linear depth in metres along the camera's view axis, (h, w) float32; inf where
        nothing was drawn. Transparent surfaces write no depth, so they are seen through."""
        self._check()
        np = _np()
        s = self.s
        cam = self._active_camera(camera)
        gd = get_class
        if self._depth_mat is None:
            with ProxyBatch(s):
                sh = gd("Shader")(code=DEPTH_SHADER)
                self._depth_mat = gd("ShaderMaterial")(shader=sh)
                quad = gd("MeshInstance3D")(name="GDWeaverDepthQuad", cast_shadow=0, extra_cull_margin=16384.0,
                                            visible=False)
                qm = gd("QuadMesh")(size=(2.0, 2.0), flip_faces=True)
                quad.mesh = qm
                quad.material_override = self._depth_mat
                s._op("call", self.viewport, "add_child", quad)
            self._depth_quad = quad
        quad = self._depth_quad
        saved = self._plain_pass(cam)
        try:
            with ProxyBatch(s) as b:
                mask = b.get(cam, "cull_mask")
                xf = b.get(cam, "global_transform")
            with ProxyBatch(s):
                s._op("set", quad, "layers", int(mask.value) or 1)
                s._op("set", quad, "global_transform", xf.value)
                s._op("set", quad, "visible", True)
            self._draw()
            a = self._viewport_image()
        finally:
            with ProxyBatch(s):
                s._op("set", quad, "visible", False)
            self._restore_camera(cam, saved)
        z = (a[..., 0].astype(np.float64) + a[..., 1].astype(np.float64)).astype(np.float32)
        z[a[..., 0] < 0] = np.inf
        return z

    def capture_instances(self, camera: "str | GodotObject | None" = None) -> tuple["np.ndarray", dict[int, str]]:
        """Which object each pixel shows: (ids, legend). ids is (h, w) int32 with 0 where
        nothing was drawn; legend maps each id to the node's path below the content
        ("World/House/Door"). Every GeometryInstance3D (meshes, CSG, MultiMesh, sprites,
        particles) gets its own id; all instances of one MultiMesh share it.

        Drawn with a flat replacement material: vertex animation in the object's own shader
        and alpha cut-outs are not reproduced, so edges can differ from capture()."""
        self._check()
        np = _np()
        s = self.s
        cam = self._active_camera(camera)
        gd = get_class
        if self._id_mat is None:
            with ProxyBatch(s):
                sh = gd("Shader")(code=ID_SHADER)
                self._id_mat = gd("ShaderMaterial")(shader=sh)
        geoms = list(s.call(self.content, "find_children", "*", "GeometryInstance3D", True, False))
        hide = list(s.call(self.content, "find_children", "*", "Decal", True, False)) + \
            list(s.call(self.content, "find_children", "*", "FogVolume", True, False))
        if len(geoms) > MAX_IDS:
            raise GDWeaverError(f"{len(geoms)} geometry instances is more than the {MAX_IDS} ids a pass can hold")
        with ProxyBatch(s) as b:
            old_mat = [b.get(g, "material_override") for g in geoms]
            old_vis = [b.get(h, "visible") for h in hide]
            paths = [b.call(self.content, "get_path_to", g) for g in geoms]
            for i, g in enumerate(geoms, 1):
                s._op("set", g, "material_override", self._id_mat)
                s._op("call", g, "set_instance_shader_parameter", "gdw_id", i)
            for h in hide:
                s._op("set", h, "visible", False)
        saved = self._plain_pass(cam)
        try:
            self._draw()
            a = self._viewport_image()
        finally:
            with ProxyBatch(s):
                for g, m in zip(geoms, old_mat):
                    s._op("set", g, "material_override", m.value)
                for h, v in zip(hide, old_vis):
                    s._op("set", h, "visible", v.value)
            self._restore_camera(cam, saved)
        lo = np.rint(a[..., 0]).astype(np.int64)
        hi = np.rint(a[..., 1]).astype(np.int64)
        ids = (lo + (hi << 11)).astype(np.int32)
        ids[(a[..., 0] < 0) | (a[..., 1] < 0)] = 0
        legend = {i: str(p.value) for i, p in enumerate(paths, 1)}
        return ids, legend

    def capture_all(self, camera: "str | GodotObject | None" = None, *, freeze: bool = True) -> dict[str, Any]:
        """rgb, depth, ids and legend of the same moment, from one camera (for datasets).

        The three passes are drawn one after the other. With freeze=True (the default) the
        content is held still while they are drawn (see frozen()), so moving bodies, scripts,
        animations and particles cannot put the annotations out of step with the picture."""
        if freeze:
            with self.frozen():
                return self.capture_all(camera, freeze=False)
        rgb = self.capture(camera)
        depth = self.capture_depth()
        ids, legend = self.capture_instances()
        return {"rgb": rgb, "depth": depth, "ids": ids, "legend": legend}

    @contextlib.contextmanager
    def frozen(self) -> Iterator[None]:
        """`with r.frozen():` the content stops: its process mode is set to Disabled, so
        scripts, physics bodies, AnimationPlayers, Tweens bound to its nodes and particles
        stand still, and its old process mode comes back afterwards. Not frozen: nodes set to
        process Always, and shaders animated with TIME (Godot has no per-viewport clock)."""
        self._check()
        content = self.content
        old = int(self.s.get(content, "process_mode"))
        self.s.set(content, "process_mode", 4)          # PROCESS_MODE_DISABLED
        try:
            yield
        finally:
            if not (self.s.closed or self.s.dead):
                self.s.set(content, "process_mode", old)

    def intrinsics(self, camera: "str | GodotObject | None" = None) -> dict[str, float]:
        """Pinhole intrinsics of the capture camera in pixels (fx, fy, cx, cy) for this
        renderer's size, with Godot's keep_aspect rule (KEEP_HEIGHT: fov is vertical)."""
        cam = self._active_camera(camera)
        w, h = self.size
        if int(cam.projection) != 0:
            raise GDWeaverError("intrinsics() is for perspective cameras")
        fov = math.radians(float(cam.fov))
        if int(cam.keep_aspect) == 0:      # KEEP_WIDTH: fov is horizontal
            fx = (w / 2) / math.tan(fov / 2)
            fy = fx
        else:
            fy = (h / 2) / math.tan(fov / 2)
            fx = fy
        return {"fx": fx, "fy": fy, "cx": w / 2, "cy": h / 2}

    # previews ------------------------------------------------------------------------------
    def frame(self, *, yaw: float = 35.0, pitch: float = -25.0, fov: float = 40.0,
              margin: float = 1.15) -> GodotObject:
        """Point the renderer's camera at everything shown, from a direction given by yaw
        (degrees around +Y, 0 looks along -Z) and pitch (negative looks down)."""
        lo, hi = self.bounds()
        from .variant import Vector3
        c = (lo + hi) * 0.5
        radius = max((hi - lo).length() * 0.5, 1e-3)
        dist = radius / math.sin(math.radians(fov) / 2) * margin
        y, p = math.radians(yaw), math.radians(pitch)
        d = Vector3(math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p))
        # Straight down or up (pitch +-90): +Y is parallel to the view, so the top of the
        # picture points along the yaw direction instead.
        up = (0, 1, 0) if abs(math.cos(p)) > 1e-4 else (-math.sin(y), 0, -math.cos(y))
        return self.look_at(c + d * dist, c, up=up, fov=fov, near=max(dist - radius * 2, 0.01) * 0.5,
                            far=dist + radius * 4)

    def bounds(self) -> tuple[Any, Any]:
        """(min, max) corners of the world-space bounding box of every VisualInstance3D shown."""
        from .variant import Vector3
        s = self.s
        vis = list(s.call(self.content, "find_children", "*", "VisualInstance3D", True, False))
        if not vis:
            raise GDWeaverError("nothing 3D is shown")
        with ProxyBatch(s) as b:
            xfs = [b.get(v, "global_transform") for v in vis]
            boxes = [b.call(v, "get_aabb") for v in vis]
        lo = [math.inf] * 3
        hi = [-math.inf] * 3
        for xf, box in zip(xfs, boxes):
            t, a = xf.value, box.value
            if a.size.length() == 0:
                continue
            for k in range(8):
                corner = Vector3(a.position.x + (a.size.x if k & 1 else 0),
                                 a.position.y + (a.size.y if k & 2 else 0),
                                 a.position.z + (a.size.z if k & 4 else 0))
                w = t * corner
                for i, comp in enumerate((w.x, w.y, w.z)):
                    lo[i] = min(lo[i], comp)
                    hi[i] = max(hi[i], comp)
        if lo[0] == math.inf:
            raise GDWeaverError("everything shown has an empty bounding box")
        return Vector3(*lo), Vector3(*hi)

    def studio(self, *, energy: float = 1.0, background: Any = (0.18, 0.18, 0.2)) -> None:
        """Add neutral lighting (a key and a fill light, ambient light and a plain background)
        for previews of assets that bring no lights of their own."""
        self._check()
        if self._studio is not None:
            return
        gd = get_class
        s = self.s
        from .variant import Transform3D, Vector3
        with ProxyBatch(s):
            root = gd("Node3D")(name="GDWeaverStudio")
            env = gd("Environment")(background_mode=1, background_color=tuple(background) + ((1.0,) if len(tuple(background)) == 3 else ()),
                                    ambient_light_source=2, ambient_light_color=(0.75, 0.78, 0.85, 1.0),
                                    ambient_light_energy=0.6, tonemap_mode=2)
            we = gd("WorldEnvironment")(name="Environment", environment=env)
            key = gd("DirectionalLight3D")(name="Key", light_energy=1.2 * energy, shadow_enabled=True,
                                           transform=Transform3D().looking_at(Vector3(-0.5, -1.0, -0.6)))
            fill = gd("DirectionalLight3D")(name="Fill", light_energy=0.35 * energy,
                                            transform=Transform3D().looking_at(Vector3(0.7, -0.3, 0.5)))
            s._op("call", root, "add_child", we)
            s._op("call", root, "add_child", key)
            s._op("call", root, "add_child", fill)
            s._op("call", self.viewport, "add_child", root)
        self._studio = root

    def preview(self, asset: str, *, yaw: float = 35.0, pitch: float = -25.0, fov: float = 40.0,
                studio: bool = True) -> "np.ndarray":
        """Render an asset framed by the camera: a scene (.tscn, .glb, ...), a Mesh or a
        Material (shown on a sphere). studio=True adds neutral lights and a background."""
        self._check()
        res = self.project.load(asset)
        gd = get_class
        if isinstance(res, gd("PackedScene")):
            self.load(asset)
        elif isinstance(res, gd("Mesh")):
            self.clear()
            self._add(gd("MeshInstance3D")(name="Mesh", mesh=res), True)
        elif isinstance(res, gd("Material")):
            self.clear()
            self._add(gd("MeshInstance3D")(name="Sphere", mesh=gd("SphereMesh")(), material_override=res), True)
        else:
            raise TypeError(f"{asset} is a {type(res).__name__}; preview() renders scenes, meshes and materials")
        if studio:
            self.studio()
        self.frame(yaw=yaw, pitch=pitch, fov=fov)
        return self.capture()


def capture_viewport(viewport: GodotObject, frames: int = 1) -> "np.ndarray":
    """The current picture of any Viewport (the game window's root viewport, an editor
    viewport) after `frames` more draws, as (h, w, 4) uint8 or float32."""
    s = viewport._s
    if not s.renders:
        raise RequiresCapability("render", "capturing a viewport")
    wait_for_draw(s, frames)
    img = s.call(s.call(viewport, "get_texture"), "get_image")
    if img is None:
        raise GDWeaverError(f"{viewport!r} returned no image")
    return image_to_numpy(img)
