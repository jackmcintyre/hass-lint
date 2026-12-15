"""Macro imports (T105, T106): which library is known, what counts as the importer's variables, and
the Jinja reading behind both."""

from __future__ import annotations

import textwrap

import pytest

from hass_lint import macros
from hass_lint.cli import main

LIB = "{% macro room_name() %}{{ room }}{% endmacro %}\n{% macro who() %}{{ name }}{% endmacro %}\n"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def write(files: dict[str, str]):
        for name, body in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip("\n"))

    return write


def codes(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    assert code in (0, 1), out.err
    return sorted(" ".join(line.split()[:2]) for line in out.out.splitlines())


AUTOMATION = """
automation:
  - id: a
    triggers:
      - trigger: state
        entity_id: light.lamp
    variables:
      room: kitchen
    actions:
      - action: light.turn_on
        target:
          entity_id: light.lamp
        data:
          brightness: "{% from 'names.jinja' import room_name %}{{ room_name() }}"
"""


def test_automation_variables_are_the_importers(repo, capsys):
    repo({"configuration.yaml": AUTOMATION, "custom_templates/names.jinja": LIB})
    assert codes(capsys, ".") == ["configuration.yaml:13:33 T106"]


def test_script_fields_are_the_importers(repo, capsys):
    repo({"configuration.yaml": """
        script:
          greet:
            fields:
              name:
                description: who
            sequence:
              - variables:
                  line: "{% from 'names.jinja' import who %}{{ who() }}"
        """, "custom_templates/names.jinja": LIB})
    assert [c.split()[1] for c in codes(capsys, ".")] == ["T106"]


def test_a_name_the_importer_does_not_have_is_left_alone(repo, capsys):
    # `room` is neither set nor a variable here: undefined either way, and `with context` would not help.
    repo({"configuration.yaml": AUTOMATION.replace("room: kitchen", "other: 1"),
          "custom_templates/names.jinja": LIB})
    assert codes(capsys, ".") == []


def test_config_folder_without_custom_templates_has_no_macros(repo, capsys):
    repo({"configuration.yaml": AUTOMATION})
    assert [c.split()[1] for c in codes(capsys, ".")] == ["T105"]


def test_packages_alone_do_not_know_the_library(repo, capsys):
    repo({"packages/a.yaml": AUTOMATION.replace("{% from 'names.jinja'", "{% from 'gone.jinja'")})
    assert codes(capsys, "packages") == []


def test_templates_key_naming_one_file_is_not_the_whole_library(repo, capsys):
    repo({"packages/a.yaml": AUTOMATION.replace("names.jinja", "other.jinja"), "lib/names.jinja": LIB,
          "hass-lint.toml": 'paths = ["packages"]\ntemplates = ["lib/names.jinja"]\n'})
    assert codes(capsys) == []


def test_templates_key_naming_a_folder_is_the_library(repo, capsys):
    repo({"packages/a.yaml": AUTOMATION.replace("names.jinja", "other.jinja"), "lib/names.jinja": LIB,
          "hass-lint.toml": 'paths = ["packages"]\ntemplates = ["lib"]\n'})
    assert [c.split()[1] for c in codes(capsys)] == ["T105"]


def test_an_import_in_a_macro_file_can_be_ignored(repo, capsys):
    repo({"configuration.yaml": "default_config:\n",
          "custom_templates/a.jinja": "{# hass-lint: ignore[T105] made on the host #}\n{% from 'host.jinja' import x %}\n"})
    assert codes(capsys, ".") == []


def test_reads_skips_attributes_filters_tests_and_keywords():
    assert macros.reads("a.b | float(c) is number and d(k=e) if f else g.h") == {"a", "c", "d", "e", "f", "g"}


def test_macro_free_names_follow_calls_and_skip_what_the_file_binds():
    info = macros.macro_file(
        "{% set top = 1 %}{% from 'x.jinja' import y as z %}"
        "{% macro a(p, q=top) %}{% for i in p %}{{ i ~ b() ~ z ~ loop.index }}{% endfor %}{% endmacro %}"
        "{% macro b() %}{% set own = trigger.id %}{{ own ~ ns.v }}{% endmacro %}")
    assert info.free == {"a": {"trigger", "ns"}, "b": {"trigger", "ns"}}


def test_imports_read_context_and_the_names_used():
    found = macros.imports("{% from 'a.jinja' import m, n as k with context %}{% import \"b.jinja\" as lib %}"
                           "{{ lib.go() }}{% include 'c.jinja' without context %}{% include name %}")
    assert [(i.kind, i.name, i.macros, i.context) for i in found] == [
        ("from", "a.jinja", ("m", "n"), True), ("import", "b.jinja", ("go",), False), ("include", "c.jinja", (), False)]
