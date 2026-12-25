"""T108 condition-ends-in-value (#50): an `and`/`or` chain hands back one of its values, and a template condition
passes only on the text `true`.

Each template below is flagged or quiet. Each flagged one is also rendered in Jinja with HA's rule for the result,
with the read deciding the chain and holding a text: none may pass.
"""

from __future__ import annotations

import textwrap

import pytest

from hass_lint.attributes import NOT_BOOLEAN
from hass_lint.cli import main
from hass_lint.rules import _ends_in_read

X = "states('sensor.x')"
A = "state_attr('media_player.a', 'media_content_id')"


def expr(*bodies):
    return [f"{{{{ {body} }}}}" for body in bodies]


FLAGGED = expr(
    f"y and {X}", f"n or {X}", f"y and {A}", f"y and z and {X}", f"n or y and {X}", f"(y and {X})", f"y and ({X})",
    f"y and (n or {X})", f"(n or y) and {X}", f"((y and {X}))", f"not n and {X}", f"y and z == 'a' and {X}",
    "y and states('sensor.x', rounded=True)", "y and states(entity)", "y and state_attr(entity, 'brightness')",
    "[1] and y and states('sensor.x')",
) + [
    "{{- y and states('sensor.x') -}}",
    "{# a note #}{{ y and states('sensor.x') }}{# another #}",
    "{% set a = 1 %}\n{%- set b = 'x %' %}\n{{ y and states('sensor.x') }}",
]

QUIET = expr(
    X, A, f"({X})", f"{X} and y", f"{X} or n", f"y and {X} == 'on'", f"y and {X} != 'on'", f"y and {X} in ['on']",
    f"y and {X} | bool", f"y and {X} | float > 3", f"y and ({X}) | bool", f"y and {X} is not none", f"y and {A} is none",
    f"y and {X} ~ 'x'", f"y and not {X}", f"not (y and {X})", f"(y and {X}) == 'on'", f"(y and {X}) | bool",
    f"y and {X} if z else 'true'", f"z if y else n or {X}", f"y and {X}, 1", f"iif(y and {X}, 'true')",
    f"y and has_value('sensor.x')", "y and is_state('sensor.x', 'on')", "y and states.sensor.x.state",
    "y and states['sensor.x']", "y and state_attr('sensor.x', 'my_flag')", "y and state_attr('media_player.a', name)",
    "y and my.states('sensor.x')", "y and states",
    "y and 'and states()'", "y and states('sensor.x').lower()", "y and states('sensor.x')[0]", "y and states(",
) + [
    "{% if y %}{{ y and states('sensor.x') }}{% endif %}",
    "{{ y and states('sensor.x') }} true",
    "{{ y }} and {{ states('sensor.x') }}",
    "{{ y and x }}{{ states('sensor.x') }}",
    "{% set a %}x{% endset %}{{ y and states('sensor.x') }}",
    "y and states('sensor.x')",
]


@pytest.mark.parametrize("template", FLAGGED)
def test_flagged(template):
    assert _ends_in_read(template)


@pytest.mark.parametrize("template", QUIET)
def test_quiet(template):
    assert _ends_in_read(template) is None


@pytest.mark.parametrize("template", FLAGGED)
def test_a_flagged_template_does_not_pass_in_jinja(template):
    jinja2 = pytest.importorskip("jinja2")
    read = "library://track/1"
    rendered = jinja2.Environment().from_string(template).render(
        y=True, z="a", n=False, entity="sensor.x", states=lambda *a, **k: read, state_attr=lambda *a: read)
    assert rendered.strip().lower() != "true" and rendered.strip() == read


# every attribute HA core 2026.12.3 holds as a boolean, each of which passes a condition
CORE_BOOLEANS = [
    "all_day", "assumed_state", "auto", "auto_update", "code_arm_required", "editable", "has_date", "has_time",
    "in_progress", "invert", "is_closed", "is_volume_muted", "motion_detection", "oscillating", "passive", "restore",
    "restored", "rising", "shuffle", "source_value_valid", "wifi_led",
]


