"""
Render one Escape Cup match to a 1080x1920 60fps MP4.

Drawing is pycairo (pixman, SIMD-blended, anti-aliased). skia-python was tried
first and blended translucent pixels ~250x slower, which made a 30s video take
5 minutes. Text is rasterised once per unique string by Pillow (so we can use
Montserrat from a file, with a soft shadow baked in) and cached as sprites.

Cairo's ARGB32 is BGRA in memory on little-endian machines, so frames go to
FFmpeg as bgra.

Layout respects TikTok's overlays: nothing important above y~170 (tabs) or
below y~1480 (caption, username, sound), and the arena stays clear of the
right-hand button column.
"""
import math
import os
import random
import shutil
import subprocess

import cairo
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import audio
import music
import sim
import teams
import tiktok_sounds
import zernio

W, H = 1080, 1920
FPS = sim.FPS
# 2.8 -> 1.5 on 2026-10-23 (growth-lab audit 2026-10-21, MASTER_PLAN #11): viewers
# leave at ~7 s whatever the length and the shortest post did best. Both A1 arms
# changed the same day (EXPERIMENTS.md amendment). The winner is fully on screen
# from 0.3 s into the card and the next-match line from 0.75 s.
CARD_SECONDS = 1.5
HOOK_SECONDS = 3.0
# Cup header: team names left/right of the live score. NAME_MAX_W was 300, which ran
# long names into the score digits ("SOUTH KOREA4", audit escape-15); 240 leaves
# >= 20 px to the widest score ("16" popping to 90 px). Names shrink to fit.
NAME_X = 140
NAME_MAX_W = 240
SCORE_DX = 70
ROOT = os.path.dirname(os.path.abspath(__file__))
FONT_BLACK = os.path.join(ROOT, "assets", "fonts", "Montserrat-900.ttf")
FONT_BOLD = os.path.join(ROOT, "assets", "fonts", "Montserrat-800.ttf")

FINAL_RED = "#FF3355"
TB_GOLD = "#FFD84D"         # the 6-6 sudden-death ring and its banner (sim.TIE_PAUSE)

# Visual themes, rotated per video. TikTok treats automation that "sends
# repetitive content" as spam, so consecutive videos must not look identical:
# each theme changes the ring palette and the background tint.
# (bg_dark, bg_mid, glow, ring colours inner->outer)
THEMES = {
    "neon":   ("#0A0F24", "#161B3D", "#2A3570", ["#FF4D6D", "#FF9F1C", "#FFE14D", "#3DDC97", "#4CC9F0", "#B388FF"]),
    "ocean":  ("#051A24", "#0B2E3D", "#11546B", ["#7FFFD4", "#4DD8E6", "#38B6FF", "#5B8CFF", "#8A7CFF", "#C38BFF"]),
    "sunset": ("#1F0A16", "#361127", "#6B2045", ["#FFD166", "#FFB347", "#FF8C61", "#FF6B8B", "#E86AF0", "#A77BFF"]),
    "forest": ("#07160F", "#10281C", "#1F5A3A", ["#E9F59A", "#B8F28B", "#7BE495", "#4FD1A5", "#3CB4C8", "#5B8DEF"]),
    "candy":  ("#160B24", "#26143D", "#4B2A7A", ["#FF9AD5", "#FFB86B", "#FFF07A", "#8BF0C8", "#8FD3FF", "#C9A2FF"]),
    "ember":  ("#1A0C06", "#2E160B", "#6B3312", ["#FFF3B0", "#FFD166", "#FFA94D", "#FF7A45", "#FF5470", "#D65DB1"]),
}
FINAL_THEME = "gold"
THEMES[FINAL_THEME] = ("#140F02", "#2A2006", "#6B5410", ["#FFF6CC", "#FFE9A0", "#FFD966", "#FFC933", "#FFB300", "#FF9900"])
HOOK_TEXT = "Which country breaks more rings?"  # on-screen text is indexed by TikTok search.
# 2026-11-26 (autopilot): was "Which country escapes first?", wrong since most rings wins (22 Nov).


def ffmpeg_bin():
    return (os.environ.get("FFMPEG") or shutil.which("ffmpeg")
            or r"C:\ffmpeg\ffmpeg-8.1.1-essentials_build\bin\ffmpeg.exe")


# Two-pass linear loudnorm before muxing (growth-lab audit 2026-10-21, MASTER_PLAN #13,
# plan-escape #8): royales came out at -13.5 LUFS and cups at -17, so renders were thrown
# away by the loudness check. -16 sits in the middle of the gate's escape window (-17..-15).
# A constant gain leaves quality.py's band-energy percentages (the sharp-sound rule) unchanged.
LOUDNESS_TARGET = -16.0


