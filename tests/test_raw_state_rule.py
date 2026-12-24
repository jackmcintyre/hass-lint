"""T107 raw-state-as-number (#39): a state is text, so comparing it with a number or doing sums with it goes wrong.

Each template below is flagged or quiet. The flagged ones are also rendered in Jinja's sandbox (HA's environment extends
it) with a state of '5': each must raise, or print what it would not print for the number 5.
"""

from __future__ import annotations

import textwrap

import pytest

from hass_lint.cli import main
from hass_lint.rawstate import usages

X = "states('sensor.x')"
Y = "states('sensor.y')"


def expr(*bodies):
    return [f"{{{{ {body} }}}}" for body in bodies]


FLAGGED = expr(
    f"{X} > 3", f"3 >= {X}", f"{X} < -3", f"{X} <= 3.5", f"1 < {X} < 9", f"({X}) > 3", f"{X} == 5", f"{X} != 5",
    f"{X} + 5", f"5 - {X}", f"{X} * 2", f"2.0 * {X}", f"{X} / 2", f"{X} // 2", f"{X} % 2", f"2 ** {X}",
    f"{X} * -1", f"-1 * {X}", f"{X} * - 1", f"{X} * -1.5", f"{X} + +1", f"{X} - -1", f"{X} > - 1", f"{X} * 0",
    f"{X} in [1, 5]", f"{X} in [-1, 1]", f"{X} not in (1, 5)", f"{X} + 5 | float", f"{X} > {Y} | float(0)",
    f"{X} > int({Y}, 0)", f"{X} + (float({Y}) - 1)", "'sensor.x' | states > 3", "states('sensor.x', rounded=True) > 3",
    "states(entity) > 3", "states.sensor.x.state > 3", "states['sensor.x'].state > 3", "states.sensor.x['state'] > 3",
    "trigger.to_state.state > 3", "trigger.from_state.state | float(0) - trigger.to_state.state > 1", "this.state + 1",
    f"x and {X} > 3", f"{X} > 3 if x else 0", f"iif({X} > 3, 1, 2)", f"max({X} + 1, 2)", f"[{X} > 3]", f"{{'a': {X} > 3}}",
) + [
    "{% if states('sensor.x') > 3 %}a{% endif %}",
    "{%- if x %}{% elif states('sensor.x') > 3 -%}a{% endif %}",
    "{% set a = states('sensor.x') + 1 %}",
    "{% with a = states('sensor.x') + 1 %}{% endwith %}",
    "{% for i in range(states('sensor.x') + 1) %}{% endfor %}",
    "{% for i in [1] if states('sensor.x') > 2 %}{% endfor %}",
    "{% do [].count(states('sensor.x') + 1) %}",
    "{% macro m() %}{{ states('sensor.x') > 3 }}{% endmacro %}",
    # reading a name is not binding it
    "{% set a = states.sensor.x.state %}{{ this.state > 3 }}{{ states('sensor.x') > 3 }}",
    "{% set a = x | float(0) %}{{ states('sensor.x') > float(3) }}",
]

