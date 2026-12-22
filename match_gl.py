"""Draws a country-v-country match (cup and home nation run) as a toy box on a table: googly-eyed flag balls inside rings built
from painted wooden blocks. A broken ring tumbles apart, one of its blocks flies into that country's score tray, and a few stay
on the table. Max picked this look on 22 Dec 2026 to replace the glowing rings on black that every escape channel has.

The physics is sim.py's and is never touched here. ModernGL without a window, like marble_gl.py: the graphics card on the PC,
Mesa's software renderer on GitHub, so everything that doesn't move is baked once and the shaders stay cheap.
"""
import math
import os
import random
import subprocess
import time

import cairo
import moderngl
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import audio
import marble_gl as G
import music
import render
import sim
import teams
import tiktok_sounds
import zernio

W, H, FPS = 1080, 1920, sim.FPS
FONT = os.path.join(render.ROOT, "assets", "fonts", "Fredoka-Bold.ttf")
CREAM, BROWN, SUN_YELLOW = "#FFF6E3", "#4A2A16", "#FFD65C"
CARD_SECONDS = render.CARD_SECONDS
# table colour, how much wood grain shows (painted tables show less), block colours by ring. Consecutive videos never share one.
THEMES = {
    "oak":    ("#D9A066", 1.0, ["#E8503A", "#F4B73B", "#3F8FD2", "#EFE3C8", "#4FA96B"]),
    "mint":   ("#8CCDB6", 0.4, ["#F26B4E", "#FBE3B0", "#2F6FA8", "#F2B134", "#D9486E"]),
    "walnut": ("#9A6A48", 1.0, ["#F2B134", "#58B09C", "#EFE3C8", "#E4572E", "#6FB7E0"]),
    "sky":    ("#8DBFE6", 0.4, ["#F4B73B", "#E8503A", "#FFF0D6", "#3C9A6B", "#7A5BB5"]),
    "coral":  ("#EDA48F", 0.4, ["#2E86AB", "#FFF0D6", "#F2B134", "#3C9A6B", "#C73E4B"]),
}
FINAL_THEME = "final"
FINAL = ("#7F2A35", 0.6, ["#F2C14E", "#FFF0D6", "#E0A02F", "#D8574A", "#F7D98B"])

BLOCK_W, BLOCK_H, BLOCK_L = 0.10, 0.24, 0.52       # half width, half height, length along the ring
EYE = np.array([0, -6.2, 24.5])
FOCUS = np.array([0, -0.35, 0.0])
FOV = math.radians(43.5)
SUN = np.array([-0.45, 0.42, 0.79]) / np.linalg.norm([-0.45, 0.42, 0.79])
TRAY_PX = ((232, 398), (848, 398))                 # screen centres of the two score trays
TRAY_HALF = (1.90, 0.40)                           # their half size on the table
FLY_S, BURST_S, HOP_S = 0.65, 1.5, 0.35            # block to tray; blocks gone; a hit ring's blocks hop
STATUS_Y, STANDING_Y = 1476, 1538         # the lower one stays above TikTok's buttons and caption

