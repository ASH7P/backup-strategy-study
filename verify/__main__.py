import argparse
import json
import os
import sys
import time

from verify.tree import compare


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m verify")
    p.add_argument("--restored", required=True)
    p.add_argument("--expected", required=True)
    p.add_argument("--json", dest="out")
    a = p.parse_args(argv)
    t = time.perf_counter()
    try:
        result = compare(os.path.abspath(a.restored), os.path.abspath(a.expected))
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    result = {"restored": os.path.abspath(a.restored), "expected": os.path.abspath(a.expected),
              **result, "seconds": time.perf_counter() - t}
    text = json.dumps(result)
    if a.out:
        with open(a.out, "w", encoding="ascii") as f:
            f.write(text + "\n")
    print(text)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