QUIET = expr(
    f"{X} | float > 3", f"{X} | float(0) + 5", f"float({X}) > 3", f"{X} | int(0) == 5", f"{X} == {Y}", f"{X} > {Y}",
    f"{X} + {Y}", f"{X} == '5'", f"{X} != 'on'", f"{X} > '5'", f"{X} ~ 5", f"{X} * 1", f"{X} * +1", f"1 * {X}",
    f"{X} in ['1', '5']", f"{X} in [1, 'unknown']", f"{X} in []", f"{X} == none", f"{X} == true",
    "state_attr('sensor.x', 'n') > 3", "states.sensor.x.attributes.n + 1", "trigger.to_state.attributes.n > 3",
    "trigger.event.data.new_state.state > 3", f"{X} | replace('a', '') | float > 3", f"{X} | length > 3",
    f"{X} | default(0)", f"{X}[0] == 1", f"{X}.split('.')[0] | int > 1", f"{X} | float(default='x') == 5",
    f"(1 if x else {X}) == 5", f"({X} if x else 1) > 0", "states.sensor | count > 3", "states | count > 3", f"-{X}",
    "x > 3", "value_json.a + 1", f"{X} > x", f"{X} > x | float(y)", "states('input_text.fmt') % 5",
    "states('input_text.pad') * 3", "3 * states.text.pad.state", f"'%s' % {X}", f"'{X} > 3'",
    f"{X} | float * 2 > {Y} | float", f"{X} is number and {X} > 3",
) + [
    # a name the template sets is unknown, whatever it was set to
    "{% set v = states('sensor.x') %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% if a %}{{ v > 3 }}{% endif %}",
    "{% set s = states.sensor.x %}{{ s.state > 3 }}",
    "{% for s in states.sensor %}{{ s.state > 3 }}{% endfor %}",
    "{% with v = states('sensor.x') %}{{ v > 3 }}{% endwith %}",
    "{% set limit = 5 %}{{ states('sensor.x') > limit }}",
    "{% set v = states('sensor.x') %}{% set (v, w) = (4, 2) %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% set ns.x, v = 1, 4 %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% with (v, w) = (4, 2) %}{{ v > 3 }}{% endwith %}",
    # a template's own `states`, `this`, `trigger` or `float` is not HA's
    "{% set states = x %}{{ states('sensor.x') > 3 }}",
    "{% set this = x %}{{ this.state > 3 }}",
    "{% set (this) = x %}{{ this.state > 3 }}",
    "{% set a, trigger = x %}{{ trigger.to_state.state > 3 }}",
    "{% set this %}1{% endset %}{{ this.state > 3 }}",
    "{% for this in x %}{{ this.state > 3 }}{% endfor %}",
    "{% for a, trigger in x %}{{ trigger.to_state.state > 3 }}{% endfor %}",
    "{% with states = x %}{{ states.sensor.x.state > 3 }}{% endwith %}",
    "{% with (this, w) = x %}{{ this.state > 3 }}{% endwith %}",
    "{% macro m(trigger) %}{{ trigger.to_state.state > 3 }}{% endmacro %}",
    "{% macro m(a, this=1) %}{{ this.state > 3 }}{% endmacro %}",
    "{% macro float(v) %}5{% endmacro %}{{ states('sensor.x') > float(1) }}",
    "{% call(this={'state': 5}) w() %}{{ this.state > 3 }}{% endcall %}",
    "{% from 'a.jinja' import this %}{{ this.state > 3 }}",
    "{% import 'a.jinja' as states %}{{ states('sensor.x') > 3 }}",
    # not read to the end, or never closed
    "{{ states('sensor.x') > 3 broken }}",
    "{% set a b! = 1 %}{% if states('sensor.x') > %}{% endif %}",
    "{{ states('sensor.x') > 3 ",
    "{{ states('sensor.x') > 'x\\",
    "{% raw %}{{ states('sensor.x') > 3 }}{% endraw %}",
    "{# {{ states('sensor.x') > 3 }} #}",
]


@pytest.mark.parametrize("template", FLAGGED)
def test_flagged(template):
    assert usages(template)


@pytest.mark.parametrize("template", QUIET)
def test_quiet(template):
    assert not usages(template)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def write(files: dict):
        for name, body in {"configuration.yaml": "default_config:\n", **files}.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body))

    return write


def run(capsys):
    code = main(["check"])
    return code, capsys.readouterr().out.splitlines()


def automation(body: str) -> dict:
    head = "- alias: a\n  triggers:\n    - trigger: state\n      entity_id: sensor.x\n"
    return {"configuration.yaml": "automation: !include automations.yaml\n",
            "automations.yaml": head + textwrap.indent(textwrap.dedent(body), "  ")}


def test_an_error_that_names_the_read_the_outcome_and_the_fix(repo, capsys):
    repo(automation("""\
        actions:
          - variables:
              over: >-
                {{ states('sensor.x') > 20 }}
        """))
    code, lines = run(capsys)
    assert code == 1 and len(lines) == 1, lines
    assert lines[0].startswith("automations.yaml:8:14 T107 raw-state-as-number `>` with the state `states('sensor.x')`, "
                               "which is text, and a number: Home Assistant raises a TypeError")
    assert "`| float(<default>)`" in lines[0] and "unavailable or unknown" in lines[0]


@pytest.mark.parametrize("template, says", [
    (f"{X} == 5", "so it is never true"),
    (f"{X} != 5", "so it is always true"),
    (f"{X} in [5]", "in a list of numbers, so it is never true"),
    (f"{X} not in [5]", "in a list of numbers, so it is always true"),
    (f"{X} * 2", "repeats the text instead of multiplying (`'5' * 2` is `'55'`; zero or less gives `''`)."),
    (f"{X} * -1", "zero or less gives `''`"),
    ("states('binary_sensor.d') == 1", "If it is text such as `on`, compare it with that text instead"),
    (f"{X} > 1", "If the state is a number, convert the state first"),
    (f"{X} + 1", "Convert the state first"),
    ("states('sensor.x', default=1) == 5", "`states()` takes no `default`"),
    (f"{X} * 2.5", "and a number raises a TypeError."),
    (f"{X} * ({Y} | float * 2)", "and a number raises a TypeError."),
    ("states('sensor.x', with_unit=True) > 1", "drop `with_unit`"),
    ("states('sensor.x', default=60) / 60", "give the default to `float`"),
])
def test_what_the_message_says(repo, capsys, template, says):
    repo(automation(f'actions:\n  - variables:\n      v: "{{{{ {template.replace(chr(34), chr(39))} }}}}"\n'))
    _, lines = run(capsys)
    assert len([line for line in lines if " T107 " in line]) == 1 and says in lines[0], lines


