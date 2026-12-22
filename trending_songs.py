"""Picks the song of a Marble Song video (marble_song.py) from TikTok's own music charts.

The charts (tiktok_sounds.charts) hold ~1,400 tracks TikTok licenses for posts made by apps. Many are background music nobody
knows, so every candidate is looked up in Deezer's public search (free, no key): how many people really play it, and whether it
is explicit. Popular + high on TikTok's charts wins; then the bot listens: enough clear notes for the marble, a route that
works, and words we can check. The song is attached on TikTok by Zernio, never put in the uploaded file.
"""
import os
import random
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import requests

import bounce_song
import marble_song as M
import tiktok_sounds as T

DEEZER = "https://api.deezer.com/search"
LAST_NOTE = 17.0                        # s; the video is this plus marble_gl.END_S
SECONDS = 20.0                          # of song needed
LIFT = 7.0                              # s: where the song should get bigger (the wall changes colour on that note)
FAME_FULL = 700_000                     # Deezer rank (0..1M) that counts as famous
MIN_FAME = 150_000                      # a "trending song" nobody plays outside TikTok's library is not one
MAX_SHARP = -1.6                        # the owner finds sharp highs painful
MAX_HF_PCT = 7.0                        # % of the energy above 2 kHz in the part we use
MIN_NOTES = 38
MAX_LISTEN = 10                         # songs downloaded per video at most
RECENT_GAP = 25
GENRES = re.compile(r"ELECTRO|HOUSE|DANCE|TRANCE|TECHNO|EDM|HIP|RAP|TRAP|POP|R&B|SOUL|ROCK|INDIE|ALTERNATIVE|LATIN|REGGA|AFRO|^ALL$", re.I)
TITLE_OFF = re.compile(r"lo-?fi|\bbgm\b|lounge|instrumental|background|ambient|meditat|motivation|spectacular|corporate|cinematic|"
                       r"karaoke|lullaby|\bcover\b|sound effect|nasheed|allah|rahmat|jesus|divine|prayer|\x22|"
                       r"\bbeats?\b|\bwins?\b|\bwinner|\bfollow\b|\bgift|\bsubscribe\b|eliminat", re.I)


