"""The toy-box match: first to 5 of 9 rings (2026-12-22), and what match_gl.py draws."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import director  # noqa: E402
import homerun  # noqa: E402
import main  # noqa: E402
import match_gl as T  # noqa: E402
import quality  # noqa: E402
import render  # noqa: E402
import sim  # noqa: E402
import teams  # noqa: E402


class FirstToFive(unittest.TestCase):
    def test_every_pick_is_won_by_exactly_five_and_never_level(self):
        margins = set()
        for base in range(1, 16):
            seed, d = director.pick(base)
            m = sim.simulate(seed, record=False)
            self.assertEqual(quality.check_result(m), [], seed)
            self.assertEqual(max(m.breaks), sim.WIN_AT)
            last = [e for e in m.events if e.kind == "break"][-1]
            self.assertEqual((last.ball, last.t), (m.winner, m.duration))        # it ends on the deciding ring
            self.assertGreaterEqual(d["final_wait"], director.MIN_FINAL_WAIT)
            margins.add(min(m.breaks))
        self.assertEqual(margins, {3, 4})                                        # not 5-4 every time

    def test_rings_are_enough_for_a_winner_and_no_more(self):
        self.assertEqual(sim.N_RINGS, 2 * sim.WIN_AT - 1)

    def test_a_ball_fits_through_every_gap(self):
        for r in sim.simulate(1, record=False).rings:
            self.assertGreater(2 * r.radius * np.sin(r.gap_half), 2 * sim.BALL_R + sim.RING_THICK)

    def test_a_wrong_winner_is_blocked(self):
        m = sim.simulate(director.pick(2)[0], record=False)
        m.winner = 1 - m.winner
        self.assertTrue(quality.check_result(m))
        m.winner = -1
        self.assertEqual(quality.check_result(m), ["no winner"])

    def test_royale_keeps_its_rules(self):
        m = sim.simulate(5, record=False, **sim.ROYALE)
        self.assertEqual(len(m.rings), sim.ROYALE["n_rings"])
        self.assertEqual([e for e in m.events if e.kind == "break"][-1].ring, sim.ROYALE["n_rings"] - 1)


class Words(unittest.TestCase):
    def test_titles(self):
        self.assertEqual(main.match_title("gb-eng", "de"), "England or Germany?")
        self.assertIn("final", main.match_title("gb-eng", "de", True))

    def test_a_hook_on_test_replaces_the_title(self):
        main.apply_loop({"hook_text": "Pick a country before it starts!"})
        try:
            self.assertEqual(main.match_title("gb-eng", "de"), "Pick a country before it starts!")
        finally:
            main.apply_loop({})

    def test_every_country_name_can_be_drawn_and_fits(self):
        w = T.Words()
        missing = w.font(40).getmask("\uFFFF").getbbox()
        for code, name, _ in teams.ALL_TEAMS:
            self.assertLessEqual(w.sprite(teams.name(code), 40, T.CREAM, 290)[1], 290 + 20, code)
            for ch in teams.name(code):
                self.assertTrue(ch == " " or w.font(40).getmask(ch).getbbox() != missing or w.font(40).getlength(ch) != w.font(40).getlength("\uFFFF"), (code, ch))


class Drawing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = sim.simulate(director.pick(3)[0])
        cls.win = len(cls.m.frames) / sim.FPS
        pos = homerun.position([])
        info = dict(a=pos["nation"], b=pos["opponent"], theme="mint", **homerun.screen_lines(pos, pos["nation"]))
        cls.size = (360, 640)
        cls.start, cls.end = T.stills(cls.m, info, [0, cls.win + 1.3], cls.size)
        cls.scene = T.Scene(cls.m, [info["a"], info["b"]], "oak", cls.size)

    @classmethod
    def tearDownClass(cls):
        cls.scene.close()

    def test_the_picture_is_a_bright_table_not_a_black_void(self):
        self.assertGreater(np.asarray(self.start).mean(), 95)

    def test_title_and_next_match_sign_are_there(self):
        for im, box in ((self.start, (20, 48, 340, 104)), (self.end, (50, 420, 310, 478))):
            a = np.asarray(im.crop(box)).astype(int)
            self.assertGreater(int(((a[..., 0] > 235) & (a[..., 1] > 220) & (a[..., 2] > 180)).sum()), 700)

    def test_each_broken_ring_puts_a_block_in_the_right_tray(self):
        s = self.scene
        for side in (0, 1):
            got = [e for e in s.order if e.ball == side]
            for n, e in enumerate(got):
                block = s._burst(e.ring, e.t + 3)
                x, y, _ = s.slot(side, n)
                self.assertTrue(np.any(np.hypot(block[:, 0] - x, block[:, 1] - y) < 0.02), (side, n))
        self.assertLess(s.slot(0, 4)[0], 0)
        self.assertGreater(s.slot(1, 4)[0], 0)

    def test_blocks_never_outgrow_the_buffer_and_numbers_stay_finite(self):
        for t in np.arange(0, self.win + render.CARD_SECONDS, 0.25):
            f = min(int(t * 60), len(self.m.frames) - 1)
            a = self.scene._blocks(t, self.m.frames[f][0])
            self.assertLess(len(a), 1200)
            self.assertTrue(np.isfinite(a).all())

    def test_pupils_stay_inside_the_eyes(self):
        for e in self.scene.eyes:
            self.assertLessEqual(np.hypot(*e.pup.T).max(), 1.001)

    def test_the_winner_smiles_and_the_loser_is_sad(self):
        faces = self.scene._faces(self.win + 1, len(self.m.frames) - 1)
        w, lo = faces[self.m.winner], faces[1 - self.m.winner]
        self.assertGreater(w["r"], 2 * lo["r"])
        self.assertEqual((w["joy"], lo["mood"]), (1.0, 1.0))


if __name__ == "__main__":
    unittest.main()
