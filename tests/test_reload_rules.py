"""S101 reload-cancels-for, S102 reload-refires-trigger, S103 reload-restarts-delay, S104 reload-resets-this."""

from __future__ import annotations

import textwrap

import pytest

from hass_lint import reload as rl
from hass_lint.cli import main


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Write files under a temp folder and run `hass-lint check`: returns (exit code, finding lines, stderr)."""
    monkeypatch.chdir(tmp_path)

    def go(files, toml='paths = ["packages"]\n'):
        (tmp_path / "hass-lint.toml").write_text(toml)
        for name, body in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip())
        code = main(["check"])
        out = capsys.readouterr()
        return code, out.out.splitlines(), out.err

    return go


def only(lines, code):
    return [line for line in lines if f" {code} " in line]


def at(line):
    return line.split(" ", 1)[0]


SENSOR = """\
template:
  - binary_sensor:
      - name: Test flag
        unique_id: test_flag
        state: "{{ true }}"
"""
NO_ID = """\
template:
  - binary_sensor:
      - name: Test flag
        state: "{{ true }}"
"""
TRIGGER_SENSOR = """\
template:
  - triggers:
      - trigger: time_pattern
        minutes: /5
    binary_sensor:
      - name: Test flag
        unique_id: test_flag
        state: "{{ true }}"
