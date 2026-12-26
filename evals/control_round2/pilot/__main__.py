"""Preview one public turn locally. No model calls, grading or ledger access."""

import argparse
from pathlib import Path

from . import CASES, prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("turn", type=int, help="1-based turn number")
    parser.add_argument("out", type=Path, help="new public output directory")
    parser.add_argument("--previous", type=Path, help="previous accepted workspace, required after turn 1")
    args = parser.parse_args()
    try:
        prepare(args.case, args.turn, args.out, args.previous)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
