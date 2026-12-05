import hashlib
import json
import os
import random

from .common import StopCondition

WORDS = tuple("""
access account action active address agent alert amount annual archive asset audit backup balance batch
branch budget buffer build cache capacity carrier channel check client cluster column commit config contract
control copy cost credit current customer cycle daily data debit default delivery delta deploy device digest
disk dispatch domain draft entry error estimate event export factor field filter flow forecast format frame
gateway handler header history host import index input invoice issue item journal kernel label ledger level
limit local manual margin market member memory metric migration mirror module monitor network node notice
offset order output owner packet parcel partner payload period policy pool portal premium primary process
profile project proxy quality quarter query queue quota range record region release remote report request
reserve resource result retail review revision route sample schedule schema scope section segment sensor
server service session setting share signal snapshot source stage status storage stream subject summary
supplier support switch system target task tenant thread ticket token total trace transfer trend update
usage user value vendor version volume warehouse weekly window worker zone
""".split())
CATEGORIES = ("finance", "logistics", "research", "operations", "sales", "support", "legal", "hr")
STATUSES = ("open", "closed", "pending", "approved", "rejected", "archived")
LEVELS = ("DEBUG", "INFO", "INFO", "INFO", "WARN", "ERROR")
SERVICES = ("api", "scheduler", "worker", "auth", "billing", "storage", "gateway", "indexer")

WINDOW = 2048
MIN_TAIL = 160
FLUSH = 1 << 20


def _words(rng, k):
    return " ".join(rng.choices(WORDS, k=k))


def _sentence(rng):
    s = _words(rng, rng.randint(6, 16))
    return s[0].upper() + s[1:] + "."


def filler(rng, n):
    if n <= 0:
        return ""
    parts, length = [], -1
    while length < n:
        w = rng.choice(WORDS)
        parts.append(w)
        length += len(w) + 1
    return " ".join(parts)[:n]


def _date(rng):
    return f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"


def _txt(rng):
    head = f"Reference {rng.getrandbits(32):08x}\n\n"

    def record(i):
        return " ".join(_sentence(rng) for _ in range(rng.randint(2, 4))) + "\n"

    def tail(i, n):
        return filler(rng, n - 1) + "\n"

    return head, record, tail, ""


def _md(rng):
    head = f"# {_words(rng, 4).title()}\n\n"

    def record(i):
        r = rng.random()
        if r < 0.12:
            return f"## {_words(rng, rng.randint(2, 5)).title()}\n\n"
        if r < 0.35:
            return f"- {_sentence(rng)}\n"
        return " ".join(_sentence(rng) for _ in range(rng.randint(2, 4))) + "\n\n"

    def tail(i, n):
        return "\n" + filler(rng, n - 2) + "\n"

    return head, record, tail, ""


def _csv(rng):
    head = "id,date,category,account,amount,quantity,status,note\n"

    def prefix(i):
        return (f"{i + 1},{_date(rng)},{rng.choice(CATEGORIES)},ACC-{rng.randint(10000, 99999)},"
                f"{rng.uniform(1, 10000):.2f},{rng.randint(1, 500)},{rng.choice(STATUSES)},")

    def record(i):
        return prefix(i) + _words(rng, rng.randint(3, 10)) + "\n"

    def tail(i, n):
        p = prefix(i)
        return p + filler(rng, n - len(p) - 1) + "\n"

    return head, record, tail, ""


def _json(rng):
    def obj(i):
        return {"id": i + 1, "timestamp": f"{_date(rng)}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:00Z",
                "user": f"user{rng.randint(1, 5000):04d}", "action": rng.choice(WORDS),
                "category": rng.choice(CATEGORIES), "value": round(rng.uniform(0, 1000), 3),
                "tags": rng.sample(WORDS, 3), "comment": _sentence(rng)}

    def record(i):
        return "  " + json.dumps(obj(i)) + ",\n"

    def tail(i, n):
        p = '  {"id": %d, "comment": "' % (i + 1)
        s = '"}\n'
        return p + filler(rng, n - len(p) - len(s)) + s

    return "[\n", record, tail, "]\n"


