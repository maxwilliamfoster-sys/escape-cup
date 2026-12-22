"""TikTok sounds on the match videos: which sounds fit, and that a problem never costs a slot, a double post or the bracket."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import main  # noqa: E402
import publish  # noqa: E402
import tiktok_sounds as ts  # noqa: E402
import zernio  # noqa: E402

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
with open(ts.REFERENCE, encoding="utf-8") as fh:
    REF = json.load(fh)
CAPTION = 'Scotland v Ghana\nRound of 16\nMusic: "Horizon" by Archie on SoundCloud, CC BY 4.0\n#marblerace'


def sound(sid="1", name="Lights", genres=("ELECTRONIC",), env=None, seen=NOW, **m):
    base = {k: REF[k]["mid"] for k in ts.FEATURES}
    base.update(P=60 / 124, R=0.2, dur=60.0, loud=-9.0, env=env or [0.6] * 120)
    base.update(m)
    return {"id": sid, "name": name, "artist": "DJ", "genres": list(genres), "seen": seen.isoformat(), "url": "u", "m": base}


def fits(s, **kw):
    return bool(ts.ranked({s["id"]: s}, 25, 18, REF, now=NOW, **kw))


class Fit(unittest.TestCase):
    def test_a_track_like_the_approved_beds_fits(self):
        self.assertTrue(fits(sound()))

    def test_what_is_kept_out(self):
        for why, s in {"rap": sound(genres=("HIP_HOP/RAP",)), "genre unknown": sound(genres=("ALL",)), "slow": sound(P=60 / 100),
                       "no steady beat": sound(R=0.05), "sharp": sound(sharp=-1.4), "too short": sound(dur=20.0),
                       "off the charts": sound(seen=NOW - timedelta(days=4)), "a different kind of music": sound(busy=0.4),
                       "horror": sound(name="Horror Chase"), "prayer": sound(name="Worship Medley"), "unmeasured": {**sound(), "m": None}}.items():
            with self.subTest(why):
                self.assertFalse(fits(s))
        self.assertFalse(fits(sound(), skip={"1"}))

    def test_the_higher_charting_sound_wins_but_only_if_it_fits(self):
        S = {"1": {**sound("1"), "trend": 0.1}, "2": {**sound("2"), "trend": 0.9}, "3": {**sound("3", sharp=-1.0), "trend": 1.0}}
        self.assertEqual([x[2]["id"] for x in ts.ranked(S, 25, 18, REF, now=NOW)], ["2", "1"])

    def test_the_part_that_plays_lifts_at_the_last_ring(self):
        env = [0.3] * 60 + [1.0] * 60                    # the lift is 30 s into the sound
        start, _ = ts.best_start({"env": env}, 25, 18)
        self.assertAlmostEqual(start + 18, 30, delta=1)

    def test_playful_songs_come_first_and_gloomy_or_unknown_ones_never(self):
        def song(i, name="Sunny Side", **kw):
            return {**sound(i, name, genres=("POP",), **kw), "countries": ["GB"], "trend": 0.2}
        S = {s["id"]: s for s in (song("1"), song("2", "Rainy Grey"), song("3", "Party Time - Slowed"), song("4", "Mystery Tune"), song("5", "Big Swear"),
                                  song("6", "Tiny Band"), song("7", "Too Slow", P=60 / 80), song("8", "Bouncy Castle"))}
        known = {i: (600_000, i == "5") for i in S}
        known["6"] = (1000, False)
        got = ts.playful(S, 20, 14, now=NOW, known=known, mood=lambda songs: {"1": 8, "2": 3, "8": 10})
        self.assertEqual([x[2]["id"] for x in got], ["8", "1"])
        self.assertNotIn("3", [x[2]["id"] for x in ts.playful(S, 20, 14, now=NOW, known=known, mood=lambda s: {})])

    def test_mood_scores_survive_a_bad_answer(self):
        songs = [{"id": "a", "name": "A", "artist": "x"}, {"id": "b", "name": "B", "artist": "y"}]

        def reply(text):
            return mock.patch.object(ts.requests, "post", return_value=mock.Mock(json=lambda: {"choices": [{"message": {"content": text}}]}))
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test"}):
            with reply('{"songs": {"1": ["funky", 9], "2": ["unknown", null], "7": ["x", 5]}}'):
                self.assertEqual(ts.moods(songs), {"a": 9})
            for bad in ("sorry", "{}", '{"songs": {"1": 4}}', '{"songs": []}'):
                with reply(bad):
                    self.assertEqual(ts.moods(songs), {}, bad)
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            self.assertEqual(ts.moods(songs), {})

    def test_words(self):
        self.assertIsNone(ts.word_problem("dance with me tonight and never let go of it", "english"))
        self.assertIn("banned", ts.word_problem("shoot them", "english"))
        self.assertIn("cannot be checked", ts.word_problem("uno dos tres cuatro cinco seis siete", "spanish"))

    def test_the_sound_stays_under_the_marbles(self):
        self.assertEqual(ts.volume(-18, -10), 28)               # -11 dB: 3 under the toy sounds
        self.assertEqual(ts.volume(-18, -40), ts.VOLUME[1])
        self.assertEqual(ts.volume(-40, -5), ts.VOLUME[0])
        s = ts.settings({"id": "9", "start": 12.0}, 25.5, 16)
        self.assertEqual(s["videoOriginalSoundVolume"], 100)     # TikTok's default of 0 would mute the marbles
        self.assertEqual((s["musicSoundInfo"]["musicSoundStart"], s["musicSoundInfo"]["musicSoundEnd"]), (12000, 37500))


class Posting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = os.path.join(tmp.name, "sound_state.json")
        for p in (mock.patch.object(ts, "STATE", self.state), mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k"}),
                  mock.patch.object(publish.upload_gate, "require"), mock.patch.object(zernio, "target_account", return_value="acc"),
                  mock.patch.object(ts, "prepare", return_value=("copy.mp4", ts.settings({"id": "9", "start": 1.0}, 25, 16), {"id": "9", "name": "DJ - Lights"})),
                  mock.patch.object(zernio, "upload", return_value="https://x/v.mp4")):
            p.start()
            self.addCleanup(p.stop)

    def go(self):
        return publish.schedule_with_sound("v.mp4", 1, CAPTION, NOW, ".", "ffmpeg")

    def test_a_match_is_scheduled_with_its_sound_and_without_the_old_credit(self):
        with mock.patch.object(zernio, "schedule", return_value="z:1") as s:
            self.assertEqual(self.go(), {"id": "z:1", "sound": "DJ - Lights"})
        self.assertEqual(s.call_args.args[2], "Scotland v Ghana\nRound of 16\n#marblerace")
        self.assertEqual(ts.load_state()["posts"]["z:1"]["sound"], "9")

    def test_every_problem_before_posting_falls_back_to_buffer(self):
        for target, name, err in ((ts, "prepare", ts.NoSound("none")), (zernio, "upload", zernio.ZernioError("x")),
                                  (zernio, "target_account", zernio.NoAccess("401")), (publish.upload_gate, "require", RuntimeError("blocked"))):
            with self.subTest(name), mock.patch.object(target, name, side_effect=err), mock.patch.object(zernio, "schedule") as s:
                self.assertIsNone(self.go())
                s.assert_not_called()
        with mock.patch.object(zernio, "target_account", return_value=None):
            self.assertIsNone(self.go())
        with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": ""}):
            self.assertIsNone(self.go())

    def test_a_lost_answer_never_posts_the_match_twice(self):
        waiting = [{"id": "z:7", "dueAt": "2026-12-22T12:30:00Z", "text": publish.bare(CAPTION)}]
        with mock.patch.object(zernio, "schedule", side_effect=zernio.Unsure("timeout")):
            with mock.patch.object(zernio, "pending_posts", return_value=waiting):
                self.assertEqual(self.go()["id"], "z:7")
            with mock.patch.object(zernio, "pending_posts", return_value=[]):
                self.assertIsNone(self.go())
            with mock.patch.object(zernio, "pending_posts", side_effect=zernio.Unsure("down")), self.assertRaises(publish.PublishError):
                self.go()

    def test_two_failures_in_three_turn_sounds_off_and_ban_those_sounds(self):
        ts.save_state({"posts": {f"z:{i}": {"sound": str(i), "name": "n"} for i in range(3)}, "bad": {}})
        for i, st in enumerate(("sent", "error", "error")):
            ts.note_result(f"z:{i}", st, "refused")
        self.assertEqual(set(ts.load_state()["bad"]), {"1", "2"})
        with mock.patch.object(zernio, "schedule") as s:
            self.assertIsNone(self.go())
            s.assert_not_called()


class Bracket(unittest.TestCase):
    """main.reconcile is unchanged; it only sees publish's answers, so those must be right for sound posts."""

    def status(self, pid="z:1", **get):
        with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k"}), mock.patch.object(zernio, "call", **get), mock.patch.object(ts, "note_result"):
            return main._buffer_status(pid, set())[0]

    def test_statuses(self):
        for word, want in {"published": "sent", "failed": "error", "scheduled": "scheduled", "publishing": "sending"}.items():
            self.assertEqual(self.status(return_value={"post": {"_id": "1", "status": word, "platforms": [{"platform": "tiktok"}]}}), want)
        self.assertEqual(self.status(side_effect=zernio.ZernioError("GET /posts/1 -> 404 not found")), "missing")

    def test_an_outage_or_a_lost_key_never_rewinds_the_bracket(self):
        with self.assertRaises(publish.PublishError):
            self.status(side_effect=zernio.Unsure("GET /posts/1: ConnectionError"))
        self.assertEqual(self.status(side_effect=zernio.NoAccess("401")), "scheduled")

    def test_both_queues_hold_slots(self):
        with mock.patch.object(publish, "buffer_pending", return_value=[{"id": "b"}]), mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k"}), \
                mock.patch.object(zernio, "pending_posts", return_value=[{"id": "z:1"}]):
            self.assertEqual([p["id"] for p in publish.pending_posts("o", "c")], ["b", "z:1"])

    def test_only_our_waiting_posts_are_read(self):
        def post(i, user, status="scheduled"):
            return {"_id": i, "status": status, "scheduledFor": "2026-12-22T14:30:00Z", "platforms": [{"platform": "tiktok", "accountId": {"username": user}}]}
        posts = [post("1", "5LMVILL"), post("2", "someone.else"), post("3", "5lmvill", "published")]
        with mock.patch.object(zernio, "call", return_value={"posts": posts}):
            self.assertEqual([p["id"] for p in zernio.pending_posts()], ["z:1"])

    def test_the_bounce_song_keeps_its_own_song(self):
        self.assertNotIn(main.bounce_song.SERIES, ts.SERIES)
        self.assertIn(main.homerun.SERIES, ts.SERIES)


if __name__ == "__main__":
    unittest.main()
