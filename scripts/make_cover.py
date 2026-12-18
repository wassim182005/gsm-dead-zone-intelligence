"""Cover image for the write-up: synthetic hexagons in the dashboard's bivariate palette.

No competition data is used (the dataset is confidential) - colours come from a
smooth synthetic field. Run: python scripts/make_cover.py -> docs/cover.png
"""
from __future__ import annotations

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import RegularPolygon  # noqa: E402

BIVARIATE = [["#ededed", "#8fc0ec", "#2a73c6"], ["#f5b483", "#949282", "#2b576d"], ["#dc6b24", "#855724", "#27341e"]]
INK, INK_2, PAGE = "#191919", "#666666", "#f6f6f4"
OUT = Path(__file__).resolve().parents[1] / "docs" / "cover.png"


def main() -> None:
    rng = np.random.default_rng(7)
    fig = plt.figure(figsize=(12, 6), dpi=150, facecolor=PAGE)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 24)
    ax.set_ylim(0, 12)
    ax.set_aspect("equal")
    ax.axis("off")

    # synthetic "corridors": two smooth curves where frequency / duration are high
    r = 0.42
    w, h = math.sqrt(3) * r, 1.5 * r
    for row in range(int(12 / h) + 2):
        for col in range(int(14 / w) + 2):
            x = 12.2 + col * w + (w / 2 if row % 2 else 0)
            y = row * h
            if x > 24.5:
                continue
            road = math.exp(-((y - (3.5 + 0.35 * (x - 11.6) + 1.2 * math.sin((x - 1.6) / 1.7))) ** 2) / 1.6)
            ring = math.exp(-(((x - 21.1) ** 2 + (y - 8.3) ** 2) - 4.0) ** 2 / 18.0)
            f = min(2, int(3 * min(0.999, 0.15 + 0.85 * max(road, 0.6 * ring) + rng.normal(0, 0.08))))
            d = min(2, max(0, int(3 * min(0.999, 0.2 + 0.7 * ring + 0.25 * road * (x > 18.6) + rng.normal(0, 0.1)))))
            if rng.random() < 0.22 and f == 0 and d == 0:
                continue                                   # unobserved: no hexagon at all
            ax.add_patch(RegularPolygon((x, y), 6, radius=r * 0.97, orientation=0, facecolor=BIVARIATE[d][f],
                                        edgecolor=PAGE, linewidth=1.2))
    # fade the left edge of the hex field into the page
    grad = np.linspace(1, 0, 256)[None, :]
    ax.imshow(np.dstack([np.full((1, 256, 3), matplotlib.colors.to_rgb(PAGE)), grad[..., None]]), extent=[11.8, 14.8, 0, 12],
              aspect="auto", zorder=5)

    ax.text(0.9, 8.3, "GSM Dead-Zone", fontsize=36, fontweight="bold", color=INK, va="baseline", zorder=10)
    ax.text(0.9, 6.9, "Intelligence", fontsize=36, fontweight="bold", color="#257de0", va="baseline", zorder=10)   # as in the app header
    ax.text(0.9, 5.6, "Where, when and how badly the signal fails —", fontsize=15, color=INK_2, zorder=10)
    ax.text(0.9, 4.95, "and how sure we are about it.", fontsize=15, color=INK_2, zorder=10)
    ax.text(0.9, 1.0, "HAICK 2026 · Spatio-Temporal GSM Visualization", fontsize=12, color=INK_2)

    # mini bivariate legend
    s, x0, y0 = 0.55, 1.0, 2.0
    for d in range(3):
        for f in range(3):
            ax.add_patch(plt.Rectangle((x0 + f * s, y0 + d * s), s * 0.94, s * 0.94, facecolor=BIVARIATE[d][f], edgecolor="none"))
    ax.annotate("", xy=(x0 + 3 * s + 0.35, y0 - 0.18), xytext=(x0, y0 - 0.18), arrowprops=dict(arrowstyle="->", color=INK_2, lw=1))
    ax.annotate("", xy=(x0 - 0.18, y0 + 3 * s + 0.35), xytext=(x0 - 0.18, y0), arrowprops=dict(arrowstyle="->", color=INK_2, lw=1))
    ax.text(x0 + 3 * s + 0.5, y0 - 0.3, "more frequent", fontsize=10, color=INK_2, va="center")
    ax.text(x0 - 0.05, y0 + 3 * s + 0.45, "longer", fontsize=10, color=INK_2, va="bottom")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, facecolor=PAGE)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
