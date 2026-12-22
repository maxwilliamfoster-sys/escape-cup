"""Marble Song (2026-12-22, replaces bounce_song.py): one country's marble falls down a wall of chimes and hits one on
every beat of a real, trending song.

Two steps, both here; marble_gl.py draws the result.
  notes()  listens to the song and returns the moments something is played (and how high it sounds)
  route()  real physics, worked out bounce by bounce: gravity never changes, the marble leaves each chime by an ordinary
           bounce (it keeps its sideways speed and 35-95% of its speed into the chime), and the next chime is put where the
           marble is when the next note plays. Nothing steers it in the air.
Same song + same seed = same video. Research behind the format: "Marble music niche 2026-12-22.md" (analytics-check/reports).
"""
import math
import random
import subprocess

import numpy as np

SERIES = "song"                         # log series name in tournament_state.json (main.py)
SR = 22050
HOP = 256
G = 17.0                                # world units / s^2; the picture is 8.4 units wide, 15 high, y points down
RB = 0.32                               # marble radius
THICK = 0.26                            # chime thickness
XMAX = 3.1                              # contact points stay this close to the middle
LEAD = 0.40                             # s of falling before the first note
MIN_GAP, MAX_GAP = 0.17, 1.0            # s between two hits
DENSITY = 4.6                           # hits per second at most, on average
E = (0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95)
CLEAR = 0.07                            # free air between the marble's path and every other chime


# ------------------------------------------------------------------ the song --

def decode(path, ffmpeg, start=0.0, seconds=None):
    raw = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{start:.3f}", *(["-t", f"{seconds:.3f}"] if seconds else []), "-i", path,
                          "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True, timeout=90).stdout
    return np.frombuffer(raw, np.float32).astype(np.float64)


