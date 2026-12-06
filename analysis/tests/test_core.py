import unittest

import pandas as pd

from analysis.load import KEY, check, expected_keys
from analysis.stats import summarise, t975
from analysis.tables import _failure_cell


def frame():
    df = pd.DataFrame(expected_keys(), columns=KEY)
    df["run_id"] = "r"
    df["verify_pass"] = df["op"].map({"restore": True, "backup": None})
    df["cache_dropped"] = True
    return df


class Stats(unittest.TestCase):
    def test_summarise(self):
        s = summarise([10, 11, 12, 13, 14])
        self.assertEqual(s["n"], 5)
        self.assertAlmostEqual(s["mean"], 12)
        self.assertAlmostEqual(s["median"], 12)
        self.assertAlmostEqual(s["sd"], 1.5811388, places=6)
        self.assertAlmostEqual(s["ci95_high"] - s["mean"], 2.7764 * 1.5811388 / 5 ** 0.5, places=4)
        self.assertTrue(s["cv_flag"])
        self.assertFalse(summarise([100, 101, 102, 103, 104])["cv_flag"])

    def test_t_quantile(self):
        self.assertAlmostEqual(t975(4), 2.7764)
        self.assertAlmostEqual(t975(60), 2.0003, places=3)


class Completeness(unittest.TestCase):
    def test_complete(self):
        s, counts, _ = check(frame())
        self.assertTrue(s["complete"])
        self.assertEqual(s["rows"], 720)
        self.assertEqual(int(counts["missing"].sum()), 0)

    def test_gap_and_failed_verify(self):
        df = frame()
        restore = df.index[df["op"] == "restore"][0]
        df.loc[restore, "verify_pass"] = False
        df = df.drop(index=df.index[df["op"] == "backup"][0])
        s, _, detail = check(df)
        self.assertFalse(s["complete"])
        self.assertEqual(s["missing"], 1)
        self.assertEqual(len(detail["not_verified"]), 1)


class Failures(unittest.TestCase):
    def test_cells(self):
        self.assertEqual(_failure_cell({"restore_exit": "0", "verify_pass": "True", "failure_counts": "{}"}), "PASS")
        self.assertEqual(_failure_cell({"restore_exit": "2", "verify_pass": "", "failure_counts": ""}),
                         "RESTORE ERROR (exit 2)")
        self.assertEqual(_failure_cell({"restore_exit": "0", "verify_pass": "False", "failure_counts": '{"content": 1}'}),
                         "VERIFY FAIL (content 1)")


if __name__ == "__main__":
    unittest.main()
