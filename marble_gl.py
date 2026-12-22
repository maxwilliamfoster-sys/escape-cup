"""Draws a Marble Song video (marble_song.py): a flag marble falling down a lit wall of chimes, in real 3D with shadows and
glow. ModernGL without a window: the graphics card on the PC, Mesa's software renderer on GitHub's servers (about 8 min)."""
import math
import os
import random
import subprocess
import sys

import cairo
import moderngl
import numpy as np
from PIL import Image

import marble_song as M
import render

W, H, FPS = 1080, 1920, 60
END_S = 2.2                             # after the last note: the camera pulls back over the lit wall
ROOT = render.ROOT
CAM_Z = 26.0
FOV = 2 * math.atan(7.5 / CAM_Z)        # 15 units of wall from top to bottom, 8.4 across
BAR_Z, BAR_D = 0.90, 0.34               # chimes stand this far off the wall; half their depth
LIGHT = np.array([-0.52, 0.72, 0.62]) / np.linalg.norm([-0.52, 0.72, 0.62])
# (wall before the lift, wall after it): soft mid tones, so shadows show and flags stand out
THEMES = {"plum": ("#4A3F63", "#7A3B69"), "teal": ("#2F5560", "#1F7A78"), "slate": ("#3D4A63", "#3C5FA8"),
          "clay": ("#5D4247", "#A2543F"), "moss": ("#3E5548", "#4C7F3E")}

