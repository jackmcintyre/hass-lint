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
    f"{X} in [1, 5]", f"{X} not in (1, 5)", f"{X} + 5 | float", f"{X} > {Y} | float(0)", f"{X} > int({Y}, 0)",
    f"{X} + (float({Y}) - 1)", "'sensor.x' | states > 3", "states('sensor.x', rounded=True) > 3", "states(entity) > 3",
    "states.sensor.x.state > 3", "states['sensor.x'].state > 3", "states.sensor.x['state'] > 3",
    "trigger.to_state.state > 3", "trigger.from_state.state | float(0) - trigger.to_state.state > 1", "this.state + 1",
    f"x and {X} > 3", f"{X} > 3 if x else 0", f"iif({X} > 3, 1, 2)", f"max({X} + 1, 2)", f"[{X} > 3]", f"{{'a': {X} > 3}}",
) + [
    "{% if states('sensor.x') > 3 %}a{% endif %}",
    "{%- if x %}{% elif states('sensor.x') > 3 -%}a{% endif %}",
    "{% set v = states('sensor.x') %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% set w = v %}{{ w > 3 }}",
    "{% set v = states('sensor.x') %}{% if a %}{{ v > 3 }}{% endif %}",
    "{% set t = states('sensor.y') | float(0) %}{{ states('sensor.x') > t }}",
    "{% set n = 5 %}{{ states('sensor.x') > n }}",
    "{% set limit = [1, 2] %}{{ states('sensor.x') in limit }}",
    "{% if a %}{% set v = states('sensor.a') %}{% else %}{% set v = states('sensor.b') %}{% endif %}{{ v > 3 }}",
    "{% set s = states.sensor.x %}{{ s.state > 3 }}",
    "{% for s in states.sensor %}{{ s.state > 3 }}{% endfor %}",
    "{% set v = 1 %}{% for v in [2] %}{% endfor %}{{ states('sensor.x') > v }}",
    "{% with v = states('sensor.x') %}{{ v > 3 }}{% endwith %}",
    "{% macro m() %}{{ states('sensor.x') > 3 }}{% endmacro %}",
]

QUIET = expr(
    f"{X} | float > 3", f"{X} | float(0) + 5", f"float({X}) > 3", f"{X} | int(0) == 5", f"{X} == {Y}", f"{X} > {Y}",
    f"{X} + {Y}", f"{X} == '5'", f"{X} != 'on'", f"{X} > '5'", f"{X} ~ 5", f"{X} * 1", f"{X} in ['1', '5']",
    f"{X} in [1, 'unknown']", f"{X} in []", f"{X} == none", f"{X} == true", "state_attr('sensor.x', 'n') > 3",
    "states.sensor.x.attributes.n + 1", "trigger.to_state.attributes.n > 3", "trigger.event.data.new_state.state > 3",
    f"{X} | replace('a', '') | float > 3", f"{X} | length > 3", f"{X} | default(0)", f"{X}[0] == 1",
    f"{X}.split('.')[0] | int > 1", f"{X} | float(default='x') == 5", f"(1 if x else {X}) == 5", f"({X} if x else 1) > 0",
    "states.sensor | count > 3", "states | count > 3", f"-{X}", "x > 3", "value_json.a + 1", f"{X} > x",
    f"{X} > x | float(y)", "states('input_text.fmt') % 5", f"'%s' % {X}", f"'{X} > 3'", f"{X} | float * 2 > {Y} | float",
    f"{X} is number and {X} > 3",
) + [
    "{% set v = states('sensor.x') | float %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% set v = v | float %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% set v = 5 %}{{ v > 3 }}",
    "{% set v = 5 %}{% if a %}{% set v = states('sensor.x') %}{% endif %}{{ v > 3 }}",
    "{% if a %}{% set v = states('sensor.x') %}{% endif %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% if a %}{% set v = v | float %}{% endif %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% for v in [1, 2] %}{{ v > 0 }}{% endfor %}",
    "{% for v in states('sensor.x').split(',') %}{{ v > 3 }}{% endfor %}",
    "{% for s in items %}{{ s.state > 3 }}{% endfor %}",
    "{% for s in states.sensor | map(attribute='state') | map('float') %}{{ s > 3 }}{% endfor %}",
    "{% set v = states('sensor.x') %}{% macro m(v) %}{{ v > 3 }}{% endmacro %}",
    "{% set v = states('sensor.x') %}{% macro m() %}{{ v > 3 }}{% endmacro %}",
    "{% macro m(trigger) %}{{ trigger.to_state.state > 3 }}{% endmacro %}",
    "{% set this = x %}{{ this.state > 3 }}",
    "{% set v = states('sensor.x') %}{% set v, w = 1, 2 %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% set v %}1{% endset %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% with v = 1 %}{{ v > 3 }}{% endwith %}",
    "{% set v = 1 %}{% with %}{% set v = states('sensor.x') %}{% endwith %}{{ v > 3 }}",
    "{% set v = 1 %}{% filter upper %}{% set v = states('sensor.x') %}{% endfilter %}{{ v > 3 }}",
    "{% set v = states('sensor.x') %}{% from 'a.jinja' import v %}{{ v > 3 }}",
    "{% set ns = namespace(v=0) %}{% set ns.v = states('sensor.x') | float %}{{ ns.v > 3 }}",
    "{% set v = states('sensor.x') %}{% if v is number %}{{ v > 3 }}{% endif %}",
    "{% set v = states('sensor.x') %}{% set v = v broken %}{{ v > 3 }}",
    "{{ states('sensor.x') > 3 broken }}",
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
                {% set t = states('sensor.x') %}
                {{ t > 20 }}
        """))
    code, lines = run(capsys)
    assert code == 1 and len(lines) == 1, lines
    assert lines[0].startswith("automations.yaml:9:14 T107 raw-state-as-number `>` with the state `states('sensor.x')` "
                               "(through `{% set t %}`), which is text, and a number: Home Assistant raises a TypeError")
    assert "`| float(<default>)`" in lines[0] and "unavailable or unknown" in lines[0]


@pytest.mark.parametrize("template, says", [
    (f"{X} == 5", "so it is never true"),
    (f"{X} != 5", "so it is always true"),
    (f"{X} in [5]", "in a list of numbers, so it is never true"),
    (f"{X} not in [5]", "in a list of numbers, so it is always true"),
    (f"{X} * 2", "repeats the text instead of multiplying (`'5' * 2` is `'55'`)."),
    (f"{X} * 2.5", "and a number raises a TypeError."),
    (f"{X} * ({Y} | float * 2)", "and a number raises a TypeError."),
    ("states('sensor.x', with_unit=True) > 1", "drop `with_unit`"),
    ("states('sensor.x', default=60) / 60", "give `default` to `float`"),
])
def test_what_the_message_says(repo, capsys, template, says):
    repo(automation(f'actions:\n  - variables:\n      v: "{{{{ {template.replace(chr(34), chr(39))} }}}}"\n'))
    _, lines = run(capsys)
    assert len([line for line in lines if " T107 " in line]) == 1 and says in lines[0], lines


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


# The stand-ins have no domain to iterate, and these two leave the comparison in a branch or macro that does not run.
NOT_RENDERED = ("for s in states.sensor", "{% elif", "{% macro")


@pytest.mark.parametrize("template", [t for t in FLAGGED if not any(n in t for n in NOT_RENDERED)])
def test_a_flagged_template_goes_wrong_in_jinja(template):
    # as text it raises, or some state gives another answer than the number would
    assert any(_render(template, str(n)) != _render(template, n) or _render(template, str(n)) == "TypeError"
               for n in (0, 1, 5, 100)), template
