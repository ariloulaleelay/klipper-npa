# SPDX-License-Identifier: MIT
"""Calibration checks against the reference analysis and failure cases."""

from pathlib import Path
import tempfile
import unittest

from calibrate import (
    Score,
    Settings,
    fit,
    read_coast,
    read_scores,
    released_at,
    winners,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class Discharge(unittest.TestCase):
    def test_fractional_crossing_with_irregular_sampling(self):
        samples = [(0.0, 7.0), (0.25, 5.0), (1.25, 1.0)]
        self.assertEqual(released_at(samples, 4), 1.5 + 0.25 * 4.5)
        self.assertIsNone(released_at(samples, 9))
        self.assertIsNone(released_at(samples + [(1.5, 6)], 4))

    def test_measured_discharge(self):
        samples = read_coast(EXAMPLES / "discharge.csv")
        result = fit(samples)
        self.assertEqual(result.count, 208)
        self.assertAlmostEqual(result.alpha, 0.461974331678, places=10)
        self.assertAlmostEqual(result.intercept, -0.006494270435, places=10)
        self.assertAlmostEqual(result.rms, 0.007010292834, places=10)
        other = fit(samples, reference=8)
        self.assertAlmostEqual(result.alpha, other.alpha, places=12)
        self.assertNotEqual(result.intercept, other.intercept)
        with self.assertRaisesRegex(ValueError, "crossing"):
            fit(samples, high=20)

    def test_bad_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.csv"
            for bad in ("1,nan", "0,3", "2,-1", "1,"):
                path.write_text(f"time_ms,flow_mm3_s\n0,5\n1,4\n{bad}\n")
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    read_coast(path)


class Stops(unittest.TestCase):
    def test_measured_sweep(self):
        scores = read_scores(EXAMPLES / "stops.csv")
        self.assertEqual(len(scores), 64)
        self.assertEqual(sum(r.clipped for r in scores), 21)
        (rms,) = winners(scores, "rms")
        (worst,) = winners(scores, "worst")
        self.assertEqual(rms.settings, Settings(0.498, 1, 0.04))
        self.assertEqual(worst.settings, Settings(0.588, 1, 0.04))
        self.assertAlmostEqual(rms.rms, 31.2554252696, places=6)
        self.assertAlmostEqual(worst.worst, 136.993635018, places=6)
        self.assertAlmostEqual(rms.worst, 196.626167460, places=6)
        self.assertAlmostEqual(worst.rms, 34.885601017, places=6)

    def test_ambiguous_clipping_and_ties(self):
        a = Score(Settings(0.4, 1, 0.04), 3, 10, False)
        b = Score(Settings(0.5, 1, 0.04), 3, 12, True)
        self.assertEqual(winners([a, b], "rms"), [])
        self.assertEqual(winners([a, b], "worst"), [a])
        self.assertEqual(winners([b], "worst"), [])
        c = b._replace(clipped=False)
        self.assertEqual(winners([a, c], "rms"), [a, c])

    def test_pairs_and_weighting(self):
        header = "alpha_mm3,q_min_mm3_s,smooth_time_s,branch,clipped,-10,-5,10\n"
        up = "0.5,1,0.04,up,0,-8,0,0\n"
        down = "0.5,1,0.04,down,0,0,0,0\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profiles.csv"
            path.write_text(header + up + down)
            self.assertEqual(
                read_scores(path), [Score(Settings(0.5, 1, 0.04), 2, 8, False)]
            )
            for other in (
                "",
                up,
                down.replace(",1,", ",2,"),
                down.replace("0.04", "0.03"),
                down.replace(",0,0,0", ",0,nan,0"),
            ):
                path.write_text(header + up + other)
                with self.subTest(other=other), self.assertRaises(ValueError):
                    read_scores(path)
