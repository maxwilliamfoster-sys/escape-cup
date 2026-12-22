"""
Quality gate: every video must pass ALL of these before it is hosted or
scheduled. main.py re-renders with a different match on failure and never
posts a video that failed.

Why each check exists (research 2026-09-29, TikTok Community Guidelines
effective 2026-09-24 + creator data):
  technical  1080x1920 H.264/AAC 60fps, healthy bitrate - TikTok re-encodes
             everything; a weak source comes out blurry and gets swiped.
  visual     no black frames, no frozen stretches, hook text on frame 0,
             winner card at the end - the first second decides the swipe.
  audio      loudness in a normal band, almost no energy above 2 kHz (the
             owner found brighter versions painful), most energy above 400 Hz
             (v4 was near-silent on phone speakers), no dead silence.
  content    no flags carrying scripture (see teams.py), both teams scored,
             a real winner.
  caption    <= 5 hashtags (TikTok only counts 5), keywords present, no
             engagement bait (TikTok FYF-ineligible: "like-for-like", false
             incentives for following, misleading claims), no spoiler,
             not a repeat of a recent caption (automation that "sends
             repetitive content" is listed as spam).
"""
import json
import os
import re
import subprocess

import numpy as np

import teams
from render import ffmpeg_bin

W, H, FPS = 1080, 1920, 60
EXCLUDED_CODES = {"sa", "iq", "af", "ir"}          # flags carrying scripture
LUFS_RANGE = (-19.0, -13.0)
MAX_TRUE_PEAK = -0.5
MAX_HF_PCT = 2.0                                   # % of energy above 2 kHz (owner finds sharp highs painful)
MIN_PHONE_PCT = 55.0                               # % of energy above 400 Hz: phone speakers barely play below it
MIN_VIDEO_KBPS = 1500
MAX_BYTES = 90 * 1024 * 1024                       # GitHub Pages file limit is 100 MB
DURATION_RANGE = (15.0, 32.0)
SHORT_DURATION_RANGE = (11.5, 16.0)                  # the length lever's 'short' arm: 10.5-13.5 s match + 1.5 s card
ROYALE_DURATION_RANGE = (20.0, 42.0)                # director: 20-36s heat + 2.0s card (3.4 before 2026-10-23)
LEAGUE_DURATION_RANGE = (17.0, 44.0)                # league.py: 14-26 s match retimed 0.8-1.25x + 2.2 s FULL TIME + 3.2 s table (+3.2 s champions)
BOUNCE_DURATION_RANGE = (10.0, 18.0)                # bounce_song.py: free 4.5-8 s + escape 3-6 s later + 2.8 s ESCAPED! card
# Bounce-song posts (2026-12-11) play a real song loud, not soft taps over a quiet bed. Real music keeps
# most power below 400 Hz and some above 2 kHz, so bounce_song.PHONE_EQ trims the bass and softens the top,
# and these limits replace MIN_PHONE_PCT / MAX_HF_PCT for audio="song" (measured: 40-68% / under 4%).
SONG_MIN_PHONE_PCT = 35.0
SONG_DURATION_RANGE = (16.0, 20.5)                  # marble_song.py: last note 15.5-17 s + 2.2 s end card
# Marble-song posts: TikTok plays the finished record itself, so its sound cannot be EQ'd. trending_songs.py only picks songs with
# at most 7% above 2 kHz; these are the backstop.
ATTACHED_MIN_PHONE_PCT, ATTACHED_MAX_HF_PCT = 8.0, 8.5
SONG_MAX_HF_PCT = 4.0
LEAGUE_FORBIDDEN = [r"premier\s*league", r"\bepl\b", r"#pl\b", r"#premierleague"]   # our own "Escape League" only (keeper.py IP note)
BAIT = [r"\bfollow\b", r"\blike\s*(for|4)\s*like\b", r"\bl4l\b", r"\bf4f\b", r"\blike if\b",
        r"\bgift", r"\bshare (this|if)\b", r"\bsubscribe\b", r"#fyp", r"#foryou", r"#viral",
        r"\b\d+%\s*(of people|can't|cannot|can not|fail)", r"\bnobody can\b", r"\bonly \d+%"]
