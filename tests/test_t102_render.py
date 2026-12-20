"""T102 guard claims (#15), rendered in real Jinja with HA's functions.

Each template below is one the guard rules call flagged (a guard that does not cover the read) or quiet (a guard
that does). It is rendered against a missing entity, an unavailable one, a missing attribute, a missing key and
a complete one. A flagged template must raise in at least one of them, a quiet one in none.

The environment is jinja2's `ImmutableSandboxedEnvironment` (HA's extends it) with stand-ins for the functions HA
adds. `float` and `is_number` follow HA core (`homeassistant/helpers/template/extensions/type_cast.py`, `dev`,
read 20 Dec 2026): both call Python's `float()` and catch only ValueError, TypeError and OverflowError, and `float`
without a default raises when it fails. `float(Undefined)` raises jinja2's UndefinedError, which they do not catch.
Jinja version: HA core's pin, 3.1.6. jinja2 is a test dependency only; without it these tests fail, never skip.
"""

from __future__ import annotations

import math

import pytest
from jinja2.exceptions import TemplateError
from jinja2.sandbox import ImmutableSandboxedEnvironment

from hass_lint.beyond import scan_jinja

NO_DEFAULT = object()
ID = "sun.sun"


def ha_float(value, default=NO_DEFAULT):
    try:
        return float(value)
    except (ValueError, TypeError, OverflowError):
        if default is NO_DEFAULT:
            raise ValueError(f"Template error: float got invalid input '{value}'") from None
        return default


def ha_is_number(value):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return False
    return math.isfinite(number)


def render(template: str, entities: dict, **variables):
    env = ImmutableSandboxedEnvironment()
    env.filters.update(float=ha_float)
    env.globals.update(
        float=ha_float,
        is_number=ha_is_number,
        states=lambda eid: entities[eid][0] if eid in entities else "unknown",
        state_attr=lambda eid, name: entities[eid][1].get(name) if eid in entities else None,
        has_value=lambda eid: eid in entities and entities[eid][0] not in ("unknown", "unavailable"),
    )
    env.filters["is_number"] = ha_is_number
    return env.from_string(template).render(x=ID, **variables)


SCENARIOS = {
    "no entity": {},
    "unavailable": {ID: ("unavailable", {})},
    "no attribute": {ID: ("5", {})},
    "numeric attribute": {ID: ("5", {"d": 5, "a": 1, "x": 1})},
    "no key": {ID: ("5", {"d": {}, "a": 1, "x": 1})},
    "other attribute only": {ID: ("unavailable", {"x": 1})},
    "complete": {ID: ("5", {"d": {"t": 3}, "a": 1, "x": 1, "y": 2})},
}


def raises_in(template: str) -> list[str]:
    out = []
    for name, entities in SCENARIOS.items():
        try:
            render(template, entities)
        except (TemplateError, ValueError):
            out.append(name)
    return out


F = f"{{% set f = state_attr('{ID}', 'd') %}}"
SX, SY = f"state_attr('{ID}', 'x')", f"state_attr('{ID}', 'y')"

