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
import re

import pytest
from jinja2.exceptions import TemplateError
from jinja2.sandbox import ImmutableSandboxedEnvironment

from hass_lint.beyond import avail_guards, scan_jinja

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


def ha_regex_match(value, find="", ignorecase=False):
    """core `helpers/template/extensions/regex.py`: `re.compile(find, flags).match(str(value))`."""
    return bool(re.compile(find, re.IGNORECASE if ignorecase else 0).match(str(value)))


def ha_regex_search(value, find="", ignorecase=False):
    return bool(re.compile(find, re.IGNORECASE if ignorecase else 0).search(str(value)))


class StateObject:
    """What `states.sun.sun` and `trigger.to_state` are: `.state` is always there, `.attributes` is a dict, and a
    missing key of it is Undefined to Jinja."""

    def __init__(self, state, attributes, entity_id=""):
        self.state, self.attributes, self.entity_id = state, attributes, entity_id

    def __str__(self):  # HA: `<state sun.sun=unavailable; attr=1 @ 2026-12-21T10:00:00+11:00>`: the digits matter
        return f"<state {self.entity_id}={self.state}; @ 2026-12-21T10:00:00+11:00>"


class States:
    """`states('x.y')` and `states.x.y`; a missing entity reads as unknown, and `states.x.y` of one as Undefined."""

    def __init__(self, entities):
        self.entities = entities

    def __call__(self, eid):
        return self.entities[eid][0] if eid in self.entities else "unknown"

    def __getattr__(self, domain):
        if domain.startswith("_") or domain in ("unsafe_callable", "alters_data"):
            raise AttributeError(domain)
        entities = self.entities
        if "." in domain:  # `states['sun.sun']` is the state object, or none for an entity that does not exist
            return StateObject(*entities[domain], domain) if domain in entities else None

        def one(_s, name):
            if f"{domain}.{name}" not in entities:
                raise AttributeError(name)
            return StateObject(*entities[f"{domain}.{name}"], f"{domain}.{name}")

        def every(_s):  # `states.sun` iterates the domain's state objects
            return iter([StateObject(*v, k) for k, v in entities.items() if k.startswith(domain + ".")])

        return type("Domain", (), {"__getattr__": one, "__iter__": every})()