"""


def package(trigger, template=SENSOR, extra=""):
    """A package with a template entity and an automation whose only trigger is `trigger`."""
    body = textwrap.indent(textwrap.dedent(trigger).strip("\n"), " " * 6)
    return template + f"automation:\n  - id: case\n    triggers:\n{body}\n    actions: []\n" + extra


def hits(run, trigger, code, template=SENSOR):
    _, lines, _ = run({"packages/a.yaml": package(trigger, template)})
    return only(lines, code)


# --- S102: a state trigger that fires again when the entity comes back -----------------------------------------

REFIRES = {
    "to, no from": 'to: "on"',
    "to with a for, no from": 'to: "on"\nfor: "00:15:00"',
    "to with a not_from that misses unknown": "not_from: unavailable\nto: \"on\"",
    "no filters at all": "",
    "not_to with no from side": "not_to: [unavailable, unknown]",
    "not_from with no to side": "not_from: [unavailable, unknown]",
    "to unavailable with no for": 'from: "on"\nto: unavailable',
    "from unavailable": 'from: unavailable\nto: "on"',
}
QUIET = {
    "to with not_from": 'not_from: [unavailable, unknown]\nto: "on"',
    "to, not_from, for and a list of states": 'not_from:\n  - unavailable\n  - unknown\nto: [Idle, "off"]\nfor: "00:05:00"',
    "from and to": 'from: "on"\nto: "off"',
    "from on, to off or unavailable, with a for": 'from: "on"\nto: ["off", unavailable]\nfor: "00:00:05"',
    "no to, not_from and not_to": "not_from: [unavailable, unknown]\nnot_to: [unavailable, unknown]",
    "no to, from and not_to": 'from: "off"\nnot_to: [unavailable, unknown]',
    "a not_to list that names more": 'from: "on"\nnot_to: [run, pause, unavailable, unknown]',
    "a hold on unknown": 'from: "on"\nto: [unknown, unavailable]\nfor: "00:05:00"',
    "an attribute trigger": "attribute: temperature",
}


@pytest.mark.parametrize("case", REFIRES)
def test_s102_flags(run, case):
    trig = "- trigger: state\n  entity_id: binary_sensor.test_flag\n" + textwrap.indent(REFIRES[case], "  ")
    got = hits(run, trig, "S102")
    assert len(got) == 1 and "fires again after a template reload" in got[0]


@pytest.mark.parametrize("case", QUIET)
def test_s102_quiet(run, case):
    trig = "- trigger: state\n  entity_id: binary_sensor.test_flag\n" + textwrap.indent(QUIET[case], "  ")
    assert hits(run, trig, "S102") == []


def test_s102_reports_the_return_and_a_fix_that_works(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n', "S102")
    assert "`unavailable` -> `on`" in got[0] and "not_from: [unavailable, unknown]" in got[0]
    assert "helpers" not in got[0] and "components/homeassistant/triggers/state.py:176-209" in got[0]


def test_s102_asks_for_not_to_when_the_way_out_fires(run):
    got = hits(run, "- trigger: state\n  entity_id: binary_sensor.test_flag\n  not_from: [unavailable, unknown]\n", "S102")
    assert "`not_to: [unavailable, unknown]`" in got[0] and "not_from" not in got[0].split("Add ", 1)[1].split(". To keep", 1)[0]


def test_s102_a_for_on_unavailable_in_to_is_asked_for_or_dropped(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  from: "on"\n  to: unavailable\n', "S102")
    assert "`for:`" in got[0] and "drop `unavailable` from `to:`" in got[0]


def test_s102_legacy_platform_key_and_list_of_entities(run):
    got = hits(
        run,
        "- platform: state\n  entity_id:\n    - input_boolean.test_helper\n    - binary_sensor.test_flag\n  to: \"on\"\n",
        "S102",
    )
    assert len(got) == 1 and "`binary_sensor.test_flag`" in got[0] and "test_helper" not in got[0]


def test_s102_comma_list_of_entities(run):
    got = hits(run, '- trigger: state\n  entity_id: input_boolean.test_helper, binary_sensor.test_flag\n  to: "on"\n', "S102")
    assert len(got) == 1 and "`binary_sensor.test_flag`" in got[0]


def test_s102_ignores_what_it_cannot_replay(run):
    for trig in (
        '- trigger: state\n  entity_id: input_boolean.test_helper\n  to: "on"\n',  # not a template entity
        "- trigger: state\n  entity_id: \"{{ x }}\"\n  to: \"on\"\n",  # an id built at run time
        "- trigger: event\n  event_type: automation_reloaded\n",
        "- trigger: template\n  value_template: \"{{ is_state('binary_sensor.test_flag', 'on') }}\"\n",
        "- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: on\n",  # an unquoted on is a boolean: HA refuses it
        "- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: !input state\n",
    ):
        assert hits(run, trig, "S102") == [], trig


def test_s102_a_trigger_based_template_entity_blips_too(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n', "S102", TRIGGER_SENSOR)
    assert len(got) == 1


def test_s102_default_entity_id_names_the_entity(run):
    template = """\
        template:
          - sensor:
              - name: Cycle line
                default_entity_id: sensor.cycle_line
                unique_id: gc
                state: "{{ 1 }}"
        """
    got = hits(run, "- trigger: state\n  entity_id: sensor.cycle_line\n  to: Idle\n", "S102", textwrap.dedent(template))
    assert len(got) == 1


def test_s102_a_template_entity_in_another_file_counts(run):
    _, lines, _ = run(
        {
            "packages/sensors.yaml": "template:\n  - sensor:\n      - name: Line level\n        unique_id: pl\n        state: '1'\n",
            "packages/auto.yaml": "automation:\n  - id: a\n    triggers:\n      - trigger: state\n        entity_id: sensor.line_level\n"
            "        to: Idle\n    actions: []\n",
        }
    )
    assert [at(x) for x in only(lines, "S102")] == ["packages/auto.yaml:4:9"]


def test_s102_reports_at_the_trigger_and_an_ignore_above_it_suppresses(run):
    trig = """\
        # hass-lint: ignore[S102] a reconcile wants every return
        - trigger: state
          entity_id: binary_sensor.test_flag
          to: "on"
        """
    code, lines, _ = run({"packages/a.yaml": package(trig)})
    assert only(lines, "S102") == [] and only(lines, "H001") == [] and code == 0
    code, lines, _ = run({"packages/a.yaml": package(trig.split("\n", 1)[1])})
    assert [at(x) for x in only(lines, "S102")] == ["packages/a.yaml:9:9"] and code == 1


def test_s102_a_trigger_that_starts_at_its_alias(run):
    trig = """\
        # hass-lint: ignore[S102] a reconcile wants every return
        - alias: A named trigger
          trigger: state
          entity_id: binary_sensor.test_flag
          to: "on"
        """
    code, lines, _ = run({"packages/a.yaml": package(trig)})
    assert only(lines, "S102") == [] and code == 0


# --- S102 without a unique_id ---------------------------------------------------------------------------------

NO_ID_FIXES = [
    'not_from: [unavailable, unknown]\nto: "on"',
    'not_from: [unavailable, unknown]\nto: ["on", "off"]\nfor: "00:05:00"',
    "not_from: [unavailable, unknown]\nnot_to: [unavailable, unknown]",
    'from: "on"\nnot_to: [unavailable, unknown]',
    'from: "on"\nnot_to: [run, pause, unavailable, unknown]',
]


@pytest.mark.parametrize("trig", NO_ID_FIXES)
def test_s102_not_from_and_not_to_do_not_cover_an_entity_without_a_unique_id(run, trig):
    text = "- trigger: state\n  entity_id: binary_sensor.test_flag\n" + textwrap.indent(trig, "  ")
    assert hits(run, text, "S102") == [], "with a unique_id these are safe"
    got = hits(run, text, "S102", NO_ID)
    assert len(got) == 1 and "has no `unique_id`" in got[0]
    advice = got[0].split("Give ", 1)[1].split(". To keep", 1)[0]
    assert "a `unique_id`" in advice and "positive" in advice
    assert "not_from:" not in advice and "not_to:" not in advice  # never offers a fix that does not work there
    assert "helpers/event.py:1758-1769" in got[0]


def test_s102_no_unique_id_return_asks_for_a_positive_from(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n', "S102", NO_ID)
    assert "no state -> `on`" in got[0] and "positive `from:`" in got[0] and "positive `to:`" not in got[0]


def test_s102_no_unique_id_way_out_asks_for_a_positive_to(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  from: "on"\n  not_to: [unavailable, unknown]\n', "S102", NO_ID)
    assert "`on` -> no state" in got[0] and "positive `to:`" in got[0] and "positive `from:`" not in got[0]


def test_s102_a_positive_from_is_safe_without_a_unique_id(run):
    for trig in ('from: "off"\nto: "on"', 'from: ["off", "heat"]\nto: ["on"]', 'from: "on"\nto: ["off", unavailable]\nfor: "00:00:05"'):
        text = "- trigger: state\n  entity_id: binary_sensor.test_flag\n" + textwrap.indent(trig, "  ")
        assert hits(run, text, "S102", NO_ID) == [], trig


def test_s102_plain_findings_on_an_entity_without_a_unique_id_do_not_offer_not_from(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n', "S102", NO_ID)
    advice = got[0].split("Give ", 1)[1].split(". To keep", 1)[0]
    assert "not_from:" not in advice and "positive `from:`" in advice


def test_s102_an_entity_with_a_unique_id_somewhere_counts_as_registered(run):
    both = SENSOR + SENSOR.split("\n", 1)[1].replace("unique_id: test_flag\n        ", "")
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n', "S102", both)
    assert got == []


def test_s102_a_block_level_unique_id_alone_does_not_register_the_entity(run):
    template = "template:\n  - unique_id: block\n    binary_sensor:\n      - name: Test flag\n        state: \"{{ true }}\"\n"
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n', "S102", template)
    assert len(got) == 1 and "has no `unique_id`" in got[0]


def test_s102_mixed_list_names_only_the_entity_without_a_unique_id(run):
    template = SENSOR + "  - binary_sensor:\n      - name: Door open\n        state: \"{{ true }}\"\n"
    trig = '- trigger: state\n  entity_id: [binary_sensor.test_flag, binary_sensor.door_open]\n  not_from: [unavailable, unknown]\n  to: "on"\n'
    got = hits(run, trig, "S102", template)
    assert len(got) == 1 and "`binary_sensor.door_open` has no `unique_id`" in got[0] and "`binary_sensor.test_flag` has no" not in got[0]


# --- S101: a for: that a reload cancels ------------------------------------------------------------------------

WAITS = {
    "to with not_from and a for": 'not_from: [unavailable, unknown]\nto: "on"\nfor: "00:30:00"',
    "from and to with a for": 'from: "on"\nto: "off"\nfor: "00:10:00"',
    "to with a for": 'to: "on"\nfor: "00:10:00"',
    "a for given as a mapping": 'to: "on"\nfor:\n  minutes: 5',
    "a for given as a template": 'to: "on"\nfor: "{{ states(\'input_number.minutes\') | int }}:00"',
    "no to, with a for": 'for: "00:05:00"',
    "a to list with a for": 'to: ["on", "off"]\nfor: "00:05:00"',
}
NO_WAIT = {
    "no for": 'not_from: [unavailable, unknown]\nto: "on"',
    "a hold on going unavailable": 'from: "on"\nto: unavailable\nfor: "00:00:05"',
    "a hold on unavailable or unknown": 'to: [unavailable, unknown]\nfor: "00:05:00"',
    "an attribute trigger": 'attribute: temperature\nto: 20\nfor: "00:05:00"',
}


@pytest.mark.parametrize("case", WAITS)
def test_s101_flags(run, case):
    trig = "- trigger: state\n  entity_id: binary_sensor.test_flag\n" + textwrap.indent(WAITS[case], "  ")
    got = hits(run, trig, "S101")
    assert len(got) == 1 and "does not survive a template reload" in got[0]


@pytest.mark.parametrize("case", NO_WAIT)
def test_s101_quiet(run, case):
    trig = "- trigger: state\n  entity_id: binary_sensor.test_flag\n" + textwrap.indent(NO_WAIT[case], "  ")
    assert hits(run, trig, "S101") == []


def test_s101_says_whether_the_return_starts_the_wait_again(run):
    again = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n  for: "00:10:00"\n', "S101")
    lost = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n  for: "00:10:00"\n', "S101")
    assert "starts the wait again from zero" in again[0]
    assert "the wait is lost" in lost[0] and "from zero" not in lost[0]


def test_s101_without_a_unique_id_the_return_is_not_ruled_out_by_not_from(run):
    trig = '- trigger: state\n  entity_id: binary_sensor.test_flag\n  not_from: [unavailable, unknown]\n  to: "on"\n  for: "00:10:00"\n'
    got = hits(run, trig, "S101", NO_ID)
    assert "starts the wait again from zero" in got[0] and "removed, for `binary_sensor.test_flag`" in got[0]


def test_s101_fixed_by_a_trigger_based_entity_and_cites_ha(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n  for: "00:10:00"\n', "S101")
    assert "trigger-based template entity" in got[0] and "ignore[S101]" in got[0]
    assert "state.py:255-279" in got[0] and "helpers/event.py:1278-1286" in got[0] and "2026.12" in got[0]


def test_s101_a_trigger_based_template_entity_is_a_target_too(run):
    trig = '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n  for: "00:10:00"\n'
    assert len(hits(run, trig, "S101", TRIGGER_SENSOR)) == 1


def test_s101_a_helper_is_left_alone(run):
    assert hits(run, '- trigger: state\n  entity_id: input_boolean.test_helper\n  to: "on"\n  for: "00:10:00"\n', "S101") == []


def test_s101_a_wait_for_trigger_and_a_template_blocks_trigger_are_not_read(run):
    text = SENSOR + """\
