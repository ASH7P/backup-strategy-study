import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from .load import BRANCHES, DATASETS, FOOTPRINT_LABELS, STRATEGIES

COLORS = {"full": "#257de0", "incremental": "#f47230", "differential": "#00b894"}
MARKERS = {"full": "o", "incremental": "s", "differential": "^"}
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
STATUS = {"PASS": "#0aac23", "VERIFY FAIL": "#f18a59", "RESTORE ERROR": "#dc3c3d"}
STATUS_TEXT = {"PASS": "#ffffff", "VERIFY FAIL": "#0b0b0b", "RESTORE ERROR": "#ffffff"}

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 8,
    "axes.edgecolor": AXIS,
    "axes.labelcolor": INK2,
    "axes.titlecolor": INK,
    "axes.titlesize": 9,
    "axes.grid": True,
    "axes.axisbelow": True,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "grid.color": GRID,
    "grid.linewidth": 0.6,
    "xtick.color": INK2,
    "ytick.color": INK2,
    "legend.frameon": False,
    "lines.linewidth": 1.5,
    "lines.markersize": 5,
    "hatch.linewidth": 0.8,
    "svg.hashsalt": "analysis",
})


def _save(fig, out_dir, name):
    out_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_dir / f"{name}.png", dpi=300, metadata={"Software": None})
    fig.savefig(out_dir / f"{name}.pdf", metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)


def _title(fig, n, text):
    fig.suptitle(f"Figure {n}. {text}", x=0.01, ha="left", fontsize=10, color=INK, fontweight="bold")


def _label(info, d):
    return f"{info[d]['dataset_id']} {d}"


def _strategy_legend(fig, extra=(), ncol=None):
    handles = [Line2D([], [], color=COLORS[s], marker=MARKERS[s], lw=1.5, label=s) for s in STRATEGIES]
    handles += list(extra)
    fig.legend(handles=handles, loc="lower center", ncol=ncol or len(handles), bbox_to_anchor=(0.5, 0.0))


def _panels(n, width=13, height=3.4):
    fig, axes = plt.subplots(1, n, figsize=(width, height))
    return fig, np.atleast_1d(axes)


def backup_time_split(df, info, out_dir, n):
    b = df[(df["op"] == "backup") & (df["branch"] == "main")]
    fig, axes = _panels(len(DATASETS))
    w = 0.26
    for ax, d in zip(axes, DATASETS):
        x = b[b["dataset"] == d]
        for i, s in enumerate(STRATEGIES):
            for g in range(4):
                y = x[(x["strategy"] == s) & (x["gen"] == g)]
                scan, tr = y["scan_seconds"].median(), y["transfer_seconds"].median()
                pos = g + (i - 1) * w
                ax.bar(pos, scan, w, color=to_rgba(COLORS[s], 0.4), edgecolor="white", linewidth=0.6)
                ax.bar(pos, tr, w, bottom=scan, color=COLORS[s], edgecolor="white", linewidth=0.6)
                tot = y["total_seconds"]
                med = tot.median()
                ax.plot([pos, pos], [tot.min(), tot.max()], color=INK2, lw=0.8)
                ax.plot(pos, med, marker="_", color=INK, ms=4)
        ax.set_xticks(range(4), ["V0", "V1\n≈5%", "V2\n≈15%", "V3\n≈30%"])
        ax.set_title(_label(info, d))
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel("backup time (s), median")
    extra = [Patch(facecolor=to_rgba(INK2, 0.4), label="scan (lighter)"), Patch(facecolor=INK2, label="transfer"),
             Line2D([], [], color=INK2, lw=0.8, label="min–max of total")]
    handles = [Patch(facecolor=COLORS[s], label=s) for s in STRATEGIES] + extra
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), bbox_to_anchor=(0.5, 0.0))
    _title(fig, n, "Backup time per generation, split into scan and transfer (median of 5 repetitions)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_backup_time_split")