def render(template: str, entities: dict, **variables):
    env = ImmutableSandboxedEnvironment(extensions=["jinja2.ext.loopcontrols"])  # HA loads `continue` and `break`
    env.filters.update(float=ha_float)
    env.globals.update(
        float=ha_float,
        is_number=ha_is_number,
        states=States(entities),
        expand=lambda *ids: [StateObject(*entities[m], m) for i in ids if i in entities  # a group gives its members
                             for m in (entities[i][1]["entity_id"] if i.startswith("group.") else [i])],
        state_attr=lambda eid, name: entities[eid][1].get(name) if eid in entities else None,
        has_value=lambda eid: eid in entities and entities[eid][0] not in ("unknown", "unavailable"),
    )
    env.filters["is_number"] = ha_is_number
    env.filters.update(regex_match=ha_regex_match, regex_search=ha_regex_search)
    env.tests.update(match=ha_regex_match, search=ha_regex_search)
    env.tests.update(is_state_attr=lambda eid, attr, value: eid in entities and entities[eid][1].get(attr) == value)
    env.tests.update(has_value=lambda eid: eid in entities and entities[eid][0] not in ("unknown", "unavailable"),
                     is_state=lambda eid, state: eid in entities and entities[eid][0] in (state if isinstance(state, list) else [state]))
    env.tests["is_number"] = ha_is_number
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
    # 0.8.4 (#17): is_number() of a sub-item raises for a missing key, so it guards nothing
    F + "{% if is_number(f['t']) %}{{ f['t'] | float }}{% endif %}",
    F + "{% if is_number(f.t) %}{{ f.t | float }}{% endif %}",
    F + "{% if f['t'] | is_number %}{{ f['t'] | float }}{% endif %}",
    "{% if is_number(state_attr(x, 'd')['t']) %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}",
    "{% if is_number(states.sun.sun.attributes.d.t) %}{{ states.sun.sun.attributes.d.t | float }}{% endif %}",
    F + "{% set g = f['t'] %}{% if is_number(g) %}{{ g | float }}{% endif %}",
    # 0.8.4 (#18): not in / != on an attribute: a missing attribute is none, which passes
    "{% if " + SX + " not in ['unknown', 'unavailable'] %}{{ " + SX + " | float }}{% endif %}",
    "{% if " + SX + " != 'unavailable' %}{{ " + SX + " | float }}{% endif %}",
    "{% if states.sun.sun.attributes.d.t not in ['unknown', 'unavailable'] %}{{ states.sun.sun.attributes.d.t | float }}{% endif %}",
    "{% if states.sun.sun.attributes.d.t != 'unavailable' %}{{ states.sun.sun.attributes.d.t | float }}{% endif %}",
    "{% if state_attr(x, 'a') not in ['unknown', 'unavailable'] %}{{ state_attr(x, 'a') | float }}{% endif %}",
    "{% set a = " + SX + " %}{% if a not in ['unknown', 'unavailable'] %}{{ a | float }}{% endif %}",
    "{% if " + SX + " in ['unknown', 'unavailable'] %}0{% else %}{{ " + SX + " | float }}{% endif %}",
    # 0.8.4 fix round: a key named `state` is a key; a list with `none` guards only what is none when missing
    F + "{% if f.state != 'unavailable' %}{{ f.state | float }}{% endif %}",
    F + "{% if f.state not in ['unknown', 'unavailable'] %}{{ f.state | float }}{% endif %}",
    F + "{% if is_number(f.state) %}{{ f.state | float }}{% endif %}",
    F + "{% if is_number(f['state']) %}{{ f['state'] | float }}{% endif %}",
    F + "{% if f['state'] | is_number %}{{ f['state'] | float }}{% endif %}",
    F + "{% if f['t'] not in ['unknown', 'unavailable', none] %}{{ f['t'] | float }}{% endif %}",
    F + "{% if f.t not in ['unknown', 'unavailable', none] %}{{ f.t | float }}{% endif %}",
    "{% if states.sun.sun.attributes.x not in ['unknown', 'unavailable', none] %}{{ states.sun.sun.attributes.x | float }}{% endif %}",
    "{% if " + SX + " not in ['unknown', 'unavailable', 'none'] %}{{ " + SX + " | float }}{% endif %}",
    "{% set a = states.sun.sun.attributes.x %}{% if a is not none %}{{ a | float }}{% endif %}",
    "{% set a = states.sun.sun.attributes.x %}{% if a not in ['unknown', 'unavailable', none] %}{{ a | float }}{% endif %}",
    "{% if states.sun.sun.attributes.x is not none %}{{ states.sun.sun.attributes.x | float }}{% endif %}",
    "{% if states.sun.sun.attributes.x != none %}{{ states.sun.sun.attributes.x | float }}{% endif %}",
    "{% if is_number(states.sun.sun.attributes.x) %}{{ states.sun.sun.attributes.x | float }}{% endif %}",
    F + "{% if is_number(f['t'].get('u')) %}{{ f['t'].get('u') | float }}{% endif %}",
    # 0.8.5 (#18): the variable is set again after the guard, so the guard covered the old value only
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% set y = 'moon.moon' %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{%- set y = 'moon.moon' -%}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% if true %}{% set y = 'moon.moon' %}{% endif %}{{ states(y) | float }}{% endif %}",
    "{% set a = states('sun.sun') %}{% if is_number(a) %}{% set a = states('moon.moon') %}{{ a | float }}{% endif %}",
    "{% set a = " + SX + " %}{% if a is not none %}{% set a = state_attr('moon.moon', 'x') %}{{ a | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% if false %}{% else %}{% set y = 'moon.moon' %}{% endif %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% for i in [1] %}{% set y = 'moon.moon' %}{{ states(y) | float }}{% endfor %}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% for y in ['moon.moon'] %}{{ states(y) | float }}{% endfor %}{% endif %}",
    "{% set y = 'moon.moon' %}{% for y in ['sun.sun'] %}{% if has_value(y) %}{% set y = 'moon.moon' %}{{ states(y) | float }}{% endif %}{% endfor %}",
    # 0.8.4 (#18): is not none on a variable that holds a state is always true
    "{% set s = states('sun.sun') %}{% if s is not none %}{{ s | float }}{% endif %}",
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
    # 0.8.4 (#17): `is number` is false for Undefined; is_number() of a whole read is none-safe
    F + "{% if f.t is number %}{{ f.t | float }}{% endif %}",
    "{% if state_attr(x, 'd')['t'] is number %}{{ state_attr(x, 'd')['t'] | float }}{% endif %}",
    F + "{% set g = f['t'] %}{% if g is number %}{{ g | float }}{% endif %}",
    # 0.8.4 fix round: `none` in the list is what a missing state_attr() is
    "{% if " + SX + " not in ['unknown', 'unavailable', none] %}{{ " + SX + " | float }}{% endif %}",
    "{% if " + SX + " not in ['unknown', 'unavailable', None] %}{{ " + SX + " | float }}{% endif %}",
    "{% if " + SX + " not in [none, 'unknown', 'unavailable'] %}{{ " + SX + " | float }}{% endif %}",
    "{% if state_attr(x, 'a') not in ['unknown', 'unavailable', none] %}{{ state_attr(x, 'a') | float }}{% endif %}",
    "{% set a = " + SX + " %}{% if a not in ['unknown', 'unavailable', none] %}{{ a | float }}{% endif %}",
    "{% if " + SX + " in ['unknown', 'unavailable', none] %}0{% else %}{{ " + SX + " | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s not in ['unknown', 'unavailable', none] %}{{ s | float }}{% endif %}",
    # 0.8.4 (#18): the same test on a state; is not none on a variable holding an attribute
    "{% if states('sun.sun') not in ['unknown', 'unavailable'] %}{{ states('sun.sun') | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s not in ['unknown', 'unavailable'] %}{{ s | float }}{% endif %}",
    "{% set a = " + SX + " %}{% if a is not none %}{{ a | float }}{% endif %}",
    "{% set a = " + SX + " %}{% if a != none %}{{ a | float }}{% endif %}",
    "{% set a = " + SX + " %}{% if a is none %}0{% else %}{{ a | float }}{% endif %}",
    # 0.8.5 (#18): the variable is set again to the same id, or another variable is set
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% set y = ('sun.sun') %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{%+ set y = 'sun.sun' | lower +%}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% set z = 'moon.moon' %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{{ states(y) | float }}{% set y = 'moon.moon' %}{% endif %}",
    # 0.8.5 (#18): a set in an earlier branch does not run when a later elif/else does; a set or a loop variable
    # inside a for loop, or a macro body, does not leave it
    "{% set v = states('sun.sun') %}{% if not is_number(v) %}{% set v = 0 %}{% else %}{{ v | float }}{% endif %}",
    "{% set v = states('sun.sun') %}{% if not is_number(v) %}{% set v = 0 %}{% elif v | float > 3 %}big{% endif %}",
    "{% set v = states('sun.sun') %}{% if v in ['unknown', 'unavailable'] %}{% set v = 0 %}{% else %}{{ v | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if not has_value(y) %}{% set y = 'moon.moon' %}{% else %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% if false %}{% set y = 'moon.moon' %}{% else %}{{ states(y) | float }}{% endif %}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% for i in [1] %}{% set y = 'moon.moon' %}{% endfor %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% for y in ['moon.moon'] %}{{ y }}{% endfor %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% macro mm() %}{% set y = 'moon.moon' %}{% endmacro %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% macro mm() %}{% if true %}{% set y = 'moon.moon' %}{% endif %}{% endmacro %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% filter upper %}{% set y = 'moon.moon' %}{% endfilter %}{{ states(y) | float }}{% endif %}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% with %}{% set y = 'moon.moon' %}{% endwith %}{{ states(y) | float }}{% endif %}",
    # 0.8.4 (#18): an id held in a variable is the literal id, however it is spelled
    "{% set i = ('sun.sun') %}{% if state_attr('sun.sun', 'x') is not none %}{{ state_attr(i, 'x') | float }}{% endif %}",
    "{% set i = 'sun.sun' | lower %}{% if state_attr(i, 'x') is not none %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}",
    # 0.8.6 (#23): a guard written inside the macro body still covers its read
    "{% macro mm() %}{% if has_value('sun.sun') %}{{ states('sun.sun') | float }}{% endif %}{% endmacro %}{{ mm() }}",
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
    """HA's is_number is `float(value)`, which raises on Undefined, so `is_number(f['t'])` raises where `float` would:
    it is not a guard (0.8.4, #17; before, it was one that raised itself). Jinja's `is number` test is safe:
    `Undefined is number` is false."""
    template = F + "{% if is_number(f['t']) %}{{ f['t'] | float }}{% endif %}"
    assert _flagged(template)
    assert "no key" in raises_in(template)
    assert raises_in(F + "{{ f['t'] | float }}") == raises_in(template)  # it guards nothing: the same scenarios raise


def test_is_number_of_a_whole_attribute_read_is_safe_and_of_a_sub_item_is_not():
    for template in ("{% if is_number(" + SX + ") %}{{ " + SX + " | float }}{% endif %}",
                     F + "{% if f is number %}{{ f | float }}{% endif %}"):
        assert not _flagged(template)
        assert raises_in(template) == []
    for template in (F + "{% if is_number(f.t) %}{{ f.t | float }}{% endif %}",
                     "{% if is_number(states.sun.sun.attributes.d.t) %}{{ states.sun.sun.attributes.d.t | float }}{% endif %}"):
        assert _flagged(template)
        assert "no key" in raises_in(template)


def test_a_variable_set_from_get_is_none_for_a_missing_key_so_is_number_of_it_is_safe_for_the_key():
    """`d.get('t')` is none for a missing key, and is_number(None) is false: the guard works for a missing key (the
    decision for #17: `is_number(d.get('t'))` stays a guard). It raises only when `d` itself is not a dict, where
    the read it guards raises the same way."""
    for template in (F + "{% if is_number(f.get('t')) %}{{ f.get('t') | float }}{% endif %}",
                     F + "{% set g = f.get('t') %}{% if is_number(g) %}{{ g | float }}{% endif %}"):
        assert not _flagged(template)
        assert "no key" not in raises_in(template)
    for name, entities in SCENARIOS.items():
        unguarded = F + "{{ f.get('t') | float }}"
        if name != "no key" and name != "complete":
            with pytest.raises((TemplateError, ValueError)):
                render(unguarded, entities)


