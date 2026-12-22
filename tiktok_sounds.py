"""Real TikTok sounds under the match videos, chosen to sound like the house beds Max approved (Max, Dec 2026).

TikTok's Commercial Music Library charts are the only sounds an app may attach (Zernio's musicSoundInfo). Space Edits reads
and measures those charts every day and publishes the result in its public repo, so this bot only has to choose.

What makes a sound fit a match:
  1. a house/electronic track with a steady 112-136 beat, no advert, horror, battle, holiday or prayer titles
  2. it measures like assets/music, the beds Max approved (likeness to assets/sound_reference.json)
  3. nothing sharp in it: TikTok plays it as it is, without this bot's low-pass filter
  4. the part that plays lifts when only the last ring is left
  5. Whisper hears no rude words in that part, and no vocals it cannot check
The marbles stay on top: the uploaded video keeps its marble sounds, and the TikTok sound is turned down underneath them.
TikTok adds the sound at posting time; it is never in the uploaded file. Any problem at all: the video keeps its own music.

The bounce-song videos never get one: their song restarting on every bounce is the whole idea.
Off switch: TIKTOK_SOUNDS=0, or removing ZERNIO_API_KEY.
"""
import json
import math
import os
import random
import re
import subprocess
from datetime import datetime, timezone

import numpy as np
import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
CHARTS = "https://raw.githubusercontent.com/maxwilliamfoster-sys/space-edits/main/library/tiktok_sounds.json"
REFERENCE = os.path.join(ROOT, "assets", "sound_reference.json")   # Space's make_reference() over assets/music, 22 Dec 2026
STATE = os.path.join(ROOT, "sound_state.json")      # {"posts": {post id: {sound, name, result}}, "bad": {sound id: why}} (committed)
SERIES = (None, "homerun")          # cup matches and the home nation run
FRESH_DAYS = 3                      # TikTok only takes sounds that chart now
RECENT_GAP = 20                     # posts before a sound may come back
MAX_CHECKS = 6
MAX_LIKENESS = 1.1                  # 36 of 1,322 measured chart sounds pass everything (22 Dec 2026)
MAX_SHARP = -1.7                    # the beds sit around -2.2; above this come hissy hats and harsh synths
BPM = (112, 136)
STEADY = 0.1
TREND_W = 0.6                       # of the sounds that fit, the ones highest on the charts now win (Space's trend(), 0..1)
UNDER_DB = -8.0                     # the sound's level against the marbles (audio.MUSIC_DB is -7 for the filtered beds)
VOLUME = (8, 60)                    # TikTok's 0-100 slider, taken as a plain multiplier
FEATURES = {"bright": 1.0, "bass": 0.5, "sharp": 1.0, "busy": 1.5, "punch": 1.0, "move": 0.5}
HOUSE = re.compile(r"ELECTRO|HOUSE|DANCE|TRANCE|TECHNO|EDM", re.I)
TITLE_OFF = re.compile(r"horror|suspen[sc]e|scary|haunt|creepy|military|soldier|\bwar\b|battle|\bnews\b|crime|psalm|hymn|worship|gospel|"
                       r"\bgod\b|\blord\b|jesus|christ|allah|islam|quran|ramadan|\beid\b|christmas|xmas|santa|jingle|\bnatal\b|halloween|"
                       r"death|suicid|murder|\bkill|\bgun|drug|\bsex|fuck|bitch|nigg|\bsh[!i]t|\*\*|phonk|montagem", re.I)
BANNED = re.compile(r"\b(perc\w*|xan\w*|molly|coke|crack|weed|codeine|glock|shoot\w*|kill\w*|gun\w*|suicid\w*|nigg\w*|bitch\w*|hoes?|"
                    r"fuck\w*|pussy|dick|sex\w*|shit\w*|cocaine|smoke|slut|naked)\b", re.I)
GROQ_STT = "https://api.groq.com/openai/v1/audio/transcriptions"


class NoSound(RuntimeError):
    """No TikTok sound for this video: it keeps its own music."""


# ---------------------------------------------------------------- memory --

def load_state():
    try:
        with open(STATE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"posts": {}, "bad": {}}


def save_state(st):
    st["posts"] = dict(list(st["posts"].items())[-60:])
    with open(STATE, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, ensure_ascii=False)


