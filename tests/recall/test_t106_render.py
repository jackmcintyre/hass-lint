"""Every T106 (macro-needs-context) recall case, rendered in real Jinja.

A planted case and its near-miss twin each claim something about Jinja's scoping: what an imported
macro sees, what `with context` passes, when. In slice 5 three of those claims were wrong and the
recall suite stayed green, because nothing rendered them. This module renders each T106 case's
planted variant and twin once per placement the case is not quiet in, and checks each render
against the exact outcome declared below, which must hold in every such placement. The template
text and library are laid out as the macro-file placement of the recall harness writes them
(harness.MACRO_LIBRARY plus the case's `### <file>` additions, the importer as
`custom_templates/importer.jinja`); what changes per placement is the run-time variables passed.

The environment is jinja2's `ImmutableSandboxedEnvironment`, which HA's template environment
extends, with a loader holding the case's macro library (HA's loader is rooted at
`custom_templates/`). HA's own functions (`states()`, `now()`) are environment globals, as in HA,
so an imported macro sees them without `with context`. The run-time variables HA gives the
importing template (`trigger`, `this`) are passed as render variables instead, only those HA gives
that placement (PROVIDED), so only `with context` hands them on. HA's full environment (its
extensions, filters and `Undefined` class) is not emulated. One known difference: only `states` and `now`
are given as globals, so a macro reading another HA global as a value (the `distance` case reads
`distance`) prints nothing here, where HA prints its function. The case's claim, that the importer's
value is not seen, holds either way.

Scope of the proof: the stand-ins prove Jinja's scoping only, not that HA provides the variable in
that place. Which variables HA provides where is sourced from HA core and the HA docs, as cited in
src/hass_lint/templates.py (the comment block above `OWNERS`), and copied into PROVIDED below.

Jinja version: CI pins jinja2==3.1.6, the version HA core pins (`Jinja2==3.1.6` in
homeassistant/package_constraints.txt on the `dev` branch, fetched 2026-12-15). jinja2 is a test
dependency only. Without it these tests fail; they never skip.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from cases import CASES
from harness import PLACEMENTS, _import

try:
    import jinja2
    from jinja2.sandbox import ImmutableSandboxedEnvironment
except ImportError:  # a skip would be the false green this module exists to stop
    jinja2 = None

HA_JINJA = "3.1.6"  # HA core's pin, homeassistant/package_constraints.txt on dev (2026-12-15)
NO_JINJA = (f"jinja2 is not installed: run uv run --no-project --python 3.12 --with pyyaml --with pytest "
            f"--with jinja2=={HA_JINJA} pytest -q (CI pins HA core's version)")

# Stand-ins. Each is distinct and holds no digit, so a render that shows one cannot be taken for another
# or for a value the importer sets (the cases set only digits).
TRIGGER_ID = "trigger-stand-in-id"
THIS_STATE = "this-stand-in-state"
NOW = "now-stand-in"
STAND_INS = {"trigger": {"id": TRIGGER_ID}, "this": {"state": THIS_STATE}}
GLOBALS = {"states": lambda entity_id: f"state-of-{entity_id}", "now": lambda: NOW}

# Run-time variables HA gives the importing template in each placement of an import case (templates.py,
# comment above OWNERS): `trigger` and `this` where a trigger runs (an automation's action data and
# template condition, also in a package; a trigger-based template entity), `this` in a state-based
# template entity and a script, nothing in a macro file. None of these placements is inside a repeat or
# after a wait, so `repeat` and `wait` are never provided.
AUTOMATION = frozenset({"trigger", "this"})
PROVIDED = {
    "action_data": AUTOMATION,
    "condition": AUTOMATION,
    "template_entity": frozenset({"this"}),
    "trigger_template": AUTOMATION,
    "script": frozenset({"this"}),
    "package": AUTOMATION,
    "macro_file": frozenset(),
    # A trigger's own template, rendered when the trigger is set up: an automation's gets `this` (core
    # components/automation/entity.py, _async_attach_triggers), a template block's gets neither
    # (components/template/coordinator.py, only its trigger_variables).
    "automation_trigger": frozenset({"this"}),
    "block_trigger": frozenset(),
}


@dataclass(frozen=True)
class Raises:
    """The render raises this error (class name) with exactly this message."""
    error: str
    message: str


@dataclass(frozen=True)
class Lacks:
    """The render prints exactly `output`, and the importer's `value` is not in it."""
    output: str
    value: str


