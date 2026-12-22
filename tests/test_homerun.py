"""Home nation run (homerun.py), built OFF 2026-12-13 for the planned test escape-home-run."""
import os
import random
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cairo  # noqa: E402

import homerun as HR  # noqa: E402
import main  # noqa: E402
import quality  # noqa: E402
import render  # noqa: E402
import teams  # noqa: E402
import tournament  # noqa: E402


def played(run, opp, winner):
    return {"edition": 1, "series": "homerun", "run": run, "match": 0, "a": HR.nation(run), "b": opp,
            "winner": winner, "seed": 1}


class PositionTests(unittest.TestCase):
    def test_opponents_are_every_other_cup_country_in_a_fixed_shuffle(self):
        opps = HR.opponents(1)
        cup = {c for c, _, _ in teams.TEAMS}
        self.assertEqual(set(opps), cup - set(HR.NATIONS))
        self.assertEqual(len(opps), len(set(opps)))
        self.assertEqual(opps, HR.opponents(1))
        self.assertNotEqual(opps, HR.opponents(2))

    def test_first_match_is_england_against_the_first_opponent(self):
        p = HR.position([])
        self.assertEqual((p["run"], p["nation"], p["opponent"], p["streak"], p["match"]),
                         (1, "gb-eng", HR.opponents(1)[0], 0, 1))

    def test_a_win_keeps_the_run_going(self):
        o = HR.opponents(1)
        p = HR.position([{"edition": 1}, played(1, o[0], "gb-eng"), {"series": "bounce"}])
        self.assertEqual((p["run"], p["nation"], p["opponent"], p["streak"]), (1, "gb-eng", o[1], 1))

    def test_a_loss_ends_the_run_and_the_next_nation_starts(self):
        o = HR.opponents(1)
        log = [played(1, o[0], "gb-eng"), played(1, o[1], "gb-eng"), played(1, o[2], o[2])]
        p = HR.position(log)
        self.assertEqual((p["run"], p["nation"], p["opponent"], p["streak"]), (2, "gb-sct", HR.opponents(2)[0], 0))

    def test_nations_take_turns_and_come_round_again(self):
        self.assertEqual([HR.nation(r) for r in range(1, 6)], ["gb-eng", "gb-sct", "gb-wls", "ie", "gb-eng"])

    def test_beating_everyone_ends_the_run(self):
        log = [played(1, o, "gb-eng") for o in HR.opponents(1)]
        self.assertEqual(HR.position(log)["run"], 2)


class ScreenTests(unittest.TestCase):
    def test_streak_and_end_lines(self):
        o = HR.opponents(1)
        p = HR.position([played(1, o[0], "gb-eng"), played(1, o[1], "gb-eng")])
        won = HR.screen_lines(p, "gb-eng")
        self.assertEqual(won["hook"], "CAN ENGLAND BEAT\nEVERY COUNTRY?")
        self.assertEqual(won["standing"], "ENGLAND WIN STREAK: 2")
        self.assertEqual(won["result_line"], "ENGLAND WIN 3 IN A ROW")
        self.assertEqual(won["next_line"], f"ENGLAND vs {teams.name(o[3]).upper()}")
        lost = HR.screen_lines(p, o[2])
        self.assertEqual(lost["result_line"], "ENDS ENGLAND'S RUN AT 2")
        self.assertEqual(lost["next_line"], "CAN SCOTLAND BEAT EVERY COUNTRY?")
        first = HR.position([])
        self.assertEqual(HR.screen_lines(first, first["opponent"])["result_line"], "KNOCKS ENGLAND OUT IN MATCH 1")

    def test_two_line_hook_box_stays_above_the_team_names(self):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, render.W, render.H)
        cr = cairo.Context(surf)
        render._hook_box(cr, render.TextCache(), "CAN SCOTLAND BEAT\nEVERY COUNTRY?", 232)
        surf.flush()
        import numpy as np
        px = np.frombuffer(surf.get_data(), np.uint8).reshape(render.H, render.W, 4)
        rows = np.where((px[:, :, 3] > 0).any(axis=1))[0]
        self.assertLess(rows.max(), 330)           # flags and names start at y~330
        self.assertGreater(rows.min(), 120)        # clear of TikTok's top bar


class CaptionTests(unittest.TestCase):
    def test_every_caption_variant_passes_the_caption_rules(self):
        o = HR.opponents(1)
        for log in ([], [played(1, o[0], "gb-eng")]):
            p = HR.position(log)
            for k in range(30):
                cap = main.make_homerun_caption(p, random.Random(k))
                self.assertEqual(quality.check_caption(cap, p["nation"], p["opponent"], []), [], cap)

    def test_templates_have_no_spoiler_or_bait_words(self):
        for h in HR.HEADS + HR.SECONDS + HR.FIRSTS + HR.TEASES:
            for pat in quality.SPOILERS + quality.BAIT:
                self.assertNotRegex(h.lower(), pat, h)


class SeriesTests(unittest.TestCase):
    def test_switched_off_nothing_changes(self):
        with mock.patch.object(main, "bounce_on", return_value=True), mock.patch.object(main, "song_on", return_value=False), \
                mock.patch.object(main, "homerun_on", return_value=False):
            self.assertEqual(main.next_series({"log": [{"series": "bounce"}]}), "cup")

    def test_on_it_takes_every_other_slot_and_cup_arms_still_alternate(self):
        with mock.patch.object(main, "bounce_on", return_value=True), mock.patch.object(main, "song_on", return_value=False), \
                mock.patch.object(main, "homerun_on", return_value=True):
            log, seq, arms = [{"edition": 1}], [], []
            for _ in range(8):
                s = main.next_series({"log": log})
                seq.append(s)
                if s == "cup":
                    arms.append(main._cup_parity({"log": log}))
                log.append({"edition": 1} if s == "cup" else {"series": s})
        self.assertEqual(seq, ["homerun", "bounce", "homerun", "cup", "homerun", "bounce", "homerun", "cup"])
        self.assertEqual(arms, [1, 0])

    def test_seed_key_and_label(self):
        e = played(3, "br", "br")
        e["match"] = 4
        self.assertEqual(main.seed_key(e), "homerun-3-4")
        self.assertIn("Home nation run #3", main.label(e))

    def test_bracket_replay_ignores_homerun_entries(self):
        state = tournament.new_edition(1)
        r, m = tournament.next_match(state)
        match = state["rounds"][r][m]
        e = {"edition": 1, "r": r, "m": m, "a": match["a"], "b": match["b"], "winner": match["a"], "seed": 5}
        hr = played(1, "br", "gb-eng")
        rebuilt = tournament.rebuild([hr, e, hr])
        self.assertEqual(rebuilt["rounds"][r][m]["winner"], match["a"])
        self.assertIsNone(tournament.reigning({"log": [dict(hr, r=4)]}))


if __name__ == "__main__":
    unittest.main()