BAR_VS = """
#version 330
uniform mat4 vp;
in vec3 n; in vec3 s;                       // unit normal and which corner of the box it belongs to
in vec4 i_pos; in vec4 i_size; in vec4 i_col;   // xyz + angle; half sizes + corner radius; rgb + light
out vec3 wp; out vec3 wn; out vec4 col; out float top;
void main() {
    vec3 p = s * (i_size.xyz - i_size.w) + n * i_size.w;
    float c = cos(i_pos.w), k = sin(i_pos.w);
    mat3 r = mat3(c, k, 0, -k, c, 0, 0, 0, 1);
    wp = r * p + i_pos.xyz; wn = r * n; col = i_col; top = n.y;
    gl_Position = vp * vec4(wp, 1);
}"""
LIGHTS = """
uniform vec3 eye; uniform vec3 sun; uniform mat4 svp; uniform sampler2DShadow shadow; uniform float bias;
uniform vec4 lamp[10]; uniform vec3 lamp_col[10];
float lit(vec3 p) {
    vec4 q = svp * vec4(p, 1); vec3 c = q.xyz * 0.5 + 0.5; float v = 0.0;
    for (int i = -1; i <= 1; i++) for (int j = -1; j <= 1; j++) v += texture(shadow, vec3(c.xy + vec2(i, j) * 1.3 / 2048.0, c.z - bias));
    return v / 9.0;
}
vec3 lamps(vec3 p, vec3 n) {
    vec3 o = vec3(0);
    for (int i = 0; i < 10; i++) { vec3 d = lamp[i].xyz - p; float r = dot(d, d);
        o += lamp_col[i] * lamp[i].w * (0.35 + 0.65 * max(dot(n, d) / sqrt(r + 0.01), 0.0)) / (1.0 + 0.55 * r); }
    return o;
}
"""
BAR_FS = """
#version 330
""" + LIGHTS + """
in vec3 wp; in vec3 wn; in vec4 col; in float top; out vec4 o;
void main() {
    vec3 n = normalize(wn), v = normalize(eye - wp), h = normalize(sun + v);
    float sh = lit(wp + n * 0.03);
    vec3 base = mix(vec3(0.05, 0.055, 0.075), col.rgb * 0.45, 0.10 + 0.75 * min(col.a, 1.0));
    float dif = max(dot(n, sun), 0.0) * sh;
    float fre = pow(1.0 - max(dot(n, v), 0.0), 4.0);
    vec3 c = base * (0.42 + 1.35 * dif) + base * lamps(wp, n) * 1.5;
    c += vec3(0.55) * pow(max(dot(n, h), 0.0), 60.0) * sh + (0.10 + col.rgb * 0.15) * fre;
    c += col.rgb * col.a * (0.75 + 0.75 * smoothstep(0.2, 0.9, top));
    o = vec4(c, 1);
}"""
WALL_VS = """
#version 330
uniform mat4 vp; uniform vec2 mid; in vec2 q; out vec3 wp;
void main() { wp = vec3(q * vec2(60, 90) + mid, 0); gl_Position = vp * vec4(wp, 1); }"""
WALL_FS = """
#version 330
""" + LIGHTS + """
uniform vec3 wall; in vec3 wp; out vec4 o;
void main() {
    vec3 n = vec3(0, 0, 1);
    vec2 g = abs(fract(wp.xy / 1.2) - 0.5);
    float line = smoothstep(0.485, 0.5, max(g.x, g.y));
    float sh = lit(wp);
    vec3 c = wall * (0.36 + 0.74 * sh) * (1.0 - 0.10 * line) + (wall * 0.9 + 0.10) * lamps(wp, n) * 1.15;
    o = vec4(c, 1);
}"""
BALL_VS = """
#version 330
uniform mat4 vp; uniform vec3 at; uniform float r; uniform mat3 spin; in vec3 n; out vec3 wn; out vec3 wp; out vec3 ln;
void main() { ln = n; wn = spin * n; wp = at + wn * r; gl_Position = vp * vec4(wp, 1); }"""
BALL_FS = """
#version 330
""" + LIGHTS + """
uniform sampler2D flag; uniform vec3 glow; in vec3 wn; in vec3 wp; in vec3 ln; out vec4 o;
void main() {
    vec3 n = normalize(wn), v = normalize(eye - wp), h = normalize(sun + v);
    vec3 t = texture(flag, vec2(ln.x, -ln.y) * 0.47 + 0.5).rgb; t *= t;
    float sh = 0.4 + 0.6 * lit(wp + n * 0.05), fre = pow(1.0 - max(dot(n, v), 0.0), 3.0);
    vec3 c = t * (0.62 + 0.75 * max(dot(n, sun), 0.0) * sh) + t * lamps(wp, n) * 0.5;
    c += vec3(1.0) * pow(max(dot(n, h), 0.0), 90.0) + (glow * 0.8 + 0.25) * fre;
    o = vec4(c, 1);
}"""
DOT_VS = """
#version 330
uniform mat4 vp; in vec2 q; in vec4 i_pos; in vec4 i_col; out vec2 uv; out vec4 col;
void main() { uv = q; col = i_col; gl_Position = vp * vec4(i_pos.xyz + vec3(q * i_pos.w, 0), 1); }"""
DOT_FS = """
#version 330
in vec2 uv; in vec4 col; out vec4 o;
void main() { float d = max(1.0 - dot(uv, uv), 0.0); o = vec4(col.rgb * col.a * d * d, 1); }"""
QUAD_VS = "#version 330\nin vec2 q; out vec2 uv; void main() { uv = q * 0.5 + 0.5; gl_Position = vec4(q, 0, 1); }"
BRIGHT_FS = """
#version 330
uniform sampler2D src; in vec2 uv; out vec4 o;
void main() { vec3 c = vec3(0); vec2 s = 1.0 / vec2(textureSize(src, 0));
    for (int i = 0; i < 2; i++) for (int j = 0; j < 2; j++) c += texture(src, uv + (vec2(i, j) * 2.0 - 1.0) * s).rgb;
    c /= 4.0; float m = max(c.r, max(c.g, c.b)); o = vec4(c * smoothstep(0.75, 1.5, m), 1); }"""
BLUR_FS = """
#version 330
uniform sampler2D src; uniform vec2 d; in vec2 uv; out vec4 o;
void main() { vec3 c = vec3(0); float t = 0.0;
    for (int i = -8; i <= 8; i++) { float w = exp(-float(i * i) / 26.0); c += texture(src, uv + d * float(i)).rgb * w; t += w; }
    o = vec4(c / t, 1); }"""
