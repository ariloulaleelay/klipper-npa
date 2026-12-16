# SPDX-License-Identifier: MIT
"""Regenerate the two measurement plots with python -m examples.plot."""

import math
from pathlib import Path

import matplotlib.pyplot as plt

from calibrate import fit, flow_grid, read_coast, read_scores, released_at, winners

HERE = Path(__file__).resolve().parent
DOCS = HERE.parent / "docs"
TEAL, AMBER, INK, SLATE = "#00796C", "#BB4C0E", "#182E44", "#506781"


def panels():
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.55), layout="constrained")
    fig.get_layout_engine().set(w_pad=0.16, h_pad=0.12)
    for ax in axes:
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=6, colors=SLATE)
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#E0E7EE", linewidth=0.9)
    return fig, axes


def discharge():
    fig, (left, right) = panels()
    trace = read_coast(HERE / "discharge.csv")
    f = fit(trace)
    left.set_title("Flow after feed stops", loc="left")
    left.plot([t * 1000 for t, q in trace], [q for t, q in trace], color=INK, lw=2)
    left.set(xlabel="Time (ms)", ylabel="Flow (mm³/s)", xlim=(0, 400), ylim=(0, 20))
    left.set_yticks([0, 2.5, 5, 10, 15, 18])
    left.axhspan(2.5, 18, color=TEAL, alpha=0.08)
    left.text(120, 11, "Fit range    2.5 – 18 mm³/s", color=TEAL, weight="bold")
    right.set_title("Stored volume relative to 4 mm³/s", loc="left")
    origin = released_at(trace, 4)
    flow = flow_grid(0.4, 18)
    measured = [
        (q, origin - v) for q in flow if (v := released_at(trace, q)) is not None
    ]
    right.plot(*zip(*measured), color=INK, lw=2.6, label="Measured coast")
    high = [q for q in flow if q >= 2.5]
    right.plot(
        high,
        [f.alpha * math.log(q / 4) + f.intercept for q in high],
        color=AMBER,
        lw=2,
        ls="--",
        label=f"Log fit    α = {f.alpha:.3f} mm³",
    )
    right.set(xscale="log", xlabel="Flow (mm³/s, log scale)", ylabel="Volume (mm³)")
    right.minorticks_off()
    ticks = [0.5, 1, 2.5, 4, 8, 18]
    right.set_xticks(ticks, ticks)
    right.legend(loc="lower right", frameon=False)
    fig.savefig(DOCS / "discharge.png", dpi=180)
    plt.close(fig)


def stops():
    fig, axes = panels()
    scores = read_scores(HERE / "stops.csv")
    measured = [s for s in scores if not s.clipped]
    bounds = [s for s in scores if s.clipped]
    for ax, metric, color, title in zip(
        axes,
        ("rms", "worst"),
        (TEAL, AMBER),
        ("RMS across both passes", "Largest absolute error"),
    ):

        def points(group):
            return [s.settings.alpha for s in group], [
                getattr(s, metric) for s in group
            ]

        ax.set_title(title, loc="left")
        ax.plot(*points(measured), color=color, lw=2.5, marker=".", markersize=4)
        ax.scatter(
            *points(bounds),
            marker="^",
            facecolors="none",
            edgecolors=SLATE,
            s=26,
            label="Lower bound",
        )
        ax.set(xlabel="α (mm³)", ylabel="Thickness error (µm)", xlim=(0.32, 0.73))
        ax.set_xticks([0.35, 0.45, 0.55, 0.65, 0.7])
        ax.margins(y=0.17)
        ax.legend(frameon=False, loc="upper right", labelcolor=SLATE)
        (best,) = winners(scores, metric)
        x, y = best.settings.alpha, getattr(best, metric)
        ax.scatter(x, y, color=color, s=68, edgecolor="white", zorder=3)
        ax.annotate(
            f"α = {x:.3f}    ·    {y:.1f} µm",
            (x, y),
            xytext=(0, -21),
            textcoords="offset points",
            ha="center",
            bbox=dict(facecolor="white", edgecolor="none", pad=1),
            color=color,
            weight="bold",
        )
    fig.savefig(DOCS / "stops.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    plt.rcParams.update(
        {
            "axes.titleweight": "bold",
            "axes.titlepad": 11,
            "text.color": INK,
            "axes.labelcolor": INK,
            "axes.labelpad": 7,
        }
    )
    discharge()
    stops()