FLAGGED = [
    F + "{% if f is not none %}{{ f['t'] | float }}{% endif %}",
    F + "{% if is_number(f) %}{{ f['t'] | float }}{% endif %}",
    F + "{% if f is not none and f['t'] is not none %}{{ f['t'] | float }}{% endif %}",
    F + "{% if has_value('sun.sun') %}{{ f.t | float }}{% endif %}",
    F + "{% set g = f['t'] %}{% if is_number(f) %}{{ g | float }}{% endif %}",
    "{% if has_value(x) %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}",
    "{% if is_number(state_attr(x, 'd')) %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}",
    "{% if has_value(x) %}{{ state_attr(x, 'a') | float }}{% endif %}",
    "{% if is_number(" + SX + ") %}{{ " + SY + " | float }}{% endif %}",
    "{% if is_number(" + SX + ") %}{{ states('sun.sun') | float }}{% endif %}",
    "{% if has_value('sun.sun') %}{{ " + SX + " | float }}{% endif %}",
    "{% if is_number(states('sun.sun')) %}{{ " + SX + " | float }}{% endif %}",
]
QUIET = [
    F + "{% if f['t'] is number %}{{ f['t'] | float }}{% endif %}",
    F + "{% if f.t is number %}{{ f.t | float }}{% endif %}",
    F + "{% if f is not none and f['t'] is number %}{{ f['t'] | float }}{% endif %}",
    F + "{% if not (f['t'] is number) %}0{% else %}{{ f['t'] | float }}{% endif %}",
    F + "{{ f['t'] | float if f['t'] is number else 0 }}",
    F + "{{ f['t'] is number and f['t'] | float > 3 }}",
    F + "{% set g = f['t'] %}{% if g is number %}{{ g | float }}{% endif %}",
    F + "{% if is_number(f) %}{{ f | float }}{% endif %}",
    "{% if state_attr(x, 'd')['t'] is number %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}",
    "{% if is_number(state_attr(x, 'a')) %}{{ state_attr(x, 'a') | float }}{% endif %}",
    "{% if has_value(x) %}{{ states(x) | float }}{% endif %}",
    "{% if is_number(" + SX + ") %}{{ " + SX + " | float }}{% endif %}",
    "{% if has_value('sun.sun') %}{{ states('sun.sun') | float }}{% endif %}",
]


def _flagged(template: str) -> bool:
    return bool(scan_jinja(template, "t.jinja")[1])


@pytest.mark.parametrize("template", FLAGGED)
def test_a_template_T102_flags_for_a_guard_that_does_not_cover_the_read_raises_in_HA(template):
    assert _flagged(template), template
    assert raises_in(template), template


@pytest.mark.parametrize("template", QUIET)
def test_a_template_T102_leaves_quiet_never_raises_in_HA(template):
    assert not _flagged(template), template
    assert raises_in(template) == [], (template, raises_in(template))


def test_a_missing_dict_key_is_undefined_not_none():
    """So `f['t'] is not none` is true for a missing key and guards nothing."""
    assert render("{{ d['t'] is not none }}", {}, d={}) == "True"
    assert render("{{ d['t'] is defined }}", {}, d={}) == "False"
    assert render("{{ d['t'] is number }}", {}, d={}) == "False"
    template = F + "{% if f['t'] is not none %}{{ f['t'] | float }}{% endif %}"
    assert _flagged(template)
    assert "no key" in raises_in(template)


def test_the_three_spellings_of_a_sub_item_are_one_item():
    """`d['t']`, `d.t` and `d.get('t')` read the same key of a dict, which is why a guard on one covers the others."""
    for spelling in ("d['t']", "d.t", "d.get('t')"):
        assert render("{{ " + spelling + " }}", {}, d={"t": 3}) == "3"
        assert render("{{ " + spelling + " is number }}", {}, d={}) == "False"


def test_a_guard_through_get_is_safe_for_a_missing_key_but_not_for_a_missing_attribute():
    """A limit worth knowing, not one T102 reports: `f.get('t')` on none raises in the guard itself."""
    template = F + "{% if is_number(f.get('t')) %}{{ f['t'] | float }}{% endif %}"
    assert not _flagged(template)
    assert "no key" not in raises_in(template)
    assert "no attribute" in raises_in(template)


def test_is_number_on_a_missing_key_raises_like_the_float_it_guards():
    """Another: HA's is_number is `float(value)`, which raises on Undefined, so `is_number(f['t'])` guards the
    conversion but is not safe itself. Jinja's `is number` test is: `Undefined is number` is false."""
    template = F + "{% if is_number(f['t']) %}{{ f['t'] | float }}{% endif %}"
    assert not _flagged(template)
    assert "no key" in raises_in(template)
