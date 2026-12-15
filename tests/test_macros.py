"""Macro imports (T105, T106): which library is known, what counts as the importer's variables, and
the Jinja reading behind both."""

from __future__ import annotations

import textwrap
from pathlib import Path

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
    assert macros.reads("a.b | float(c) is number and d(k=e) if f else g.h") == {"a", "c", "e", "f", "g"}
    used = macros.scan("now() ~ x is defined ~ y is not undefined ~ z")
    assert (used.values, used.calls, used.tested) == ({"z"}, {"now"}, {"x", "y"})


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


# --- review fixes (PR #7) ---------------------------------------------------------------------


def lines(capsys, *args):
    code = main(["check", *args])
    out = capsys.readouterr()
    assert code in (0, 1), out.err
    return out.out.splitlines(), out.err


def one(capsys, code, *args):
    found = [line for line in lines(capsys, *args)[0] if f" {code} " in line]
    assert len(found) == 1, found
    return found[0]


def importing(expr: str) -> str:
    return AUTOMATION.replace("{% from 'names.jinja' import room_name %}{{ room_name() }}", expr)


@pytest.mark.parametrize("expr, says", [
    ("{% from 'names' import who %}", "Use `'names.jinja'`"),
    ("{% from 'deep.jinja' import who %}", "Use `'sub/deep.jinja'`"),
    ("{% from 'nmes.jinja' import who %}", "The closest file is `'names.jinja'`"),
    ("{% from 'big.jinja' import who %}", "`big.jinja` is over 5 MiB, so HA skips it"),
    ("{% from 'zzzz.jinja' import who %}", "No file of that name is in custom_templates/"),
])
def test_t105_message_gives_a_name_that_loads(repo, capsys, expr, says):
    repo({"configuration.yaml": importing(expr), "custom_templates/names.jinja": LIB,
          "custom_templates/sub/deep.jinja": LIB})
    with Path("custom_templates/big.jinja").open("wb") as f:
        f.truncate(5 * 1024 * 1024 + 1)
    assert says in one(capsys, "T105", ".")


def test_t105_does_not_suggest_a_file_over_the_cap(repo, capsys):
    repo({"configuration.yaml": importing("{% from 'big' import who %}"), "custom_templates/names.jinja": LIB})
    with Path("custom_templates/big.jinja").open("wb") as f:
        f.truncate(5 * 1024 * 1024 + 1)
    assert "big.jinja`'" not in one(capsys, "T105", ".")


def test_t106_fix_keeps_the_alias(repo, capsys):
    repo({"configuration.yaml": importing("{% from 'names.jinja' import room_name as rn %}{{ rn() }}"),
          "custom_templates/names.jinja": LIB})
    assert "`{% from 'names.jinja' import room_name as rn with context %}`" in one(capsys, "T106", ".")


def test_t106_fix_for_import_as_names_the_alias_and_a_bare_use_counts_every_macro(repo, capsys):
    repo({"configuration.yaml": importing("{% import 'names.jinja' as n %}{{ n['room_name']() }}"),
          "custom_templates/names.jinja": LIB})
    msg = one(capsys, "T106", ".")
    assert "`{% import 'names.jinja' as n with context %}`" in msg and "`room_name` reads `room`" in msg


def test_t106_names_the_files_top_level(repo, capsys):
    repo({"configuration.yaml": importing("{% from 'top.jinja' import m %}{{ m() }}"),
          "custom_templates/top.jinja": "{% set t = room %}{% macro m() %}x{% endmacro %}"})
    assert "the file's top level reads `room`" in one(capsys, "T106", ".")


TEMPLATE_BLOCK = """
template:
  - triggers:
      - trigger: state
        entity_id: light.lamp
    trigger_variables:
      floor: one
    variables:
      room: kitchen
    sensor:
      - name: x
        state: "{% from 'names.jinja' import room_name, floor_name %}{{ room_name() ~ floor_name() }}"
  - sensor:
      - name: y
        state: "{% from 'names.jinja' import by_trigger, by_this %}{{ by_trigger() ~ by_this() }}"
"""
MORE = LIB + "{% macro floor_name() %}{{ floor }}{% endmacro %}\n" \
    "{% macro by_trigger() %}{{ trigger.id }}{% endmacro %}{% macro by_this() %}{{ this.state }}{% endmacro %}\n" \
    "{% macro rnd() %}{{ repeat.index }}{% endmacro %}\n"


def test_trigger_based_block_variables_and_trigger_variables_count(repo, capsys):
    repo({"configuration.yaml": TEMPLATE_BLOCK, "custom_templates/names.jinja": MORE})
    found = lines(capsys, ".")[0]
    t106 = [line for line in found if " T106 " in line]
    assert len(t106) == 2
    assert "`room_name` reads `room`; `floor_name` reads `floor`" in t106[0]
    # A state-based entity has `this` but no `trigger` (HA docs, Template, `this`).
    assert "`by_this` reads `this`" in t106[1] and "`by_trigger` reads" not in t106[1]