def note_result(post_id, status, error=""):
    """Remember how a sound post ended (publish.get_post calls this). A refused sound is never used again."""
    st = load_state()
    p = st["posts"].get(post_id)
    if not p or p.get("result") or status not in ("sent", "error"):
        return
    p["result"] = status
    if status == "error":
        st["bad"][p["sound"]] = str(error)[:120]
    save_state(st)


def switched_off(st):
    """Why sounds are off, or None. Two failures in the last three finished sound posts turn them off."""
    if os.environ.get("TIKTOK_SOUNDS") == "0":
        return "TIKTOK_SOUNDS=0"
    ended = [p["result"] for p in st["posts"].values() if p.get("result")][-3:]
    if ended.count("error") >= 2:
        return "2 of the last 3 sound posts failed (clear sound_state.json to try again)"
    return None


# ---------------------------------------------------------------- choice --

def charts():
    r = requests.get(CHARTS, timeout=40)
    r.raise_for_status()
    return r.json()["sounds"]


def likeness(m, ref):
    d = [w * ((m[k] - ref[k]["mid"]) / ref[k]["spread"]) ** 2 for k, w in FEATURES.items()]
    return math.sqrt(sum(d) / sum(FEATURES.values()))


def best_start(m, length, last_ring):
    """(start s, how well it lifts when the last ring is left), or None if the sound is too short."""
    env = np.asarray(m["env"], float)                    # loudness per half second, 0..1
    need, c = math.ceil(length * 2), int(last_ring * 2)
    best = None
    for s in range(0, len(env) - need + 1):
        w = env[s:s + need]
        before, after = w[max(0, c - 12):c + 1].mean(), w[c:c + 12].mean()
        v = (after - before) + 0.3 * after + 0.3 * w[:4].mean() - 0.5 * w.std()       # already going at the start, no holes
        if best is None or v > best[1]:
            best = (s / 2, float(v))
    return best


def ranked(sounds, length, last_ring, ref, skip=(), now=None):
    """[(score, start, sound)] best first."""
    now, out = now or datetime.now(timezone.utc), []
    for k, s in sounds.items():
        m = s.get("m")
        if (not m or k in skip or TITLE_OFF.search(f"{s['name']} {s['artist']}")
                or not any(HOUSE.search(g) for g in s.get("genres") or [])
                or (now - datetime.fromisoformat(s["seen"])).total_seconds() > FRESH_DAYS * 86400
                or m["sharp"] > MAX_SHARP or m["R"] < STEADY or not BPM[0] <= 60 / m["P"] <= BPM[1] or m["dur"] < length + 0.5):
            continue
        far, at = likeness(m, ref), best_start(m, length, last_ring)
        if far > MAX_LIKENESS or at is None:
            continue
        out.append((-far + at[1] + TREND_W * s.get("trend", 0), at[0], s))
    return sorted(out, key=lambda x: (-x[0], x[2]["id"]))