@pytest.mark.parametrize("name", CORE_BOOLEANS)
def test_a_boolean_attribute_is_quiet(name):
    assert name not in NOT_BOOLEAN
    assert _ends_in_read(f"{{{{ y and state_attr('sensor.x', '{name}') }}}}") is None


@pytest.fixture
def lint(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    def run(body, toml='paths = ["p"]\n'):
        (tmp_path / "hass-lint.toml").write_text(toml)
        (tmp_path / "p").mkdir(exist_ok=True)
        (tmp_path / "p" / "a.yaml").write_text(textwrap.dedent(body).lstrip())
        code = main(["check"])
        return code, [line for line in capsys.readouterr().out.splitlines() if " T108 " in line]

    return run


def automation(conditions):
    return ("automation:\n  - triggers: []\n    conditions:\n" + textwrap.indent(textwrap.dedent(conditions).lstrip(), "      ")
            + "    actions: []\n")


def test_the_finding_points_at_the_template_and_quotes_the_read(lint):
    code, got = lint(automation("""
        - alias: A queue track
          condition: template
          value_template: >-
            {{ is_state('media_player.a', 'playing')
               and state_attr('media_player.a',
                              'media_content_id') }}
        """))
    assert code == 0 and len(got) == 1 and got[0].startswith("p/a.yaml:6:25 T108 condition-ends-in-value warning: ")
    assert "`state_attr('media_player.a', 'media_content_id')`" in got[0] and "test `is not none` if any value should" in got[0]
    assert "| bool" not in got[0]  # not offered for a value that is never a boolean
    assert "conditions.py:462" in got[0]


@pytest.mark.parametrize("condition", [
    "- \"{{ x and states('sensor.x') }}\"\n",
    "- condition: \"{{ x and states('sensor.x') }}\"\n",
    "- condition: not\n  conditions:\n    - \"{{ x and states('sensor.x') }}\"\n",
    "- or:\n    - condition: template\n      value_template: \"{{ x and states('sensor.x') }}\"\n",
])
def test_each_spelling_of_a_condition(lint, condition):
    _, got = lint(automation(condition))
    assert len(got) == 1 and "`states('sensor.x')`" in got[0]
    # a plain `| bool` raises on `unavailable`, and a state that is `true` passes
    assert "`| bool(false)`" in got[0] and "`| bool`" not in got[0] and "passes only if the state is the text `true`" in got[0]


@pytest.mark.parametrize("body", [
    automation("- condition: template\n  enabled: false\n  value_template: \"{{ x and states('sensor.x') }}\"\n"),
    # a shorthand string under something disabled
    automation("- condition: and\n  enabled: false\n  conditions:\n    - \"{{ x and states('sensor.x') }}\"\n"),
    "automation:\n  - triggers: []\n    actions:\n      - enabled: false\n        if: \"{{ x and states('sensor.x') }}\"\n        then: []\n",
    # not conditions: a template entity's state, action data, a template trigger and a wait
    "template:\n  - sensor:\n      - name: s\n        state: \"{{ x and states('sensor.x') }}\"\n",
    "automation:\n  - triggers:\n      - trigger: template\n        value_template: \"{{ x and states('sensor.x') }}\"\n"
    "    actions:\n      - action: a.b\n        data:\n          value_template: \"{{ x and states('sensor.x') }}\"\n"
    "      - wait_template: \"{{ x and states('sensor.x') }}\"\n",
])
def test_quiet_places(lint, body):
    _, got = lint(body)
    assert got == []


def test_it_can_be_made_an_error(lint):
    code, got = lint(automation("- \"{{ x and states('sensor.x') }}\"\n"), 'paths = ["p"]\n[severity]\nT108 = "error"\n')
    assert code == 1 and len(got) == 1


def test_ignore_above_the_value(lint):
    _, got = lint(automation("""
        - condition: template
          # hass-lint: ignore[T108] the sensor's state is True
          value_template: "{{ x and states('sensor.x') }}"
        """))
    assert got == []
