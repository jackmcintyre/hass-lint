"""Macro files and dashboards (0.5.0): what is read, what is never read, and opt-outs."""

from __future__ import annotations

import json

import pytest

from hass_lint.cli import main


@pytest.fixture
def config(tmp_path, monkeypatch):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    (tmp_path / "entities.txt").write_text("light.living_room\n")
    (tmp_path / "hass-lint.toml").write_text('inventory = "entities.txt"\n')
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(capsys):
    code = main(["check"])
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


def test_no_macro_or_dashboard_files_changes_nothing(config, capsys):
    assert run(capsys)[0] == 0


def test_other_storage_files_are_never_read(config, capsys):
    storage = config / ".storage"
    storage.mkdir()
    # Not JSON at all: reading any of these would be a parse error (exit 2).
    for name in ("auth", "core.config_entries", "lovelace_dashboards", "lovelace_resources", "http"):
        (storage / name).write_text("{ not json: [")
    (storage / "lovelace.board").write_text(json.dumps(
        {"data": {"config": {"views": [{"cards": [{"type": "tile", "entity": "light.living_room"}]}]}}}))
    code, lines, err = run(capsys)
    assert code == 0 and lines == [], (lines, err)


def test_storage_dashboard_finding_has_a_line(config, capsys):
    storage = config / ".storage"
    storage.mkdir()
    board = {"data": {"config": {"views": [{"cards": [{"type": "tile", "entity": "light.study"}]}]}}}
    (storage / "lovelace").write_text(json.dumps(board, indent=2))
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1
    assert lines[0].startswith(".storage/lovelace:") and " R301 " in lines[0]
    assert ":0:" not in lines[0].split(" ")[0]
    assert "custom cards' own keys" in lines[0]