def bytes_vs_footprint(t04, info, out_dir, n):
    fig, axes = _panels(len(DATASETS))
    w = 0.26
    for ax, d in zip(axes, DATASETS):
        x = t04[(t04["dataset"] == d) & (t04["gen"] > 0)]
        for i, s in enumerate(["incremental", "differential"]):
            y = x[x["strategy"] == s].sort_values("gen")
            ax.bar(y["gen"] + (i - 0.5) * w, y["bytes_copied_median"] / 1e6, w, color=COLORS[s],
                   edgecolor="white", linewidth=0.6)
        f = x[x["strategy"] == "full"].sort_values("gen")
        ax.plot(f["gen"], f["footprint_actual_cumulative_bytes"] / 1e6, color=INK, marker="D", lw=1.2, ms=4)
        ax.plot(f["gen"], f["footprint_newly_selected_bytes"] / 1e6, color=INK2, marker="v", lw=1.2, ls="--", ms=4)
        ax.set_xticks([1, 2, 3], [f"V{g}\n{FOOTPRINT_LABELS[g]}" for g in (1, 2, 3)])
        ax.set_title(_label(info, d))
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel("MB (10⁶ bytes)")
    handles = [Patch(facecolor=COLORS[s], label=f"{s}: bytes copied") for s in ["incremental", "differential"]]
    handles += [Line2D([], [], color=INK, marker="D", lw=1.2, label="actual cumulative footprint"),
                Line2D([], [], color=INK2, marker="v", ls="--", lw=1.2, label="newly selected footprint")]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), bbox_to_anchor=(0.5, 0.0))
    _title(fig, n, "Bytes copied by incremental and differential backups vs actual change footprint (median of 5 repetitions;"
           " Full copies all of D every generation, Table 4)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_bytes_vs_footprint")


def repo_size(t05, info, out_dir, n):
    fig, axes = _panels(len(DATASETS))
    for ax, d in zip(axes, DATASETS):
        x = t05[t05["dataset"] == d]
        for s in STRATEGIES:
            y = x[x["strategy"] == s].sort_values("gen")
            ax.plot(y["gen"], y["S_apparent_over_D"], color=COLORS[s], marker=MARKERS[s])
            ax.plot(y["gen"], y["S_allocated_over_D"], color=COLORS[s], marker=MARKERS[s], ls=":", lw=1.2,
                    mfc="white")
        ax.set_xticks(range(4), ["V0", "V1", "V2", "V3"])
        ax.set_title(_label(info, d))
        ax.set_ylim(bottom=0)
    axes[0].set_ylabel("S = repository + manifests, ÷ D")
    extra = [Line2D([], [], color=INK2, lw=1.5, label="apparent bytes"),
             Line2D([], [], color=INK2, lw=1.2, ls=":", marker="o", mfc="white", label="allocated bytes")]
    _strategy_legend(fig, extra)
    _title(fig, n, "Cumulative storage S after each backup, relative to dataset size D")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_repository_size")


def workload(t06, t04, info, out_dir, n):
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.6))
    labels = [f"{info[d]['dataset_id']}\n{d.split('_')[0]}" for d in DATASETS]
    xs = np.arange(len(DATASETS))
    t06 = t06.set_index("dataset").loc[DATASETS]
    axes[0].bar(xs, t06["gen0_backup_MBps"], 0.5, color=COLORS["full"], edgecolor="white")
    axes[0].set_ylabel("MB/s")
    axes[0].set_title("(a) gen-0 Full backup throughput")
    axes[1].bar(xs, t06["gen0_backup_files_per_s"], 0.5, color=COLORS["full"], edgecolor="white")
    axes[1].set_ylabel("files/s")
    axes[1].set_title("(b) gen-0 Full backup file rate")
    w = 0.13
    for j, s in enumerate(["incremental", "differential"]):
        for g in (1, 2, 3):
            vals = []
            for d in DATASETS:
                r = t04[(t04["dataset"] == d) & (t04["gen"] == g)].set_index("strategy")["total_median"]
                vals.append(r[s] / r["full"])
            k = j * 3 + (g - 1)
            axes[2].bar(xs + (k - 2.5) * w, vals, w, color=to_rgba(COLORS[s], 0.45 + 0.275 * (g - 1)),
                        edgecolor="white", linewidth=0.5, label=f"{s} V{g} ({FOOTPRINT_LABELS[g]})")
    axes[2].axhline(1.0, color=COLORS["full"], lw=1.2, ls="--", label="full = 1")
    axes[2].set_ylabel("backup time ÷ Full backup time, same gen")
    axes[2].set_title("(c) backup time relative to Full (medians)")
    axes[2].set_ylim(0, 1.45)
    axes[2].legend(ncol=2, fontsize=6.5, loc="upper center")
    for ax in axes:
        ax.set_xticks(xs, labels, fontsize=7)
        ax.grid(axis="x", visible=False)
    _title(fig, n, "Workload comparison across datasets (medians of 5 repetitions)")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_workload_comparison")