def _key(s):
    """A title or name without versions, features and punctuation, for comparing the two catalogues."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)|\bfeat\b.*| - .*", "", s.lower()))


def _plain(s):
    return all(ord(c) < 0x250 for c in s)               # the title font has Latin letters only


def _version(name):
    m = re.search(r"slowed|sped ?up|speed up|reverb", name, re.I)
    return m.group(0).lower().replace("speed", "sped").replace(" ", "")[:4] if m else ""


def candidates(sounds, skip=(), now=None):
    now = now or datetime.now(timezone.utc)
    out = []
    for k, s in sounds.items():
        m, full = s.get("m"), f"{s['name']} {s['artist']}"
        if (m and k not in skip and _plain(full) and not T.TITLE_OFF.search(full) and not TITLE_OFF.search(full)
                and any(GENRES.search(g) for g in s.get("genres") or [])
                and (now - datetime.fromisoformat(s["seen"])).total_seconds() <= T.FRESH_DAYS * 86400
                and m["sharp"] <= MAX_SHARP and m["dur"] >= SECONDS + 0.5):
            out.append(s)
    return out


def fame(s, get=requests.get):
    """(Deezer rank 0..1M, explicit) of a song, (0, False) if Deezer does not know it, None if it could not be asked."""
    try:
        r = get(DEEZER, params={"q": f"{s['artist']} {re.sub(r'[(].*?[)]| - .*', '', s['name'])}", "limit": 8}, timeout=10).json()
    except (requests.RequestException, ValueError):
        return None
    if "error" in r:
        return None
    a = _key(s["artist"])
    hits = [t for t in r.get("data", []) if _key(t["title"]) == _key(s["name"]) and a
            and (_key(t["artist"]["name"]) in a or a in _key(t["artist"]["name"]))]
    if not hits:
        return 0, False
    same = [t for t in hits if _version(t["title"]) == _version(s["name"])] or hits
    return max(t.get("rank", 0) for t in same), any(t.get("explicit_lyrics") for t in hits)


def fames(songs, get=requests.get, pause=5.1, workers=20):
    """{id: (rank, explicit)}: Deezer allows 50 questions per 5 s."""
    out = {}
    for i in range(0, len(songs), 40):
        t0, part = time.monotonic(), songs[i:i + 40]
        with ThreadPoolExecutor(workers) as pool:
            out.update({s["id"]: v for s, v in zip(part, pool.map(lambda s: fame(s, get), part)) if v})
        if i + 40 < len(songs):
            time.sleep(max(0, pause - (time.monotonic() - t0)))
    return out


def ranked(songs, known, seed):
    """Best first. A little chance, so near-equal songs take turns."""
    rng, out = random.Random(f"song-{seed}"), []
    for s in sorted(songs, key=lambda s: s["id"]):
        rank, explicit = known.get(s["id"], (0, False))
        luck = rng.uniform(0, 0.25)
        if rank < MIN_FAME or explicit:
            continue
        home = bool(set(s["countries"]) & {"GB", "IE", "US", "CA", "AU"})
        out.append((1.2 * min(1, rank / FAME_FULL) + 0.6 * s.get("trend", 0) + 0.15 * home + luck, s))
    seen, best = set(), []
    for v, s in sorted(out, key=lambda x: -x[0]):
        if _key(s["name"]) not in seen:                  # one version of a song
            seen.add(_key(s["name"]))
            best.append((v, s))
    return best


def starts(m):
    """Start points (s) to try, best first: the song is already going, gets bigger at LIFT and stays full."""
    env = np.asarray(m["env"], float)
    need, c, out = int(np.ceil(SECONDS * 2)), int(LIFT * 2), []
    for s in range(0, len(env) - need + 1):
        w = env[s:s + need]
        out.append(((w[c:c + 12].mean() - w[2:c].mean()) + 0.5 * w[c:].mean() + 0.3 * w[:4].mean() - 1.5 * max(0, 0.35 - w.min()), s / 2))
    picked = []
    for _, s in sorted(out, reverse=True):
        if all(abs(s - p) >= 4 for p in picked):
            picked.append(s)
        if len(picked) == 3:
            break
    return picked


def bands(y):
    """% of the energy above 2 kHz."""
    p = np.abs(np.fft.rfft(y)) ** 2
    return float(100 * p[np.fft.rfftfreq(len(y), 1 / M.SR) > 2000].sum() / (p.sum() or 1))


def lift_note(y, times):
    """The note where the song gets bigger, between 5 and 11 s."""
    def rms(a, b):
        return np.sqrt(np.mean(y[int(a * M.SR):int(b * M.SR)] ** 2)) + 1e-6
    mid = [t for t, _, _ in times if 5 <= t <= 11] or [times[len(times) // 2][0]]
    return max(mid, key=lambda t: rms(t, t + 1.5) / rms(t - 1.5, t) - 0.03 * abs(t - LIFT))


def lay_out(y, seed):
    """{"times", "route", "lift"} for a piece of song starting at y[0], or a reason why not."""
    hf = bands(y[:int(SECONDS * M.SR)])
    if hf > MAX_HF_PCT:
        return f"too sharp ({hf:.1f}% above 2 kHz)"
    times = M.notes(y, LAST_NOTE)
    if len(times) < MIN_NOTES or times[0][0] > 1.2 or times[-1][0] < LAST_NOTE - 1.5:
        return f"only {len(times)} clear notes"
    try:
        times, route = M.plan(times, seed)
    except RuntimeError as e:
        return str(e)
    bad = M.problems(times, route)
    if bad or len(times) < MIN_NOTES:
        return (bad or [f"only {len(times)} playable notes"])[0]
    return {"times": times, "route": route, "lift": lift_note(y, times)}


def pick(seed, workdir, ffmpeg, st, sounds=None, known=None, listen=None, now=None, fetch=None):
    """{"id", "name", "title", "artist", "start", "file", "times", "route", "lift", "audio"}. Raises tiktok_sounds.NoSound."""
    recent = [p["sound"] for p in st["posts"].values()][-RECENT_GAP:]
    songs = candidates(sounds if sounds is not None else T.charts(), {*recent, *st["bad"]}, now)
    top = ranked(songs, known if known is not None else fames(songs), seed)
    print(f"[song] {len(songs)} chart songs, {len(top)} of them popular and clean")
    for v, s in top[:MAX_LISTEN]:
        name, raw = f"{s['artist']} - {s['name']}", os.path.join(workdir, f"song_{s['id']}.audio")
        try:
            r = (fetch or requests.get)(s["url"], timeout=25)
            r.raise_for_status()
            with open(raw, "wb") as fh:
                fh.write(r.content)
            y = M.decode(raw, ffmpeg)
        except Exception as e:  # noqa: BLE001 - a track that will not download or decode is skipped
            print(f"[song] skip {name}: {type(e).__name__}")
            continue
        why = "too short"
        for start in starts(s["m"]):
            part = y[int(start * M.SR):int((start + SECONDS) * M.SR)]
            got = lay_out(part, seed) if len(part) >= SECONDS * M.SR * 0.99 else "too short"
            if isinstance(got, str):
                why = got
                continue
            why = T.word_problem(*(listen or T.words)(_clip(raw, start, workdir, s["id"], ffmpeg)))
            if why:
                break                                    # the words are the song's, not this part's
            title = re.sub(r"\s*[(\[](?:feat|with|ft)\b.*?[)\]]", "", s["name"], flags=re.I).strip()
            print(f"[song] {name} from {start:.1f}s: {len(got['times'])} notes, score {v:.2f}")
            return {"id": s["id"], "name": name, "title": title, "artist": s["artist"], "start": start, "file": raw, "audio": part, **got}
        print(f"[song] skip {name}: {why}")
        if "words" in str(why) or "vocals" in str(why):
            st["bad"][s["id"]] = f"{name}: {why}"[:120]
    raise T.NoSound(f"none of {len(top)} popular songs worked")


def pick_own(seed, avoid=()):
    """The same, from the bot's own Creative Commons clips: for when no TikTok song can be attached."""
    pool = [r[1] for r in bounce_song.ranked_songs()]
    rng = random.Random(f"own-{seed}")
    rng.shuffle(pool)
    credits = bounce_song.song_credits()
    for f in sorted(pool, key=lambda f: f in set(avoid)):
        path = os.path.join(bounce_song.ROOT, "assets", "music", f)
        stereo = bounce_song.load_audio(path, bounce_song.PHONE_EQ)
        y = np.interp(np.arange(0, len(stereo) / bounce_song.SR, 1 / M.SR), np.arange(len(stereo)) / bounce_song.SR, stereo.mean(1))
        for start in (0.0, 4.0):
            part = y[int(start * M.SR):int((start + SECONDS) * M.SR)]
            got = lay_out(part, seed) if len(part) >= SECONDS * M.SR * 0.99 else "too short"
            if not isinstance(got, str):
                c = credits[f]
                return {"id": None, "name": f, "title": c["title"], "artist": c["artist"], "licence": c["licence"], "start": start, "file": path, **got}
    raise RuntimeError("none of the bot's own clips worked")


def _clip(raw, start, workdir, sid, ffmpeg):
    cut = os.path.join(workdir, f"song_{sid}.m4a")
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{SECONDS:.2f}", "-i", raw, "-vn", "-ac", "1",
                    "-ar", "16000", "-b:a", "48k", cut], check=True, capture_output=True, timeout=60)
    return cut
