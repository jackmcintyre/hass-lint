"""Templates inside the YAML (0.7.0): each finding points at the right line and column of the file."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from hass_lint.cli import main

P = "states('sensor.power')"
A = "packages/a.yaml"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "packages").mkdir()
    (tmp_path / "hass-lint.toml").write_text('paths = ["packages"]\ninventory = "entities.txt"\n')
    (tmp_path / "entities.txt").write_text("sensor.power\nlight.lamp\nsun.sun\n")
    monkeypatch.chdir(tmp_path)

    def write(body, name="a.yaml"):
        (tmp_path / "packages" / name).write_text(textwrap.dedent(body).lstrip("\n"))

    return write


def found(capsys):
    code = main(["check"])
    out = capsys.readouterr()
    assert code in (0, 1), out.err
    return sorted(" ".join(line.split()[:2]) for line in out.out.splitlines())


def at(path, line, token, code, nth=1):
    """`file:line:col code`, where col is where `token` starts on that line (its nth time)."""
    text = (Path(path).read_text().split("\n"))[line - 1]
    col = -1
    for _ in range(nth):
        col = text.index(token, col + 1)
    return f"{path}:{line}:{col + 1} {code}"


def test_each_scalar_style_points_at_the_conversion(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: plain
                state: level {{{{ {P} | float }}}}
              - name: double
                state: "{{{{ \\"x\\" ~ {P} | float }}}}"
              - name: single
                state: '{{{{ states(''sensor.power'') | float }}}}'
              - name: folded
                state: >-
                  {{% set p = {P} %}}

                  {{{{ p
                     | int }}}}
              - name: literal
                state: |
                  {{{{ 1 }}}}
                  {{{{ {P} | float }}}}
        """)
    assert found(capsys) == sorted([
        at(A, 14, "int", "T102"),  # folded: the fourth written line of the block, after a blank line
        at(A, 18, "float", "T102"),  # literal: second line of the block
        at(A, 4, "float", "T102"),  # plain
        at(A, 6, "float", "T102"),  # double-quoted, after two escaped quotes
        at(A, 8, "float", "T102"),  # single-quoted, after two '' escapes
    ])


def test_a_plain_scalar_over_two_lines(repo, capsys):
    repo(f"""
        automation:
          - triggers: []
            actions:
              - variables:
                  level: one {{{{ 1 +
                    {P} | int }}}}
        """)
    assert found(capsys) == [at(A, 6, "int", "T102")]


def test_an_escape_that_cannot_be_mapped_points_at_the_string(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: x
                state: "\\u00e9{{{{ {P} | float }}}}"
        """)
    assert found(capsys) == ["packages/a.yaml:4:16 T102"]


def test_trigger_this_and_variables_are_run_time_values(repo, capsys):
    repo("""
        automation:
          - variables:
              base: 3
            triggers:
              - trigger: state
                entity_id: sensor.power
                variables:
                  t: "{{ trigger.to_state.state | float + trigger.from_state.attributes.x | int }}"
            actions:
              - variables:
                  a: "{{ base | float }}"
                  b: "{{ this.state | int }}"
        """)
    assert found(capsys) == []


def test_r301_t103_t104_in_templates(repo, capsys):
    repo("""
        script:
          s:
            sequence:
              - variables:
                  a: "{{ states('sensor.powr') }}"
                  b: >
                    {{ states.light.lamp.state }}
                  c: >-
                    {% set l = [] %}
                    {{ l.append(1) or l }}
        """)
    assert found(capsys) == sorted([
        at(A, 10, "append", "T104"),
        at(A, 5, "sensor.powr", "R301"),
        at(A, 7, "states", "T103"),
    ])


def test_a_finding_in_an_included_file_is_placed_there(tmp_path, monkeypatch, capsys):
    (tmp_path / "configuration.yaml").write_text("homeassistant:\n  packages: !include_dir_named packages\n")
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / "p.yaml").write_text("template: !include ../tpl/t.yaml\n")
    (tmp_path / "tpl").mkdir()
    (tmp_path / "tpl" / "t.yaml").write_text(f"- sensor:\n    - name: x\n      state: >-\n        {{{{ {P} | int }}}}\n")
    monkeypatch.chdir(tmp_path)
    assert found(capsys) == [at("tpl/t.yaml", 4, "int", "T102")]


def test_opt_outs_in_yaml_and_in_the_template(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: a
                # hass-lint: ignore[T102] the sensor is never unavailable
                state: "{{{{ {P} | float }}}}"
              - name: b
                state: >-
                  {{# hass-lint: ignore[T102] guarded by the availability template #}}
                  {{{{ {P} | float }}}}
                  {{{{ {P} | int }}}}
        """)
    assert found(capsys) == [at(A, 10, "int", "T102")]  # the opt-out covers only the line after it