def concentration(t07, out_dir, n):
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6))
    w = 0.36
    xs = np.arange(len(STRATEGIES))
    panels = [("backup", "total_median", "seconds", "(a) gen-1 backup time"),
              ("restore", "total_median", "seconds", "(b) gen-1 restore time"),
              ("backup", "files_copied_median", "files", "(c) files copied by gen-1 backup")]
    for ax, (op, col, ylabel, title) in zip(axes, panels):
        x = t07[t07["op"] == op]
        for j, b in enumerate(BRANCHES):
            y = x[x["branch"] == b].set_index("strategy").loc[STRATEGIES]
            ax.bar(xs + (j - 0.5) * w, y[col], w, color=[COLORS[s] for s in STRATEGIES],
                   edgecolor="white", linewidth=0.6, hatch="////" if b == "many_small" else None)
            for xi, v in zip(xs + (j - 0.5) * w, y[col]):
                ax.annotate(f"{v:,.0f}" if col == "files_copied_median" else f"{v:.1f}", (xi, v),
                            ha="center", va="bottom", fontsize=6.5, color=INK, xytext=(0, 1),
                            textcoords="offset points")
        ax.set_xticks(xs, STRATEGIES)
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(axis="x", visible=False)
        if col == "files_copied_median":
            ax.set_yscale("log")
    handles = [Patch(facecolor=COLORS[s], label=s) for s in STRATEGIES]
    handles += [Patch(facecolor="white", edgecolor=INK2, label="few_large"),
                Patch(facecolor="white", edgecolor=INK2, hatch="////", label="many_small")]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), bbox_to_anchor=(0.5, 0.0))
    _title(fig, n, "Change concentration on mixed: same 150 MB footprint in few large vs many small files (medians)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_concentration")


def restore_vs_gen(df, info, out_dir, n):
    r = df[(df["op"] == "restore") & (df["branch"] == "main")]
    fig, axes = _panels(len(DATASETS))
    for ax, d in zip(axes, DATASETS):
        x = r[r["dataset"] == d]
        for s in STRATEGIES:
            y = x[x["strategy"] == s].groupby("gen").agg(
                med=("total_seconds", "median"), lo=("total_seconds", "min"), hi=("total_seconds", "max"),
                depth=("chain_depth", "first"))
            ax.fill_between(y.index, y["lo"], y["hi"], color=COLORS[s], alpha=0.15, lw=0)
            ax.plot(y.index, y["med"], color=COLORS[s], marker=MARKERS[s])
            if s == "incremental":
                for g, row in y.iterrows():
                    ax.annotate(f"d={int(row['depth'])}", (g, row["med"]), xytext=(0, 5),
                                textcoords="offset points", ha="center", fontsize=6.5, color=INK2)
        ax.set_xticks(range(4), ["V0", "V1", "V2", "V3"])
        ax.set_title(_label(info, d))
        ax.set_ylim(bottom=0)
    axes[0].set_ylabel("restore time (s), median")
    extra = [Patch(facecolor=to_rgba(INK2, 0.15), label="min–max band"),
             Line2D([], [], lw=0, label="d = incremental chain depth")]
    _strategy_legend(fig, extra)
    _title(fig, n, "Restore time per recovery point (median of 5 repetitions)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_restore_vs_generation")