BOX_VS = """
#version 330
uniform mat4 vp; in vec3 n; in vec3 s; in vec4 i_pos; in vec4 i_size; in vec4 i_col; in vec4 i_rot;
out vec3 wp; out vec3 wn; out vec3 lp; out vec4 col;
void main() {
    vec3 p = s * (i_size.xyz - i_size.w) + n * i_size.w, k = i_rot.xyz; lp = p;
    float c = cos(i_rot.w), q = sin(i_rot.w);
    p = p * c + cross(k, p) * q + k * dot(k, p) * (1.0 - c);
    vec3 m = n * c + cross(k, n) * q + k * dot(k, n) * (1.0 - c);
    float d = cos(i_pos.w), e = sin(i_pos.w); mat3 r = mat3(d, e, 0, -e, d, 0, 0, 0, 1);
    wp = r * p + i_pos.xyz; wn = r * m; col = i_col; gl_Position = vp * vec4(wp, 1);
}"""
NOISE = """
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y); }
"""
LIGHT = """
uniform vec3 eye; uniform vec3 sun; uniform mat4 svp; uniform sampler2DShadow shadow;
float lit(vec3 p) {
    vec4 q = svp * vec4(p, 1); vec3 c = q.xyz * 0.5 + 0.5; c.z -= 0.0015; float t = 1.5 / 2048.0;
    return (2.0 * texture(shadow, c) + texture(shadow, c + vec3(t, t, 0)) + texture(shadow, c + vec3(-t, t, 0))
            + texture(shadow, c + vec3(t, -t, 0)) + texture(shadow, c + vec3(-t, -t, 0))) / 6.0;
}"""
BOX_FS = "#version 330\n" + NOISE + LIGHT + """
in vec3 wp; in vec3 wn; in vec3 lp; in vec4 col; out vec4 o;
void main() {
    vec3 n = normalize(wn), v = normalize(eye - wp), h = normalize(sun + v);
    float sh = lit(wp + n * 0.03), d = max(dot(n, sun), 0.0) * sh, ao = 0.62 + 0.38 * smoothstep(0.0, 0.45, wp.z);
    vec2 g = vec2(lp.x * 3.0 + col.a * 40.0, (lp.y + lp.z) * 26.0 + col.a * 9.0);
    vec3 b = col.rgb * (0.88 + 0.30 * (0.6 * noise(g) + 0.3 * noise(g * 2.3)));
    o = vec4(b * (0.50 * ao * (0.8 + 0.2 * n.z) + d) + 0.10 * pow(max(dot(n, h), 0.0), 24.0) * sh, 1);
}"""
BAKE_FS = "#version 330\n" + NOISE + """
uniform vec3 base; uniform float grain; in vec2 uv; out vec4 o;
float fbm(vec2 p) { return 0.5 * noise(p) + 0.25 * noise(p * 2.1) + 0.125 * noise(p * 4.3) + 0.0625 * noise(p * 8.7); }
void main() {
    vec2 p = (uv - 0.5) * vec2(13.0, 22.8);
    float w = fbm(vec2(p.x * 3.6 + sin(p.y * 0.35) * 0.8, p.y * 0.3)), k = p.x / 2.15;
    float gap = smoothstep(0.0, 0.03, 1.0 - 2.0 * abs(fract(k) - 0.5));
    vec3 b = base * (1.0 + grain * (0.34 * w - 0.18) + 0.10 * (hash(vec2(floor(k), 1.0)) - 0.5));
    o = vec4(b * mix(0.70, 1.0, gap), 1);
}"""
TABLE_VS = """
#version 330
uniform mat4 vp; in vec2 q; out vec3 wp;
void main() { wp = vec3(q * vec2(6.5, 11.4) * 1.5, 0); gl_Position = vp * vec4(wp, 1); }"""
TABLE_FS = "#version 330\n" + LIGHT + """
uniform sampler2D wood; in vec3 wp; out vec4 o;
void main() { o = vec4(texture(wood, wp.xy / vec2(13.0, 22.8) + 0.5).rgb * (0.40 + 0.66 * lit(wp)), 1); }"""
BALL_VS = """
#version 330
uniform mat4 vp; uniform vec3 at; uniform float r; uniform vec3 squash; in vec3 n; out vec3 wn; out vec3 wp;
void main() { wn = n; vec2 d = squash.xy; vec3 p = n * (1.0 + squash.z * 0.4); p.xy -= d * dot(n.xy, d) * squash.z * 1.4;
    wp = at + p * r; gl_Position = vp * vec4(wp, 1); }"""
BALL_FS = "#version 330\n" + LIGHT + """
uniform sampler2D flag; uniform vec2 pup; uniform float tilt; uniform float joy; uniform float mood; uniform float blink;
in vec3 wn; in vec3 wp; out vec4 o;
void main() {
    vec3 n = normalize(wn), v = normalize(eye - wp), h = normalize(sun + v);
    float c = cos(tilt), s = sin(tilt); vec2 p = mat2(c, -s, s, c) * n.xy;
    vec3 t = texture(flag, vec2(p.x, -p.y) * 0.49 + 0.5).rgb; t *= t;
    float d = max(dot(n, sun), 0.0) * (0.35 + 0.65 * lit(wp + n * 0.06));
    vec3 a = t * (0.50 + 0.80 * d) + 0.35 * pow(max(dot(n, h), 0.0), 60.0);
    a *= 1.0 - 0.45 * pow(1.0 - max(dot(n, v), 0.0), 3.0);
    float aa = min((fwidth(p.x) + fwidth(p.y)) * 2.4, 0.2);         // outside the branch: derivatives inside one are undefined
    if (n.z > 0.08) for (int k = -1; k <= 1; k += 2) {
        vec2 e = (p - vec2(float(k) * 0.35, 0.12)) / (1.0 + 0.20 * joy);
        float R = length(e) / 0.31;
        vec3 w = mix(vec3(0.02), vec3(0.97), smoothstep(1.0 - aa * 2.0, 1.0, length(e - pup * 0.135) / 0.16));
        w += 0.6 * (1.0 - smoothstep(0.0, 0.05, length(e - vec2(-0.09, 0.12))));
        // eyelids: mood > 0 droops at the outside (sad), < 0 at the inside (determined)
        float edge = mix(0.40, mood > 0.0 ? 0.08 : 0.13, abs(mood)) - 0.62 * mood * float(k) * e.x;
        edge = mix(edge, -0.40, blink);
        w = mix(w, t * 0.45 + 0.03, smoothstep(-0.012, 0.012, e.y - edge));
        a = mix(a, vec3(0.015), 1.0 - smoothstep(1.13 - aa, 1.13, R));
        a = mix(a, w * (0.75 + 0.3 * d), 1.0 - smoothstep(1.0 - aa, 1.0, R));
    }
    o = vec4(a, 1);
}"""
POST_FS = """
#version 330
uniform sampler2D src; in vec2 uv; out vec4 o;
void main() { vec3 c = texture(src, uv).rgb * (1.0 - 0.22 * pow(length(uv - 0.5) * 1.35, 2.5));
    o = vec4(sqrt(c / (1.0 + max(max(c.r, max(c.g, c.b)) - 0.9, 0.0))).bgr, 1); }"""


