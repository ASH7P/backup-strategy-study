import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import to_rgba
from matplotlib.gridspec import GridSpec
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from . import tables
from .figures import AXIS, COLORS, GRID, INK, INK2, MARKERS, NONE, SHORT, STATUS, STATUS_TEXT, TIE, _bary, \
    _non_dominated, _save, _winner_color
from .load import BRANCHES, DATASETS, FOOTPRINT_LABELS, STRATEGIES

WIDTH = 6.5
HATCH = {"full": "", "incremental": "////", "differential": "\\\\\\\\"}
RC = {
    "font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8, "xtick.labelsize": 8, "ytick.labelsize": 8,
    "legend.fontsize": 8, "figure.titlesize": 8, "lines.markersize": 4.5, "hatch.color": "white",
}
LETTERS = "abcdefghij"


def _label(info, d, i):
    return f"({LETTERS[i]}) {info[d]['dataset_id']} {d}"


def _five(height):
    fig = plt.figure(figsize=(WIDTH, height))
    gs = GridSpec(2, 6, figure=fig)
    slots = [gs[0, 0:2], gs[0, 2:4], gs[0, 4:6], gs[1, 1:3], gs[1, 3:5]]
    return fig, [fig.add_subplot(s) for s in slots]


def _bar_patch(s, label=None):
    return Patch(facecolor=COLORS[s], hatch=HATCH[s], edgecolor="white", label=label or s)


def _legend(fig, handles, ncol, y=0.0):
    fig.legend(handles=handles, loc="lower center", ncol=ncol, bbox_to_anchor=(0.5, y), handlelength=1.8,
               columnspacing=1.2)


def _finish(fig, out, name, bottom):
    fig.tight_layout(rect=(0, bottom, 1, 1), h_pad=1.2, w_pad=0.6)
    _save(fig, out, name)


def backup_split(df, info, out):
    b = df[(df["op"] == "backup") & (df["branch"] == "main")]
    fig, axes = _five(5.4)
    w = 0.27
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        x = b[b["dataset"] == d]
        for k, s in enumerate(STRATEGIES):
            for g in range(4):
                y = x[(x["strategy"] == s) & (x["gen"] == g)]
                scan, tr = y["scan_seconds"].median(), y["transfer_seconds"].median()
                pos = g + (k - 1) * w
                ax.bar(pos, scan, w, color=to_rgba(COLORS[s], 0.4), hatch=HATCH[s], edgecolor="white", lw=0.5)
                ax.bar(pos, tr, w, bottom=scan, color=COLORS[s], hatch=HATCH[s], edgecolor="white", lw=0.5)
                tot = y["total_seconds"]
                ax.plot([pos, pos], [tot.min(), tot.max()], color=INK, lw=0.7)
        ax.set_xticks(range(4), ["V0", "V1", "V2", "V3"])
        ax.set_title(_label(info, d, i))
        ax.grid(axis="x", visible=False)
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("backup time (s)")
    handles = [_bar_patch(s) for s in STRATEGIES]
    handles += [Patch(facecolor=to_rgba(INK2, 0.4), label="scan (lighter)"), Patch(facecolor=INK2, label="transfer"),
                Line2D([], [], color=INK, lw=0.7, label="min–max of total")]
    _legend(fig, handles, 3)
    _finish(fig, out, "fig01_backup_time_split", 0.1)


def bytes_footprint(t04, info, out):
    fig, axes = _five(5.2)
    w = 0.3
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        x = t04[(t04["dataset"] == d) & (t04["gen"] > 0)]
        for k, s in enumerate(["incremental", "differential"]):
            y = x[x["strategy"] == s].sort_values("gen")
            ax.bar(y["gen"] + (k - 0.5) * w, y["bytes_copied_median"] / 1e6, w, color=COLORS[s], hatch=HATCH[s],
                   edgecolor="white", lw=0.5)
        f = x[x["strategy"] == "full"].sort_values("gen")
        ax.plot(f["gen"], f["footprint_actual_cumulative_bytes"] / 1e6, color=INK, marker="D", lw=1.1, ms=3.5)
        ax.plot(f["gen"], f["footprint_newly_selected_bytes"] / 1e6, color=INK2, marker="v", lw=1.1, ls="--", ms=3.5)
        ax.set_xticks([1, 2, 3], [f"V{g}\n{FOOTPRINT_LABELS[g]}" for g in (1, 2, 3)])
        ax.set_title(_label(info, d, i))
        ax.grid(axis="x", visible=False)
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("MB (10⁶ bytes)")
    handles = [_bar_patch(s, f"{s}: bytes copied") for s in ["incremental", "differential"]]
    handles += [Line2D([], [], color=INK, marker="D", lw=1.1, ms=3.5, label="actual cumulative footprint"),
                Line2D([], [], color=INK2, marker="v", ls="--", lw=1.1, ms=3.5, label="newly selected footprint")]
    _legend(fig, handles, 2)
    _finish(fig, out, "fig02_bytes_vs_footprint", 0.1)


