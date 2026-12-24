"""S101 reload-cancels-for, S102 reload-refires-trigger, S103 reload-restarts-delay, S104 reload-resets-this,
S105 reload-resets-for."""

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


def advice_of(line):
    """What an S102 message says to do: between "counts as a change" / "real change" and how to accept it."""
    return line.split(" change. ", 1)[1].split(". To keep", 1)[0]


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
    "no filters at all": "",
    "not_to with no from side": "not_to: [unavailable, unknown]",
    "not_from with no to side": "not_from: [unavailable, unknown]",
    "to unavailable with no for": 'from: "on"\nto: unavailable',
    "from unavailable": 'from: unavailable\nto: "on"',
}
QUIET = {
    "to with not_from": 'not_from: [unavailable, unknown]\nto: "on"',
    "a not_from of unavailable alone: an entity with a value takes no unknown step": 'not_from: unavailable\nto: "on"',
    "a from of unknown": 'from: unknown\nto: "on"',
    "a to of unknown": "to: unknown",
    "a from list the blip is not in, with a for": 'from: ["on", unknown]\nfor: "00:00:04"',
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
    assert "`not_to: [unavailable, unknown]`" in got[0] and "not_from" not in advice_of(got[0])


def test_s102_a_for_on_unavailable_in_to_is_asked_for(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  from: "on"\n  to: unavailable\n', "S102")
    assert "non-zero `for:`" in got[0]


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
    advice = advice_of(got[0])
    assert "Add a `unique_id`, or replace `not_" in advice  # these triggers carry a not_ list, which a unique_id fixes
    assert "add `not_" not in advice.lower()  # never offers a new not_ list: it does not work there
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
    # no from / not_from: a unique_id alone still refires it (HA core, checked with a reload), so the one fix is a positive from
    assert advice_of(got[0]) == "Add a positive `from:` list of the states you want (a `unique_id` alone does not stop it)"
    assert "not_from" not in got[0] and "not_to" not in got[0] and "`unavailable`" not in got[0]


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


def test_s101_states_what_is_restored_offers_no_recipe_and_cites_ha(run):
    got = hits(run, '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n  for: "00:10:00"\n', "S101")
    assert "attributes are restored after a reload" in got[0] and "pending `for:` or delay is not" in got[0]
    assert "time_pattern" not in got[0] and "now()" not in got[0] and "README" not in got[0]
    assert "does not help" in got[0] and "ignore[S101]" in got[0]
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
    assert code == 0 and [at(g) for g in got] == ["packages/a.yaml:3:9"]  # a warning: it does not fail the run
    assert " warning: " in got[0] and "`delay_off` on a state-based template entity: a template reload" in got[0]
    assert "cut short: it starts again, or, when the delay is a template, ends at once" in got[0]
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


@pytest.mark.parametrize("zero", ["0", '"00:00:00"', '{seconds: 0}', '{minutes: "0"}'])
def test_s103_a_zero_delay_is_no_delay(run, zero):
    body = DELAYED.replace('delay_off: "00:05:00"', f"delay_on: {zero}")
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
    "beside an attribute called action": 'state: "{{ true }}"\nattributes:\n  action: "{{ \'idle\' }}"\n  since: "{{ this.attributes.since }}"',
    "beside an attribute called service": 'state: "{{ true }}"\nattributes:\n  service: idle\n  since: "{{ this.attributes.since }}"',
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
    "an action call that is one mapping": 'state: "{{ true }}"\nselect_option:\n  action: input_select.select_option\n  data:\n    option: "{{ this.state }}"',
    "an action that runs on a call": 'state: "{{ true }}"\nturn_on:\n  - action: light.turn_on\n    data:\n      brightness: "{{ this.attributes.level }}"',
    "no this": 'state: "{{ true }}"',
    "a single action with no action key": 'state: "{{ true }}"\nselect_option:\n  event: picked\n  event_data:\n    was: "{{ this.state }}"',
    "a single variables step": 'state: "{{ true }}"\nturn_on:\n  variables:\n    was: "{{ this.state }}"',
}


@pytest.mark.parametrize("case", READS_THIS)
def test_s104_flags(run, case):
    code, lines, _ = run({"packages/a.yaml": entity(READS_THIS[case])})
    got = only(lines, "S104")
    assert len(got) == 1 and "reads its own state or attributes (through `this`" in got[0]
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


# --- review r1: shapes checked against real HA core with a reload ---------------------------------------------------
# Every case below has a row in the real-HA table (evidence r2): what HA does after `template.reload`, and what the rule says.

FOR = "- trigger: state\n  entity_id: binary_sensor.test_flag\n"


def trig(body):
    return FOR + textwrap.indent(body, "  ")


KEEPS_THE_WAIT = {
    "a positive from, a for, no to": 'from: "on"\nfor: "00:00:04"',
    "a positive from with a not_to": 'from: "on"\nnot_to: [unavailable, unknown]\nfor: "00:00:04"',
    "a from list": 'from: ["on", "heat"]\nfor: "00:00:04"',
    "a from list that names unavailable beside a real state": 'from: ["on", unavailable]\nfor: "00:00:04"',
    "a from of unknown": 'from: unknown\nfor: "00:00:04"',
}


@pytest.mark.parametrize("case", KEEPS_THE_WAIT)
def test_s101_a_positive_from_with_a_for_and_no_to_keeps_its_wait_with_a_unique_id(run, case):
    assert hits(run, trig(KEEPS_THE_WAIT[case]), "S101") == []


@pytest.mark.parametrize("case", KEEPS_THE_WAIT)
def test_s101_the_same_shape_without_a_unique_id_loses_it(run, case):
    # the reload removes the state, new_st is none, and _check_same_state gives up before it reads `from` (state.py:256)
    got = hits(run, trig(KEEPS_THE_WAIT[case]), "S101", NO_ID)
    assert len(got) == 1 and "removed, for `binary_sensor.test_flag`, which has no `unique_id`" in got[0]


LOSES_THE_WAIT = {
    "from and to": 'from: "on"\nto: "off"\nfor: "00:00:04"',
    "only not_from": 'not_from: [unavailable, unknown]\nfor: "00:00:04"',
    "a from that is only unavailable": 'from: unavailable\nfor: "00:00:04"',
    "a to beside the from": 'from: "on"\nto: ["off", "heat"]\nfor: "00:00:04"',
}


@pytest.mark.parametrize("case", LOSES_THE_WAIT)
def test_s101_a_from_only_exempts_the_shape_with_no_to(run, case):
    assert len(hits(run, trig(LOSES_THE_WAIT[case]), "S101")) == 1


def test_s101_a_trigger_based_target_follows_the_same_rule(run):
    assert hits(run, trig('from: "on"\nfor: "00:00:04"'), "S101", TRIGGER_SENSOR) == []
    assert len(hits(run, trig('to: "on"\nfor: "00:00:04"'), "S101", TRIGGER_SENSOR)) == 1


ZERO = ['"00:00:00"', '"0:00:00"', "0", '"0"', "{seconds: 0}", "{hours: 0, minutes: 0}", '"00:00"', '"0.0"', '{minutes: "0"}']


@pytest.mark.parametrize("zero", ZERO)
def test_s101_a_for_of_zero_is_no_wait(run, zero):
    assert hits(run, trig(f'to: "on"\nfor: {zero}'), "S101") == []


@pytest.mark.parametrize("real", ['"00:00:01"', "1", "{seconds: 1}", '"{{ 0 }}"', "{seconds: \"{{ 0 }}\"}", '"00:01:00"'])
def test_s101_any_other_for_is_a_wait(run, real):
    assert len(hits(run, trig(f'to: "on"\nfor: {real}'), "S101")) == 1


def test_is_wait_reads_literal_zero_only():
    for zero in (None, 0, "00:00:00", {}, {"seconds": 0}, {"minutes": "0", "seconds": 0.0}):
        assert not rl.is_wait(zero), zero
    for real in (5, "00:00:01", "{{ x }}", {"seconds": 5}, {"minutes": "0", "seconds": "{{ 0 }}"}):
        assert rl.is_wait(real), real


def test_s101_and_s103_offer_no_way_to_keep_a_wait(run):
    both = run({"packages/a.yaml": DELAYED + "automation:\n  - id: x\n    triggers:\n      - trigger: state\n"
                "        entity_id: binary_sensor.flag\n        to: \"on\"\n        for: \"00:10:00\"\n    actions: []\n"})[1]
    for code in ("S101", "S103"):
        text = only(both, code)[0]
        assert "Move the wait" not in text and "time_pattern" not in text and "README" not in text
        assert "trigger_entity.py:63-86" in text and "pending `for:` or delay is not" in text and "does not help" in text
        assert f"ignore[{code}]" in text


# --- S102: the message gives one fix per case ----------------------------------------------------------------------


def test_s102_registered_return_and_way_out_keep_their_fixes(run):
    got = hits(run, trig('to: "on"'), "S102")
    assert "`not_from: [unavailable, unknown]` or an explicit `from:`" in got[0] and "`unavailable` -> `on`" in got[0]


def test_s102_no_unique_id_never_shows_an_unavailable_step(run):
    for body in ('to: "on"', 'not_from: [unavailable, unknown]\nto: "on"', 'from: "on"\nnot_to: [unavailable, unknown]'):
        got = hits(run, trig(body), "S102", NO_ID)
        shown = got[0].split("(", 1)[1].split(")", 1)[0]
        assert "no state" in shown and "unavailable" not in shown and "unknown" not in shown


def test_s102_not_from_without_a_unique_id_offers_a_unique_id_or_a_positive_from(run):
    got = hits(run, trig('not_from: [unavailable, unknown]\nto: "on"'), "S102", NO_ID)
    assert "Add a `unique_id`, or replace `not_from:` with a positive `from:` list. To keep" in got[0]


def test_s102_both_not_lists_without_a_unique_id_name_both_positive_lists(run):
    got = hits(run, trig("not_from: [unavailable, unknown]\nnot_to: [unavailable, unknown]"), "S102", NO_ID)
    assert "Add a `unique_id`, or replace `not_from:` and `not_to:` with a positive `from:` and `to:` list. To keep" in got[0]


def test_s102_one_side_with_a_not_list_and_one_without_each_get_their_own_fix(run):
    got = hits(run, trig("not_from: [unavailable, unknown]"), "S102", NO_ID)
    assert advice_of(got[0]) == ("Add a positive `to:` list of the states you want (a `unique_id` alone does not stop it). "
                                 "Also add a `unique_id`, or replace `not_from:` with a positive `from:` list")


def test_s102_a_registered_and_an_unregistered_target_are_each_described(run):
    template = SENSOR + "  - binary_sensor:\n      - name: Door open\n        state: \"{{ true }}\"\n"
    text = "- trigger: state\n  entity_id: [binary_sensor.test_flag, binary_sensor.door_open]\n  to: \"on\"\n"
    got = hits(run, text, "S102", template)
    assert len(got) == 1
    assert "takes `binary_sensor.test_flag` to unavailable and back" in got[0]
    assert "`binary_sensor.door_open` has no `unique_id`" in got[0]


GUARD = '- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n'


def guarded(cond, template=SENSOR):
    return package(GUARD, template).replace("    actions: []", f"    conditions:\n      - {cond}\n    actions: []")


# Any enabled condition that reads the old or new state: the author handles the transition, right or wrong (a static
# check cannot judge the expression), so S102 is quiet.
HANDLES = {
    "not in": "\"{{ trigger.from_state.state not in ['unavailable', 'unknown'] }}\"",
    "a list held in a variable": "\"{% set bad = ['unavailable'] %}{{ trigger.from_state.state not in bad }}\"",
    "is_number": '"{{ is_number(trigger.from_state.state) }}"',
    "the new state": "\"{{ trigger.to_state.state == 'on' }}\"",
    "a wrong guard is not judged": "\"{{ trigger.from_state.state != 'unknown' }}\"",
    "value_template": '{condition: template, value_template: "{{ trigger.from_state is not none }}"}',
    "nested under not": '{condition: not, conditions: ["{{ trigger.from_state.state == \'unavailable\' }}"]}',
    "nested under or": '{condition: or, conditions: ["{{ trigger.id == \'a\' }}", "{{ trigger.from_state.state }}"]}',
    "a templated enabled": '{condition: template, enabled: "{{ true }}", value_template: "{{ trigger.from_state.state }}"}',
}
IGNORED = {
    "no read of the transition": "\"{{ is_state('input_boolean.home', 'on') }}\"",
    "the trigger id only": "\"{{ trigger.id == 'x' }}\"",
    "a disabled condition": '{condition: template, enabled: false, value_template: "{{ trigger.from_state.state }}"}',
    "a disabled string": '{condition: template, enabled: "off", value_template: "{{ trigger.from_state.state }}"}',
    "nested under a disabled one": '{condition: and, enabled: false, conditions: ["{{ trigger.from_state.state }}"]}',
    "inside a Jinja comment": '"{# trigger.from_state.state != 1 #}{{ true }}"',
    "in the alias only": '{condition: template, alias: "trigger.from_state", value_template: "{{ true }}"}',
}


@pytest.mark.parametrize("template", [SENSOR, NO_ID], ids=["unique_id", "no_unique_id"])
@pytest.mark.parametrize("case", HANDLES)
def test_s102_a_condition_that_reads_the_transition_is_left_to_the_author(run, case, template):
    _, lines, _ = run({"packages/a.yaml": guarded(HANDLES[case], template)})
    assert only(lines, "S102") == []


@pytest.mark.parametrize("case", IGNORED)
def test_s102_any_other_condition_does_not_count(run, case):
    _, lines, _ = run({"packages/a.yaml": guarded(IGNORED[case])})
    assert len(only(lines, "S102")) == 1


def test_s102_a_condition_in_another_automation_does_not_count(run):
    body = guarded(HANDLES["not in"]) + (
        "  - id: other\n    triggers:\n      - trigger: state\n        entity_id: binary_sensor.test_flag\n        to: \"on\"\n    actions: []\n")
    assert len(only(run({"packages/a.yaml": body})[1], "S102")) == 1


def test_a_condition_does_not_quiet_s101(run):
    body = guarded(HANDLES["not in"]).replace('        to: "on"\n', '        to: "on"\n        for: "00:10:00"\n')
    assert len(only(run({"packages/a.yaml": body})[1], "S101")) == 1


@pytest.mark.parametrize("off", ["false", "no", '"false"', "0"])
def test_a_disabled_trigger_is_not_read(run, off):
    body = trig(f'to: "on"\nfor: "00:10:00"\nenabled: {off}')
    assert hits(run, body, "S101") == [] and hits(run, body, "S102") == []


@pytest.mark.parametrize("on", ["true", '"{{ false }}"'])
def test_an_enabled_or_templated_trigger_is_read(run, on):
    body = trig(f'to: "on"\nfor: "00:10:00"\nenabled: {on}')
    assert len(hits(run, body, "S101")) == 1 and len(hits(run, body, "S102")) == 1


# --- S102: each fix the message gives, applied ----------------------------------------------------------------------

# (entity, trigger as written, the advice, one corrected (entity, trigger) per alternative the advice offers).
# "U" has a unique_id, "N" has none, "UN" is a trigger on one of each. Plain literals: the triggers were also
# checked against HA's own state trigger schema outside this repo.
TEMPLATES = {"U": SENSOR, "N": NO_ID, "UN": SENSOR + "  - binary_sensor:\n      - name: Door open\n        state: \"{{ true }}\"\n"}
FIX_CASES = [
    ("U", 'to: "on"', "Add `not_from: [unavailable, unknown]` or an explicit `from:`",
     [("U", 'to: "on"\nnot_from: [unavailable, unknown]'), ("U", 'to: "on"\nfrom: "off"')]),
    ("U", "not_from: [unavailable, unknown]", "Add `not_to: [unavailable, unknown]`",
     [("U", "not_from: [unavailable, unknown]\nnot_to: [unavailable, unknown]")]),
    ("U", "", "Add `not_to: [unavailable, unknown]`. Also add `not_from: [unavailable, unknown]` or an explicit `from:`",
     [("U", "not_to: [unavailable, unknown]\nnot_from: [unavailable, unknown]"),
      ("U", 'not_to: [unavailable, unknown]\nfrom: "off"')]),
    ("U", 'not_from: unknown\nto: "on"', "Add `unavailable` to `not_from:`",
     [("U", 'not_from: [unknown, unavailable]\nto: "on"')]),
    ("U", 'from: [unavailable, "off"]\nto: "on"', "Name only real states in `from:`, not `unavailable`",
     [("U", 'from: "off"\nto: "on"')]),
    ("U", 'from: unavailable\nto: "on"', "Name only real states in `from:`, not `unavailable`",
     [("U", 'from: "off"\nto: "on"')]),
    ("U", 'from:\nto: "on"', "List the states you want in `from:`", [("U", 'from: "off"\nto: "on"')]),
    ("U", 'from: "on"\nto:', "List the states you want in `to:`", [("U", 'from: "on"\nto: "off"')]),
    ("U", 'from: "on"\nnot_to: unknown', "Add `unavailable` to `not_to:`",
     [("U", 'from: "on"\nnot_to: [unknown, unavailable]')]),
    ("U", 'from: "on"\nto: ["off", unavailable]', "Take `unavailable` out of `to:`", [("U", 'from: "on"\nto: "off"')]),
    ("U", 'from: "on"\nto: unavailable', "Give it a non-zero `for:` (the return cancels the hold)",
     [("U", 'from: "on"\nto: unavailable\nfor: "00:00:05"')]),
    ("U", 'from: "on"\nto: unavailable\nfor: 0', "Give it a non-zero `for:` (the return cancels the hold)",
     [("U", 'from: "on"\nto: unavailable\nfor: 5')]),
    ("N", 'to: "on"', "Add a positive `from:` list of the states you want (a `unique_id` alone does not stop it)",
     [("N", 'to: "on"\nfrom: "off"')]),
    ("N", 'from:\nto: "on"', "List the states you want in `from:` (a `unique_id` alone does not stop it)",
     [("N", 'from: "off"\nto: "on"')]),
    ("N", "", "Add a positive `from:` list of the states you want (a `unique_id` alone does not stop it). "
     "Also add a positive `to:` list of the states you want (a `unique_id` alone does not stop it)",
     [("N", 'from: "off"\nto: "on"')]),
    ("N", 'not_from: [unavailable, unknown]\nto: "on"', "Add a `unique_id`, or replace `not_from:` with a positive `from:` list",
     [("U", 'not_from: [unavailable, unknown]\nto: "on"'), ("N", 'from: "off"\nto: "on"')]),
    ("N", 'not_from: unknown\nto: "on"',
     "Add a `unique_id` and add `unavailable` to `not_from:`, or replace `not_from:` with a positive `from:` list",
     [("U", 'not_from: [unknown, unavailable]\nto: "on"'), ("N", 'from: "off"\nto: "on"')]),
    ("N", 'from: "on"\nnot_to: unknown',
     "Add a `unique_id` and add `unavailable` to `not_to:`, or replace `not_to:` with a positive `to:` list",
     [("U", 'from: "on"\nnot_to: [unknown, unavailable]'), ("N", 'from: "on"\nto: "off"')]),
    ("N", 'from: ["on", unavailable]\nnot_to: [unavailable, unknown]',
     "Add a `unique_id` and name only real states in `from:`, not `unavailable`, or replace `not_to:` with a positive `to:` list",
     [("U", 'from: "on"\nnot_to: [unavailable, unknown]'), ("N", 'from: ["on", unavailable]\nto: "off"')]),
    ("N", "not_from: [unavailable, unknown]\nnot_to: [unavailable, unknown]",
     "Add a `unique_id`, or replace `not_from:` and `not_to:` with a positive `from:` and `to:` list",
     [("U", "not_from: [unavailable, unknown]\nnot_to: [unavailable, unknown]"), ("N", 'from: "off"\nto: "on"')]),
    ("N", "not_from: unknown",
     "Add a positive `to:` list of the states you want (a `unique_id` alone does not stop it). "
     "Also add a `unique_id` and add `unavailable` to `not_from:`, or replace `not_from:` with a positive `from:` list",
     [("U", 'not_from: [unknown, unavailable]\nto: "on"'), ("N", 'from: "off"\nto: "on"')]),
]


def on_flag(entity, body):
    ids = "[binary_sensor.test_flag, binary_sensor.door_open]" if entity == "UN" else "binary_sensor.test_flag"
    return f"- trigger: state\n  entity_id: {ids}\n" + textwrap.indent(body, "  ")


@pytest.mark.parametrize("entity, written, advice, fixed", FIX_CASES)
def test_s102_each_suggested_fix_quiets_it(run, entity, written, advice, fixed):
    got = hits(run, on_flag(entity, written), "S102", TEMPLATES[entity])
    assert len(got) == 1 and advice_of(got[0]) == advice
    for target, body in fixed:
        assert hits(run, on_flag(target, body), "S102", TEMPLATES[target]) == [], (target, body)


@pytest.mark.parametrize("written", ['to: "on"', "", 'not_from: unknown\nto: "on"'])
def test_s102_one_positive_list_answers_a_trigger_on_both_kinds_of_entity(run, written):
    got = hits(run, on_flag("UN", written), "S102", TEMPLATES["UN"])
    assert len(got) == 1 and "add `not_" not in got[0].lower()  # a new not_ list would not cover the entity with no unique_id
    assert hits(run, on_flag("UN", 'from: "off"\nto: "on"'), "S102", TEMPLATES["UN"]) == []


@pytest.mark.parametrize("read", ["trigger['from_state']", 'trigger["to_state"]', "trigger [ 'from_state' ]"])
def test_s102_a_subscripted_read_of_the_transition_counts(run, read):
    cond = "'" + "{{ " + read.replace("'", "''") + ".state }}'"
    assert only(run({"packages/a.yaml": guarded(cond)})[1], "S102") == []


@pytest.mark.parametrize("read", ["trigger['id']", "trigger['from_state\\\"]"])
def test_s102_another_subscript_does_not_count(run, read):
    cond = "'" + "{{ " + read.replace("'", "''") + " }}'"
    assert len(only(run({"packages/a.yaml": guarded(cond)})[1], "S102")) == 1


# --- S103: a warning by default, an error on request --------------------------------------------------------------


def test_s103_severity_can_be_raised_per_rule(run):
    code, lines, _ = run({"packages/a.yaml": DELAYED}, toml='paths = ["packages"]\n[severity]\nS103 = "error"\n')
    got = only(lines, "S103")
    assert code == 1 and len(got) == 1 and " warning: " not in got[0]


def test_severity_can_lower_a_rule_too(run):
    body = package('- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n')
    code, lines, _ = run({"packages/a.yaml": body}, toml='paths = ["packages"]\n[severity]\nS102 = "warning"\n')
    assert code == 0 and " warning: " in only(lines, "S102")[0]


def test_severity_leaves_the_other_rules_alone(run):
    body = DELAYED + "automation:\n  - id: x\n    triggers:\n      - trigger: state\n        entity_id: binary_sensor.flag\n        to: \"on\"\n    actions: []\n"
    code, lines, _ = run({"packages/a.yaml": body}, toml='paths = ["packages"]\n[severity]\nS103 = "error"\n')
    assert " warning: " not in only(lines, "S103")[0] and " warning: " not in only(lines, "S102")[0] and code == 1


@pytest.mark.parametrize(
    "table, message",
    [
        ('S999 = "error"', "names no rule: S999"),
        ('S10 = "error"', "names no rule: S10"),  # a code, not a prefix: no globs
        ('S103 = "fatal"', 'is "error" or "warning"'),
        ("S103 = true", 'is "error" or "warning"'),
        ('"S1*" = "error"', "names no rule"),
    ],
)
def test_severity_config_errors(run, table, message):
    code, _, err = run({"packages/a.yaml": SENSOR}, toml=f'paths = ["packages"]\n[severity]\n{table}\n')
    assert code == 2 and message in err


def test_severity_must_be_a_table(run):
    code, _, err = run({"packages/a.yaml": SENSOR}, toml='paths = ["packages"]\nseverity = "error"\n')
    assert code == 2 and "`severity` is a table" in err


# --- S104: a read of the entity's own id ------------------------------------------------------------------------

OTHER = "states('binary_sensor.other')"  # a read of another entity beside the own-id read: not a mirror of it
OWN_ID_READS = {
    "states('own id')": f"state: \"{{{{ {OTHER} and states('binary_sensor.flag') == 'on' }}}}\"",
    "states(\"own id\")": f"state: \"{{{{ {OTHER} and states(\\\"binary_sensor.flag\\\") == 'on' }}}}\"",
    "is_state(own id)": f"state: \"{{{{ {OTHER} and is_state('binary_sensor.flag', 'on') }}}}\"",
    "has_value(own id)": f"state: \"{{{{ {OTHER} and has_value('binary_sensor.flag') }}}}\"",
    "state_attr(own id)": "state: \"{{ state_attr('binary_sensor.flag', 'x') is none }}\"",
    "states.domain.object": f"state: \"{{{{ {OTHER} and states.binary_sensor.flag.state == 'on' }}}}\"",
    "states.domain.object.attributes": "state: \"{{ states.binary_sensor.flag.attributes.x is defined }}\"",
    "the own id beside a loop over states": "state: \"{{ states | selectattr('state', 'eq', 'on') | list | count if states('binary_sensor.flag') else 0 }}\"",
    "an attribute reading the own id": "state: \"{{ true }}\"\nattributes:\n  since: \"{{ state_attr('binary_sensor.flag', 'since') }}\"",
}
NOT_OWN_ID = {
    "another entity": 'state: "{{ states(\'binary_sensor.other\') == \'on\' }}"',
    "an id that starts the same": 'state: "{{ states(\'binary_sensor.flag_two\') == \'on\' }}"',
    "states.domain.object of another": 'state: "{{ states.binary_sensor.flag_two.state == \'on\' }}"',
    "the own id in a plain string": 'state: "{{ true }}"\nname: "binary_sensor.flag"',
    "the own id as the only entity it reads (another entity may hold it: not judged)": 'state: "{{ states(\'binary_sensor.flag\') | title }}"',
    "an action call on its own id": 'state: "{{ true }}"\nselect_option:\n  action: input_select.select_option\n  data:\n    option: "{{ states(\'binary_sensor.flag\') }}"',
    "the own id as a state in a derived icon": 'state: "{{ true }}"\nicon: "{{ \'mdi:a\' if states(\'binary_sensor.flag\') == \'on\' else \'mdi:b\' }}"',
}


@pytest.mark.parametrize("case", OWN_ID_READS)
def test_s104_flags_a_read_by_the_entitys_own_literal_id(run, case):
    _, lines, _ = run({"packages/a.yaml": entity(OWN_ID_READS[case])})
    got = only(lines, "S104")
    assert len(got) == 1 and "by its own entity id" in got[0] and " warning: " in got[0]


@pytest.mark.parametrize("case", NOT_OWN_ID)
def test_s104_leaves_other_ids_alone(run, case):
    assert only(run({"packages/a.yaml": entity(NOT_OWN_ID[case])})[1], "S104") == []


def test_s104_own_id_read_of_a_trigger_based_entity_is_left_alone(run):
    body = TRIGGER_SENSOR.replace('state: "{{ true }}"', "state: \"{{ states('binary_sensor.test_flag') }}\"")
    assert only(run({"packages/a.yaml": body})[1], "S104") == []


# --- select, ignore and the replay -----------------------------------------------------------------------------


def test_the_s_family_is_selectable(run):
    body = package('- trigger: state\n  entity_id: binary_sensor.test_flag\n  to: "on"\n  for: "00:10:00"\n') + "\n"
    _, lines, _ = run({"packages/a.yaml": body}, toml='paths = ["packages"]\nselect = ["S101"]\n')
    assert [x.split()[1] for x in lines if " S10" in x] == ["S101"]
    _, lines, _ = run({"packages/a.yaml": body}, toml='paths = ["packages"]\nignore = ["S"]\n')
    assert [x for x in lines if " S10" in x] == []


def test_firing_walks_the_reload_legs_and_no_other():
    assert rl.firing({}, True) == [(rl.ANY, "unavailable"), ("unavailable", rl.ANY)]
    assert rl.firing({}, False) == [(rl.ANY, None), (None, rl.ANY)]
    assert rl.firing({"for": 5}, True) == [("unavailable", rl.ANY)]
    trig = {"to": "on"}
    assert rl.firing(trig, True) == [("unavailable", "on")]
    assert rl.firing({"to": "unknown"}, True) == [] and rl.firing({"from": "unknown"}, True) == []
    assert rl.firing({"to": "on", "not_from": ["unavailable", "unknown"]}, True) == []
    assert rl.firing({"to": "on", "not_from": ["unavailable", "unknown"]}, False) == [(None, "on")]
    assert rl.firing({"from": "off", "to": "on"}, False) == []


def test_fires_matches_ha_for_the_none_state():
    # helpers/event.py:1758-1769: a missing state is in no positive list and not in any not_ list
    assert rl.fires({"not_from": ["unavailable"]}, None, "on")
    assert not rl.fires({"from": ["off"]}, None, "on")
    assert rl.fires({"not_to": ["unavailable"]}, "on", None)
    assert not rl.fires({"to": ["on"]}, "on", None)


# --- S105, `for:` on a state condition: the expected results are what HA 2026.12.0 did across a template.reload -------------


def condition_on(body, template=SENSOR):
    """A package with a template entity and a script whose steps are `body`."""
    return template + "script:\n  s:\n    sequence:\n" + textwrap.indent(textwrap.dedent(body).strip("\n"), " " * 6) + "\n"


FLAG_FOR = 'condition: state\nentity_id: binary_sensor.test_flag\nstate: "off"\nfor: "00:05:00"'


def waited(run, body, template=SENSOR, toml='paths = ["packages"]\nselect = ["S105"]\n'):
    code, lines, _ = run({"packages/a.yaml": condition_on(body, template)}, toml)
    return code, only(lines, "S105")


def step(*edits):
    """FLAG_FOR as one step, with some lines replaced or added."""
    keys = dict(line.split(": ", 1) for line in FLAG_FOR.splitlines())
    keys.update(edit.split(": ", 1) for edit in edits)
    return "\n".join(f"{'- ' if i == 0 else '  '}{k}: {v}" for i, (k, v) in enumerate(keys.items()))


@pytest.mark.parametrize("template", [SENSOR, NO_ID, TRIGGER_SENSOR])
def test_s105_for_on_a_state_condition_is_a_warning(run, template):
    code, [line] = waited(run, step(), template)
    assert code == 0 and "warning:" in line
    assert "state condition of `binary_sensor.test_flag`" in line and "this condition is false" in line


@pytest.mark.parametrize(
    "edit",
    [
        'for: {minutes: 5}',
        "for: 300",
        'for: "{{ 5 }}"',
        'state: ["off", "on"]',
        'entity_id: [input_boolean.x, binary_sensor.test_flag]',
        'entity_id: "input_boolean.x, binary_sensor.test_flag"',
        "entity_id: Binary_Sensor.Test_Flag",
        "match: all",
        "match: All",
    ],
)
def test_s105_condition_shapes(run, edit):
    assert len(waited(run, step(edit))[1]) == 1


@pytest.mark.parametrize(
    "edit",
    [
        "for: 0",
        'for: "00:00:00"',
        "entity_id: input_boolean.x",
        "condition: numeric_state",
        "attribute: mode",  # HA refuses `for:` beside it
        "state: unavailable",
        'state: ["unavailable", "unknown"]',
        "state: !input wanted",
        "enabled: false",
    ],
)
def test_s105_condition_near_misses(run, edit):
    assert waited(run, step(edit))[1] == []


def test_s105_match_any_needs_every_entity_to_be_a_template_one(run):
    for any_ in ("match: any", "match: Any", "match: ANY"):  # HA lowercases it
        assert waited(run, step(any_, "entity_id: [binary_sensor.test_flag, input_boolean.x]"))[1] == []
    assert len(waited(run, step("match: any"))[1]) == 1


@pytest.mark.parametrize(
    "body, early",
    [
        ("- condition: not\n  conditions:\n{c}", True),
        ("- if:\n    - not:\n{c}\n  then: []", True),  # the `- not:` shorthand is read in a condition list only
        ("- if:\n    - not:\n        - not:\n{c}\n  then: []", False),
        ("- condition: or\n  conditions:\n{c}", False),
        ("- if:\n{c}\n  then: []", False),
        ("- choose:\n    - conditions:\n{c}\n      sequence: []", False),
        ("- repeat:\n    while:\n{c}\n    sequence: []", False),
        ("- repeat:\n    until:\n{c}\n    sequence: []", False),
    ],
)
def test_s105_condition_places_and_not(run, body, early):
    body = body.format(c=textwrap.indent(step(), " " * 12))
    _, [line] = waited(run, body)
    assert ("can pass too early" in line) is early


@pytest.mark.parametrize(
    "body",
    [
        "- enabled: false\n  if:\n{c}\n  then: []",
        "- enabled: false\n  choose:\n    - conditions:\n{c}\n      sequence: []",
        "- condition: and\n  enabled: false\n  conditions:\n{c}",
        "- enabled: false\n  sequence:\n    - if:\n{c}\n      then: []",
        "- enabled: false\n  repeat:\n    while:\n{c}\n    sequence: []",
        "- enabled: false\n  repeat:\n    until:\n{c}\n    sequence: []",
    ],
)
def test_s105_condition_in_a_disabled_block_is_quiet(run, body):
    assert waited(run, body.format(c=textwrap.indent(step(), " " * 8)))[1] == []


def test_s105_a_condition_step_in_a_disabled_block_is_quiet(run):
    inner = textwrap.indent(step(), " " * 4)
    assert len(waited(run, f"- sequence:\n{inner}")[1]) == 1
    assert waited(run, f"- enabled: false\n  sequence:\n{inner}")[1] == []


def test_s105_condition_ignore_and_severity(run):
    assert waited(run, "# hass-lint: ignore[S105] restarting is wanted\n" + step())[1] == []
    code, [line] = waited(run, step(), toml='paths = ["packages"]\nselect = ["S105"]\n[severity]\nS105 = "error"\n')
    assert code == 1 and "warning:" not in line


def test_s101_does_not_read_conditions(run):
    toml = 'paths = ["packages"]\nselect = ["S101"]\n[severity]\nS101 = "error"\n'
    code, lines, _ = run({"packages/a.yaml": condition_on(step())}, toml)
    assert code == 0 and lines == []