TRIGGER = {
    "unavailable": StateObject("unavailable", {}),
    "unknown": StateObject("unknown", {}),
    "number": StateObject("5", {}),
    "number with attribute": StateObject("5", {"t": 3}),
}


@pytest.mark.parametrize("guard", ["trigger.to_state.state not in ['unknown', 'unavailable']",
                                   "trigger.to_state.state != 'unavailable' and trigger.to_state.state != 'unknown'"])
def test_not_in_on_the_state_of_a_state_object_never_raises(guard):
    template = "{% if " + guard + " %}{{ trigger.to_state.state | float }}{% endif %}"
    assert not _flagged(template)
    for name, to_state in TRIGGER.items():
        render(template, {}, trigger=type("Trigger", (), {"to_state": to_state})())


def test_not_in_on_an_attribute_of_a_state_object_raises_for_a_missing_attribute():
    template = ("{% if trigger.to_state.attributes.t not in ['unknown', 'unavailable'] %}"
                "{{ trigger.to_state.attributes.t | float }}{% endif %}")
    assert _flagged(template)
    with pytest.raises((TemplateError, ValueError)):
        render(template, {}, trigger=type("Trigger", (), {"to_state": TRIGGER["number"]})())


def _with_objects(template: str, state="5", attributes=None):
    obj = StateObject(state, {} if attributes is None else attributes)
    return render(template, {}, this=obj, trigger=type("Trigger", (), {"to_state": obj, "from_state": obj})())


@pytest.mark.parametrize("guard", ["this.attributes.state != 'unavailable'",
                                   "trigger.to_state.attributes.state not in ['unknown', 'unavailable']",
                                   "is_number(this.attributes.state)", "is_number(trigger.to_state.attributes.state)"])
def test_a_key_named_state_after_attributes_raises_when_the_attribute_is_missing(guard):
    read = guard.removeprefix("is_number(").split(" ")[0].removesuffix(")")
    template = "{% if " + guard + " %}{{ " + read + " | float }}{% endif %}"
    assert _flagged(template)
    with pytest.raises((TemplateError, ValueError)):
        _with_objects(template)  # the attribute `state` is missing from the attributes
    _with_objects(template, attributes={"state": 3})


def test_a_state_object_s_own_state_is_always_there():
    for obj in ("this", "trigger.to_state", "trigger.from_state"):
        for guard in (f"{obj}.state != 'unavailable' and {obj}.state != 'unknown'", f"is_number({obj}.state)"):
            template = "{% if " + guard + " %}{{ " + obj + ".state | float }}{% endif %}"
            assert not _flagged(template)
            for state in ("unavailable", "unknown", "5"):
                _with_objects(template, state=state)


def test_a_list_with_none_is_a_guard_for_state_attr_only():
    """`state_attr()` of a missing attribute is none, which is in the list; a missing key or a `states.` attribute is
    undefined, which is not (0.8.4 fix round)."""
    quiet = "{% if " + SX + " not in ['unknown', 'unavailable', none] %}{{ " + SX + " | float }}{% endif %}"
    assert not _flagged(quiet) and raises_in(quiet) == []
    for template in (F + "{% if f['t'] not in ['unknown', 'unavailable', none] %}{{ f['t'] | float }}{% endif %}",
                     "{% if states.sun.sun.attributes.x not in ['unknown', 'unavailable', none] %}"
                     "{{ states.sun.sun.attributes.x | float }}{% endif %}"):
        assert _flagged(template)
        assert raises_in(template)


def test_none_is_not_the_string_none_and_NONE_is_undefined():
    for items in ("'none'", "NONE"):
        template = "{% if " + SX + " not in ['unknown', 'unavailable', " + items + "] %}{{ " + SX + " | float }}{% endif %}"
        assert _flagged(template)
        assert raises_in(template)


def test_is_not_none_is_true_for_an_undefined_states_attribute_path():
    """#20: through `states.` a missing attribute is undefined, not none."""
    assert render("{{ states.sun.sun.attributes.q is not none }}", {ID: ("5", {})}) == "True"
    assert render("{{ state_attr('sun.sun', 'q') is not none }}", {ID: ("5", {})}) == "False"
    template = "{% if states.sun.sun.attributes.x is not none %}{{ states.sun.sun.attributes.x | float }}{% endif %}"
    assert _flagged(template)
    assert "no attribute" in raises_in(template)


def test_get_after_a_missing_key_raises():
    """`f['t']` is undefined, and `.get` of it is a call of undefined; `d.get('t')` is none and `.get` of it raises."""
    template = F + "{% if is_number(f['t'].get('u')) %}{{ f['t'].get('u') | float }}{% endif %}"
    assert _flagged(template)
    assert "no key" in raises_in(template)
    for guard in ("is_number(f.get('t'))", "f.get('t') is number"):
        template = F + "{% if " + guard + " %}{{ f.get('t') | float }}{% endif %}"
        assert not _flagged(template)
        assert "no key" not in raises_in(template)


def test_a_filter_turns_a_missing_attribute_into_the_string_none_which_float_rejects():
    """So `is not none` on a variable set from a filtered attribute passes and `float` raises (0.8.4 fix round 2)."""
    for origin in ("state_attr('sun.sun', 'x') | replace(',', '.')", "state_attr('sun.sun', 'x') | string",
                   "state_attr('sun.sun', 'x') | trim", "state_attr('sun.sun', 'x') ~ ''"):
        assert render("{{ " + origin + " }}", {ID: ("5", {})}) == "None"
        template = "{% set a = " + origin + " %}{% if a is not none %}{{ a | float }}{% endif %}"
        assert _flagged(template)
        assert {"no entity", "unavailable", "no attribute"} <= set(raises_in(template))
    bare = "{% set a = state_attr('sun.sun', 'x') %}{% if a is not none %}{{ a | float }}{% endif %}"
    assert not _flagged(bare)
    assert raises_in(bare) == []


def test_a_variable_named_something_state_holding_an_attribute_has_a_key_named_state():
    for name in ("battery_state", "my_state"):
        guard = f"{name}.state not in ['unknown', 'unavailable']"
        template = ("{% set " + name + " = state_attr('sun.sun', 'd') %}{% if " + guard + " %}{{ " + name
                    + ".state | float }}{% endif %}")
        assert _flagged(template)
        assert "no key" in raises_in(template)


def test_the_state_of_a_states_object_never_raises_for_an_entity_that_exists():
    """`states.x.y.state` is undefined only for a missing entity, where `!=` and `not in` on it raise too; T102 assumes
    the entity exists and R301 checks it. is_number of it is as safe as they are."""
    here = {k: v for k, v in SCENARIOS.items() if k != "no entity"}
    for guard in ("is_number(states.sun.sun.state)", "states.sun.sun.state | is_number",
                  "states.sun.sun.state not in ['unknown', 'unavailable']"):
        template = "{% if " + guard + " %}{{ states.sun.sun.state | float }}{% endif %}"
        assert not _flagged(template)
        for name, entities in here.items():
            render(template, entities)
    for guard in ("is_number(states.sun.sun.state)", "states.sun.sun.state != 'unavailable'",
                  "states.sun.sun.state not in ['unknown', 'unavailable']"):
        template = "{% if " + guard + " %}{{ states.sun.sun.state | float }}{% endif %}"
        with pytest.raises((TemplateError, ValueError)):
            render(template, {})  # a missing entity: all three raise alike