POST_FS = """
#version 330
uniform sampler2D src; uniform sampler2D glow; uniform float flash; in vec2 uv; out vec4 o;
void main() {
    vec3 c = texture(src, uv).rgb + texture(glow, uv).rgb * 0.85 + flash;
    c *= 1.0 - 0.38 * pow(length((uv - 0.5) * vec2(0.9, 1.05)) * 1.35, 2.6);
    c = c / (1.0 + max(max(c.r, max(c.g, c.b)) - 0.8, 0.0));          // bright colours keep their hue instead of going white
    o = vec4(pow(c, vec3(1.0 / 2.0)).bgr, 1);
}"""


def _box(k=4):
    """A rounded box as (normal, corner) pairs; the shader gives every chime its own size without stretching the corners.
    k: steps per rounded edge (4 = 972 triangles, 1 = 108)."""
    a = [(-1 + i / k, -1) for i in range(k + 1)] + [(i / k, 1) for i in range(k + 1)]
    v, idx = [], []
    for ax in range(3):
        for sg in (-1, 1):
            b0 = len(v)
            for u, su in a:
                for w, sw in a:
                    d, s = np.zeros(3), np.zeros(3)
                    d[ax], d[(ax + 1) % 3], d[(ax + 2) % 3] = sg, u, w
                    s[ax], s[(ax + 1) % 3], s[(ax + 2) % 3] = sg, su, sw
                    v.append(np.concatenate([d / np.linalg.norm(d), s]))
            m = len(a)
            for i in range(m - 1):
                for j in range(m - 1):
                    p = b0 + i * m + j
                    idx += [p, p + 1, p + m, p + 1, p + m + 1, p + m]
    return np.array(v, "f4"), np.array(idx, "i4")


def _sphere(a=40, b=24):
    v = [[math.sin(math.pi * j / b) * math.cos(2 * math.pi * i / a), math.cos(math.pi * j / b), math.sin(math.pi * j / b) * math.sin(2 * math.pi * i / a)]
         for j in range(b + 1) for i in range(a + 1)]
    idx = []
    for j in range(b):
        for i in range(a):
            p = j * (a + 1) + i
            idx += [p, p + 1, p + a + 1, p + 1, p + a + 2, p + a + 1]
    return np.array(v, "f4"), np.array(idx, "i4")


def _look(eye, at, up=(0, 1, 0)):
    f = np.subtract(at, eye)
    f = f / np.linalg.norm(f)
    s = np.cross(f, up)
    s = s / np.linalg.norm(s)
    u = np.cross(s, f)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = s, u, -f
    m[:3, 3] = -m[:3, :3] @ np.asarray(eye, float)
    return m


def _persp(fov, aspect, n, f):
    t = 1 / math.tan(fov / 2)
    return np.array([[t / aspect, 0, 0, 0], [0, t, 0, 0], [0, 0, (f + n) / (n - f), 2 * f * n / (n - f)], [0, 0, -1, 0]])


def _ortho(w, h, n, f):
    return np.array([[1 / w, 0, 0, 0], [0, 1 / h, 0, 0], [0, 0, -2 / (f - n), -(f + n) / (f - n)], [0, 0, 0, 1]])


def context():
    if sys.platform.startswith("linux"):
        return moderngl.create_context(standalone=True, backend="egl")
    return moderngl.create_context(standalone=True)


def lin(hexcol):
    return np.array(render.rgb(hexcol)) ** 2.0


def hue(h):
    """A bright, even rainbow (linear light), h in 0..1."""
    stops = [(1.0, 0.16, 0.36), (1.0, 0.42, 0.08), (1.0, 0.80, 0.12), (0.30, 0.95, 0.25), (0.08, 0.85, 0.85), (0.16, 0.42, 1.0), (0.62, 0.24, 1.0)]
    x = min(max(h, 0), 0.9999) * (len(stops) - 1)
    i = int(x)
    return (np.array(stops[i]) * (1 - (x - i)) + np.array(stops[i + 1]) * (x - i)) ** 1.6