SPOILERS = [r"\bwins\b", r"\bwinner\b", r"\bbeats?\b", r"\bknocked out\b", r"\beliminat"]
KEYWORDS = ["escape", "simulation", "country", "physics"]


def _ffprobe():
    ff = ffmpeg_bin()
    probe = ff.replace("ffmpeg.exe", "ffprobe.exe") if ff.endswith(".exe") else ff[:-len("ffmpeg")] + "ffprobe"
    return probe if os.path.exists(probe) else "ffprobe"


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, errors="replace")


def probe(path):
    r = _run([_ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", path])
    return json.loads(r.stdout)


def _filter_log(path, vf=None, af=None, until=None):
    args = [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", path]
    if until:
        args += ["-t", f"{until:.2f}"]
    if vf:
        args += ["-vf", vf, "-an"]
    if af:
        args += ["-af", af, "-vn"]
    args += ["-f", "null", "-"]
    return _run(args).stderr


def _frame(path, t):
    raw = subprocess.run([ffmpeg_bin(), "-loglevel", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(H, W, 3).astype(np.int16)


def _audio_bands(path):
    raw = subprocess.run([ffmpeg_bin(), "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "44100",
                          "-f", "f32le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, np.float32).astype(np.float64)
    spec = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / 44100)
    tot = spec.sum() or 1.0
    return (100 * spec[f > 2000].sum() / tot, 100 * spec[(f > 1000) & (f <= 2000)].sum() / tot,
            100 * spec[f > 400].sum() / tot)


def check_video(path, match_seconds, duration_range=DURATION_RANGE, hook="white", audio="taps"):
    """Returns (report, failures). match_seconds = length before the winner card.
    hook: "white" = the cup's white caption box, "gold" = the league's gold ribbon,
    "toy" = the match videos' cream lettering with a brown edge (match_gl.py),
    "neon" = bounce-song's white hook text on black (its end card is ESCAPED! mid-screen).
    audio: "taps" (soft hits over a music bed), "song" (one of our own clips, see SONG_*) or "attached" (a TikTok song)."""
    rep, fail = {}, []
    info = probe(path)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if not v or not a:
        return rep, ["missing video or audio stream"]
    num, den = map(int, v["avg_frame_rate"].split("/"))
    fps = num / den if den else 0
    dur = float(info["format"]["duration"])
    size = int(info["format"]["size"])
    vkbps = int(v.get("bit_rate") or 0) / 1000 or (size * 8 / dur / 1000)
    rep.update(res=f"{v['width']}x{v['height']}", fps=round(fps, 2), codec=f"{v['codec_name']}/{a['codec_name']}",
               seconds=round(dur, 1), mbps=round(vkbps / 1000, 1), mb=round(size / 1e6, 1))
    if (v["width"], v["height"]) != (W, H):
        fail.append(f"resolution {v['width']}x{v['height']}")
    if abs(fps - FPS) > 0.5:
        fail.append(f"fps {fps:.2f}")
    if v["codec_name"] != "h264" or v.get("pix_fmt") != "yuv420p" or a["codec_name"] != "aac":
        fail.append(f"codec {rep['codec']} {v.get('pix_fmt')}")
    if not duration_range[0] <= dur <= duration_range[1]:
        fail.append(f"duration {dur:.1f}s outside {duration_range}")
    if vkbps < MIN_VIDEO_KBPS:
        fail.append(f"video bitrate {vkbps:.0f} kbps < {MIN_VIDEO_KBPS}")
    if size > MAX_BYTES:
        fail.append(f"file {size / 1e6:.0f} MB too big")

    # visual: black frames anywhere, frozen picture during the match
    blk = re.findall(r"black_duration:([\d.]+)", _filter_log(path, vf="blackdetect=d=0.1:pix_th=0.03"))
    if blk:
        fail.append(f"black frames ({', '.join(blk)}s)")
    frz = re.findall(r"freeze_duration: ([\d.]+)",
                     _filter_log(path, vf="freezedetect=n=0.0005:d=0.8", until=match_seconds))
    if frz:
        fail.append(f"frozen picture during match ({', '.join(frz)}s)")
    rep["black_frames"], rep["freezes"] = len(blk), len(frz)

    # first frame must carry the hook ("Which country escapes first?" white box, or the
    # league's gold ribbon "WHICH CLUB SCORES 3 FIRST?", keeper_render.py)
    f0 = _frame(path, 0.0)
    if hook == "neon":
        band = f0[170:330, 60:1020]
        white = int(((band[..., 0] > 200) & (band[..., 1] > 200) & (band[..., 2] > 200)).sum())
        rep["hook_px"] = white
        if white < 12000:
            fail.append("hook text not visible on the first frame")
    elif hook == "toy":
        def cream(im):
            return int(((im[..., 0] > 240) & (im[..., 1] > 225) & (im[..., 2] > 190)).sum())
        band = f0[150:310, 60:1020]
        brown = int(((band[..., 0] < 100) & (band[..., 1] < 70) & (band[..., 2] < 50)).sum())
        rep["hook_px"] = cream(band)
        if rep["hook_px"] < 8000 or brown < 8000:
            fail.append("title not visible on the first frame")
    elif hook == "gold":
        band = f0[155:240, 60:1020]
        white = int(((band[..., 0] > 225) & (band[..., 1] > 180) & (band[..., 1] < 245)
                     & (band[..., 2] < 130)).sum())
    else:
        band = f0[190:275, 60:1020]
        white = int(((band[..., 0] > 235) & (band[..., 1] > 235) & (band[..., 2] > 235)).sum())
    if hook not in ("neon", "toy"):
        dark_text = int(((band[..., 0] < 60) & (band[..., 1] < 60) & (band[..., 2] < 60)).sum())
        rep["hook_px"] = white
        if white < 25000 or dark_text < 1500:
            fail.append("hook box not visible on the first frame")
    # the winner card must actually appear (screen dims under the card)
    mid = _frame(path, match_seconds * 0.5).mean()
    card = _frame(path, min(dur - 0.3, match_seconds + 2.0))
    y0, y1 = (940, 1080) if hook == "neon" else (1150, 1300)
    if hook == "toy":                                # the paper sign with the next match
        if cream(card[1260:1430, 140:940]) < 60000:
            fail.append("winner card not detected at the end")
    elif card[y0:y1, :, :].max() < 200 or card.mean() > mid * 0.9:
        fail.append("winner card not detected at the end")

    # audio
    log = _filter_log(path, af="ebur128=peak=true")
    lufs = re.findall(r"I:\s+(-?[\d.]+) LUFS", log)
    peak = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", log)
    lufs = float(lufs[-1]) if lufs else -99.0
    tp = float(peak[-1]) if peak else 0.0
    hf, mid_band, phone = _audio_bands(path)
    rep.update(lufs=lufs, true_peak=tp, hf_pct=round(hf, 2), band_1_2k_pct=round(mid_band, 1),
               phone_pct=round(phone, 1))
    min_phone, max_hf = {"song": (SONG_MIN_PHONE_PCT, SONG_MAX_HF_PCT),
                         "attached": (ATTACHED_MIN_PHONE_PCT, ATTACHED_MAX_HF_PCT)}.get(audio, (MIN_PHONE_PCT, MAX_HF_PCT))
    if phone < min_phone:
        fail.append(f"only {phone:.0f}% of the sound is above 400 Hz - near-silent on phone speakers")
    if not LUFS_RANGE[0] <= lufs <= LUFS_RANGE[1]:
        fail.append(f"loudness {lufs} LUFS outside {LUFS_RANGE}")
    if tp > MAX_TRUE_PEAK:
        fail.append(f"true peak {tp} dBTP")
    if hf > max_hf:
        fail.append(f"{hf:.2f}% energy above 2 kHz (too sharp)")
    sil = re.findall(r"silence_duration: ([\d.]+)",
                     _filter_log(path, af="silencedetect=n=-55dB:d=3", until=match_seconds))
    if sil:
        fail.append(f"dead silence during match ({', '.join(sil)}s)")
    return rep, fail


def check_content(a, b, winner, breaks):
    fail = []
    for code in (a, b):
        if code in EXCLUDED_CODES:
            fail.append(f"excluded flag {code}")
        if code not in teams.BY_CODE:
            fail.append(f"unknown team {code}")
    if winner not in (a, b):
        fail.append("winner is not one of the two teams")
    if min(breaks) < 1:
        fail.append("a team broke no rings (one-sided match)")
    return fail


def check_result(match):
    """The win rule (2026-12-22): first to sim.WIN_AT rings, so a match can't end level. Blocks the video if the physics or a
    later edit ever names a winner who didn't get there."""
    import sim
    if getattr(match, "n_balls", 2) != 2:
        return []
    if match.winner not in (0, 1):
        return ["no winner"]
    got = [sum(e.kind == "break" and e.ball == i for e in match.events) for i in (0, 1)]
    if got[match.winner] != sim.WIN_AT or got[1 - match.winner] >= sim.WIN_AT:
        return [f"{got[0]}-{got[1]} is not first to {sim.WIN_AT} rings"]
    return []


def check_caption(caption, a, b, recent_captions, name=None):
    """a/b = the two countries of a cup match; None for an Escape Royale heat.
    name: code -> display name (default teams.name; the club league passes keeper.name)."""
    name = name or teams.name
    fail = []
    tags = re.findall(r"#\w+", caption)
    if not 3 <= len(tags) <= 5:
        fail.append(f"{len(tags)} hashtags (want 3-5; TikTok only counts 5)")
    if len(set(t.lower() for t in tags)) != len(tags):
        fail.append("duplicate hashtag")
    low = caption.lower()
    for pat in BAIT:
        if re.search(pat, low):
            fail.append(f"engagement-bait phrase /{pat}/")
    first = caption.split("\n")[0]
    for pat in SPOILERS:
        if re.search(pat, low):
            fail.append(f"possible spoiler /{pat}/")
    if a and b and (name(a).lower() not in first.lower() or name(b).lower() not in first.lower()):
        fail.append("first line must name both teams (search keywords)")
    if not any(k in low for k in KEYWORDS):
        fail.append("no niche keyword in caption")
    if len(first) > 110:
        fail.append(f"first line {len(first)} chars - gets cut off before 'more'")
    if len(caption) > 2000:
        fail.append("caption too long")
    body = caption.rsplit("\n", 1)[0].strip()
    if any(body == c.rsplit("\n", 1)[0].strip() for c in recent_captions):
        fail.append("caption repeats a recent one")
    return fail


def check_royale(codes, winner, breaks):
    """Escape Royale heat: 16 distinct known countries incl. England, a real race."""
    fail = []
    for code in codes:
        if code in EXCLUDED_CODES:
            fail.append(f"excluded flag {code}")
        if code not in teams.BY_CODE:
            fail.append(f"unknown team {code}")
    if len(set(codes)) != len(codes):
        fail.append("a country appears twice")
    if "gb-eng" not in codes:
        fail.append("England missing (91% of viewers are in the UK)")
    if winner not in codes:
        fail.append("winner is not in the heat")
    if sorted(breaks)[-2] < 3:
        fail.append("runaway heat (runner-up broke fewer than 3 rings)")
    return fail
