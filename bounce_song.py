"""Bounce Song (2026-12-11 to 22 Dec 2026; marble_song.py replaced it: 13 posts, none above 789 views). Its song loading is still used.

A ball is trapped inside ~200 thin neon rings. Every time it bounces, the song restarts
from the top (quietly). Each hit chips a jagged crater out of the rings; once the ball has
dug its way out of the core it BREAKS FREE: the song jumps straight to its drop at full
volume, the ball speeds up and smashes through the rest, and the video ends on ESCAPED!

Nothing is scripted: sim() is deterministic physics per seed, pick_seed() only chooses a
seed whose story has a good shape (trapped long enough to build tension, then a fast
escape).

    py bounce_song.py              # render a sample to output/bounce_song_sample.mp4
    py bounce_song.py --seed 12    # a specific seed
"""
import argparse
import functools
import json
import math
import os
import random
import subprocess

import cairo
import numpy as np

import render  # TextCache, ffmpeg_bin, normalize_audio, rgb, fonts

ROOT = os.path.dirname(os.path.abspath(__file__))
W, H, FPS = 1080, 1920, 60
SUB = 4                                # physics substeps per frame (240 Hz)
DT = 1.0 / (FPS * SUB)
CX, CY = 540.0, 960.0
R0, GAP, N, S = 140.0, 4.0, 215, 720   # innermost radius, ring spacing, rings, segments/ring
RB = 9.0                               # ball radius
FREE_R = R0 + 120.0                    # ball centre past this radius = it broke free
SPEED_TRAP, SPEED_FREE = 640.0, 900.0
MAX_T = 30.0
END_S = 2.8                            # ESCAPED! card
TWO_PI = 2 * math.pi
SERIES = "bounce"                      # log series name in tournament_state.json (main.py)

HOOK = ("Every bounce restarts", "the song")
TRAP_COL = "#F4E53C"
FREE_COLS = ["#2CE8F5", "#FF3FA6", "#F4E53C", "#9DFF4F"]
CONFETTI = ["#2CE8F5", "#FF3FA6", "#F4E53C", "#9DFF4F", "#FFFFFF"]


# ----------------------------------------------------------------------------- physics
class Hit:
    __slots__ = ("t", "x", "y", "nx", "ny", "free", "carve", "streak")


