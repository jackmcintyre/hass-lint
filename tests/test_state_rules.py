"""R302 impossible-state (#35): literal states checked against the options file."""

from __future__ import annotations

import textwrap

import pytest

from hass_lint.cli import main

OPTIONS = """# sensors
sensor.dryer Idle
sensor.dryer Drying
sensor.dryer Finished
sensor.dryer End of load
sensor.dryer Load #2
select.cycle eco
select.cycle quick
input_select.pick first
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "options.txt").write_text(OPTIONS)
    (tmp_path / "hass-lint.toml").write_text('paths = ["a.yaml"]\noptions = "options.txt"\nselect = ["R302"]\n')
    monkeypatch.chdir(tmp_path)

    def write(body):
        (tmp_path / "a.yaml").write_text(textwrap.dedent(body).lstrip())
        return tmp_path

    return write


def run(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


def condition(entity: str, state: str, extra: str = "") -> str:
    return (f"automation:\n  - id: a\n    triggers: []\n    conditions:\n      - condition: state\n"
            f"        entity_id: {entity}\n        state: {state}\n{extra}    actions: []\n")


def templated(template: str) -> str:
    return f"automation:\n  - id: a\n    triggers: []\n    conditions:\n      - >-\n        {template}\n    actions: []\n"


def reported(lines):
    return [line.split(" is not a state")[0].split("impossible-state ")[1] for line in lines]


def test_message_names_the_value_the_entity_the_options_and_the_nearest(repo, capsys):
    repo(condition("sensor.dryer", "finished"))
    code, lines, _ = run(capsys)
    assert code == 1
    assert lines[0].startswith("a.yaml:7:16 R302 impossible-state `finished` is not a state `sensor.dryer` can have: ")
    assert "`Idle`, `Drying`, `Finished`, `End of load`, `Load #2`" in lines[0]
    assert "Did you mean `Finished`?" in lines[0]


def test_a_long_option_list_is_capped(repo, capsys):
    root = repo(condition("sensor.dryer", "Nope"))
    (root / "options.txt").write_text("".join(f"sensor.dryer mode {n}\n" for n in range(20)))
    _, lines, _ = run(capsys)
    assert "`mode 7` and 12 more" in lines[0] and "`mode 8`" not in lines[0]


@pytest.mark.parametrize("state", ["Finished", "End of load", '"Load #2"', "unknown", "unavailable", "input_select.helper",
                                   '"{{ states(x) }}"', "!input wanted", "true", "[unknown, none]"])
def test_quiet_values(repo, capsys, state):
    repo(condition("sensor.dryer", state))
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("entity", ['"{{ who }}"', "!input who", "sensor.other", "[sensor.dryer, sensor.other]",
                                    "0123456789abcdef0123456789abcdef"])
def test_quiet_entities(repo, capsys, entity):
    repo(condition(entity, "Running"))
    assert run(capsys)[:2] == (0, [])


def test_none_alone_is_reported(repo, capsys):
    repo(condition("sensor.dryer", '"none"'))
    assert reported(run(capsys)[1]) == ["`none`"]


def test_quiet_for_an_attribute_and_for_a_disabled_condition(repo, capsys):
    repo(condition("sensor.dryer", "Running", "        attribute: phase\n"))
    assert run(capsys)[:2] == (0, [])
    repo(condition("sensor.dryer", "Running", "        enabled: false\n"))
    assert run(capsys)[:2] == (0, [])


def test_quiet_for_an_entity_the_config_declares(repo, capsys):
    declared = "input_select:\n  pick:\n    options: [first, second]\n"
    repo(declared + condition("input_select.pick", "second"))
    assert run(capsys)[:2] == (0, [])


def set_options(how: str) -> str:
    return condition("input_select.pick", "second") + (
        "script:\n  fill:\n    sequence:\n      - action: input_select.set_options\n" + textwrap.indent(how, " " * 8))


@pytest.mark.parametrize("how", [
    "target:\n  entity_id: input_select.pick\ndata:\n  options: [second]\n",
    "data:\n  entity_id: input_select.pick\n  options: [second]\n",
    "entity_id: input_select.pick\ndata:\n  options: [second]\n",
    "target:\n  entity_id: '{{ who }}'\ndata:\n  options: [second]\n",
    "target:\n  label_id: menus\ndata:\n  options: [second]\n",
    "data: \"{{ payload }}\"\n",
])
def test_quiet_for_options_the_config_rewrites(repo, capsys, how):
    repo(set_options(how))
    assert run(capsys)[:2] == (0, [])


def test_set_options_on_another_entity_changes_nothing(repo, capsys):
    repo(set_options("target:\n  entity_id: input_select.other\ndata:\n  options: [second]\n"))
    assert reported(run(capsys)[1]) == ["`second`"]


@pytest.mark.parametrize("template, values", [
    ("{{ is_state('sensor.dryer', 'Running') }}", ["`Running`"]),
    ("{{ is_state('sensor.dryer', ['Drying', 'Spin', 'Wash']) }}", ["`Spin`", "`Wash`"]),
    ("{% if states('sensor.dryer') == 'Spin' %}true{% endif %}", ["`Spin`"]),
    ("{{- 'Spin' != states.sensor.dryer.state -}}", ["`Spin`"]),
    ("{{ x and states('sensor.dryer') not in ['Spin'] }}", ["`Spin`"]),
    ("{% set busy = (states('sensor.dryer') == 'Spin') %}", ["`Spin`"]),
    ("{{ iif(states('sensor.dryer') == 'Spin', 1, 0) }}", ["`Spin`"]),
    ("{{ states('sensor.dryer') == 'Finished' or states('select.cycle') == 'eco' }}", []),
    ("{{ states('sensor.dryer') | lower == 'spin' }}", []),
    ("{{ states('sensor.dryer') == 'Spin' ~ x }}", []),
    ("{{ states('sensor.dryer') == 'Spin' | title }}", []),
    ("{{ x ~ states('sensor.dryer') == 'Spin' }}", []),
    ("{{ 'Spin' == states('sensor.dryer') | lower }}", []),
    ("{{ 'Spin' in states('sensor.dryer') }}", []),
    ("{{ states('sensor.dryer') in ['Spin', other] }}", []),
    ("{{ is_state(who, 'Spin') }}", []),
    ("{{ is_state('sensor.dryer', 'Sp' ~ 'in') }}", []),
    ("{{ \"is_state('sensor.dryer', 'Spin')\" }}", []),
    ("{{ 'a' ~ \" 'Spin' == states('sensor.dryer')\" }}", []),
    ("{# is_state('sensor.dryer', 'Spin') #}{{ true }}", []),
    ("{% raw %}{{ is_state('sensor.dryer', 'Spin') }}{% endraw %}", []),
])
def test_templates(repo, capsys, template, values):
    repo(templated(template))
    assert reported(run(capsys)[1]) == values


def test_a_finding_in_a_block_scalar_points_at_the_string(repo, capsys):
    repo(templated("{% set a = 1 %}\n        {{ is_state('sensor.dryer', 'Spin') }}").replace(">-", "|-"))
    assert run(capsys)[1][0].startswith("a.yaml:7:37 R302 ")


@pytest.mark.parametrize("body", [
    condition("sensor.dryer", "Running").replace("        state:", "        # hass-lint: ignore[R302] old firmware\n        state:"),
    templated("{# hass-lint: ignore[R302] old firmware #}\n        {{ is_state('sensor.dryer', 'Spin') }}").replace(">-", "|-"),
])
def test_opt_outs(repo, capsys, body):
    repo(body)
    assert run(capsys)[:2] == (0, [])


def test_severity_can_be_lowered(repo, capsys):
    root = repo(condition("sensor.dryer", "Running"))
    toml = root / "hass-lint.toml"
    toml.write_text(toml.read_text() + '[severity]\nR302 = "warning"\n')
    code, lines, _ = run(capsys)
    assert code == 0 and " R302 impossible-state warning: " in lines[0]


def test_the_flag_overrides_the_config_and_a_crlf_file_with_a_bom_reads_the_same(repo, capsys):
    root = repo(condition("sensor.dryer", "[End of load, Running]"))
    (root / "other.txt").write_bytes(b"\xef\xbb\xbfSensor.Dryer End of load\r\nsensor.dryer Running\r\n")
    assert run(capsys, "--options", "other.txt")[:2] == (0, [])
    assert reported(run(capsys)[1]) == ["`Running`"]


@pytest.mark.parametrize("content, message", [
    (b"sensor.dryer\n", "other.txt:1: expected"),
    (b"# fine\nsensor.dryer \n", "other.txt:2: expected"),
    (b"Finished\n", "other.txt:1: expected"),
    (b"\xff\xfe\n", "not UTF-8"),
    (None, "options file not found"),
])
def test_a_bad_options_file_is_exit_2(repo, capsys, content, message):
    root = repo(condition("sensor.dryer", "Finished"))
    if content is not None:
        (root / "other.txt").write_bytes(content)
    code, lines, err = run(capsys, "--options", "other.txt")
    assert code == 2 and not lines and message in err


def test_without_the_file_the_rule_is_off_and_says_so_only_beside_an_inventory(repo, capsys):
    root = repo(condition("sensor.dryer", "Running"))
    (root / "hass-lint.toml").write_text('paths = ["a.yaml"]\n')
    (root / "entities.txt").write_text("sensor.dryer\n")
    code, lines, err = run(capsys)
    assert (code, lines) == (0, []) and "R302" not in err
    code, lines, err = run(capsys, "--inventory", "entities.txt")
    assert (code, lines) == (0, []) and err.count("R302 impossible-state did not run") == 1
    (root / "hass-lint.toml").write_text('paths = ["a.yaml"]\nignore = ["R302"]\n')
    assert "R302" not in run(capsys, "--inventory", "entities.txt")[2]


# --- the review of #36 -------------------------------------------------------

SPLIT = "{{ is_state('sensor.dryer', 'End of\n        load') }}"


@pytest.mark.parametrize("scalar", [
    ">-\n        " + SPLIT,
    ">-\n        {{ states('sensor.dryer') == 'End of\n        load' }}",
    ">-\n        {{ states('sensor.dryer') in ['Finished',\n        'End of\n        load'] }}",
    '"' + SPLIT + '"',
    "'{{ is_state(''sensor.dryer'', ''End of\n        load'') }}'",
    "x {{ is_state('sensor.dryer', 'End of\n        load') }}",
    '"{{ is_state(\'sensor.dryer\', \'End of \\\n        load\') }}"',
    '"{{ is_state(\'sensor.dryer\', \'End of\\\n        \\ load\') }}"',
    '"{{ is_state(\'sensor.dryer\', \'Fin\\\n        ished\') }}"',
])
def test_a_literal_split_over_a_line_is_folded_as_yaml_folds_it(repo, capsys, scalar):
    repo(f"automation:\n  - id: a\n    triggers: []\n    conditions:\n      - {scalar}\n    actions: []\n")
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("scalar, value, at", [
    ("|-\n        " + SPLIT, "End of\\nload", "6:37"),
    (">-\n        {{ is_state('sensor.dryer', 'End of\n\n        load') }}", "End of\\nload", "6:37"),
    ('"{{ is_state(\'sensor.dryer\', \'End of\\nload\') }}"', "End of\\nload", "5:38"),
    (">-\n        {{ is_state('sensor.dryer', 'End of\n        lode') }}", "End of lode", "6:37"),
])
def test_a_line_break_that_yaml_keeps_is_reported_on_one_line(repo, capsys, scalar, value, at):
    repo(f"automation:\n  - id: a\n    triggers: []\n    conditions:\n      - {scalar}\n    actions: []\n")
    _, lines, _ = run(capsys)
    assert len(lines) == 1 and reported(lines) == [f"`{value}`"] and lines[0].startswith(f"a.yaml:{at} ")


def test_a_state_from_a_literal_block_with_a_newline_stays_on_one_line(repo, capsys):
    repo(condition("sensor.dryer", "|\n          Finished"))
    _, lines, _ = run(capsys)
    assert len(lines) == 1 and reported(lines) == ["`Finished\\n`"]


@pytest.mark.parametrize("declared, entity", [
    ("utility_meter:\n  Tariff_meter:\n    source: sensor.e\n    tariffs: [peak, shoulder]\n", "select.tariff_meter"),
    ("utility_meter extra:\n  tariff_meter:\n    name: Something else\n    source: sensor.e\n    tariffs: [peak]\n",
     "select.tariff_meter"),
    ("mqtt:\n  - select:\n      name: Wash mode\n      command_topic: x\n      options: [a, b]\n", "select.wash_mode"),
    ("mqtt:\n  select:\n    - name: Wash mode\n      command_topic: x\n      options: [a, b]\n", "select.wash_mode"),
    ("mqtt:\n  - sensor:\n      - name: Wash mode\n        state_topic: x\n", "sensor.wash_mode"),
    ("mqtt extra:\n  - select:\n      name: Other\n      default_entity_id: sensor.wash_mode\n      command_topic: x\n",
     "select.wash_mode"),
    ("mqtt:\n  - select:\n      name: Mode\n      unique_id: u1\n      device: {identifiers: [w], name: Washer}\n"
     "      command_topic: x\n",
     "select.washer_mode"),
    ("mqtt:\n  - select:\n      name: null\n      unique_id: u1\n      device: {identifiers: [w], name: Washer}\n"
     "      command_topic: x\n",
     "select.washer"),
    ("mqtt:\n  - select:\n      name: Wash mode\n      device: {identifiers: [w], name: Washer}\n      command_topic: x\n",
     "select.wash_mode"),
    ("mqtt:\n  - select:\n      command_topic: x\n", "select.mqtt_select"),
    ("mqtt:\n  - select:\n      name: null\n      unique_id: abc 1\n      command_topic: x\n", "select.mqtt_abc_1"),
    ("knx:\n  select:\n    - name: Wash mode\n      address: 1/1/1\n", "select.wash_mode"),
    ("knx:\n  select:\n    - default_entity_id: select.wash_mode\n      address: 1/1/1\n", "select.wash_mode"),
])
def test_quiet_for_a_select_or_sensor_the_config_declares(repo, capsys, declared, entity):
    root = repo(declared + condition(entity, "shoulder"))
    (root / "options.txt").write_text(f"{entity} a\n")
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("declared, entity", [
    ("utility_meter:\n  tariff_meter:\n    source: sensor.e\n", "select.tariff_meter"),
    ("mqtt:\n  - sensor:\n      name: Wash mode\n      state_topic: x\n", "select.wash_mode"),
    ("mqtt:\n  - select:\n      name: Wash mode\n      unique_id: u1\n      device: {identifiers: [w], name: Washer}\n"
     "      command_topic: x\n", "select.wash_mode"),
])
def test_a_declaration_of_another_entity_changes_nothing(repo, capsys, declared, entity):
    root = repo(declared + condition(entity, "shoulder"))
    (root / "options.txt").write_text(f"{entity} a\n")
    assert reported(run(capsys)[1]) == ["`shoulder`"]


def test_r301_still_checks_what_only_r302_counts_as_declared(repo, capsys):
    root = repo("mqtt:\n  - select:\n      name: Wash mode\n      command_topic: x\n" + condition("select.wash_mode", "b"))
    (root / "entities.txt").write_text("sensor.other\n")
    (root / "hass-lint.toml").write_text('paths = ["a.yaml"]\nselect = ["R"]\n')
    _, lines, _ = run(capsys, "--inventory", "entities.txt", "--options", "options.txt")
    assert [line.split()[1] for line in lines] == ["R301"]


@pytest.mark.parametrize("content", [
    "sensor.dryer: Idle\n",
    "sensor.dryer\tEnd of load\n",
    "sensor.dryer\tFinished\n",
    '{"message": "401. Unauthorized"}\n',
    "<p class=a.b> x\n",
])
def test_a_line_that_does_not_start_with_an_entity_id_is_exit_2(repo, capsys, content):
    root = repo(condition("sensor.dryer", "Finished"))
    (root / "other.txt").write_text("# a comment\n" + content)
    code, lines, err = run(capsys, "--options", "other.txt")
    assert code == 2 and not lines and "other.txt:2: expected" in err


@pytest.mark.parametrize("content", ["", "# nothing was exported\n\n"])
def test_a_file_with_no_options_is_said_and_does_not_fail_the_run(repo, capsys, content):
    root = repo(condition("sensor.dryer", "Running"))
    (root / "options.txt").write_text(content)
    code, lines, err = run(capsys)
    assert (code, lines) == (0, []) and "options.txt holds no options, so R302 impossible-state checked nothing" in err


@pytest.mark.parametrize("setting", ['ignore = ["R302"]', 'select = ["T"]'])
def test_an_empty_options_file_is_not_mentioned_when_r302_is_off(repo, capsys, setting):
    root = repo(condition("sensor.dryer", "Running"))
    (root / "options.txt").write_text("")
    (root / "hass-lint.toml").write_text(f'paths = ["a.yaml"]\noptions = "options.txt"\n{setting}\n')
    code, lines, err = run(capsys)
    assert (code, lines) == (0, []) and "R302" not in err


def test_an_entity_id_split_over_a_line_is_reported_at_the_start_of_the_string(repo, capsys):
    # The id is not in the written text to find, so the literal has no position of its own.
    repo('automation:\n  - id: a\n    triggers: []\n    conditions:\n'
         '      - "{{ is_state(\'sensor.\\\n        dryer\', \'Spin\') }}"\n    actions: []\n')
    _, lines, _ = run(capsys)
    assert reported(lines) == ["`Spin`"] and lines[0].startswith("a.yaml:5:9 ")


def test_one_templated_entity_beside_a_literal_one_quiets_the_test(repo, capsys):
    repo(condition("[sensor.dryer, '{{ x }}']", "Running"))
    assert run(capsys)[:2] == (0, [])


@pytest.mark.parametrize("template", [
    "{{ f('a', ' == states(\\\"sensor.dryer\\\")') }}",
    "{{ f('a', ' == states(\"sensor.dryer\")') }}",
])
def test_a_comparison_written_after_a_strings_closing_quote_is_not_read(repo, capsys, template):
    repo(templated(template))
    assert run(capsys)[:2] == (0, [])
