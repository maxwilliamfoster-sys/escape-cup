"""Bounce-song posts (bounce_song.py) alternating with the cup in main.py, 2026-12-11."""
import os
import random
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bounce_song as B  # noqa: E402
import main  # noqa: E402
import quality  # noqa: E402
import tournament  # noqa: E402


class BounceAlternationTests(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(main, "bounce_on", return_value=True),
                        mock.patch.object(main, "song_on", return_value=False),       # it wins over bounce: test_marble_song.py
                        mock.patch.object(main, "homerun_on", return_value=False),    # with it on: test_homerun.py
                        mock.patch.object(main, "league_on", return_value=True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_bounce_alternates_with_cup_and_wins_over_league(self):
        self.assertEqual(main.next_series({"log": [{"edition": 1}]}), "bounce")
        self.assertEqual(main.next_series({"log": [{"edition": 1}, {"series": "bounce"}]}), "cup")
        # a league entry left over from before the switch: the next post is bounce, not cup
        self.assertEqual(main.next_series({"log": [{"series": "league"}]}), "bounce")
        with mock.patch.object(main, "bounce_on", return_value=False):
            self.assertEqual(main.next_series({"log": [{"edition": 1}]}), "league")

    def test_cup_arms_alternate_per_cup_post(self):
        log, arms = [{"series": "league"}], []
        for _ in range(8):
            if main.next_series({"log": log}) == "cup":
                arms.append(main._cup_parity({"log": log}))
                log.append({"edition": 1})
            else:
                log.append({"series": "bounce", "n": 1})
        self.assertEqual(arms, [0, 1, 0, 1])

    def test_seed_key_and_label(self):
        e = {"series": "bounce", "n": 4, "song": "x.mp3"}
        self.assertEqual(main.seed_key(e), "bounce-4")
        self.assertIn("Bounce Song 4", main.label(e))


class BounceLogTests(unittest.TestCase):
    def test_bracket_replay_ignores_bounce_entries(self):
        state = tournament.new_edition(1)
        r, m = tournament.next_match(state)
        match = state["rounds"][r][m]
        e = {"edition": 1, "r": r, "m": m, "a": match["a"], "b": match["b"], "winner": match["a"], "seed": 5}
        bounce = {"edition": 1, "series": "bounce", "n": 1, "winner": "ball", "seed": 1001}
        rebuilt = tournament.rebuild([bounce, e, bounce])
        self.assertEqual(rebuilt["rounds"][r][m]["winner"], match["a"])


class BounceCaptionTests(unittest.TestCase):
    SONG = {"title": "Autumn", "artist": "Imperss", "licence": "CC BY 4.0"}

    def test_every_caption_variant_passes_the_caption_rules(self):
        for k in range(40):
            cap = main.make_bounce_caption(self.SONG, 17, random.Random(k))
            self.assertEqual(quality.check_caption(cap, None, None, []), [], cap)
            self.assertIn('Music: "Autumn" by Imperss on SoundCloud, CC BY 4.0', cap)

    def test_recently_used_heads_are_skipped(self):
        # 2026-12-18: seeded re-rolls kept re-picking used heads; the gate blocked 4 runs in a row
        heads = [h.format(T="Autumn") for h in main.BOUNCE_HEADS]
        fresh = heads[-1]
        for k in range(30):
            cap = main.make_bounce_caption(self.SONG, 17, random.Random(k), heads[:-1])
            self.assertEqual(cap.split("\n")[0], fresh)
        # everything used: still returns a caption (the gate then decides)
        self.assertIn(main.make_bounce_caption(self.SONG, 17, random.Random(1), heads).split("\n")[0], heads)

    def test_heads_have_no_spoiler_or_bait_words(self):
        for h in main.BOUNCE_HEADS + main.BOUNCE_SECONDS + main.BOUNCE_TEASES:
            low = h.lower()
            for pat in quality.SPOILERS + quality.BAIT:
                self.assertNotRegex(low, pat, h)


class BounceStoryTests(unittest.TestCase):
    def test_pick_seed_skips_excluded_and_tells_the_story(self):
        first = B.pick_seed(1, 300)
        self.assertTrue(B.story_ok(first))
        second = B.pick_seed(1, 300, exclude=[first.seed])
        self.assertNotEqual(first.seed, second.seed)
        self.assertTrue(B.story_ok(second))


if __name__ == "__main__":
    unittest.main()
