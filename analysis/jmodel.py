from pathlib import Path

import numpy as np
import pandas as pd
import yaml

TERMS = ("b", "r", "s")


def load_config(path=None):
    path = Path(path) if path else Path(__file__).with_name("jmodel.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def stat_fn(name, method="linear"):
    if name == "median":
        return lambda a: np.median(a, axis=-1)
    if name == "mean":
        return lambda a: np.mean(a, axis=-1)
    if name.startswith("p"):
        q = float(name[1:]) / 100
        return lambda a: np.quantile(a, q, axis=-1, method=method)
    raise ValueError(name)


def rep_arrays(df, cfg):
    """Per dataset and strategy: per-generation arrays of repetition values, ordered by rep."""
    m = cfg["measures"]
    main = df[df["branch"] == cfg["branch"]]
    reps = sorted(main["rep"].unique())
    out = {}
    for d in cfg["datasets"]:
        out[d] = {}
        for s in cfg["strategies"]:
            x = main[(main["dataset"] == d) & (main["strategy"] == s)]

            def arr(op, g, col):
                y = x[(x["op"] == op) & (x["gen"] == g)].set_index("rep")[col]
                return y.reindex(reps).to_numpy(dtype=float)

            restores = x[x["op"] == "restore"]
            ok = restores.groupby("rep")["verify_pass"].apply(lambda v: bool((v == True).all()))
            out[d][s] = {
                "T_b": np.stack([arr(m["T_b"]["op"], g, m["T_b"]["metric"]) for g in m["T_b"]["gens"]]),
                "T_r": np.stack([arr(m["T_r"]["op"], g, m["T_r"]["metric"]) for g in m["T_r"]["gens"]]),
                "S": sum(arr(m["S"]["op"], m["S"]["gen"], c) for c in m["S"]["metrics"]),
                "S_allocated": sum(arr(m["S"]["op"], m["S"]["gen"], c) for c in m["S"]["secondary_metrics"]),
                "verified": ok.reindex(reps).fillna(False).to_numpy(dtype=bool),
                "restores": int(len(restores)),
                "restores_verified": int((restores["verify_pass"] == True).sum()),
            }
    return out, reps


def measures(a, fn, idx=None):
    """T_b, T_r, S for one strategy. idx: repetition indices (..., n) for resampling."""
    def pick(v):
        return v[..., idx] if idx is not None else v

    tb = fn(pick(a["T_b"])).max(axis=0)
    tr = fn(pick(a["T_r"])).max(axis=0)
    s = fn(pick(a["S"]))
    sl = fn(pick(a["S_allocated"]))
    ver = pick(a["verified"]).all(axis=-1)
    return tb, tr, s, sl, ver


def weights(sc):
    w = sc["weights"]
    return np.array([w["w_b"], w["w_r"], w["w_s"]], dtype=float)


def j_scores(meas, ref, w):
    tb, tr, s = meas
    rtb, rtr, rs = ref
    nb, nr, ns = tb / rtb, tr / rtr, s / rs
    return nb, nr, ns, w[0] * nb + w[1] * nr + w[2] * ns


def pick_winner(js, eligible, strategies, tol):
    """js, eligible: arrays (n_strategies, ...). Returns winner labels joined by '='."""
    js = np.where(eligible, js, np.inf)
    best = js.min(axis=0)
    finite = np.isfinite(js)
    tied = finite & (np.where(finite, js, 0) - np.where(np.isfinite(best), best, 0) <= tol)
    labels = np.empty(best.shape, dtype=object)
    for ix in np.ndindex(best.shape):
        names = [s for k, s in enumerate(strategies) if tied[(k,) + ix]]
        labels[ix] = "=".join(names) if names else "none"
    return labels


def point_table(arrays, cfg, stat):
    fn = stat_fn(stat, cfg["across_reps"]["percentile_method"])
    strategies, ref_s = cfg["strategies"], cfg["reference_strategy"]
    tol = float(cfg["tie_tolerance"])
    rows = []
    for d in cfg["datasets"]:
        m = {s: measures(arrays[d][s], fn) for s in strategies}
        ref = m[ref_s][:3]
        for name, sc in cfg["scenarios"].items():
            w = weights(sc)
            res = {s: j_scores(m[s][:3], ref, w) for s in strategies}
            js = np.array([res[s][3] for s in strategies])
            el = np.array([m[s][4] for s in strategies])
            win = pick_winner(js, el, strategies, tol)[()]
            for s in strategies:
                tb, tr, sa, sl, ver = m[s]
                nb, nr, ns, j = res[s]
                rows.append({
                    "statistic": stat, "dataset": d, "scenario": name, "strategy": s,
                    "w_b": w[0], "w_r": w[1], "w_s": w[2],
                    "T_b_s": float(tb), "T_r_s": float(tr), "S_bytes": float(sa), "S_allocated_bytes": float(sl),
                    "T_b_over_full": float(nb), "T_r_over_full": float(nr), "S_over_full": float(ns),
                    "term_b": float(w[0] * nb), "term_r": float(w[1] * nr), "term_s": float(w[2] * ns),
                    "J": float(j), "eligible": bool(ver),
                    "restores_verified": f"{arrays[d][s]['restores_verified']}/{arrays[d][s]['restores']}",
                    "winner": win, "is_winner": s in win.split("="),
                })
    return pd.DataFrame(rows)


def bootstrap(arrays, cfg, n_reps):
    b = cfg["bootstrap"]
    rng = np.random.default_rng(b["seed"])
    draws = rng.integers(0, n_reps, size=(b["resamples"], len(cfg["datasets"]), n_reps))
    strategies, ref_s = cfg["strategies"], cfg["reference_strategy"]
    tol = float(cfg["tie_tolerance"])
    stats = [cfg["across_reps"]["primary"]] + list(cfg["across_reps"]["sensitivity"])
    out = {}
    for stat in stats:
        fn = stat_fn(stat, cfg["across_reps"]["percentile_method"])
        for di, d in enumerate(cfg["datasets"]):
            idx = draws[:, di, :]
            m = {s: measures(arrays[d][s], fn, idx) for s in strategies}
            ref = m[ref_s][:3]
            el = np.array([m[s][4] for s in strategies])
            for name, sc in cfg["scenarios"].items():
                w = weights(sc)
                js = np.array([j_scores(m[s][:3], ref, w)[3] for s in strategies])
                out[(stat, d, name)] = pick_winner(js, el, strategies, tol)
    return out, draws


def winners_table(point, boot, cfg):
    rows = []
    thr = cfg["bootstrap"]["unstable_if_winner_changes_above"]
    strategies = cfg["strategies"]
    for (stat, d, name), g in point.groupby(["statistic", "dataset", "scenario"], sort=False):
        win = g["winner"].iloc[0]
        labels = boot[(stat, d, name)]
        n = len(labels)
        freq = float(np.mean(labels == win))
        r = {"statistic": stat, "dataset": d, "scenario": name, "winner": win}
        for s in strategies:
            r[f"J_{s}"] = float(g.set_index("strategy").loc[s, "J"])
        r["winner_freq"] = freq
        for s in strategies:
            r[f"freq_{s}"] = float(np.mean(labels == s))
        r["freq_tie"] = float(np.mean(["=" in x for x in labels]))
        r["freq_none"] = float(np.mean(labels == "none"))
        r["resamples"] = n
        r["unstable"] = bool(1 - freq > thr)
        rows.append(r)
    return pd.DataFrame(rows)


def simplex_grid(step):
    k = int(round(1 / step))
    pts = [(i / k, j / k, (k - i - j) / k) for i in range(k + 1) for j in range(k + 1 - i)]
    return np.array(pts)


def simplex(arrays, cfg, stat):
    fn = stat_fn(stat, cfg["across_reps"]["percentile_method"])
    strategies, ref_s = cfg["strategies"], cfg["reference_strategy"]
    tol = float(cfg["tie_tolerance"])
    W = simplex_grid(cfg["weight_simplex"]["step"])
    cells, shares = [], []
    for d in cfg["datasets"]:
        m = {s: measures(arrays[d][s], fn) for s in strategies}
        ref = m[ref_s][:3]
        norm = np.array([[m[s][0] / ref[0], m[s][1] / ref[1], m[s][2] / ref[2]] for s in strategies])
        js = norm @ W.T
        el = np.array([np.full(len(W), m[s][4]) for s in strategies])
        win = pick_winner(js, el, strategies, tol)
        for p, wv in enumerate(W):
            cells.append({"statistic": stat, "dataset": d, "w_b": wv[0], "w_r": wv[1], "w_s": wv[2],
                          **{f"J_{s}": float(js[k, p]) for k, s in enumerate(strategies)}, "winner": win[p]})
        r = {"statistic": stat, "dataset": d, "weight_sets": len(W)}
        for s in strategies:
            r[f"share_{s}"] = float(np.mean(win == s))
        r["share_tie"] = float(np.mean(["=" in x for x in win]))
        r["tied_points"] = int(sum("=" in x for x in win))
        r["share_none"] = float(np.mean(win == "none"))
        shares.append(r)
    return pd.DataFrame(cells), pd.DataFrame(shares)


def axis(spec):
    n = int(round((spec["to"] - spec["from"]) / spec["step"]))
    return np.array([round(spec["from"] + i * spec["step"], 10) for i in range(n + 1)])


def thresholds(arrays, cfg, stat):
    fn = stat_fn(stat, cfg["across_reps"]["percentile_method"])
    strategies, ref_s = cfg["strategies"], cfg["reference_strategy"]
    ls = cfg["limit_sweep"]
    rto_ax, s_ax = axis(ls["RTO_max"]), axis(ls["S_max"])
    rows = []
    for d in cfg["datasets"]:
        m = {s: measures(arrays[d][s], fn) for s in strategies}
        ref = m[ref_s]
        for s in strategies:
            tb_r, tr_r, s_r = m[s][0] / ref[0], m[s][1] / ref[1], m[s][2] / ref[2]
            rows.append({
                "statistic": stat, "dataset": d, "strategy": s,
                "T_b_over_full": float(tb_r), "meets_W_max": bool(tb_r <= ls["W_max"]),
                "eligible": bool(m[s][4]),
                "min_RTO_multiplier": float(tr_r), "min_S_multiplier": float(s_r),
                "RTO_within_sweep": bool(tr_r <= rto_ax[-1]), "S_within_sweep": bool(s_r <= s_ax[-1]),
                "S_allocated_over_full": float(m[s][3] / ref[3]),
            })
    return pd.DataFrame(rows)


def limit_sweep(arrays, cfg, stat):
    fn = stat_fn(stat, cfg["across_reps"]["percentile_method"])
    strategies, ref_s = cfg["strategies"], cfg["reference_strategy"]
    tol = float(cfg["tie_tolerance"])
    ls = cfg["limit_sweep"]
    rto_ax, s_ax = axis(ls["RTO_max"]), axis(ls["S_max"])
    R, S = np.meshgrid(rto_ax, s_ax, indexing="ij")
    rows = []
    for d in cfg["datasets"]:
        m = {s: measures(arrays[d][s], fn) for s in strategies}
        ref = m[ref_s]
        ratio = {s: (m[s][0] / ref[0], m[s][1] / ref[1], m[s][2] / ref[2]) for s in strategies}
        feas = np.array([
            m[s][4] & (ratio[s][0] <= ls["W_max"]) & (ratio[s][1] <= R) & (ratio[s][2] <= S) for s in strategies
        ])
        for name, sc in cfg["scenarios"].items():
            w = weights(sc)
            js = np.array([np.full(R.shape, w @ np.array(ratio[s])) for s in strategies])
            win = pick_winner(js, feas, strategies, tol)
            for i, j in np.ndindex(R.shape):
                fs = "".join(s[0].upper() for k, s in enumerate(strategies) if feas[k, i, j])
                rows.append({"statistic": stat, "dataset": d, "scenario": name,
                             "RTO_multiplier": R[i, j], "S_multiplier": S[i, j],
                             "feasible": fs or "-", "winner": win[i, j]})
    return pd.DataFrame(rows)


def failure_tradeoff(point, failures, cfg):
    p = point[point["statistic"] == cfg["across_reps"]["primary"]]
    f = failures.copy()
    f["lost"] = (f["restore_exit"] != "0") | (f["verify_pass"] != "True")
    rows = []
    for d in cfg["datasets"]:
        for s in cfg["strategies"]:
            r = {"dataset": d, "strategy": s}
            for name in cfg["scenarios"]:
                x = p[(p["dataset"] == d) & (p["scenario"] == name) & (p["strategy"] == s)].iloc[0]
                r[f"J_{name}"] = x["J"]
                r[f"winner_{name}"] = bool(x["is_winner"])
            y = f[(f["dataset"] == d) & (f["strategy"] == s)]
            tested = len(y) > 0
            for sc in ["F0", "F1", "F2", "F3", "F4"]:
                z = y[y["scenario"] == sc]
                r[f"{sc}_points_lost"] = f"{int(z['lost'].sum())}/{len(z)}" if tested else "not tested"
            rows.append(r)
    return pd.DataFrame(rows)


def run(df, failures, cfg):
    arrays, reps = rep_arrays(df, cfg)
    stats = [cfg["across_reps"]["primary"]] + list(cfg["across_reps"]["sensitivity"])
    primary = cfg["across_reps"]["primary"]
    point = pd.concat([point_table(arrays, cfg, s) for s in stats], ignore_index=True)
    boot, _ = bootstrap(arrays, cfg, len(reps))
    win = winners_table(point, boot, cfg)
    sx_cells, sx_shares = simplex(arrays, cfg, primary)
    thr = pd.concat([thresholds(arrays, cfg, s) for s in stats], ignore_index=True)
    sweep = limit_sweep(arrays, cfg, primary)
    trade = failure_tradeoff(point, failures, cfg)
    return {"point": point, "winners": win, "simplex_cells": sx_cells, "simplex_shares": sx_shares,
            "thresholds": thr, "sweep": sweep, "tradeoff": trade, "reps": reps}
