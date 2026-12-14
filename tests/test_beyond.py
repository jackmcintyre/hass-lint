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
