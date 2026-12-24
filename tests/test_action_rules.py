"""R303 unknown-action (#40): action names checked against the list of a running Home Assistant's actions."""

from __future__ import annotations

import re
import textwrap

import pytest

from hass_lint.cli import main

ACTIONS = """# from GET /api/services
light.turn_on
notify.mobile_app_new_phone   # a comment
notify.persistent_notification
script.turn_on
python_script.reload
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "actions.txt").write_text(ACTIONS)
    (tmp_path / "hass-lint.toml").write_text('paths = ["."]\nactions = "actions.txt"\nselect = ["R303"]\n')
    monkeypatch.chdir(tmp_path)

    def write(config, **files):
        (tmp_path / "configuration.yaml").write_text(textwrap.dedent(config).lstrip())
        for name, body in files.items():
            path = tmp_path / name.replace("__", "/").replace("_DOT_", ".")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip())
        return tmp_path

    return write


def run(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


def calls(*names: str) -> str:
    return "automation:\n  - id: a\n    triggers: []\n    actions:\n" + "".join(f"      - action: {n}\n" for n in names)


def reported(lines):
    return [line.split("`")[1] for line in lines]


def test_message_names_the_action_the_file_and_what_ha_does(repo, capsys):
    repo(calls("notify.mobile_app_old_phone"))
    code, lines, _ = run(capsys)
    assert code == 1
    assert lines[0].startswith("configuration.yaml:5:17 R303 unknown-action `notify.mobile_app_old_phone` is not an "
                               "action HA has: it is not in actions.txt")
    assert "mobile_app_new_phone" not in lines[0]  # no name from the list is suggested or printed
    assert 'raises "Action notify.mobile_app_old_phone not found"' in lines[0]
    assert "even with `continue_on_error: true`" in lines[0] and "uses an unknown action" in lines[0]


@pytest.mark.parametrize("name", [
    "light.turn_on", "LIGHT.Turn_On", "notify.persistent_notification", '"{{ x }}"', "!input what", "turn_on",
    "notify.mobile-app", "python_script.anything_in_the_folder",
])
def test_quiet_names(repo, capsys, name):
    repo("python_script:\n" + calls(name))
    assert run(capsys)[:2] == (0, [])


CREATED = """
script:
  morning:
    sequence: []
rest_command:
  Ping_it: {url: "http://x"}
shell_command:
  beep: beep
notify:
  - platform: group
    name: Family Phones
    services: []
  - platform: rest
    resource: http://x
  - platform: smtp
    name: Ann's Mail
  - platform: group
    name: Küche
    services: []
tts:
  - platform: voicerss
  - platform: voicerss
    service_name: speak_it
command_line:
  - notify:
      name: Door Bell
      command: cat
  - notify: {command: cat}
aws:
  notify:
    - {service: lambda, name: Aws Pager, region_name: us-east-1}