def storage(t05, info, out):
    fig, axes = _five(5.0)
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        x = t05[t05["dataset"] == d]
        for s in STRATEGIES:
            y = x[x["strategy"] == s].sort_values("gen")
            ax.plot(y["gen"], y["S_apparent_over_D"], color=COLORS[s], marker=MARKERS[s], lw=1.4)
            ax.plot(y["gen"], y["S_allocated_over_D"], color=COLORS[s], marker=MARKERS[s], ls=":", lw=1.1, mfc="white")
        ax.set_xticks(range(4), ["V0", "V1", "V2", "V3"])
        ax.set_ylim(bottom=0)
        ax.set_title(_label(info, d, i))
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("S ÷ D")
    handles = [Line2D([], [], color=COLORS[s], marker=MARKERS[s], label=s) for s in STRATEGIES]
    handles += [Line2D([], [], color=INK2, lw=1.4, label="apparent bytes"),
                Line2D([], [], color=INK2, lw=1.1, ls=":", marker="o", mfc="white", label="allocated bytes")]
    _legend(fig, handles, 3)
    _finish(fig, out, "fig03_storage", 0.08)


def workload(t06, t04, info, out):
    fig = plt.figure(figsize=(WIDTH, 5.4))
    gs = GridSpec(2, 2, figure=fig, height_ratios=[1, 1.15])
    ax_a, ax_b, ax_c = fig.add_subplot(gs[0, 0]), fig.add_subplot(gs[0, 1]), fig.add_subplot(gs[1, :])
    xs = np.arange(len(DATASETS))
    labels = [info[d]["dataset_id"] for d in DATASETS]
    t = t06.set_index("dataset").loc[DATASETS]
    ax_a.bar(xs, t["gen0_backup_MBps"], 0.55, color=COLORS["full"], edgecolor="white")
    ax_a.set_ylabel("MB/s")
    ax_a.set_title("(a) gen-0 Full backup throughput")
    ax_b.bar(xs, t["gen0_backup_files_per_s"], 0.55, color=COLORS["full"], edgecolor="white")
    ax_b.set_ylabel("files/s")
    ax_b.set_title("(b) gen-0 Full backup file rate")
    for ax in (ax_a, ax_b):
        ax.set_xticks(xs, labels)
        ax.grid(axis="x", visible=False)
    w = 0.13
    for j, s in enumerate(["incremental", "differential"]):
        for g in (1, 2, 3):
            vals = []
            for d in DATASETS:
                r = t04[(t04["dataset"] == d) & (t04["gen"] == g)].set_index("strategy")["total_median"]
                vals.append(r[s] / r["full"])
            k = j * 3 + (g - 1)
            ax_c.bar(xs + (k - 2.5) * w, vals, w, color=to_rgba(COLORS[s], 0.45 + 0.275 * (g - 1)), hatch=HATCH[s],
                     edgecolor="white", lw=0.4)
            for xi, v in zip(xs + (k - 2.5) * w, vals):
                ax_c.text(xi, v + 0.01, f"V{g}", ha="center", va="bottom", fontsize=8, color=INK2, rotation=90)
    ax_c.axhline(1.0, color=COLORS["full"], lw=1.1, ls="--")
    ax_c.set_ylim(0, 1.1)
    ax_c.set_xticks(xs, [f"{info[d]['dataset_id']}\n{d}" for d in DATASETS])
    ax_c.set_ylabel("÷ Full, same gen")
    ax_c.set_title("(c) incremental and differential backup time relative to Full (V1 ≈5%, V2 ≈15%, V3 ≈30%)")
    ax_c.grid(axis="x", visible=False)
    handles = [_bar_patch(s) for s in ["incremental", "differential"]]
    handles += [Line2D([], [], color=COLORS["full"], ls="--", label="full = 1"),
                Patch(facecolor=INK2, alpha=0.5, label="lighter = earlier generation")]
    _legend(fig, handles, 4)
    _finish(fig, out, "fig04_workload_comparison", 0.05)