def test_macro_opt_out_in_a_jinja_comment(config, capsys):
    (config / "custom_templates").mkdir()
    (config / "custom_templates" / "m.jinja").write_text(
        "{% macro m(x) %}\n"
        "{# hass-lint: ignore[T102] x is always a loop index #}\n"
        "{{ states('light.living_room') | int }}\n"
        "{{ states('light.living_room') | float }}\n"
        "{% endmacro %}\n"
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("custom_templates/m.jinja:4:")
    assert "`{# hass-lint: ignore[T102] <reason> #}` on the line above" in lines[0]


def test_t102_names_the_state_read_and_the_set_chain(config, capsys):
    (config / "custom_templates").mkdir()
    (config / "custom_templates" / "m.jinja").write_text(
        "{% macro m(x) %}\n"
        "{%- set raw = state_attr('light.living_room', 'brightness') -%}\n"
        "{%- set t = raw -%}\n"
        "{{ t | float }} {{ x | float }} {{ (x - 1) | int }}\n"
        "{% endmacro %}\n"
    )
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1 and lines[0].startswith("custom_templates/m.jinja:4:")
    assert "converts a value read from state, `state_attr(...)` (through `{% set t -> raw %}`)" in lines[0]


def test_macro_r301_message(config, capsys):
    (config / "custom_templates").mkdir()
    (config / "custom_templates" / "m.jinja").write_text("{{ is_state('light.study', 'on') }}\n")
    code, lines, _ = run(capsys)
    assert code == 1 and "`light.study` in this macro file" in lines[0]
    assert "ids inside templates" not in lines[0]


def test_oversized_macro_file_is_skipped_with_a_note(config, capsys):
    (config / "custom_templates").mkdir()
    (config / "custom_templates" / "big.jinja").write_text("{{ states('light.living_room') | int }}\n" + " " * (5 * 1024 * 1024))
    code, _lines, err = run(capsys)
    assert code == 0 and "over 5 MiB" in err


def test_templates_and_dashboards_keys_must_exist(config, capsys):
    (config / "hass-lint.toml").write_text('templates = ["nope"]\n')
    code, _, err = run(capsys)
    assert code == 2 and "templates path not found: nope" in err


@pytest.mark.parametrize("body", [
    "states('sensor.a') | float(0) + x | int(0) + ",  # many conversions in one block
    "{% set v = states('sensor.a') %}{{ v | int }}",  # many sets of one name
    "{% if c %}{% set v = 5 %}{% endif %}{{ v | int }}",  # many conditional sets the lookup walks past
])
def test_scanning_a_large_block_stays_fast(body):
    # HA allows macro files up to 5 MiB. The bound is generous; before 0.5.0 review round 2 a
    # 1.8 MB block took over two minutes.
    import time

    from hass_lint.beyond import scan_jinja

    size = 1_800_000 // len(body)
    text = body * size if "{%" in body else "{{ " + body * size + "0 }}"
    start = time.monotonic()
    scan_jinja(text, "big.jinja")
    assert time.monotonic() - start < 20


def test_malformed_dashboard_is_a_note_and_other_findings_stand(config, capsys):
    # Reviewer S1: one bad dashboard used to end the run with exit 2 and no findings.
    (config / "configuration.yaml").write_text(
        "automation:\n  - triggers: [{trigger: state, entity_id: light.gone}]\n    actions: []\n")
    (config / ".storage").mkdir()
    (config / ".storage" / "lovelace").write_text('{"data": {"config": {"views": [')
    code, lines, err = run(capsys)
    assert code == 1 and len(lines) == 1 and "light.gone" in lines[0]
    assert ".storage/lovelace" in err and "dashboard not checked" in err


GONE = "automation:\n  - triggers: [{trigger: state, entity_id: light.gone}]\n    actions: []\n"


@pytest.mark.parametrize("how", ["dashboards", "templates", "filename"])
def test_other_storage_files_are_refused_however_named(config, capsys, how):
    # Reviewer S2 and S3: an explicit path or a lovelace filename used to reach .storage/auth.
    # A refusal is a note: the file is not read, and the rest of the run still counts (round 4).
    (config / ".storage").mkdir()
    (config / ".storage" / "auth").write_text('{"data": {"x": [{"entity": "sensor.leak"}]}}')
    if how == "filename":
        (config / "configuration.yaml").write_text(
            GONE + "lovelace:\n  dashboards:\n    x-y:\n      mode: yaml\n      filename: .storage/auth\n      title: X\n")
    else:
        (config / "configuration.yaml").write_text(GONE)
        (config / "hass-lint.toml").write_text(f'inventory = "entities.txt"\n{how} = [".storage/auth"]\n')
    code, lines, err = run(capsys)
    assert code == 1 and len(lines) == 1 and "light.gone" in lines[0]
    assert "refusing to read auth in .storage" in err and "not read" in err
    assert "sensor.leak" not in err + "".join(lines)


def test_dashboard_filename_outside_the_config_folder_is_not_read(config, capsys, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "board.yaml"
    outside.write_text("views:\n  - cards:\n      - type: tile\n        entity: light.gone\n")
    (config / "configuration.yaml").write_text(
        f"lovelace:\n  dashboards:\n    x-y:\n      mode: yaml\n      filename: {outside}\n      title: X\n")
    assert run(capsys)[0] == 0


def test_non_utf8_macro_file_is_a_note(config, capsys):
    (config / "custom_templates").mkdir()
    (config / "custom_templates" / "bad.jinja").write_bytes(b"{{ \xff }}")
    code, _lines, err = run(capsys)
    assert code == 0 and "bad.jinja: is not UTF-8 text; macro file not checked" in err


@pytest.mark.parametrize("target", ["secrets.yaml", ".storage/auth", "../outside.json"])
def test_a_symlinked_dashboard_is_checked_on_its_real_path(config, capsys, target):
    # Reviewer B9: .storage/lovelace as a symlink to secrets.yaml used to be read.
    (config / "configuration.yaml").write_text(GONE)
    (config / "secrets.yaml").write_text("pw: hunter2\n")
    (config / ".storage").mkdir()
    (config / ".storage" / "auth").write_text('{"x": "sensor.leak"}')
    (config.parent / "outside.json").write_text('{"x": "sensor.leak"}')
    (config / ".storage" / "lovelace").symlink_to(config / target)
    code, lines, err = run(capsys)
    assert code == 1 and len(lines) == 1 and "light.gone" in lines[0] and "refusing to read" in err
    assert "hunter2" not in err + "".join(lines) and "sensor.leak" not in err + "".join(lines)


def _conf(root):
    conf = root / "conf"
    (conf / "custom_templates").mkdir(parents=True)
    (conf / ".storage").mkdir()
    (conf / "configuration.yaml").write_text("default_config:\n")
    (conf / "entities.txt").write_text("light.ok\n")
    (conf / "custom_templates" / "m.jinja").write_text("{{ states('light.ok') | float }}\n")
    (conf / ".storage" / "lovelace").write_text(
        '{"data":{"config":{"views":[{"cards":[{"type":"tile","entity":"light.gone"}]}]}}}')
    return conf


def _codes(capsys, argv):
    code = main(argv)
    out = capsys.readouterr()
    return code, sorted(line.split()[1] for line in out.out.splitlines()), out.err


def test_config_folder_given_as_an_absolute_path_from_elsewhere(tmp_path, monkeypatch, capsys):
    # Reviewer C1 (round 3 regression): the bound was the cwd, so this read nothing and exited 2.
    conf = _conf(tmp_path)
    (tmp_path / "proj").mkdir()
    monkeypatch.chdir(tmp_path / "proj")
    code, codes, err = _codes(capsys, ["check", str(conf)])
    assert code == 1 and codes == ["T102"], err  # no toml, so no inventory: R301 does not run


def test_config_folder_named_by_paths_outside_the_toml_folder(tmp_path, monkeypatch, capsys):
    # Reviewer C2: paths = ["../conf"] from a project folder.
    _conf(tmp_path)
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "hass-lint.toml").write_text('paths = ["../conf"]\ninventory = "../conf/entities.txt"\n')
    monkeypatch.chdir(tmp_path / "proj")
    code, codes, err = _codes(capsys, ["check"])
    assert code == 1 and codes == ["R301", "T102"], err


def test_plain_run_in_the_config_folder(tmp_path, monkeypatch, capsys):
    # Reviewer C3.
    conf = _conf(tmp_path)
    (conf / "hass-lint.toml").write_text('inventory = "entities.txt"\n')
    monkeypatch.chdir(conf)
    code, codes, err = _codes(capsys, ["check"])
    assert code == 1 and codes == ["R301", "T102"], err


def test_custom_templates_symlinked_outside_is_a_note_not_an_abort(tmp_path, monkeypatch, capsys):
    # Reviewer C4: a shared custom_templates folder outside the config folder. It is not read (the
    # bound is the config folder), but it is a note: the dashboard finding still counts.
    conf = _conf(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir()
    (conf / "custom_templates" / "m.jinja").rename(shared / "m.jinja")
    (conf / "custom_templates").rmdir()
    (conf / "custom_templates").symlink_to(shared)
    (conf / "hass-lint.toml").write_text('inventory = "entities.txt"\n')
    monkeypatch.chdir(conf)
    code, codes, err = _codes(capsys, ["check"])
    assert code == 1 and codes == ["R301"] and "m.jinja: refusing to read m.jinja" in err, err
    assert 'templates = ["custom_templates"]' in err
    # Naming it lints it.
    (conf / "hass-lint.toml").write_text('inventory = "entities.txt"\ntemplates = ["custom_templates"]\n')
    code, codes, err = _codes(capsys, ["check"])
    assert code == 1 and codes == ["R301", "T102"], err
    assert "refusing" not in err
