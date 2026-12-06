import unittest

import numpy as np

from analysis import jmodel

STRATS = ["full", "incremental", "differential"]


def arrays(tb, tr, s, verified=(True,) * 5):
    def one(b, r, x):
        return {
            "T_b": np.array([[b] * 5, [b * 1.1] * 5, [b * 1.2] * 5], dtype=float),
            "T_r": np.array([[r] * 5, [r] * 5, [r] * 5, [r * 1.5] * 5], dtype=float),
            "S": np.full(5, x, dtype=float),
            "S_allocated": np.full(5, x * 2, dtype=float),
            "verified": np.array(verified),
            "restores": 20,
            "restores_verified": 20,
        }

    return {"d": {k: one(tb[i], tr[i], s[i]) for i, k in enumerate(STRATS)}}


def config():
    cfg = jmodel.load_config()
    cfg["datasets"] = ["d"]
    cfg["bootstrap"]["resamples"] = 50
    return cfg


class JModel(unittest.TestCase):
    def test_full_scores_one_and_worst_generation(self):
        cfg = config()
        p = jmodel.point_table(arrays([10, 5, 6], [20, 30, 28], [400, 130, 160]), cfg, "median")
        full = p[p["strategy"] == "full"]
        self.assertTrue(np.allclose(full["J"], 1.0))
        inc = p[(p["strategy"] == "incremental") & (p["scenario"] == "balanced")].iloc[0]
        self.assertAlmostEqual(inc["T_b_s"], 6.0)
        self.assertAlmostEqual(inc["T_r_s"], 45.0)
        self.assertAlmostEqual(inc["J"], (0.5 + 1.5 + 130 / 400) / 3, places=6)

    def test_unverified_strategy_not_eligible(self):
        cfg = config()
        a = arrays([10, 5, 6], [20, 30, 28], [400, 130, 160])
        a["d"]["incremental"]["verified"] = np.array([True, True, False, True, True])
        p = jmodel.point_table(a, cfg, "median")
        self.assertFalse(p[p["strategy"] == "incremental"]["eligible"].any())
        self.assertNotIn("incremental", set(p["winner"]))

    def test_tie(self):
        js = np.array([1.0, 0.5, 0.5 + 1e-12])
        w = jmodel.pick_winner(js, np.array([True] * 3), STRATS, 1e-9)[()]
        self.assertEqual(w, "incremental=differential")
        w = jmodel.pick_winner(js, np.array([True, False, False]), STRATS, 1e-9)[()]
        self.assertEqual(w, "full")
        w = jmodel.pick_winner(js, np.array([False] * 3), STRATS, 1e-9)[()]
        self.assertEqual(w, "none")

    def test_p75_is_fourth_smallest(self):
        fn = jmodel.stat_fn("p75")
        self.assertEqual(float(fn(np.array([5.0, 1.0, 4.0, 2.0, 3.0]))), 4.0)

    def test_simplex_and_axes(self):
        self.assertEqual(len(jmodel.simplex_grid(0.05)), 231)
        self.assertTrue(np.allclose(jmodel.simplex_grid(0.05).sum(axis=1), 1))
        cfg = config()
        self.assertEqual(len(jmodel.axis(cfg["limit_sweep"]["RTO_max"])), 21)
        self.assertEqual(len(jmodel.axis(cfg["limit_sweep"]["S_max"])), 19)

    def test_thresholds_exact(self):
        cfg = config()
        t = jmodel.thresholds(arrays([10, 5, 6], [20, 30, 28], [400, 130, 160]), cfg, "median")
        inc = t[t["strategy"] == "incremental"].iloc[0]
        self.assertAlmostEqual(inc["min_RTO_multiplier"], 1.5)
        self.assertAlmostEqual(inc["min_S_multiplier"], 0.325)

    def test_sweep_feasibility(self):
        cfg = config()
        sw = jmodel.limit_sweep(arrays([10, 5, 6], [20, 30, 28], [400, 130, 160]), cfg, "median")
        sw = sw[sw["scenario"] == "balanced"]
        cell = sw[(sw["RTO_multiplier"] == 1.0) & (sw["S_multiplier"] == 1.0)].iloc[0]
        self.assertEqual((cell["feasible"], cell["winner"]), ("F", "full"))
        cell = sw[(sw["RTO_multiplier"] == 1.0) & (sw["S_multiplier"] == 0.3)].iloc[0]
        self.assertEqual((cell["feasible"], cell["winner"]), ("-", "none"))
        cell = sw[(sw["RTO_multiplier"] == 1.5) & (sw["S_multiplier"] == 0.35)].iloc[0]
        self.assertEqual((cell["feasible"], cell["winner"]), ("I", "incremental"))

    def test_bootstrap_deterministic_and_paired(self):
        cfg = config()
        a = arrays([10, 5, 6], [20, 30, 28], [400, 130, 160])
        b1, d1 = jmodel.bootstrap(a, cfg, 5)
        b2, d2 = jmodel.bootstrap(a, cfg, 5)
        self.assertTrue(np.array_equal(d1, d2))
        self.assertEqual(d1.shape, (50, 1, 5))
        self.assertTrue(all(np.array_equal(b1[k], b2[k]) for k in b1))


if __name__ == "__main__":
    unittest.main()