def test_the_state_of_a_macro_parameter_or_a_variable_holding_a_state_object_never_raises():
    """`new_state.state` of a state object is always there (R301 checks the entity exists), so is_number and the
    `!=` / `not in` tests on it are safe for every state value (0.8.4 fix round 3)."""
    for guard in ("is_number(new_state.state)", "new_state.state | is_number", "new_state.state != 'unavailable'",
                  "new_state.state not in ['unknown', 'unavailable']"):
        template = "{% if " + guard + " %}{{ new_state.state | float }}{% endif %}"
        assert not _flagged(template)
        for state in ("5", "unavailable", "unknown"):
            if "!=" in guard and state == "unknown":
                continue  # `!= 'unavailable'` alone passes 'unknown': a known limit of that guard, not of this change
            render(template, {}, new_state=StateObject(state, {}))
    held = "{% set new_state = states.sun.sun %}"
    template = held + "{% if is_number(new_state.state) %}{{ new_state.state | float }}{% endif %}"
    assert not _flagged(template)
    for name, entities in SCENARIOS.items():
        if name != "no entity":
            render(template, entities)


def test_the_state_of_a_variable_holding_an_attribute_may_be_a_missing_key():
    for guard in ("is_number(battery_state.state)", "battery_state.state != 'unavailable'",
                  "battery_state.state not in ['unknown', 'unavailable']"):
        template = ("{% set battery_state = state_attr('sun.sun', 'd') %}{% if " + guard
                    + " %}{{ battery_state.state | float }}{% endif %}")
        assert _flagged(template)
        assert "no key" in raises_in(template)


def test_the_state_of_a_mapping_held_in_a_variable_named_state_may_be_a_missing_key():
    """`states.sun.sun.attributes` and `state_attr(...) | default({})` are mappings: their `state` is a key (0.8.4 fix round 4)."""
    for origin in ("states.sun.sun.attributes", "state_attr('sun.sun', 'd') | default({})"):
        for guard in ("g_state.state != 'unavailable'", "g_state.state not in ['unknown', 'unavailable']",
                      "is_number(g_state.state)"):
            template = "{% set g_state = " + origin + " %}{% if " + guard + " %}{{ g_state.state | float }}{% endif %}"
            assert _flagged(template), template
            assert raises_in(template), template
    for origin in ("states.sun.sun",):
        template = "{% set g_state = " + origin + " %}{% if is_number(g_state.state) %}{{ g_state.state | float }}{% endif %}"
        assert not _flagged(template)


def test_one_element_of_expand_and_an_inline_if_of_state_objects_are_state_objects():
    """`expand(x) | first` and `a if c else b` of state objects have a `.state`, as `states.x.y` does; they raise only for
    a missing entity, which R301 reports (0.8.4 fix round 5)."""
    here = {k: v for k, v in SCENARIOS.items() if k != "no entity"}
    for origin in ("expand('sun.sun') | first", "expand('sun.sun') | last", "expand('sun.sun')[0]",
                   "states.sun.sun if c else states.sun.sun"):
        template = ("{% set n_state = " + origin + " %}{% if is_number(n_state.state) %}{{ n_state.state | float }}"
                    "{% endif %}")
        assert not _flagged(template), origin
        for name, entities in here.items():
            render(template, entities, c=True)
            render(template, entities, c=False)


def test_a_mapping_taken_out_of_expand_or_an_inline_if_has_a_key_state_that_may_be_missing():
    for origin in ("expand('sun.sun') | map(attribute='attributes') | first", "expand('sun.sun') | list",
                   "states.sun.sun.attributes if c else states.sun.sun"):
        template = ("{% set n_state = " + origin + " %}{% if is_number(n_state.state) %}{{ n_state.state | float }}"
                    "{% endif %}")
        assert _flagged(template), origin
    mapping = ("{% set n_state = expand('sun.sun') | map(attribute='attributes') | first %}"
               "{% if is_number(n_state.state) %}{{ n_state.state | float }}{% endif %}")
    assert raises_in(mapping)


# --- 0.8.6: .state of a state-object variable (#22), a guard outside a macro (#23) -------------------------------

SUN, MOON = ("sun.sun", "moon.moon")
STATE_VARIABLE = [  # the template, and the entities for which the guard passes and the read raises
    ("{% set s = states.sun.sun %}{{ s.state | float }}", {SUN: ("unavailable", {})}),
    ("{% set s = expand('sun.sun') | first %}{{ s.state | float }}", {SUN: ("unavailable", {})}),
    ("{% set s = states.sun.sun %}{% if has_value('moon.moon') %}{{ s.state | float }}{% endif %}",
     {SUN: ("unavailable", {}), MOON: ("5", {})}),
    ("{% set s = states.sun.sun %}{% if is_number(s.state) %}{% set s = states.moon.moon %}{{ s.state | float }}{% endif %}",
     {SUN: ("5", {}), MOON: ("unavailable", {})}),
]


@pytest.mark.parametrize(("template", "entities"), STATE_VARIABLE)
def test_the_state_of_a_variable_holding_a_state_object_raises_in_HA_when_the_entity_is_unavailable(template, entities):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, entities)


@pytest.mark.parametrize("template", [
    "{% set s = states.sun.sun %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}",
    "{% set s = states.sun.sun %}{% if has_value('sun.sun') %}{{ s.state | float }}{% endif %}",
    "{% set s = states.sun.sun %}{% if s.state not in ['unknown', 'unavailable'] %}{{ s.state | float }}{% endif %}",
    "{% set s = states.sun.sun %}{{ s.state | float(0) }}",
    "{% set s = expand('sun.sun') | first %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}",
    "{% macro o() %}{% if has_value('sun.sun') %}{% macro i() %}x{% endmacro %}{{ states('sun.sun') | float }}{% endif %}{% endmacro %}{{ o() }}",
])
def test_a_guarded_or_defaulted_state_of_a_state_object_variable_never_raises_in_HA(template):
    assert not _flagged(template), template
    for name, entities in SCENARIOS.items():
        if name != "no entity":  # T102 assumes the entity exists; R301 checks it
            render(template, entities)


def test_a_trigger_or_this_variable_is_reported_as_the_direct_read_is():
    for obj in ("trigger.to_state", "this"):
        direct = "{{ " + obj + ".state | float }}"
        held = "{% set t = " + obj + " %}{{ t.state | float }}"
        assert _flagged(direct) == _flagged(held) is True
        for state in ("unavailable", "unknown"):
            for template in (direct, held):
                with pytest.raises((TemplateError, ValueError)):
                    _with_objects(template, state=state)
        guarded = "{% set t = " + obj + " %}{% if is_number(t.state) %}{{ t.state | float }}{% endif %}"
        assert not _flagged(guarded)
        for state in ("unavailable", "unknown", "5"):
            _with_objects(guarded, state=state)