def normalize_audio(wav):
    """Return a copy of `wav` normalised to LOUDNESS_TARGET, or `wav` itself if that fails
    (quality.LUFS_RANGE and the upload gate still judge the raw mix)."""
    import audio_norm
    out = os.path.splitext(wav)[0] + "_norm.wav"
    try:
        res = audio_norm.normalize(wav, out, target=LOUDNESS_TARGET, ffmpeg=ffmpeg_bin())
    except Exception as e:  # noqa: BLE001 - a raw mix is still checked downstream
        print(f"[render] loudnorm failed ({type(e).__name__}: {e}); using the raw mix")
        return wav
    print(f"[render] loudnorm {res.get('input_i')} -> {res.get('output_i')} LUFS "
          f"({res.get('normalization_type')}{', limited' if res.get('limited') else ''})")
    return out


def rgb(hexstr):
    h = hexstr.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _pil_to_surface(img):
    """RGBA Pillow image -> premultiplied cairo ARGB32 surface."""
    arr = np.asarray(img.convert("RGBA"), dtype=np.float32)
    a = arr[..., 3:4] / 255.0
    bgra = np.empty(arr.shape, dtype=np.uint8)
    bgra[..., 0] = (arr[..., 2] * a[..., 0]).astype(np.uint8)
    bgra[..., 1] = (arr[..., 1] * a[..., 0]).astype(np.uint8)
    bgra[..., 2] = (arr[..., 0] * a[..., 0]).astype(np.uint8)
    bgra[..., 3] = arr[..., 3].astype(np.uint8)
    h, w = bgra.shape[:2]
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, w)
    data = bytearray(stride * h)
    view = np.frombuffer(data, dtype=np.uint8).reshape(h, stride)
    view[:, : w * 4] = bgra.reshape(h, w * 4)
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, w, h, stride)


class TextCache:
    def __init__(self):
        self._c = {}
        self._fonts = {}

    def _font(self, path, size):
        key = (path, size)
        if key not in self._fonts:
            self._fonts[key] = ImageFont.truetype(path, size)
        return self._fonts[key]

    def sprite(self, s, size, color, bold=False, max_w=None, shadow=True):
        key = (s, size, color, bold, max_w, shadow)
        if key in self._c:
            return self._c[key]
        path = FONT_BOLD if bold else FONT_BLACK
        font = self._font(path, size)
        while max_w and font.getlength(s) > max_w and size > 12:
            size -= 2
            font = self._font(path, size)
        l, t, r, b = font.getbbox(s)
        pad = 14
        w, h = int(r - l) + pad * 2, int(b - t) + pad * 2 + 6
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        if shadow:
            sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(sh).text((pad - l, pad - t + 4), s, font=font, fill=(0, 0, 0, 130))
            img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(4)))
        ImageDraw.Draw(img).text((pad - l, pad - t), s, font=font,
                                 fill=tuple(int(c * 255) for c in rgb(color)) + (255,))
        # anchor: x centre, y = cap baseline (bottom of glyph box)
        entry = (_pil_to_surface(img), w, h, pad, int(b - t))
        self._c[key] = entry
        return entry

    def draw(self, cr, s, x, y, size, color, bold=False, alpha=1.0, max_w=None, align="center",
             shadow=True):
        surf, w, h, pad, gh = self.sprite(s, size, color, bold, max_w, shadow)
        if align == "center":
            left = x - w / 2
        elif align == "left":
            left = x - pad
        else:
            left = x - w + pad
        top = y - gh - pad
        cr.set_source_surface(surf, left, top)
        if alpha >= 0.999:
            cr.paint()
        elif alpha > 0:
            cr.paint_with_alpha(alpha)