def look(theme):
    return FINAL if theme == FINAL_THEME else THEMES.get(theme) or THEMES["oak"]


def wrap(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def back_out(x):
    x = min(1.0, max(0.0, x)) - 1
    return 1 + 2.4 * x ** 3 + 1.4 * x ** 2


class Eyes:
    """Googly eyes: each pupil is a little weight on a spring that the ball's own movement throws about."""

    def __init__(self, frames, i):
        p = np.array([(f[2][i][0] / 100, -f[2][i][1] / 100) for f in frames])
        v = np.gradient(p, axis=0) * FPS if len(p) > 1 else np.zeros_like(p)
        a = np.gradient(v, axis=0) * FPS if len(p) > 1 else np.zeros_like(p)
        self.pup, self.tilt = np.zeros_like(p), np.zeros(len(p))
        q, u, lean = np.array([0.0, -0.3]), np.zeros(2), 0.0
        for f in range(len(p)):
            for _ in range(3):
                u = u + (-60 * (q - [0, -0.3]) - 5 * u - 0.5 * a[f]) / (FPS * 3)
                q = q + u / (FPS * 3)
                r = math.hypot(*q)
                if r > 1:                                    # it rattles off the rim
                    n = q / r
                    q, u = n, u - 1.5 * max(0.0, float(u @ n)) * n
            lean += (max(-0.35, min(0.35, -0.035 * v[f][0])) - lean) * 0.12
            self.pup[f], self.tilt[f] = q, lean


class Scene:
    def __init__(self, match, codes, theme, size=(W, H)):
        self.m, self.codes, self.size = match, codes, size
        self.win_t = len(match.frames) / FPS
        self.table, self.grain, pal = look(theme)
        self.rng = rng = random.Random(match.seed)
        self.breaks = {e.ring: e for e in match.events if e.kind == "break"}
        self.order = sorted(self.breaks.values(), key=lambda e: e.t)
        self.hits = [e for e in match.events if e.kind == "bounce"]
        self.eyes = [Eyes(match.frames, i) for i in (0, 1)]
        self.vp = G._persp(FOV, W / H, 2, 80) @ G._look(EYE, FOCUS)
        self.svp = G._ortho(8.5, 12.5, 0, 60) @ G._look(SUN * 30, np.zeros(3))
        self.trays = [self.on_table(*p) for p in TRAY_PX]

        spots = [(-4.6 + 1.5 * i + rng.uniform(-0.35, 0.35), -7.0 - 0.95 * j + rng.uniform(-0.25, 0.25)) for i in range(7) for j in range(3)]
        rng.shuffle(spots)                                   # where loose blocks end up, under the arena
        self.rings = []
        for k, ring in enumerate(match.rings):
            r, span = ring.radius / 100, 2 * math.pi - 2 * ring.gap_half
            n = max(5, round(r * span / BLOCK_L))
            g = np.random.default_rng(match.seed % 1_000_003 + k)
            ax = g.normal(size=(n, 3))
            b = {"r": r, "n": n, "rel": ring.gap_half + span * (np.arange(n) + 0.5) / n, "half": r * span / n / 2 - 0.018,
                 "col": G.lin(pal[k % len(pal)]), "tone": g.random(n), "axis": ax / np.linalg.norm(ax, axis=1, keepdims=True),
                 "spin": g.uniform(3, 8, n), "sp": g.uniform(0.7, 1.3, n), "off": g.uniform(-0.4, 0.4, (n, 2)), "up": g.uniform(0.6, 1.1, n)}
            if k in self.breaks:
                e = self.breaks[k]
                ang = match.frames[min(int(e.t * FPS), len(match.frames) - 1)][0][k]
                a = -(ang + b["rel"])
                near = np.abs(wrap(a + math.atan2(e.y - sim.CY, e.x - sim.CX)))
                low = [int(j) for j in np.argsort(np.sin(a)) if j != int(np.argmin(near))]     # the lowest blocks drop out onto the table
                b.update(a0=a, near=near, hero=int(np.argmin(near)), stay={j: spots.pop() for j in low[:2] if spots})
            self.rings.append(b)
        self.loose = [(x, y, rng.uniform(0, math.pi), G.lin(rng.choice(pal)), rng.random()) for x, y in spots[:4]]
        self.party = [(rng.uniform(0, 2 * math.pi), rng.uniform(2.5, 9), rng.uniform(6, 13), G.lin(rng.choice(pal)), rng.uniform(4, 12), rng.gauss(0, 1), rng.gauss(0, 1))
                      for _ in range(70)]
        self.tray_boxes = self._tray_boxes()
        self._gl()

    def on_table(self, px, py):
        """The point of the table (z = 0) under a screen position."""
        inv = np.linalg.inv(self.vp)
        x, y = 2 * px / W - 1, 1 - 2 * py / H
        a, b = (inv @ [x, y, z, 1] for z in (-1, 1))
        a, b = a[:3] / a[3], b[:3] / b[3]
        p = a + (b - a) * (a[2] / (a[2] - b[2]))
        return p[:2]

    def slot(self, side, n):
        x, y = self.trays[side]
        step = 2 * (TRAY_HALF[0] - 0.12) / sim.WIN_AT
        n = n if side == 0 else sim.WIN_AT - 1 - n           # both fill from the outside in
        return x + (n - (sim.WIN_AT - 1) / 2) * step, y, step / 2 - 0.05

    def _tray_boxes(self):
        out, wood = [], G.lin("#7A4A2A")
        for side in (0, 1):
            (x, y), (hx, hy) = self.trays[side], TRAY_HALF
            out.append([x, y, 0.05, 0, hx, hy, 0.05, 0.03, *wood * 0.55, 0.3, 0, 0, 1, 0])
            for dy in (-1, 1):
                out.append([x, y + dy * hy, 0.13, 0, hx + 0.06, 0.06, 0.13, 0.03, *wood, 0.1 + dy * 0.1, 0, 0, 1, 0])
            for dx in range(sim.WIN_AT + 1):
                edge = dx in (0, sim.WIN_AT)
                px = x - hx + 2 * hx * dx / sim.WIN_AT
                out.append([px, y, 0.13 if edge else 0.09, 0, 0.06 if edge else 0.025, hy, 0.13 if edge else 0.09, 0.02, *wood, 0.7, 0, 0, 1, 0])
        return out

    def _gl(self):
        c = self.ctx = G.context()
        w, h = self.size
        P = lambda v, f="#version 330\nvoid main() {}": c.program(vertex_shader=v, fragment_shader=f)      # noqa: E731
        B = lambda a: c.buffer(a.tobytes())                                                                # noqa: E731
        self.p_box, self.p_table, self.p_ball, self.p_post = P(BOX_VS, BOX_FS), P(TABLE_VS, TABLE_FS), P(BALL_VS, BALL_FS), P(G.QUAD_VS, POST_FS)
        self.s_box, self.s_ball = P(BOX_VS), P(BALL_VS)
        bv, bi = G._box(1)                                   # ~340 blocks: a plain bevel looks the same at this size and is 9x cheaper
        sv, si = G._sphere(48, 32)
        bvb, bib, svb, sib, q = B(bv), B(bi), B(sv), B(si), B(np.array([-1, -1, 1, -1, -1, 1, 1, 1], "f4"))
        self.inst = c.buffer(reserve=1200 * 64, dynamic=True)
        self.v_box = c.vertex_array(self.p_box, [(bvb, "3f 3f", "n", "s"), (self.inst, "4f 4f 4f 4f/i", "i_pos", "i_size", "i_col", "i_rot")], bib)
        self.v_sbox = c.vertex_array(self.s_box, [(bvb, "3f 3f", "n", "s"), (self.inst, "4f 4f 4x4 4f/i", "i_pos", "i_size", "i_rot")], bib)
        self.v_ball, self.v_sball = (c.vertex_array(p, [(svb, "3f", "n")], sib) for p in (self.p_ball, self.s_ball))
        self.v_table = c.vertex_array(self.p_table, [(q, "2f", "q")])
        self.v_post = c.vertex_array(self.p_post, [(q, "2f", "q")])
        self.shadow = c.depth_texture((2048, 2048))
        self.shadow.compare_func = "<="
        self.shadow.repeat_x = self.shadow.repeat_y = False
        self.f_shadow = c.framebuffer(depth_attachment=self.shadow)
        self.f_ms = c.framebuffer([c.renderbuffer((w, h), 4, samples=4, dtype="f2")], c.depth_renderbuffer((w, h), samples=4))
        self.t_hdr = c.texture((w, h), 4, dtype="f2")
        self.f_hdr = c.framebuffer([self.t_hdr])
        self.f_out = c.framebuffer([c.texture((w, h), 4)])
        self.wood = c.texture((1300, 2280), 4, dtype="f2")   # the table top never changes: draw its grain once
        bake = P(G.QUAD_VS, BAKE_FS)
        self._set(bake, base=G.lin(self.table), grain=self.grain)
        c.framebuffer([self.wood]).use()
        c.vertex_array(bake, [(q, "2f", "q")]).render(moderngl.TRIANGLE_STRIP)
        self.wood.build_mipmaps()
        self.flags = []
        for code in self.codes:
            im = Image.open(os.path.join(render.ROOT, "assets", "flags", f"{code}.png")).convert("RGB")
            s = min(im.size)
            im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2)).resize((512, 512), Image.LANCZOS)
            t = c.texture((512, 512), 3, im.tobytes())
            t.build_mipmaps()
            self.flags.append(t)

    _set = G.Scene._set

    # ------------------------------------------------------------- the blocks --

    def _ring(self, k, t, angles, hits):
        """Instances (n, 16) of a standing ring; blocks beside a fresh hit hop."""
        b = self.rings[k]
        a = -(angles[k] + b["rel"])
        z = np.full(b["n"], BLOCK_H)
        for e in hits:
            if e.ring == k:
                da = wrap(a + math.atan2(e.y - sim.CY, e.x - sim.CX)) * b["r"]
                x = (t - e.t) / HOP_S
                z += (0.06 + 0.22 * min(1, e.v / 1100)) * np.exp(-(da / 0.55) ** 2) * 4 * x * (1 - x)
        o = np.zeros((b["n"], 16))
        o[:, 0], o[:, 1], o[:, 2], o[:, 3] = np.cos(a) * b["r"], np.sin(a) * b["r"], z, a + np.pi / 2
        o[:, 4:8] = b["half"], BLOCK_W, BLOCK_H, 0.035
        o[:, 8:11], o[:, 11], o[:, 14] = b["col"], b["tone"], 1
        return o

    def _burst(self, k, t):
        """A broken ring: its blocks tumble away, one goes to the score tray, two stay on the table."""
        b, e = self.rings[k], self.breaks[k]
        age, a = t - e.t, b["a0"]
        o = np.zeros((b["n"], 16))
        o[:, 3], o[:, 4:8] = a + np.pi / 2, (b["half"], BLOCK_W, BLOCK_H, 0.035)
        o[:, 8:11], o[:, 11], o[:, 12:15] = b["col"], b["tone"], b["axis"]
        x0, y0 = np.cos(a) * b["r"], np.sin(a) * b["r"]
        near = np.exp(-b["near"] * 0.8)
        d = (1.6 + 4.2 * near) * b["sp"] * (1 - math.exp(-2 * age)) / 1.4
        o[:, 0], o[:, 1] = x0 + np.cos(a + b["off"][:, 0]) * d, y0 + np.sin(a + b["off"][:, 1]) * d
        o[:, 2] = np.maximum(BLOCK_H * 0.7, BLOCK_H + (3 + 3 * near) * b["up"] * age - 7.5 * age * age)
        o[:, 15] = b["spin"] * min(age, 0.9)
        o[:, 4:8] *= max(0.0, min(1.0, (BURST_S - age) * 4))
        keep = np.full(b["n"], age < BURST_S)

        for j, (x, y) in b["stay"].items():                  # thrown clear, then left lying there
            u = min(1.0, age / 0.95)
            o[j, 0], o[j, 1] = x0[j] + (x - x0[j]) * u, y0[j] + (y - y0[j]) * u
            o[j, 2] = BLOCK_W + (BLOCK_H - BLOCK_W) * (1 - u) + 4 * 2.6 * u * (1 - u)
            o[j, 4:8] = b["half"], BLOCK_W, BLOCK_H, 0.035
            o[j, 12:16] = 1, 0, 0, u * (2 * math.pi + math.pi / 2)       # lands on its side
            keep[j] = True
        side, j = e.ball, b["hero"]
        n = sum(1 for q in self.order if q.ball == side and q.t < e.t)
        x, y, half = self.slot(side, n)
        u = ease(age / FLY_S)
        o[j, 0], o[j, 1] = x0[j] + (x - x0[j]) * u, y0[j] + (y - y0[j]) * u
        settle = 0.16 * math.exp(-(age - FLY_S) * 7) * abs(math.sin((age - FLY_S) * 14)) if age > FLY_S else 0
        o[j, 2] = BLOCK_H + 0.08 * u + 4 * 3.2 * u * (1 - u) + settle
        turn = wrap(a[j] + np.pi / 2)
        o[j, 3] = turn * (1 - u)
        o[j, 4:8] = b["half"] + (half - b["half"]) * u, BLOCK_W + (0.27 - BLOCK_W) * u, BLOCK_H, 0.035 + 0.02 * u
        o[j, 12:16] = 1, 0, 0, 2 * math.pi * u
        keep[j] = True
        return o[keep]

    def _blocks(self, t, angles):
        hits = [e for e in self.hits if 0 <= t - e.t < HOP_S]
        parts = [np.array(self.tray_boxes)]
        for k in range(len(self.rings)):
            if k in self.breaks and t >= self.breaks[k].t:
                parts.append(self._burst(k, t))
            elif t < self.win_t:
                parts.append(self._ring(k, t, angles, hits))
            else:                                            # the rings nobody needed sink away for the winner
                o = self._ring(k, self.win_t, angles, [])
                u = ease((t - self.win_t) / 0.35)
                o[:, 2] -= u * 0.6
                o[:, 4:8] *= 1 - u
                if u < 1:
                    parts.append(o)
        parts.append(np.array([[x, y, BLOCK_W, a, 0.25, BLOCK_H, BLOCK_W, 0.035, *col, tone, 0, 0, 1, 0] for x, y, a, col, tone in self.loose]
                              or np.zeros((0, 16))))
        age = t - self.win_t
        if age >= 0:
            x, y = self._winner(age)[0][:2]
            parts.append(np.array([[x + math.cos(a) * v * (1 - math.exp(-1.6 * age)) / 1.1, y + math.sin(a) * v * (1 - math.exp(-1.6 * age)) / 1.1,
                                    max(0.05, 5 + up * age - 11 * age * age), a, 0.15, 0.09, 0.035, 0.02, *col, 0.5,
                                    *(np.array([p, q, 1]) / math.sqrt(p * p + q * q + 1)), w * age] for a, v, up, col, w, p, q in self.party]))
        return np.concatenate(parts).astype("f4")

    # -------------------------------------------------------------- the balls --

    def _winner(self, age):
        """(position, radius) of the winner on the card: it hops up to the camera."""
        x, y = self.m.frames[-1][2][self.m.winner]
        p0, p1 = np.array([(x - sim.CX) / 100, -(y - sim.CY) / 100, 0.5]), np.array([0, -0.1, 7.0])
        u = back_out(age / 0.45)
        return p0 + (p1 - p0) * u + [0, 0.16 * abs(math.sin(age * 9)) * min(1, age), 0], 0.5 + 1.0 * u

    def _faces(self, t, f):
        """Per ball: dict(at, r, pup, tilt, joy, mood, blink, squash)."""
        out, age = [], t - self.win_t
        score = [sum(1 for e in self.order if e.ball == i and e.t <= t) for i in (0, 1)]
        for i in (0, 1):
            x, y = self.m.frames[f][2][i]
            r = self.m.ball_r / 100
            b = dict(at=np.array([(x - sim.CX) / 100, -(y - sim.CY) / 100, r]), r=r, pup=tuple(self.eyes[i].pup[f]), tilt=float(self.eyes[i].tilt[f]))
            mine = [t - e.t for e in self.order if e.ball == i and e.t <= t]
            theirs = [t - e.t for e in self.order if e.ball != i and e.t <= t]
            joy = math.exp(-(mine[-1] / 0.7) ** 2) if mine else 0.0
            sad = math.exp(-(theirs[-1] / 0.8) ** 2) if theirs and not joy > 0.5 else 0.0
            grit = 0.8 if score[1 - i] == sim.WIN_AT - 1 else 0.0        # one ring from losing: narrowed eyes
            mood = max(0.9 * sad, 0) - grit * (1 - sad) * (1 - joy)
            u = (t + 1.3 * i + 0.4) % 2.9
            blink = max(0.0, 1 - abs(u - 0.07) / 0.07) if joy < 0.2 else 0.0
            squash = (0.0, 0.0, 0.0)
            hit = next((e for e in reversed(self.hits) if e.ball == i and 0 <= t - e.t < 0.16), None)
            if hit:
                n = np.array([(hit.x - x), -(hit.y - y)])
                n = n / (np.linalg.norm(n) + 1e-6)
                squash = (*n, 0.16 * min(1, hit.v / 900) * (1 - (t - hit.t) / 0.16))
            if age >= 0 and i == self.m.winner:
                b["at"], b["r"] = self._winner(age)
                joy, mood, blink, squash = 1.0, 0.0, 0.0, (0.0, 0.0, 0.0)
                b["tilt"] = 0.16 * math.sin(age * 9)
                b["pup"] = (0.55 * math.sin(age * 11), -0.2 + 0.45 * math.cos(age * 13))
            elif age >= 0:                                   # the loser slides aside and looks down
                u = ease(age / 0.5)
                side = -1 if x < sim.CX else 1
                b["at"] = b["at"] * (1 - u) + np.array([side * 3.9, 1.0, r]) * u
                joy, mood, blink, squash = 0.0, 1.0, 0.0, (0.0, 0.0, 0.0)
                b["pup"], b["tilt"] = (-0.3 * side * u, -0.85 * u), -0.2 * side * u
            out.append({**b, "joy": float(joy), "mood": float(mood), "blink": float(blink), "squash": tuple(float(v) for v in squash)})
        return out

    def frame(self, t):
        """BGRA picture (top row first) at time t; the winner's card starts at win_t."""
        c, (w, h) = self.ctx, self.size
        f = min(int(round(t * FPS)), len(self.m.frames) - 1)
        inst, faces = self._blocks(t, self.m.frames[f][0]), self._faces(t, f)
        self.inst.write(inst.tobytes())
        shake = sum(0.07 * math.exp(-(t - e.t) * 9) * math.sin((t - e.t) * 55) for e in self.order if 0 <= t - e.t < 0.5)
        eye = EYE + [shake, 0.6 * shake, 0]
        vp = G._persp(FOV, w / h, 2, 80) @ G._look(eye, FOCUS + [shake, 0.6 * shake, 0])

        c.enable(moderngl.DEPTH_TEST)
        self.f_shadow.use()
        self.f_shadow.clear(depth=1.0)
        self._set(self.s_box, vp=self.svp.T)
        self.v_sbox.render(instances=len(inst))
        for b in faces:
            if b["r"] > 0.8:
                continue                                     # the winner is up at the camera: its shadow would be a blot behind the words
            self._set(self.s_ball, vp=self.svp.T, at=b["at"], r=b["r"], squash=b["squash"])
            self.v_sball.render()
        self.f_ms.use()
        self.f_ms.clear(0, 0, 0, 1, depth=1.0)
        self.shadow.use(0)
        self.wood.use(1)
        light = dict(vp=vp.T, eye=eye, sun=SUN, svp=self.svp.T, shadow=0)
        self._set(self.p_box, **light)
        self.v_box.render(instances=len(inst))
        self._set(self.p_ball, flag=2, **light)
        for b, tex in zip(faces, self.flags):
            tex.use(2)
            self._set(self.p_ball, **b)
            self.v_ball.render()
        self._set(self.p_table, wood=1, **light)             # last: most of it is already covered
        self.v_table.render(moderngl.TRIANGLE_STRIP)
        c.copy_framebuffer(self.f_hdr, self.f_ms)
        c.disable(moderngl.DEPTH_TEST)
        self.f_out.use()
        self.t_hdr.use(0)
        self._set(self.p_post, src=0)
        self.v_post.render(moderngl.TRIANGLE_STRIP)
        return np.frombuffer(self.f_out.read(components=4), np.uint8).reshape(h, w, 4)[::-1]

    def close(self):
        self.ctx.release()