@pytest.mark.parametrize("template", [
    "{% if has_value('sun.sun') %}{% macro mm() %}{{ states('sun.sun') | float }}{% endmacro %}{% endif %}{{ flip() }}{{ mm() }}",
    "{% set y = 'sun.sun' %}{% if has_value(y) %}{% macro mm() %}{% set y = 'sun.sun' %}{{ states(y) | float }}{% endmacro %}"
    "{% endif %}{{ flip() }}{{ mm() }}",
])
def test_a_guard_outside_a_macro_does_not_cover_a_read_in_its_body(template):
    """The guard is true where the macro is defined; the macro is called later, when the entity is unavailable."""
    assert _flagged(template.replace("{{ flip() }}", "")), template
    entities = {"sun.sun": ("5", {})}

    def flip():
        entities["sun.sun"] = ("unavailable", {})
        return ""

    with pytest.raises((TemplateError, ValueError)):
        render(template, entities, flip=flip)


# --- 0.8.7: more ways to hold a state object (#25) ---------------------------------------------------------------

HERE = {k: v for k, v in SCENARIOS.items() if k != "no entity"}  # T102 assumes the entity exists; R301 checks it
UNAVAILABLE = {SUN: ("unavailable", {})}
HELD = [  # a state object in a variable, however it got there; each raises when the entity is unavailable
    "{% set s = states.sun.sun %}{% set t = s %}{{ t.state | float }}",
    "{% set s = states.sun.sun %}{% set t = s %}{% set u = t %}{{ u.state | float }}",
    "{% set s = states['sun.sun'] %}{{ s.state | float }}",
    "{% set s = states[\"sun.sun\"] %}{{ s.state | float }}",
    "{% with s = states.sun.sun %}{{ s.state | float }}{% endwith %}",
    "{% with a = 1, s = states.sun.sun %}{{ s.state | float }}{% endwith %}",
    "{% for s in expand('sun.sun') %}{{ s.state | float }}{% endfor %}",
    "{% for s in states.sun %}{{ s.state | float }}{% endfor %}",
    "{% for s in states.sun | selectattr('attributes', 'defined') %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') | rejectattr('entity_id', 'eq', 'moon.moon') | list %}{{ s.state | float }}{% endfor %}",
    "{% set s = states.sun.sun %}{{ s['state'] | float }}",
    "{% set s = states.sun.sun %}{{ s[\"state\"] | float }}",
    "{% set s = states.sun.sun %}{% set t = s %}{{ t['state'] | float }}",
    "{% for s in expand('sun.sun') %}{% set t = s %}{{ t.state | float }}{% endfor %}",
]


@pytest.mark.parametrize("template", HELD)
def test_the_state_of_a_state_object_held_in_a_variable_raises_in_HA_when_the_entity_is_unavailable(template):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, UNAVAILABLE)


GUARDS = ["is_number({r})", "{r} | is_number", "{r} is number", "{r} != 'unavailable'", "{r} not in ['unknown', 'unavailable']"]
QUIET_HELD = [  # the same shapes, guarded or with a default: never raise
    "{% set s = states.sun.sun %}{% set t = s %}{% if has_value('sun.sun') %}{{ t.state | float }}{% endif %}",
    "{% set s = states['sun.sun'] %}{% if has_value('sun.sun') %}{{ s.state | float }}{% endif %}",
    "{% with s = states.sun.sun %}{% if has_value('sun.sun') %}{{ s.state | float }}{% endif %}{% endwith %}",
    "{% for s in expand('sun.sun') %}{{ s.state | float(0) }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{{ float(s.state, 0) }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{{ s['state'] | float(0) }}{% endfor %}",
    "{% set s = states.sun.sun %}{{ s['state'] | float(0) }}",
    "{% for s in expand('sun.sun') %}{% if has_value(s.entity_id) %}{{ s.state | float }}{% endif %}{% endfor %}",
    "{% for s in expand('sun.sun') %}{% if is_number(states(s.entity_id)) %}{{ s.state | float }}{% endif %}{% endfor %}",
    # a loop over something that is not a sequence of state objects, or one that keeps only numeric states
    "{% for s in ['1', '2'] %}{{ s | float }}{% endfor %}",
    "{% for s in [state_attr('sun.sun', 'x')] %}{{ s | float(0) }}{% endfor %}",
    "{% for k, v in states.sun.sun.attributes.items() %}{{ v | float(0) }}{% endfor %}",
    "{% for s in expand('sun.sun') | selectattr('state', 'is_number') %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') | rejectattr('state', 'in', ['unknown', 'unavailable']) %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') if is_number(s.state) %}{{ s.state | float }}{% endfor %}",
    "{% for s in states.sun | selectattr('state', 'ne', 'unavailable') | list %}{{ s.state | float }}{% endfor %}",
]


@pytest.mark.parametrize("guard", GUARDS)
@pytest.mark.parametrize("held", [
    "{% set s = states.sun.sun %}{% set t = s %}{r}",
    "{% set s = states['sun.sun'] %}{r}",
    "{% with s = states.sun.sun %}{r}{% endwith %}",
    "{% for s in expand('sun.sun') %}{r}{% endfor %}",
    "{% for s in states.sun %}{r}{% endfor %}",
])
def test_a_guard_on_the_state_of_a_variable_holding_a_state_object_never_raises(held, guard):
    name = "t" if "set t = s" in held else "s"
    template = held.replace("{r}", "{% if " + guard.format(r=name + ".state") + " %}{{ " + name + ".state | float }}{% endif %}")
    assert not _flagged(template), template
    for entities in HERE.values():
        render(template, entities)
    if "!= 'unavailable'" not in guard:  # that guard says nothing about `unknown`, as in 0.8.6
        render(template, {SUN: ("unknown", {})})


@pytest.mark.parametrize("template", QUIET_HELD)
def test_a_guarded_defaulted_or_unrelated_variable_never_raises_in_HA(template):
    assert not _flagged(template), template
    for entities in HERE.values():
        render(template, entities)


def test_a_loop_variable_is_not_a_state_object_outside_its_loop_or_after_another_loop_reuses_its_name():
    inside_out = "{% for s in expand('sun.sun') %}{% endfor %}{{ s.state | float }}"
    assert not _flagged(inside_out)  # `s` is not defined after the loop: an origin T102 cannot see
    reused = "{% set s = states.sun.sun %}{% for s in ['1', '2'] %}{{ s | float }}{% endfor %}"
    assert not _flagged(reused)
    render(reused, UNAVAILABLE)
    assert not _flagged("{% set s = states.sun.sun %}{% for s in x %}{{ s.state | float }}{% endfor %}")  # not a state object


def test_a_with_binding_does_not_leave_the_block():
    template = "{% with s = states.sun.sun %}{% endwith %}{{ s.state | float }}"
    assert not _flagged(template)  # `s` is not defined here


@pytest.mark.parametrize("template", [
    "{% macro mm(s) %}{{ s.state | float }}{% endmacro %}{{ mm(states.sun.sun) }}",
    "{% macro mm(s) %}{% for t in s %}{{ t.state | float }}{% endfor %}{% endmacro %}{{ mm(expand('sun.sun')) }}",
])
def test_a_macro_parameter_stays_an_origin_t102_does_not_see(template):
    """The caller decides what is passed in: flagging it would hit callers that guard (README, known limits)."""
    assert not _flagged(template)


# --- 0.8.7: a guard on one entity does not cover an inline-if object of two (#26) --------------------------------

TWO = "{% set s = states.sun.sun if c else states.moon.moon %}"