def test_an_opt_out_inside_a_template_needs_a_reason(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: b
                state: >-
                  {{# hass-lint: ignore[T102] #}}
                  {{{{ {P} | float }}}}
        """)
    assert found(capsys) == ["packages/a.yaml:5:1 H001", at(A, 6, "float", "T102")]


def test_descriptions_are_not_templates(repo, capsys):
    repo(f"""
        automation:
          - description: "Shows {{{{ {P} | float }}}} and {{{{ states.light.lamp.state }}}}"
            triggers: []
            actions: []
        """)
    assert found(capsys) == []


def test_macro_files_get_t103_and_t104(tmp_path, monkeypatch, capsys):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    (tmp_path / "custom_templates").mkdir()
    (tmp_path / "custom_templates" / "m.jinja").write_text(
        "{% macro m() %}\n  {{ states.light.lamp.state }}\n{% set d = {} %}{{ d.update(a=1) }}\n{% endmacro %}\n")
    monkeypatch.chdir(tmp_path)
    assert found(capsys) == [at("custom_templates/m.jinja", 2, "states", "T103"),
                             at("custom_templates/m.jinja", 3, "update", "T104")]


def test_mqtt_availability_does_not_gate_value_template(repo, capsys):
    repo(f"""
        mqtt:
          sensor:
            - name: m
              state_topic: x
              availability_template: "{{{{ is_number({P}) }}}}"
              value_template: "{{{{ {P} | float }}}}"
        sensor:
          - platform: template
            sensors:
              legacy:
                availability_template: "{{{{ is_number({P}) }}}}"
                value_template: "{{{{ {P} | float }}}}"
        """)
    assert found(capsys) == [at(A, 6, "float", "T102")]


SR = "state_attr('sun.sun', 'next_rising')"
SS = "state_attr('sun.sun', 'next_setting')"


def _avail(repo, avail, state=f"{{{{ as_timestamp({SR}) | timestamp_custom('%H:%M') }}}}", mqtt=False):
    """A template sensor (or an MQTT one) whose availability is `avail` and whose state reads `state`."""
    if mqtt:
        repo(f"mqtt:\n  sensor:\n    - name: Example\n      state_topic: x\n      availability_template: >\n"
             f"        {avail}\n      value_template: >\n        {state}\n")
    else:
        repo(f"template:\n  - sensor:\n      - name: Example\n        availability: >\n          {avail}\n"
             f"        state: >\n          {state}\n")


@pytest.mark.parametrize("test", [
    f"{{{{ {SR} is not none }}}}",
    f"{{{{ {SR} != none }}}}",
    f"{{{{ {SR} != None }}}}",  # None is a Jinja literal
    f"{{{{ {SR} is not none and {SS} is not none }}}}",
    f"{{{{ {SR} is not none or {SR} != none }}}}",
    f"{{{{ ({SR} is not none) }}}}",
])
def test_availability_is_not_none_guards_the_same_attribute(repo, capsys, test):
    _avail(repo, test)
    assert found(capsys) == []


@pytest.mark.parametrize("test", [
    f"{{{{ {SS} is not none }}}}",  # another attribute
    f"{{{{ state_attr('sensor.power', 'next_rising') is not none }}}}",  # another entity
    f"{{{{ {SR} is none }}}}",
    f"{{{{ {SR} == none }}}}",
    f"{{{{ not ({SR} is not none) }}}}",
    f"{{{{ not {SR} is not none }}}}",
    f"{{{{ {SR} is not none or {SS} is not none }}}}",  # `or` guards only what every side guards
    f"{{{{ {SR} is not none or true }}}}",
    f"{{{{ {SR} is not None }}}}",  # Jinja has no test named None: the template does not compile
    f"{{{{ {SR} is not NONE }}}}",
    f"{{{{ {SR} != NONE }}}}",  # NONE is an undefined name, so this is always true
    f"{{{{ states('sun.sun') is not none }}}}",  # a state is never none: not a guard of the attribute
    f"{{{{ true }}}}",
])
def test_availability_tests_that_do_not_guard_the_attribute(repo, capsys, test):
    _avail(repo, test)
    assert len(found(capsys)) == 1


def test_availability_is_not_none_on_an_attribute_does_not_guard_the_state(repo, capsys):
    _avail(repo, f"{{{{ {SR} is not none }}}}", state="{{ states('sun.sun') | float }}")
    assert len(found(capsys)) == 1


def test_availability_state_not_in_unknown_unavailable_guards_the_state(repo, capsys):
    _avail(repo, f"{{{{ {P} not in ['unknown', 'unavailable'] }}}}", state=f"{{{{ {P} | float }}}}")
    assert found(capsys) == []


def test_mqtt_availability_template_is_not_none_stays_non_guarding(repo, capsys):
    _avail(repo, f"{{{{ {SR} is not none }}}}", mqtt=True)
    assert len(found(capsys)) == 1


def test_not_none_spelled_with_a_capital_is_not_a_guard_in_an_if(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: a
                state: "{{% if {SR} is not None %}}{{{{ as_timestamp({SR}) }}}}{{% endif %}}"
              - name: b
                state: "{{{{ as_timestamp({SR}) if {SR} != NONE else 0 }}}}"
              - name: c
                state: "{{{{ as_timestamp({SR}) if {SR} != None else 0 }}}}"
        """)
    assert found(capsys) == [at(A, n, "as_timestamp", "T102") for n in (4, 6)]


def test_not_none_guards_in_if_and_inline_if(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: a
                state: "{{% if {SR} is not none %}}{{{{ as_timestamp({SR}) }}}}{{% endif %}}"
              - name: b
                state: "{{{{ as_timestamp({SR}) if {SR} != none else 0 }}}}"
              - name: c
                state: "{{% if {SR} is none %}}0{{% else %}}{{{{ as_timestamp({SR}) }}}}{{% endif %}}"
              - name: d
                state: "{{{{ {SR} is not none and as_timestamp({SR}) > 0 }}}}"
              - name: e
                state: "{{% if {SS} is not none %}}{{{{ as_timestamp({SR}) }}}}{{% endif %}}"
              - name: f
                state: "{{% if {SR} is none %}}{{{{ as_timestamp({SR}) }}}}{{% endif %}}"
              - name: g
                state: "{{% if {SR} is not none %}}{{{{ as_timestamp(states('sun.sun')) }}}}{{% endif %}}"
              - name: h
                state: "{{{{ as_timestamp({SR}) if {SR} is not none or true else 0 }}}}"
        """)
    # a, b, c, d are guarded; e (another attribute), f (the `is none` branch), g (a state, not the attribute)
    # and h (`or true`) are not.
    assert found(capsys) == [at(A, n, "as_timestamp", "T102") for n in (12, 14, 16, 18)]


def test_strptime_is_blamed_not_as_timestamp(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: s
                state: "{{{{ as_timestamp(strptime({P}, '%H:%M')) | int }}}}"
        """)
    assert found(capsys) == [at(A, 4, "strptime", "T102")]


# --- a guard counts only where it IS the test, and covers only the expression it tests (0.8.2) ---------

SD = "state_attr('sun.sun', 'd')"
_STATE_GUARDS = [
    "has_value('sensor.power')",
    "is_number(states('sensor.power'))",
    "states('sensor.power') is number",
    "states('sensor.power') | is_number",
    "'sensor.power' | has_value",
    "states('sensor.power') not in ['unavailable', 'unknown']",
    "states('sensor.power') != 'unavailable'",
]
_ATTR_GUARDS = [f"{SR} is not none", f"{SR} != none", f"is_number({SR})", f"{SR} is number", f"{SR} | is_number"]
_GUARDS = [(g, "states('sensor.power') | float") for g in _STATE_GUARDS] + [(g, f"{SR} | float") for g in _ATTR_GUARDS]


def _conversions(text):
    from hass_lint.beyond import scan_jinja

    return len(scan_jinja(text, "t.jinja")[1])


def _shapes(test, read):
    """The same test written as an `{% if %}` and as an inline `if`."""
    return [f"{{% if {test} %}}{{{{ {read} }}}}{{% endif %}}", f"{{{{ {read} if {test} else 0 }}}}"]


@pytest.mark.parametrize(("guard", "read"), _GUARDS)
@pytest.mark.parametrize("wrap", [
    "iif({g}, false, true)",
    "iif({g}, true, false)",
    "[{g}]",
    "'{g}'",
    "{g} == (1 == 2)",
    "{g} is sameas false",
    "({g} == false)",
    "not {g}",
    "{g} | bool == false",
])
def test_a_guard_nested_where_it_does_not_gate_the_read_is_not_a_guard(guard, read, wrap):
    for text in _shapes(wrap.format(g=guard), read):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize(("guard", "read"), _GUARDS)
@pytest.mark.parametrize("wrap", [
    "{g}",
    "({g})",
    "{g} == true",
    "({g}) == true",
    "{g} and true",
    "true and {g}",
    "x and {g} and y",
    "{g} or {g}",
])
def test_a_guard_that_is_the_test_or_a_side_of_an_and_chain_still_guards(guard, read, wrap):
    for text in _shapes(wrap.format(g=guard), read):
        assert _conversions(text) == 0, text


@pytest.mark.parametrize(("guard", "read"), _GUARDS)
def test_a_negated_test_guards_the_else_branch(guard, read):
    assert _conversions(f"{{% if not ({guard}) %}}0{{% else %}}{{{{ {read} }}}}{{% endif %}}") == 0
    assert _conversions(f"{{% if x %}}0{{% elif {guard} and {read} > 0 %}}1{{% endif %}}") == 0


def test_an_and_chain_guards_what_follows_the_guard_but_not_inside_a_call():
    assert _conversions(f"{{{{ has_value('sensor.power') and {P} | float > 3 }}}}") == 0
    assert _conversions(f"{{{{ iif(has_value('sensor.power'), false, true) and {P} | float > 3 }}}}") == 1
    assert _conversions(f"{{{{ iif(has_value('sensor.power') and {P} | float > 3, 1, 0) }}}}") == 0


@pytest.mark.parametrize("guard", [f"{SD} is not none", f"{SD} != none", f"is_number({SD})", f"{SD} is number",
                                   f"{SD} | is_number", f"{SD} is not none and true"])
@pytest.mark.parametrize("read", [f"{SD}['t'] | float", f"{SD}.t | float", f"{SD}['t']['u'] | float",
                                  f"{SD}.get('t') | float", f"float({SD}['t'])"])
def test_a_guard_on_an_attribute_does_not_cover_a_value_derived_from_it(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize("guard", [f"is_number({SD}['t'])", f"is_number( {SD} [ 't' ] )", f"{SD}['t'] is number",
                                   f"{SD}.t is number", f"is_number({SD}.get('t'))", f"{SD}['t'] | is_number"])
@pytest.mark.parametrize("read", [f"{SD}['t'] | float", f"{SD}.t | float", f"{SD}.get('t') | float"])
def test_a_guard_on_the_derived_value_itself_covers_it_however_the_item_is_written(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 0, text


def test_a_guard_on_one_derived_value_does_not_cover_another():
    for text in _shapes(f"is_number({SD}['u'])", f"{SD}['t'] | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"is_number({SD}['t'])", f"{SD}['t']['u'] | float"):
        assert _conversions(text) == 1, text


def test_the_dotted_attribute_form_is_derived_too():
    sd = "states.sun.sun.attributes.d"
    for text in _shapes(f"{sd} is not none", f"{sd}['t'] | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"{sd} is not none", f"{sd} | float"):
        assert _conversions(text) == 0, text


@pytest.mark.parametrize("test", [
    f"{{{{ iif({SR} is not none, false, true) }}}}",
    f"{{{{ iif(is_number({SR}), false, true) }}}}",
    f"{{{{ [{SR} is not none] }}}}",
    f"{{{{ {SR} is not none == (1 == 2) }}}}",
    f"{{{{ is_number({SR}) is sameas false }}}}",
    f"{{{{ is_number({SR}) == (1 == 2) }}}}",
])
def test_availability_guard_nested_where_it_gates_nothing_is_not_a_guard(repo, capsys, test):
    _avail(repo, test)
    assert len(found(capsys)) == 1


@pytest.mark.parametrize("test", [
    f"{{{{ {SD} is not none }}}}",
    f"{{{{ is_number({SD}) }}}}",
    f"{{{{ is_number({SD}['u']) }}}}",
    f"{{{{ has_value('sun.sun') }}}}",
])
def test_availability_on_an_attribute_does_not_guard_a_value_derived_from_it(repo, capsys, test):
    _avail(repo, test, state=f"{{{{ {SD}['t'] | float }}}}")
    assert len(found(capsys)) == 1


@pytest.mark.parametrize("test", [
    f"{{{{ is_number({SD}['t']) }}}}",
    f"{{{{ is_number({SD}['t']) and true }}}}",
])
def test_availability_on_the_derived_value_guards_it(repo, capsys, test):
    _avail(repo, test, state=f"{{{{ {SD}['t'] | float }}}}")
    assert found(capsys) == []


# --- review round: whitespace control, set, sub-item is not none, more spellings of true -------------

HV = "has_value('sensor.power')"
_SAFE_SPELLINGS = [
    f"{{{{- {HV} and {P} | float > 3 -}}}}",
    f"{{{{- {HV} and {P} | float > 3 }}}}",
    f"{{{{ {HV} and {P} | float > 3 -}}}}",
    f"{{{{ {P} | float if {HV} -}}}}",
    f"{{{{- {P} | float if {HV} -}}}}",
    f"{{{{ {P} | float if is_number({P}) -}}}}",
    f"{{{{ {P} | float if {HV} else 0 -}}}}",
    f"{{%- if {HV} -%}}{{{{ {P} | float }}}}{{%- endif -%}}",
    f"{{% if {HV} +%}}{{{{ {P} | float }}}}{{% endif %}}",
    f"{{% set v = {HV} and {P} | float > 3 %}}",
    f"{{%- set v = {HV} and {P} | float > 3 -%}}",
    f"{{% set ns.x = is_number({P}) and {P} | float > 3 %}}",
    f"{{% set v = ({HV} and {P} | float > 3) %}}",
    f"{{% if x %}}0{{% elif {HV} and {P} | float > 3 %}}1{{% endif %}}",
]


@pytest.mark.parametrize("text", _SAFE_SPELLINGS)
def test_whitespace_control_and_set_do_not_stop_a_guard_counting(text):
    assert _conversions(text) == 0, text


@pytest.mark.parametrize("text", [
    f"{{{{- iif({HV}, false, true) and {P} | float > 3 -}}}}",
    f"{{{{- {P} | float if iif({HV}, false, true) -}}}}",
    f"{{% set v = iif({HV}, false, true) and {P} | float > 3 %}}",
    f"{{% set v = {HV} == false and {P} | float > 3 %}}",
    f"{{{{ {P} | float if {HV} == false -}}}}",
    f"{{{{- not {HV} and {P} | float > 3 -}}}}",
])
def test_whitespace_control_and_set_do_not_make_a_non_guard_count(text):
    assert _conversions(text) == 1, text


def test_whitespace_control_in_a_template_entity(repo, capsys):
    repo(f"""
        template:
          - sensor:
              - name: a
                state: >-
                  {{{{- {HV} and {P} | float > 3 -}}}}
              - name: b
                state: >-
                  {{{{- {P} | float if {HV} -}}}}
              - name: c
                availability: >-
                  {{{{- {HV} -}}}}
                state: "{{{{ {P} | float }}}}"
              - name: d
                state: >-
                  {{{{- {P} | float if iif({HV}, false, true) -}}}}
        """)
    assert len(found(capsys)) == 1


# `is not none` on a sub-item is not a guard: a missing key reads as Undefined, not None, so `d['t'] is not none` is
# true and `d['t'] | float` still raises. Only the attribute itself (`state_attr(...)`) is None when it is missing.
@pytest.mark.parametrize("guard", [f"{SD}['t'] is not none", f"{SD}['t'] != none", f"{SD}.t is not none",
                                   f"{SD}.t != None", f"{SD} is not none and {SD}['t'] is not none",
                                   f"{SD}['u'] is not none", f"{SD}['t']['u'] is not none",
                                   f"{SD}['t'] is none", f"not {SD}['t'] is not none", f"{SD}['t'] is not None",
                                   f"iif({SD}['t'] is not none, false, true)", f"[{SD}['t'] is not none]"])
def test_is_not_none_on_a_sub_item_is_not_a_guard(guard):
    for text in _shapes(guard, f"{SD}['t'] | float"):
        assert _conversions(text) == 1, text


def test_the_else_of_is_none_on_a_sub_item_is_not_guarded_either():
    assert _conversions(f"{{% if {SD}['t'] is none %}}0{{% else %}}{{{{ {SD}['t'] | float }}}}{{% endif %}}") == 1
    assert _conversions(f"{{{{ {SD}['t'] is not none and {SD}['t'] | float > 0 }}}}") == 1


def test_availability_is_not_none_on_a_sub_item_is_not_a_guard(repo, capsys):
    _avail(repo, f"{{{{ {SD}['t'] is not none }}}}", state=f"{{{{ {SD}['t'] | float }}}}")
    assert len(found(capsys)) == 1
    _avail(repo, f"{{{{ {SD} is not none and {SD}['t'] is not none }}}}", state=f"{{{{ {SD}['t'] | float }}}}")
    assert len(found(capsys)) == 1


@pytest.mark.parametrize("guard", [f"{HV} is sameas true", f"{HV} is not sameas false", f"{HV} is true",
                                   f"{HV} is not false", f"{HV} != false", f"is_number({P}) is sameas true"])
def test_more_spellings_of_true_keep_the_guard(guard):
    for text in _shapes(guard, f"{P} | float"):
        assert _conversions(text) == 0, text


@pytest.mark.parametrize("guard", [f"{HV} == 1", f"{HV} | bool", f"({HV}) | bool", f"iif({HV}, true, false)",
                                   f"{HV} is sameas false", f"{HV} is not sameas true"])
def test_a_guard_through_bool_iif_or_a_number_is_a_known_limit_and_flagged(guard):
    for text in _shapes(guard, f"{P} | float"):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize(("guard", "read"), [
    (f"is_number({SD}.t)", f"{SD}['t'] | float"),
    (f"is_number({SD}['t'])", f"{SD}.t | float"),
    (f"is_number({SD}[\"t\"])", f"{SD}.t | float"),
    (f"is_number({SD}['t'].u)", f"{SD}.t['u'] | float"),
])
def test_dot_and_subscript_spellings_of_a_sub_item_are_the_same_value(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 0, text


def test_a_numeric_index_is_not_the_same_as_a_name():
    for text in _shapes(f"is_number({SD}[0])", f"{SD}['0'] | float"):
        assert _conversions(text) == 1, text


# --- last round: with/tuple set chains, dict-method names, {%+ ---------------------------------------------

@pytest.mark.parametrize("text", [
    f"{{% with v = {HV} and {P} | float > 3 %}}{{{{ v }}}}{{% endwith %}}",
    f"{{% with a = 1, v = {HV} and {P} | float > 3 %}}{{{{ v }}}}{{% endwith %}}",
    f"{{% set a, b = {HV} and {P} | float > 3, 1 %}}",
    f"{{% set a, b = 1, {HV} and {P} | float > 3 %}}",
    f"{{%- set a, b = {HV} and {P} | float > 3, 1 -%}}",
    f"{{%+ if {HV} %}}{{{{ {P} | float }}}}{{% endif %}}",
    f"{{%+ set v = {HV} and {P} | float > 3 %}}",
])
def test_with_and_tuple_set_chains_and_a_plus_tag_keep_their_guard(text):
    assert _conversions(text) == 0, text


@pytest.mark.parametrize("text", [
    f"{{% with v = iif({HV}, false, true) and {P} | float > 3 %}}{{{{ v }}}}{{% endwith %}}",
    f"{{% set a, b = iif({HV}, false, true) and {P} | float > 3, 1 %}}",
    f"{{% set a, b = 1, {P} | float %}}",
    f"{{% with v = {P} | float %}}{{{{ v }}}}{{% endwith %}}",
    f"{{%+ if iif({HV}, false, true) %}}{{{{ {P} | float }}}}{{% endif %}}",
])
def test_with_and_tuple_set_chains_without_a_guard_are_still_reported(text):
    assert _conversions(text) == 1, text


@pytest.mark.parametrize("name", ["items", "keys", "values", "get", "pop", "update", "copy", "setdefault"])
def test_a_dict_method_name_is_not_the_same_value_as_the_key(name):
    for text in _shapes(f"is_number({SD}['{name}'])", f"{SD}.{name} | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"is_number({SD}.{name})", f"{SD}['{name}'] | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"is_number({SD}['{name}'])", f"{SD}['{name}'] | float"):
        assert _conversions(text) == 0, text
    for text in _shapes(f"is_number({SD}.{name})", f"{SD}.{name} | float"):
        assert _conversions(text) == 0, text


# --- a guard held in a variable, and a guard covers only what it tests (0.8.3, #15) ------------------
# A variable holding an attribute is not the sub-item read from it, and a guard on one attribute (or on the
# state) is not a guard on another. Each flagged case below raises when rendered in HA's template environment
# (tests/test_t102_render.py); each quiet one does not.

F = f"{{% set f = {SD} %}}"
_VAR_GUARDS = ["f is not none", "is_number(f)", "f is number", "f | is_number", "f is not none and true",
               "has_value('sun.sun')"]
_SUB_READS = ["f['t'] | float", "f.t | float", "f.get('t') | float", "f['t']['u'] | float", "float(f['t'])"]


@pytest.mark.parametrize("guard", _VAR_GUARDS)
@pytest.mark.parametrize("read", _SUB_READS)
def test_a_guard_on_a_variable_does_not_cover_a_sub_item_of_it(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(F + text) == 1, text


@pytest.mark.parametrize("guard", ["f['t'] is number", "f.t is number", "f['t'] | is_number", "is_number(f['t'])",
                                   "is_number( f [ 't' ] )", "is_number(f.t)", "is_number(f.get('t'))",
                                   "f['t'] is number and true", "f is not none and f['t'] is number"])
@pytest.mark.parametrize("read", ["f['t'] | float", "f.t | float", "f.get('t') | float", "float(f['t'])"])
def test_a_guard_on_the_sub_item_of_a_variable_covers_it_however_it_is_written(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(F + text) == 0, text


@pytest.mark.parametrize(("guard", "read"), [
    ("f['u'] is number", "f['t'] | float"),
    ("f['t'] is number", "f['t']['u'] | float"),
    ("f['t']['u'] is number", "f['t'] | float"),
    ("f['t'] is not none", "f['t'] | float"),  # a missing key is Undefined, not none
    ("f['t'] is not none and f is not none", "f['t'] | float"),
    ("f.t != none", "f['t'] | float"),
])
def test_a_guard_on_another_sub_item_or_one_that_is_not_none_does_not_cover_it(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(F + text) == 1, text


def test_a_guard_on_the_variable_still_covers_the_variable_itself():
    for guard in ["is_number(f)", "f is number", "f | is_number"]:
        for text in _shapes(guard, "f | float"):
            assert _conversions(F + text) == 0, text
    assert _conversions(F + "{% if is_number(f) %}{{ f | float }}{% endif %}") == 0
    assert _conversions(F + "{% if is_number(f['t']) %}{{ f | float }}{% endif %}") == 1


def test_a_sub_item_of_a_variable_is_read_from_state_only_if_the_variable_holds_an_attribute():
    assert _conversions(F + "{{ f['t'] | float }}") == 1
    assert _conversions("{% set f = states('sun.sun') %}{{ f['t'] | float }}") == 0
    assert _conversions("{% set f = state_attr('sun.sun', 'd') | default({}) %}{{ f['t'] | float }}") == 0
    assert _conversions("{{ f['t'] | float }}") == 0
    assert _conversions(F + "{{ f['t'] | float(0) }}") == 0


def test_a_variable_set_from_a_sub_item_carries_it():
    g = F + "{% set g = f['t'] %}"
    assert _conversions(g + "{{ g | float }}") == 1
    assert _conversions(g + "{% if is_number(f) %}{{ g | float }}{% endif %}") == 1
    assert _conversions(g + "{% if g is number %}{{ g | float }}{% endif %}") == 0
    assert _conversions(g + "{% if is_number(g) %}{{ g | float }}{% endif %}") == 0
    assert _conversions(g + "{% if f['t'] is number %}{{ g | float }}{% endif %}") == 0
    assert _conversions(g + "{% if f['u'] is number %}{{ g | float }}{% endif %}") == 1
    assert _conversions(F + "{% set g = f %}{% if is_number(g) %}{{ f | float }}{% endif %}") == 0
    assert _conversions(F + "{% set g = f %}{% if is_number(g) %}{{ f['t'] | float }}{% endif %}") == 1


def test_branches_and_chains_guard_a_sub_item_of_a_variable_only_with_a_guard_on_the_sub_item():
    read = "f['t'] | float"
    for text, want in [
        (f"{{% if is_number(f) %}}0{{% else %}}{{{{ {read} }}}}{{% endif %}}", 1),
        (f"{{% if not is_number(f) %}}0{{% else %}}{{{{ {read} }}}}{{% endif %}}", 1),
        (f"{{% if not (f['t'] is number) %}}0{{% else %}}{{{{ {read} }}}}{{% endif %}}", 0),
        (f"{{% if f['t'] is number %}}{{{{ {read} }}}}{{% else %}}{{{{ {read} }}}}{{% endif %}}", 1),
        (f"{{% if x %}}0{{% elif f['t'] is number %}}{{{{ {read} }}}}{{% endif %}}", 0),
        (f"{{% if x %}}0{{% elif is_number(f) %}}{{{{ {read} }}}}{{% endif %}}", 1),
        (f"{{% if f['t'] is number and x %}}{{{{ {read} }}}}{{% endif %}}", 0),
        (f"{{% if f['t'] is number or x %}}{{{{ {read} }}}}{{% endif %}}", 1),
        (f"{{{{ f['t'] is number and {read} > 3 }}}}", 0),
        (f"{{{{ is_number(f) and {read} > 3 }}}}", 1),
        (f"{{{{ {read} > 3 and f['t'] is number }}}}", 1),
        (f"{{{{ {read} if f['t'] is number else 0 }}}}", 0),
        (f"{{{{ {read} if is_number(f) else 0 }}}}", 1),
    ]:
        assert _conversions(F + text) == want, text


@pytest.mark.parametrize(("guard", "read"), [
    ("has_value(x)", "state_attr(x, 'd')['t'] | float"),
    ("is_number(x)", "state_attr(x, 'd')['t'] | float"),
    ("is_number(states(x))", "state_attr(x, 'd')['t'] | float"),
    ("is_number(state_attr(x, 'd'))", "state_attr(x, 'd')['t'] | float"),
    ("state_attr(x, 'd') is not none", "state_attr(x, 'd')['t'] | float"),
    ("is_number(state_attr(x, 'e'))", "state_attr(x, 'd') | float"),
    ("has_value(x)", "state_attr(x, 'd') | float"),
    ("is_number(state_attr(x, 'd')['u'])", "state_attr(x, 'd')['t'] | float"),
])
def test_a_guard_on_an_entity_id_held_in_a_variable_covers_only_what_it_tests(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize(("guard", "read"), [
    ("is_number(state_attr(x, 'd')['t'])", "state_attr(x, 'd')['t'] | float"),
    ("state_attr(x, 'd')['t'] is number", "state_attr(x, 'd').t | float"),
    ("is_number(state_attr(x, 'd'))", "state_attr(x, 'd') | float"),
    ("state_attr(x, 'd') is not none", "state_attr(x, 'd') | float"),
    ("has_value(x)", "states(x) | float"),
    ("is_number(states(x))", "states(x) | float"),
])
def test_a_guard_on_an_entity_id_held_in_a_variable_covers_the_same_value(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 0, text


_READS = {"state": "states('sun.sun') | float", "this attribute": "state_attr('sun.sun', 'x') | float",
          "another attribute": "state_attr('sun.sun', 'y') | float", "dotted": "states.sun.sun.attributes.y | float",
          "derived": "state_attr('sun.sun', 'x')['t'] | float"}


@pytest.mark.parametrize("guard", ["is_number(state_attr('sun.sun', 'x'))", "state_attr('sun.sun', 'x') is not none",
                                   "state_attr('sun.sun', 'x') | is_number", "state_attr('sun.sun', 'x') is number"])
@pytest.mark.parametrize(("what", "want"), [("state", 1), ("this attribute", 0), ("another attribute", 1),
                                            ("dotted", 1), ("derived", 1)])
def test_a_guard_on_an_attribute_covers_only_that_attribute(guard, what, want):
    for text in _shapes(guard, _READS[what]):
        assert _conversions(text) == want, text


@pytest.mark.parametrize("guard", ["has_value('sun.sun')", "is_number(states('sun.sun'))",
                                   "states('sun.sun') not in ['unavailable', 'unknown']",
                                   "states('sun.sun') != 'unavailable'", "'sun.sun' | has_value",
                                   "states.sun.sun.state != 'unknown'"])
@pytest.mark.parametrize(("what", "want"), [("state", 0), ("this attribute", 1), ("another attribute", 1),
                                            ("dotted", 1), ("derived", 1)])
def test_a_guard_on_the_state_covers_only_the_state(guard, what, want):
    for text in _shapes(guard, _READS[what]):
        assert _conversions(text) == want, text


def test_a_variable_holding_an_attribute_is_guarded_by_a_guard_on_that_attribute_only():
    f = "{% set a = state_attr('sun.sun', 'x') %}"
    assert _conversions(f + "{% if is_number(state_attr('sun.sun', 'x')) %}{{ a | float }}{% endif %}") == 0
    assert _conversions(f + "{% if has_value('sun.sun') %}{{ a | float }}{% endif %}") == 1
    assert _conversions(f + "{% if is_number(state_attr('sun.sun', 'y')) %}{{ a | float }}{% endif %}") == 1
    assert _conversions("{% set s = states('sun.sun') %}{% if has_value('sun.sun') %}{{ s | float }}{% endif %}") == 0
    assert _conversions("{% set s = states('sun.sun') %}"
                        "{% if is_number(state_attr('sun.sun', 'x')) %}{{ s | float }}{% endif %}") == 1


def test_a_finding_through_a_guarded_alias_keeps_its_conversion_name():
    from hass_lint.beyond import scan_jinja

    text = F + "{% if is_number(f) %}{{ f['t'] | float }}{% endif %}{% if is_number(f) %}{{ int(f['t']) }}{% endif %}"
    assert [c.name for c in scan_jinja(text, "t.jinja")[1]] == ["float", "int"]


# --- review round: a missing key is not in the list of missing states, and an id in a variable is its literal ---


@pytest.mark.parametrize("guard", ["{r} not in ['unknown', 'unavailable']", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable', none]", "{r} != 'unknown'"])
@pytest.mark.parametrize("sub", ["['t']", ".t"])
def test_not_in_and_not_equal_on_a_sub_item_are_not_guards(guard, sub):
    # A missing key is Undefined, which is not 'unavailable', so the test passes and the read raises.
    direct = f"{SD}{sub}"
    for text in _shapes(guard.format(r=direct), f"{direct} | float"):
        assert _conversions(text) == 1, text
    held = f"f{sub}"
    for text in _shapes(guard.format(r=held), f"{held} | float"):
        assert _conversions(F + text) == 1, text


def test_not_in_and_not_equal_still_guard_a_state_and_an_attribute():
    for guard in ["states('sun.sun') not in ['unknown', 'unavailable']", "states('sun.sun') != 'unavailable'"]:
        for text in _shapes(guard, "states('sun.sun') | float"):
            assert _conversions(text) == 0, text
    for text in _shapes(f"{SD} not in ['unknown', 'unavailable']", f"{SD} | float"):
        assert _conversions(text) == 0, text


def test_a_guard_on_an_attribute_of_an_id_held_in_a_variable_covers_the_same_attribute_written_with_the_id():
    x = "{% set x = 'sun.sun' %}"
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'v') | float }}{% endif %}") == 0
    assert _conversions(x + "{% if is_number(state_attr(x, \"v\")['t']) %}{{ state_attr('sun.sun', 'v')['t'] | float }}{% endif %}") == 0
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'w') | float }}{% endif %}") == 1
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'v')['t'] | float }}{% endif %}") == 1
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ states('sun.sun') | float }}{% endif %}") == 1
    assert _conversions("{% set x = 'moon.moon' %}"
                        "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'v') | float }}{% endif %}") == 1