# ---------------------------------------------------------------- the words --

class Words:
    """Chunky rounded lettering with a thick brown edge, like a painted toy sign."""

    def __init__(self):
        self._c, self._f = {}, {}

    def font(self, size):
        if size not in self._f:
            self._f[size] = ImageFont.truetype(FONT, size)
        return self._f[size]

    def sprite(self, s, size, fill, max_w=None, edge=BROWN):
        key = (s, size, fill, max_w, edge)
        if key not in self._c:
            while max_w and self.font(size).getlength(s) > max_w and size > 14:
                size -= 2
            font, sw = self.font(size), max(2, round(size * 0.11)) if edge else 0
            le, to, ri, bo = font.getbbox(s, stroke_width=sw)
            drop, pad = round(size * 0.07) if edge else 0, 4
            im = Image.new("RGBA", (int(ri - le) + 2 * pad, int(bo - to) + 2 * pad + drop), (0, 0, 0, 0))
            d, at = ImageDraw.Draw(im), (pad - le, pad - to)
            if edge:
                d.text((at[0], at[1] + drop), s, font=font, fill=edge, stroke_width=sw, stroke_fill=edge)
            d.text(at, s, font=font, fill=fill, stroke_width=sw, stroke_fill=edge)
            asc = font.getbbox("H", stroke_width=0)          # centre on the capitals, so lines don't jump with their letters
            self._c[key] = (render._pil_to_surface(im), im.width, pad - to + (asc[1] + asc[3]) / 2, sw)
        return self._c[key]

    def draw(self, cr, s, x, y, size, fill=CREAM, max_w=None, align="center", scale=1.0, alpha=1.0, edge=BROWN):
        if alpha <= 0:
            return
        surf, w, mid, sw = self.sprite(s, size, fill, max_w, edge)
        cr.save()
        cr.translate(x, y)
        cr.scale(scale, scale)
        cr.set_source_surface(surf, {"center": -w / 2, "left": -4 - sw, "right": 4 + sw - w}[align], -mid)
        cr.paint_with_alpha(min(1.0, alpha))
        cr.restore()