@pytest.mark.parametrize(("guard", "entities", "c"), [
    ("has_value('sun.sun')", {SUN: ("5", {}), MOON: ("unavailable", {})}, False),
    ("has_value('moon.moon')", {SUN: ("unavailable", {}), MOON: ("5", {})}, True),
    ("is_number(states('sun.sun'))", {SUN: ("5", {}), MOON: ("unknown", {})}, False),
    ("has_value('sun.sun') or has_value('moon.moon')", {SUN: ("5", {}), MOON: ("unavailable", {})}, False),
])
def test_a_guard_on_one_entity_leaves_an_inline_if_of_two_state_objects_raising_in_HA(guard, entities, c):
    template = TWO + "{% if " + guard + " %}{{ s.state | float }}{% endif %}"
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, entities, c=c)


@pytest.mark.parametrize("guard", [
    "has_value('sun.sun') and has_value('moon.moon')",
    "is_number(s.state)",
    "s.state not in ['unknown', 'unavailable']",
    "has_value(s.entity_id)",
])
def test_a_guard_on_every_branch_or_the_variables_own_state_never_raises_in_HA(guard):
    template = TWO + "{% if " + guard + " %}{{ s.state | float }}{% endif %}"
    assert not _flagged(template), template
    for sun in ("5", "unavailable", "unknown"):
        for moon in ("5", "unavailable", "unknown"):
            for c in (True, False):
                render(template, {SUN: (sun, {}), MOON: (moon, {})}, c=c)


# --- 0.8.7: a regex test on a state is a guard when its pattern does not match a missing value -------------------

REGEX_GUARDED = [
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[0-9.]+$') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_search('^[0-9]') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('[0-9]') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^-?[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^\\\\s*[+-]?[0-9]') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s is match('^[0-9.]+$') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s is search('^-?[0-9]') %}{{ s | float }}{% endif %}",
    "{% if states('sun.sun') | string | trim | lower | regex_match('^[0-9.]+$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% if states.sun.sun.state | string | regex_match('^[0-9.]+$') %}{{ states.sun.sun.state | float }}{% endif %}",
    "{% if states('sun.sun') | regex_match('^[0-9]+$', true) is false %}{% else %}{% endif %}",
    "{% if states('sun.sun') | regex_match('^[0-9]+$', ignorecase=true) %}{{ states('sun.sun') | float }}{% endif %}",
    "{% if states('sun.sun') | regex_match('^[0-9.]+$') and true %}{{ states('sun.sun') | float }}{% endif %}",
    "{{ states('sun.sun') | float if states('sun.sun') | regex_match('^[0-9.]+$') else 0 }}",
    "{{ states('sun.sun') | regex_match('^[0-9.]+$') and states('sun.sun') | float > 1 }}",
    "{% if state_attr('sun.sun', 'x') | regex_match('^[0-9.]+$') %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}",
    "{% for e in states.sun %}{% if e.state | string | regex_match('^[0-9.]+$') %}{{ e.state | int }}{% endif %}{% endfor %}",
    "{% for e in expand('sun.sun') %}{% if e.state is match('^[0-9.]+$') %}{{ e.state | float }}{% endif %}{% endfor %}",
]


@pytest.mark.parametrize("template", REGEX_GUARDED)
def test_a_regex_guard_whose_pattern_misses_the_missing_values_never_raises_in_HA(template):
    assert not _flagged(template), template
    for entities in HERE.values():
        render(template, entities)
    render(template, {SUN: ("unknown", {})})
    render(template, {SUN: ("unavailable", {"x": None})})


REGEX_NOT_GUARDING = [  # the pattern matches a missing value, or the test is negated or unresolved: each raises
    "{% set s = states('sun.sun') %}{% if s | regex_match('.*') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[a-z]+$') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_search('un') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[A-Z]+$', true) %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[0-9]*') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[0-9]?') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[0-9]{0,3}') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^[0-9]{,3}') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_search('[0-9]*') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s | regex_match('^(?:[0-9]|u)') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if not s | regex_match('^[0-9.]+$') %}{{ s | float }}{% endif %}",
    "{% set s = states('sun.sun') %}{% if s is not match('^[0-9.]+$') %}{{ s | float }}{% endif %}",
]


@pytest.mark.parametrize("template", REGEX_NOT_GUARDING)
def test_a_regex_test_that_matches_a_missing_value_or_is_negated_is_not_a_guard(template):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, UNAVAILABLE)


@pytest.mark.parametrize("test", [
    "s | regex_match('^[0-9.]*$')",  # matches '' (an empty state), though not 'unavailable': not proved
    "s | regex_match('(')",  # does not compile
    "s | regex_match(p)",
    "s | regex_match('^' ~ '[0-9]+$')",
    "s | regex_match('^[0-9]+$', ic)",
    "s | regex_match('^[0-9]+$', true, 1)",
    "s | regex_match('^[0-9]+$', flags=1)",
    "s | regex_match('^[0-9]+$') | bool",
    "s | regex_match('^[0-9]+$') == false",
    "s | regex_replace('x', 'y') | regex_match('^[0-9]+$')",
    "s | regex_replace('^[0-9]+$', '')",
    "s | regex_findall('[0-9]+')",
    "iif(s | regex_match('^[0-9]+$'), false, true)",
    "[s | regex_match('^[0-9]+$')]",
    "s | regex_match('^[0-9]+$') or x",
    "t | regex_match('^[0-9]+$')",
])
def test_a_regex_test_that_is_not_proved_to_miss_the_missing_values_is_not_a_guard(test):
    template = "{% set s = states('sun.sun') %}{% set t = states('moon.moon') %}{% if " + test + " %}{{ s | float }}{% endif %}"
    assert _flagged(template), test


# What the shape rule accepts: a pattern that starts with a digit class that must match once. HA matches it with `re`
# (`re.compile(find, flags).match(str(value))`, or `.search`), and none of these matches a missing state, or `str(None)`.
SHAPE_GUARDS = ["^[0-9.]+$", "^-?\\d+(\\.\\d+)?([eE][-+]?\\d+)?$", "^\\d", "^\\s*[+-]?[0-9]", "^[-+]?[0-9,]+", "^-?\\d{1,3}$", "^[.0-9]+?"]


@pytest.mark.parametrize("pattern", SHAPE_GUARDS)
@pytest.mark.parametrize("missing", ["unknown", "unavailable", "none", "None", "", None, "UNKNOWN"])
def test_a_pattern_the_shape_rule_accepts_matches_no_missing_value_in_HA(pattern, missing):
    for ignorecase in (False, True):
        assert not ha_regex_match(missing, pattern, ignorecase) and not ha_regex_search(missing, pattern, ignorecase)


# --- 0.8.7 review: the regex subject, loops filtered or skipped by a test on the entity --------------------------------


@pytest.mark.parametrize("template", [
    "{% if states.sun.sun | regex_search('[0-9]') %}{{ states.sun.sun.state | float }}{% endif %}",
    "{% set s = states.sun.sun %}{% if s | regex_search('[0-9]') %}{{ s.state | float }}{% endif %}",
    "{% for s in expand('sun.sun') %}{% if s | regex_search('[0-9]') %}{{ s.state | float }}{% endif %}{% endfor %}",
    "{% if states('sun.sun').upper() | regex_match('^[A-Z0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% if states('sun.sun')[3:] | regex_match('^vailable$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% if states('sun.sun')[0] | regex_match('^[0-9u]$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% if states('sun.sun').replace('una', '5') | regex_match('^5') %}{{ states('sun.sun') | float }}{% endif %}",
])
def test_a_regex_test_on_anything_but_the_state_string_is_not_a_guard(template):
    """`str()` of a state object holds digits, and a slice or a method changes the string the pattern is checked on."""
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, UNAVAILABLE)