def test_variables_passed_to_another_script_are_not_the_importers(repo, capsys):
    repo({"configuration.yaml": AUTOMATION.replace("    variables:\n      room: kitchen\n", "").replace(
        "      - action: light.turn_on\n",
        "      - action: script.turn_on\n        target:\n          entity_id: script.s\n"
        "        data:\n          variables:\n            room: k\n      - action: light.turn_on\n", 1),
        "custom_templates/names.jinja": LIB})
    assert [line for line in lines(capsys, ".")[0] if " T106 " in line] == []


def test_a_script_has_this_but_no_trigger_and_repeat_only_inside_a_repeat(repo, capsys):
    repo({"configuration.yaml": """
        script:
          s:
            sequence:
              - variables:
                  a: "{% from 'names.jinja' import by_trigger, by_this %}{{ by_trigger() ~ by_this() }}"
              - repeat:
                  count: 2
                  sequence:
                    - variables:
                        b: "{% from 'names.jinja' import rnd %}{{ rnd() }}"
              - variables:
                  c: "{% from 'names.jinja' import rnd %}{{ rnd() }}"
        """, "custom_templates/names.jinja": MORE})
    # HA core gives a script `this` (components/script/entity.py: `script_vars = {"this": this, ...}`).
    t106 = [line for line in lines(capsys, ".")[0] if " T106 " in line]
    assert len(t106) == 2
    assert ":5:" in t106[0] and "`by_this` reads `this`" in t106[0] and "`by_trigger` reads" not in t106[0]
    assert ":10:" in t106[1] and "`rnd` reads `repeat`" in t106[1]


def test_a_templates_file_beside_a_config_folder_adds_no_names(repo, capsys):
    repo({"configuration.yaml": importing("{% from 'only.jinja' import z %}"), "custom_templates/names.jinja": LIB,
          "lib/only.jinja": "{% macro z() %}{% endmacro %}", "hass-lint.toml": 'paths = ["."]\ntemplates = ["lib/only.jinja"]\n'})
    assert "'only.jinja'" in one(capsys, "T105")


def test_a_templates_folder_beside_a_config_folder_adds_no_names(repo, capsys):
    repo({"configuration.yaml": importing("{% from 'only.jinja' import z %}"), "custom_templates/names.jinja": LIB,
          "lib/only.jinja": "{% macro z() %}{% endmacro %}", "hass-lint.toml": 'paths = ["."]\ntemplates = ["lib"]\n'})
    assert "'only.jinja'" in one(capsys, "T105")


def test_templates_naming_a_config_folder_uses_its_custom_templates(repo, capsys):
    repo({"packages/a.yaml": AUTOMATION, "ha/custom_templates/names.jinja": LIB,
          "hass-lint.toml": 'paths = ["packages"]\ntemplates = ["ha"]\n'})
    assert [line.split()[1] for line in lines(capsys)[0]] == ["T106"]


def test_each_config_folder_has_its_own_library(repo, capsys):
    repo({"a/configuration.yaml": importing("{% from 'b_only.jinja' import z %}"),
          "b/configuration.yaml": "default_config:\n", "b/custom_templates/b_only.jinja": "{% macro z() %}{% endmacro %}"})
    found = lines(capsys, "a", "b")[0]
    assert [line.split()[0].split(":")[0] + " " + line.split()[1] for line in found] == ["a/configuration.yaml T105"]


def test_over_cap_note_only_for_a_file_nothing_imports(repo, capsys):
    repo({"configuration.yaml": importing("{% from 'big.jinja' import who %}"), "custom_templates/names.jinja": LIB})
    for name in ("big.jinja", "unused.jinja"):
        with Path("custom_templates", name).open("wb") as f:
            f.truncate(5 * 1024 * 1024 + 1)
    out, err = lines(capsys, ".")
    assert any(" T105 " in line for line in out)
    assert "unused.jinja: over 5 MiB" in err and "big.jinja: over 5 MiB" not in err


def test_names_built_at_run_time_are_not_read():
    assert macros.imports("{% from 'sub/' ~ x ~ '.jinja' import q %}{% include 'a' ~ x %}") == []


def test_macro_scope_nested_macros_top_level_loops_and_shadowed_calls():
    info = macros.macro_file(
        "{% for lv in [1] %}{% endfor %}"
        "{% macro a() %}{% macro inner() %}{{ x }}{% endmacro %}{{ lv ~ after }}{% endmacro %}"
        "{% macro c(b) %}{{ b() }}{% endmacro %}{% macro b() %}{{ trigger }}{% endmacro %}"
        "{% macro d() %}{{ b() }}{% endmacro %}")
    assert info.free == {"a": {"lv", "after"}, "inner": {"x"}, "c": set(), "b": {"trigger"}, "d": {"trigger"}}


