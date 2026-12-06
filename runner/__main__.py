import argparse
import sys

from runner.common import Abort, load_config, log


def main(argv=None):
    p = argparse.ArgumentParser(prog="python3 -m runner")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="timed experiment loop")
    r.add_argument("--config", required=True)
    f = sub.add_parser("failures", help="untimed failure tests")
    f.add_argument("--config", required=True)
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    try:
        if a.command == "run":
            from runner.run import run
            return run(cfg)
        if a.command == "failures":
            from runner.failures import run
            return run(cfg)
    except Abort as e:
        log(step="abort", error=str(e))
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
