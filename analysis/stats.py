import math

import numpy as np
import pandas as pd

CV_THRESHOLD = 0.10

T975 = {
    1: 12.7062, 2: 4.3027, 3: 3.1824, 4: 2.7764, 5: 2.5706, 6: 2.4469, 7: 2.3646, 8: 2.3060,
    9: 2.2622, 10: 2.2281, 11: 2.2010, 12: 2.1788, 13: 2.1604, 14: 2.1448, 15: 2.1314,
    16: 2.1199, 17: 2.1098, 18: 2.1009, 19: 2.0930, 20: 2.0860, 21: 2.0796, 22: 2.0739,
    23: 2.0687, 24: 2.0639, 25: 2.0595, 26: 2.0555, 27: 2.0518, 28: 2.0484, 29: 2.0452,
    30: 2.0423,
}


def t975(dof):
    if dof in T975:
        return T975[dof]
    z = 1.959964
    return z + (z**3 + z) / (4 * dof) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * dof**2)


def summarise(values):
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    n = len(v)
    if n == 0:
        return None
    mean = float(v.mean())
    median = float(np.median(v))
    sd = float(v.std(ddof=1)) if n > 1 else float("nan")
    cv = sd / mean if n > 1 and mean != 0 else float("nan")
    half = t975(n - 1) * sd / math.sqrt(n) if n > 1 else float("nan")
    return {
        "n": n,
        "mean": mean,
        "median": median,
        "sd": sd,
        "cv": cv,
        "min": float(v.min()),
        "max": float(v.max()),
        "ci95_low": mean - half,
        "ci95_high": mean + half,
        "cv_flag": bool(cv > CV_THRESHOLD) if not math.isnan(cv) else False,
    }


def describe(df, by, metrics):
    rows = []
    for key, g in df.groupby(by, sort=False):
        key = key if isinstance(key, tuple) else (key,)
        for m in metrics:
            s = summarise(g[m])
            if s is None:
                continue
            rows.append({**dict(zip(by, key)), "metric": m, **s})
    return pd.DataFrame(rows)


def group_median(df, by, metric):
    return df.groupby(by, sort=False)[metric].median()
