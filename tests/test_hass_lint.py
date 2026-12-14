"""Each rule: a planted fixture that fails and a clean one that passes, through the CLI."""

from __future__ import annotations

import textwrap

import pytest

from hass_lint.cli import main

ROUTES = """
paths = ["packages"]
inventory = "entities.txt"

[routes."notify.mobile_app_*"]
via = "script.notify_everyone"
allow = { "packages/notify_everyone.yaml" = ["notify.mobile_app_phone"] }
"""

INVENTORY = """# live-inventory v1
light.living_room
binary_sensor.front_door
input_boolean.vacation_mode
sensor.lux
select.study_mode
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "packages").mkdir()
    (tmp_path / "hass-lint.toml").write_text(ROUTES)
    (tmp_path / "entities.txt").write_text(INVENTORY)
    monkeypatch.chdir(tmp_path)

    def write(name, body):
        path = tmp_path / "packages" / name
        path.write_text(textwrap.dedent(body).lstrip())
        return path

    return write


def run(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


def run_only(capsys, rule):
    """One rule's findings, for a test about that rule: since 0.7.0 the same templates also meet the
    template rules (T102, T103, R301 inside templates)."""
    _code, lines, err = run(capsys)
    lines = [line for line in lines if f" {rule} " in line]
    return (1 if lines else 0), lines, err


# --- T101 -------------------------------------------------------------------


def test_t101_flags_single_state_template(repo, capsys):
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers:
              - trigger: state
                entity_id: binary_sensor.front_door
            conditions:
              - condition: template
                value_template: "{{ is_state('light.living_room', 'on') }}"
            actions: []
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1
    assert len(lines) == 1
    assert lines[0].startswith("packages/a.yaml:7:9 T101 native-first-condition ")
    assert '`condition: state`, `entity_id: light.living_room`, `state: "on"`' in lines[0]


def test_t101_not_is_state_names_fail_open_exception(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ not is_state('input_boolean.vacation_mode', 'on') }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1
    assert "`condition: not`" in lines[0]
    assert ("If input_boolean.vacation_mode is missing, this template passes and the run continues; the native "
            "form stops it with an error. If the step must fail open, keep the template") in lines[0]


def test_t101_states_comparisons_and_lists(repo, capsys):
    # #1: `states() ==`/`!=` and `in`/`not in` a list are one entity's state too.
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ states('select.study_mode') != 'quiet' }}"
              - condition: template
                value_template: "{{ states('select.study_mode') in ['quiet', 'work'] }}"
              - condition: template
                value_template: "{{ states('select.study_mode') not in ['quiet', 'work'] }}"
              - condition: template
                value_template: "{{ states('select.study_mode') == 'unknown' }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 3  # 'unknown' is left alone: states() returns it for a missing entity
    assert '`condition: not` with `condition: state`, `entity_id: select.study_mode`, `state: "quiet"`' in lines[0]
    assert 'Not a state condition on the other states (such as `state: "off"`)' in lines[0]
    assert "passes when select.study_mode is unavailable or unknown" in lines[0]
    assert '`state: ["quiet", "work"]` instead' in lines[1]
    assert '`condition: not` with `condition: state`, `entity_id: select.study_mode`, `state: ["quiet", "work"]`' in lines[2]


def test_t101_other_spellings_of_one_state_check(repo, capsys):
    # The dot form, is_state with a list, and a reversed comparison are the same check.
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ states.light.living_room.state == 'on' }}"
              - condition: template
                value_template: "{{ not is_state('select.study_mode', ['quiet', 'work']) }}"
              - condition: template
                value_template: "{{ 'on' == states('light.living_room') }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 3
    assert '`entity_id: light.living_room`, `state: "on"` instead' in lines[0]
    assert "If light.living_room is missing, both forms stop the run: the native form with an error in the log, this template quietly" in lines[0]
    assert '`condition: not` with `condition: state`, `entity_id: select.study_mode`, `state: ["quiet", "work"]`' in lines[1]
    assert '`entity_id: light.living_room`, `state: "on"` instead' in lines[2]


def test_t101_under_not_a_missing_entity_lets_the_template_pass(repo, capsys):
    # HA's `not` re-raises a child's error when no child is true, so on a missing entity the native form
    # stops the run, while a false template under `not` makes the `not` pass.
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: not
                conditions:
                  - condition: template
                    value_template: "{{ is_state('lock.front_door', 'locked') }}"
              - condition: and
                conditions:
                  - not:
                      - condition: not
                        conditions:
                          - condition: template
                            value_template: "{{ is_state('lock.front_door', 'locked') }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 2
    assert ("If lock.front_door is missing, this template passes (it sits under `condition: not`) and the run "
            "continues; the native form stops it with an error. If the step must fail open") in lines[0]
    assert "both forms stop the run: the native form with an error in the log, this template quietly (it sits under" in lines[1]


def test_t101_negated_check_on_unavailable_names_only_the_other_special_state(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ not is_state('light.living_room', 'unavailable') }}"
              - condition: template
                value_template: "{{ states.light.living_room.state not in ['unavailable', 'unknown'] }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 2
    assert "`not` also passes when light.living_room is unknown, and" in lines[0]
    assert "unavailable or unknown" not in lines[0]
    assert "Not a state condition on the other states" not in lines[1]


def test_t101_is_state_attr_and_if_else(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ is_state_attr('light.living_room', 'color_mode', 'xy') }}"
              - condition: template
                value_template: >-
                  {% if is_state('light.living_room', 'on') %}false{% else %}true{% endif %}
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 2
    assert '`entity_id: light.living_room`, `attribute: color_mode`, `state: "xy"` instead' in lines[0]
    assert '`condition: not` with `condition: state`, `entity_id: light.living_room`, `state: "on"`' in lines[1]


def test_t101_attribute_numbers_and_booleans_stay_unquoted(repo, capsys):
    # The attribute form compares the value as written (core STATE_CONDITION_ATTRIBUTE_SCHEMA: match_all).
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ is_state_attr('light.living_room', 'brightness', 255) }}"
              - condition: template
                value_template: "{{ is_state_attr('light.living_room', 'occupied', True) }}"
              - condition: template
                value_template: "{{ is_state_attr('light.living_room', 'brightness', '255') }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 3
    assert "`attribute: brightness`, `state: 255` instead" in lines[0]
    assert "`attribute: occupied`, `state: true` instead" in lines[1]
    assert '`attribute: brightness`, `state: "255"` instead' in lines[2]


def test_t101_float_without_default_on_unavailable(repo, capsys):
    # float() with no default raises on unavailable/unknown; numeric_state is quietly false there.
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ states('sensor.lux') | float > 3 }}"
              - condition: not
                conditions:
                  - condition: template
                    value_template: "{{ states('sensor.lux') | float > 3 }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 2
    assert "If sensor.lux is unavailable or unknown, both forms stop the run: this template with an error, the native form quietly" in lines[0]
    assert ("If sensor.lux is unavailable or unknown, this template raises an error and stops the run, while the "
            "native form is false, so the `not` passes and the run continues") in lines[1]


def test_t101_under_not_with_siblings_says_it_depends(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: not
                conditions:
                  - condition: or
                    conditions:
                      - condition: template
                        value_template: "{{ is_state('lock.front_door', 'locked') }}"
                      - condition: state
                        entity_id: light.living_room
                        state: "on"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 1
    assert ("If lock.front_door is missing, the native form raises an error where this template does not; whether "
            "that stops the run depends on the other conditions in this `not` block") in lines[0]
    assert "the run continues" not in lines[0]


def test_t101_comment_marks_inside_a_string_are_text(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: template
                value_template: "{{ states('select.study_mode') == '{#x#}' }}"
              - condition: template
                value_template: "{{ is_state('light.living_room', 'on') }}{# {{ is_state('light.x', 'on') }} #}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 2
    assert '`state: "{#x#}"` instead' in lines[0]
    assert "`entity_id: light.living_room`" in lines[1]


def test_t101_numeric_and_shorthand(repo, capsys):
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers: []
            conditions:
              - "{{ states('sensor.lux') | float(0) < 30 }}"
            actions:
              - if:
                  - condition: template
                    value_template: "{{ states('sensor.lux')|int >= 5 }}"
                then: []
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1
    assert len(lines) == 1
    assert "`condition: numeric_state`, `entity_id: sensor.lux`, `below: 30`" in lines[0]
    assert "unavailable" in lines[0]
    assert "If plain YAML can do the job, use that instead" in lines[0]


def test_t101_flags_strict_comparisons(repo, capsys):
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers: []
            conditions:
              - "{{ states('sensor.lux')|float > 5 }}"
              - condition: template
                value_template: "{{ states('sensor.lux') | float < 2.5 }}"
            actions: []
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 2
    assert "`above: 5`" in lines[0]
    assert "`below: 2.5`" in lines[1]


def test_t101_leaves_inclusive_comparisons_alone(repo, capsys):
    # numeric_state's above/below exclude the limit; HA's troubleshooting docs
    # recommend a template with >= for a sensor with decimals.
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers: []
            conditions:
              - "{{ states('sensor.lux')|int >= 5 }}"
              - condition: template
                value_template: "{{ states('sensor.lux') | float(0) <= 30.5 }}"
            actions: []
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 0 and lines == []


def test_t101_leaves_real_templates_alone(repo, capsys):
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers: []
            conditions:
              - condition: template
                value_template: "{{ is_state('light.living_room', 'on') and states('sensor.lux') | float(0) < 30 }}"
              - condition: state
                entity_id: light.living_room
                state: "on"
            actions: []
        """,
    )
    assert run_only(capsys, "T101")[0] == 0


