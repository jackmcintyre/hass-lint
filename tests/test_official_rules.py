"""K201 mixed-keys, K202 legacy-keys, D101-D104 deprecations, and select/ignore."""

from __future__ import annotations

import re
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
                set_temperature: []
        """
    )
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["D102"] * 3
    assert "move `device_class` out of `attributes:`" in lines[0] and "2027.6.0" in lines[0]
    assert "rename `condition_template:` to `condition:`" in lines[1]
    assert "rename `temperature:` to `temperature_kelvin:`" in lines[2] and "kelvin, not mireds" in lines[2]


# --- D104: the expected values are the repairs Home Assistant 2026.12.0 raised for each shape -------

ACTIONS = {"light": "turn_on: []\n        turn_off: []", "cover": "open_cover: []\n        close_cover: []",
           "fan": "turn_on: []\n        turn_off: []", "vacuum": "start: []"}


def one_entity(domain, *options):
    body = "".join(f"        {line}\n" for line in options)
    return f"template:\n  - {domain}:\n      - name: E\n        {ACTIONS[domain]}\n{body}"


def d104(pkg, capsys, text):
    pkg(text, toml='paths = ["packages"]\nselect = ["D104"]\n')
    code, lines, _ = run(capsys)
    assert code == (1 if lines else 0)
    return lines


@pytest.mark.parametrize("domain, option, action", [
    ("light", "hs", "set_hs"), ("light", "level", "set_level"), ("light", "rgb", "set_rgb"),
    ("light", "rgbw", "set_rgbw"), ("light", "rgbww", "set_rgbww"), ("light", "temperature", "set_temperature"),
    ("light", "temperature_kelvin", "set_temperature"), ("light", "xy", "set_xy"),
    ("cover", "tilt", "set_cover_tilt_position"),
])
def test_d104_an_option_needs_its_action(pkg, capsys, domain, option, action):
    lines = d104(pkg, capsys, one_entity(domain, f'{option}: "{{{{ 1 }}}}"'))
    assert len(lines) == 1 and f"`{option}:` needs a `{action}:` action" in lines[0]
    assert "stops working in HA 2027.6.0" in lines[0] and lines[0].startswith("packages/a.yaml:6:")
    assert d104(pkg, capsys, one_entity(domain, f'{option}: "{{{{ 1 }}}}"', f"{action}: []")) == []
    assert d104(pkg, capsys, one_entity(domain, f"{action}: []")) == []


def test_d104_one_finding_per_light_names_every_option(pkg, capsys):
    lines = d104(pkg, capsys, one_entity("light", "level: 100", "hs: '{{ 1 }}'", "set_rgb: []"))
    assert len(lines) == 1
    assert "`level:` needs a `set_level:` action, `hs:` needs a `set_hs:` action" in lines[0]


# (option, list, action) written -> (named by core, missing), None when core raises nothing
GROUP = [
    ((0, 0, 0), None, None), ((0, 0, 1), "a", "l"), ((0, 1, 0), "l", "a"), ((0, 1, 1), None, None),
    ((1, 0, 0), "o", "la"), ((1, 0, 1), "oa", "l"), ((1, 1, 0), "ol", "a"), ((1, 1, 1), None, None),
]


@pytest.mark.parametrize("domain, option, plural, action", [
    ("fan", "preset_mode", "preset_modes", "set_preset_mode"), ("vacuum", "fan_speed", "fan_speeds", "set_fan_speed"),
])
@pytest.mark.parametrize("written, named, missing", GROUP)
def test_d104_option_groups(pkg, capsys, domain, option, plural, action, written, named, missing):
    keys = {"o": option, "l": plural, "a": action}
    values = {"o": "'{{ 1 }}'", "l": "[a, b]", "a": "[]"}
    lines = d104(pkg, capsys, one_entity(domain, *(f"{keys[k]}: {values[k]}" for k, on in zip("ola", written) if on)))
    if named is None:
        assert lines == []
        return
    text = lines[0].split(" D104 incomplete-template-options ")[1].split(";")[0]
    before, after = text.split(" set without ")
    assert len(lines) == 1
    assert sorted(re.findall(r"`(\w+):`", before)) == sorted(keys[k] for k in named)
    assert sorted(re.findall(r"`(\w+):`", after)) == sorted(keys[k] for k in missing)


@pytest.mark.parametrize("empty", ["[]", "", "null", "~"])
def test_d104_an_empty_list_is_not_set(pkg, capsys, empty):
    assert d104(pkg, capsys, one_entity("fan", f"preset_modes: {empty}")) == []
    lines = d104(pkg, capsys, one_entity("fan", "preset_mode: '{{ 1 }}'", f"preset_modes: {empty}", "set_preset_mode: []"))
    assert len(lines) == 1 and "set without `preset_modes:`" in lines[0]
    assert "an empty `preset_modes:` counts as not set" in lines[0]


@pytest.mark.parametrize("value", ["''", "['']", "{}", "eco", "0", "false", "'{{ [] }}'"])
def test_d104_any_other_value_is_a_list_that_is_set(pkg, capsys, value):
    assert d104(pkg, capsys, one_entity("vacuum", f"fan_speeds: {value}", "set_fan_speed: []")) == []
    assert len(d104(pkg, capsys, one_entity("vacuum", f"fan_speeds: {value}"))) == 1


def test_d104_light_temperature_agrees_with_d102(pkg, capsys):
    pkg(one_entity("light", "temperature: '{{ 300 }}'"))
    code, lines, _ = run(capsys)
    assert code == 1 and codes(lines) == ["D102", "D104"]
    assert "rename `temperature:` to `temperature_kelvin:`" in lines[0]
    assert "still needed once it is renamed to `temperature_kelvin:`" in lines[1]


def test_d104_reads_only_template_entities_and_can_be_ignored(pkg, capsys):
    legacy = ("light:\n  - platform: template\n    lights:\n      lamp:\n        level_template: '{{ 1 }}'\n"
              "        turn_on: []\n        turn_off: []\n")
    assert d104(pkg, capsys, legacy) == []  # HA no longer sets the legacy platform up at all
    assert d104(pkg, capsys, "template:\n  - sensor:\n      - name: S\n        level: 1\n        tilt: 1\n") == []
    ignored = one_entity("light", "level: 1  # hass-lint: ignore[D104] adding the action next")
    assert d104(pkg, capsys, ignored) == []


def blueprint(body, domain="template"):
    return f"blueprint:\n  name: B\n  domain: {domain}\n  input:\n    one: {{}}\n{body}"


LIGHT_BP = blueprint("light:\n  turn_on: []\n  turn_off: []\n  level: !input one\n")


def test_d104_template_blueprints_in_a_config_folder_and_on_their_own(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    folder = tmp_path / "blueprints" / "template" / "me"
    folder.mkdir(parents=True)
    # K203 and T102 would fire here if anything but D104 read a config folder's template blueprint
    (folder / "b.yaml").write_text(LIGHT_BP + "  name: a\n  name: \"{{ states('sensor.x') | float }}\"\n")
    (tmp_path / "hass-lint.toml").write_text('paths = ["."]\n')
    code, lines, err = run(capsys)
    assert code == 1 and codes(lines) == ["D104"], (lines, err)
    assert lines[0].startswith("blueprints/template/me/b.yaml:9:") and "`level:` needs a `set_level:`" in lines[0]
    assert "D104 alone reads the template ones" in err
    for arg in ("blueprints/template/me/b.yaml", "blueprints"):  # named, or in a folder that is not a config folder
        code, lines, err = run(capsys, arg)
        assert codes(lines).count("D104") == 1 and "by D104 as a template blueprint" in err, (arg, lines, err)


def test_d104_an_ignore_comment_in_a_config_folder_blueprint(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    (tmp_path / "blueprints" / "template").mkdir(parents=True)
    (tmp_path / "blueprints" / "template" / "b.yaml").write_text(
        LIGHT_BP.replace("level: !input one", "level: !input one  # hass-lint: ignore[D104] not used yet"))
    (tmp_path / "blueprints" / "template" / "broken.yaml").write_text("a: [\n")
    code, lines, err = run(capsys, ".")
    assert code == 0 and lines == [], (lines, err)
    assert "broken.yaml" in err and "D104 did not read it" in err


@pytest.mark.parametrize("options, named", [
    # `!input` may hold an empty list, so report only what HA reports either way
    (["preset_modes"], None),
    (["preset_mode", "preset_modes"], "`preset_mode:` is set without `set_preset_mode:`"),
    (["preset_modes", "set_preset_mode"], None),
    (["preset_mode", "preset_modes", "set_preset_mode"], None),
])
def test_d104_a_list_from_an_input(tmp_path, monkeypatch, capsys, options, named):
    monkeypatch.chdir(tmp_path)
    body = "fan:\n  turn_on: []\n  turn_off: []\n" + "".join(f"  {o}: !input one\n" for o in options)
    (tmp_path / "b.yaml").write_text(blueprint(body))
    code, lines, _ = run(capsys, "b.yaml")
    assert (lines == []) if named is None else (len(lines) == 1 and named in lines[0]), lines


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


def test_required_action_tables_are_generated_from_core():
    assert {t["domain"]: t["actions"] for t in dep.TEMPLATE_REQUIRED_ACTIONS}["cover"] == {
        "tilt": "set_cover_tilt_position"}
    assert [(g["domain"], g["options"], g["list_option"]) for g in dep.TEMPLATE_OPTION_GROUPS] == [
        ("fan", ("preset_mode", "preset_modes", "set_preset_mode"), "preset_modes"),
        ("vacuum", ("fan_speed", "fan_speeds", "set_fan_speed"), "fan_speeds")]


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