class Flags:
    def __init__(self):
        self._s = {}

    def surface(self, code):
        if code not in self._s:
            self._s[code] = cairo.ImageSurface.create_from_png(
                os.path.join(ROOT, "assets", "flags", f"{code}.png"))
        return self._s[code]

    def rect(self, cr, code, cx, cy, w, h, radius=12, border=4, alpha=1.0):
        s = self.surface(code)
        x, y = cx - w / 2, cy - h / 2
        _rounded(cr, x + 3, y + 7, w, h, radius)
        cr.set_source_rgba(0, 0, 0, 0.35 * alpha)
        cr.fill()
        cr.save()
        _rounded(cr, x, y, w, h, radius)
        cr.clip()
        cr.translate(x, y)
        cr.scale(w / s.get_width(), h / s.get_height())
        cr.set_source_surface(s, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint_with_alpha(alpha)
        cr.restore()
        if border:
            _rounded(cr, x, y, w, h, radius)
            cr.set_source_rgba(1, 1, 1, 0.92 * alpha)
            cr.set_line_width(border)
            cr.stroke()

    def ball(self, cr, code, x, y, r, border=4.5):
        s = self.surface(code)
        side = min(s.get_width(), s.get_height())
        cr.save()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.clip()
        k = 2 * r / side
        cr.translate(x - r - (s.get_width() - side) / 2 * k, y - r - (s.get_height() - side) / 2 * k)
        cr.scale(k, k)
        cr.set_source_surface(s, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()
        cr.restore()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(border)
        cr.stroke()


def _rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class Particles:
    """Deterministic particle bursts (ring shatters, confetti)."""

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.items = []   # [t0, x, y, vx, vy, life, rgb, size, kind, spin]

    def ring_burst(self, t, ring, color):
        n = 40
        for k in range(n):
            a = 2 * math.pi * k / n + self.rng.uniform(-0.03, 0.03)
            spd = self.rng.uniform(80, 380)
            self.items.append([t, sim.CX + math.cos(a) * ring.radius, sim.CY + math.sin(a) * ring.radius,
                               math.cos(a) * spd, math.sin(a) * spd, self.rng.uniform(0.5, 1.0),
                               rgb(color), self.rng.uniform(3, 6), "shard", 0])

    def confetti(self, t, color):
        for _ in range(170):
            self.items.append([t + self.rng.uniform(0, 0.6), self.rng.uniform(80, W - 80),
                               self.rng.uniform(260, 520), self.rng.uniform(-90, 90),
                               self.rng.uniform(80, 360), self.rng.uniform(1.8, 3.4),
                               rgb(color) if self.rng.random() < 0.6 else (1, 1, 1),
                               self.rng.uniform(8, 14), "confetti", self.rng.uniform(0, 6.28)])

    def draw(self, cr, t):
        for t0, x, y, vx, vy, life, col, size, kind, spin in self.items:
            age = t - t0
            if age < 0 or age > life:
                continue
            fade = 1 - age / life
            g = 520 if kind == "shard" else 240
            px, py = x + vx * age, y + vy * age + 0.5 * g * age * age
            if kind == "shard":
                cr.arc(px, py, size * (0.4 + 0.6 * fade), 0, 2 * math.pi)
                cr.set_source_rgba(*col, fade)
                cr.fill()
            else:
                cr.save()
                cr.translate(px, py)
                cr.rotate(spin + age * 5)
                cr.rectangle(-size / 2, -size / 4, size, size / 2)
                cr.set_source_rgba(*col, min(1, fade * 1.5))
                cr.fill()
                cr.restore()


def _background(theme):
    dark, mid, glow, _ = THEMES[theme]
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(s)
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgb(0, *rgb(dark))
    g.add_color_stop_rgb(0.5, *rgb(mid))
    g.add_color_stop_rgb(1, *rgb(dark))
    cr.set_source(g)
    cr.paint()
    rg = cairo.RadialGradient(sim.CX, sim.CY, 0, sim.CX, sim.CY, 640)
    rg.add_color_stop_rgba(0, *rgb(glow), 0.55)
    rg.add_color_stop_rgba(1, *rgb(glow), 0.0)
    cr.set_source(rg)
    cr.paint()
    return s


HOOK2_SIZE, HOOK2_GAP = 56, 66     # two-line hook: bigger words, line pitch (fits above the names at y~330)


def _hook_box(cr, text, s, cy):
    """TikTok-native caption style: black text on a white rounded box. This is the
    exact look of the top ball-escape videos ("Will the ball escape?").
    A "\\n" in s makes a two-line box (home nation run title, 2026-12-13); one line is unchanged."""
    if "\n" in s:
        lines = s.split("\n")
        sprites = [text.sprite(ln, HOOK2_SIZE, "#0B0B0F", max_w=880, shadow=False) for ln in lines]
        gh = max(sp[4] for sp in sprites)
        span = gh + HOOK2_GAP * (len(lines) - 1)
        bw, bh = max(sp[1] for sp in sprites) + 24, span + 46
        _rounded(cr, W / 2 - bw / 2, cy - bh / 2, bw, bh, 18)
        cr.set_source_rgb(1, 1, 1)
        cr.fill()
        for i, ln in enumerate(lines):
            text.draw(cr, ln, W / 2, cy - span / 2 + gh + i * HOOK2_GAP - 2, HOOK2_SIZE, "#0B0B0F",
                      max_w=880, shadow=False)
        return
    surf, w, h, pad, gh = text.sprite(s, 54, "#0B0B0F", max_w=880, shadow=False)
    bw, bh = w + 24, gh + 46
    _rounded(cr, W / 2 - bw / 2, cy - bh / 2, bw, bh, 18)
    cr.set_source_rgb(1, 1, 1)
    cr.fill()
    text.draw(cr, s, W / 2, cy + gh / 2 - 2, 54, "#0B0B0F", max_w=880, shadow=False)


def _ring_colors(theme, n=None):
    """n colours interpolated across the theme's palette, inner -> outer."""
    n = n or sim.N_RINGS
    pal = [rgb(c) for c in THEMES[theme][3]]
    out = []
    for i in range(n):
        x = i / (n - 1) * (len(pal) - 1)
        j = min(int(x), len(pal) - 2)
        f = x - j
        out.append(tuple(pal[j][c] * (1 - f) + pal[j + 1][c] * f for c in range(3)))
    return out


def _static_layer(theme, codes, text, flags, small_line, hook=None):
    """Background + hook box + team names, baked once (the score is drawn live)."""
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(s)
    dark = THEMES[theme][0]
    cr.set_source_rgb(*[c * 0.55 for c in rgb(dark)])          # near-black: rings pop
    cr.paint()
    rg = cairo.RadialGradient(sim.CX, sim.CY, 0, sim.CX, sim.CY, 560)
    rg.add_color_stop_rgba(0, *rgb(THEMES[theme][2]), 0.35)
    rg.add_color_stop_rgba(1, *rgb(THEMES[theme][2]), 0.0)
    cr.set_source(rg)
    cr.paint()
    _hook_box(cr, text, hook or HOOK_TEXT, 232)
    for side, code in enumerate(codes):
        name = teams.name(code).upper()
        if side == 0:
            flags.rect(cr, code, 92, 352, 66, 44, radius=8, border=3)
            text.draw(cr, name, NAME_X, 368, 40, "#FFFFFF", align="left", max_w=NAME_MAX_W)
        else:
            flags.rect(cr, code, W - 92, 352, 66, 44, radius=8, border=3)
            text.draw(cr, name, W - NAME_X, 368, 40, "#FFFFFF", align="right", max_w=NAME_MAX_W)
    text.draw(cr, small_line, W / 2, 428, 24, "#9AA3BF", bold=True, max_w=900, shadow=False)
    return s


CONTRAST = ["#FFFFFF", "#4CC9F0", "#FF4D6D", "#3DDC97", "#B388FF"]
STANDING_Y = sim.CY + sim.OUTER_R + 118     # below "LAST RING", above TikTok's bottom buttons and caption


def team_colors(a, b):
    """Score/trail colours that can't be confused: if both flags give similar
    colours (Australia/Vietnam are both yellow), team B takes the most
    contrasting fallback."""
    ca, cb = teams.color(a), teams.color(b)
    dist = lambda x, y: sum((p - q) ** 2 for p, q in zip(rgb(x), rgb(y))) ** 0.5
    if dist(ca, cb) < 0.45:
        cb = max(CONTRAST, key=lambda c: dist(c, ca))
    return ca, cb


LOOP_D = 0.5     # a looping video dissolves its last LOOP_D s into its own first frame

# Engagement, 2026-11-18 (Max: views good, likes low). Since 3 Nov: 6.8 likes and 0.7 comments
# per 1,000 views, and viewers stay ~8 s of ~20 s, so most never reach the end card's
# "Comment your pick". So the ask moves into the match, on the empty line under the arena
# (where "LAST RING" appears later), and the score swings get a callout: the moments people
# react to. Neither is shown in the last-ring phase or on the card.
STATUS_Y = sim.CY + sim.OUTER_R + 62
PICK_PROMPT = "COMMENT YOUR PICK BEFORE IT ENDS"
PICK_FROM = 1.0          # s; the first second belongs to the hook
CALLOUT_S = 1.1          # how long a callout stays up
CALLOUT_GAP = 1.2        # min s between callouts, so it never flickers


def score_callouts(events, names):
    """[(t, text, side)] for the score swings: level scores and a lead taken back.
    side = the ball that just scored (its colour), names = the two display names."""
    score, leader, out, last = [0, 0], None, [], -9.0
    breaks = sorted((e for e in events if e.kind == "break"), key=lambda e: e.t)
    # the last main ring ends the callouts: the card (or the 6-6 tie-break banner) takes over
    ends = [e.t for e in breaks if e.ring >= sim.N_RINGS - 1]
    final_t = ends[0] if ends else (breaks[-1].t if breaks else None)
    for e in breaks:
        score[e.ball] += 1
        if e.t >= final_t:
            break
        text = None
        if score[0] == score[1]:
            text = "ALL SQUARE!"
        elif score[e.ball] > score[1 - e.ball]:
            if leader is not None and leader != e.ball:
                text = f"{names[e.ball]} TAKE THE LEAD!"
            leader = e.ball
        if text and e.t - last >= CALLOUT_GAP:
            out.append((e.t, text, e.ball))
            last = e.t
    return out


def render_match(match, info, out_path, workdir):
    """info: a, b (team codes), header, result_line, next_label, next_line, cta,
    final (bool), theme, loop (bool: end on a dissolve into frame 0 so TikTok's replay is seamless)."""
    a, b = info["a"], info["b"]
    codes = [a, b]
    flags = Flags()
    text = TextCache()
    parts = Particles(match.seed)
    frames = match.frames
    n_sim = len(frames)
    n_card = int(CARD_SECONDS * FPS)
    total = n_sim + n_card
    win_t = n_sim / FPS

    theme = info.get("theme", "neon")
    ring_cols = _ring_colors(theme)
    layer = _static_layer(theme, codes, text, flags, info["header"], info.get("hook"))

    breaks_by_frame = {}
    for e in match.events:
        if e.kind == "break":
            breaks_by_frame.setdefault(int(e.t * FPS), []).append(e)
    tie_t = sim.tie_time(match)
    tie_f = int(tie_t * FPS) if tie_t is not None else -1
    score = [0, 0]
    bump = [-9.0, -9.0]          # time each side last scored (score pops)
    flash = {}

    wav = os.path.join(workdir, "audio.wav")
    audio.write_wav(audio.build(match, total / FPS, win_t, match.seed,
                                music=music.bed(match.seed, total / FPS, ffmpeg_bin())), wav)
    wav = normalize_audio(wav)
    if zernio.on() and not info.get("loop"):       # a TikTok sound may replace the music: keep the marbles on their own
        try:
            tiktok_sounds.write_marbles(
                out_path, lambda p: audio.write_wav(audio.build(match, total / FPS, win_t, match.seed), p),
                match, total / FPS, win_t, normalize_audio)
        except Exception as e:  # noqa: BLE001 - the video itself is fine without it
            print(f"[sound] no marbles-only soundtrack ({type(e).__name__}: {e})")

    cmd = [ffmpeg_bin(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav,
           "-c:v", "libx264", "-preset", "slow", "-tune", "animation", "-crf", "14",
           "-pix_fmt", "yuv420p", "-g", "60",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out_path]
    loop = bool(info.get("loop"))
    if loop:                                     # a loop mustn't sound like an ending
        cmd[-1:-1] = ["-af", f"afade=t=out:st={total / FPS - 0.3:.3f}:d=0.3"]
    n_loop = int(LOOP_D * FPS) if loop else 0
    first = None
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(surf)
    trails = [[], []]
    tcol = team_colors(a, b)
    rcol = [rgb(c) for c in tcol]
    callouts = score_callouts(match.events, [teams.name(c).upper() for c in codes])

    for f in range(total):
        t = f / FPS
        angles, alive, balls = frames[min(f, n_sim - 1)]
        in_card = f >= n_sim

        for e in breaks_by_frame.get(f, []):
            col = ring_cols[e.ring] if e.ring < len(ring_cols) else rgb(TB_GOLD)
            parts.ring_burst(t, match.rings[e.ring], "#%02x%02x%02x" % tuple(int(c * 255) for c in col))
            score[e.ball] += 1
            bump[e.ball] = t
            flash[e.ring] = t
        if f == tie_f:
            trails = [[], []]                   # the balls jump back to the centre
        if f == n_sim:
            parts.confetti(t, tcol[match.winner])

        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_surface(layer, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        # --- live score between the team names -------------------------------
        for side in (0, 1):
            pop = max(0.0, 1 - (t - bump[side]) / 0.25)
            size = int(64 + 26 * pop)
            x = W / 2 - SCORE_DX if side == 0 else W / 2 + SCORE_DX
            text.draw(cr, str(score[side]), x, 378, size, tcol[side])
        text.draw(cr, "-", W / 2, 372, 48, "#FFFFFF")

        # --- rings: glow + core; the last ring turns red, the tie-break ring is gold
        tb_phase = len(alive) > sim.N_RINGS and alive[sim.N_RINGS]
        final_phase = sum(alive[:sim.N_RINGS]) == 1
        for k, ring in enumerate(match.rings):
            if not alive[k]:
                continue
            start = angles[k] + ring.gap_half
            end = angles[k] + 2 * math.pi - ring.gap_half
            col = rgb(TB_GOLD) if k >= sim.N_RINGS else rgb(FINAL_RED) if final_phase else ring_cols[k]
            for width, alpha in ((sim.RING_THICK + 12, 0.16), (sim.RING_THICK, 1.0)):
                cr.new_sub_path()
                cr.arc(sim.CX, sim.CY, ring.radius, start, end)
                cr.set_source_rgba(*col, alpha)
                cr.set_line_width(width)
                cr.stroke()

        for k, t0 in flash.items():
            age = t - t0
            if 0 <= age < 0.22:
                cr.arc(sim.CX, sim.CY, match.rings[k].radius + age * 140, 0, 2 * math.pi)
                cr.set_source_rgba(1, 1, 1, 0.7 * (1 - age / 0.22))
                cr.set_line_width(4)
                cr.stroke()

        parts.draw(cr, t)

        # --- balls + trails ------------------------------------------------------
        for i, (x, y) in enumerate(balls):
            if not in_card:
                trails[i].append((x, y))
                del trails[i][:-14]
            n = len(trails[i])
            for j, (tx, ty) in enumerate(trails[i][:-1]):
                fade = (j + 1) / n
                cr.arc(tx, ty, sim.BALL_R * (0.35 + 0.55 * fade), 0, 2 * math.pi)
                cr.set_source_rgba(*rcol[i], 0.30 * fade)
                cr.fill()
        for i, (x, y) in enumerate(balls):
            flags.ball(cr, codes[i], x, y, sim.BALL_R, border=3.5)

        if tie_t is not None and 0 <= t - tie_t < 0.25:      # soft flash as the balls reset
            cr.rectangle(0, 0, W, H)
            cr.set_source_rgba(1, 1, 1, 0.28 * (1 - (t - tie_t) / 0.25))
            cr.fill()
        if not in_card and tb_phase:
            age = t - tie_t
            if age < sim.TIE_PAUSE + 0.4:                    # banner over the empty arena
                pop = max(0.0, 1 - age / 0.2)
                k = min(1.0, (sim.TIE_PAUSE + 0.4 - age) / 0.3)
                text.draw(cr, f"{score[0]}-{score[1]}!", W / 2, sim.CY - sim.TB_RADIUS - 150,
                          96 + 2 * round(8 * pop), "#FFFFFF", alpha=k)
                text.draw(cr, "TIE-BREAK", W / 2, sim.CY - sim.TB_RADIUS - 60, 72, TB_GOLD, alpha=k)
            pulse = 0.55 + 0.45 * abs(math.sin(t * 6))
            text.draw(cr, "SUDDEN DEATH · FIRST OUT WINS", W / 2, STATUS_Y, 40, TB_GOLD,
                      alpha=pulse, max_w=960)
        elif not in_card and final_phase:
            pulse = 0.55 + 0.45 * abs(math.sin(t * 6))
            text.draw(cr, "LAST RING", W / 2, STATUS_Y, 40, "#FF4D6D", alpha=pulse)
        elif not in_card:
            live = [c for c in callouts if 0 <= t - c[0] < CALLOUT_S]
            if live:
                ct0, msg, side = live[-1]
                age = t - ct0
                pop = max(0.0, 1 - age / 0.18)
                fade = min(1.0, (CALLOUT_S - age) / 0.2)
                text.draw(cr, msg, W / 2, STATUS_Y + 6, 52 + 2 * round(5 * pop), tcol[side],
                          alpha=fade, max_w=960)
            elif t >= PICK_FROM:
                k = min(1.0, (t - PICK_FROM) / 0.4)
                text.draw(cr, PICK_PROMPT, W / 2, STATUS_Y, 34, "#FFD84D", bold=True,
                          alpha=0.9 * k, max_w=960)
        if not in_card and info.get("standing"):
            text.draw(cr, info["standing"], W / 2, STANDING_Y, 34, "#FFD84D", bold=True, max_w=960)

        # --- winner card -----------------------------------------------------------
        if in_card:
            ct = t - win_t
            k = min(1.0, ct / 0.3)
            cr.rectangle(0, 0, W, H)
            cr.set_source_rgba(0.02, 0.02, 0.05, 0.8 * k)
            cr.fill()
            parts.draw(cr, t)
            wcode = codes[match.winner]
            slide = (1 - k) ** 3 * 120
            label = "CHAMPION" if info.get("final") else "WINS ON TIE-BREAK" if tie_t is not None else "WINNER"
            text.draw(cr, label, W / 2, 600 + slide, 44,
                      "#FFD84D", alpha=k)
            flags.rect(cr, wcode, W / 2, 740 + slide, 300, 200, radius=20, border=6, alpha=k)
            text.draw(cr, teams.name(wcode).upper(), W / 2, 945 + slide, 104, "#FFFFFF",
                      alpha=k, max_w=940)
            text.draw(cr, info["result_line"], W / 2, 1010 + slide, 38, "#C9D3F5", bold=True,
                      alpha=k, max_w=940)
            if info.get("road"):
                text.draw(cr, info["road"], W / 2, 1062 + slide, 38, "#FFD84D", bold=True, alpha=k, max_w=940)
            k2 = min(1.0, max(0.0, (ct - 0.4) / 0.35))
            if k2 > 0:
                text.draw(cr, info["next_label"], W / 2, 1130, 32, "#9FB0E6", bold=True, alpha=k2)
                text.draw(cr, info["next_line"], W / 2, 1205, 60, "#FFFFFF", alpha=k2, max_w=960)
                text.draw(cr, info["cta"], W / 2, 1282, 40, "#FFD84D", alpha=k2, max_w=940)

        if loop and f == 0:
            surf.flush()
            first = cairo.ImageSurface.create_for_data(bytearray(surf.get_data()), cairo.FORMAT_ARGB32, W, H)
        if first is not None and f >= total - n_loop:
            cr.set_source_surface(first, 0, 0)
            cr.paint_with_alpha((f - (total - n_loop) + 1) / n_loop)   # the last frame IS frame 0
        surf.flush()
        proc.stdin.write(surf.get_data())

    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return out_path


# ----------------------------------------------------------------------------
# Escape Royale (variant B, 2026-10-08): 16 countries in one arena.
#
# Why: 1v1 Escape Cup videos held viewers ~5.7s (25%) with 0 comments - two random
# countries give a 91%-UK audience no stake. Every successful country format puts
# many countries on screen at once (@ballbattleroyale: "WHO WILL WIN? / 8 LEFT /
# COMMENT YOUR COUNTRY", 31k-208k views at 464 followers). Same hook box as the 1v1
# so the A/B isolates the format, plus the stake lines from frame 0.
# ----------------------------------------------------------------------------
ROYALE_CARD_SECONDS = 2.0       # 3.4 -> 2.0 on 2026-10-23, with CARD_SECONDS (see there)


def _royale_layer(theme, n_countries, text, header, hook=None):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(s)
    cr.set_source_rgb(*[c * 0.55 for c in rgb(THEMES[theme][0])])
    cr.paint()
    rg = cairo.RadialGradient(sim.CX, sim.CY, 0, sim.CX, sim.CY, 560)
    rg.add_color_stop_rgba(0, *rgb(THEMES[theme][2]), 0.35)
    rg.add_color_stop_rgba(1, *rgb(THEMES[theme][2]), 0.0)
    cr.set_source(rg)
    cr.paint()
    _hook_box(cr, text, hook or HOOK_TEXT, 232)
    text.draw(cr, f"{n_countries} COUNTRIES  ·  1 WAY OUT", W / 2, 338, 44, "#FFFFFF", max_w=940)
    text.draw(cr, "COMMENT YOUR COUNTRY", W / 2, 390, 32, "#FFD84D", max_w=900)
    text.draw(cr, header, W / 2, 1512, 24, "#9AA3BF", bold=True, max_w=900, shadow=False)
    return s


def render_royale(match, info, out_path, workdir):
    """info: codes (list of team codes, ball order), header, theme, league_line,
    next_line, final (bool)."""
    codes = info["codes"]
    n = len(codes)
    flags = Flags()
    text = TextCache()
    parts = Particles(match.seed)
    frames = match.frames
    n_sim = len(frames)
    n_card = int(ROYALE_CARD_SECONDS * FPS)
    total = n_sim + n_card
    win_t = n_sim / FPS
    theme = info.get("theme", "neon")
    n_rings = len(match.rings)
    ring_cols = _ring_colors(theme, n_rings)
    layer = _royale_layer(theme, n, text, info["header"], info.get("hook"))
    r_ball = match.ball_r
    outer = match.rings[-1].radius
    podium = sim.standings(match)[:3]

    breaks_by_frame = {}
    for e in match.events:
        if e.kind == "break":
            breaks_by_frame.setdefault(int(e.t * FPS), []).append(e)
    score = [0] * n
    flash = {}
    leader = None

    wav = os.path.join(workdir, "audio.wav")
    audio.write_wav(audio.build(match, total / FPS, win_t, match.seed,
                                music=music.bed(match.seed, total / FPS, ffmpeg_bin())), wav)
    wav = normalize_audio(wav)
    cmd = [ffmpeg_bin(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav,
           "-c:v", "libx264", "-preset", "slow", "-tune", "animation", "-crf", "14",
           "-pix_fmt", "yuv420p", "-g", "60",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(surf)
    trails = [[] for _ in range(n)]
    tcol = [rgb(teams.color(c)) for c in codes]

    for f in range(total):
        t = f / FPS
        angles, alive, balls = frames[min(f, n_sim - 1)]
        in_card = f >= n_sim
        for e in breaks_by_frame.get(f, []):
            col = ring_cols[e.ring]
            parts.ring_burst(t, match.rings[e.ring], "#%02x%02x%02x" % tuple(int(c * 255) for c in col))
            score[e.ball] += 1
            flash[e.ring] = t
            top = max(range(n), key=lambda i: score[i])
            if score[top] > 0 and (leader is None or score[top] > score[leader]):
                leader = top
        if f == n_sim:
            parts.confetti(t, teams.color(codes[match.winner]))

        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_surface(layer, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        # live leader line under the stake lines
        if leader is not None and not in_card:
            name = teams.name(codes[leader]).upper()
            flags.rect(cr, codes[leader], W / 2 - 230, 440, 54, 36, radius=6, border=2)
            text.draw(cr, f"LEADING: {name}  {score[leader]}", W / 2 - 192, 456, 34, "#FFFFFF",
                      align="left", max_w=640)

        final_phase = sum(alive) == 1
        for k, ring in enumerate(match.rings):
            if not alive[k]:
                continue
            start = angles[k] + ring.gap_half
            end = angles[k] + 2 * math.pi - ring.gap_half
            col = rgb(FINAL_RED) if final_phase else ring_cols[k]
            for width, alpha in ((sim.RING_THICK + 8, 0.14), (sim.RING_THICK - 1, 1.0)):
                cr.new_sub_path()
                cr.arc(sim.CX, sim.CY, ring.radius, start, end)
                cr.set_source_rgba(*col, alpha)
                cr.set_line_width(width)
                cr.stroke()
        for k, t0 in flash.items():
            age = t - t0
            if 0 <= age < 0.2:
                cr.arc(sim.CX, sim.CY, match.rings[k].radius + age * 120, 0, 2 * math.pi)
                cr.set_source_rgba(1, 1, 1, 0.6 * (1 - age / 0.2))
                cr.set_line_width(3)
                cr.stroke()
        parts.draw(cr, t)

        for i, (x, y) in enumerate(balls):
            if not in_card:
                trails[i].append((x, y))
                del trails[i][:-9]
            m_ = len(trails[i])
            for j, (tx, ty) in enumerate(trails[i][:-1]):
                fade = (j + 1) / m_
                cr.arc(tx, ty, r_ball * (0.3 + 0.5 * fade), 0, 2 * math.pi)
                cr.set_source_rgba(*tcol[i], 0.26 * fade)
                cr.fill()
        for i, (x, y) in enumerate(balls):
            flags.ball(cr, codes[i], x, y, r_ball, border=3)

        if not in_card:
            left = sum(alive)
            label = "LAST RING" if final_phase else f"{left} RINGS LEFT"
            alpha = (0.55 + 0.45 * abs(math.sin(t * 6))) if final_phase else 0.9
            text.draw(cr, label, W / 2, sim.CY + outer + 62, 38,
                      "#FF4D6D" if final_phase else "#C9D3F5", alpha=alpha)

        if in_card:
            ct = t - win_t
            k = min(1.0, ct / 0.3)
            cr.rectangle(0, 0, W, H)
            cr.set_source_rgba(0.02, 0.02, 0.05, 0.82 * k)
            cr.fill()
            parts.draw(cr, t)
            wcode = codes[match.winner]
            slide = (1 - k) ** 3 * 120
            text.draw(cr, "ESCAPED FIRST", W / 2, 560 + slide, 44, "#FFD84D", alpha=k)
            flags.rect(cr, wcode, W / 2, 700 + slide, 300, 200, radius=20, border=6, alpha=k)
            text.draw(cr, teams.name(wcode).upper(), W / 2, 905 + slide, 104, "#FFFFFF", alpha=k, max_w=940)
            k2 = min(1.0, max(0.0, (ct - 0.4) / 0.35))
            if k2 > 0:
                for j, (label, idx) in enumerate((("2ND", podium[1]), ("3RD", podium[2]))):
                    cx = W / 2 - 220 + j * 440
                    flags.rect(cr, codes[idx], cx, 1010, 84, 56, radius=8, border=3, alpha=k2)
                    text.draw(cr, f"{label}  {teams.name(codes[idx]).upper()}", cx, 1092, 34, "#C9D3F5",
                              bold=True, alpha=k2, max_w=420)
                text.draw(cr, info["league_line"], W / 2, 1178, 36, "#FFFFFF", alpha=k2, max_w=960)
                text.draw(cr, info["next_line"], W / 2, 1240, 32, "#9FB0E6", bold=True, alpha=k2, max_w=960)
                text.draw(cr, "Your country not in it? Comment it", W / 2, 1306, 38, "#FFD84D",
                          alpha=k2, max_w=940)

        surf.flush()
        proc.stdin.write(surf.get_data())

    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return out_path