@pytest.mark.parametrize("template", [
    "{% for s in expand('sun.sun') | selectattr('entity_id', 'has_value') %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') | selectattr('entity_id', 'is_state', '5') %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') | selectattr('entity_id', 'is_state', ['5', '6']) %}{{ s.state | float }}{% endfor %}",
    "{% for s in states.sun | selectattr('entity_id', 'has_value') | list %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') | rejectattr('entity_id', 'is_state', ['unknown', 'unavailable']) %}{{ s.state | float }}{% endfor %}",
    "{% for s in states.sun | rejectattr('entity_id', 'is_state', ['unavailable', 'unknown', '']) | list %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{% if s.state in ['unknown', 'unavailable'] %}{% continue %}{% endif %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{% if not is_number(s.state) %}{% continue %}{% endif %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{% if not has_value(s.entity_id) %}{% break %}{% endif %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{%- if not has_value(s.entity_id) -%}{%- continue -%}{%- endif -%}{{ s.state | float }}{% endfor %}",
])
def test_a_loop_that_skips_missing_states_before_the_read_never_raises_in_HA(template):
    assert not _flagged(template), template
    for entities in HERE.values():
        render(template, entities)
    render(template, {SUN: ("unknown", {})})
    render(template, {SUN: ("unavailable", {})})


@pytest.mark.parametrize("template", [
    "{% for s in expand('sun.sun') %}{% if c %}{% if not is_number(s.state) %}{% continue %}{% endif %}{% endif %}{{ s.state | float }}{% endfor %}",
    "{% for s in expand('sun.sun') %}{{ s.state | float }}{% if not is_number(s.state) %}{% continue %}{% endif %}{% endfor %}",
    "{% for s in expand('sun.sun') %}{% if not has_value('moon.moon') %}{% continue %}{% endif %}{{ s.state | float }}{% endfor %}",
])
def test_a_skip_that_does_not_come_before_the_read_or_test_the_state_is_not_a_guard(template):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, UNAVAILABLE | {MOON: ("5", {})}, c=False)


def test_a_has_value_on_the_id_of_something_that_is_not_a_state_object_is_not_a_guard():
    template = "{% set s = state_attr('sun.sun', 'd') %}{% if has_value(s.entity_id) %}{{ s.state | float }}{% endif %}"
    assert _flagged(template)


@pytest.mark.parametrize(("flt", "entities"), [
    ("rejectattr('entity_id', 'has_value')", {SUN: ("unavailable", {})}),  # keeps only the missing ones
    ("selectattr('entity_id', 'is_state', 'unavailable')", {SUN: ("unavailable", {})}),
    ("selectattr('entity_id', 'is_state', ['5', 'unknown'])", {SUN: ("unknown", {})}),
    ("rejectattr('entity_id', 'is_state', '6')", {SUN: ("unavailable", {})}),
    # core `helpers/template/extensions/state.py` lines 323-329 (2026.10.1): `state_obj.state == state or (isinstance(state, list)
    # and state_obj.state in state)`, so a tuple matches nothing and `rejectattr` with one keeps every entity
    ("rejectattr('entity_id', 'is_state', ('unknown', 'unavailable'))", {SUN: ("unavailable", {})}),
    ("rejectattr('entity_id', 'is_state', 'unavailable')", {SUN: ("unknown", {})}),
    ("selectattr('entity_id', 'is_state_attr', 'x', 1)", {SUN: ("unavailable", {"x": 1})}),
    ("rejectattr('entity_id', 'is_number')", {SUN: ("unavailable", {})}),  # an entity id is never a number: keeps all
])
def test_a_loop_filter_on_the_entity_that_does_not_keep_only_entities_with_a_state_leaves_the_loop_reported(flt, entities):
    template = "{% for s in expand('sun.sun') | " + flt + " %}{{ s.state | float }}{% endfor %}"
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, entities)


@pytest.mark.parametrize("flt", [  # safe or not proved, and reported: only the forms of the README keep a loop quiet
    "rejectattr('entity_id', 'is_state', ('unknown', 'unavailable'))",
    "rejectattr('entity_id', 'is_state', ['unknown'])",
    "rejectattr('entity_id', 'is_state', ['unavailable', 'on'])",
    "rejectattr('entity_id', 'is_state', v)",
    "selectattr('entity_id', 'is_state', v)",
    "selectattr('entity_id', 'is_state', ['5', ''])",
    "selectattr('entity_id', 'is_state', 'none')",
    "selectattr('entity_id', 'is_state', ['5', 'None'])",
    "selectattr('entity_id', 'is_state', 5)",
    "selectattr('entity_id', 'is_state')",
    "selectattr('entity_id', 'has_value', 1)",
])
def test_a_loop_filter_that_is_not_one_of_the_guard_forms_is_reported(flt):
    assert _flagged("{% for s in expand('sun.sun') | " + flt + " %}{{ s.state | float }}{% endfor %}")


def test_a_loop_skip_does_not_guard_the_for_else_block():
    template = "{% for x in [] %}{% if not has_value('sun.sun') %}{% continue %}{% endif %}x{% else %}y{{ states('sun.sun') | float }}{% endfor %}"
    assert _flagged(template)
    with pytest.raises((TemplateError, ValueError)):
        render(template, UNAVAILABLE)


@pytest.mark.parametrize("template", [
    "{% set v = states('sun.sun').upper() %}{% if v | regex_match('^[A-Z0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% set v = states('sun.sun')[3:] %}{% if v | regex_match('^vailable$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% set v = states('sun.sun') | upper %}{% if v | regex_match('^[A-Z0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}",
    "{% set s = states.sun.sun | string %}{% if s | regex_search('[0-9]') %}{{ states.sun.sun.state | float }}{% endif %}",
])
def test_a_regex_test_on_a_variable_set_from_a_transformed_read_is_not_a_guard(template):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, UNAVAILABLE)


# --- 0.10.0 (#28): three guards that covered more than they test --------------------------------------------------
# `sun.sun` has a number, `sun.moon` is unavailable, and it is the group's one member.
ONE_DOWN = {ID: ("5", {}), "sun.moon": ("unavailable", {}), "group.g": ("7", {"entity_id": ["sun.moon"]})}
EITHER = "{% set v = states('sun.sun') if c else states('sun.moon') %}"
OBJECT = "{% set s = states.sun.moon %}"
MEMBER = "{% set m = expand('group.g') | first %}"