def concentration(t07, out):
    fig, axes = plt.subplots(1, 3, figsize=(WIDTH, 2.9))
    w = 0.38
    xs = np.arange(len(STRATEGIES))
    panels = [("backup", "total_median", "seconds", "(a) gen-1 backup time"),
              ("restore", "total_median", "seconds", "(b) gen-1 restore time"),
              ("backup", "files_copied_median", "files (log scale)", "(c) files copied, gen-1 backup")]
    for ax, (op, col, ylabel, title) in zip(axes, panels):
        x = t07[t07["op"] == op]
        for j, b in enumerate(BRANCHES):
            y = x[x["branch"] == b].set_index("strategy").loc[STRATEGIES]
            for xi, s, v in zip(xs + (j - 0.5) * w, STRATEGIES, y[col]):
                ax.bar(xi, v, w, color=COLORS[s] if b == "few_large" else to_rgba(COLORS[s], 0.45),
                       hatch=HATCH[s], edgecolor="white", lw=0.5)
        ax.set_xticks(xs, [SHORT[s] for s in STRATEGIES])
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(axis="x", visible=False)
        if col == "files_copied_median":
            ax.set_yscale("log")
    handles = [_bar_patch(s, f"{s} ({SHORT[s]})") for s in STRATEGIES]
    handles += [Patch(facecolor=INK2, label="few_large (solid)"), Patch(facecolor=INK2, alpha=0.45, label="many_small (light)")]
    _legend(fig, handles, 3)
    _finish(fig, out, "fig05_concentration", 0.17)


def restore_gen(df, info, out):
    r = df[(df["op"] == "restore") & (df["branch"] == "main")]
    fig, axes = _five(5.2)
    off = {"full": -0.12, "incremental": 0.0, "differential": 0.12}
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        x = r[r["dataset"] == d]
        for s in STRATEGIES:
            y = x[x["strategy"] == s].groupby("gen")["total_seconds"].agg(["median", "min", "max"])
            gx = y.index + off[s]
            ax.errorbar(gx, y["median"], yerr=[y["median"] - y["min"], y["max"] - y["median"]], color=COLORS[s],
                        marker=MARKERS[s], lw=1.3, elinewidth=0.8, capsize=2)
        ax.set_xticks(range(4), ["V0", "V1", "V2", "V3"])
        ax.set_ylim(bottom=0)
        ax.set_title(_label(info, d, i))
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("restore time (s)")
    handles = [Line2D([], [], color=COLORS[s], marker=MARKERS[s], label=s) for s in STRATEGIES]
    handles += [Line2D([], [], color=INK2, lw=0, marker="|", ms=8, label="error bar = min–max")]
    _legend(fig, handles, 4)
    _finish(fig, out, "fig06_restore_vs_generation", 0.06)


def restore_depth(t08, info, out):
    fig, axes = _five(5.2)
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        x = t08[t08["dataset"] == d]
        for s in ["incremental", "differential"]:
            y = x[x["strategy"] == s].sort_values("gen")
            ax.plot(y["chain_depth"], y["total_median_over_full"], color=COLORS[s], marker=MARKERS[s], lw=0, ms=5.5)
            for _, row in y[y["gen"] > 0].iterrows():
                ax.annotate(f"V{row['gen']}", (row["chain_depth"], row["total_median_over_full"]),
                            xytext=(5 if s == "incremental" else -5, 0), textcoords="offset points", va="center",
                            ha="left" if s == "incremental" else "right", fontsize=8, color=INK2)
        ax.axhline(1.0, color=COLORS["full"], lw=1, ls="--")
        ax.set_xticks([1, 2, 3, 4])
        ax.set_xlim(0.4, 4.6)
        ax.set_xlabel("chain depth")
        ax.set_title(_label(info, d, i))
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("restore time ÷ Full restore,\nsame gen")
    handles = [Line2D([], [], color=COLORS[s], marker=MARKERS[s], lw=0, label=s) for s in ["incremental", "differential"]]
    handles += [Line2D([], [], color=COLORS["full"], ls="--", label="full = 1")]
    _legend(fig, handles, 3)
    _finish(fig, out, "fig07_restore_vs_chain_depth", 0.05)


def failure_matrix(t10, info, out):
    datasets = list(dict.fromkeys(t10["dataset"]))
    fig, axes = plt.subplots(1, len(datasets), figsize=(WIDTH, 6.6))
    text = {"PASS": "✓ pass", "VERIFY FAIL": "✗ verify", "RESTORE ERROR": "✗ restore"}
    for k, (ax, d) in enumerate(zip(axes, datasets)):
        x = t10[t10["dataset"] == d].reset_index(drop=True)
        for i, row in x.iterrows():
            for j, s in enumerate(STRATEGIES):
                kind = row[s].split(" (")[0]
                ax.add_patch(plt.Rectangle((j + 0.04, i + 0.07), 0.92, 0.86, color=STATUS[kind], lw=0))
                ax.text(j + 0.5, i + 0.5, text[kind], ha="center", va="center", fontsize=8, color=STATUS_TEXT[kind])
        ax.set_xlim(0, len(STRATEGIES))
        ax.set_ylim(len(x), 0)
        ax.set_xticks(np.arange(len(STRATEGIES)) + 0.5, [SHORT[s] for s in STRATEGIES])
        ax.xaxis.tick_top()
        ax.set_yticks(np.arange(len(x)) + 0.5, [f"{r.scenario} V{r.gen}" for r in x.itertuples()])
        for b in range(4, len(x), 4):
            ax.axhline(b, color=INK, lw=0.8)
        ax.grid(False)
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.tick_params(length=0)
        ax.set_title(f"({LETTERS[k]}) {info[d]['dataset_id']} {d}", pad=16)
    handles = [Patch(facecolor=STATUS[k], label=f"{text[k]}{' error' if k == 'RESTORE ERROR' else ''}"
                     .replace("✗ verify", "✗ verify fail")) for k in STATUS]
    handles += [Line2D([], [], lw=0, label="F = full, I = incremental, D = differential")]
    _legend(fig, handles, 2)
    _finish(fig, out, "fig08_failure_matrix", 0.07)


