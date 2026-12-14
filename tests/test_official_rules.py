"""K201 mixed-keys, K202 legacy-keys, D101-D103 deprecations, and select/ignore."""

from __future__ import annotations

import textwrap

import pytest

from hass_lint import deprecations as dep
from hass_lint.cli import main


def run(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


@pytest.fixture
def pkg(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "packages").mkdir()

    def write(body, toml='paths = ["packages"]\n'):
        (tmp_path / "hass-lint.toml").write_text(toml)
        (tmp_path / "packages" / "a.yaml").write_text(textwrap.dedent(body).lstrip())

    return write


def codes(lines):
    return [line.split()[1] for line in lines]


# --- K201 ---------------------------------------------------------------------------


def test_k201_old_and_new_block_keys(pkg, capsys):
    pkg(
        """
        automation:
          - id: a
            trigger:
              - trigger: state
                entity_id: light.a
            triggers:
              - trigger: state
                entity_id: light.b
            actions: []
        """
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["K201"]
    assert lines[0].startswith("packages/a.yaml:3:")
    assert "Cannot specify both 'trigger' and 'triggers'" in lines[0]
    assert "not both in the same place" in lines[0] and "move the items under `trigger:`" in lines[0]


def test_k201_platform_and_trigger_in_one_trigger_and_service_and_action_in_one_step(pkg, capsys):
    pkg(
        """
        automation:
          - id: a
            triggers:
              - trigger: state
                platform: state
                entity_id: light.a
            actions:
              - action: light.turn_on
                service: light.turn_off
        """
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["K201", "K201"]
    assert "add a separate trigger" in lines[0] and "add a separate action" in lines[1]


def test_k201_quiet_on_current_keys(pkg, capsys):
    pkg(
        """
        automation:
          - id: a
            triggers:
              - trigger: state
                entity_id: light.a
            conditions:
              - condition: or
                conditions: []
            actions:
              - choose:
                  - conditions: []
                    sequence:
                      - action: light.turn_on
        """
    )
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


# --- K202 ---------------------------------------------------------------------------


ALL = 'paths = ["packages"]\nselect = ["ALL"]\n'


def test_k202_is_off_by_default(pkg, capsys):
    pkg("script:\n  s:\n    sequence:\n      - service: light.turn_on\n")
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


def test_k202_each_old_key(pkg, capsys):
    pkg(
        """
        automation:
          - id: a
            trigger:
              - platform: state
                entity_id: light.a
            action:
              - service: light.turn_on
        """,
        ALL,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["K202"] * 4
    assert "use `triggers:` instead of `trigger:`" in lines[0]
    assert "use `trigger:` instead of `platform:`" in lines[1] and "renamed in HA 2024.10" in lines[1]
    assert "use `actions:` instead of `action:`" in lines[2]
    assert "use `action:` instead of `service:`" in lines[3] and "renamed in HA 2024.8" in lines[3]


def test_k202_not_for_platform_lists_or_singular_identifiers(pkg, capsys):
    # `platform:` outside a trigger list, and `- action:`/`- condition:` items, are current.
    pkg(
        """
        sensor:
          - platform: time_date
        script:
          s:
            sequence:
              - condition: state
                entity_id: light.a
                state: "on"
              - action: light.turn_on
        """,
        ALL,
    )
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


def test_ignore_switches_a_rule_off(pkg, capsys):
    pkg("script:\n  s:\n    sequence:\n      - service: light.turn_on\n", 'paths = ["packages"]\nselect = ["ALL"]\nignore = ["K202"]\n')
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


def test_select_by_prefix(pkg, capsys):
    pkg(
        "script:\n  s:\n    sequence:\n      - service: light.turn_on\n        action: light.turn_on\n",
        'paths = ["packages"]\nselect = ["K2"]\nignore = ["K201"]\n',
    )
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


def test_select_naming_no_rule_is_exit_2(pkg, capsys):
    pkg("input_boolean:\n  a:\n", 'paths = ["packages"]\nignore = ["Z9"]\n')
    code, _, err = run(capsys)
    assert code == 2 and "names no rule: Z9" in err


# --- D1xx ---------------------------------------------------------------------------


def test_d101_trigger_behavior(pkg, capsys):
    pkg(
        """
        automation:
          - id: a
            triggers:
              - trigger: light.turned_on
                target:
                  entity_id: light.a
                options:
                  behavior: any
              - trigger: light.turned_on
                target:
                  entity_id: light.a
                options:
                  behavior: each
            conditions:
              - condition: light.is_on
                options:
                  behavior: any
            actions: []
        """
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["D101"]
    assert lines[0].startswith("packages/a.yaml:8:")
    assert "renamed `behavior: each`" in lines[0]
    assert f"stops working in HA {dep.TRIGGER_BEHAVIOR['breaks']}" in lines[0]


def test_d102_template_options(pkg, capsys):
    pkg(
        """
        template:
          - sensor:
              - name: Power
                state: "{{ 1 }}"
                attributes:
                  device_class: power
                  note: kept
          - weather:
              - name: Home
                condition_template: "{{ 'sunny' }}"
                temperature: "{{ 20 }}"
          - light:
              - name: Lamp
                temperature: "{{ 300 }}"
        """
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["D102"] * 3
    assert "move `device_class` out of `attributes:`" in lines[0] and "2027.6.0" in lines[0]
    assert "rename `condition_template:` to `condition:`" in lines[1]
    assert "rename `temperature:` to `temperature_kelvin:`" in lines[2] and "kelvin, not mireds" in lines[2]


def test_d103_template_actions_without_trigger(pkg, capsys):
    pkg(
        """
        template:
          - actions:
              - action: light.turn_on
            sensor:
              - name: A
                state: "{{ 1 }}"
          - triggers:
              - trigger: time_pattern
                minutes: /5
            actions:
              - action: light.turn_on
            sensor:
              - name: B
                state: "{{ 1 }}"
        """
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["D103"]
    assert "HA has set no removal version" in lines[0]


def test_deprecation_table_is_generated_from_core():
    assert dep.CORE_VERSION and dep.TRIGGER_BEHAVIOR["renames"] == {"any": "each", "last": "all"}
    assert {o["domain"] for o in dep.TEMPLATE_OPTIONS} >= {"sensor", "weather", "light"}


def test_k202_quotes_the_docs_verbatim_and_cites_core_for_template_blocks(pkg, capsys):
    pkg(
        """
        automation:
          - id: a
            condition: []
            triggers: []
            actions: []
        template:
          - trigger:
              - trigger: time_pattern
                minutes: /5
            sensor:
              - name: A
                state: "{{ 1 }}"
        """,
        ALL,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["K202", "K202"]
    assert (
        '"The top-level `trigger:`, `condition:`, and `action:` keys of an automation are now '
        '`triggers:`, `conditions:`, and `actions:`."' in lines[0]
    )
    assert "renames `trigger` to `triggers` in template blocks (homeassistant/components/template/config.py" in lines[1]
    assert "an template" not in lines[1]