def _log(rng):
    clock = [rng.randint(0, 3600 * 1000)]

    def prefix():
        clock[0] += rng.randint(0, 4000)
        ms = clock[0] % (24 * 3600 * 1000)
        return (f"2026-12-05T{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}Z "
                f"{rng.choice(LEVELS):<5} {rng.choice(SERVICES)}[{rng.randint(100, 32000)}]: ")

    def record(i):
        return prefix() + _sentence(rng) + "\n"

    def tail(i, n):
        p = prefix()
        return p + filler(rng, n - len(p) - 1) + "\n"

    return "", record, tail, ""


def _cfg(rng):
    head = "# generated configuration\n[general]\n"

    def record(i):
        if rng.random() < 0.08:
            return f"\n[{rng.choice(WORDS)}_{i}]\n"
        kind = rng.random()
        if kind < 0.3:
            value = str(rng.randint(0, 100000))
        elif kind < 0.45:
            value = rng.choice(("true", "false"))
        else:
            value = _words(rng, rng.randint(1, 6))
        return f"{rng.choice(WORDS)}_{i} = {value}\n"

    def tail(i, n):
        p = f"padding_{i} = "
        return p + filler(rng, n - len(p) - 1) + "\n"

    return head, record, tail, ""


FORMATS = {".txt": _txt, ".md": _md, ".csv": _csv, ".json": _json, ".log": _log, ".cfg": _cfg}


def counter_stream(seed, size):
    produced, counter, sha = 0, 0, hashlib.sha256
    while produced < size:
        need = min(FLUSH, size - produced)
        blocks = (need + 31) // 32
        chunk = b"".join(sha(seed + (counter + j).to_bytes(8, "big")).digest() for j in range(blocks))[:need]
        counter += blocks
        produced += len(chunk)
        yield chunk


def iter_content(ext, size, seed):
    if ext == ".bin":
        yield from counter_stream(seed, size)
        return
    if ext not in FORMATS:
        raise StopCondition(f"no content generator for extension {ext}")
    rng = random.Random(int.from_bytes(seed, "big"))
    head, record, tail, foot = FORMATS[ext](rng)
    head, foot = head.encode(), foot.encode()
    remaining = size - len(head) - len(foot)
    if remaining < MIN_TAIL:
        raise StopCondition(f"size {size} is too small for a valid {ext} file")
    buf, buffered, i = [head], len(head), 0
    while remaining > WINDOW:
        rec = record(i).encode()
        i += 1
        buf.append(rec)
        buffered += len(rec)
        remaining -= len(rec)
        if buffered >= FLUSH:
            yield b"".join(buf)
            buf, buffered = [], 0
    last = tail(i, remaining).encode()
    if len(last) != remaining:
        raise StopCondition(f"internal sizing error for {ext}: {len(last)} != {remaining}")
    buf.extend((last, foot))
    yield b"".join(buf)


def _finish(path, mode, mtime_ns):
    os.chmod(path, mode)
    os.utime(path, ns=(mtime_ns, mtime_ns))


def write_file(path, ext, size, seed, mode, mtime_ns):
    h = hashlib.sha256()
    written = 0
    with open(path, "xb") as f:
        for chunk in iter_content(ext, size, seed):
            f.write(chunk)
            h.update(chunk)
            written += len(chunk)
    if written != size:
        raise StopCondition(f"{path}: wrote {written} bytes, expected {size}")
    _finish(path, mode, mtime_ns)
    return h.hexdigest()


def write_bytes(path, data, mode, mtime_ns):
    with open(path, "xb") as f:
        f.write(data)
    _finish(path, mode, mtime_ns)
    return hashlib.sha256(data).hexdigest()


def mutate_bytes(data, seed):
    rng = random.Random(int.from_bytes(seed, "big"))
    n = len(data)
    span = min(n, max(64, n // 8))
    start = rng.randrange(0, n - span + 1)
    end = start + span
    try:
        data.decode("utf-8")
        textual = True
    except UnicodeDecodeError:
        textual = False
    if textual:
        while start > 0 and (data[start] & 0xC0) == 0x80:
            start -= 1
        while end < n and (data[end] & 0xC0) == 0x80:
            end += 1
        repl = filler(rng, end - start).encode()
    else:
        repl = b"".join(counter_stream(seed, end - start))
    out = data[:start] + repl + data[end:]
    if out == data:
        flipped = b"x" if out[start:start + 1] != b"x" else b"y"
        out = out[:start] + flipped + out[start + 1:]
    return out