def stability(rel):
    t0 = rel["ts_start"].min()
    fig, axes = plt.subplots(2, 1, figsize=(WIDTH, 4.6), sharex=True)
    spans = []
    for (d, b), g in rel.sort_values("seq").groupby(["dataset", "branch"], sort=False):
        lo = (g["ts_start"].min() - t0).total_seconds() / 3600
        hi = (g["ts_end"].max() - t0).total_seconds() / 3600
        code = {"few_large": "D3 few", "many_small": "D3 many"}.get(b, None)
        spans.append((lo, hi, code or g["dataset"].iloc[0]))
    for ax, op in zip(axes, ["backup", "restore"]):
        for k, (lo, hi, _) in enumerate(spans):
            if k % 2 == 0:
                ax.axvspan(lo, hi, color=GRID, alpha=0.6, lw=0)
        x = rel[(rel["gen"] == 0) & (rel["op"] == op)]
        for s in STRATEGIES:
            y = x[x["strategy"] == s]
            ax.plot((y["ts_start"] - t0).dt.total_seconds() / 3600, y["rel_to_group_median"], lw=0,
                    marker=MARKERS[s], color=COLORS[s], ms=3.5)
        ax.axhline(1.0, color=INK2, lw=0.8, ls="--")
        ax.set_ylabel(f"gen-0 {op}\n÷ group median")
    return spans, fig, axes


def stability_fig(rel, info, out):
    spans, fig, axes = stability(rel)
    for k, (lo, hi, name) in enumerate(spans):
        label = info[name]["dataset_id"] if name in info else name
        axes[0].text((lo + hi) / 2, 1.02 + (0.09 if k % 2 else 0), label, transform=axes[0].get_xaxis_transform(),
                     ha="center", va="bottom", fontsize=8, color=INK2)
    axes[0].set_title("(a) backups", loc="left", pad=22)
    axes[1].set_title("(b) restores", loc="left")
    axes[1].set_xlabel("hours since start of timed run")
    handles = [Line2D([], [], color=COLORS[s], marker=MARKERS[s], lw=0, label=s) for s in STRATEGIES]
    handles += [Patch(facecolor=GRID, label="shading alternates per dataset run")]
    _legend(fig, handles, 4)
    _finish(fig, out, "fig09_stability_over_time", 0.07)


def order_effect(rel, out):
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 2.8), sharey=True)
    for k, (ax, op) in enumerate(zip(axes, ["backup", "restore"])):
        x = rel[rel["op"] == op]
        data = [x[x["order_pos"] == p]["rel_to_group_median"].values for p in (1, 2, 3)]
        ax.boxplot(data, tick_labels=[f"{o}\nn={len(v)}" for o, v in zip(["1st", "2nd", "3rd"], data)], widths=0.45,
                   flierprops={"marker": "o", "ms": 2.5, "mfc": INK2, "mec": "none", "alpha": 0.6},
                   medianprops={"color": INK, "lw": 1.3}, boxprops={"color": INK2}, whiskerprops={"color": INK2},
                   capprops={"color": INK2})
        ax.axhline(1.0, color=INK2, lw=0.8, ls="--")
        ax.set_title(f"({LETTERS[k]}) {op}")
        ax.set_xlabel("position in repetition")
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel("time ÷ group median")
    _finish(fig, out, "fig10_order_effect", 0.0)


