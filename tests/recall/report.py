"""Print recall per rule from the planted-mistake suite: python tests/recall/report.py"""

from __future__ import annotations

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cases import CASES, GAPS
from harness import checks, codes, files_for


def main() -> int:
    hit, planted, twins, quiet_twins, shapes = (collections.Counter() for _ in range(5))
    gaps = collections.Counter()
    misses, alarms = [], []
    for case, place, container, item, which, expect in checks(CASES):
        flagged = case.rule in codes(files_for(case, item, place, container))
        if which == "bad" and expect:
            planted[case.rule] += 1
            hit[case.rule] += flagged
            if not flagged:
                misses.append(f"{case.rule} {case.shape} in {place}@{container}")
        elif which == "twin" or not expect:
            twins[case.rule] += 1
            quiet_twins[case.rule] += not flagged
            if flagged:
                alarms.append(f"{case.rule} {which} of {case.shape} in {place}@{container}")
    for case in CASES:
        shapes[case.rule] += 1
    for case, place, container, item, which, _ in checks(GAPS):
        if which == "bad":
            gaps[case.rule] += 1
            planted[case.rule] += 1
            hit[case.rule] += case.rule in codes(files_for(case, item, place, container))
    print("| Rule | Shapes | Planted | Flagged | Recall | of them documented gaps | Near misses | Stayed quiet |")
    print("|---|---|---|---|---|---|---|---|")
    for rule in sorted(planted):
        r = hit[rule] / planted[rule]
        print(f"| {rule} | {shapes[rule]} | {planted[rule]} | {hit[rule]} | {r:.0%} | {gaps[rule]} "
              f"| {twins[rule]} | {quiet_twins[rule]} |")
    for line in misses + alarms:
        print("FAIL:", line)
    return 1 if misses or alarms else 0


if __name__ == "__main__":
    sys.exit(main())
