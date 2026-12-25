"""Render the published model summaries as a protocol-labelled figure."""
import argparse
from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import PercentFormatter

from run_inventory import MODELS, ROOT
from verify_release import read_csv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = ROOT / "avr_pipeline/public_results/study420"
    parser.add_argument("--summary", type=Path, default=default / "summary_by_model.csv")
    parser.add_argument("--output", type=Path, default=default / "codeql-resolution.png")
    args = parser.parse_args()
    rows = read_csv(args.summary)
    protocols = (
        ("R2", "Original Review-2 Qwen", "#2D5D91"),
        ("SO-Qwen", "Source-only Qwen follow-up", "#237C72"),
        ("SO-Gemma", "Local Gemma, source-only", "#725395"),
    )
    figure = Figure(figsize=(8.8, 5.8))
    FigureCanvasAgg(figure)
    axes = figure.subplots(3, sharex=True, gridspec_kw={"height_ratios": [4, 2, 1]})
    figure.suptitle("CodeQL baseline alert resolution", x=.35, y=.97, ha="left", fontsize=17)
    for axis, (protocol, title, color) in zip(axes, protocols):
        group = [row for row in rows if row["protocol"] == protocol]
        rates = [int(row["resolved"]) / int(row["baseline"]) for row in group]
        labels = [MODELS[row["model"]] for row in group]
        axis.barh(range(len(group)), rates, height=.56, color=color)
        axis.set_yticks(range(len(group)), labels)
        axis.invert_yaxis()
        axis.set_xlim(0, 1)
        for y, (row, rate) in enumerate(zip(group, rates)):
            axis.text(rate + .012, y, f"{rate:.1%}  ({row['runs']} runs)", va="center", fontsize=9)
        axis.set_title(title, loc="left", fontsize=11, pad=6)
        axis.set_axisbelow(True)
        axis.grid(axis="x", color="#E2E7ED")
        axis.tick_params(left=False)
        for edge in ("top", "right", "left"):
            axis.spines[edge].set_visible(False)
        axis.spines["bottom"].set_color("#B8C2CF")
    axes[-1].xaxis.set_major_formatter(PercentFormatter(xmax=1))
    figure.supxlabel("Share of baseline alert observations cleared", x=.65, y=.07, fontsize=10)
    figure.text(.35, .015, "Observations repeat across runs; model and protocol subsets cover different settings.",
                fontsize=8, color="#46566A")
    figure.subplots_adjust(left=.35, right=.96, top=.86, bottom=.16, hspace=.62)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.output, dpi=165, facecolor="white")


if __name__ == "__main__":
    main()