class Scene:
    def __init__(self, times, route, code, theme, lift, seed, size=(W, H)):
        self.times, self.route, self.lift = times, route, lift
        self.chimes, self.size = route[1], size
        self.end = times[-1][0]
        self.wall = [lin(c) for c in THEMES[theme]]
        self.col = [hue(0.5 - 0.5 * math.cos(2 * math.pi * (i / 30 + seed % 10 / 10))) for i in range(len(self.chimes))]   # a slow rainbow
        self.t = np.array([c.t for c in self.chimes])
        self.rng = random.Random(seed)
        self.sparks = [[(self.rng.uniform(-1, 1), self.rng.uniform(0.2, 1), self.rng.uniform(2, 6.5), self.rng.uniform(-0.3, 1)) for _ in range(9)]
                       for _ in self.chimes]
        # the camera glides: the marble's path, averaged over about a second
        n = int((self.end + END_S + 1) * FPS)
        p = np.array([M.position(route, min(i / FPS, self.end + 0.25)) for i in range(n)])
        k = np.exp(-0.5 * (np.arange(-60, 61) / 24) ** 2)
        k /= k.sum()
        self.cam = np.stack([np.convolve(np.pad(p[:, j], 60, "edge"), k, "valid") for j in (0, 1)], 1)
        self.spin = np.cumsum(np.gradient(p[:, 0])) / M.RB
        self._gl(code)

    def _gl(self, code):
        c = self.ctx = context()
        w, h = self.size
        P = lambda v, f=None: c.program(vertex_shader=v, fragment_shader=f) if f else c.program(vertex_shader=v)     # noqa: E731
        self.p_bar, self.p_wall, self.p_ball = P(BAR_VS, BAR_FS), P(WALL_VS, WALL_FS), P(BALL_VS, BALL_FS)
        self.p_dot, self.p_bright, self.p_blur, self.p_post = P(DOT_VS, DOT_FS), P(QUAD_VS, BRIGHT_FS), P(QUAD_VS, BLUR_FS), P(QUAD_VS, POST_FS)
        self.s_bar = P(BAR_VS, "#version 330\nvoid main() {}")
        self.s_ball = P(BALL_VS, "#version 330\nvoid main() {}")
        bv, bi = _box()
        sv, si = _sphere()
        bvb, bib, svb, sib = c.buffer(bv.tobytes()), c.buffer(bi.tobytes()), c.buffer(sv.tobytes()), c.buffer(si.tobytes())
        self.inst, self.dots = c.buffer(reserve=400 * 48, dynamic=True), c.buffer(reserve=1200 * 32, dynamic=True)
        q = c.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], "f4").tobytes())
        bar = lambda p, col: c.vertex_array(p, [(bvb, "3f 3f", "n", "s"), (self.inst, "4f 4f 4f/i" if col else "4f 4f 4x4/i", *(("i_pos", "i_size", "i_col") if col else ("i_pos", "i_size")))], bib)   # noqa: E731
        self.v_bar, self.v_sbar = bar(self.p_bar, True), bar(self.s_bar, False)
        self.v_ball, self.v_sball = c.vertex_array(self.p_ball, [(svb, "3f", "n")], sib), c.vertex_array(self.s_ball, [(svb, "3f", "n")], sib)
        self.v_wall = c.vertex_array(self.p_wall, [(q, "2f", "q")])
        self.v_dot = c.vertex_array(self.p_dot, [(q, "2f", "q"), (self.dots, "4f 4f/i", "i_pos", "i_col")])
        quad = lambda p: c.vertex_array(p, [(q, "2f", "q")])      # noqa: E731
        self.v_bright, self.v_blur, self.v_post = quad(self.p_bright), quad(self.p_blur), quad(self.p_post)
        self.shadow = c.depth_texture((2048, 2048))
        self.shadow.compare_func = "<="
        self.shadow.repeat_x = self.shadow.repeat_y = False
        self.f_shadow = c.framebuffer(depth_attachment=self.shadow)
        self.f_ms = c.framebuffer([c.renderbuffer((w, h), 4, samples=4, dtype="f2")], c.depth_renderbuffer((w, h), samples=4))
        self.t_hdr = c.texture((w, h), 4, dtype="f2")
        self.f_hdr = c.framebuffer([self.t_hdr])
        g = (w // 4, h // 4)
        self.t_a, self.t_b = c.texture(g, 4, dtype="f2"), c.texture(g, 4, dtype="f2")
        for t in (self.t_a, self.t_b, self.t_hdr):
            t.repeat_x = t.repeat_y = False
        self.f_a, self.f_b = c.framebuffer([self.t_a]), c.framebuffer([self.t_b])
        self.f_out = c.framebuffer([c.texture((w, h), 4)])
        im = Image.open(os.path.join(ROOT, "assets", "flags", f"{code}.png")).convert("RGB")
        s = min(im.size)
        im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2)).resize((256, 256), Image.LANCZOS)
        self.flag = c.texture((256, 256), 3, im.tobytes())
        self.flag.build_mipmaps()

    def _set(self, p, **kw):
        for k, v in kw.items():
            if k in p:
                if isinstance(v, np.ndarray):
                    p[k].write(v.astype("f4").tobytes())
                else:
                    p[k].value = v

    def frame(self, t):
        """BGRA picture (top row first) of the scene at time t."""
        c, f = self.ctx, min(int(round(t * FPS)), len(self.cam) - 1)
        w, h = self.size
        after = t - self.end
        back = 0.0 if after < 0.35 else 1 - (1 - min(1, (after - 0.35) / (END_S - 0.55))) ** 3      # the pull back at the end
        cx, cy = self.cam[f]
        zoom = 1 + 2.2 * back
        cy -= 13.0 * back
        focus = np.array([cx * 0.42 * (1 - back), -(cy + 1.2 * (1 - back)), 0.6])
        eye = focus + np.array([1.8, 5.0, CAM_Z]) * zoom
        vp = _persp(FOV, w / h, 4, 160) @ _look(eye, focus)
        reach = 11 * zoom + 2
        svp = _ortho(7 + 5 * (zoom - 1), reach, 0, 90) @ _look(focus + LIGHT * 45, focus)
        lifted = min(1, max(0, (t - self.lift) / 0.25)) if self.lift else 0
        wall = self.wall[0] * (1 - lifted) + self.wall[1] * lifted

        inst, lamps = [], []
        for i, k in enumerate(self.chimes):
            if abs(k.y - cy) > reach + 3:
                continue
            age = t - k.t
            idle = 0.01 + 0.16 * lifted
            light, dip = idle, 0.0
            if age >= 0:
                light = 0.42 + (0.95 + 0.45 * k.power) * math.exp(-age * 5.5)
                dip = 0.16 * math.exp(-age * 11) * math.cos(age * 34)
                lamps.append((math.exp(-age * 3.2) * (1.5 + 0.8 * k.power) + 0.10, i))
            x, y, a = k.x - k.nx * dip, k.y - k.ny * dip, math.atan2(k.nx, -k.ny)
            last = 1.0 if i < len(self.chimes) - 1 else 1.6
            inst.append([x, -y, BAR_Z, -a, k.half * last, M.THICK / 2, BAR_D, 0.09, *self.col[i], light])
            inst.append([k.x - k.nx * 0.02, -(k.y - k.ny * 0.02), BAR_Z / 2 - 0.1, -a, 0.07, 0.07, BAR_Z / 2, 0.03, 0.5, 0.5, 0.55, 0.0])
        self.inst.write(np.array(inst, "f4").tobytes())
        lamps = sorted(lamps, reverse=True)[:10]
        lp, lc = np.zeros((10, 4)), np.zeros((10, 3))
        for j, (v, i) in enumerate(lamps):
            lp[j], lc[j] = (self.chimes[i].x, -self.chimes[i].y + 0.1, BAR_Z + 0.2, v), self.col[i]

        px, py = M.position(self.route, min(t, self.end + 0.9))
        at = np.array([px, -py, BAR_Z])
        a = -self.spin[f] * 0.6
        spin = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
        hit = int(np.searchsorted(self.t, t, "right")) - 1
        glow = self.col[hit] if hit >= 0 else np.array([0.5, 0.5, 0.6])

        c.enable(moderngl.DEPTH_TEST)
        self.f_shadow.use()
        self.f_shadow.clear(depth=1.0)
        c.viewport = (0, 0, 2048, 2048)
        self._set(self.s_bar, vp=svp.T)
        self.v_sbar.render(instances=len(inst))
        self._set(self.s_ball, vp=svp.T, at=at, r=M.RB, spin=spin.T)
        self.v_sball.render()

        self.f_ms.use()
        c.viewport = (0, 0, w, h)
        self.f_ms.clear(0, 0, 0, 1, depth=1.0)
        self.shadow.use(0)
        self.flag.use(1)
        common = dict(vp=vp.T, eye=eye, sun=LIGHT, svp=svp.T, shadow=0, bias=0.0012, lamp=lp, lamp_col=lc)
        self._set(self.p_wall, wall=wall, mid=(0.0, float(-cy)), **common)
        self.v_wall.render(moderngl.TRIANGLE_STRIP)
        self._set(self.p_bar, **common)
        self.v_bar.render(instances=len(inst))
        self._set(self.p_ball, at=at, r=M.RB, spin=spin.T, flag=1, glow=glow, **common)
        self.v_ball.render()

        dots = []
        for j in range(1, 17):                                   # trail
            u = t - j * 0.013
            if u > 0 and t < self.end + 0.9:
                x, y = M.position(self.route, u)
                dots.append([x, -y, BAR_Z - 0.05, M.RB * (0.95 - 0.045 * j), *glow, 0.30 * (1 - j / 17)])
        for i in range(max(0, hit - 5), hit + 1):                # sparks and a soft ring of light at each hit
            k, age = self.chimes[i], t - self.chimes[i].t
            hx, hy = k.x + k.nx * M.THICK / 2, k.y + k.ny * M.THICK / 2
            if age < 0.16:
                dots.append([hx, -hy, BAR_Z + 0.4, 0.7 + 4 * age, *self.col[i], 0.9 * (1 - age / 0.16)])
            if age < 0.5:
                for sx, up, sp, z in self.sparks[i]:
                    d = (1 - math.exp(-5 * age)) / 5 * sp
                    dx, dy = -k.ny * sx + k.nx * up, k.nx * sx + k.ny * up
                    dots.append([hx + dx * d, -(hy + dy * d + 4 * age * age), BAR_Z + z * d * 0.4, 0.085 * (1 - age / 0.5) + 0.02, *(self.col[i] * 0.7 + 0.5), 1.5 * (1 - age / 0.5)])
        if dots:
            c.enable(moderngl.BLEND)
            c.blend_func = moderngl.ONE, moderngl.ONE
            self.f_ms.depth_mask = False
            self.dots.write(np.array(dots, "f4").tobytes())
            self._set(self.p_dot, vp=vp.T)
            self.v_dot.render(moderngl.TRIANGLE_STRIP, instances=len(dots))
            self.f_ms.depth_mask = True
            c.disable(moderngl.BLEND)
        c.copy_framebuffer(self.f_hdr, self.f_ms)

        c.disable(moderngl.DEPTH_TEST)
        self.f_a.use()
        self.t_hdr.use(0)
        self._set(self.p_bright, src=0)
        self.v_bright.render(moderngl.TRIANGLE_STRIP)
        for _ in range(2):
            self.f_b.use()
            self.t_a.use(0)
            self._set(self.p_blur, src=0, d=(1.6 / self.t_a.width, 0.0))
            self.v_blur.render(moderngl.TRIANGLE_STRIP)
            self.f_a.use()
            self.t_b.use(0)
            self._set(self.p_blur, src=0, d=(0.0, 1.6 / self.t_a.height))
            self.v_blur.render(moderngl.TRIANGLE_STRIP)
        self.f_out.use()
        self.t_hdr.use(0)
        self.t_a.use(1)
        d = t - self.lift if self.lift else -1
        self._set(self.p_post, src=0, glow=1, flash=0.06 * (1 - d / 0.3) if 0 <= d < 0.3 else 0.0)
        self.v_post.render(moderngl.TRIANGLE_STRIP)
        return np.frombuffer(self.f_out.read(components=4), np.uint8).reshape(h, w, 4)[::-1]

    def close(self):
        self.ctx.release()


