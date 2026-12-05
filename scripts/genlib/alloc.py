from .common import StopCondition


def allocate_sizes(rng, n, lo, hi, total, label, exclusive_max=False):
    if n == 0:
        if total:
            raise StopCondition(f"{label}: zero files cannot hold {total} bytes")
        return []
    if not n * lo <= total <= n * hi:
        raise StopCondition(f"{label}: {n} files in [{lo}, {hi}] cannot sum to exactly {total} bytes")
    mean_pos = (total / n - lo) / (hi - lo) if hi > lo else 0.0
    if mean_pos <= 0:
        sizes = [lo] * n
    elif mean_pos >= 1:
        sizes = [hi] * n
    else:
        a = 1 / mean_pos - 1
        sizes = [min(hi, max(lo, lo + int((hi - lo) * rng.random() ** a))) for _ in range(n)]
    diff = total - sum(sizes)
    order = list(range(n))
    for _ in range(100_000):
        if diff == 0:
            break
        rng.shuffle(order)
        step = max(1, abs(diff) // n)
        moved = 0
        for i in order:
            if diff == 0:
                break
            d = min(step, hi - sizes[i], diff) if diff > 0 else -min(step, sizes[i] - lo, -diff)
            if d:
                sizes[i] += d
                diff -= d
                moved += 1
        if not moved:
            break
    if diff:
        raise StopCondition(f"{label}: calibration could not reach the exact byte budget")
    if exclusive_max:
        _move_off_max(rng, sizes, hi, label)
    return sizes


def _move_off_max(rng, sizes, hi, label):
    donors = [i for i, s in enumerate(sizes) if s <= hi - 2]
    rng.shuffle(donors)
    for i, s in enumerate(sizes):
        if s != hi:
            continue
        while donors and sizes[donors[-1]] > hi - 2:
            donors.pop()
        if not donors:
            raise StopCondition(f"{label}: cannot keep sizes below the shared boundary {hi}")
        sizes[i] -= 1
        sizes[donors[-1]] += 1


def jittered_table(rng, rows, cols, eps):
    total = sum(rows.values())
    if total != sum(cols.values()):
        raise StopCondition(f"table margins disagree: rows {total} vs columns {sum(cols.values())}")
    ideal = {r: {c: rows[r] * cols[c] / total for c in cols} for r in rows}
    table = {r: {c: int(ideal[r][c]) for c in cols} for r in rows}
    col_need = {c: cols[c] - sum(table[r][c] for r in rows) for c in cols}
    col_order = list(cols)
    for r in rows:
        need = rows[r] - sum(table[r].values())
        ranked = sorted(cols, key=lambda c: (-(ideal[r][c] - table[r][c]), col_order.index(c)))
        for c in ranked:
            if need and col_need[c] > 0:
                table[r][c] += 1
                col_need[c] -= 1
                need -= 1
        for c in col_order:
            take = min(need, col_need[c])
            table[r][c] += take
            col_need[c] -= take
            need -= take
        if need:
            raise StopCondition("could not round the extension table to exact margins")
    bound = {r: {c: max(1.0, eps * ideal[r][c]) for c in cols} for r in rows}
    rlist, clist = list(rows), list(cols)
    if len(rlist) >= 2 and len(clist) >= 2:
        for _ in range(20 * len(rlist) * len(clist)):
            r1, r2 = rng.sample(rlist, 2)
            c1, c2 = rng.sample(clist, 2)
            cap = int(min(bound[r1][c1], bound[r1][c2], bound[r2][c1], bound[r2][c2]))
            step = rng.randint(1, max(1, cap // 2))
            moves = ((r1, c1, step), (r2, c2, step), (r1, c2, -step), (r2, c1, -step))
            if all(table[r][c] + d >= 0 and abs(table[r][c] + d - ideal[r][c]) <= bound[r][c] for r, c, d in moves):
                for r, c, d in moves:
                    table[r][c] += d
    return table, {r: {c: round(v, 3) for c, v in row.items()} for r, row in ideal.items()}


def deal_to_leaves(rng, n_leaves, classes):
    base = {name: count // n_leaves for name, count in classes}
    tokens = [name for name, count in classes for _ in range(count - base[name] * n_leaves)]
    perm = list(range(n_leaves))
    rng.shuffle(perm)
    per_leaf = [dict(base) for _ in range(n_leaves)]
    for i, name in enumerate(tokens):
        per_leaf[perm[i % n_leaves]][name] += 1
    return per_leaf