"""


@pytest.mark.parametrize("name", [
    "script.morning", "rest_command.ping_it", "rest_command.Ping_It", "shell_command.beep", "notify.family_phones",
    "notify.notify", "notify.rest_bob", "notify.ann_s_mail", "notify.ann_s_mail_home", "notify.kuche",
    "tts.voicerss_say", "tts.speak_it", "notify.door_bell", "notify.aws_pager",
])
def test_quiet_for_what_the_config_creates(repo, capsys, name):
    repo(CREATED + calls(name))
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("name", [
    "script.evening", "rest_command.pong", "shell_command.boop", "notify.family_phone", "notify.family_phones_jane",
    "notify.kueche", "tts.speek_it", "notify.door_bells", "notify.aws_pagers",
])
def test_a_near_miss_of_what_the_config_creates_is_reported(repo, capsys, name):
    root = repo(CREATED + calls(name))  # the list has each domain, so the domain is not what quiets it
    (root / "actions.txt").write_text(ACTIONS + "rest_command.reload\nshell_command.x\ntts.speak\n")
    code, lines, _ = run(capsys)
    assert (code, reported(lines)) == (1, [name])


@pytest.mark.parametrize("config, name", [
    ("rest_command: {ping: {url: x}}\n", "rest_command.pong"),  # the list is older than the integration
    ("sensor:\n  - platform: history_stats\n", "history_stats.reload"),
    ("mqtt:\n  - valve: []\n", "valve.open_valve"),
    ("template:\n  - fan: []\n", "fan.turn_on"),
    ("rest_command old: !include gone.yaml\n", "rest_command.pong"),
    ("script: !include scripts.yaml\n", "script.morning"),
    ("notify: !include gone.yaml\n", "notify.anything"),
    ("notify:\n  - !include gone.yaml\n", "notify.anything"),
    ("notify:\n  - platform: group\n    name: !secret who\n", "notify.anything"),
    ("notify:\n  - platform: group\n    name: Кухня\n", "notify.kukhnia"),
    ("homeassistant:\n  packages: !include gone.yaml\n", "script.morning"),
    ("homeassistant: !include gone.yaml\n", "script.morning"),
    ("homeassistant:\n  packages:\n    a: !include gone.yaml\n", "notify.anything"),
    ("command_line:\n  - notify: {command: cat, name: !secret who}\n", "notify.anything"),
    ("command_line:\n  - notify: !include gone.yaml\n", "notify.anything"),
    ("aws:\n  notify: !include gone.yaml\n", "notify.anything"),
    ("command_line: !include gone.yaml\n", "notify.anything"),
    ("command_line:\n  - !include gone.yaml\n", "notify.anything"),
    ("aws: !include gone.yaml\n", "notify.anything"),
    ("keba:\n  host: 1.2.3.4\n", "notify.notify"),
    ("ios:\n", "notify.notify"),
    ("notify_events:\n  token: x\n", "notify.notify"),
])
def test_quiet_when_it_cannot_be_known(repo, capsys, config, name):
    repo(config + calls(name))
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("name, config", [
    ("notify.notify", "input_boolean:\n  notify: {icon: x}\n"),
    ("notify.anything", "input_boolean:\n  notify: {name: '{{ x }}'}\n"),
])
def test_an_entry_that_is_only_keyed_notify_hides_nothing(repo, capsys, name, config):
    repo(config + calls(name))
    assert reported(run(capsys)[1]) == [name]


@pytest.mark.parametrize("name", ["zwave.set_value", "light.turn_of", "script.morning", "notify.notify"])
def test_reported_without_anything_in_the_config_creating_it(repo, capsys, name):
    repo(calls(name))
    assert reported(run(capsys)[1]) == [name]


def test_a_script_is_reported_though_the_list_has_no_script_at_all(repo, capsys):
    root = repo("script:\n  morning:\n    sequence: []\n" + calls("script.evening"))
    (root / "actions.txt").write_text("light.turn_on\n")
    assert reported(run(capsys)[1]) == ["script.evening"]


@pytest.mark.parametrize("domain, files", [
    ("pyscript", {}), ("pyscript", {"custom_components__pyscript__manifest_DOT_json": "{}"}), ("python_script", {}),
])
def test_actions_that_are_files_pass_though_the_list_has_the_domain(repo, capsys, domain, files):
    config = "" if files else f"{domain}:\n"
    root = repo(config + calls(f"{domain}.newer_than_the_list"), **files)
    (root / "actions.txt").write_text(f"{domain}.reload\n")
    assert run(capsys)[:2] == (0, [])


def test_a_custom_integration_in_the_config_folder(repo, capsys):
    root = repo(calls("mine.do_it"), custom_components__mine__manifest_DOT_json="{}")
    assert run(capsys)[:2] == (0, [])
    (root / "actions.txt").write_text("mine.other\n")  # once the list has the domain, the list decides
    assert reported(run(capsys)[1]) == ["mine.do_it"]


STEPS = """
automation:
  - id: a
    triggers: []
    actions:
      - choose:
          - conditions: []
            sequence:
              - action: notify.one
        default:
          - action: notify.two
      - if: "{{ true }}"
        then:
          - action: notify.three
        else:
          - action: notify.four
      - repeat:
          count: 1
          sequence:
            - action: notify.five
      - parallel:
          - action: notify.six
          - sequence:
              - action: notify.seven
      - sequence:
          - action: notify.eight
"""


def test_every_nesting_is_read_and_a_disabled_block_is_not(repo, capsys):
    repo(STEPS)
    assert len(run(capsys)[1]) == 8
    blocks = re.findall(r"(?m)^      - (?=(?:choose|if|repeat|parallel|sequence):)", STEPS)
    assert len(blocks) == 5
    repo(re.sub(r"(?m)^      - (?=(?:choose|if|repeat|parallel|sequence):)", "      - enabled: false\n        ", STEPS))
    assert run(capsys)[:2] == (0, [])


def step(enabled: str) -> str:
    return f"automation:\n  - id: a\n    triggers: []\n    actions:\n      - enabled: {enabled}\n        action: notify.gone\n"


@pytest.mark.parametrize("enabled", ["false", '"off"', "0", "No"])
def test_a_step_that_never_runs(repo, capsys, enabled):
    repo(step(enabled))
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("enabled", ["true", '"{{ x }}"', '"{{ false }}"', "!input on_off"])
def test_a_step_that_may_run(repo, capsys, enabled):
    repo(step(enabled))
    assert reported(run(capsys)[1]) == ["notify.gone"]


def test_template_entities_universal_commands_intents_and_scripts(repo, capsys):
    repo("""
    script:
      s:
        sequence:
          - action: notify.in_script
    template:
      - switch:
          - name: t
            state: "on"
            turn_on:
              action: notify.one_step
            turn_off:
              - action: notify.in_list
            attributes:
              service: not.an_action
      - triggers: []
        actions:
          - action: notify.block
        sensor: []
    media_player:
      - platform: universal
        name: u
        commands:
          turn_on:
            action: notify.universal
    intent_script:
      Hi:
        action:
          - action: notify.intent
    """)
    assert sorted(reported(run(capsys)[1])) == ["notify.block", "notify.in_list", "notify.in_script", "notify.intent",
                                                "notify.one_step", "notify.universal"]


def test_an_alert_notifier(repo, capsys):
    repo("alert:\n  a:\n    entity_id: sensor.x\n    notifiers: [persistent_notification, gone]\n")
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1
    assert 'HA logs "Failed to call notify.gone, retrying at next notification interval"' in lines[0]


BLUEPRINT = """
blueprint:
  name: b
  domain: automation
