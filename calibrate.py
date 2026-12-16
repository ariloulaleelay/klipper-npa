# SPDX-License-Identifier: MIT
"""Fit pressure advance from a coast or compare paired stop profiles, offline."""

import argparse
import csv
import math
from pathlib import Path
from statistics import fmean
from typing import NamedTuple


def number(value):
    x = float(value)
    if not math.isfinite(x):
        raise ValueError(f"Expected a finite value, got {value!r}")
    return x


def read_coast(path):
    with path.open(newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != ["time_ms", "flow_mm3_s"]:
            raise ValueError("Expected time_ms,flow_mm3_s")
        samples = [(number(t) / 1000, number(q)) for t, q in reader]
    if len(samples) < 3 or any(q < 0 for t, q in samples):
        raise ValueError("Need at least three non-negative flow samples")
    if any(b[0] <= a[0] for a, b in zip(samples, samples[1:])):
        raise ValueError("Time must increase strictly")
    return samples


def released_at(samples, level):
    """Integral of the linear interpolant up to a unique downward crossing."""
    total = 0.0
    result = None
    for (t, q), (t1, q1) in zip(samples, samples[1:]):
        if q < level <= q1:
            return None
        if q >= level > q1:
            dt = (t1 - t) * (q - level) / (q - q1)
            result = total + dt * (q + level) / 2
        total += (t1 - t) * (q + q1) / 2
    return result


class Fit(NamedTuple):
    alpha: float
    intercept: float
    rms: float
    count: int


def flow_grid(low, high):
    """Keep the original logarithmic spacing when changing the fit interval."""
    step = math.log(18 / 0.4) / 400
    intervals = math.floor((math.log(high) - math.log(low)) / step + 1e-10)
    return [high * math.exp(-i * step) for i in range(intervals + 1)]


def fit(samples, low=2.5, high=18.0, reference=4.0):
    if not (0 < low <= reference <= high < math.inf and low < high):
        raise ValueError(
            "Require 0 < min-flow <= reference <= max-flow and a nonempty range"
        )
    origin = released_at(samples, reference)
    if origin is None:
        raise ValueError("Reference flow needs one unambiguous downward crossing")

    points = []
    for q in flow_grid(low, high):
        volume = released_at(samples, q)
        if volume is None:
            raise ValueError(f"Missing or ambiguous crossing at {q:g} mm^3/s")
        points.append((math.log(q / reference), origin - volume))
    if len(points) < 3:
        raise ValueError("Need at least three flow levels")
    x0 = fmean(x for x, y in points)
    y0 = fmean(y for x, y in points)
    alpha = sum((x - x0) * (y - y0) for x, y in points) / sum(
        (x - x0) ** 2 for x, y in points
    )
    intercept = y0 - alpha * x0
    rms = math.sqrt(fmean((alpha * x + intercept - y) ** 2 for x, y in points))
    if not math.isfinite(alpha) or alpha <= 0:
        raise ValueError("No positive finite fitted slope")
    return Fit(alpha, intercept, rms, len(points))


class Settings(NamedTuple):
    alpha: float
    q_min: float
    smooth: float


class Score(NamedTuple):
    settings: Settings
    rms: float
    worst: float
    clipped: bool


def read_scores(path):
    """Integrate squared thickness error over X and combine equal settings."""
    pairs = {}
    with path.open(newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, [])
        if header[:5] != [
            "alpha_mm3",
            "q_min_mm3_s",
            "smooth_time_s",
            "branch",
            "clipped",
        ]:
            raise ValueError(
                "Expected the five profile fields shown in examples/stops.csv"
            )
        x = [number(v) for v in header[5:]]
        dx = [b - a for a, b in zip(x, x[1:])]
        if not dx or min(dx) <= 0 or x[0] != -10 or x[-1] != 10:
            raise ValueError("X must increase strictly from -10 to 10 mm")
        for i, row in enumerate(reader, 2):
            if len(row) != len(header):
                raise ValueError(f"Row {i} has the wrong number of samples")
            settings = Settings(*map(number, row[:3]))
            branch, clipped = row[3:5]
            if min(settings) <= 0 or settings.smooth > 0.2:
                raise ValueError(f"Invalid NPA settings on row {i}")
            if clipped not in ("0", "1") or branch not in ("up", "down"):
                raise ValueError(f"Expected up/down and clipped=0/1 on row {i}")
            pair = pairs.setdefault(settings, {})
            if branch in pair:
                raise ValueError(f"Duplicate {branch} profile for {settings}")
            y = [number(v) for v in row[5:]]
            mse = math.fsum(
                h * (a * a + b * b) / 2 for h, a, b in zip(dx, y, y[1:])
            ) / (x[-1] - x[0])
            if not math.isfinite(mse):
                raise ValueError(f"Invalid mean square on row {i}")
            pair[branch] = (mse, max(map(abs, y)), clipped == "1")

    results = []
    for settings, pair in sorted(pairs.items()):
        if len(pair) != 2:
            raise ValueError(f"Missing up/down pair for {settings}")
        up, down = pair["up"], pair["down"]
        rms = math.sqrt((up[0] + down[0]) / 2)
        results.append(Score(settings, rms, max(up[1], down[1]), up[2] or down[2]))
    if not results:
        raise ValueError("No profiles")
    return results


def winners(scores, metric):
    measured = [s for s in scores if not s.clipped]
    if not measured:
        return []
    best = min(getattr(s, metric) for s in measured)
    # A saturated point only bounds the error from below. It cannot win,
    # but a competitive lower bound precludes declaring a unique result.
    if any(s.clipped and getattr(s, metric) <= best for s in scores):
        return []
    return [s for s in measured if getattr(s, metric) == best]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    coast = commands.add_parser("fit", help="Estimate ALPHA from a free discharge")
    coast.add_argument("csv", type=Path)
    coast.add_argument("--min-flow", type=number, default=2.5)
    coast.add_argument("--max-flow", type=number, default=18.0)
    coast.add_argument("--reference", type=number, default=4.0)
    rank = commands.add_parser("rank", help="Compare NPA settings on paired profiles")
    rank.add_argument("csv", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "fit":
            f = fit(read_coast(args.csv), args.min_flow, args.max_flow, args.reference)
            print(
                f"{f.count} levels   ALPHA={f.alpha:.6f} mm^3   "
                f"offset={f.intercept:.6f} mm^3   RMS={f.rms:.6f} mm^3"
            )
            return
        scores = read_scores(args.csv)
        print(f"{len(scores)} pairs, {sum(s.clipped for s in scores)} clipped")
        for metric in ("rms", "worst"):
            best = winners(scores, metric)
            if not best:
                print(f"{metric}: inconclusive due to clipping")
            for s in best:
                a, q, t = s.settings
                print(
                    f"{metric}: ALPHA={a:g} Q_MIN={q:g} SMOOTH_TIME={t:g}   "
                    f"RMS={s.rms:.3f} um   max|error|={s.worst:.3f} um"
                )
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