def words(path):
    """(text, language) heard by Groq Whisper; NoSound when it cannot listen, so an unchecked sound is never used."""
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise NoSound("no GROQ_API_KEY, so the words cannot be checked")
    try:
        with open(path, "rb") as fh:
            r = requests.post(GROQ_STT, headers={"Authorization": f"Bearer {key}"}, files={"file": ("s.m4a", fh)}, timeout=90,
                              data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json", "temperature": "0"})
    except requests.RequestException as e:
        raise NoSound(f"Whisper: {type(e).__name__}") from None
    if not r.ok:
        raise NoSound(f"Whisper HTTP {r.status_code}")
    j = r.json()
    return j.get("text", ""), j.get("language", "")


def word_problem(text, language):
    bad = BANNED.findall(text) + re.findall(r"\w*\*{2,}\w*", text)
    if bad:
        return f"banned words {bad[:3]}"
    if len(re.findall(r"\w+", text)) > 6 and (language or "").lower() not in ("english", "en"):
        return f"vocals in {language or 'an unknown language'} cannot be checked"
    return None


def pick(length, last_ring, seed, workdir, ffmpeg, st, sounds=None, listen=None, now=None):
    """{"id", "name", "start", "loud", "file"} of the best sound that passes the word check. Raises NoSound."""
    with open(REFERENCE, encoding="utf-8") as fh:
        ref = json.load(fh)
    recent = [p["sound"] for p in st["posts"].values()][-RECENT_GAP:]
    top = ranked(sounds if sounds is not None else charts(), length, last_ring, ref, {*recent, *st["bad"]}, now)
    print(f"[sound] {len(top)} chart sounds fit this match")
    rng = random.Random(f"sound-{seed}")                 # near-equal fits take turns
    top = sorted(top[:MAX_CHECKS], key=lambda x: -(x[0] + rng.uniform(0, 0.25)))
    for _, start, s in top:
        name, cut = f"{s['artist']} - {s['name']}", os.path.join(workdir, f"sound_{s['id']}.m4a")
        raw = os.path.join(workdir, f"sound_{s['id']}.audio")
        try:
            r = requests.get(s["url"], timeout=25)
            r.raise_for_status()
            with open(raw, "wb") as fh:
                fh.write(r.content)
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", raw, "-vn",
                            "-ac", "1", "-ar", "16000", "-b:a", "48k", cut], check=True, capture_output=True, timeout=60)
        except (requests.RequestException, subprocess.SubprocessError, OSError) as e:
            print(f"[sound] skip {name}: {type(e).__name__}")
            continue
        why = word_problem(*(listen or words)(cut))
        if why:
            print(f"[sound] skip {name}: {why}")
            st["bad"][s["id"]] = f"{name}: {why}"[:120]
            continue
        print(f"[sound] {name} from {start:.1f}s")
        return {"id": s["id"], "name": name, "start": start, "loud": s["m"]["loud"], "file": raw}
    raise NoSound(f"none of {len(top)} fitting sounds passed the checks")


# ------------------------------------------------------------- the video --

def write_marbles(path, write_wav, match, total_s, win_t, normalize):
    """Called by the renderer: keep a marbles-only soundtrack and the match's timing beside the video."""
    wav = path + ".marbles.wav"
    write_wav(wav)
    done = normalize(wav)
    if done != wav:
        os.replace(done, wav)
    breaks = sorted(e.t for e in match.events if e.kind == "break")
    with open(path + ".sound.json", "w", encoding="utf-8") as fh:
        json.dump({"length": total_s, "win": win_t, "last_ring": breaks[-2] if len(breaks) > 1 else win_t}, fh)


def loudness_db(wav, seconds, ffmpeg):
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", wav, "-t", f"{seconds:.2f}", "-ac", "1", "-f", "f32le", "-"],
                         capture_output=True, check=True, timeout=60).stdout
    x = np.frombuffer(raw, np.float32).astype(np.float64)
    return float(20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9))


def volume(marbles_db, sound_db):
    """TikTok's 0-100 volume that puts the sound UNDER_DB below the marbles."""
    return int(round(min(VOLUME[1], max(VOLUME[0], 100 * 10 ** ((marbles_db + UNDER_DB - sound_db) / 20)))))


def marbles_copy(video, out, ffmpeg):
    """The same approved pictures with only the marble sounds: what gets uploaded."""
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", video, "-i", video + ".marbles.wav", "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out],
                   check=True, capture_output=True, timeout=180)
    return out


def settings(sound, length, vol):
    ms = int(round(sound["start"] * 1000))
    return {"musicSoundInfo": {"musicSoundId": sound["id"], "musicSoundVolume": vol, "musicSoundStart": ms,
                               "musicSoundEnd": ms + int(round(length * 1000))}, "videoOriginalSoundVolume": 100}


def prepare(video, seed, workdir, ffmpeg, st, **kw):
    """(marbles-only copy, tiktokSettings, sound) for a finished match video. Raises NoSound or an ffmpeg/network error."""
    if not os.path.exists(video + ".sound.json"):
        raise NoSound("the renderer left no marbles-only soundtrack")
    with open(video + ".sound.json", encoding="utf-8") as fh:
        t = json.load(fh)
    sound = pick(t["length"], t["last_ring"], seed, workdir, ffmpeg, st, **kw)
    vol = volume(loudness_db(video + ".marbles.wav", t["win"], ffmpeg), sound["loud"])
    out = marbles_copy(video, os.path.join(workdir, "marbles_" + os.path.basename(video)), ffmpeg)
    return out, settings(sound, t["length"], vol), sound