def pop(age, amount=0.35, fall=9):
    return 1 + amount * math.exp(-fall * age) if age >= 0 else 1.0


def status(t, scene, callouts):
    """(text, size, colour, scale, alpha) of the line under the arena, or None."""
    times = {i: [e.t for e in scene.order if e.ball == i] for i in (0, 1)}
    need = sim.WIN_AT - 1
    point = [times[i][need - 1] for i in (0, 1) if len(times[i]) >= need and times[i][need - 1] <= t]
    live = [c for c in callouts if 0 <= t - c[0] < render.CALLOUT_S]
    if len(point) == 2:
        return "Next ring wins!", 62, SUN_YELLOW, pop(t - max(point)) + 0.03 * math.sin(t * 9), 1.0
    if live and (not point or live[-1][0] > min(point)):
        age = t - live[-1][0]
        return live[-1][1], 58, CREAM, pop(age), min(1.0, (render.CALLOUT_S - age) / 0.2)
    if point:
        i = 0 if len(times[0]) >= need and times[0][need - 1] <= t else 1
        return f"{teams.name(scene.codes[i])}: one more ring!", 54, SUN_YELLOW, pop(t - point[0]) + 0.02 * math.sin(t * 8), 1.0
    if t < 3.2:
        return f"First to {sim.WIN_AT} rings wins", 50, CREAM, 1.0, min(1.0, (3.2 - t) / 0.3)
    return "Who are you backing?", 50, CREAM, 1.0, min(1.0, (t - 3.2) / 0.3)


