"""configuration.yaml as the entry point and the !include family (plan E5).

Layouts follow HA's docs, /docs/configuration/splitting_configuration/ and
/docs/configuration/packages/ (home-assistant.io, read 14 Dec 2026), and the include
semantics of HA's loader (home-assistant-libs/annotatedyaml, loader.py).
"""

from __future__ import annotations

import textwrap

import pytest

from hass_lint.cli import main

SECRET = "hunter2-do-not-print"

T101_AUTOMATION = """- id: a
  triggers: []
  conditions:
    - condition: template
      value_template: "{{ is_state('light.living_room', 'on') }}"
  actions: []
"""


def as_package(body: str, indent: int = 2) -> str:
    return "automation:\n" + textwrap.indent(body, " " * indent)


def run(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


@pytest.fixture
def ha(tmp_path, monkeypatch):
    """A Home Assistant config folder with no hass-lint.toml: read from configuration.yaml."""
    monkeypatch.chdir(tmp_path)

    def write(name, body):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    return write


def test_entry_point_follows_include(ha, capsys):
    ha("configuration.yaml", "homeassistant:\n  name: Home\nautomation: !include automations.yaml\n")
    ha("automations.yaml", T101_AUTOMATION)
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1
    assert lines[0].startswith("automations.yaml:4:") and "T101" in lines[0]


def test_unreferenced_files_are_not_read(ha, capsys):
    ha("configuration.yaml", "default_config:\n")
    ha("old/automations.yaml", T101_AUTOMATION)
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


def test_config_folder_given_as_a_path(ha, capsys):
    ha("config/configuration.yaml", "automation: !include automations.yaml\n")
    ha("config/automations.yaml", T101_AUTOMATION)
    code, lines, _ = run(capsys, "config")
    assert code == 1 and lines[0].startswith("config/automations.yaml:4:")


def test_packages_include_dir_named(ha, capsys):
    # Docs: `packages: !include_dir_named packages`, subfolders allowed, filename = package name.
    ha("configuration.yaml", "homeassistant:\n  packages: !include_dir_named packages\n")
    ha("packages/lights/hall.yaml", as_package(T101_AUTOMATION))
    ha("packages/ignored.yml", as_package(T101_AUTOMATION))  # HA's dir includes read *.yaml only
    ha("packages/.hidden/x.yaml", as_package(T101_AUTOMATION))  # hidden folders are skipped
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("packages/lights/hall.yaml:5:")


def test_packages_include_dir_merge_named(ha, capsys):
    # Docs: with merge_named the package name is the top-level key inside the file.
    ha("configuration.yaml", "homeassistant:\n  packages: !include_dir_merge_named packages\n")
    ha(
        "packages/subsystem1/functionality1.yaml",
        "subsystem1_functionality1:\n" + textwrap.indent(as_package(T101_AUTOMATION), "  "),
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("packages/subsystem1/functionality1.yaml:6:")


def test_inline_and_included_packages(ha, capsys, tmp_path):
    # Docs: a package inline in configuration.yaml, and `pack_1: !include my_package.yaml`.
    (tmp_path / "hass-lint.toml").write_text(
        'paths = ["."]\n[routes."notify.mobile_app_*"]\nvia = "script.notify_everyone"\n'
    )
    ha(
        "configuration.yaml",
        textwrap.dedent(
            """\
            homeassistant:
              packages:
                inline:
                  script:
                    s:
                      sequence:
                        - action: notify.mobile_app_phone
                pack_1: !include my_package.yaml
            """
        ),
    )
    ha("my_package.yaml", as_package(T101_AUTOMATION))
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 2
    assert lines[0].startswith("configuration.yaml:7:") and "A201" in lines[0]
    assert lines[1].startswith("my_package.yaml:5:") and "T101" in lines[1]


def test_automation_include_dir_list(ha, capsys):
    # Docs: `automation: !include_dir_list automation/`: one automation per file.
    ha("configuration.yaml", "automation: !include_dir_list automation/\n")
    one = "\n".join(line[2:] for line in T101_AUTOMATION.splitlines()) + "\n"
    ha("automation/b.yaml", one)
    ha("automation/a.yaml", "")  # empty files are dropped
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("automation/b.yaml:4:")


def test_automation_include_dir_merge_list(ha, capsys):
    # Docs: `automation: !include_dir_merge_list automation/`: a list per file.
    ha("configuration.yaml", "automation manual: !include_dir_merge_list automation/\n")
    ha("automation/b.yaml", T101_AUTOMATION)
    ha("automation/a.yaml", "not_a_list: 1\n")  # files that hold no list are skipped
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("automation/b.yaml:4:")


def test_opt_out_in_an_included_file(ha, capsys):
    ha("configuration.yaml", "automation: !include automations.yaml\n")
    marked = T101_AUTOMATION.replace(
        "    - condition: template", "    # hass-lint: ignore[T101] fixture\n    - condition: template"
    )
    ha("automations.yaml", marked)
    code, lines, _ = run(capsys)
    assert code == 0 and lines == []


def test_include_never_reads_secrets_json_outside_or_missing(ha, capsys, tmp_path):
    (tmp_path / "secrets.yaml").write_text(f"api_key: [{SECRET}\n")  # malformed: fails if read
    ha("creds.json", f'{{"key": "{SECRET}"}}')
    (tmp_path.parent / "elsewhere.yaml").write_text(f"x: [{SECRET}\n")
    ha(
        "configuration.yaml",
        textwrap.dedent(
            """\
            a: !include secrets.yaml
            b: !include creds.json
            c: !include ../elsewhere.yaml
            d: !include not_committed.yaml
            e: !include_dir_named nowhere
            """
        ),
    )
    code, lines, err = run(capsys)
    assert code == 0 and lines == [] and SECRET not in err
    assert "secrets.yaml not read (a secrets file is never read)" in err
    assert "creds.json not read (not a YAML file)" in err
    assert "../elsewhere.yaml not read (outside the config folder)" in err
    assert "not_committed.yaml not read (not in this checkout)" in err


def test_include_dir_skips_secrets(ha, capsys):
    ha("configuration.yaml", "homeassistant:\n  packages: !include_dir_named packages\n")
    ha("packages/secrets.yaml", f"x: [{SECRET}\n")
    ha("packages/ok.yaml", "input_boolean:\n  a:\n")
    code, _, err = run(capsys)
    assert code == 0 and SECRET not in err


def test_include_loop_is_exit_2(ha, capsys):
    ha("configuration.yaml", "a: !include a.yaml\n")
    ha("a.yaml", "b: !include configuration.yaml\n")
    code, _, err = run(capsys)
    assert code == 2 and "include loop" in err


def test_parse_error_in_an_included_file_names_it(ha, capsys):
    ha("configuration.yaml", "automation: !include automations.yaml\n")
    ha("automations.yaml", f"- id: [{SECRET}\n")
    code, _, err = run(capsys)
    assert code == 2 and "automations.yaml:2: does not parse" in err and SECRET not in err


# What HA 2026.12.0's loader refuses (#30): each is a parse error at the line, never an internal error.
@pytest.mark.parametrize("text, line", [
    ("a: &x [*x]\n", 1),
    ("a: &x\n  b: *x\n", 1),
    ("a: &x\n  - &y\n    b: *x\n  - *y\n", 1),
    ("&x\na: *x\n", 1),
    ("a: &a\n  <<: {j: *a}\n", 1),
    (f"a:\n  b: 1\n  <<: {SECRET}\n", 3),
    (f"s: &s {SECRET}\na:\n  <<: *s\n", 1),
    (f"m: &m {{k: 1}}\na:\n  <<: [*m, {SECRET}]\n", 3),
    ("m: &m {k: 1}\na:\n  <<: [[*m]]\n", 3),
    ("a:\n  <<: !include other.yaml\n", 2),
    ("a:\n  <<: [!include other.yaml]\n", 2),
    ("a:\n  <<: !secret x\n", 2),
    ("a: 1\nb: 2026-13-45\n", 2),
    (f"a: !!int {SECRET}\n", 1),
])
def test_yaml_that_ha_refuses_is_a_parse_error_at_its_line(ha, capsys, text, line):
    ha("configuration.yaml", "x: !include bad.yaml\n")
    ha("bad.yaml", text)
    ha("other.yaml", "k: 1\n")
    code, lines, err = run(capsys)
    assert code == 2 and f"bad.yaml:{line}: does not parse" in err, err
    assert SECRET not in err and lines == []


def test_a_control_character_is_a_parse_error_that_names_the_file(ha, capsys):
    ha("configuration.yaml", "x: !include bad.yaml\n")
    ha("bad.yaml", f'a: "{SECRET}\x07"\n')
    code, lines, err = run(capsys)
    assert code == 2 and "bad.yaml: does not parse (ReaderError)" in err, err
    assert SECRET not in err and "internal error" not in err and lines == []


@pytest.mark.parametrize("text", [
    "m: &m [1, 2]\nn: *m\no: [*m, *m]\n",  # one list reached twice is not a cycle
    "m: &m {k: 1}\nn: &n\n  <<: *m\n  j: 2\no: *n\np: [*n, *m]\n",
    "a: &a\n  <<: *a\n  j: 1\n",  # HA loads a mapping that merges itself, and warns about `j` (K203)
])
def test_a_legal_alias_or_merge_still_loads(ha, capsys, text):
    ha("configuration.yaml", text)
    code, lines, err = run(capsys)
    assert code in (0, 1) and all(" K203 " in line for line in lines), err
    assert "does not parse" not in err and "internal error" not in err


def test_absolute_config_path_is_the_config_folder(ha, capsys):
    # HA OS and the container mount the config folder at /config; configs write that path.
    ha("configuration.yaml", "automation: !include_dir_merge_list /config/automations\n")
    ha("automations/a.yaml", T101_AUTOMATION)
    code, lines, _ = run(capsys)
    assert code == 1 and lines[0].startswith("automations/a.yaml:4:")


BLUEPRINT = """blueprint:
  name: Motion light
  domain: automation
  input:
    light:
      selector:
        entity: {}
triggers:
  - platform: state
    entity_id: !input motion
conditions:
  - condition: template
    value_template: "{{ is_state('sun.sun', 'below_horizon') }}"
actions:
  - action: light.turn_on
    target:
      entity_id: light.not_in_any_inventory
"""


def test_automation_and_script_blueprints_are_checked_except_r301(ha, capsys, tmp_path):
    # HA loads blueprints/automation and blueprints/script from the config folder.
    (tmp_path / "entities.txt").write_text("sun.sun\n")
    (tmp_path / "hass-lint.toml").write_text('paths = ["."]\ninventory = "entities.txt"\nselect = ["ALL"]\n')
    ha("configuration.yaml", "default_config:\n")
    ha("blueprints/automation/someone/motion.yaml", BLUEPRINT)
    ha(
        "blueprints/script/someone/note.yaml",
        "blueprint:\n  name: Note\n  domain: script\nsequence:\n  - service: notify.notify\n",
    )
    ha("blueprints/template/someone/t.yaml", "blueprint:\n  name: T\n  domain: template\n")
    code, lines, err = run(capsys)
    assert "blueprints: 1 blueprint file(s) not checked (only automation and script blueprints are)" in err
    got = [(line.split(":")[0], line.split()[1]) for line in lines]
    assert code == 1
    assert ("blueprints/automation/someone/motion.yaml", "K202") in got  # platform: in a trigger
    assert ("blueprints/automation/someone/motion.yaml", "T101") in got
    assert ("blueprints/script/someone/note.yaml", "K202") in got
    assert all(code != "R301" for _, code in got)  # ids in a blueprint are its users' (!input)


# A repository that holds one blueprint and no configuration.yaml (#32).
def lone(tmp_path, monkeypatch, files):
    monkeypatch.chdir(tmp_path)
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)


@pytest.mark.parametrize("args, toml", [(["somewhere/mine.yaml"], ""), (["somewhere"], ""), (["."], ""), ([], ""),
                                        ([], 'paths = ["somewhere/mine.yaml"]\n')])
def test_a_lone_blueprint_file_is_linted_at_its_real_path(tmp_path, monkeypatch, capsys, args, toml):
    lone(tmp_path, monkeypatch, {"somewhere/mine.yaml": BLUEPRINT, **({"hass-lint.toml": toml} if toml else {})})
    code, lines, err = run(capsys, *args, "--format", "github")
    assert code == 1, err
    assert len(lines) == 1 and lines[0].startswith("::error file=somewhere/mine.yaml,line=12,col=5,title=T101 ")


def test_a_lone_script_blueprint_is_walked_as_a_script(tmp_path, monkeypatch, capsys):
    lone(tmp_path, monkeypatch, {"s.yaml": "blueprint:\n  name: S\n  domain: script\nsequence:\n  - service: notify.notify\n",
                                 "hass-lint.toml": 'select = ["K202"]\n'})
    code, lines, _ = run(capsys, "s.yaml")
    assert code == 1 and lines[0].startswith("s.yaml:5:5 K202 ")


@pytest.mark.parametrize("domain", ["\n  domain: template", "\n  domain: something_else", "\n  domain: [automation]", ""])
def test_a_blueprint_of_another_domain_is_read_as_an_ordinary_file_and_says_so(tmp_path, monkeypatch, capsys, domain):
    lone(tmp_path, monkeypatch, {"x/t.yaml": f"blueprint:\n  name: T{domain}\nsensor:\n  state: \"{{{{ states('sun.sun') | float }}}}\"\n"})
    for arg in ("x/t.yaml", "x"):
        code, lines, err = run(capsys, arg)
        assert code == 1 and len(lines) == 1 and lines[0].startswith("x/t.yaml:") and " T102 " in lines[0], err
        assert ("note: x/t.yaml: not checked as a blueprint (only automation and script blueprints are); "
                "read as an ordinary YAML file") in err


@pytest.mark.parametrize("text", [  # near misses: no `blueprint:` mapping at the root, so a package file as before
    "blueprint:\ninput_boolean:\n  a:\n",
    "homeassistant:\n  customize:\n    a.b:\n      blueprint:\n        domain: template\n",
])
def test_a_file_without_a_blueprint_mapping_at_its_root_is_still_a_package(tmp_path, monkeypatch, capsys, text):
    lone(tmp_path, monkeypatch, {"a.yaml": text + "script:\n  s:\n    sequence:\n      - service: notify.notify\n",
                                 "hass-lint.toml": 'select = ["K202"]\n'})
    code, lines, err = run(capsys, "a.yaml")
    assert code == 1 and len(lines) == 1 and "not checked as" not in err


@pytest.mark.parametrize("args", [
    [".", "blueprints/automation/someone/motion.yaml"],
    ["blueprints", "."],
    [".", "blueprints", "blueprints/automation/someone/motion.yaml"],
])
def test_a_blueprint_reached_twice_is_walked_once(ha, capsys, monkeypatch, args):
    from hass_lint import cli

    walked = []
    real = cli.walk
    monkeypatch.setattr(cli, "walk", lambda files, blueprints: walked.extend(blueprints) or real(files, blueprints))
    ha("configuration.yaml", "default_config:\n")
    ha("blueprints/automation/someone/motion.yaml", BLUEPRINT)
    code, lines, err = run(capsys, *args)
    assert code == 1 and len(lines) == 1, err
    assert [(path, kind) for path, kind, _data in walked] == [("blueprints/automation/someone/motion.yaml", "automation")]