@dataclass(frozen=True)
class Shows:
    """The render prints exactly `output`, and `value` is in it."""
    output: str
    value: str


@dataclass(frozen=True)
class Handles:
    """The render prints exactly `output` without error: the macro handles the missing variable itself (an
    `is defined` guard), so there is no value to show."""
    output: str


@dataclass(frozen=True)
class Declared:
    bad: Raises | Lacks
    twin: Shows | Handles


UNDEFINED = "UndefinedError"
STATE_OF_XY = "state-of-x.y"

# Keyed by case shape (cases.py). The planted variant must show the bug (raise, or print without the value);
# the twin must show the value.
DECLARED = {
    "macro reads trigger":
        Declared(bad=Raises(UNDEFINED, "'trigger' is undefined"), twin=Shows(TRIGGER_ID, value=TRIGGER_ID)),
    "macro reads this; one that takes it as an argument":
        Declared(bad=Raises(UNDEFINED, "'this' is undefined"), twin=Shows(THIS_STATE, value=THIS_STATE)),
    "macro reads a {% set %} of the importer; the file sets it itself":
        Declared(bad=Lacks("", value="1"), twin=Shows("2", value="2")),
    "macro reads a {% for %} name of the importer":
        Declared(bad=Lacks("", value="1"), twin=Shows("1", value="1")),
    "through a macro it calls, via import as":
        Declared(bad=Raises(UNDEFINED, "'trigger' is undefined"), twin=Shows(TRIGGER_ID, value=TRIGGER_ID)),
    "an aliased from-import":
        Declared(bad=Lacks("", value="1"), twin=Shows("1", value="1")),
    "a from-import misses the importer's set; an include sees it":
        Declared(bad=Lacks("", value="1"), twin=Shows("1", value="1")),
    # The twin's macro calls HA's now(), not the importer's `now` (1): the output shows the global's value.
    "a value the macro reads vs a function it only calls, both named like importer variables":
        Declared(bad=Lacks("", value="1"), twin=Shows(STATE_OF_XY + NOW + "0", value=NOW)),
    "with context before a later set vs after it":
        Declared(bad=Lacks("", value="1"), twin=Shows("1", value="1")),
    "with context outside the loop vs inside it":
        Declared(bad=Lacks("", value="1"), twin=Shows("1", value="1")),
    # The file's top level prints nothing; `x` shows the import completed and m() ran.
    "the file's top level reads trigger":
        Declared(bad=Raises(UNDEFINED, "'trigger' is undefined"), twin=Shows("x", value="x")),
    # The guarded read sits inside `{% if trigger is defined %}`: without context the guard is false.
    "a read beside an is-defined guard vs one inside it":
        Declared(bad=Raises(UNDEFINED, "'trigger' is undefined"), twin=Handles("")),
    "a read in the else of is defined vs the else of is not defined":
        Declared(bad=Raises(UNDEFINED, "'trigger' is undefined"), twin=Shows("x", value="x")),
    # The twin's bare `m` is the loop variable (1), not the alias; `m.pure` after the loop is the alias again.
    "an import-as alias passed on whole vs the name reused as a loop variable":
        Declared(bad=Raises(UNDEFINED, "'this' is undefined"), twin=Shows("1" + STATE_OF_XY + NOW + "0", value=NOW)),
}

T106 = [c for c in CASES if c.rule == "T106"]
IMPORT_PLACES = PLACEMENTS["import"][1]
RENDERS = [(c, which, place) for c in T106 for which in ("bad", "twin") for place in IMPORT_PLACES
           if place not in c.quiet]


def _need_jinja():
    if jinja2 is None:
        pytest.fail(NO_JINJA)


def _stand_ins(place: str) -> dict:
    """The run-time variables HA gives the importing template in this placement."""
    return {name: STAND_INS[name] for name in sorted(PROVIDED[place])}


