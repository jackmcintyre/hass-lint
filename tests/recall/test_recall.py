"""Recall suite (#2): every planted mistake in cases.py must be reported in every place it can
go, every near-miss twin must not be, and the documented gaps must stay unreported until fixed
(then move them into CASES). `python tests/recall/report.py` prints recall per rule."""

from __future__ import annotations

import pytest
from cases import CASES, GAPS
from harness import checks, codes, files_for

ALL = list(checks(CASES))


@pytest.mark.parametrize(
    "case, place, container, item, which, expect",
    ALL,
    ids=[f"{c.rule}-{c.shape}-{w}-{p}@{k}" for c, p, k, _, w, _ in ALL],
)
def test_planted(case, place, container, item, which, expect):
    got = codes(files_for(case, item, place, container))
    if expect:
        assert case.rule in got, f"{case.rule} missed {case.shape!r} in {place}@{container}: got {got}"
    else:
        assert case.rule not in got, f"{case.rule} flagged the {which} of {case.shape!r} in {place}@{container}"


GAP_CHECKS = [(c, p, k) for c, p, k, _, w, _ in checks(GAPS) if w == "bad"]


@pytest.mark.parametrize("case, place, container", GAP_CHECKS,
                         ids=[f"gap-{c.shape}-{p}@{k}" for c, p, k in GAP_CHECKS])
def test_documented_gaps_are_still_gaps(case, place, container):
    got = codes(files_for(case, case.bad, place, container))
    assert case.rule not in got, f"{case.shape!r} is now flagged: move it from GAPS into CASES with a twin"


def test_every_rule_has_planted_cases():
    from hass_lint.rules import REGISTRY

    assert {code for code, *_ in REGISTRY} | {"H001", "H002"} <= {c.rule for c in CASES}
