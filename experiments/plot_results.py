"""Draw the graphs from all CSV files in results/.

Bars and points show the mean of the runs; thin lines show the lowest and
highest run.

    python -m experiments.plot_results
"""

import csv
import glob
import os
import statistics

import matplotlib

matplotlib.use("Agg")  # write files, no window needed
import matplotlib.pyplot as plt

FOLDER = os.path.join("results", "graphs")
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
TEXT, GRID = "#444444", "#e4e4e4"
MODE_STYLE = {"relay": ("Server relay", BLUE), "tcp": ("P2P over TCP (E1)", ORANGE),
              "udp": ("P2P over UDP (E2)", AQUA)}


def read_all(name):
    rows = []
    for path in sorted(glob.glob(os.path.join("results", "*", name + ".csv"))):
        with open(path, newline="", encoding="utf-8") as file:
            rows += csv.DictReader(file)
    return rows


def unique(rows, column):
    return list(dict.fromkeys(row[column] for row in rows))


def summary(rows, column, **conditions):
    """Return (mean, distance to lowest run, distance to highest run)."""
    values = [float(row[column]) for row in rows
              if all(row[key] == value for key, value in conditions.items())]
    mean = statistics.mean(values)
    return mean, mean - min(values), max(values) - mean


def new_chart(title, x_label, y_label):
    figure, axes = plt.subplots(figsize=(7, 4.2), layout="constrained")
    axes.set_title(title, loc="left", fontsize=11)
    axes.set_xlabel(x_label, color=TEXT)
    axes.set_ylabel(y_label, color=TEXT)
    axes.spines[["top", "right"]].set_visible(False)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    return figure, axes


def save(figure, name):
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, name + ".png")
    figure.savefig(path, dpi=150)
    plt.close(figure)
    print(f"saved {path}")


def draw_bars(axes, groups, series, get_summary):
    """Grouped bars; series is a list of (key, label, color)."""
    width = 0.8 / max(len(series), 2)
    for index, (key, label, color) in enumerate(series):
        offset = (index - (len(series) - 1) / 2) * width
        for position, group in enumerate(groups):
            mean, below, above = get_summary(group, key)
            x = position + offset
            axes.bar(x, mean, width * 0.92, color=color, label=label if position == 0 else None)
            axes.errorbar(x, mean, yerr=[[below], [above]], color=TEXT, linewidth=1)
            axes.annotate(f"{mean:.1f}", (x, mean + above), xytext=(0, 3),
                          textcoords="offset points", ha="center", fontsize=8, color=TEXT)
    axes.set_xticks(range(len(groups)), groups)
    axes.legend(frameon=False)


def plot_latency(rows):
    figure, axes = new_chart("Message round-trip time", "Condition", "Round-trip time (ms)")
    draw_bars(axes, unique(rows, "condition"),
              [("mean_ms", "Mean", BLUE), ("p95_ms", "95th percentile", ORANGE)],
              lambda condition, column: summary(rows, column, condition=condition))
    save(figure, "latency")


def plot_throughput(rows):
    for condition in unique(rows, "condition"):
        chosen = [row for row in rows if row["condition"] == condition]
        figure, axes = new_chart(f"File goodput ({condition})", "File size", "Goodput (MB/s)")
        draw_bars(axes, unique(chosen, "size"),
                  [(mode, *MODE_STYLE[mode]) for mode in unique(chosen, "mode")],
                  lambda size, mode: summary(chosen, "goodput_MBps", size=size, mode=mode))
        save(figure, f"throughput_{condition}")


def draw_line(axes, rows, x_column, y_column, label, color):
    points = unique(rows, x_column)
    results = [summary(rows, y_column, **{x_column: point}) for point in points]
    means = [mean for mean, _, _ in results]
    errors = [[below for _, below, _ in results], [above for _, _, above in results]]
    x_values = [float(point) for point in points]
    axes.errorbar(x_values, means, yerr=errors, color=color, linewidth=2,
                  elinewidth=1, marker="o", markersize=8, label=label)
    axes.set_xticks(x_values)


def plot_loss(rows):
    figure, axes = new_chart("Selective Repeat goodput under packet loss, 1 MB file",
                             "Packet loss in each direction (%)", "Goodput (MB/s)")
    draw_line(axes, rows, "loss_percent", "goodput_MBps", None, BLUE)
    axes.set_ylim(bottom=0)
    save(figure, "udp_loss")


def plot_scalability(rows):
    for condition in unique(rows, "condition"):
        chosen = [row for row in rows if row["condition"] == condition]
        figure, axes = new_chart(f"Latency with many clients ({condition})",
                                 "Active clients", "Round-trip time (ms)")
        draw_line(axes, chosen, "clients", "mean_ms", "Mean", BLUE)
        draw_line(axes, chosen, "clients", "p95_ms", "95th percentile", ORANGE)
        axes.set_ylim(bottom=0)
        axes.legend(frameon=False, loc="upper left")
        save(figure, f"scalability_latency_{condition}")

        figure, axes = new_chart(f"Delivered messages ({condition})",
                                 "Active clients", "Delivered messages (%)")
        draw_line(axes, chosen, "clients", "delivered_percent", None, BLUE)
        axes.set_ylim(0, 105)
        save(figure, f"scalability_delivery_{condition}")


def main():
    for name, plot in (("latency", plot_latency), ("throughput", plot_throughput),
                       ("udp_loss", plot_loss), ("scalability", plot_scalability)):
        rows = read_all(name)
        if rows:
            plot(rows)
        else:
            print(f"no {name}.csv yet")


if __name__ == "__main__":
    main()