def _hud(cr, text, flags, t, scene, info):
    n, done = len(scene.t), int(np.searchsorted(scene.t, t, "right"))
    for i, line in enumerate(info["hook"]):
        text.draw(cr, line, 540, 232 + i * 84, 70, "#FFFFFF", max_w=940)
    age = t - scene.t[done - 1] if done else 9
    pop = 1 + 0.16 * math.exp(-age * 12)
    full = done == n
    cr.save()
    cr.translate(540, 408)
    cr.scale(pop, pop)
    render._rounded(cr, -150, -42, 300, 84, 42)
    cr.set_source_rgba(0, 0, 0, 0.42)
    cr.fill()
    flags.rect(cr, info["code"], -92, 0, 66, 44, radius=7, border=3)
    text.draw(cr, f"{done}/{n}", 38, 17, 46, "#FFD84D" if full else "#FFFFFF", shadow=False, max_w=180)
    cr.restore()
    if t < scene.end + 0.35:
        text.draw(cr, info['song'], 540, 1500, 30, "#FFFFFF", bold=True, alpha=0.75, max_w=760)
    else:
        a = min(1.0, (t - scene.end - 0.35) * 5)
        s = 1 + 0.25 * math.exp(-(t - scene.end - 0.35) * 9)
        cr.set_source_rgba(0, 0, 0, 0.42 * a)
        cr.paint()
        cr.save()
        cr.translate(540, 1010)
        cr.scale(s, s)
        text.draw(cr, info["card"][0], 0, 0, 118, "#FFFFFF", alpha=a, max_w=940)
        cr.restore()
        text.draw(cr, info["card"][1], 540, 1108, 50, "#FFD84D", alpha=a, max_w=900)