def j_scores(point, winners, info, stat, out):
    p = point[point["statistic"] == stat]
    wn = winners[winners["statistic"] == stat].set_index(["dataset", "scenario"])
    scenarios = list(dict.fromkeys(p["scenario"]))
    short = {"balanced": "bal.", "recovery-focused": "recov.", "storage-focused": "stor."}
    fig, axes = _five(5.4)
    w = 0.27
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        for g, sc in enumerate(scenarios):
            x = p[(p["dataset"] == d) & (p["scenario"] == sc)].set_index("strategy")
            row = wn.loc[(d, sc)]
            for k, s in enumerate(STRATEGIES):
                pos = g + (k - 1) * w
                ax.bar(pos, x.loc[s, "J"], w, color=COLORS[s], hatch=HATCH[s], edgecolor="white", lw=0.5)
            best = row["winner"].split("=")
            for s in best:
                k = STRATEGIES.index(s)
                ax.annotate(f"{row['winner_freq']:.0%}", (g + (k - 1) * w, x.loc[s, "J"]), xytext=(0, 2),
                            textcoords="offset points", ha="center", va="bottom", fontsize=8, color=INK, rotation=90)
        ax.axhline(1.0, color=COLORS["full"], lw=0.8, ls="--")
        ax.set_xticks(range(len(scenarios)), [short[s] for s in scenarios])
        ax.set_ylim(0, 1.45)
        ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0, 1.25])
        ax.set_title(_label(info, d, i))
        ax.grid(axis="x", visible=False)
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("J(s)")
    _legend(fig, [_bar_patch(s) for s in STRATEGIES], 3, y=0.06)
    fig.text(0.5, 0.0, "% above the winning bar = bootstrap winner frequency\n"
             "bal. = balanced, recov. = recovery-focused, stor. = storage-focused",
             ha="center", va="bottom", fontsize=8, color=INK2)
    _finish(fig, out, "fig11_j_scores", 0.12)


def pareto(point, info, stat, out):
    p = point[point["statistic"] == stat].drop_duplicates(["dataset", "strategy"])
    fig, axes = _five(5.4)
    place = {"full": ((-10, 12), "right"), "incremental": ((6, 20), "left"), "differential": ((14, -18), "left")}
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        x = p[p["dataset"] == d].set_index("strategy").loc[STRATEGIES]
        nd = _non_dominated(list(zip(x["T_b_s"], x["T_r_s"], x["S_bytes"])))
        for (s, row), keep in zip(x.iterrows(), nd):
            px, py = row["S_bytes"] / 1e9, row["T_r_s"]
            ax.plot(px, py, marker=MARKERS[s], ms=7, lw=0, color=COLORS[s], mfc=COLORS[s] if keep else "white", mew=1.3)
            off, ha = place[s]
            ax.annotate(f"{row['T_b_s']:.1f} s", (px, py), xytext=off, textcoords="offset points", ha=ha, va="center",
                        fontsize=8, color=INK2, arrowprops={"arrowstyle": "-", "color": AXIS, "lw": 0.6,
                                                             "shrinkA": 0, "shrinkB": 4})
        xs, ys = x["S_bytes"] / 1e9, x["T_r_s"]
        ax.set_xlim(-xs.max() * 0.05, xs.max() * 1.25)
        ax.set_ylim(ys.min() * 0.85, ys.max() * 1.12)
        ax.set_xlabel("S (GB)")
        ax.set_title(_label(info, d, i))
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("T_r (s)")
    handles = [Line2D([], [], color=COLORS[s], marker=MARKERS[s], lw=0, ms=6, label=s) for s in STRATEGIES]
    handles += [Line2D([], [], marker="o", lw=0, color=INK2, mfc="white", label="hollow = dominated"),
                Line2D([], [], lw=0, label="label = T_b")]
    _legend(fig, handles, 3)
    _finish(fig, out, "fig12_pareto", 0.08)


def simplex(cells, shares, scenarios, info, out):
    fig, axes = _five(5.0)
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        c = cells[cells["dataset"] == d]
        x, y = _bary(c["w_b"].values, c["w_r"].values, c["w_s"].values)
        win = list(c["winner"])
        for s in STRATEGIES + ["tie"]:
            m = np.array([(w == s) if s != "tie" else ("=" in w) for w in win])
            if m.any():
                ax.scatter(x[m], y[m], s=9, c=_winner_color(s if s != "tie" else "a=b"),
                           marker={"full": "o", "incremental": "s", "differential": "^", "tie": "D"}[s], linewidths=0)
        tri = np.array([[0, 0], [1, 0], [0.5, np.sqrt(3) / 2], [0, 0]])
        ax.plot(tri[:, 0], tri[:, 1], color=AXIS, lw=0.7)
        for name, sc in scenarios.items():
            w = sc["weights"]
            sx, sy = _bary(w["w_b"], w["w_r"], w["w_s"])
            ax.plot(sx, sy, marker="*", ms=8, color=INK, mec="white", mew=0.5)
        ax.text(0, -0.05, "w_b", ha="center", va="top", fontsize=8, color=INK2)
        ax.text(1, -0.05, "w_r", ha="center", va="top", fontsize=8, color=INK2)
        ax.text(0.5, np.sqrt(3) / 2 + 0.03, "w_s", ha="center", va="bottom", fontsize=8, color=INK2)
        sh = shares[shares["dataset"] == d].iloc[0]
        ax.text(0.5, -0.17, "  ".join(f"{SHORT[s]} {sh[f'share_{s}']:.0%}" for s in STRATEGIES), ha="center",
                va="top", fontsize=8, color=INK)
        ax.set_title(_label(info, d, i))
        ax.set_aspect("equal")
        ax.set_xlim(-0.06, 1.06)
        ax.set_ylim(-0.3, 0.95)
        ax.axis("off")
    handles = [Line2D([], [], lw=0, ms=5, color=COLORS[s], marker=MARKERS[s], label=f"{s} ({SHORT[s]}) wins")
               for s in STRATEGIES]
    handles += [Line2D([], [], marker="*", lw=0, ms=8, color=INK, label="scenario weights")]
    _legend(fig, handles, 2)
    _finish(fig, out, "fig13_weight_simplex", 0.08)