def restore_vs_depth(t08, info, out_dir, n):
    fig, axes = _panels(len(DATASETS))
    for ax, d in zip(axes, DATASETS):
        x = t08[t08["dataset"] == d]
        for s in STRATEGIES:
            y = x[x["strategy"] == s].sort_values("gen")
            ax.plot(y["chain_depth"], y["total_median_over_full"], color=COLORS[s], marker=MARKERS[s], lw=0,
                    ms=6 if s != "full" else 5, mfc=COLORS[s] if s != "full" else "white")
            for _, row in y.iterrows():
                if s != "full" and row["gen"] > 0:
                    ax.annotate(f"V{row['gen']}", (row["chain_depth"], row["total_median_over_full"]),
                                xytext=(5 if s == "incremental" else -12, -2), textcoords="offset points",
                                fontsize=6.5, color=INK2)
        ax.axhline(1.0, color=COLORS["full"], lw=1, ls="--")
        ax.set_xticks([1, 2, 3, 4])
        ax.set_xlim(0.5, 4.5)
        ax.set_xlabel("chain depth (sets read)")
        ax.set_title(_label(info, d))
    axes[0].set_ylabel("restore time ÷ Full restore, same gen")
    _strategy_legend(fig)
    _title(fig, n, "Restore time relative to Full at the same recovery point, by chain depth (medians)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_restore_vs_chain_depth")


def failure_matrix(t10, out_dir, n):
    datasets = list(dict.fromkeys(t10["dataset"]))
    fig, axes = plt.subplots(1, len(datasets), figsize=(11, 7.2))
    axes = np.atleast_1d(axes)
    for ax, d in zip(axes, datasets):
        x = t10[t10["dataset"] == d].reset_index(drop=True)
        for i, row in x.iterrows():
            for j, s in enumerate(STRATEGIES):
                cell = row[s]
                kind = cell.split(" (")[0]
                ax.add_patch(plt.Rectangle((j + 0.04, i + 0.06), 0.92, 0.88, color=STATUS[kind], lw=0))
                text = {"PASS": "✓ pass", "VERIFY FAIL": "✗ verify fail", "RESTORE ERROR": "✗ restore error"}[kind]
                ax.text(j + 0.5, i + 0.5, text, ha="center", va="center", fontsize=6.5, color=STATUS_TEXT[kind])
        ax.set_xlim(0, len(STRATEGIES))
        ax.set_ylim(len(x), 0)
        ax.set_xticks(np.arange(len(STRATEGIES)) + 0.5, STRATEGIES)
        ax.xaxis.tick_top()
        ax.set_yticks(np.arange(len(x)) + 0.5, [f"{r.scenario}  V{r.gen}" for r in x.itertuples()], fontsize=7)
        for k in range(4, len(x), 4):
            ax.axhline(k, color=INK, lw=0.8)
        ax.grid(False)
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.tick_params(length=0)
        ax.set_title(d, pad=18)
    notes = ("F0 no failure · F1 repo gen 1 deleted · F2 repo gen 0 deleted · "
             "F3 one file in gen-1 payload corrupted · F4 live file corrupted before gen-3 backup")
    fig.text(0.5, 0.01, notes, ha="center", fontsize=7, color=INK2)
    _title(fig, n, "Failure tests: restore and verification outcome per recovery point (untimed)")
    fig.tight_layout(rect=(0, 0.03, 1, 0.96))
    _save(fig, out_dir, f"fig{n:02d}_failure_matrix")


def _dataset_spans(ax, ops, t0):
    for i, ((d, b), g) in enumerate(ops.sort_values("seq").groupby(["dataset", "branch"], sort=False)):
        lo = (g["ts_start"].min() - t0).total_seconds() / 3600
        hi = (g["ts_end"].max() - t0).total_seconds() / 3600
        if i % 2 == 0:
            ax.axvspan(lo, hi, color=GRID, alpha=0.5, lw=0)
        ax.text((lo + hi) / 2, 1.0, d if b == "main" else f"{d}/{b}", transform=ax.get_xaxis_transform(),
                ha="center", va="bottom", fontsize=6, color=INK2, rotation=20)


