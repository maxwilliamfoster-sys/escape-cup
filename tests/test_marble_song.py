"""Marble-song posts (marble_song.py, trending_songs.py) and their place in main.py, 2026-12-22."""
import os
import random
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
import marble_song as M  # noqa: E402
import publish  # noqa: E402
import quality  # noqa: E402
import tiktok_sounds as T  # noqa: E402
import tournament  # noqa: E402
import trending_songs as S  # noqa: E402
import zernio  # noqa: E402

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
SONG = {"id": "9", "name": "DJ - Lights", "title": "Lights", "artist": "DJ", "start": 12.0}


def beat(bpm=120, seconds=21):
    """A plain synthetic groove: a soft pitched hit on every beat and a quieter one between."""
    y, step = np.zeros(int(seconds * M.SR)), 30 / bpm
    x = np.arange(int(0.18 * M.SR)) / M.SR
    for i in range(int((seconds - 1) / step)):
        k = np.sin(2 * np.pi * (220 if i % 2 else 330) * x) * np.exp(-x * 22) * (0.5 if i % 2 else 1.0)
        a = int((0.3 + i * step) * M.SR)
        y[a:a + len(k)] += k
    return y * 0.5


def chart(sid, **kw):
    m = {"dur": 60, "sharp": -2.2, "env": [0.6] * 120, "loud": -12, **kw.pop("m", {})}
    return {"id": sid, "name": f"Song {sid}", "artist": f"Artist {sid}", "genres": ["ELECTRONIC"], "url": "u", "countries": ["DE"],
            "seen": NOW.isoformat(), "trend": 0.3, "m": m, **kw}


class PhysicsTests(unittest.TestCase):
    def test_every_note_is_hit_on_time_without_passing_through_a_chime(self):
        for seed in (1, 2):
            times, route = M.plan(M.notes(beat(), 17.0), seed)
            self.assertGreaterEqual(len(times), S.MIN_NOTES)
            self.assertEqual(M.problems(times, route), [])

    def test_the_song_and_the_taps_line_up_and_the_taps_stay_soft(self):
        times = [(1.0, 1.0, 60), (2.0, 0.5, 90)]
        song = np.random.default_rng(1).normal(0, 0.1, (44100 * 4, 2))
        both, taps = M.soundtrack(song, times, 4.0)
        self.assertEqual(both.shape, taps.shape)
        self.assertLessEqual(np.abs(both).max(), 0.951)
        self.assertEqual(np.abs(taps[:44000]).max(), 0)              # silent before the first note
        self.assertGreater(np.abs(taps[44100:46000]).max(), 0)
        p = np.abs(np.fft.rfft(taps[:, 0])) ** 2
        self.assertLess(p[np.fft.rfftfreq(len(taps), 1 / 44100) > 2000].sum() / p.sum(), 0.02)


class SongChoiceTests(unittest.TestCase):
    def test_only_modern_chart_songs_with_plain_titles_that_are_not_sharp(self):
        sounds = {s["id"]: s for s in (
            chart("1"), chart("2", name="Lofi Study Lounge"), chart("3", genres=["CLASSICAL"]), chart("4", m={"sharp": -1.0}),
            chart("5", m={"dur": 15}), chart("6", seen="2026-12-01T00:00:00+00:00"), chart("7", name="\u590f"), chart("8", name="Beat It"),
            chart("10"))}
        self.assertEqual([s["id"] for s in S.candidates(sounds, skip={"10"}, now=NOW)], ["1"])

    def test_popular_beats_unknown_and_explicit_songs_are_out(self):
        songs = [chart(i) for i in "1234"]
        known = {"1": (200_000, False), "2": (900_000, False), "3": (900_000, True), "4": (5_000, False)}
        for seed in range(6):
            self.assertEqual([s["id"] for _, s in S.ranked(songs, known, seed)], ["2", "1"])

    def test_deezer_answers(self):
        def get(data):
            return lambda *a, **k: mock.Mock(json=lambda: data)
        hit = {"title": "Song 1", "artist": {"name": "Artist 1"}, "rank": 7, "explicit_lyrics": True}
        self.assertEqual(S.fame(chart("1"), get({"data": [hit]})), (7, True))
        self.assertEqual(S.fame(chart("2"), get({"data": [hit]})), (0, False))
        self.assertIsNone(S.fame(chart("1"), get({"error": {"code": 4}})))

    def pick(self, listen, st):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(M, "decode", return_value=np.tile(beat(), 3)), \
                mock.patch.object(S, "_clip", return_value="x"):
            return S.pick(1, d, "ffmpeg", st, sounds={"1": chart("1")}, known={"1": (800_000, False)}, listen=listen, now=NOW,
                          fetch=lambda *a, **k: mock.Mock(content=b"x"))

    def test_pick_checks_the_words_and_never_repeats_a_recent_song(self):
        with mock.patch.object(T, "word_problem", return_value=None):
            song = self.pick(lambda f: ("", "en"), {"posts": {}, "bad": {}})
            self.assertEqual((song["id"], M.problems(song["times"], song["route"])), ("1", []))
            with self.assertRaises(T.NoSound):
                self.pick(lambda f: ("", "en"), {"posts": {"z:1": {"sound": "1"}}, "bad": {}})
        with mock.patch.object(T, "word_problem", return_value="bad words"), self.assertRaises(T.NoSound):
            self.pick(lambda f: ("", "en"), {"posts": {}, "bad": {}})