def _render(item: str, variables: dict) -> str:
    """Render `item` as the recall harness lays out a macro file, against the case's library."""
    files = _import("macro_file", item)
    library = {name.removeprefix("custom_templates/"): body for name, body in files.items()
               if name.startswith("custom_templates/")}
    env = ImmutableSandboxedEnvironment(loader=jinja2.DictLoader(library))
    env.globals.update(GLOBALS)
    return env.get_template("importer.jinja").render(variables)


def test_jinja2_is_installed():
    _need_jinja()
    assert jinja2.__version__ == HA_JINJA, (
        f"jinja2 {jinja2.__version__}, but HA core pins Jinja2=={HA_JINJA} (homeassistant/package_constraints.txt); "
        "the declared outputs and error messages were proven under that version")


def test_every_t106_case_is_declared():
    shapes = [c.shape for c in T106]
    dupes = sorted({s for s in shapes if shapes.count(s) > 1})
    assert not dupes, f"T106 shapes must be unique, since DECLARED is keyed by shape: {dupes}"
    missing = [c.shape for c in T106 if c.shape not in DECLARED]
    stale = sorted(set(DECLARED) - {c.shape for c in T106})
    assert not missing, f"T106 cases with no declared render outcome: {missing}"
    assert not stale, f"declarations for no T106 case: {stale}"


def test_provided_covers_every_import_placement():
    assert set(PROVIDED) == set(IMPORT_PLACES)


def test_stand_ins_are_distinct():
    values = [TRIGGER_ID, THIS_STATE, NOW, STATE_OF_XY]
    assert len(set(values)) == len(values)
    assert not any(a in b for a in values for b in values if a != b)
    assert not any(ch.isdigit() for v in values for ch in v)


@pytest.mark.parametrize("case, which, place", RENDERS, ids=[f"{c.shape}-{w}-{p}" for c, w, p in RENDERS])
def test_render(case, which, place):
    _need_jinja()
    if case.shape not in DECLARED:
        pytest.fail(f"T106 case {case.shape!r} has no declared render outcome")
    want = getattr(DECLARED[case.shape], which)
    label = f"{which} of {case.shape!r} in {place}"
    if which == "bad":
        assert isinstance(want, (Raises, Lacks)), f"{label}: a planted variant must be declared Raises or Lacks"
    else:
        assert isinstance(want, (Shows, Handles)), f"{label}: a twin must be declared Shows or Handles"
    try:
        out, raised = _render(getattr(case, which), _stand_ins(place)), None
    except Exception as e:  # noqa: BLE001 - compared with the declaration below, naming the case
        out, raised = None, (type(e).__name__, str(e))
    if isinstance(want, Raises):
        assert raised == (want.error, want.message), (
            f"{label}: {'raised ' + str(raised) if raised else 'printed ' + repr(out)}, "
            f"declared {(want.error, want.message)}")
        return
    assert raised is None, f"{label}: raised {raised}, declared {want}"
    assert out == want.output, f"{label}: printed {out!r}, declared {want.output!r}"
    if isinstance(want, Handles):
        return
    if isinstance(want, Lacks):
        assert want.value not in out, f"{label}: shows the importer's {want.value!r}, so it does not show the bug"
    else:
        assert want.value in out, f"{label}: {want.value!r} is not in {out!r}, so it shows the bug"


def test_called_function_with_context_gets_the_importer_variable():
    """With `with context`, the macro's `now` is the importer's `{% set now = 1 %}`, not HA's
    function, so calling it fails. This is why the twin must stay without `with context`."""
    _need_jinja()
    shape = "a value the macro reads vs a function it only calls, both named like importer variables"
    case = next((c for c in T106 if c.shape == shape), None)
    assert case is not None, f"no T106 case with shape {shape!r}"
    item = case.twin.replace("import pure %}", "import pure with context %}")
    assert item != case.twin
    with pytest.raises(TypeError, match=r"^'int' object is not callable$"):
        _render(item, _stand_ins("action_data"))


def test_trigger_twin_shows_the_stand_in():
    """The trigger stand-in reaches the macro only through `with context`."""
    _need_jinja()
    shape = "macro reads trigger"
    case = next((c for c in T106 if c.shape == shape), None)
    assert case is not None, f"no T106 case with shape {shape!r}"
    variables = _stand_ins("action_data")
    assert "trigger" in variables
    assert TRIGGER_ID in _render(case.twin, variables)