def hud(cr, words, flags, t, scene, info, callouts):
    lines = info["title"].split("\n")
    size, gap = (92, 0) if len(lines) == 1 else (74, 82)
    for i, s in enumerate(lines):
        words.draw(cr, s, W / 2, 226 - gap / 2 + i * gap - (6 if gap else 0), size, max_w=960)
    score = [0, 0]
    for side, code in enumerate(scene.codes):
        got = [e.t for e in scene.order if e.ball == side and e.t <= t]
        score[side] = (len(got), pop(t - got[-1]) if got else 1.0)
        x = 78 if side == 0 else W - 78
        flags.rect(cr, code, x, 330, 60, 40, radius=9, border=4)
        words.draw(cr, teams.name(code), x + (44 if side == 0 else -44), 331, 40, max_w=290, align="left" if side == 0 else "right")
        words.draw(cr, str(score[side][0]), W / 2 + (-52 if side == 0 else 52), 392, 88, SUN_YELLOW if score[side][0] == sim.WIN_AT else CREAM, scale=score[side][1])
    words.draw(cr, "-", W / 2, 392, 60)

    ct = t - scene.win_t
    if ct < 0:
        s = status(t, scene, callouts)
        if s:
            words.draw(cr, s[0], W / 2, STATUS_Y, s[1], s[2], max_w=900, scale=s[3], alpha=s[4])
        if info.get("standing"):
            words.draw(cr, info["standing"], W / 2, STANDING_Y, 36, max_w=900)
        return
    k = min(1.0, ct / 0.22)
    name = teams.name(scene.codes[scene.m.winner])
    words.draw(cr, f"{name} {info.get('verb', 'win')}!", W / 2, 1030, 128, SUN_YELLOW, max_w=980, scale=0.6 + 0.4 * back_out(ct / 0.3), alpha=k)
    line = info["result_line"]
    words.draw(cr, line[0].upper() + line[1:], W / 2, 1136, 46, max_w=940, alpha=k)
    if info.get("road"):
        words.draw(cr, info["road"], W / 2, 1192, 38, max_w=940, alpha=k)
    u = back_out((ct - 0.35) / 0.35)
    if ct > 0.35:                                            # a paper sign with the next match
        cr.save()
        cr.translate(W / 2, 1345)
        cr.scale(0.7 + 0.3 * u, 0.7 + 0.3 * u)
        for off, col in ((9, BROWN), (0, CREAM)):
            render._rounded(cr, -420, -100 + off, 840, 200, 34)
            cr.set_source_rgb(*render.rgb(col))
            cr.fill()
        words.draw(cr, info["next_label"], 0, -62, 32, "#B4552D", edge=None, max_w=760)
        words.draw(cr, info["next_line"], 0, -6, 58, BROWN, edge=None, max_w=770)
        words.draw(cr, info["cta"], 0, 58, 38, "#B4552D", edge=None, max_w=770)
        cr.restore()