class Sim:
    def __init__(self, seed):
        self.seed = seed
        self.rng = random.Random(seed)
        self.rings = np.ones((N, S), dtype=bool)
        a = self.rng.uniform(0, TWO_PI)
        self.p = np.array([0.0, 0.0])
        self.v = np.array([math.cos(a), math.sin(a)]) * SPEED_TRAP
        self.t = 0.0
        self.free_t = None
        self.escape_t = None
        self.streak = 0
        self.hits = []
        self.pos = []           # ball centre per frame (screen coords)

    def _blocked(self, p):
        """(ring index, signed radial offset) of the closest intact ring arc the ball overlaps."""
        d = math.hypot(p[0], p[1])
        if d < 1e-6:
            return None
        th = math.atan2(p[1], p[0]) % TWO_PI
        lo = max(0, int(math.ceil((d - RB - R0) / GAP)))
        hi = min(N - 1, int(math.floor((d + RB - R0) / GAP)))
        best = None
        for i in range(lo, hi + 1):
            r = R0 + i * GAP
            dr = r - d
            if abs(dr) >= RB:
                continue
            half = math.sqrt(RB * RB - dr * dr) / r
            a0 = int(math.floor((th - half) / TWO_PI * S))
            a1 = int(math.floor((th + half) / TWO_PI * S))
            if self.rings[i, np.arange(a0, a1 + 1) % S].any():
                if best is None or abs(dr) < abs(best[1]):
                    best = (i, dr)
        return best

    def _carve(self, i, th, sign):
        rng = self.rng
        if self.free_t is None:
            # each bounce digs a little deeper than the last, so the core visibly cracks open
            nb = len(self.hits)
            depth, base = rng.randint(4, 8) + nb // 2, rng.uniform(14, 26)
        else:
            depth = min(90, 12 + 5 * self.streak)
            base = 26 + 4 * min(self.streak, 12)
        out = []
        for k in range(depth):
            j = i + sign * k
            if j < 0 or j >= N:
                break
            r = R0 + j * GAP
            w = base * (1 - k / depth) ** 0.7 * rng.uniform(0.7, 1.3)
            if k < 3:
                w = max(w, RB * 1.8)
            half = w / r
            c = th + rng.uniform(-0.15, 0.15) * half
            a0 = int(math.floor((c - half) / TWO_PI * S))
            a1 = int(math.floor((c + half) / TWO_PI * S))
            self.rings[j, np.arange(a0, a1 + 1) % S] = False
            out.append((j, a0, a1))
        return out

    def step(self):
        p_new = self.p + self.v * DT
        hit = self._blocked(p_new)
        if hit is None:
            self.p = p_new
        else:
            i, _ = hit
            d_old = math.hypot(self.p[0], self.p[1])
            n = self.p / max(d_old, 1e-6)
            vn = float(self.v @ n)
            r = R0 + i * GAP
            if abs(r - d_old) >= RB:            # hit the ring face-on: bounce radially
                self.v = self.v - 2 * vn * n
                sign = 1 if vn > 0 else -1
                nrm = -n if vn > 0 else n
            else:                               # hit a crater wall side-on
                tng = np.array([-n[1], n[0]])
                vt = float(self.v @ tng)
                self.v = self.v - 2 * vt * tng
                sign = 1
                nrm = -tng if vt > 0 else tng
            jit = self.rng.uniform(-0.14, 0.14)
            c, s_ = math.cos(jit), math.sin(jit)
            self.v = np.array([c * self.v[0] - s_ * self.v[1], s_ * self.v[0] + c * self.v[1]])
            th = math.atan2(p_new[1], p_new[0]) % TWO_PI
            if self.free_t is not None:
                self.streak += 1
            h = Hit()
            h.t, h.x, h.y = self.t, self.p[0] + CX, self.p[1] + CY
            h.nx, h.ny = float(nrm[0]), float(nrm[1])
            h.free = self.free_t is not None
            h.streak = self.streak
            h.carve = self._carve(i, th, sign)
            self.hits.append(h)
        self.t += DT
        d = math.hypot(self.p[0], self.p[1])
        if self.free_t is None and d > FREE_R:
            self.free_t = self.t
            self.v = self.v / np.linalg.norm(self.v) * SPEED_FREE
        x, y = self.p[0] + CX, self.p[1] + CY
        if x < -RB or x > W + RB or y < -RB or y > H + RB:
            self.escape_t = self.t

    def run(self):
        while self.escape_t is None and self.t < MAX_T:
            for _ in range(SUB):
                self.step()
                if self.escape_t is not None:
                    break
            self.pos.append((self.p[0] + CX, self.p[1] + CY))
        return self


def story_ok(sm):
    if sm.escape_t is None or sm.free_t is None:
        return False
    trapped = [h for h in sm.hits if not h.free]
    return (4.5 <= sm.free_t <= 8.0 and 3.0 <= sm.escape_t - sm.free_t <= 6.0
            and len(trapped) >= 8 and trapped[0].t < 0.6)


def pick_seed(start=1, tries=300, exclude=()):
    """First seed from `start` whose run tells the story (about 1 in 11 do). Seeds in
    `exclude` (failed the quality gate before) are skipped."""
    skip = set(exclude)
    for seed in range(start, start + tries):
        if seed in skip:
            continue
        sm = Sim(seed).run()
        if story_ok(sm):
            return sm
    raise RuntimeError(f"no bounce-song seed with a good story in {start}..{start + tries - 1}")


# ----------------------------------------------------------------------------- audio
SR = 44100


# Phone-friendly EQ for the songs: real music keeps most of its power below 400 Hz (phone
# speakers barely play it) and some above 2 kHz (Max finds sharp highs painful). Trim the
# sub-bass, lift the 800 Hz body, soften the top. Measured on the drops: 40-68% of the
# energy above 400 Hz and under 4% above 2 kHz (raw clips: 5-30% and 0.5-7%).
PHONE_EQ = ("highpass=f=80:p=2,equalizer=f=120:t=q:w=0.9:g=-6,equalizer=f=800:t=q:w=1.2:g=4,"
            "highshelf=f=2200:g=-9,lowpass=f=6500")