def sweep(sweep_df, thr, scenario, info, out, name, note=None):
    x = sweep_df[sweep_df["scenario"] == scenario]
    rto = np.sort(x["RTO_multiplier"].unique())
    smul = np.sort(x["S_multiplier"].unique())
    fig, axes = _five(5.6)
    dashes = {"full": (0, ()), "incremental": (0, (4, 1.5)), "differential": (0, (1, 1.2))}
    for i, (ax, d) in enumerate(zip(axes, DATASETS)):
        y = x[x["dataset"] == d].set_index(["RTO_multiplier", "S_multiplier"])
        img = np.ones((len(rto), len(smul), 4))
        for a, r in enumerate(rto):
            for b, s in enumerate(smul):
                img[a, b] = to_rgba(_winner_color(y.loc[(r, s), "winner"]))
        ds, dr = smul[1] - smul[0], rto[1] - rto[0]
        ext = (smul[0], smul[-1] + ds, rto[0], rto[-1] + dr)
        ax.imshow(img, origin="lower", aspect="auto", interpolation="nearest", extent=ext)
        t = thr[(thr["dataset"] == d)].set_index("strategy")
        for s in STRATEGIES:
            rx, sx = t.loc[s, "min_RTO_multiplier"], t.loc[s, "min_S_multiplier"]
            if sx <= ext[1] and rx <= ext[3]:
                ax.plot([sx, sx, ext[1]], [ext[3], rx, rx], color=INK, lw=0.9, ls=dashes[s])
        ax.set_xlim(ext[0], ext[1])
        ax.set_ylim(ext[2], ext[3])
        ax.set_xticks([0.4, 0.6, 0.8, 1.0, 1.2])
        ax.set_yticks([1.0, 1.25, 1.5, 1.75, 2.0])
        ax.set_xlabel("S_max ÷ S(Full)")
        ax.grid(False)
        ax.set_title(_label(info, d, i))
    for ax in (axes[0], axes[3]):
        ax.set_ylabel("RTO_max ÷ T_r(Full)")
    handles = [Patch(facecolor=COLORS[s], label=f"{s} wins") for s in STRATEGIES]
    handles += [Patch(facecolor=NONE, edgecolor=AXIS, label="none feasible")]
    handles += [Line2D([], [], color=INK, lw=0.9, ls=dashes[s], label=f"{s} feasible above/right") for s in STRATEGIES]
    _legend(fig, handles, 3, y=0.03 if note else 0.0)
    if note:
        fig.text(0.5, 0.005, note, ha="center", va="bottom", fontsize=8, color=INK2)
    _finish(fig, out, name, 0.14 if note else 0.11)


def _mb(v):
    return round(v / 1e6, 1)


def table_overview(info, df):
    rows = []
    for d in DATASETS:
        i = info[d]
        rows.append({"dataset": f"{i['dataset_id']} {d}", "files (V0)": f"{i['v0_files']:,}",
                     "directories": f"{i['v0_dirs']:,}", "symlinks": f"{i['v0_symlinks']:,}",
                     "D (MB)": f"{i['D'] / 1e6:,.1f}", "mean file (KB)": f"{i['D'] / i['v0_files'] / 1e3:,.1f}",
                     "repetitions": int(df[(df["dataset"] == d) & (df["branch"] == "main")]["rep"].nunique())})
    return pd.DataFrame(rows)


def table_v3(t04, t08, info):
    rows = []
    for d in DATASETS:
        for s in STRATEGIES:
            b = t04[(t04["dataset"] == d) & (t04["strategy"] == s) & (t04["gen"] == 3)].iloc[0]
            r = t08[(t08["dataset"] == d) & (t08["strategy"] == s) & (t08["gen"] == 3)].iloc[0]
            rows.append({"dataset": info[d]["dataset_id"], "strategy": s, "backup V3 (s)": round(b["total_median"], 2),
                         "bytes copied V3 (MB)": _mb(b["bytes_copied_median"]), "restore V3 (s)": round(r["total_median"], 2),
                         "chain depth": int(r["chain_depth"]), "restore ÷ Full": round(r["total_median_over_full"], 3)})
    return pd.DataFrame(rows)