script:
  s:
    sequence:
      - wait_for_trigger:
          - trigger: state
            entity_id: binary_sensor.test_flag
            to: "on"
            for: "00:10:00"
"""
    _, lines, _ = run({"packages/a.yaml": text})
    assert only(lines, "S101") == []


def test_s101_ignore_above_the_trigger(run):
    trig = """\
        # hass-lint: ignore[S101, S102] a reload restarts a 5 s hold, so it costs at most 5 s.
        - trigger: state
          entity_id: binary_sensor.test_flag
          to: "on"
          for: "00:00:05"
        """
    code, lines, _ = run({"packages/a.yaml": package(trig)})
    assert only(lines, "S101") == [] and only(lines, "S102") == [] and code == 0


# --- S103: a delay that a reload restarts -----------------------------------------------------------------------

DELAYED = """\
template:
  - binary_sensor:
      - name: Flag
        unique_id: flag
        delay_off: "00:05:00"
        state: "{{ true }}"
"""


def test_s103_state_based_delay(run):
    code, lines, _ = run({"packages/a.yaml": DELAYED})
    got = only(lines, "S103")
    assert code == 1 and [at(g) for g in got] == ["packages/a.yaml:3:9"]
    assert "`delay_off` on a state-based template entity: a pending delay restarts on a template reload" in got[0]
    assert "starts from" not in got[0] and "already run out is restored" in got[0] and "binary_sensor.py:237-241" in got[0] and "template_entity.py:655" in got[0]


def test_s103_both_delays_and_a_delay_as_a_mapping_or_template(run):
    for delays in ('delay_on: 30\n        delay_off: {minutes: 1}', 'delay_on: "{{ 5 }}"'):
        body = DELAYED.replace('delay_off: "00:05:00"', delays)
        got = only(run({"packages/a.yaml": body})[1], "S103")
        assert len(got) == 1


def test_s103_names_both_keys(run):
    body = DELAYED.replace('delay_off: "00:05:00"', 'delay_on: 30\n        delay_off: 60')
    assert "`delay_on` and `delay_off`" in only(run({"packages/a.yaml": body})[1], "S103")[0]


def test_s103_a_trigger_based_entity_is_left_alone(run):
    body = TRIGGER_SENSOR.replace('state: "{{ true }}"', 'delay_off: "00:05:00"\n        state: "{{ true }}"')
    assert only(run({"packages/a.yaml": body})[1], "S103") == []


def test_s103_no_delay_is_fine(run):
    assert only(run({"packages/a.yaml": SENSOR})[1], "S103") == []


def test_s103_ignore_above_the_entity(run):
    body = DELAYED.replace("      - name: Flag", "      # hass-lint: ignore[S103] a 15 s hold costs at most 15 s\n      - name: Flag")
    code, lines, _ = run({"packages/a.yaml": body})
    assert only(lines, "S103") == [] and code == 0


def test_s103_reads_a_template_file_that_is_included(run):
    _, lines, _ = run(
        {
            "configuration.yaml": "template: !include templates.yaml\n",
            "templates.yaml": "- binary_sensor:\n    - name: Flag\n      delay_on: 30\n      state: '{{ true }}'\n",
        },
        toml='paths = ["."]\n',
    )
    assert [at(x) for x in only(lines, "S103")] == ["templates.yaml:2:7"]


# --- S104: this reads unavailable on the first render ---------------------------------------------------------------


def entity(extra, unique=True):
    uid = "        unique_id: flag\n" if unique else ""
    return "template:\n  - binary_sensor:\n      - name: Flag\n" + uid + textwrap.indent(textwrap.dedent(extra).strip("\n"), " " * 8) + "\n"


READS_THIS = {
    "this.state in the state": 'state: "{{ this.state == \'on\' }}"',
    "this.attributes in the state": 'state: "{{ this.attributes.entities | default([]) | count > 0 }}"',
    "this subscript": 'state: "{{ this[\'state\'] == \'on\' }}"',
    "states(this.entity_id)": 'state: "{{ states(this.entity_id) == \'on\' }}"',
    "is_state(this.entity_id, ...)": 'state: "{{ is_state(this.entity_id, \'on\') }}"',
    "state_attr(this.entity_id, ...)": 'state: "{{ state_attr(this.entity_id, \'entity_id\') is none }}"',
    "this.last_changed": 'state: "{{ (now() - this.last_changed).seconds > 60 }}"',
    "this.attributes in an attribute": 'state: "{{ true }}"\nattributes:\n  since: "{{ this.attributes.since if this.state == \'on\' else now() }}"',
    "inside a block scalar": 'state: >-\n  {% set last = this.state %}\n  {{ last == \'on\' }}',
    "in the availability": 'state: "{{ true }}"\navailability: "{{ this.state != \'off\' }}"',
    "in a variable": 'state: "{{ v }}"\nvariables:\n  v: "{{ this.state }}"',
    "in a list of templates": 'state: "{{ true }}"\noptions:\n  - "{{ this.state }}"',
}
HARMLESS = {
    "this.entity_id on its own": 'state: "{{ this.entity_id == \'binary_sensor.flag\' }}"',
    "this.name": 'state: "{{ this.name == \'Flag\' }}"',
    "the icon derived from the state": 'state: "{{ true }}"\nicon: "{{ \'mdi:a\' if this.state == \'on\' else \'mdi:b\' }}"',
    "an attribute derived from the state": 'state: "{{ true }}"\nattributes:\n  note: "{{ this.state }}"',
    "the name derived from the state": 'state: "{{ true }}"\nname: "{{ this.state }}"',
    "a comment that names this": 'state: "{# this.state is not read #}{{ true }}"',
    "text that is not a template": 'state: "{{ true }}"\nunique_id: flag\n# this.state\n',
    "the word this in a plain string": 'state: "{{ true }}"\nname: "Look at this. Now"',
    "an action that runs on a call": 'state: "{{ true }}"\nturn_on:\n  - action: light.turn_on\n    data:\n      brightness: "{{ this.attributes.level }}"',
    "no this": 'state: "{{ true }}"',
}


@pytest.mark.parametrize("case", READS_THIS)
def test_s104_flags(run, case):
    code, lines, _ = run({"packages/a.yaml": entity(READS_THIS[case])})
    got = only(lines, "S104")
    assert len(got) == 1 and "reads its own state or attributes through `this`" in got[0]
    assert code == 0 and " warning: " in got[0]  # a warning: printed, and the run does not fail


@pytest.mark.parametrize("case", HARMLESS)
def test_s104_quiet(run, case):
    body = entity(HARMLESS[case]).replace("        unique_id: flag\n        unique_id: flag\n", "        unique_id: flag\n")
    _, lines, _ = run({"packages/a.yaml": body})
    assert only(lines, "S104") == []


def test_s104_says_unavailable_with_a_unique_id_and_unknown_without(run):
    with_id = only(run({"packages/a.yaml": entity(READS_THIS["this.state in the state"])})[1], "S104")[0]
    without = only(run({"packages/a.yaml": entity(READS_THIS["this.state in the state"], unique=False)})[1], "S104")[0]
    assert "is `unavailable`" in with_id and "is `unknown` (it has no `unique_id`)" in without
    assert "template_entity.py:520-558" in with_id and "states.py:470-476" in with_id


def test_s104_a_trigger_based_entity_is_left_alone(run):
    body = TRIGGER_SENSOR.replace('state: "{{ true }}"', 'state: "{{ this.state }}"')
    assert only(run({"packages/a.yaml": body})[1], "S104") == []


def test_s104_ignore_above_the_entity(run):
    body = entity(READS_THIS["this.state in the state"]).replace("      - name: Flag", "      # hass-lint: ignore[S104] copes with unavailable\n      - name: Flag")
    _, lines, _ = run({"packages/a.yaml": body})
    assert only(lines, "S104") == [] and only(lines, "H001") == []


def test_s104_delay_and_this_are_two_findings(run):
    body = entity('delay_on: 30\nstate: "{{ this.state }}"')
    codes = sorted(x.split()[1] for x in run({"packages/a.yaml": body})[1] if " S10" in x)
    assert codes == ["S103", "S104"]


# --- select, ignore and the replay -----------------------------------------------------------------------------


def test_the_s_family_is_selectable(run):
    body = package('- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n  for: "00:10:00"\n') + "\n"
    _, lines, _ = run({"packages/a.yaml": body}, toml='paths = ["packages"]\nselect = ["S101"]\n')
    assert [x.split()[1] for x in lines if " S10" in x] == ["S101"]
    _, lines, _ = run({"packages/a.yaml": body}, toml='paths = ["packages"]\nignore = ["S"]\n')
    assert [x for x in lines if " S10" in x] == []


def test_legs_are_in_a_fixed_order():
    trig = {"to": "on"}
    assert rl.legs(trig, True) == rl.legs(trig, True)
    assert rl.firing(trig, True)[0] == ("unavailable", "on")
    assert rl.firing({"to": "on", "not_from": ["unavailable", "unknown"]}, True) == []
    assert rl.firing({"to": "on", "not_from": ["unavailable", "unknown"]}, False) == [(None, "on")]
    assert rl.firing({"from": "off", "to": "on"}, False) == []


def test_fires_matches_ha_for_the_none_state():
    # helpers/event.py:1758-1769: a missing state is in no positive list and not in any not_ list
    assert rl.fires({"not_from": ["unavailable"]}, None, "on")
    assert not rl.fires({"from": ["off"]}, None, "on")
    assert rl.fires({"not_to": ["unavailable"]}, "on", None)
    assert not rl.fires({"to": ["on"]}, "on", None)