def render_video(scene, info, wav, out, stills=None, log=print):
    """Draw the whole video with the soundtrack `wav`. stills: [seconds] returns those pictures instead."""
    text, flags = render.TextCache(), render.Flags()
    shade = cairo.LinearGradient(0, 0, 0, 560)            # keeps the title readable over bright chimes
    shade.add_color_stop_rgba(0, 0, 0, 0, 0.50)
    shade.add_color_stop_rgba(1, 0, 0, 0, 0)
    total = scene.end + END_S
    w, h = scene.size

    def picture(t):
        a = np.ascontiguousarray(scene.frame(t))
        surf = cairo.ImageSurface.create_for_data(a, cairo.FORMAT_RGB24, w, h)
        cr = cairo.Context(surf)
        cr.scale(w / 1080, h / 1920)
        cr.set_source(shade)
        cr.paint()
        _hud(cr, text, flags, t, scene, info)
        surf.flush()
        surf.finish()
        return a

    if stills is not None:
        return [Image.fromarray(picture(t)[..., 2::-1].copy()) for t in stills]
    cmd = [render.ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
           "-i", wav, "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-g", "60", "-c:a", "aac", "-b:a", "192k",
           "-t", f"{total:.3f}", "-movflags", "+faststart", out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(total * FPS)
    for f in range(n):
        proc.stdin.write(picture(f / FPS).tobytes())
        if f and f % 300 == 0:
            log(f"[marble] frame {f}/{n}")
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return total