def stability(rel, out_dir, n):
    t0 = rel["ts_start"].min()
    fig, axes = plt.subplots(2, 1, figsize=(12, 6.4), sharex=True)
    for ax, op in zip(axes, ["backup", "restore"]):
        x = rel[(rel["gen"] == 0) & (rel["op"] == op)]
        _dataset_spans(ax, rel, t0)
        for s in STRATEGIES:
            y = x[x["strategy"] == s]
            hours = (y["ts_start"] - t0).dt.total_seconds() / 3600
            ax.plot(hours, y["rel_to_group_median"], lw=0, marker=MARKERS[s], color=COLORS[s], ms=4)
        ax.axhline(1.0, color=INK2, lw=0.8, ls="--")
        ax.set_ylabel(f"gen-0 {op} time ÷ group median")
    axes[1].set_xlabel("hours since start of timed run")
    _strategy_legend(fig)
    _title(fig, n, "Stability over the run: identical gen-0 operations relative to their group median")
    fig.tight_layout(rect=(0, 0.05, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_stability_over_time")


def order_effect(rel, out_dir, n):
    fig, axes = plt.subplots(1, 2, figsize=(8, 3.4), sharey=True)
    for ax, op in zip(axes, ["backup", "restore"]):
        x = rel[rel["op"] == op]
        data = [x[x["order_pos"] == p]["rel_to_group_median"].values for p in (1, 2, 3)]
        ax.boxplot(data, tick_labels=[f"{o}\nn={len(v)}" for o, v in zip(["1st", "2nd", "3rd"], data)], widths=0.45,
                   flierprops={"marker": "o", "ms": 3, "mfc": INK2, "mec": "none", "alpha": 0.6},
                   medianprops={"color": INK, "lw": 1.5}, boxprops={"color": INK2}, whiskerprops={"color": INK2},
                   capprops={"color": INK2})
        ax.axhline(1.0, color=INK2, lw=0.8, ls="--")
        ax.set_xlabel("position of the strategy in its repetition")
        ax.set_title(op)
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel("time ÷ median of same operation (all reps)")
    _title(fig, n, "Strategy-order effect (box = IQR, whiskers = 1.5 IQR, dots = beyond)")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    _save(fig, out_dir, f"fig{n:02d}_order_effect")


TIE, NONE = "#9c9c9c", "#ffffff"
SHORT = {"full": "F", "incremental": "I", "differential": "D"}


def _winner_color(w):
    if w == "none":
        return NONE
    if "=" in w:
        return TIE
    return COLORS[w]


def j_scores(point, winners, info, stat, out_dir, n):
    p = point[point["statistic"] == stat]
    wn = winners[winners["statistic"] == stat].set_index(["dataset", "scenario"])
    scenarios = list(dict.fromkeys(p["scenario"]))
    fig, axes = _panels(len(DATASETS), height=3.8)
    w = 0.26
    for ax, d in zip(axes, DATASETS):
        for i, sc in enumerate(scenarios):
            x = p[(p["dataset"] == d) & (p["scenario"] == sc)].set_index("strategy")
            row = wn.loc[(d, sc)]
            for k, s in enumerate(STRATEGIES):
                pos = i + (k - 1) * w
                el = bool(x.loc[s, "eligible"])
                ax.bar(pos, x.loc[s, "J"], w, color=COLORS[s] if el else "white", edgecolor=COLORS[s] if not el else "white",
                       hatch=None if el else "////", linewidth=0.6)
                if s in row["winner"].split("="):
                    ax.annotate(f"★\n{row['winner_freq']:.0%}", (pos, x.loc[s, "J"]), xytext=(0, 1),
                                textcoords="offset points", ha="center", va="bottom", fontsize=6.5, color=INK)
        ax.axhline(1.0, color=COLORS["full"], lw=0.8, ls="--")
        ax.set_xticks(range(len(scenarios)), [s.replace("-", "-\n") for s in scenarios], fontsize=7)
        ax.set_ylim(0, 1.25)
        ax.set_title(_label(info, d))
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel(f"J(s), {stat} over repetitions")
    handles = [Patch(facecolor=COLORS[s], label=s) for s in STRATEGIES]
    handles += [Line2D([], [], lw=0, label="★ winner, % = bootstrap winner frequency (2,000 resamples)")]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), bbox_to_anchor=(0.5, 0.0))
    _title(fig, n, f"J(s) per dataset and scenario (Full = 1 by construction; {stat} per generation, worst generation)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_j_scores_{stat}")