triggers: []
actions:
  - action: notify.gone
  - action: zha.issue_zigbee_cluster_command
  - action: !input what
"""


def test_a_blueprint_reports_only_domains_the_list_has(repo, capsys):
    repo("automation: []\n", blueprints__automation__me__b_DOT_yaml=BLUEPRINT)
    assert reported(run(capsys)[1]) == ["notify.gone"]


def test_the_steps_given_to_a_blueprints_inputs(repo, capsys):
    repo("""
    automation:
      - id: a
        use_blueprint:
          path: me/b.yaml
          input:
            on_press:
              - action: notify.gone_from_input
              - choose: []
                default:
                  - action: notify.nested_in_input
            one:
              action: notify.one_from_input
            buttons:
              - action: OPEN.DOOR
                title: Open
            message: {action: notify.x, extra: 1}
    script:
      s:
        use_blueprint:
          path: me/s.yaml
          input:
            after:
              - service: notify.from_script_input
    """)
    assert sorted(reported(run(capsys)[1])) == ["notify.from_script_input", "notify.gone_from_input",
                                                "notify.nested_in_input", "notify.one_from_input"]


def test_a_dashboard_tap_action(repo, capsys):
    repo("automation: []\n", **{"ui-lovelace_DOT_yaml": """
    views:
      - cards:
          - type: button
            tap_action: {action: perform-action, perform_action: notify.tapped}
          - type: button
            tap_action: {action: call-service, service: notify.held}
          - type: button
            tap_action: {action: toggle}
          - type: button
            tap_action: {action: fire-dom-event, service: notify.no}
          - type: custom:x
            tap_action: {action: perform-action, perform_action: "[[[ return 'a.b' ]]]"}
          - type: custom:x
            tap_action: {action: perform-action, perform_action: "script.[[name]]"}
    """})
    code, lines, _ = run(capsys)
    assert reported(lines) == ["notify.tapped", "notify.held"]
    assert 'HA refuses the tap with "Action notify.tapped not found"' in lines[0]


def test_an_opt_out_and_a_severity(repo, capsys):
    root = repo("automation:\n  - id: a\n    triggers: []\n    actions:\n      # hass-lint: ignore[R303] on the new HA\n"
                "      - action: notify.soon\n      - action: notify.now\n")
    assert reported(run(capsys)[1]) == ["notify.now"]
    (root / "hass-lint.toml").write_text('actions = "actions.txt"\nselect = ["R303"]\n[severity]\nR303 = "warning"\n')
    assert run(capsys)[0] == 0


def test_the_flag_overrides_the_config_and_a_crlf_file_with_a_bom_reads_the_same(repo, capsys):
    root = repo(calls("light.turn_on", "light.other"))
    (root / "other.txt").write_bytes(b"\xef\xbb\xbflight.turn_on\r\nLight.Other\r\n")
    assert run(capsys, "--actions", "other.txt")[:2] == (0, [])


@pytest.mark.parametrize("content, message", [
    (None, "actions file not found"),
    (b"\xff\xfe\x00", "the actions file is not UTF-8 text"),
    (b"<html>401</html>\n", "other.txt:1: expected `<domain>.<action>`"),
    (b"light.turn_on\nturn_on\n", "other.txt:2: expected"),
    (b'[{"domain": "light"}]\n', "other.txt:1: expected"),
])
def test_a_bad_actions_file_is_exit_2(repo, capsys, content, message):
    root = repo(calls("light.turn_on"))
    if content is not None:
        (root / "other.txt").write_bytes(content)
    code, lines, err = run(capsys, "--actions", "other.txt")
    assert (code, lines) == (2, []) and message in err


@pytest.mark.parametrize("content", ["", "# nothing came back\n\n"])
def test_a_file_with_no_actions_is_said_and_does_not_fail_the_run(repo, capsys, content):
    root = repo(calls("notify.gone"))
    (root / "actions.txt").write_text(content)
    code, lines, err = run(capsys)
    assert (code, lines) == (0, []) and "actions.txt holds no actions, so R303 unknown-action checked nothing" in err


def test_without_the_file_the_rule_is_off_and_says_so_only_beside_an_inventory(repo, capsys):
    root = repo(calls("notify.gone"))
    (root / "hass-lint.toml").write_text('select = ["R303", "R301"]\n')
    assert "R303" not in run(capsys)[2]
    (root / "entities.txt").write_text("")
    code, lines, err = run(capsys, "--inventory", "entities.txt")
    assert (code, lines) == (0, []) and err.count("R303 unknown-action did not run") == 1