def table_storage(t05, info):
    x = t05[t05["gen"] == 3]
    rows = []
    for d in DATASETS:
        for s in STRATEGIES:
            r = x[(x["dataset"] == d) & (x["strategy"] == s)].iloc[0]
            rows.append({"dataset": info[d]["dataset_id"], "strategy": s, "S apparent (MB)": _mb(r["S_apparent"]),
                         "S apparent ÷ D": round(r["S_apparent_over_D"], 3), "S allocated (MB)": _mb(r["S_allocated"]),
                         "S allocated ÷ D": round(r["S_allocated_over_D"], 3),
                         "allocated ÷ apparent": round(r["allocated_over_apparent"], 3)})
    return pd.DataFrame(rows)


def table_winners(winners, info, primary):
    w = winners.set_index(["statistic", "dataset", "scenario"])["winner"]
    rows = []
    for r in winners[winners["statistic"] == primary].itertuples():
        alt = " / ".join(w[(st, r.dataset, r.scenario)] for st in ("mean", "p75"))
        rows.append({"dataset": info[r.dataset]["dataset_id"], "scenario": r.scenario, "winner": r.winner,
                     "bootstrap %": round(100 * r.winner_freq, 1), "J full": f"{r.J_full:.4f}",
                     "J incremental": f"{r.J_incremental:.4f}", "J differential": f"{r.J_differential:.4f}",
                     "winner mean / p75": alt})
    return pd.DataFrame(rows)


def table_thresholds(thr, info, primary):
    x = thr[thr["statistic"] == primary]
    rows = []
    for r in x.itertuples():
        rows.append({"dataset": info[r.dataset]["dataset_id"], "strategy": r.strategy,
                     "T_b ÷ Full": round(r.T_b_over_full, 3), "min RTO_max ÷ T_r(Full)": round(r.min_RTO_multiplier, 3),
                     "min S_max ÷ S(Full)": round(r.min_S_multiplier, 3), "verified": "yes" if r.eligible else "no"})
    return pd.DataFrame(rows)


def table_failures(trade, info):
    x = trade[trade["F0_points_lost"] != "not tested"]
    rows = []
    for r in x.itertuples():
        rows.append({"dataset": info[r.dataset]["dataset_id"], "strategy": r.strategy,
                     **{f"F{k}": getattr(r, f"F{k}_points_lost") for k in range(5)}})
    return pd.DataFrame(rows)


CAPTIONS = {
    "fig01_backup_time_split": "Backup time per generation for each dataset and strategy, as the median of 5 repetitions. Each bar is split into scan time (lighter) and transfer time (darker); the vertical line spans the minimum to maximum total time.",
    "fig02_bytes_vs_footprint": "Median bytes copied by incremental and differential backups at V1–V3 for each dataset, with the actual cumulative change footprint and the newly selected footprint of each transition. Full copies all D bytes at every generation (Table 2).",
    "fig03_storage": "Cumulative storage S (repository plus manifests) after each backup, divided by the dataset size D, in apparent bytes (solid) and allocated bytes (dotted).",
    "fig04_workload_comparison": "(a) Throughput and (b) file rate of the gen-0 Full backup per dataset; (c) median incremental and differential backup time at V1–V3 divided by the median Full backup time of the same generation.",
    "fig05_concentration": "Concentration runs on D3 mixed with the same 150 MB footprint placed in a few large files or many small files: median gen-1 backup time, median gen-1 restore time and median number of files copied by the gen-1 backup.",
    "fig06_restore_vs_generation": "Restore time for each recovery point V0–V3 per dataset and strategy: median of 5 repetitions with minimum–maximum error bars. Points are offset horizontally per strategy.",
    "fig07_restore_vs_chain_depth": "Median restore time of incremental and differential divided by the median Full restore time at the same recovery point, plotted against the number of backup sets read (chain depth).",
    "fig08_failure_matrix": "Failure tests on D1 document_heavy and D4 django_6_1_4: outcome of restoring and verifying each recovery point V0–V3 under F0 (no failure), F1 (repository gen 1 deleted), F2 (repository gen 0 deleted), F3 (one file corrupted in the gen-1 payload) and F4 (one live file corrupted before the gen-3 backup, size and mtime unchanged).",
    "fig09_stability_over_time": "Time of each gen-0 backup (a) and gen-0 restore (b) divided by the median of the same operation, plotted against hours since the start of the timed run. Shading marks consecutive dataset runs.",
    "fig10_order_effect": "Time of every operation divided by the median of the same operation (dataset, branch, strategy, operation and generation), grouped by the position of the strategy within its repetition.",
    "fig11_j_scores": "J(s) per dataset, scenario and strategy, using medians per generation and the worst generation. Full = 1 by construction. The percentage above the winning bar is the share of 2,000 paired bootstrap resamples with the same winner.",
    "fig12_pareto": "Worst-case restore time T_r against storage S after gen 3 for each strategy, with the worst-case backup time T_b as label (medians per generation). Hollow markers are dominated in (T_b, T_r, S).",
    "fig13_weight_simplex": "Winning strategy for each of the 231 weight sets (step 0.05) of (w_b, w_r, w_s), with the three scenario weight sets marked by stars (storage-focused at the top, balanced at the centre, recovery-focused towards w_r). The share of weight sets won by each strategy is given below each panel.",
    "fig14_limit_sweep_balanced": "Limit sweep with balanced weights: winning strategy for RTO_max from 1.0 to 2.0 × T_r(Full) and S_max from 0.3 to 1.2 × S(Full), with W_max = T_b(Full) and J normalised by Full. Lines mark the exact feasibility thresholds of each strategy. The storage-focused sweep gives the same winner in every cell.",
    "fig15_limit_sweep_recovery-focused": "Limit sweep with recovery-focused weights, on the same grid and with the same threshold lines as the balanced sweep.",
    "table01_datasets": "Dataset overview: number of regular files, directories and symlinks in V0, total size D, mean file size, and repetitions of the timed run.",
    "table02_v3_medians": "Median backup time, bytes copied and restore time at V3 for each dataset and strategy, with the restore chain depth and the restore time divided by Full's median restore time at the same generation (V3).",
    "table03_storage_gen3": "Storage S (repository plus manifests) after gen 3 in apparent and allocated bytes, divided by D, and the allocated-to-apparent ratio.",
    "table04_j_winners": "J(s) winners per dataset and scenario (medians per generation), bootstrap winner frequency over 2,000 paired resamples, the J value of each strategy, and the winners obtained with the mean and the 75th percentile.",
    "table05_thresholds": "T_b relative to Full and the smallest RTO_max and S_max multipliers (relative to Full) at which each strategy becomes feasible, computed from exact ratios of medians. All ratios are against Full's worst generation: T_b over gens 1–3 and T_r over gens 0–3; S is after gen 3.",
    "table06_failures": "Recovery points lost (restore error or verification failure) out of 4 for each failure scenario F0–F4, dataset and strategy.",
}

