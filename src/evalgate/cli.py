"""evalgate run SUITE [--record] [-o OUT]   |   evalgate compare BASE HEAD"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evalgate.gate import compare
from evalgate.run import MissingRecordings, load, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evalgate")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="score a suite from its recordings")
    r.add_argument("suite")
    r.add_argument("--record", action="store_true", help="call the API for responses not yet recorded")
    r.add_argument("-o", "--out", help="results file (default: stdout)")
    c = sub.add_parser("compare", help="gate a head run against a base run; exit 1 if blocked")
    c.add_argument("base")
    c.add_argument("head")
    c.add_argument("--alpha", type=float, default=0.05)
    c.add_argument("--min-drop", type=float, default=0.02)
    c.add_argument("--max-cost-increase", type=float, default=0.10)
    args = parser.parse_args(argv)

    if args.cmd == "run":
        create = None
        if args.record:
            import anthropic

            create = anthropic.Anthropic().messages.create
        try:
            results = run(load(args.suite), create)
        except MissingRecordings as e:
            print(f"evalgate: {e}", file=sys.stderr)
            return 2
        out = json.dumps(results, indent=2) + "\n"
        if args.out:
            Path(args.out).write_text(out)
        else:
            sys.stdout.write(out)
        return 0

    base = json.loads(Path(args.base).read_text())
    head = json.loads(Path(args.head).read_text())
    ok, report = compare(base, head, args.alpha, args.min_drop, args.max_cost_increase)
    sys.stdout.write(report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