@pytest.mark.parametrize("template", [
    # an inline `if` over two state strings needs a guard on each
    EITHER + "{% if has_value('sun.sun') %}{{ v | float }}{% endif %}",
    "{% if has_value('sun.sun') %}{{ (states('sun.sun') if c else states('sun.moon')) | float }}{% endif %}",
    "{% set v = states('sun.sun') if c else states('sun.moon') if x else 0 %}{% if has_value(x) %}{{ v | float }}{% endif %}",
    "{% set v = states('sun.moon') if x else states('sun.sun') %}{% if has_value('sun.sun') %}{{ v | float }}{% endif %}",
    # a state object is never equal to a string, so these tests pass whatever its state is
    OBJECT + "{% if s not in ['unknown', 'unavailable'] %}{{ s.state | float }}{% endif %}",
    OBJECT + "{% if s != 'unavailable' %}{{ s.state | float }}{% endif %}",
    OBJECT + "{% if s in ['unknown', 'unavailable'] %}0{% else %}{{ s.state | float }}{% endif %}",
    OBJECT + "{% set t = s %}{% if t not in ['unknown', 'unavailable'] %}{{ t.state | float }}{% endif %}",
    # the group has a value; its member does not
    MEMBER + "{% if has_value('group.g') %}{{ m.state | float }}{% endif %}",
    MEMBER + "{% if is_number(states('group.g')) %}{{ m.state | float }}{% endif %}",
])
def test_a_guard_that_covers_less_than_the_read_is_reported_and_raises(template):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, ONE_DOWN, c=False)


@pytest.mark.parametrize("template", [
    EITHER + "{% if has_value('sun.sun') and has_value('sun.moon') %}{{ v | float }}{% endif %}",
    EITHER + "{% if is_number(v) %}{{ v | float }}{% endif %}",
    EITHER + "{% set w = v %}{% if is_number(w) %}{{ v | float }}{% endif %}",
    "{% set v = states('sun.moon') if has_value('sun.moon') else states('sun.sun') %}{% if has_value('sun.sun') %}{{ v | float }}{% endif %}",
    "{% set v = states('sun.sun') if x else 0 %}{% if has_value('sun.sun') %}{{ v | float }}{% endif %}",
    # the fallback is never taken behind the same guard as its condition
    "{% set v = states('sun.sun') if has_value('sun.sun') else states('sun.moon') %}{% if has_value('sun.sun') %}{{ v | float }}{% endif %}",
    OBJECT + "{% if s.state not in ['unknown', 'unavailable'] %}{{ s.state | float }}{% endif %}",
    OBJECT + "{% set v = s.state %}{% if v not in ['unknown', 'unavailable'] %}{{ v | float }}{% endif %}",
    MEMBER + "{% if has_value(m.entity_id) %}{{ m.state | float }}{% endif %}",
    MEMBER + "{% if is_number(m.state) %}{{ m.state | float }}{% endif %}",
    "{% set m = expand('sun.sun') | first %}{% if has_value('sun.sun') %}{{ m.state | float }}{% endif %}",
])
def test_a_guard_that_does_cover_the_read_stays_quiet(template):
    assert not _flagged(template), template
    render(template, ONE_DOWN, c=False)


# --- 0.10.0: an inline `if` is read by its branches when its condition makes the whole look like a boolean --------
@pytest.mark.parametrize("condition", ["mode == 'x'", "not mode", "mode in ['y']", "mode is defined", "mode and x",
                                       "mode or x"])
def test_a_comparison_in_the_condition_does_not_hide_an_unguarded_read(condition):
    template = f"{{% set v = states('sun.moon') if {condition} else states('sun.moon') %}}{{{{ v | float }}}}"
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, ONE_DOWN, mode="x")


@pytest.mark.parametrize("template", [
    "{{ (states('sun.moon') if mode == 'x' else states('sun.sun')) | float }}",
    "{{ float(states('sun.moon') if mode != 'x' else states('sun.moon')) }}",
    "{% set v = states('sun.moon') if mode == 'x' %}{{ v | float }}",
    "{% set v = states('sun.moon') if mode == 'x' else states('sun.sun') | float(0) %}{{ v | float }}",
    "{% set v = 0 if mode == 'y' else states('sun.moon') if mode == 'x' else 1 %}{{ v | float }}",
    "{% set v = states('sun.moon') if mode == 'x' else 0 %}{% if has_value('sun.sun') %}{{ v | float }}{% endif %}",
    # the condition reads the other entity, not the one the branch reads
    "{% set v = states('sun.moon') if states('sun.sun') | float(0) > 0 else 0 %}{{ v | float }}",
])
def test_a_branch_read_behind_a_comparison_is_reported_and_raises(template):
    assert _flagged(template), template
    with pytest.raises((TemplateError, ValueError)):
        render(template, ONE_DOWN, mode="x")


@pytest.mark.parametrize("template", [
    "{% set v = 1 if mode == 'x' else 2 %}{{ v | float }}",
    "{% set v = 1 if states('sun.moon') == 'on' else 2 %}{{ v | float }}",
    "{% set v = states('sun.moon') if mode == 'x' else 0 %}{% if has_value('sun.moon') %}{{ v | float }}{% endif %}",
    "{% set v = states('sun.moon') if mode == 'x' else 0 %}{% if is_number(v) %}{{ v | float }}{% endif %}",
    "{% set v = states('sun.moon') | float(0) if mode == 'x' else states('sun.sun') == 'on' %}{{ v | float }}",
    # the condition reads what the branch reads: it may be what protects it
    "{% set v = states('sun.moon') if states('sun.moon') not in ['unknown', 'unavailable'] else 0 %}{{ v | float }}",
    "{% set v = states('sun.moon') if states('sun.moon') != 'unavailable' else 0 %}{{ v | float }}",
    "{% set v = states('sun.moon') if states('sun.moon') | float(-1) > 0 else 0 %}{{ v | float }}",
    "{% set v = states('sun.moon') if states('sun.moon') in ['1', '2'] else 0 %}{{ v | float }}",
    "{% set n = states('sun.moon') | float(0) %}{% set v = states('sun.moon') if n > 0 else 0 %}{{ v | float }}",
    "{% set v = states(x) if x == 'sun.moon' and has_value(x) else 0 %}{{ v | float }}",
    "{% set e = 'sun.moon' %}{% set v = states(e) if states('sun.moon') | float(0) > 0 else 0 %}{{ v | float }}",
    # the condition rests on it through variables
    "{% set ok = has_value('sun.moon') %}{% set v = states('sun.moon') if ok and x else 0 %}{{ v | float }}",
    "{% set bad = states('sun.moon') in ['unknown', 'unavailable'] %}{% set v = states('sun.moon') if not bad else 0 %}{{ v | float }}",
    "{% set s = states('sun.moon') %}{% set n = s | float(-1) %}{% set v = states('sun.moon') if n > 0 else 0 %}{{ v | float }}",
    "{% set s = states('sun.moon') %}{% set ok = s != 'unavailable' %}{% set v = s if ok == true else 0 %}{{ v | float }}",
])
def test_a_safe_or_guarded_inline_if_behind_a_comparison_stays_quiet(template):
    assert not _flagged(template), template
    render(template, ONE_DOWN, mode="x")


@pytest.mark.parametrize("availability, flagged", [
    ("has_value('sun.sun')", True),
    ("has_value('sun.sun') and has_value('sun.moon')", False),
])
def test_an_availability_template_must_test_both_reads_of_an_inline_if(availability, flagged):
    _refs, conversions = scan_jinja("{% set v = states('sun.sun') if c else states('sun.moon') %}{{ v | float }}", "t",
                                    frozenset(avail_guards(availability)))
    assert bool(conversions) is flagged