def _non_dominated(pts):
    keep = []
    for i, a in enumerate(pts):
        dominated = any(all(b[k] <= a[k] for k in range(3)) and any(b[k] < a[k] for k in range(3))
                        for j, b in enumerate(pts) if j != i)
        keep.append(not dominated)
    return keep


def pareto(point, info, stat, out_dir, n):
    p = point[(point["statistic"] == stat)].drop_duplicates(["dataset", "strategy"])
    fig, axes = _panels(len(DATASETS), height=3.6)
    for ax, d in zip(axes, DATASETS):
        x = p[p["dataset"] == d].set_index("strategy").loc[STRATEGIES]
        pts = list(zip(x["T_b_s"], x["T_r_s"], x["S_bytes"]))
        nd = _non_dominated(pts)
        for (s, row), keep in zip(x.iterrows(), nd):
            ax.plot(row["S_bytes"] / 1e9, row["T_r_s"], marker=MARKERS[s], ms=9, lw=0, color=COLORS[s],
                    mfc=COLORS[s] if keep else "white", mew=1.5)
            off, ha = {"full": ((8, -3), "left"), "incremental": ((0, 9), "center"),
                       "differential": ((0, -15), "center")}[s]
            ax.annotate(f"T_b {row['T_b_s']:.2f} s", (row["S_bytes"] / 1e9, row["T_r_s"]), xytext=off,
                        textcoords="offset points", fontsize=6.5, color=INK2, ha=ha)
        ax.set_title(_label(info, d))
        ax.set_xlabel("S after gen 3 (GB, apparent)")
        xs = x["S_bytes"] / 1e9
        ax.set_xlim(0, xs.max() * 1.4)
        ys = x["T_r_s"]
        ax.set_ylim(ys.min() * 0.85, ys.max() * 1.1)
    axes[0].set_ylabel("T_r, worst recovery point (s)")
    extra = [Line2D([], [], marker="o", lw=0, color=INK2, label="filled = non-dominated in (T_b, T_r, S)"),
             Line2D([], [], marker="o", lw=0, color=INK2, mfc="white", label="hollow = dominated")]
    _strategy_legend(fig, extra)
    _title(fig, n, f"Trade-off between restore time and storage ({stat} per generation, worst generation)")
    fig.tight_layout(rect=(0, 0.08, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_pareto")


def _bary(wb, wr, ws):
    return wr + ws / 2, ws * np.sqrt(3) / 2


def simplex(cells, shares, scenarios, info, out_dir, n):
    fig, axes = _panels(len(DATASETS), height=3.7)
    for ax, d in zip(axes, DATASETS):
        c = cells[cells["dataset"] == d]
        x, y = _bary(c["w_b"].values, c["w_r"].values, c["w_s"].values)
        cols = [_winner_color(w) for w in c["winner"]]
        ax.scatter(x, y, s=22, c=cols, marker="h", linewidths=0.3, edgecolors="white")
        tri = np.array([[0, 0], [1, 0], [0.5, np.sqrt(3) / 2], [0, 0]])
        ax.plot(tri[:, 0], tri[:, 1], color=AXIS, lw=0.8)
        for name, sc in scenarios.items():
            w = sc["weights"]
            sx, sy = _bary(w["w_b"], w["w_r"], w["w_s"])
            ax.plot(sx, sy, marker="*", ms=8, color=INK, mec="white", mew=0.6)
            ax.annotate(name.split("-")[0], (sx, sy), xytext=(4, 3), textcoords="offset points", fontsize=6,
                        color=INK)
        ax.text(-0.03, -0.06, "w_b = 1", ha="left", va="top", fontsize=6.5, color=INK2)
        ax.text(1.03, -0.06, "w_r = 1", ha="right", va="top", fontsize=6.5, color=INK2)
        ax.text(0.5, np.sqrt(3) / 2 + 0.04, "w_s = 1", ha="center", va="bottom", fontsize=6.5, color=INK2)
        sh = shares[shares["dataset"] == d].iloc[0]
        txt = "  ".join(f"{SHORT[s]} {sh[f'share_{s}']:.0%}" for s in STRATEGIES)
        if sh["tied_points"]:
            txt += f"  tie {sh['share_tie']:.0%}"
        ax.text(0.5, -0.2, txt, ha="center", va="top", fontsize=7, color=INK)
        ax.set_title(_label(info, d))
        ax.set_aspect("equal")
        ax.set_xlim(-0.08, 1.08)
        ax.set_ylim(-0.3, 1.0)
        ax.axis("off")
    handles = [Line2D([], [], marker="h", lw=0, ms=7, color=COLORS[s], label=f"{s} ({SHORT[s]}) wins") for s in STRATEGIES]
    handles += [Line2D([], [], marker="h", lw=0, ms=7, color=TIE, label="tie"),
                Line2D([], [], marker="*", lw=0, ms=8, color=INK, label="scenario weights")]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), bbox_to_anchor=(0.5, 0.0))
    _title(fig, n, "Winner over the weight simplex (231 weight sets, step 0.05; share of the triangle won below each panel)")
    fig.tight_layout(rect=(0, 0.07, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_weight_simplex")


def limit_sweep(sweep, thresholds, scenario, info, out_dir, n):
    x = sweep[sweep["scenario"] == scenario]
    rto = np.sort(x["RTO_multiplier"].unique())
    smul = np.sort(x["S_multiplier"].unique())
    fig, axes = _panels(len(DATASETS), width=16, height=4.6)
    for ax, d in zip(axes, DATASETS):
        y = x[x["dataset"] == d].set_index(["RTO_multiplier", "S_multiplier"])
        img = np.ones((len(rto), len(smul), 4))
        for i, r in enumerate(rto):
            for j, s in enumerate(smul):
                cell = y.loc[(r, s)]
                img[i, j] = to_rgba(_winner_color(cell["winner"]))
                ax.text(j, i, "" if cell["feasible"] == "-" else cell["feasible"], ha="center", va="center",
                        fontsize=3.6, color="#ffffff" if cell["winner"] != "none" else INK2)
        ax.imshow(img, origin="lower", aspect="auto", interpolation="nearest")
        ax.set_xticks(range(0, len(smul), 2), [f"{v:.1f}" for v in smul[::2]], fontsize=6.5)
        ax.set_yticks(range(0, len(rto), 2), [f"{v:.1f}" for v in rto[::2]], fontsize=6.5)
        ax.set_xlabel("S_max ÷ S(Full)")
        ax.grid(False)
        ax.set_title(_label(info, d))
    axes[0].set_ylabel("RTO_max ÷ T_r(Full)")
    handles = [Patch(facecolor=COLORS[s], label=f"{s} wins") for s in STRATEGIES]
    handles += [Patch(facecolor=TIE, label="tie"), Patch(facecolor=NONE, edgecolor=AXIS, label="no strategy feasible"),
                Line2D([], [], lw=0, label="cell text = feasible set (F, I, D)")]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), bbox_to_anchor=(0.5, 0.0))
    _title(fig, n, f"Limit sweep, {scenario} weights: winner and feasible set (W_max = T_b(Full); J normalised by Full)")
    fig.tight_layout(rect=(0, 0.07, 1, 0.95))
    _save(fig, out_dir, f"fig{n:02d}_limit_sweep_{scenario}")