def test_an_open_quote_ending_in_a_backslash_does_not_stop_the_run(repo, capsys):
    repo({"custom_templates/m.jinja": "{{ 'x\\", "configuration.yaml": """\
        template:
          - sensor:
              - name: c
                state: "{{ states('sensor.x') > 1 }}"
        """})
    code, lines = run(capsys)
    assert code == 1 and [line.split(" ")[1] for line in lines] == ["T107"], lines


def test_a_macro_file_and_both_opt_outs(repo, capsys):
    repo({"custom_templates/m.jinja": """\
        {% macro a() %}{{ states('sensor.x') > 1 }}{% endmacro %}
        {# hass-lint: ignore[T107] the macro is only used on text #}
        {% macro b() %}{{ states('sensor.x') > 1 }}{% endmacro %}
        """, "configuration.yaml": """\
        template:
          - sensor:
              - name: c
                # hass-lint: ignore[T107] checked elsewhere
                state: "{{ states('sensor.x') > 1 }}"
        """})
    code, lines = run(capsys)
    assert code == 1 and [line.split(" ")[0] for line in lines] == ["custom_templates/m.jinja:1:19"], lines


@pytest.mark.parametrize("body", [
    # numeric_state converts for itself, `value_template` output included
    """\
    conditions:
      - condition: numeric_state
        entity_id: sensor.x
        value_template: "{{ states('sensor.x') }}"
        above: 3
    actions: []
    """,
    # HA never renders what is switched off
    """\
    actions:
      - enabled: false
        variables:
          v: "{{ states('sensor.x') > 3 }}"
    """,
])
def test_quiet_in_yaml(repo, capsys, body):
    repo(automation(body))
    assert run(capsys) == (0, [])


@pytest.mark.parametrize("body, codes", [
    # T101 reads a quoted state, T107 a number: never both on one comparison
    (f"{X} == '5'", ["T101"]),
    (f"{X} == 5", ["T107"]),
    (f"{X} in ['5']", ["T101"]),
    (f"{X} in [5]", ["T107"]),
    (f"{X} | float > 5", ["T101", "T102"]),
    # two faults, two messages that ask for the same fix
    (f"{X} > {Y} | float", ["T102", "T107"]),
    (f"float({X}) > 5", ["T102"]),
])
def test_beside_t101_and_t102(repo, capsys, body, codes):
    repo(automation(f'conditions:\n  - "{{{{ {body} }}}}"\nactions: []\n'))
    _, lines = run(capsys)
    assert sorted(line.split(" ")[1] for line in lines) == codes, lines


# What each operator does with a state, in Jinja as HA runs it: the flagged templates, rendered.
def _render(template: str, value):
    from types import SimpleNamespace as NS

    from jinja2.sandbox import ImmutableSandboxedEnvironment

    class States:
        def __call__(self, *_args, **_kwargs):
            return value

        def __getitem__(self, key):
            return NS(state=value) if "." in key else NS(x=NS(state=value))

        sensor = NS(x=NS(state=value))

    env = ImmutableSandboxedEnvironment()
    env.filters.update(float=lambda v, d=None: float(v), int=lambda v, d=None: int(float(v)), states=lambda _e: value)
    env.globals.update(float=env.filters["float"], int=env.filters["int"], iif=lambda c, a, b: a if c else b, max=max)
    obj = NS(state=value)
    try:
        return env.from_string(template).render(states=States(), trigger=NS(to_state=obj, from_state=obj), this=obj,
                                                 x=True, a=True, entity="sensor.x")
    except TypeError:
        return "TypeError"


# These leave the comparison in a branch or macro that does not run, or call what the stand-ins do not have.
NOT_RENDERED = ("{% elif", "{% macro", "range(", "{% do")


@pytest.mark.parametrize("template", [t for t in FLAGGED if not any(n in t for n in NOT_RENDERED)])
def test_a_flagged_template_goes_wrong_in_jinja(template):
    # as text it raises, or some state gives another answer than the number would
    assert any(_render(template, str(n)) != _render(template, n) or _render(template, str(n)) == "TypeError"
               for n in (0, 1, 5, 100)), template