# ----------------------------------------------------------------- the video --

def picture(scene, words, flags, info, callouts, t):
    a = np.ascontiguousarray(scene.frame(t))
    surf = cairo.ImageSurface.create_for_data(a, cairo.FORMAT_RGB24, *scene.size)
    cr = cairo.Context(surf)
    cr.scale(scene.size[0] / W, scene.size[1] / H)
    hud(cr, words, flags, t, scene, info, callouts)
    surf.flush()
    surf.finish()
    return a


def stills(match, info, times, size=(W, H)):
    scene = Scene(match, [info["a"], info["b"]], info.get("theme"), size)
    calls = render.score_callouts(match.events, [teams.name(info[k]) for k in ("a", "b")])
    out = [Image.fromarray(picture(scene, Words(), render.Flags(), info, calls, t)[..., 2::-1].copy()) for t in times]
    scene.close()
    return out


def soundtrack(match, total, win_t, out_path, workdir, loop):
    """The finished wav: wooden toy sounds over the bot's own music. A TikTok sound may replace that music, so the toys are also
    kept on their own beside the video."""
    wav = os.path.join(workdir, "audio.wav")
    bed = music.bed(match.seed, total, render.ffmpeg_bin())
    audio.write_wav(audio.build(match, total, win_t, match.seed, music=bed, toy=True), wav)
    if zernio.on() and not loop:
        try:
            tiktok_sounds.write_marbles(out_path, lambda p: audio.write_wav(audio.build(match, total, win_t, match.seed, toy=True), p),
                                        match, total, win_t, render.normalize_audio)
        except Exception as e:  # noqa: BLE001 - the video itself is fine without it
            print(f"[sound] no toys-only soundtrack ({type(e).__name__}: {e})")
    return render.normalize_audio(wav)