# --- A201 -------------------------------------------------------------------


@pytest.mark.parametrize("key", ["action", "service"])
def test_a201_flags_direct_call_under_either_key(repo, capsys, key):
    repo(
        "a.yaml",
        f"""
        script:
          s:
            sequence:
              - choose:
                  - conditions: []
                    sequence:
                      - {key}: notify.mobile_app_phone
                        data:
                          message: hi
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1
    a201 = [line for line in lines if " A201 " in line]  # `service:` also draws K202
    assert len(a201) == 1 and a201[0].startswith("packages/a.yaml:7:")
    assert "A201 route-via-script call `script.notify_everyone` instead of `notify.mobile_app_phone`" in a201[0]


def test_a201_allows_the_route_file_and_other_services(repo, capsys):
    repo("notify_everyone.yaml", "script:\n  notify_everyone:\n    sequence:\n      - action: notify.mobile_app_phone\n")
    repo(
        "b.yaml",
        "script:\n  s:\n    sequence:\n      - action: script.notify_everyone\n      - action: notify.persistent_notification\n",
    )
    assert run(capsys)[0] == 0


def test_a201_allowance_is_per_service(repo, capsys):
    repo("notify_everyone.yaml", "script:\n  x:\n    sequence:\n      - action: notify.mobile_app_someone_else\n")
    assert run(capsys)[0] == 1


# --- R301 -------------------------------------------------------------------


def test_r301_flags_unknown_literal_ids_with_a_suggestion(repo, capsys):
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers:
              - trigger: state
                entity_id: binary_sensor.front_dor
            conditions:
              - condition: state
                entity_id: light.living_room
                state: "on"
            actions:
              - action: light.turn_on
                target:
                  entity_id:
                    - light.living_room
                    - light.not_a_real_light
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1
    assert len(lines) == 2
    assert lines[0].startswith("packages/a.yaml:5:")
    assert "`binary_sensor.front_dor` in this trigger" in lines[0]
    assert "Did you mean `binary_sensor.front_door`?" in lines[0]
    assert lines[1].startswith("packages/a.yaml:15:") and "light.not_a_real_light" in lines[1]


def test_r301_accepts_ids_the_repo_declares(repo, capsys):
    repo(
        "a.yaml",
        """
        input_boolean:
          new_flag:
            name: New flag
        template:
          - binary_sensor:
              - name: Living Room Busy
                unique_id: living_room_busy
                state: "{{ is_state('light.living_room', 'on') }}"
          - sensor:
              - default_entity_id: sensor.explicit_one
                unique_id: e1
                state: "1"
        script:
          s:
            sequence:
              - condition: state
                entity_id: input_boolean.new_flag
                state: "on"
              - action: homeassistant.update_entity
                data:
                  entity_id: binary_sensor.living_room_busy, sensor.explicit_one
              - action: script.turn_on
                target:
                  entity_id: script.s
              - wait_for_trigger:
                  - trigger: state
                    entity_id: "{{ 'light.' ~ room }}"
              - action: light.turn_on
                target:
                  entity_id: all
        """,
    )
    code, lines, _err = run(capsys)
    assert (code, lines) == (0, [])


def test_r301_purpose_specific_trigger_target(repo, capsys):
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers:
              - trigger: select.selection_changed
                target:
                  entity_id: select.study_mod
            actions: []
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and "select.study_mod" in lines[0]


def test_r301_skipped_without_inventory(repo, capsys, tmp_path):
    (tmp_path / "hass-lint.toml").write_text('paths = ["packages"]\n')
    repo(
        "a.yaml",
        "script:\n  s:\n    sequence:\n      - action: light.turn_on\n        target:\n          entity_id: light.nope\n",
    )
    code, _lines, err = run(capsys)
    assert code == 0 and "R301 unknown-entity did not run" in err


# --- opt-outs, loader, output -------------------------------------------------

PLANT = """
script:
  s:
    sequence:
      {comment}
      - condition: template
        value_template: "{{{{ is_state('light.living_room', 'on') }}}}"
"""


def test_ignore_with_reason_suppresses(repo, capsys):
    repo("a.yaml", PLANT.format(comment="# hass-lint: ignore[T101] must fail open: safety path"))
    assert run(capsys)[0] == 0


def test_ignore_without_reason_is_a_finding_and_suppresses_nothing(repo, capsys):
    repo("a.yaml", PLANT.format(comment="# hass-lint: ignore[T101]"))
    code, lines, _ = run(capsys)
    assert code == 1
    assert [line.split()[1] for line in lines] == ["H001", "T101"]


def test_ignore_for_another_code_does_not_suppress(repo, capsys):
    repo("a.yaml", PLANT.format(comment="# hass-lint: ignore[A201] wrong code"))
    assert run(capsys)[0] == 1


def test_include_in_a_package_file_is_followed(repo, capsys, tmp_path):
    repo("a.yaml", "automation: !include b.part\n")
    (tmp_path / "packages" / "b.part").write_text(
        "- id: a\n  triggers: []\n  conditions:\n    - \"{{ is_state('light.living_room', 'on') }}\"\n  actions: []\n"
    )
    code, _, err = run(capsys)
    assert code == 0 and "b.part not read (not a YAML file)" in err


def test_secret_is_a_placeholder_and_never_read(repo, capsys, tmp_path):
    (tmp_path / "secrets.yaml").write_text("x: [unclosed\n")  # would fail to parse if read
    repo(
        "a.yaml",
        "automation:\n  - id: a\n    triggers:\n      - trigger: webhook\n        webhook_id: !secret hook\n    actions: []\n",
    )
    assert run(capsys)[0] == 0


def test_github_format(repo, capsys):
    repo("a.yaml", PLANT.format(comment=""))
    code, lines, _ = run(capsys, "--format", "github")
    assert code == 1
    assert lines[0].startswith("::error file=packages/a.yaml,line=5,col=9,title=T101 native-first-condition::")


def test_bad_config_is_exit_2(repo, capsys, tmp_path):
    (tmp_path / "hass-lint.toml").write_text('paths = ["packages"]\nrules = 1\n')
    code, _, err = run(capsys)
    assert code == 2 and "unknown keys: rules" in err


def test_missing_inventory_is_exit_2(repo, capsys):
    code, _, err = run(capsys, "--inventory", "nope.txt")
    assert code == 2 and "inventory file not found" in err


# --- v0.1.1: secrets, the exit-2 contract, case-folding, opt-out parsing ---------

SECRET = "hunter2-do-not-print"


def test_secrets_files_are_never_read_or_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "secrets.yaml").write_text(f"api_key: [{SECRET}\n")  # malformed: would fail to parse if read
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "my_secrets.yml").write_text(f"x: {{{SECRET}\n")
    (tmp_path / "ok.yaml").write_text("input_boolean:\n  a:\n    name: A\n")
    code, lines, err = run(capsys, ".")
    assert code == 0
    assert SECRET not in "\n".join(lines) + err


def test_parse_error_names_the_line_but_never_quotes_it(repo, capsys):
    repo("a.yaml", f"script:\n  s:\n    sequence: [{SECRET}\n")
    code, lines, err = run(capsys)
    assert code == 2
    assert "packages/a.yaml:" in err and "does not parse" in err
    assert SECRET not in err and lines == []


def test_non_scalar_key_is_exit_2(repo, capsys):
    repo("a.yaml", "? [a, b]\n: 1\n")
    code, _, err = run(capsys)
    assert code == 2 and "packages/a.yaml:1:3" in err and "mapping key" in err
    assert "Traceback" not in err


def test_non_utf8_file_is_exit_2(repo, capsys, tmp_path):
    (tmp_path / "packages" / "a.yaml").write_bytes(b"name: caf\xe9\n")
    code, _, err = run(capsys)
    assert code == 2 and "not UTF-8" in err


def test_path_with_no_yaml_is_exit_2(repo, capsys, tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "empty" / "notes.md").write_text("# hi\n")
    code, _, err = run(capsys, "empty")
    assert code == 2 and "no YAML files to check in empty" in err


def test_unexpected_error_is_exit_2_without_traceback(repo, capsys, monkeypatch):
    from hass_lint import cli

    def boom(*_a):
        raise KeyError(SECRET)

    monkeypatch.setattr(cli, "walk", boom)
    repo("a.yaml", "input_boolean:\n  a:\n    name: A\n")
    code, _, err = run(capsys)
    assert code == 2 and "internal error (KeyError)" in err and SECRET not in err


def test_a201_folds_case(repo, capsys):
    repo("a.yaml", "script:\n  s:\n    sequence:\n      - service: notify.MOBILE_APP_Phone\n")
    code, lines, _ = run(capsys)
    assert code == 1 and any(" A201 " in line for line in lines)


def test_r301_folds_case(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - action: light.turn_on
                target:
                  entity_id:
                    - Light.Living_Room
                    - LIGHT.NOT_THERE
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1
    assert "`LIGHT.NOT_THERE` (read as `light.not_there`)" in lines[0]


def test_marker_inside_a_block_scalar_is_not_an_opt_out(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            description: |
              # hass-lint: ignore[T101] this is description text, not a comment
            sequence:
              - condition: template
                value_template: "{{ is_state('light.living_room', 'on') }}"
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and [line.split()[1] for line in lines] == ["T101"]


def test_marker_inside_a_quoted_string_is_not_an_opt_out(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - alias: "x # hass-lint: ignore[T101] in a string"
                condition: template
                value_template: "{{ is_state('light.living_room', 'on') }}"
        """,
    )
    assert run(capsys)[0] == 1