# --- second review (fix brief, 15 Dec 2026) ----------------------------------------------------


def test_a_function_the_macro_only_calls_is_not_the_importers(repo, capsys):
    # A trigger-based template with `variables: now: ...` importing a macro that calls `now()`: the macro
    # works without context, and `with context` would break it.
    repo({"configuration.yaml": TEMPLATE_BLOCK.replace("floor: one", "now: x").replace(
        "import room_name, floor_name %}{{ room_name() ~ floor_name() }}", "import ago %}{{ ago() }}"),
        "custom_templates/names.jinja": MORE + "{% macro ago() %}{{ now() - now() }}{% endmacro %}\n"})
    assert [line for line in lines(capsys, ".")[0] if "ago" in line] == []


def test_a_loop_name_gets_argument_advice_not_with_context(repo, capsys):
    repo({"configuration.yaml": importing(
        "{% from 'names.jinja' import room_name %}{% for room in [1] %}{{ room_name() }}{% endfor %}").replace(
        "room: kitchen", "other: 1"), "custom_templates/names.jinja": LIB})
    msg = one(capsys, "T106", ".")
    assert "Pass it as an argument. `with context` does not help here" in msg and "with context %}`" not in msg


def test_with_context_before_a_later_set_is_still_reported(repo, capsys):
    repo({"configuration.yaml": importing(
        "{% from 'names.jinja' import room_name with context %}{% set room = 1 %}{{ room_name() }}").replace(
        "room: kitchen", "other: 1"), "custom_templates/names.jinja": LIB})
    assert "`room` is set after it" in one(capsys, "T106", ".")


def test_a_trigger_template_has_only_trigger_variables(repo, capsys):
    repo({"configuration.yaml": AUTOMATION.replace(
        "      - trigger: state\n        entity_id: light.lamp\n",
        "      - trigger: template\n        value_template: \"{% from 'names.jinja' import room_name %}{{ room_name() }}\"\n"
    ).replace("          brightness: \"{% from 'names.jinja' import room_name %}{{ room_name() }}\"\n", "          brightness: 1\n"),
        "custom_templates/names.jinja": LIB})
    assert [line for line in lines(capsys, ".")[0] if " T106 " in line] == []


def test_a_state_based_template_entity_has_its_variables(repo, capsys):
    repo({"configuration.yaml": """
        template:
          - variables:
              room: kitchen
            sensor:
              - name: x
                state: "{% from 'names.jinja' import room_name %}{{ room_name() }}"
        """, "custom_templates/names.jinja": LIB})
    assert "`room_name` reads `room`" in one(capsys, "T106", ".")


def test_a_macro_that_tests_is_defined_handles_a_missing_variable():
    assert macros.macro_file("{% macro m() %}{{ trigger.id if trigger is defined else 'manual' }}{% endmacro %}").free == {
        "m": set()}


def test_whitespace_control_plus_is_read():
    found = macros.imports("{%+ from 'a.jinja' import m with context +%}{%+ include 'b.jinja' +%}")
    assert [(i.name, i.context) for i in found] == [("a.jinja", True), ("b.jinja", True)]


def test_templates_naming_a_subfolder_keys_from_custom_templates(repo, capsys):
    repo({"packages/a.yaml": importing("{% from 'sub/x.jinja' import z %}"),
          "custom_templates/sub/x.jinja": "{% macro z() %}{% endmacro %}",
          "hass-lint.toml": 'paths = ["packages"]\ntemplates = ["custom_templates/sub"]\n'})
    assert [line for line in lines(capsys)[0] if " T105 " in line] == []


def test_a_config_folder_without_custom_templates_says_why_once(repo, capsys):
    repo({"configuration.yaml": AUTOMATION})
    out, err = lines(capsys, ".")
    assert [line.split()[1] for line in out] == ["T105"]
    assert err.count("custom_templates: no macro files, so every macro import there is reported") == 1


@pytest.mark.parametrize("text", [
    "\n".join(f"{{% macro m{i}() %}}{{{{ m{i + 1}() ~ v{i} }}}}{{% endmacro %}}" for i in range(4000)),
    "\n".join(f"{{% import 'x{i}.jinja' as a{i} %}}{{{{ a{i}.f() }}}}" for i in range(4000)),
    "{% macro q() %}{{ " + " ~ ".join(f"n{i}" for i in range(20000)) + " }}{% endmacro %}",
    "{% from 'x.jinja' import a" + " " * 20000 + "%}",
])
def test_macro_analysis_stays_fast(text):
    # Generous bound: each took 5 to 50 s before (second review, M3, L7); now well under a second.
    import time
    start = time.perf_counter()
    macros.macro_file(text)
    macros.imports(text)
    assert time.perf_counter() - start < 3