def render_match(match, info, out_path, workdir, log=print):
    """info: a, b (codes), title, result_line, next_label, next_line, cta, theme, standing, road, verb,
    loop (end on a dissolve into the first frame, so TikTok's replay is seamless)."""
    n_sim = len(match.frames)
    total = n_sim + int(CARD_SECONDS * FPS)
    loop = bool(info.get("loop"))
    wav = soundtrack(match, total / FPS, n_sim / FPS, out_path, workdir, loop)
    cmd = [render.ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav, "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-g", "60", "-c:a", "aac", "-b:a", "192k",
           "-shortest", "-movflags", "+faststart", out_path]
    if loop:                                                 # a loop mustn't sound like an ending
        cmd[-1:-1] = ["-af", f"afade=t=out:st={total / FPS - 0.3:.3f}:d=0.3"]
    n_loop, first = int(render.LOOP_D * FPS) if loop else 0, None
    scene, words, flags = Scene(match, [info["a"], info["b"]], info.get("theme")), Words(), render.Flags()
    calls = render.score_callouts(match.events, [teams.name(info[k]) for k in ("a", "b")])
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t0 = time.monotonic()
    for f in range(total):
        a = picture(scene, words, flags, info, calls, f / FPS)
        if loop and f == 0:
            first = a.astype(np.float32)
        if f >= total - n_loop:
            k = (f - (total - n_loop) + 1) / n_loop          # the last frame IS frame 0
            a = (a * (1 - k) + first * k).astype(np.uint8)
        proc.stdin.write(a.tobytes())
        if f and f % 300 == 0:
            log(f"[toybox] frame {f}/{total}, {f / (time.monotonic() - t0):.1f} a second")
    scene.close()
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return out_path