def _spectrogram(y, n=1024):
    y = np.pad(y, (n // 2, n))
    k = (len(y) - n) // HOP + 1
    frames = np.lib.stride_tricks.sliding_window_view(y, n)[::HOP][:k]
    return np.abs(np.fft.rfft(frames * np.hanning(n), axis=1))


def flux(y):
    """How strongly something starts, per 11.6 ms frame: drums and melody count about equally."""
    s = np.log1p(30 * _spectrogram(y) / (np.sqrt(np.mean(y ** 2)) * 100 + 1e-9))
    f = np.fft.rfftfreq(1024, 1 / SR)
    out = np.zeros(len(s))
    for lo, hi, w in ((40, 160, 1.0), (160, 500, 0.8), (500, 1500, 1.2), (1500, 5000, 0.8)):
        b = s[:, (f >= lo) & (f < hi)]
        prev = np.maximum(np.roll(b, 2, 0), np.maximum(np.roll(b, 3, 0), np.roll(b, 4, 0)))
        d = np.maximum(b - prev, 0).mean(1)
        d[:4] = 0
        out += w * d / (np.percentile(d, 98) + 1e-9)
    return out


def _pitch(spec, f, k):
    """MIDI note of what starts at frame k (harmonic sum of the sound that was not there just before)."""
    now, was = spec[k + 1:k + 7].mean(0), spec[max(0, k - 5):max(1, k - 1)].mean(0)
    d = np.maximum(now - 0.8 * was, 0)
    best, at = -1.0, 60
    for m in range(48, 85):
        f0 = 440 * 2 ** ((m - 69) / 12)
        v = sum(d[int(round(f0 * h / f[1]))] / h ** 0.7 for h in (1, 2, 3, 4) if f0 * h < f[-1])
        if v > best:
            best, at = v, m
    return at


def notes(y, until):
    """[(time, strength 0..1, midi)] of the notes to hit between LEAD and `until`: the strongest starts, never closer
    than MIN_GAP, with the weaker ones filling any hole longer than MAX_GAP."""
    o = flux(y)
    fps = SR / HOP
    n = len(o)
    med = np.array([np.median(o[max(0, i - 20):i + 21]) for i in range(n)])
    peaks = [i for i in range(2, n - 8) if o[i] == o[i - 2:i + 3].max() and o[i] > med[i] + 0.12]
    peaks = [i for i in peaks if LEAD <= i / fps <= until]
    # louder parts have stronger starts; judge each against its own 4 s so quiet verses get notes too
    rel = {i: o[i] / (np.percentile(o[max(0, i - int(2 * fps)):i + int(2 * fps)], 97) + 1e-9) for i in peaks}
    left, chosen = int(DENSITY * (until - LEAD)), []
    for i in sorted(peaks, key=lambda i: -rel[i]):
        if left <= 0 or rel[i] < 0.33:
            break
        if all(abs(i - j) / fps >= MIN_GAP for j in chosen):
            chosen.append(i)
            left -= 1
    for _ in range(40):                                  # fill holes with the best start inside them
        chosen.sort()
        edge = [LEAD * fps] + chosen + [until * fps]
        holes = [(a, b) for a, b in zip(edge, edge[1:]) if (b - a) / fps > MAX_GAP]
        new = []
        for a, b in holes:
            c = [i for i in peaks if a + MIN_GAP * fps <= i <= b - MIN_GAP * fps]
            if c:
                new.append(max(c, key=lambda i: rel[i]))
        if not new:
            break
        chosen += new
    chosen.sort()
    spec, f = _spectrogram(y, 2048), np.fft.rfftfreq(2048, 1 / SR)
    # a hit looks right on the start of the sound, which is just before the flux peak
    return [(i / fps - 0.008, float(min(1, rel[i])), _pitch(spec, f, i)) for i in chosen]


# ----------------------------------------------------------------- the route --

class Chime:
    __slots__ = ("t", "x", "y", "nx", "ny", "half", "midi", "power")     # x, y = middle of the bar


def _path(p, v, dt, k):
    t = np.linspace(0, dt, k)[1:-1]
    return np.stack([p[0] + v[0] * t, p[1] + v[1] * t + G * t * t / 2], 1)


def _gap(pts, c):
    """Smallest distance from any point to the bar."""
    d = pts - (c.x, c.y)
    along, off = d @ (-c.ny, c.nx), d @ (c.nx, c.ny)
    return float(np.hypot(np.maximum(np.abs(along) - c.half, 0), np.maximum(np.abs(off) - THICK / 2, 0)).min())


def _corners(c):
    tx, ty = -c.ny * c.half, c.nx * c.half
    return np.array([[c.x + s * tx + q * c.nx * THICK / 2, c.y + s * ty + q * c.ny * THICK / 2]
                     for s in (-1, -0.5, 0, 0.5, 1) for q in (-1, 1)])


class _Node:
    __slots__ = ("p", "v", "chimes", "paths", "cost", "side")


def route(times, seed, beam=30, tries=24):
    """(start point, start speed, [Chime], [speed after each hit]) for notes [(t, power, midi)], or None if it gets stuck."""
    rng = random.Random(seed)
    first = _Node()
    x0 = rng.uniform(-2.2, 2.2)
    vx = -math.copysign(rng.uniform(0.8, 2.6), x0)
    dt = times[0][0]
    vy = -0.3 * G * dt                                         # a small toss, so quick first notes are not hit too hard
    first.p = (x0 + vx * dt, 0.0)
    first.v = (vx, vy + G * dt)
    start = ((x0, -vy * dt - G * dt * dt / 2), (vx, vy))
    first.chimes, first.paths, first.cost, first.side = [], [_path(start[0], start[1], dt, 12)], 0.0, 0
    lo = min(m for _, _, m in times)
    hi = max(max(m for _, _, m in times), lo + 1)
    layer = [first]
    for i, (t, power, midi) in enumerate(times):
        dt = times[i + 1][0] - t if i + 1 < len(times) else 0.6
        half = 0.42 + 0.34 * (hi - midi) / (hi - lo)           # low notes are longer bars, like a xylophone
        nxt = []
        for node in layer:
            for _ in range(tries):
                a = rng.uniform(-1.15, 1.15)
                n = (math.sin(a), -math.cos(a))
                vn = node.v[0] * n[0] + node.v[1] * n[1]
                if vn > -1.0:                                  # it has to land on the chime, not slide along it
                    continue
                e = rng.choice(E)
                out = (node.v[0] - (1 + e) * vn * n[0], node.v[1] - (1 + e) * vn * n[1])
                q = (node.p[0] + out[0] * dt, node.p[1] + out[1] * dt + G * dt * dt / 2)
                drop = q[1] - node.p[1]
                w = (out[0], out[1] + G * dt)
                if abs(q[0]) > XMAX or not -0.35 < drop < 6.0 or w[1] < 0.6 or math.hypot(*w) > 15:
                    continue
                c = Chime()
                c.t, c.nx, c.ny, c.half, c.midi, c.power = t, n[0], n[1], half, midi, power
                c.x, c.y = node.p[0] - n[0] * (RB + THICK / 2), node.p[1] - n[1] * (RB + THICK / 2)
                if abs(c.x) + half * abs(n[1]) > 4.3:
                    continue
                path = _path(node.p, out, dt, max(6, int(dt * 60)))
                near = [k for k in node.chimes[-9:] if abs(k.y - c.y) < 7]
                if any(_gap(_corners(c), k) < 0.10 for k in near) or any(_gap(path, k) < RB + CLEAR for k in near[:]):
                    continue
                if any(_gap(old, c) < RB + CLEAR for old in node.paths[-9:-1]):
                    continue
                if min(_gap(path, c), _gap(node.paths[-1], c)) < RB - 0.03:       # it must meet its chime on the flat top only
                    continue
                side = 1 if out[0] > 0 else -1
                m = _Node()
                m.p, m.v, m.side = q, w, side
                m.chimes, m.paths = node.chimes + [c], node.paths + [path]
                want = 4.4 * dt                                # a steady fall, about 4.4 units (a quarter of the screen) a second
                m.cost = (node.cost + ((drop - want) / 1.4) ** 2 + 0.5 * (q[0] / XMAX) ** 4 + 0.25 * abs(a)
                          + (0.5 if side == node.side else 0) + (0.8 if abs(q[0] - node.p[0]) < 0.5 else 0)
                          + 0.4 * (1 - e) + rng.uniform(0, 0.5))
                nxt.append(m)
        if not nxt:
            return None
        nxt.sort(key=lambda m: m.cost)
        keep, seen = [], set()
        for m in nxt:                                          # different places, not 26 copies of one idea
            key = (round(m.p[0] / 0.7), round(m.p[1] / 0.7), m.side)
            if key not in seen:
                seen.add(key)
                keep.append(m)
            if len(keep) == beam:
                break
        layer = keep
    best = layer[0]
    vs, p, v = [], (start[0][0] + start[1][0] * times[0][0], 0.0), None
    for i, c in enumerate(best.chimes):
        q = (best.chimes[i + 1].x + best.chimes[i + 1].nx * (RB + THICK / 2),
             best.chimes[i + 1].y + best.chimes[i + 1].ny * (RB + THICK / 2)) if i + 1 < len(times) else best.p
        dt = times[i + 1][0] - times[i][0] if i + 1 < len(times) else 0.6
        v = ((q[0] - p[0]) / dt, (q[1] - p[1]) / dt - G * dt / 2)
        vs.append(v)
        p = q
    return start, best.chimes, vs


def position(plan, t):
    """Marble centre at time t."""
    (p, v), chimes, vs = plan
    t0 = 0.0
    for c, w in zip(chimes, vs):
        if c.t > t:
            break
        t0, p, v = c.t, (c.x + c.nx * (RB + THICK / 2), c.y + c.ny * (RB + THICK / 2)), w
    d = max(0.0, t - t0)
    return p[0] + v[0] * d, p[1] + v[1] * d + G * d * d / 2


def plan(times, seed, tries=36):
    """(notes used, route). A run of notes too quick for any marble loses the weaker note of its tightest pair."""
    times = list(times)
    for k in range(tries):
        r = route(times, seed * 1000 + k)
        if r:
            return times, r
        if k % 2:
            i = min(range(1, len(times)), key=lambda i: times[i][0] - times[i - 1][0])
            times.pop(i if times[i][1] < times[i - 1][1] else i - 1)
    raise RuntimeError(f"no route through {len(times)} notes (seed {seed})")


def problems(times, r):
    """Everything that would make the picture a lie: a hit off its note, a jump, or the marble going through a chime."""
    (p0, v0), chimes, vs = r
    bad = []
    if len(chimes) != len(times):
        bad.append(f"{len(chimes)} chimes for {len(times)} notes")
    for i, (c, (t, _, _)) in enumerate(zip(chimes, times)):
        before = position(r, t - 1e-6)
        want = (c.x + c.nx * (RB + THICK / 2), c.y + c.ny * (RB + THICK / 2))
        if math.dist(before, want) > 0.02:
            bad.append(f"note {i}: the marble is {math.dist(before, want):.2f} away from its chime")
    end = times[-1][0]
    pts = np.array([position(r, t) for t in np.arange(0, end, 1 / 240)])
    for i, c in enumerate(chimes):
        if _gap(pts, c) < RB - 0.05:
            bad.append(f"the marble passes through chime {i}")
    return bad


# ----------------------------------------------------------------- the sound --

TAP_DB = -13.0                          # the marble's taps against the song: there if you listen for them, never in the way


def taps(times, total, rate=44100):
    """A soft wooden knock on every note, at the note's own pitch (kept between 330 and 660 Hz: no highs at all)."""
    out = np.zeros(int((total + 1) * rate))
    for t, power, midi in times:
        f = 440 * 2 ** ((midi - 69) / 12)
        while f > 660:
            f /= 2
        while f < 330:
            f *= 2
        x = np.arange(int(0.22 * rate)) / rate
        k = (np.sin(2 * np.pi * f * x) * np.exp(-x * 26) + 0.25 * np.sin(2 * np.pi * 2.76 * f * x) * np.exp(-x * 60)) * np.minimum(1, x / 0.003)
        i = int(t * rate)
        out[i:i + len(k)] += k * (0.6 + 0.4 * power)
    return out[:int(total * rate)]


def soundtrack(song, times, total, rate=44100):
    """(song + taps, taps alone) at the same level. song = stereo samples from the first frame on, at `rate`.
    The first is what people hear; the second is what gets uploaded when TikTok itself plays the song."""
    n = int(total * rate)
    song = np.pad(song[:n], ((0, max(0, n - len(song))), (0, 0)))
    fade = np.ones(n)
    k = int(0.9 * rate)
    fade[-k:] = np.linspace(1, 0, k) ** 1.3
    song = song * fade[:, None]
    tap = taps(times, total, rate)
    loud = tap[np.abs(tap) > 0.05]
    tap *= np.sqrt(np.mean(song ** 2)) * 10 ** (TAP_DB / 20) / (np.sqrt(np.mean(loud ** 2)) + 1e-9)
    both = song + tap[:, None]
    g = min(1.0, 0.95 / (np.abs(both).max() + 1e-9))
    return both * g, np.repeat(tap[:, None], 2, 1)