TABLE_TITLES = {
    "table01_datasets": "Dataset overview",
    "table02_v3_medians": "Backup and restore medians at V3",
    "table03_storage_gen3": "Storage after gen 3",
    "table04_j_winners": "J(s) winners with bootstrap frequency",
    "table05_thresholds": "Feasibility thresholds",
    "table06_failures": "Failure tests: recovery points lost of 4",
}


def build(df, info, t, rel, jm, cfg, out):
    out.mkdir(parents=True, exist_ok=True)
    fdir, tdir = out / "figures", out / "tables"
    primary = cfg["across_reps"]["primary"]
    with plt.rc_context(RC):
        backup_split(df, info, fdir)
        bytes_footprint(t["t04"], info, fdir)
        storage(t["t05"], info, fdir)
        workload(t["t06"], t["t04"], info, fdir)
        concentration(t["t07"], fdir)
        restore_gen(df, info, fdir)
        restore_depth(t["t08"], info, fdir)
        failure_matrix(t["t10"], info, fdir)
        stability_fig(rel, info, fdir)
        order_effect(rel, fdir)
        j_scores(jm["point"], jm["winners"], info, primary, fdir)
        pareto(jm["point"], info, primary, fdir)
        simplex(jm["simplex_cells"], jm["simplex_shares"], cfg["scenarios"], info, fdir)
        thr = jm["thresholds"][jm["thresholds"]["statistic"] == primary]
        sweep(jm["sweep"], thr, "balanced", info, fdir, "fig14_limit_sweep_balanced",
              note="The storage-focused sweep gives the same winner in every cell.")
        sweep(jm["sweep"], thr, "recovery-focused", info, fdir, "fig15_limit_sweep_recovery-focused")
    report_tables = {
        "table01_datasets": table_overview(info, df),
        "table02_v3_medians": table_v3(t["t04"], t["t08"], info),
        "table03_storage_gen3": table_storage(t["t05"], info),
        "table04_j_winners": table_winners(jm["winners"], info, primary),
        "table05_thresholds": table_thresholds(jm["thresholds"], info, primary),
        "table06_failures": table_failures(jm["tradeoff"], info),
    }
    for name, frame in report_tables.items():
        assert len(frame.columns) <= 8, name
        tables.write(frame, tdir, name, TABLE_TITLES[name])
    lines = []
    for name, cap in CAPTIONS.items():
        kind = "figures" if name.startswith("fig") else "tables"
        ext = "png" if kind == "figures" else "md"
        lines += [f"## {name}", "", f"File: `{kind}/{name}.{ext}`", "", cap, ""]
    (out / "captions.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