def test_unknown_code_in_ignore_is_a_finding(repo, capsys):
    repo("a.yaml", PLANT.format(comment="# hass-lint: ignore[T101,X999] fails open on purpose"))
    code, lines, _ = run(capsys)
    assert code == 1
    assert [line.split()[1] for line in lines] == ["H002"] and "X999" in lines[0]


# --- hass-lint#1: A201/R301 coverage ------------------------------------------------


def test_a201_templated_action_that_can_only_resolve_inside_the_route(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - action: "notify.mobile_app_{{ who }}"
              - action: "notify.{{ channel }}"
              - action: "{{ 'light.turn_on' }}"
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("packages/a.yaml:4:")
    assert "can only resolve to `notify.mobile_app_*`" in lines[0]


def test_a201_alert_notifiers(repo, capsys):
    repo(
        "a.yaml",
        """
        alert:
          door:
            name: Door open
            entity_id: binary_sensor.front_door
            state: "on"
            repeat: 30
            notifiers:
              - mobile_app_phone
              - persistent_notification
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("packages/a.yaml:8:")
    assert "alert notifier calls `notify.mobile_app_phone` directly" in lines[0]


def test_intent_script_actions_are_walked(repo, capsys):
    repo(
        "a.yaml",
        """
        intent_script:
          TellMe:
            speech:
              text: ok
            action:
              - action: notify.mobile_app_phone
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and " A201 " in lines[0]


def test_legacy_template_platform_actions_and_ids(repo, capsys):
    repo(
        "a.yaml",
        """
        switch:
          - platform: template
            switches:
              porch:
                value_template: "{{ true }}"
                turn_on:
                  - action: notify.mobile_app_phone
                turn_off:
                  action: light.turn_off
                  target:
                    entity_id: light.not_there
        script:
          s:
            sequence:
              - action: switch.turn_on
                target:
                  entity_id: switch.porch
        """,
    )
    code, lines, _ = run(capsys)
    assert code == 1 and [line.split()[1] for line in lines] == ["A201", "R301"]
    assert "`light.not_there`" in lines[1]  # switch.porch is declared, so not flagged


def test_t101_leaves_int_and_malformed_limits_alone(repo, capsys):
    # HA's int filter truncates: `|int > 5` is false at 5.5 where `above: 5` is true.
    repo(
        "a.yaml",
        """
        automation:
          - id: a
            triggers: []
            conditions:
              - "{{ states('sensor.lux')|int > 5 }}"
              - "{{ states('sensor.lux')|float > 1.2.3 }}"
            actions: []
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 0 and lines == []


def test_t101_default_message_names_unavailable_and_unknown(repo, capsys):
    repo("a.yaml", "automation:\n  - id: a\n    triggers: []\n    conditions:\n      - \"{{ states('sensor.lux')|float(0) > 5 }}\"\n    actions: []\n")
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and "false, quietly, when the state is unavailable or unknown" in lines[0]
    assert "`float(0)` turns those states into a number" in lines[0]


def test_t101_skips_repeat_while_and_until(repo, capsys):
    # A loop ends when its condition errors, so native and template differ for a missing entity.
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - repeat:
                  until:
                    - "{{ is_state('light.living_room', 'on') }}"
                  while:
                    - condition: and
                      conditions:
                        - condition: template
                          value_template: "{{ not is_state('light.living_room', 'on') }}"
                  sequence: []
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 0 and lines == []


def test_t101_flags_shorthand_condition_step(repo, capsys):
    repo(
        "a.yaml",
        """
        script:
          s:
            sequence:
              - condition: "{{ is_state('light.living_room', 'on') }}"
        """,
    )
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and len(lines) == 1 and " T101 " in lines[0] and lines[0].startswith("packages/a.yaml:4:")


def test_t101_says_a_missing_entity_is_logged_only_by_the_native_step(repo, capsys):
    repo("a.yaml", "script:\n  s:\n    sequence:\n      - condition: \"{{ is_state('light.x', 'on') }}\"\n")
    code, lines, _ = run_only(capsys, "T101")
    assert code == 1 and "If light.x is missing, both forms stop the run: the native form with an error in the log, this template quietly." in lines[0]