POOL_MIN_PHONE = 40.0                   # % above 400 Hz in the 8 s after the drop, after PHONE_EQ
POOL_MAX_HF = 3.6                       # % above 2 kHz, same window


def load_audio(path, af=None):
    raw = subprocess.run([render.ffmpeg_bin(), "-v", "error", "-i", path] + (["-af", af] if af else [])
                         + ["-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).astype(np.float64)


def find_drop(x):
    """(drop time s, score): the biggest sustained jump in loudness (the 'best part')."""
    hop = 1024
    m = x.mean(axis=1)
    n = len(m) // hop
    env = np.sqrt((m[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    fps = SR / hop
    best, best_i = -1.0, None
    for i in range(int(4 * fps), n - int(6 * fps)):
        pre = env[i - int(2.5 * fps): i].mean()
        post = env[i: i + int(3 * fps)].mean()
        score = post / (pre + 1e-4) * (post / env.max()) ** 2
        if score > best:
            best, best_i = score, i
    # snap to the sharpest rise within +-0.3 s (the actual hit of the drop)
    w = int(0.3 * fps)
    lo, hi = max(1, best_i - w), min(n - 1, best_i + w)
    i = lo + int(np.argmax(np.diff(env[lo - 1: hi])))
    return i / fps, best


SONG_POOL = 12                          # the clips with the clearest drops; the bot rotates through them


def bands(x):
    """(% energy above 400 Hz, % above 2 kHz) of a stereo or mono signal (quality.py's measure)."""
    m = x.mean(axis=1) if x.ndim == 2 else x
    spec = np.abs(np.fft.rfft(m)) ** 2
    f = np.fft.rfftfreq(len(m), 1 / SR)
    tot = spec.sum() or 1.0
    return 100 * spec[f > 400].sum() / tot, 100 * spec[f > 2000].sum() / tot


@functools.lru_cache(maxsize=1)
def ranked_songs():
    """[(score, file, drop s, phone %, treble %)] best drop first: clips with 10 s of song after
    the drop whose drop section, after PHONE_EQ, plays on phone speakers and isn't sharp."""
    folder = os.path.join(ROOT, "assets", "music")
    credits = json.load(open(os.path.join(folder, "credits.json"), encoding="utf-8"))
    ranked = []
    for f in sorted(credits):
        x = load_audio(os.path.join(folder, f), PHONE_EQ)
        t, score = find_drop(x)
        if t > len(x) / SR - 10:
            continue
        phone, hf = bands(x[int(t * SR): int((t + 8) * SR)])
        if phone >= POOL_MIN_PHONE and hf <= POOL_MAX_HF:
            ranked.append((score, f, t, phone, hf))
    ranked.sort(reverse=True)
    return ranked


def song_credits():
    with open(os.path.join(ROOT, "assets", "music", "credits.json"), encoding="utf-8") as fh:
        return json.load(fh)


def pick_song(seed, avoid=()):
    """One of the SONG_POOL best-drop clips, skipping files in `avoid` (recent posts)."""
    folder = os.path.join(ROOT, "assets", "music")
    credits = json.load(open(os.path.join(folder, "credits.json"), encoding="utf-8"))
    pool = ranked_songs()[:SONG_POOL]
    fresh = [r for r in pool if r[1] not in set(avoid)] or pool
    if not pool:
        raise RuntimeError("no music clip passes the bounce-song pool rules (assets/music)")
    f, t = fresh[seed % len(fresh)][1:3]
    c = credits[f]
    return {"file": f, "x": load_audio(os.path.join(folder, f), PHONE_EQ), "drop": t, "title": c["title"],
            "artist": c["artist"], "licence": c["licence"], "url": c["url"]}


def _place(out, seg, t0):
    i0 = int(round(t0 * SR))
    n = min(len(seg), len(out) - i0)
    if n > 0:
        out[i0: i0 + n] += seg[:n]


def _fade(seg, fin, fout):
    seg = seg.copy()
    a, b = int(fin * SR), int(fout * SR)
    if a:
        seg[:a] *= np.linspace(0, 1, a)[:, None]
    if b and len(seg) > b:
        seg[-b:] *= np.linspace(1, 0, b)[:, None]
    return seg


def build_audio(sm, song, total):
    out = np.zeros((int(total * SR) + SR, 2))
    x = song["x"]
    # Trapped: the song restarts from the top on every bounce, quietly.
    starts = [0.0] + [h.t for h in sm.hits if not h.free]
    ends = starts[1:] + [sm.free_t]
    g_trap = 10 ** (-14 / 20)
    for t0, t1 in zip(starts, ends):
        n = int((t1 - t0) * SR)
        if n > 0:
            _place(out, _fade(x[:n], 0.004, 0.012) * g_trap, t0)
    # Free: straight into the drop, full volume, building a touch to the escape.
    di = int(song["drop"] * SR)
    n = int((total - sm.free_t) * SR)
    seg = x[di: di + n]
    ramp = np.ones(len(seg))
    k = min(len(seg), int((sm.escape_t - sm.free_t) * SR))
    ramp[:k] = np.linspace(10 ** (-2 / 20), 1.0, k)
    seg = _fade(seg * ramp[:, None], 0.003, 1.3)
    _place(out, seg, sm.free_t)
    # Escape: a soft low boom (no sharp highs).
    tb = np.arange(int(0.9 * SR)) / SR
    f = 90 * np.exp(-tb * 2.2) + 70
    boom = np.sin(TWO_PI * np.cumsum(f) / SR) * np.exp(-tb * 5.0) * 0.3
    _place(out, np.stack([boom, boom], axis=1), sm.escape_t)
    out = out[: int(total * SR)]
    peak = np.abs(out).max()
    if peak > 0.98:
        out *= 0.98 / peak
    return out


def write_wav(x, path):
    import wave
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# ----------------------------------------------------------------------------- render
def _draw_rings(cr, rings, color):
    cr.set_source_rgb(*render.rgb(color))
    cr.set_line_width(2.1)
    for i in range(N):
        row = rings[i]
        r = R0 + i * GAP
        if row.all():
            cr.new_sub_path()
            cr.arc(CX, CY, r, 0, TWO_PI)
            continue
        if not row.any():
            continue
        dif = np.diff(np.concatenate([[0], row.astype(np.int8), [0]]))
        for s, e in zip(np.where(dif == 1)[0], np.where(dif == -1)[0]):
            cr.new_sub_path()
            cr.arc(CX, CY, r, s / S * TWO_PI, e / S * TWO_PI)
    cr.stroke()


class FX:
    def __init__(self, seed):
        self.rng = random.Random(seed * 7 + 1)
        self.bolts, self.shards, self.rings_fx, self.conf = [], [], [], []

    def hit(self, h, color):
        rng = self.rng
        base = math.atan2(h.ny, h.nx)
        for _ in range(3 if not h.free else 4):
            pts, x, y = [(h.x, h.y)], h.x, h.y
            a = base + rng.uniform(-1.1, 1.1)
            for _ in range(rng.randint(4, 7)):
                a += rng.uniform(-0.7, 0.7)
                L = rng.uniform(10, 22)
                x, y = x + math.cos(a) * L, y + math.sin(a) * L
                pts.append((x, y))
            self.bolts.append((h.t, pts))
        for _ in range(10 if not h.free else 16):
            a = base + math.pi + rng.uniform(-1.3, 1.3)
            sp = rng.uniform(150, 520)
            self.shards.append([h.t, h.x, h.y, math.cos(a) * sp, math.sin(a) * sp, color])
        self.rings_fx.append((h.t, h.x, h.y))

    def burst(self, t, rings, ball):
        """ESCAPED: every remaining on-screen ring arc flies apart as confetti."""
        rng = self.rng
        idx = np.argwhere(rings)
        if len(idx) > 2200:
            idx = idx[rng.sample(range(len(idx)), 2200)]
        for i, s in idx:
            r = R0 + i * GAP
            a = (s + 0.5) / S * TWO_PI
            x, y = CX + math.cos(a) * r, CY + math.sin(a) * r
            if not (0 <= x <= W and 0 <= y <= H):
                continue
            sp = rng.uniform(250, 1300)
            self.conf.append((t, x, y, math.cos(a) * sp, math.sin(a) * sp,
                              rng.choice(CONFETTI), rng.uniform(2.5, 5.5)))

    def draw(self, cr, t, col):
        for t0, pts in self.bolts:
            age = t - t0
            if 0 <= age < 0.2:
                al = 1 - age / 0.2
                for wdt, a2, c in ((7, 0.25 * al, col), (2.2, al, "#FFFFFF")):
                    cr.set_source_rgba(*render.rgb(c), a2)
                    cr.set_line_width(wdt)
                    cr.move_to(*pts[0])
                    for p in pts[1:]:
                        cr.line_to(*p)
                    cr.stroke()
        for t0, x, y in self.rings_fx:
            age = t - t0
            if 0 <= age < 0.3:
                cr.set_source_rgba(*render.rgb(col), 0.8 * (1 - age / 0.3))
                cr.set_line_width(3)
                cr.arc(x, y, 12 + 90 * age, 0, TWO_PI)
                cr.stroke()
        for t0, x, y, vx, vy, c in self.shards:
            age = t - t0
            if 0 <= age < 0.5:
                cr.set_source_rgba(*render.rgb(c), 1 - age / 0.5)
                cr.rectangle(x + vx * age - 2, y + vy * age - 2, 4, 4)
                cr.fill()
        for t0, x, y, vx, vy, c, sz in self.conf:
            age = t - t0
            if 0 <= age < 2.4:
                drag = (1 - math.exp(-2.2 * age)) / 2.2
                cr.set_source_rgba(*render.rgb(c), max(0.0, 1 - age / 2.4))
                cr.arc(x + vx * drag, y + vy * drag + 60 * age * age, sz, 0, TWO_PI)
                cr.fill()


def _text_at(text, cr, s, x, y, size, color, scale=1.0, alpha=1.0, max_w=None):
    cr.save()
    cr.translate(x, y)
    cr.scale(scale, scale)
    text.draw(cr, s, 0, 0, size, color, alpha=alpha, max_w=max_w)
    cr.restore()


def render_video(sm, song, out_path, workdir):
    os.makedirs(workdir, exist_ok=True)
    n_sim = len(sm.pos)
    total_frames = n_sim + int(END_S * FPS)
    total = total_frames / FPS

    wav = os.path.join(workdir, "bounce_song.wav")
    write_wav(build_audio(sm, song, total), wav)
    wav = render.normalize_audio(wav)

    cmd = [render.ffmpeg_bin(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav, "-c:v", "libx264", "-preset", "medium", "-crf", "16",
           "-pix_fmt", "yuv420p", "-g", "60", "-c:a", "aac", "-b:a", "192k",
           "-shortest", "-movflags", "+faststart", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    text = render.TextCache()
    fx = FX(sm.seed)
    rings = np.ones((N, S), dtype=bool)
    layer = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    dirty = True
    hi = 0
    trail = []
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(surf)
    bg = cairo.RadialGradient(CX, CY, 50, CX, CY, 1150)
    bg.add_color_stop_rgb(0, 0.05, 0.03, 0.09)
    bg.add_color_stop_rgb(1, 0.0, 0.0, 0.01)
    credit = f"Music: {song['title']} – {song['artist']}"
    col = TRAP_COL
    escaped = False
    shake_t = -9.0
    reach = 0

    for f in range(total_frames):
        t = f / FPS
        # apply hits up to now
        while hi < len(sm.hits) and sm.hits[hi].t <= t:
            h = sm.hits[hi]
            for j, a0, a1 in h.carve:
                rings[j, np.arange(a0, a1 + 1) % S] = False
            if h.free:
                col = FREE_COLS[(h.streak // 5) % len(FREE_COLS)]
            fx.hit(h, col)
            dirty = True
            hi += 1
        is_free = sm.free_t is not None and t >= sm.free_t
        if is_free and shake_t < 0:
            shake_t = sm.free_t
            col = FREE_COLS[0]
            dirty = True
        if not escaped and t >= sm.escape_t:
            escaped = True
            fx.burst(t, rings, sm.pos[-1])
        if dirty and not escaped:
            lc = cairo.Context(layer)
            lc.set_operator(cairo.OPERATOR_CLEAR)
            lc.paint()
            lc.set_operator(cairo.OPERATOR_OVER)
            _draw_rings(lc, rings, col)
            dirty = False

        cr.set_source(bg)
        cr.paint()
        cr.save()
        age = t - shake_t
        if 0 <= age < 0.45:
            amp = 16 * (1 - age / 0.45)
            cr.translate(math.sin(f * 2.1) * amp, math.cos(f * 2.7) * amp)
        if not escaped:
            cr.set_source_surface(layer, 0, 0)
            cr.paint()
            left = max(0, N - reach)
            _text_at(text, cr, f"{left}", CX, CY + 40, 104, "#B9B6C8", alpha=0.85)
            if not is_free and hi:
                _text_at(text, cr, f"RESTARTS x{hi}", CX, CY + 92, 30, "#F4E53C", alpha=0.9)
            if is_free and sm.streak:
                st = sum(1 for h in sm.hits[:hi] if h.free)
                if st:
                    _text_at(text, cr, f"STREAK x{st}", CX, CY + 92, 34, "#FF3FA6")
        fx.draw(cr, t, col)
        if f < n_sim:
            x, y = sm.pos[f]
            reach = max(reach, int((math.hypot(x - CX, y - CY) + RB - R0) / GAP) + 1)
            trail.append((x, y))
            trail = trail[-10:]
            for k in range(1, len(trail)):
                cr.set_source_rgba(1, 1, 1, 0.08 + 0.5 * k / len(trail))
                cr.set_line_width(2 + 10 * k / len(trail))
                cr.move_to(*trail[k - 1])
                cr.line_to(*trail[k])
                cr.stroke()
            g = cairo.RadialGradient(x, y, 0, x, y, RB * 3.2)
            g.add_color_stop_rgba(0, *render.rgb(col), 0.55)
            g.add_color_stop_rgba(1, *render.rgb(col), 0)
            cr.set_source(g)
            cr.arc(x, y, RB * 3.2, 0, TWO_PI)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.arc(x, y, RB, 0, TWO_PI)
            cr.fill()
        cr.restore()
        if 0 <= t - sm.free_t < 0.22:                     # break-free flash
            cr.set_source_rgba(1, 1, 1, 0.38 * (1 - (t - sm.free_t) / 0.22))
            cr.paint()
        if escaped:
            age = t - sm.escape_t
            sc = 0.55 + 0.45 * (1 - math.exp(-9 * age)) + 0.06 * math.sin(min(age, 0.5) * 12) * math.exp(-5 * age)
            _text_at(text, cr, "ESCAPED!", CX, CY + 50, 132, "#FFFFFF", scale=sc,
                     alpha=min(1.0, age * 8))
        _text_at(text, cr, HOOK[0], CX, 210, 62, "#FFFFFF", max_w=980)
        _text_at(text, cr, HOOK[1], CX, 290, 62, "#FFFFFF", max_w=980)
        _text_at(text, cr, credit, CX, 1760, 30, "#FFFFFF", alpha=0.55, max_w=900)
        surf.flush()
        proc.stdin.write(bytes(surf.get_data()))
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int)
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "bounce_song_sample.mp4"))
    a = ap.parse_args()
    if a.seed is not None:
        sm = Sim(a.seed).run()
        if not story_ok(sm):
            print(f"[bounce] warning: seed {a.seed} free={sm.free_t} escape={sm.escape_t}")
    else:
        sm = pick_seed()
    trapped = sum(1 for h in sm.hits if not h.free)
    print(f"[bounce] seed {sm.seed}: {trapped} restarts, free at {sm.free_t:.2f}s, "
          f"escaped at {sm.escape_t:.2f}s, {len(sm.hits)} hits")
    song = pick_song(sm.seed)
    print(f"[bounce] song {song['title']} by {song['artist']} ({song['licence']}), drop at {song['drop']:.2f}s")
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    total = render_video(sm, song, a.out, os.path.join(ROOT, "work", "bounce_song"))
    print(f"[bounce] wrote {a.out} ({total:.1f}s)")


if __name__ == "__main__":
    main()