class SeriesTests(unittest.TestCase):
    def on(self, homerun):
        for name, v in (("song_on", True), ("bounce_on", True), ("homerun_on", homerun)):
            p = mock.patch.object(main, name, return_value=v)
            p.start()
            self.addCleanup(p.stop)

    def sequence(self, first, n=8):
        log, seq = [first], []
        for _ in range(n):
            seq.append(main.next_series({"log": log}))
            log.append({"edition": 1} if seq[-1] == "cup" else {"series": seq[-1]})
        return seq

    def test_it_takes_the_bounce_song_slot(self):
        self.on(True)
        self.assertEqual(self.sequence({"edition": 1}, 4), ["homerun", "song", "homerun", "cup"])
        self.assertEqual(self.sequence({"series": "bounce"}, 4), ["homerun", "cup", "homerun", "song"])

    def test_without_the_home_run_it_alternates_with_the_cup(self):
        self.on(False)
        self.assertEqual(self.sequence({"series": "bounce"}, 3), ["cup", "song", "cup"])

    def test_the_live_switch_is_on_and_bounce_is_off(self):
        self.assertTrue(main.song_on())
        self.assertFalse(main.bounce_on())

    def test_the_bracket_ignores_its_posts(self):
        e = {"series": "song", "n": 1, "a": "gb-sct", "song": "x", "notes": 50, "edition": 1, "winner": "gb-sct"}
        self.assertEqual({**tournament.rebuild([e]), "log": []}, tournament.rebuild([]))
        self.assertEqual(main.seed_key(e), "song-1")
        self.assertIn("Scotland", main.label(e))

    def test_countries_home_nations_every_other_video_and_no_quick_repeats(self):
        done = []
        for _ in range(16):
            done.append({"a": main.song_country(done)})
        codes = [e["a"] for e in done]
        self.assertEqual(codes[:8:2], list(main.SONG_HOME))
        self.assertEqual(len(set(codes[1:9:2])), 4)
        self.assertFalse(set(codes[1::2]) & set(main.SONG_HOME))


class CaptionTests(unittest.TestCase):
    def test_every_wording_passes_our_own_caption_rules(self):
        for own in (False, True):
            song = {**SONG, "id": None, "licence": "CC BY 3.0"} if own else SONG
            for code in (*main.SONG_HOME, *sorted(main.teams.BIG_FANBASES)):
                for k in range(12):
                    c = main.make_song_caption(song, code, 52, random.Random(k))
                    self.assertEqual(quality.check_caption(c, None, None, []), [], c)

    def test_our_own_music_is_credited(self):
        c = main.make_song_caption({**SONG, "id": None, "licence": "CC BY 3.0"}, "ie", 50, random.Random(1))
        self.assertIn('Music: "Lights" by DJ on SoundCloud, CC BY 3.0', c)


class PostingTests(unittest.TestCase):
    def test_the_upload_has_only_the_taps_and_the_songs_own_start(self):
        settings = T.settings(SONG, 19.0, 100)
        with mock.patch.object(zernio, "on", return_value=True), mock.patch.object(T, "load_state", return_value={"posts": {}, "bad": {}}), \
                mock.patch.object(T, "save_state"), mock.patch.object(publish.upload_gate, "require"), \
                mock.patch.object(zernio, "target_account", return_value="acc"), \
                mock.patch.object(T, "marbles_copy", return_value="taps.mp4") as copy, mock.patch.object(T, "prepare") as prepare, \
                mock.patch.object(zernio, "upload", return_value="https://x/v.mp4") as up, \
                mock.patch.object(zernio, "schedule", return_value="z:1") as s:
            got = publish.schedule_with_sound("v.mp4", 1, "caption", NOW, ".", "ffmpeg", song=(settings, {"id": "9", "name": "DJ - Lights"}))
        self.assertEqual(got, {"id": "z:1", "sound": "DJ - Lights"})
        prepare.assert_not_called()
        copy.assert_called_once()
        up.assert_called_once_with("taps.mp4")
        self.assertEqual(s.call_args[0][4]["musicSoundInfo"]["musicSoundStart"], 12000)

    def test_no_song_is_picked_when_none_can_be_attached(self):
        with mock.patch.object(zernio, "on", return_value=False):
            self.assertFalse(publish.can_attach())
        with mock.patch.object(zernio, "on", return_value=True), mock.patch.object(T, "load_state", return_value={"posts": {}, "bad": {}}), \
                mock.patch.object(T, "switched_off", return_value=None), \
                mock.patch.object(zernio, "target_account", side_effect=zernio.NoAccess("401")):
            self.assertFalse(publish.can_attach())


if __name__ == "__main__":
    unittest.main()
