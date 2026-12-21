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


@pytest.mark.parametrize("guard", [f"{SD}['t'] is number", f"{SD}.t is number", f"{SD}[\"t\"] is number",
                                   f"{SD}['t'] is number and true", f"is_number({SD}.get('t'))",
                                   f"{SD}.get('t') is number"])
@pytest.mark.parametrize("read", [f"{SD}['t'] | float", f"{SD}.t | float", f"{SD}.get('t') | float"])
def test_a_guard_on_the_derived_value_itself_covers_it_however_the_item_is_written(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 0, text


# --- 0.8.4 (#17): is_number() of a sub-item raises when the key is missing ------------------------------------------
# HA's is_number is float(value), and float(Undefined) raises, so `is_number(d['t'])` and `d['t'] | is_number` raise
# before the conversion they guard (tests/test_t102_render.py renders each). `d['t'] is number` is false for Undefined
# and is the guard. `is_number(d.get('t'))` is false for a missing key, so it stays one.

@pytest.mark.parametrize("guard", [f"is_number({SD}['t'])", f"is_number( {SD} [ 't' ] )", f"is_number({SD}.t)",
                                   f"is_number({SD}[\"t\"])", f"{SD}['t'] | is_number", f"{SD}.t | is_number",
                                   f"is_number({SD}['t']) and true", f"is_number(({SD}['t']))"])
@pytest.mark.parametrize("read", [f"{SD}['t'] | float", f"{SD}.t | float", f"{SD}.get('t') | float"])
def test_is_number_of_a_sub_item_is_not_a_guard(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize("guard", [f"is_number({SD})", f"{SD} is number", f"{SD} | is_number",
                                   f"is_number(state_attr('sun.sun', 'x'))", "is_number(states('sun.sun'))",
                                   "has_value('sun.sun')"])
def test_is_number_of_a_whole_state_or_attribute_read_stays_a_guard(guard):
    read = {f"is_number({SD})": SD, f"{SD} is number": SD, f"{SD} | is_number": SD,
            "is_number(state_attr('sun.sun', 'x'))": "state_attr('sun.sun', 'x')"}.get(guard, "states('sun.sun')")
    for text in _shapes(guard, f"{read} | float"):
        assert _conversions(text) == 0, text


def test_is_number_of_a_state_object_s_state_stays_a_guard_but_not_of_its_attribute():
    for path in ("trigger.to_state", "trigger.from_state", "this"):
        for text in _shapes(f"is_number({path}.state)", f"{path}.state | float"):
            assert _conversions(text) == 0, text
        for text in _shapes(f"is_number({path}.attributes.t)", f"{path}.attributes.t | float"):
            assert _conversions(text) == 1, text
        for text in _shapes(f"{path}.attributes.t is number", f"{path}.attributes.t | float"):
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
    # a missing attribute through `states.` is undefined, not none, so `is not none` guards nothing (#20)
    for text in _shapes(f"{sd} is not none", f"{sd} | float"):
        assert _conversions(text) == 1, text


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
    f"{{{{ {SD}['t'] is number }}}}",
    f"{{{{ {SD}['t'] is number and true }}}}",
])
def test_availability_on_the_derived_value_guards_it(repo, capsys, test):
    _avail(repo, test, state=f"{{{{ {SD}['t'] | float }}}}")
    assert found(capsys) == []


@pytest.mark.parametrize("test", [f"{{{{ is_number({SD}['t']) }}}}", f"{{{{ is_number({SD}['t']) and true }}}}"])
def test_availability_is_number_on_the_derived_value_raises_for_a_missing_key_so_it_is_not_a_guard(repo, capsys, test):
    _avail(repo, test, state=f"{{{{ {SD}['t'] | float }}}}")
    assert len(found(capsys)) == 1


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
    (f"{SD}.t is number", f"{SD}['t'] | float"),
    (f"{SD}['t'] is number", f"{SD}.t | float"),
    (f"{SD}[\"t\"] is number", f"{SD}.t | float"),
    (f"{SD}['t'].u is number", f"{SD}.t['u'] | float"),
    (f"is_number({SD}.get('t'))", f"{SD}['t'] | float"),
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
    for text in _shapes(f"{SD}['{name}'] is number", f"{SD}.{name} | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"{SD}.{name} is number", f"{SD}['{name}'] | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"{SD}['{name}'] is number", f"{SD}['{name}'] | float"):
        assert _conversions(text) == 0, text
    for text in _shapes(f"{SD}.{name} is number", f"{SD}.{name} | float"):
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


@pytest.mark.parametrize("guard", ["f['t'] is number", "f.t is number", "is_number(f.get('t'))", "f.get('t') is number",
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


@pytest.mark.parametrize("guard", ["f['t'] | is_number", "is_number(f['t'])", "is_number( f [ 't' ] )", "is_number(f.t)",
                                   "is_number(f['t']) and f is not none"])
@pytest.mark.parametrize("read", _SUB_READS)
def test_is_number_of_a_sub_item_of_a_variable_is_not_a_guard(guard, read):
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
    assert _conversions(g + "{% if is_number(g) %}{{ g | float }}{% endif %}") == 1  # g may be Undefined: it raises (#17)
    assert _conversions(g + "{% if g | is_number %}{{ g | float }}{% endif %}") == 1
    assert _conversions(F + "{% set g = f.get('t') %}{% if is_number(g) %}{{ g | float }}{% endif %}") == 0
    assert _conversions(F + "{% set g = f.get('t') %}{% set h = g %}{% if is_number(h) %}{{ h | float }}{% endif %}") == 0
    assert _conversions(g + "{% set h = g %}{% if is_number(h) %}{{ h | float }}{% endif %}") == 1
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
    ("is_number(state_attr(x, 'd')['t'])", "state_attr(x, 'd')['t'] | float"),  # raises for a missing key (#17)
])
def test_a_guard_on_an_entity_id_held_in_a_variable_covers_only_what_it_tests(guard, read):
    for text in _shapes(guard, read):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize(("guard", "read"), [
    ("state_attr(x, 'd')['t'] is number", "state_attr(x, 'd')['t'] | float"),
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


def test_not_in_and_not_equal_still_guard_a_state():
    for guard in ["states('sun.sun') not in ['unknown', 'unavailable']", "states('sun.sun') != 'unavailable'",
                  "states.sun.sun.state not in ['unknown', 'unavailable']"]:
        for text in _shapes(guard, "states('sun.sun') | float"):
            assert _conversions(text) == 0, text
    s = "{% set s = states('sun.sun') %}"
    for guard in ["s not in ['unknown', 'unavailable']", "s != 'unavailable'", "s != 'unknown'"]:
        for text in _shapes(guard, "s | float"):
            assert _conversions(s + text) == 0, text


def test_a_guard_on_an_attribute_of_an_id_held_in_a_variable_covers_the_same_attribute_written_with_the_id():
    x = "{% set x = 'sun.sun' %}"
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'v') | float }}{% endif %}") == 0
    assert _conversions(x + "{% if state_attr(x, \"v\")['t'] is number %}{{ state_attr('sun.sun', 'v')['t'] | float }}{% endif %}") == 0
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'w') | float }}{% endif %}") == 1
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'v')['t'] | float }}{% endif %}") == 1
    assert _conversions(x + "{% if is_number(state_attr(x, 'v')) %}{{ states('sun.sun') | float }}{% endif %}") == 1
    assert _conversions("{% set x = 'moon.moon' %}"
                        "{% if is_number(state_attr(x, 'v')) %}{{ state_attr('sun.sun', 'v') | float }}{% endif %}") == 1


# --- 0.8.4 (#18): not in / != on an attribute, `is not none` on a variable, trigger.to_state.state, alias spellings -
# `not in ['unknown', 'unavailable']` and `!= 'unavailable'` are state tests: a missing attribute is none and a missing
# key is Undefined, neither is in the list, so the test passes and `float` raises (rendered in tests/test_t102_render.py).

_NOT_STATE = ["{r} not in ['unknown', 'unavailable']", "{r} != 'unavailable'", "{r} != 'unknown'",
              "{r} not in ['unknown', 'unavailable', 'none']", "{r} not in ['unknown', 'unavailable'] and true"]


@pytest.mark.parametrize("guard", _NOT_STATE)
@pytest.mark.parametrize("read", ["state_attr('sun.sun', 'x')", "states.sun.sun.attributes.x", "state_attr(x, 'x')",
                                  "states.sun.sun.attributes.d.t", "state_attr('sun.sun', 'd').t"])
def test_not_in_and_not_equal_on_an_attribute_read_are_not_guards(guard, read):
    for text in _shapes(guard.format(r=read), f"{read} | float"):
        assert _conversions(text) == 1, text


@pytest.mark.parametrize("guard", _NOT_STATE)
def test_not_in_and_not_equal_on_a_state_read_stay_guards(guard):
    for read in ("states('sun.sun')", "states.sun.sun.state"):
        for text in _shapes(guard.format(r=read), "states('sun.sun') | float"):
            assert _conversions(text) == 0, text
    for text in _shapes(guard.format(r="states(x)"), "states(x) | float"):
        assert _conversions(text) == 0, text


def test_the_else_of_an_in_test_on_an_attribute_is_not_guarded_but_on_a_state_it_is():
    attr = "{% if state_attr('sun.sun', 'x') in ['unknown', 'unavailable'] %}0{% else %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}"
    state = "{% if states('sun.sun') in ['unknown', 'unavailable'] %}0{% else %}{{ states('sun.sun') | float }}{% endif %}"
    assert _conversions(attr) == 1
    assert _conversions(state) == 0
    attr = "{% if state_attr('sun.sun', 'x') == 'unavailable' %}0{% else %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}"
    assert _conversions(attr) == 1


def test_not_in_on_a_variable_guards_it_when_it_holds_a_state_and_not_an_attribute():
    for test in ("{v} not in ['unknown', 'unavailable']", "{v} != 'unavailable'"):
        t = test.format(v="v")
        for text in _shapes(t, "v | float"):
            assert _conversions("{% set v = states('sun.sun') %}" + text) == 0, text
            assert _conversions("{% set v = state_attr('sun.sun', 'x') %}" + text) == 1, text
            assert _conversions("{% set w = states('sun.sun') %}{% set v = w %}" + text) == 0, text
            assert _conversions("{% set w = state_attr('sun.sun', 'x') %}{% set v = w %}" + text) == 1, text


def test_an_availability_test_with_not_in_on_an_attribute_does_not_guard_it(repo, capsys):
    _avail(repo, f"{{{{ {SR} not in ['unknown', 'unavailable'] }}}}", state=f"{{{{ {SR} | float }}}}")
    assert len(found(capsys)) == 1


def test_an_availability_test_with_not_in_on_the_state_still_guards_the_state(repo, capsys):
    _avail(repo, "{{ states('sun.sun') not in ['unknown', 'unavailable'] }}", state="{{ states('sun.sun') | float }}")
    assert found(capsys) == []


@pytest.mark.parametrize("guard", ["f is not none", "f != none", "f != None", "f is not none and true",
                                   "x and f is not none"])
def test_is_not_none_on_a_variable_holding_an_attribute_guards_it(guard):
    f = "{% set f = state_attr('sun.sun', 'x') %}"
    for text in _shapes(guard, "f | float"):
        assert _conversions(f + text) == 0, text
        assert _conversions(f + text.replace("f | float", "float(f)")) == 0, text


def test_is_not_none_on_a_variable_is_the_same_as_the_direct_form_and_no_more():
    f = "{% set f = state_attr('sun.sun', 'x') %}"
    direct = "{% if state_attr('sun.sun', 'x') is not none %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}"
    assert _conversions(direct) == 0
    # the else of `is none`, as for the direct form
    assert _conversions(f + "{% if f is none %}0{% else %}{{ f | float }}{% endif %}") == 0
    assert _conversions(f + "{% if f is not none %}{{ f | float }}{% endif %}") == 0
    # not a guard: a state is never none, a sub-item may be Undefined, `or`, another variable or another attribute
    assert _conversions("{% set s = states('sun.sun') %}{% if s is not none %}{{ s | float }}{% endif %}") == 1
    assert _conversions(f + "{% if f is not none %}{{ f['t'] | float }}{% endif %}") == 1
    assert _conversions(f + "{% if f is not none %}{{ f.t | float }}{% endif %}") == 1
    assert _conversions("{% set g = state_attr('sun.sun', 'x')['t'] %}{% if g is not none %}{{ g | float }}{% endif %}") == 1
    assert _conversions(f + "{% if x or f is not none %}{{ f | float }}{% endif %}") == 1
    assert _conversions(f + "{% if f is none %}{{ f | float }}{% endif %}") == 1
    assert _conversions(f + "{% if not (f is not none) %}{{ f | float }}{% endif %}") == 1
    assert _conversions(f + "{% set h = state_attr('sun.sun', 'y') %}{% if h is not none %}{{ f | float }}{% endif %}") == 1
    assert _conversions(f + "{% if f is not none %}{{ state_attr('sun.sun', 'y') | float }}{% endif %}") == 1
    assert _conversions(f + "{% if f is not none %}{{ states('sun.sun') | float }}{% endif %}") == 1
    # a guard on the variable covers the attribute written directly, and the other way round (already so for is_number)
    assert _conversions(f + "{% if f is not none %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}") == 0
    assert _conversions(f + "{% if state_attr('sun.sun', 'x') is not none %}{{ f | float }}{% endif %}") == 0


@pytest.mark.parametrize("path", ["trigger.to_state", "trigger.from_state", "this"])
@pytest.mark.parametrize("guard", ["{p}.state not in ['unknown', 'unavailable']", "{p}.state != 'unavailable'",
                                   "{p}.state != 'unknown'"])
def test_not_in_on_the_state_of_a_state_object_guards_its_state(path, guard):
    for text in _shapes(guard.format(p=path), f"{path}.state | float"):
        assert _conversions(text) == 0, text
    # near misses: another object, its attributes, an attribute's own not-in
    other = "trigger.from_state" if path == "trigger.to_state" else "trigger.to_state"
    for text in _shapes(guard.format(p=other), f"{path}.state | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(guard.format(p=path), f"{path}.attributes.t | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(guard.format(p=f"{path}.attributes.t"), f"{path}.attributes.t | float"):
        assert _conversions(text) == 1, text


def test_a_not_in_test_in_a_trigger_template_entity_s_availability_guards_its_state(repo, capsys):
    repo("""
        template:
          - trigger:
              - platform: state
                entity_id: sun.sun
            sensor:
              - name: Example
                availability: "{{ trigger.to_state.state not in ['unknown', 'unavailable'] }}"
                state: "{{ trigger.to_state.state | float }}"
    """)
    assert found(capsys) == []


# An id held in a variable and the literal id are the same id, written either way round and spelled `x`, `('x')` or
# `'x' | lower`. Reassigning the variable between the guard and the read is a known limit, not followed.

@pytest.mark.parametrize("held", ["'sun.sun'", "('sun.sun')", "'sun.sun' | lower", "(\"sun.sun\")", "( 'sun.sun' | lower )"])
def test_an_id_held_in_a_variable_is_the_literal_id_however_it_is_spelled(held):
    x = f"{{% set x = {held} %}}"
    for guard, read in [
        ("state_attr(x, 'v') is not none", "state_attr('sun.sun', 'v') | float"),
        ("state_attr('sun.sun', 'v') is not none", "state_attr(x, 'v') | float"),
        ("is_number(state_attr('sun.sun', 'v'))", "state_attr(x, 'v') | float"),
        ("state_attr('sun.sun', 'v')['t'] is number", "state_attr(x, 'v')['t'] | float"),
        ("has_value('sun.sun')", "states(x) | float"),
        ("has_value(x)", "states('sun.sun') | float"),
    ]:
        for text in _shapes(guard, read):
            assert _conversions(x + text) == 0, (held, text)
    for guard, read in [  # near misses: another id, another attribute, an attribute is not the state
        ("state_attr('moon.moon', 'v') is not none", "state_attr(x, 'v') | float"),
        ("state_attr('sun.sun', 'w') is not none", "state_attr(x, 'v') | float"),
        ("state_attr('sun.sun', 'v')['t'] is number", "state_attr(x, 'v') | float"),
        ("state_attr('sun.sun', 'v') is not none", "state_attr(x, 'v')['t'] | float"),
        ("has_value('moon.moon')", "states(x) | float"),
        ("has_value('sun.sun')", "state_attr(x, 'v') | float"),
        ("state_attr(x, 'v') is not none", "state_attr('moon.moon', 'v') | float"),
    ]:
        for text in _shapes(guard, read):
            assert _conversions(x + text) == 1, (held, text)


@pytest.mark.parametrize("held", ["'moon.moon' | lower", "('moon.moon')", "'sun.sun' | upper", "'sun.' ~ 'sun'", "y"])
def test_an_id_held_in_a_variable_that_is_not_the_literal_id_is_not_it(held):
    x = f"{{% set x = {held} %}}"
    for guard, read in [("state_attr('sun.sun', 'v') is not none", "state_attr(x, 'v') | float"),
                        ("state_attr(x, 'v') is not none", "state_attr('sun.sun', 'v') | float"),
                        ("has_value('sun.sun')", "states(x) | float")]:
        for text in _shapes(guard, read):
            assert _conversions(x + text) == 1, (held, text)


def test_reassigning_an_id_variable_between_the_guard_and_the_read_drops_the_guard():
    # The guard covered `sun.sun`; x then moves to `moon.moon`, so the read of `moon.moon` is not covered (0.8.5, #18).
    text = ("{% set x = 'sun.sun' %}{% if state_attr(x, 'v') is not none %}{% set x = 'moon.moon' %}"
            "{{ state_attr('moon.moon', 'v') | float }}{% endif %}")
    assert _conversions(text) == 1
    text = ("{% set x = 'sun.sun' %}{% if state_attr(x, 'v') is not none %}{% set x = 'moon.moon' %}"
            "{{ state_attr(x, 'v') | float }}{% endif %}")
    assert _conversions(text) == 1


# --- 0.8.4 fix round: a key named `state`, `none` in the list, `states.` attribute paths, .get chains ---------------
# Each claim is rendered in tests/test_t102_render.py.

@pytest.mark.parametrize("guard", ["{r} != 'unavailable'", "{r} not in ['unknown', 'unavailable']", "is_number({r})",
                                   "{r} | is_number"])
@pytest.mark.parametrize("read", ["f.state", "f['state']", "this.attributes.state", "trigger.to_state.attributes.state",
                                  "trigger.from_state.attributes.state"])
def test_a_key_named_state_is_a_sub_item_not_a_state_object_s_state(guard, read):
    # `.state` is a state object's own and always there; after `.attributes`, or on a variable, it is a key.
    for text in _shapes(guard.format(r=read), f"{read} | float"):
        assert _conversions(F + text) == 1, text


@pytest.mark.parametrize("path", ["trigger.to_state", "trigger.from_state", "this", "trigger.event.data.new_state"])
@pytest.mark.parametrize("guard", ["{r} != 'unavailable'", "{r} not in ['unknown', 'unavailable']", "is_number({r})",
                                   "{r} | is_number", "{r} is number"])
def test_the_state_of_a_state_object_is_a_guard_subject(path, guard):
    for text in _shapes(guard.format(r=f"{path}.state"), f"{path}.state | float"):
        assert _conversions(text) == 0, text


_NONE_LISTS = ["['unknown', 'unavailable', none]", "['unknown', 'unavailable', None]", "[none, 'unknown', 'unavailable']"]


@pytest.mark.parametrize("items", _NONE_LISTS)
def test_a_list_with_none_guards_a_state_attr_read_as_is_not_none_does(items):
    a = "state_attr('sun.sun', 'x')"
    for text in _shapes(f"{a} not in {items}", f"{a} | float"):
        assert _conversions(text) == 0, text
    for text in _shapes(f"state_attr(x, 'x') not in {items}", "state_attr(x, 'x') | float"):
        assert _conversions(text) == 0, text
    assert _conversions(f"{{% if {a} in {items} %}}0{{% else %}}{{{{ {a} | float }}}}{{% endif %}}") == 0
    for text in _shapes(f"v not in {items}", "v | float"):
        assert _conversions(f"{{% set v = {a} %}}" + text) == 0, text
        assert _conversions("{% set v = states('sun.sun') %}" + text) == 0, text


@pytest.mark.parametrize("items", _NONE_LISTS)
def test_a_list_with_none_does_not_guard_what_is_undefined_when_missing(items):
    for read in ("states.sun.sun.attributes.x", "states.sun.sun.attributes.d.t", "state_attr('sun.sun', 'd').t"):
        if "state_attr" in read:
            continue  # not a subject the not-in test reads
        for text in _shapes(f"{read} not in {items}", f"{read} | float"):
            assert _conversions(text) == 1, text
    for text in _shapes(f"f['t'] not in {items}", "f['t'] | float"):
        assert _conversions(F + text) == 1, text
    for text in _shapes(f"f.t not in {items}", "f.t | float"):
        assert _conversions(F + text) == 1, text
    for text in _shapes(f"v not in {items}", "v | float"):
        assert _conversions("{% set v = states.sun.sun.attributes.x %}" + text) == 1, text
        assert _conversions(F + "{% set v = f['t'] %}" + text) == 1, text


def test_a_string_none_in_the_list_is_not_none():
    a = "state_attr('sun.sun', 'x')"
    for text in _shapes(f"{a} not in ['unknown', 'unavailable', 'none']", f"{a} | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"{a} not in ['unknown', 'unavailable', NONE]", f"{a} | float"):  # an undefined name
        assert _conversions(text) == 1, text


def test_a_list_with_none_in_a_template_entity_s_availability_guards_the_attribute(repo, capsys):
    _avail(repo, f"{{{{ {SR} not in ['unknown', 'unavailable', none] }}}}", state=f"{{{{ {SR} | float }}}}")
    assert found(capsys) == []


def test_availability_with_none_in_the_list_does_not_guard_a_states_attribute_path(repo, capsys):
    path = "states.sun.sun.attributes.next_rising"
    _avail(repo, f"{{{{ {path} not in ['unknown', 'unavailable', none] }}}}", state=f"{{{{ {path} | float }}}}")
    assert len(found(capsys)) == 1


@pytest.mark.parametrize("guard", ["{v} is not none", "{v} != none", "{v} not in ['unknown', 'unavailable', none]"])
def test_a_variable_set_from_a_states_attribute_path_is_not_guarded_by_is_not_none(guard):
    # `states.x.y.attributes.a` is undefined when missing: not none, and not in the list
    for text in _shapes(guard.format(v="f"), "f | float"):
        assert _conversions("{% set f = states.sun.sun.attributes.a %}" + text) == 1, text
        assert _conversions("{% set f = state_attr('sun.sun', 'a') %}" + text) == 0, text


@pytest.mark.parametrize("path", ["states.sun.sun.attributes.z", "states.sun.sun.attributes.d.t"])
@pytest.mark.parametrize("guard", ["{r} is not none", "{r} != none", "{r} != None", "is_number({r})", "{r} | is_number"])
def test_an_attribute_path_through_states_is_not_guarded_by_none_or_is_number(path, guard):
    # #20: it is undefined, not none, when missing; `is number` is false for it
    for text in _shapes(guard.format(r=path), f"{path} | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(f"{path} is number", f"{path} | float"):
        assert _conversions(text) == 0, text


def test_availability_is_not_none_on_a_states_attribute_path_is_not_a_guard(repo, capsys):
    path = "states.sun.sun.attributes.next_rising"
    _avail(repo, f"{{{{ {path} is not none }}}}", state=f"{{{{ {path} | float }}}}")
    assert len(found(capsys)) == 1
    _avail(repo, f"{{{{ {SR} is not none }}}}", state=f"{{{{ {SR} | float }}}}")
    assert found(capsys) == []


@pytest.mark.parametrize("guard", ["is_number(f['t'].get('u'))", "is_number(f.t.get('u'))", "is_number(f['t'].u)",
                                   "is_number(d.get('t').get('u'))"])
def test_get_after_a_sub_item_is_not_safe_for_a_missing_key(guard):
    # `f['t']` is undefined when t is missing, and calling `.get` on it raises; `d.get('t')` is none, and `.get` on it raises.
    read = "f['t'] | float" if "d.get" not in guard else "d.get('t').get('u') | float"
    for text in _shapes(guard, read.replace("f['t']", "f['t'].get('u')")):
        assert _conversions(F + "{% set d = f %}" + text) == 1, text


@pytest.mark.parametrize("guard", ["is_number(f.get('t'))", "is_number(state_attr('sun.sun', 'd').get('t'))",
                                   "is_number(this.attributes.get('t'))", "is_number(trigger.to_state.attributes.get('t'))"])
def test_get_on_a_base_that_exists_stays_a_guard(guard):
    read = guard[len("is_number("):-1]
    for text in _shapes(guard, f"{read} | float"):
        assert _conversions(F + text) == 0, text


_X = "{% set x = 'sun.sun' %}"
_SET_BAD = "{% set x = 'moon.moon' %}"


@pytest.mark.parametrize("assign", [_SET_BAD, "{%- set x = 'moon.moon' -%}", "{%+ set x = 'moon.moon' +%}",
                                    "{%- set x = 'moon.moon' %}", "{% set x = ('moon.moon') %}",
                                    "{% if c %}{% set x = 'moon.moon' %}{% endif %}",
                                    "{% if c %}{% else %}{% set x = 'moon.moon' %}{% endif %}",
                                    "{% if c %}{% if d %}{% set x = 'moon.moon' %}{% endif %}{% endif %}"])
@pytest.mark.parametrize("guard", ["has_value(x)", "is_number(states(x))", "states(x) is number",
                                   "states(x) not in ['unknown', 'unavailable']", "has_value(x) and c"])
def test_an_id_variable_set_again_after_the_guard_is_not_covered(assign, guard):
    # The assignment may sit in a nested branch or loop: any set between the guard and the read drops the guard.
    text = _X + f"{{% if {guard} %}}" + assign + "{{ states(x) | float }}{% endif %}"
    assert _conversions(text) == 1, text
    assert _conversions(_X + f"{{% if {guard} %}}{{{{ states(x) | float }}}}{assign}{{% endif %}}") == 0  # set after the read


@pytest.mark.parametrize("assign", ["{% set x = 'sun.sun' %}", "{%- set x = ('sun.sun') -%}", "{% set x = 'SUN.sun' %}",
                                    "{% set y = 'moon.moon' %}"])
def test_an_id_variable_set_to_the_same_id_after_the_guard_stays_covered(assign):
    text = _X + "{% if has_value(x) %}" + assign + "{{ states(x) | float }}{% endif %}"
    assert _conversions(text) == 0, text


@pytest.mark.parametrize("branches", [
    "{% if not is_number(v) %}{% set v = 0 %}{% else %}{{ v | float }}{% endif %}",
    "{% if not is_number(v) %}{% set v = 0 %}{% elif v | float > 3 %}big{% endif %}",
    "{% if v in ['unknown', 'unavailable'] %}{% set v = 0 %}{% else %}{{ v | float }}{% endif %}",
    "{% if v in ['unknown', 'unavailable'] %}{% set v = 0 %}{% elif true %}{% set w = 1 %}{% else %}{{ v | float }}{% endif %}",
    "{% if is_number(v) %}{% if c %}{% set v = 0 %}{% elif v | float > 1 %}x{% endif %}{% endif %}",
    "{% if is_number(v) %}{% if c %}{% set v = 0 %}{% else %}{{ v | float }}{% endif %}{% endif %}",
])
def test_a_set_in_an_earlier_branch_does_not_reach_a_later_elif_or_else(branches):
    # the branches never both run, so what the earlier tests guard (by being false, or true) still holds
    assert _conversions("{% set v = states('sun.sun') %}" + branches) == 0, branches


@pytest.mark.parametrize("branches", [
    "{% if has_value(y) %}{% if c %}{% set y = 'moon.moon' %}{% else %}{% endif %}{{ states(y) | float }}{% endif %}",
    "{% if has_value(y) %}{% if c %}{% else %}{% set y = 'moon.moon' %}{% endif %}{{ states(y) | float }}{% endif %}",
    "{% if has_value(y) %}{% if c %}{% elif d %}{% set y = 'moon.moon' %}{% endif %}{{ states(y) | float }}{% endif %}",
    "{% if has_value(y) %}{% if c %}{% set y = 'moon.moon' %}{% endif %}{% if d %}{{ states(y) | float }}{% endif %}{% endif %}",
    "{% if has_value(y) %}{% if c %}{% else %}{% set y = 'moon.moon' %}{{ states(y) | float }}{% endif %}{% endif %}",
])
def test_a_set_in_a_branch_drops_the_guard_in_that_branch_and_after_the_whole_if(branches):
    assert _conversions("{% set y = 'sun.sun' %}" + branches) == 1, branches


@pytest.mark.parametrize("loop", ["{% for i in [1] %}{% set y = 'moon.moon' %}{% endfor %}",
                                  "{% for y in ids %}{{ y }}{% endfor %}",
                                  "{% for i in [1] %}{% if c %}{% set y = 'moon.moon' %}{% endif %}{% endfor %}"])
def test_a_set_or_a_loop_variable_does_not_leave_the_for_loop(loop):
    # Jinja scopes both to the loop, so the guard still holds after endfor ...
    text = "{% set y = 'sun.sun' %}{% if has_value(y) %}" + loop + "{{ states(y) | float }}{% endif %}"
    assert _conversions(text) == 0, text
    # ... and inside an enclosing if the loop closes: a set in an if in the loop is gone too
    text = "{% set y = 'sun.sun' %}{% if has_value(y) %}{% if c %}" + loop + "{% endif %}{{ states(y) | float }}{% endif %}"
    assert _conversions(text) == 0, text


@pytest.mark.parametrize(("body", "count"), [
    ("{% set y = 'moon.moon' %}{{ states(y) | float }}", 1),
    ("{% for y in ids %}{{ states(y) | float }}{% endfor %}", 1),
    ("{% for i in [1] %}{% set y = 'moon.moon' %}{{ states(y) | float }}{% endfor %}", 1),
    ("{% for i in [1] %}{% set y = 'moon.moon' %}{% endfor %}{{ states(y) | float }}", 0),
])
def test_a_set_or_a_loop_variable_inside_the_loop_drops_the_guard_for_the_rest_of_the_loop(body, count):
    text = "{% set y = 'sun.sun' %}{% if has_value(y) %}" + body + "{% endif %}"
    assert _conversions(text) == count, text


def test_a_set_inside_a_macro_does_not_drop_a_guard_that_encloses_the_macro():
    text = ("{% set y = 'sun.sun' %}{% if has_value(y) %}{% macro mm() %}{% set y = 'moon.moon' %}{% endmacro %}"
            "{{ states(y) | float }}{% endif %}")
    assert _conversions(text) == 0
    # inside the macro, a guard and a set of its own work as anywhere
    text = ("{% macro mm(y) %}{% if has_value(y) %}{% set y = 'moon.moon' %}{{ states(y) | float }}{% endif %}{% endmacro %}")
    assert _conversions(text) == 1


def test_a_set_in_an_if_inside_a_macro_does_not_drop_a_guard_outside_the_macro():
    text = ("{% set y = 'sun.sun' %}{% if has_value(y) %}{% macro mm() %}{% if c %}{% set y = 'moon.moon' %}{% endif %}"
            "{% endmacro %}{{ states(y) | float }}{% endif %}")
    assert _conversions(text) == 0
    # in the macro's own scope the if still leaks to the read after it
    text = ("{% macro mm(y) %}{% if has_value(y) %}{% if c %}{% set y = 'moon.moon' %}{% endif %}{{ states(y) | float }}"
            "{% endif %}{% endmacro %}")
    assert _conversions(text) == 1


@pytest.mark.parametrize("block", ["{% call m() %}@{% endcall %}", "{% with %}@{% endwith %}",
                                   "{% filter upper %}@{% endfilter %}", "{%- filter upper -%}@{%- endfilter -%}"])
def test_a_set_inside_a_call_with_or_filter_block_does_not_leave_it(block):
    # Jinja scopes a set in these blocks to the block, as in a loop: the guard holds after it, not inside it
    inner = "{% set y = 'moon.moon' %}"
    text = "{% set y = 'sun.sun' %}{% if has_value(y) %}" + block.replace("@", inner) + "{{ states(y) | float }}{% endif %}"
    assert _conversions(text) == 0, text
    text = "{% set y = 'sun.sun' %}{% if has_value(y) %}" + block.replace("@", inner + "{{ states(y) | float }}") + "{% endif %}"
    assert _conversions(text) == 1, text


@pytest.mark.parametrize("bind", ["{% for y in ids %}@{% endfor %}", "{% with y = 'moon.moon' %}@{% endwith %}"])
def test_a_set_to_a_literal_inside_a_binding_is_not_the_value_the_name_had_before(bind):
    # the guard tests the loop item (or the with value), then y moves to sun.sun: not the same value
    inner = "{% if has_value(y) %}{% set y = 'sun.sun' %}{{ states(y) | float }}{% endif %}"
    assert _conversions("{% set y = 'sun.sun' %}" + bind.replace("@", inner)) == 1


def test_a_set_before_the_guard_or_after_the_block_does_not_drop_it():
    assert _conversions("{% set x = 'moon.moon' %}{% set x = 'sun.sun' %}{% if has_value(x) %}{{ states(x) | float }}{% endif %}") == 0
    assert _conversions(_X + "{% if has_value(x) %}{{ states(x) | float }}{% endif %}{% set x = 'moon.moon' %}") == 0
    # an elif/else branch keeps what its own test guards
    assert _conversions(_X + "{% if c %}{% set x = 'moon.moon' %}{% elif has_value(x) %}{{ states(x) | float }}{% endif %}") == 0


def test_a_value_variable_reassigned_inside_the_guarded_branch_drops_the_guard():
    # The guard on the variable held the value it had when the test ran (0.8.5, #18).
    text = ("{% set a = state_attr('sun.sun', 'x') %}{% if a is not none %}{% set a = state_attr('sun.sun', 'y') %}"
            "{{ a | float }}{% endif %}")
    assert _conversions(text) == 1
    text = ("{% set a = states('sun.sun') %}{% if is_number(a) %}{% set a = states('moon.moon') %}{{ a | float }}{% endif %}")
    assert _conversions(text) == 1
    # a macro-level guard or a different variable is untouched
    text = ("{% set a = states('sun.sun') %}{% if is_number(a) %}{% set b = states('moon.moon') %}{{ a | float }}{% endif %}")
    assert _conversions(text) == 0


def test_a_guard_key_names_the_variable_it_is_about():
    from hass_lint.beyond import _guard_name

    for key in ("n:x", "ns:x", "nn:x", "in:x", "ds:x", "nx:x:.state", "a:x:'v'", "x:x:'v':.t"):
        assert _guard_name(key) == "x", key
    for key in ("e:sun.sun", "a:sun.sun:v", "x:sun.sun:d:.t", "nx:trigger.to_state:.state", "av:sun.sun"):
        assert _guard_name(key) == "", key


# --- 0.8.4 fix round 2: filtered variables, `*_state` names that are not state objects, states.x.y.state -------------

_FILTERED = ["state_attr('sun.sun', 'x') | replace(',', '.')", "state_attr('sun.sun', 'x') | string",
             "state_attr('sun.sun', 'x') | trim", "state_attr('sun.sun', 'x') ~ ''", "(state_attr('sun.sun', 'x') | string)"]


@pytest.mark.parametrize("origin", _FILTERED)
@pytest.mark.parametrize("guard", ["a is not none", "a != none", "a not in ['unknown', 'unavailable', none]"])
def test_a_variable_set_from_a_filtered_attribute_is_not_guarded_by_none(origin, guard):
    # a missing attribute is none; through a filter it is the string 'None', which passes the test and raises in float
    for text in _shapes(guard, "a | float"):
        assert _conversions(f"{{% set a = {origin} %}}" + text) == 1, text
        assert _conversions("{% set a = state_attr('sun.sun', 'x') %}" + text) == 0, text  # the bare form
        assert _conversions("{% set a = (state_attr('sun.sun', 'x')) %}" + text) == 0, text
        assert _conversions("{% set b = state_attr('sun.sun', 'x') %}{% set a = b %}" + text) == 0, text


@pytest.mark.parametrize("name", ["battery_state", "my_state", "last_state", "old_state"])
@pytest.mark.parametrize("guard", ["{r} not in ['unknown', 'unavailable']", "{r} != 'unavailable'", "is_number({r})",
                                   "{r} | is_number"])
def test_a_variable_named_something_state_is_not_a_state_object(name, guard):
    f = f"{{% set {name} = state_attr('sun.sun', 'd') %}}"
    for text in _shapes(guard.format(r=f"{name}.state"), f"{name}.state | float"):
        assert _conversions(f + text) == 1, text
    g = "{% set f = state_attr('sun.sun', 'd') %}"
    for text in _shapes(guard.format(r=f"f.{name}.state"), f"f.{name}.state | float"):
        assert _conversions(g + text) == 1, text


@pytest.mark.parametrize("guard", ["is_number({r})", "{r} | is_number", "{r} is number", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable']"])
def test_the_state_of_a_states_object_is_a_guard_subject(guard):
    # T102 assumes the entity exists (R301 checks it), so `states.x.y.state` is always there
    r = "states.sun.sun.state"
    for text in _shapes(guard.format(r=r), f"{r} | float"):
        assert _conversions(text) == 0, text
    s = "{% set s = states.sun.sun.state %}"
    for text in _shapes(guard.format(r="s"), "s | float"):
        assert _conversions(s + text) == 0, text
    # near misses: another entity, an attribute of the same entity
    for text in _shapes(guard.format(r="states.moon.moon.state"), f"{r} | float"):
        assert _conversions(text) == 1, text
    for text in _shapes(guard.format(r=r), "states.sun.sun.attributes.a | float"):
        assert _conversions(text) == 1, text


# --- 0.8.4 fix round 3: `<name>.state` is a state object's state unless the variable holds an attribute -------------

_STATE_NAME_GUARDS = ["is_number({r})", "{r} | is_number", "{r} is number", "{r} != 'unavailable'",
                      "{r} not in ['unknown', 'unavailable']"]


@pytest.mark.parametrize("name", ["new_state", "entity_state", "my_state"])
@pytest.mark.parametrize("guard", _STATE_NAME_GUARDS)
@pytest.mark.parametrize("origin", ["", "{% set NAME = states.sun.sun %}", "{% set NAME = trigger.to_state %}",
                                    "{% set NAME = this %}", "{% set other = states.sun.sun %}{% set NAME = other %}"])
def test_the_state_of_a_macro_parameter_or_a_variable_holding_a_state_object_is_a_guard_subject(name, guard, origin):
    # a macro parameter has no set (its origin is unseen), and `states.x.y` or `trigger.to_state` is a state object
    for text in _shapes(guard.format(r=f"{name}.state"), f"{name}.state | float"):
        assert _conversions(origin.replace("NAME", name) + text) == 0, text
    # near misses: the guard is on another variable, or on a key
    for text in _shapes(guard.format(r="other_state.state"), f"{name}.state | float"):
        assert _conversions(origin.replace("NAME", name) + text) == 1, text
    for text in _shapes(guard.format(r=f"{name}.attributes.state"), f"{name}.state | float"):
        assert _conversions(origin.replace("NAME", name) + text) == 1, text


@pytest.mark.parametrize("name", ["new_state", "battery_state"])
@pytest.mark.parametrize("guard", ["is_number({r})", "{r} | is_number", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable']"])
@pytest.mark.parametrize("origin", ["{% set NAME = state_attr('sun.sun', 'd') %}",
                                    "{% set NAME = states.sun.sun.attributes.d %}",
                                    "{% set other = state_attr('sun.sun', 'd') %}{% set NAME = other %}"])
def test_the_state_of_a_variable_holding_an_attribute_is_a_key_that_may_be_missing(name, guard, origin):
    for text in _shapes(guard.format(r=f"{name}.state"), f"{name}.state | float"):
        assert _conversions(origin.replace("NAME", name) + text) == 1, text
    # twin: a guard that is safe for a missing key
    for text in _shapes(f"{name}.state is number", f"{name}.state | float"):
        assert _conversions(origin.replace("NAME", name) + text) == 0, text


# --- 0.8.4 fix round 4: only a macro parameter or a real state object has a `.state` ------------------------------

@pytest.mark.parametrize("guard", ["is_number({r})", "{r} | is_number", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable']"])
@pytest.mark.parametrize("origin", [
    "states.sun.sun.attributes", "this.attributes", "trigger.to_state.attributes",
    "state_attr('sun.sun', 'd') | default({})", "state_attr('sun.sun', 'd') or {}", "{'a': 1}", "states('sun.sun')",
    "state_attr('sun.sun', 'd') | replace('a', 'b')", "x.attributes",
])
def test_a_variable_named_something_state_set_from_anything_but_a_state_object_has_a_key_state(guard, origin):
    # each origin is a mapping or a plain value: `.state` of it is a key, and may be missing
    for text in _shapes(guard.format(r="g_state.state"), "g_state.state | float"):
        assert _conversions(f"{{% set g_state = {origin} %}}" + text) == 1, (origin, text)
    for text in _shapes(guard.format(r="g_state.state"), "g_state.state | float"):  # chained through a variable
        assert _conversions(f"{{% set o = {origin} %}}{{% set g_state = o %}}" + text) == 1, (origin, text)


@pytest.mark.parametrize("guard", ["is_number({r})", "{r} != 'unavailable'", "{r} not in ['unknown', 'unavailable']"])
@pytest.mark.parametrize("origin", ["states.sun.sun", "trigger.to_state", "trigger.from_state", "this",
                                    "trigger.event.data.new_state", "(states.sun.sun)"])
def test_a_variable_named_something_state_set_from_a_state_object_has_a_state(guard, origin):
    for text in _shapes(guard.format(r="g_state.state"), "g_state.state | float"):
        assert _conversions(f"{{% set g_state = {origin} %}}" + text) == 0, (origin, text)
        assert _conversions(f"{{% set o = {origin} %}}{{% set g_state = o %}}" + text) == 0, (origin, text)


# --- 0.8.4 fix round 5: one element of expand(), and an inline if of state objects -------------------------------

@pytest.mark.parametrize("guard", ["is_number({r})", "{r} | is_number", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable']"])
@pytest.mark.parametrize("origin", [
    "expand('sun.sun') | first", "expand('sun.sun') | last", "expand('sun.sun', 'sun.moon')[0]", "(expand('sun.sun') | first)",
    "states.sun.sun if c else states.sun.moon", "(states.sun.sun if c else this)",
    "states.sun.sun if c else (states.sun.moon if d else this)", "expand(states.sun.sun) | first",
])
def test_one_element_of_expand_and_an_inline_if_of_state_objects_have_a_state(guard, origin):
    for text in _shapes(guard.format(r="n_state.state"), "n_state.state | float"):
        assert _conversions(f"{{% set n_state = {origin} %}}" + text) == 0, (origin, text)


@pytest.mark.parametrize("guard", ["is_number({r})", "{r} != 'unavailable'", "{r} not in ['unknown', 'unavailable']"])
@pytest.mark.parametrize("origin", [
    "expand('sun.sun') | map(attribute='attributes') | first", "expand('sun.sun') | list", "expand('sun.sun')",
    "expand('sun.sun') | first | string", "states.sun.sun if c else states.sun.moon.attributes",
    "state_attr('sun.sun', 'd') if c else states.sun.moon", "states.sun.sun if c", "states.sun.sun if c else {}",
])
def test_anything_else_taken_out_of_expand_or_an_inline_if_is_not_proved_a_state_object(guard, origin):
    for text in _shapes(guard.format(r="n_state.state"), "n_state.state | float"):
        assert _conversions(f"{{% set n_state = {origin} %}}" + text) == 1, (origin, text)


# --- 0.8.6: .state of a state-object variable (#22), a guard outside a macro (#23) -------------------------------

_OBJECTS = ["states.sun.sun", "(states.sun.sun)", "trigger.to_state", "trigger.from_state", "this",
            "trigger.event.data.new_state"]


@pytest.mark.parametrize("origin", _OBJECTS)
def test_state_of_a_variable_holding_a_state_object_is_a_value_read_from_state(origin):
    # the same as `states.sun.sun.state | float`, which is reported
    assert _conversions(f"{{% set s = {origin} %}}{{{{ s.state | float }}}}") == 1
    assert _conversions(f"{{% set s = {origin} %}}{{{{ s.state | int }}}}") == 1
    assert _conversions(f"{{% set s = {origin} %}}{{{{ float(s.state) }}}}") == 1
    assert _conversions(f"{{% set s = {origin} %}}{{{{ s.state | float(0) }}}}") == 0


@pytest.mark.parametrize("guard", ["is_number({r})", "{r} | is_number", "{r} is number", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable']"])
@pytest.mark.parametrize("origin", _OBJECTS)
def test_a_guard_on_the_state_of_a_variable_holding_a_state_object_covers_it(guard, origin):
    for text in _shapes(guard.format(r="s.state"), "s.state | float"):
        assert _conversions(f"{{% set s = {origin} %}}" + text) == 0, (origin, text)


def test_a_guard_on_the_entity_covers_a_state_read_through_a_variable():
    assert _conversions("{% set s = states.sun.sun %}{% if has_value('sun.sun') %}{{ s.state | float }}{% endif %}") == 0
    assert _conversions("{% set s = states.sun.sun %}{% if has_value('moon.moon') %}{{ s.state | float }}{% endif %}") == 1


def test_a_state_object_variable_set_again_drops_the_guard_on_its_state():
    base = "{% set s = states.sun.sun %}{% if is_number(s.state) %}"
    assert _conversions(base + "{% set s = states.moon.moon %}{{ s.state | float }}{% endif %}") == 1
    assert _conversions(base + "{% set s = states.sun.sun %}{{ s.state | float }}{% endif %}") == 0  # the same object
    assert _conversions(base + "{{ s.state | float }}{% set s = states.moon.moon %}{% endif %}") == 0  # after the read


@pytest.mark.parametrize(("origin", "count"), [("state_attr('sun.sun', 'd')", 1), ("states.sun.sun.attributes", 0),
                                                ("this.attributes", 0), ("expand('sun.sun') | map(attribute='state') | first", 0),
                                                ("x", 0), ("{}", 0), ("states.sun.sun | string", 0)])
def test_state_of_a_variable_set_from_anything_else_is_reported_as_it_was_in_0_8_5(origin, count):
    # a mapping's `state` key, an expand() element, a filtered value: #22 does not widen to them
    assert _conversions(f"{{% set s = {origin} %}}{{{{ s.state | float }}}}") == count, origin
    assert _conversions("{{ s.state | float }}") == 0  # a macro parameter: origin unknown


def test_a_guard_outside_a_macro_does_not_cover_its_body():
    # the body runs wherever the macro is called, which the guard says nothing about
    assert _conversions("{% if has_value('sun.sun') %}{% macro mm() %}{{ states('sun.sun') | float }}{% endmacro %}{% endif %}") == 1
    assert _conversions("{% if has_value(y) %}{% macro mm() %}{% set y = 'sun.sun' %}{{ states(y) | float }}{% endmacro %}{% endif %}") == 1
    assert _conversions("{% if is_number(states('sun.sun')) %}{% for i in x %}{% macro mm() %}{{ states('sun.sun') | float }}"
                        "{% endmacro %}{% endfor %}{% endif %}") == 1
    assert _conversions("{% if c %}{% else %}{% macro mm() %}{{ states('sun.sun') | float }}{% endmacro %}{% endif %}") == 1
    # a guard written inside the body still works, with or without one outside it, and in the if/elif/else of the body
    assert _conversions("{% macro mm() %}{% if has_value('sun.sun') %}{{ states('sun.sun') | float }}{% endif %}{% endmacro %}{{ mm() }}") == 0
    assert _conversions("{% if has_value('sun.sun') %}{% macro mm() %}{% if has_value('sun.sun') %}{{ states('sun.sun') | float }}"
                        "{% endif %}{% endmacro %}{% endif %}") == 0
    assert _conversions("{% macro mm() %}{% if not has_value('sun.sun') %}0{% else %}{{ states('sun.sun') | float }}{% endif %}{% endmacro %}") == 0
    assert _conversions("{% macro mm() %}{{ states('sun.sun') | float if has_value('sun.sun') else 0 }}{% endmacro %}") == 0


def test_a_guard_outside_a_macro_still_covers_what_follows_the_macro():
    # only the body leaves the guard's reach: the read after endmacro is in the guarded branch
    assert _conversions("{% if has_value('sun.sun') %}{% macro mm() %}{% endmacro %}{{ states('sun.sun') | float }}{% endif %}") == 0
    assert _conversions("{% if has_value('sun.sun') %}{% macro mm() %}{{ 1 }}{% endmacro %}{{ states('sun.sun') | float }}{% endif %}") == 0


@pytest.mark.parametrize("origin", ["expand('sun.sun') | first", "expand('sun.sun') | last", "expand('sun.sun')[0]",
                                    "states.sun.sun if c else states.sun.moon", "(states.sun.sun if c else this)"])
def test_state_of_a_variable_holding_one_element_of_expand_or_an_inline_if_of_state_objects_is_read_from_state(origin):
    # the shapes the guard rules already count as state objects (0.8.4) are reported when unguarded too
    assert _conversions(f"{{% set s = {origin} %}}{{{{ s.state | float }}}}") == 1, origin
    for guard in ("is_number(s.state)", "s.state not in ['unknown', 'unavailable']"):
        for text in _shapes(guard, "s.state | float"):
            assert _conversions(f"{{% set s = {origin} %}}" + text) == 0, (origin, text)


_NESTED = "{% macro i() %}x{% endmacro %}"


def test_a_guard_in_a_macro_body_still_covers_a_read_after_an_inner_macro_closes():
    # the scope after `{% endmacro %}` is the enclosing macro's, not the top level
    text = ("{% macro o() %}{% if has_value('sun.sun') %}" + _NESTED + "{{ states('sun.sun') | float }}{% endif %}{% endmacro %}{{ o() }}")
    assert _conversions(text) == 0
    assert _conversions(text.replace("has_value('sun.sun')", "has_value('moon.moon')")) == 1
    # and a guard outside the outer macro still does not reach its body, before or after the inner one
    for body in (_NESTED + "{{ states('sun.sun') | float }}", "{{ states('sun.sun') | float }}" + _NESTED):
        assert _conversions("{% if has_value('sun.sun') %}{% macro o() %}" + body + "{% endmacro %}{% endif %}") == 1, body
    # a guard outside both still covers what follows them
    assert _conversions("{% if has_value('sun.sun') %}{% macro o() %}" + _NESTED + "{% endmacro %}{{ states('sun.sun') | float }}{% endif %}") == 0


def test_a_rebind_of_the_guarded_name_in_a_nested_macro_is_followed():
    # a guard outside, the name set again after the macro definition, the read in the outer body after an inner macro
    text = ("{% set y = 'sun.sun' %}{% if has_value(y) %}{% macro o() %}" + _NESTED + "{{ states(y) | float }}{% endmacro %}{% endif %}"
            "{% set y = 'moon.moon' %}{{ o() }}")
    assert _conversions(text) == 1
    # a set in the outer body after the inner macro belongs to the outer body, and drops a guard written there
    text = ("{% macro o(y) %}{% if has_value(y) %}" + _NESTED + "{% set y = 'moon.moon' %}{{ states(y) | float }}{% endif %}{% endmacro %}")
    assert _conversions(text) == 1


def test_a_state_object_set_in_a_macro_is_read_after_an_inner_macro_closes():
    text = "{% macro o() %}{% set s = states.sun.sun %}" + _NESTED + "{{ s.state | float }}{% endmacro %}"
    assert _conversions(text) == 1
    assert _conversions(text.replace("{{ s.state | float }}", "{% if is_number(s.state) %}{{ s.state | float }}{% endif %}")) == 0


@pytest.mark.parametrize("origin", ["expand('sun.sun') | first", "expand('sun.sun')[0]",
                                    "states.sun.sun if c else states.sun.moon", "states.sun.sun"])
def test_setting_the_same_state_object_again_keeps_the_guard_and_another_drops_it(origin):
    # `_same_value` agrees with `_is_state_object`: expand() elements and inline ifs count, spaces do not matter
    again = origin.replace(" | ", "|")
    text = f"{{% set s = {origin} %}}{{% if is_number(s.state) %}}{{% set s = {again} %}}{{{{ s.state | float }}}}{{% endif %}}"
    assert _conversions(text) == 0, text
    other = f"{{% set s = {origin} %}}{{% if is_number(s.state) %}}{{% set s = states.moon.moon %}}{{{{ s.state | float }}}}{{% endif %}}"
    assert _conversions(other) == 1, other


@pytest.mark.parametrize("head", ["{% set macro = 1 %}", "{% import 'm.jinja' as macro %}", "{% from 'm.jinja' import f as macro %}",
                                  "{% set endmacro = 1 %}"])
def test_a_name_called_macro_is_not_a_macro_definition(head):
    # only a `{% macro %}` statement opens a scope; `{{ macro }}` and `{{ macro.f() }}` do not, and leave a guard alone
    for use in ("{{ macro }}", "{{ macro.f() }}", "{{ endmacro }}"):
        text = head + "{% if has_value('sun.sun') %}" + use + "{{ states('sun.sun') | float }}{% endif %}"
        assert _conversions(text) == 0, text
    # and a real macro after them still scopes
    text = head + "{% if has_value('sun.sun') %}{% macro mm() %}{{ states('sun.sun') | float }}{% endmacro %}{% endif %}"
    assert _conversions(text) == 1


# --- 0.8.7: more ways to hold a state object in a variable (#25) -------------------------------------------------


@pytest.mark.parametrize("held", [
    "{% set s = states.sun.sun %}{% set t = s %}",
    "{% set s = states.sun.sun %}{% set t = s %}{% set u = (t) %}",
    "{% set s = states['sun.sun'] %}{% set t = s %}",
    "{% set s = states[\"sun.sun\"] %}",
    "{% set s = trigger.to_state %}{% set t = s %}",
    "{% set s = expand('sun.sun') | first %}{% set t = s %}",
    "{% with s = states.sun.sun %}",
    "{% with a = 1, s = states.sun.sun %}",
    "{% with s = states.sun.sun, a = 1 %}",
    "{% with s=states['sun.sun'] -%}",
    "{% for s in expand('sun.sun') %}",
    "{% for s in expand('sun.sun', 'moon.moon') %}",
    "{% for s in expand(states.group.all) %}",
    "{% for s in expand(x) %}",
    "{% for s in states.sensor %}",
    "{% for s in states.sensor | list %}",
    "{% for s in states.sensor | sort(attribute='entity_id') | reverse %}",
    "{% for s in states.sensor | selectattr('entity_id', 'search', 'power') %}",
    "{% for s in expand('sun.sun') | selectattr('attributes.t', 'defined') | rejectattr('entity_id', 'eq', 'x.y') %}",
    "{% for s in expand('sun.sun') | selectattr(\"domain\", 'eq', 'sensor') | list %}",
])
def test_the_state_of_a_variable_holding_a_state_object_in_any_of_these_ways_is_reported(held):
    name = "t" if "set t = s" in held else "u" if "set u = " in held else "s"
    end = "{% endfor %}" if "for s in" in held else "{% endwith %}" if "with" in held else ""
    for read in (f"{name}.state | float", f"{name}.state | int", f"float({name}.state)", f"{name}['state'] | float",
                 f"{name}[\"state\"] | float"):
        assert _conversions(f"{held}{{{{ {read} }}}}{end}") == 1, (held, read)
    assert _conversions(f"{held}{{{{ {name}.state | float(0) }}}}{end}") == 0
    assert _conversions(f"{held}{{{{ {name}['state'] | float(0) }}}}{end}") == 0
    assert _conversions(f"{held}{{{{ {name}.state | round(1) }}}}{end}") == 1


@pytest.mark.parametrize("held", [
    "{% set s = states['sun.sun'] %}",
    "{% set s = states.sun.sun %}{% set t = s %}",
    "{% with s = states.sun.sun %}",
    "{% for s in expand('sun.sun') %}",
    "{% for s in states.sun %}",
    "{% for s in states.sun | selectattr('entity_id', 'eq', 'sun.sun') %}",
])
@pytest.mark.parametrize("guard", ["is_number({r})", "{r} | is_number", "{r} is number", "{r} != 'unavailable'",
                                   "{r} not in ['unknown', 'unavailable']"])
def test_a_guard_on_the_state_of_such_a_variable_covers_it(held, guard):
    name = "t" if "set t = s" in held else "s"
    end = "{% endfor %}" if "for s in" in held else "{% endwith %}" if "with" in held else ""
    for text in _shapes(guard.format(r=f"{name}.state"), f"{name}.state | float"):
        assert _conversions(held + text + end) == 0, (held, text)
    for text in _shapes(guard.format(r=f"{name}['state']"), f"{name}['state'] | float"):
        assert _conversions(held + text + end) == 0, (held, text)
    for text in _shapes(guard.format(r=f"{name}['state']"), f"{name}.state | float"):
        assert _conversions(held + text + end) == 0, (held, text)


@pytest.mark.parametrize("held", [
    "{% set s = states['sun.sun'] %}",
    "{% set s = states.sun.sun %}{% set t = s %}",
    "{% with s = states.sun.sun %}",
])
def test_a_guard_on_the_entity_covers_such_a_variable(held):
    name = "t" if "set t = s" in held else "s"
    end = "{% endwith %}" if "with" in held else ""
    assert _conversions(held + "{% if has_value('sun.sun') %}{{ " + name + ".state | float }}{% endif %}" + end) == 0
    assert _conversions(held + "{% if has_value('moon.moon') %}{{ " + name + ".state | float }}{% endif %}" + end) == 1
    assert _conversions(held + "{% if is_number(states('sun.sun')) %}{{ " + name + ".state | float }}{% endif %}" + end) == 0


@pytest.mark.parametrize("guard", ["has_value(s.entity_id)", "s.entity_id | has_value", "is_number(states(s.entity_id))",
                                   "states(s.entity_id) | is_number", "states(s.entity_id) not in ['unknown', 'unavailable']",
                                   "has_value(s.entity_id) and s.state | float > 1"])
def test_a_guard_on_the_id_of_a_loop_state_object_covers_its_state(guard):
    assert _conversions("{% for s in expand('sun.sun') %}{% if " + guard + " %}{{ s.state | float }}{% endif %}{% endfor %}") == 0
    assert _conversions("{% for s in expand('sun.sun') %}{% if " + guard.replace("s.", "t.") + " %}{{ s.state | float }}{% endif %}{% endfor %}") == 1


@pytest.mark.parametrize("loop", [
    "{% for s in ['1', '2'] %}",
    "{% for s in x %}",
    "{% for s in state_attr('sun.sun', 'x') %}",
    "{% for s in expand('sun.sun') | map(attribute='state') %}",
    "{% for s in expand('sun.sun') | map(attribute='attributes') %}",
    "{% for s in expand('sun.sun') | selectattr('state', 'is_number') %}",
    "{% for s in expand('sun.sun') | selectattr(\"state\") %}",
    "{% for s in expand('sun.sun') | rejectattr('state', 'in', ['unknown', 'unavailable']) %}",
    "{% for s in expand('sun.sun') | rejectattr('state.x', 'eq', 1) %}",
    "{% for s in expand('sun.sun') | selectattr(key) %}",
    "{% for s in expand('sun.sun') | selectattr() %}",
    "{% for s in expand('sun.sun') | select('is_number') %}",
    "{% for s in expand('sun.sun') if is_number(s.state) %}",
    "{% for s in expand('sun.sun') if s.state != 'unavailable' %}",
    "{% for s in expand('sun.sun') recursive %}",
    "{% for s in expand('sun.sun') | first %}",
    "{% for s in expand('sun.sun')[0] %}",
    "{% for s in states.sun.sun %}",
    "{% for s in states.sun.sun.attributes %}",
    "{% for s in states %}",
    "{% for s in states.sensor | map(attribute='state') %}",
    "{% for s in states.sensor | list | first %}",
    "{% for s in items %}",
    "{% for k, s in states.sensor %}",
    "{% for s, k in expand('sun.sun') %}",
    "{% for s in my_expand('sun.sun') %}",
    "{% for s in expand %}",
])
def test_a_loop_over_anything_else_is_not_a_sequence_of_state_objects(loop):
    assert _conversions(loop + "{{ s.state | float }}{% endfor %}") == 0, loop
    assert _conversions(loop + "{{ s['state'] | float }}{% endfor %}") == 0, loop
    assert _conversions(loop + "{{ s | float }}{% endfor %}") == 0, loop


def test_a_state_object_variable_does_not_leave_its_loop_or_with_block():
    assert _conversions("{% for s in expand('sun.sun') %}{% endfor %}{{ s.state | float }}") == 0
    assert _conversions("{% with s = states.sun.sun %}{% endwith %}{{ s.state | float }}") == 0
    assert _conversions("{% for s in expand('sun.sun') %}{% else %}{{ s.state | float }}{% endfor %}") == 0
    assert _conversions("{% for s in expand('sun.sun') %}{% endfor %}{% set s = states.sun.sun %}{{ s.state | float }}") == 1
    assert _conversions("{% set s = states.sun.sun %}{% for s in [1] %}{% endfor %}{{ s.state | float }}") == 1


def test_a_loop_or_with_variable_hides_an_earlier_one_of_the_same_name():
    assert _conversions("{% set s = states.sun.sun %}{% for s in x %}{{ s.state | float }}{% endfor %}") == 0
    assert _conversions("{% set s = states.sun.sun %}{% with s = x %}{{ s.state | float }}{% endwith %}") == 0
    assert _conversions("{% for s in expand('sun.sun') %}{% for s in x %}{{ s.state | float }}{% endfor %}{% endfor %}") == 0
    assert _conversions("{% for s in x %}{% for s in expand('sun.sun') %}{{ s.state | float }}{% endfor %}{% endfor %}") == 1
    assert _conversions("{% set s = x %}{% for s in expand('sun.sun') %}{{ s.state | float }}{% endfor %}") == 1
    assert _conversions("{% for s in expand('sun.sun') %}{% set s = x %}{{ s.state | float }}{% endfor %}") == 0
    assert _conversions("{% with a = states.sun.sun %}{% with s = a %}{{ s.state | float }}{% endwith %}{% endwith %}") == 1  # an alias of an outer binding


def test_a_loop_guard_on_one_variable_does_not_cover_another():
    base = "{% for s in expand('sun.sun') %}{% for t in expand('moon.moon') %}"
    end = "{% endfor %}{% endfor %}"
    assert _conversions(base + "{% if is_number(s.state) %}{{ t.state | float }}{% endif %}" + end) == 1
    assert _conversions(base + "{% if is_number(t.state) %}{{ t.state | float }}{% endif %}" + end) == 0
    assert _conversions(base + "{% if is_number(s.state) %}{{ s.state | float }}{% endif %}" + end) == 0
    assert _conversions(base + "{% if has_value('sun.sun') %}{{ t.state | float }}{% endif %}" + end) == 1


def test_a_loop_over_expand_is_not_covered_by_a_guard_on_the_expanded_entity():
    # `has_value('group.x')` says nothing about the members' states
    assert _conversions("{% if has_value('group.x') %}{% for s in expand('group.x') %}{{ s.state | float }}{% endfor %}{% endif %}") == 1
    assert _conversions("{% if is_number(states('group.x')) %}{% for s in states.group %}{{ s.state | float }}{% endfor %}{% endif %}") == 1


def test_a_set_of_a_loop_variable_between_the_guard_and_the_read_drops_the_guard():
    base = "{% for s in expand('sun.sun') %}{% if is_number(s.state) %}"
    assert _conversions(base + "{% set s = states.moon.moon %}{{ s.state | float }}{% endif %}{% endfor %}") == 1
    assert _conversions(base + "{{ s.state | float }}{% endif %}{% endfor %}") == 0


def test_a_with_binding_is_known_to_the_block_only_and_not_from_its_own_value():
    assert _conversions("{% with s = states.sun.sun %}{{ s.state | float }}{% endwith %}{% with s = x %}{{ s.state | float }}{% endwith %}") == 1
    assert _conversions("{% with s = x %}{{ s.state | float }}{% endwith %}{% with s = states.sun.sun %}{% endwith %}") == 0
    assert _conversions("{% with t = states.sun.sun, s = t %}{{ s.state | float }}{% endwith %}") == 0  # `t` is not yet bound for `s`
    assert _conversions("{% with s = states.sun.sun %}{% if is_number(s.state) %}{{ s.state | float }}{% endif %}{% endwith %}") == 0
    assert _conversions("{% with s = states.sun.sun %}{% set s = x %}{{ s.state | float }}{% endwith %}") == 0


def test_macro_parameters_stay_an_origin_t102_does_not_see():
    assert _conversions("{% macro mm(s) %}{{ s.state | float }}{% endmacro %}") == 0
    assert _conversions("{% macro mm(s) %}{% for t in s %}{{ t.state | float }}{% endfor %}{% endmacro %}") == 0
    # the macro body is its own scope: a loop or binding outside does not reach it
    assert _conversions("{% for s in expand('sun.sun') %}{% macro mm() %}{{ s.state | float }}{% endmacro %}{% endfor %}") == 0


def test_the_state_key_of_a_variable_that_is_not_a_state_object_is_left():
    assert _conversions("{% set s = states.sun.sun.attributes %}{{ s['state'] | float }}") == 0
    assert _conversions("{% set s = state_attr('sun.sun', 'd') %}{{ s['state'] | float }}") == 1  # an attribute: as in 0.8.6
    assert _conversions("{{ s['state'] | float }}") == 0
    assert _conversions("{% set s = states.sun.sun %}{{ s['attributes'] | float }}") == 0


def test_the_read_of_a_state_object_loop_names_where_it_comes_from():
    from hass_lint.beyond import scan_jinja

    (c,) = scan_jinja("{% for s in expand('sun.sun') %}{{ s.state | float }}{% endfor %}", "t.jinja")[1]
    assert c.read == "(expand(...) | first).state" and c.via == ("s",)
    (c,) = scan_jinja("{% set s = states['sun.sun'] %}{% set t = s %}{{ t.state | float }}", "t.jinja")[1]
    assert c.read == "states['sun.sun'].state" and c.via == ("t", "s")


# --- 0.8.7: a guard on one entity does not cover an inline-if object of two (#26) --------------------------------

_TWO = "{% set s = states.sun.sun if c else states.moon.moon %}"


@pytest.mark.parametrize("guard", [
    "has_value('sun.sun')",
    "has_value('moon.moon')",
    "is_number(states('sun.sun'))",
    "states('moon.moon') | is_number",
    "states.sun.sun.state is number",
    "states('sun.sun') not in ['unknown', 'unavailable']",
    "has_value('sun.sun') or has_value('moon.moon')",
    "has_value('sun.sun') and c",
    "has_value('sun.sun') and has_value('sun.moon')",
    "has_value('sun.sun') | bool",
])
def test_a_guard_on_one_entity_does_not_cover_an_inline_if_of_two_state_objects(guard):
    for text in _shapes(guard, "s.state | float"):
        assert _conversions(_TWO + text) == 1, text
        assert _conversions("{% set s = (states.sun.sun if c else states.moon.moon) %}" + text) == 1, text
        assert _conversions(_TWO + "{% set t = s %}" + text.replace("s.state", "t.state")) == 1, text
        assert _conversions("{% set s = states.sun.sun if c else states.moon.moon if d else states.sun.sun %}" + text) == 1, text


@pytest.mark.parametrize("guard", [
    "has_value('sun.sun') and has_value('moon.moon')",
    "is_number(states('sun.sun')) and states('moon.moon') | is_number",
    "is_number(s.state)",
    "s.state | is_number",
    "s.state is number",
    "s['state'] != 'unavailable'",
    "s.state not in ['unknown', 'unavailable']",
    "has_value(s.entity_id)",
    "is_number(states(s.entity_id))",
])
def test_a_guard_on_every_branch_or_on_the_variables_own_state_covers_an_inline_if_of_two_state_objects(guard):
    for text in _shapes(guard, "s.state | float"):
        assert _conversions(_TWO + text) == 0, text
        assert _conversions(_TWO + "{% set t = s %}" + text.replace("s.state", "t.state").replace("s['state']", "t['state']")
                            .replace("(s.entity_id)", "(t.entity_id)").replace("(s)", "(t)")) == 0, text


def test_guards_one_inside_the_other_cover_both_branches_of_an_inline_if():
    both = "{% if has_value('sun.sun') %}{% if has_value('moon.moon') %}{{ s.state | float }}{% endif %}{% endif %}"
    assert _conversions(_TWO + both) == 0
    assert _conversions(_TWO + both.replace("moon.moon", "sun.sun")) == 1
    assert _conversions(_TWO + "{{ s.state | float if has_value('sun.sun') and has_value('moon.moon') else 0 }}") == 0
    assert _conversions(_TWO + "{{ has_value('sun.sun') and has_value('moon.moon') and s.state | float }}") == 0
    assert _conversions(_TWO + "{{ has_value('sun.sun') and s.state | float }}") == 1
    assert _conversions(_TWO + "{{ s.state | float(0) }}") == 0


def test_an_inline_if_that_holds_one_entity_twice_is_covered_by_a_guard_on_it():
    assert _conversions("{% set s = states.sun.sun if c else states.sun.sun %}{% if has_value('sun.sun') %}{{ s.state | float }}{% endif %}") == 0
    assert _conversions("{% set s = trigger.to_state if c else trigger.to_state %}{% if is_number(trigger.to_state.state) %}{{ s.state | float }}{% endif %}") == 0
    assert _conversions("{% set s = trigger.to_state if c else this %}{% if is_number(trigger.to_state.state) %}{{ s.state | float }}{% endif %}") == 1
    assert _conversions("{% set s = trigger.to_state if c else this %}{% if is_number(trigger.to_state.state) and is_number(this.state) %}{{ s.state | float }}{% endif %}") == 0


def test_a_guard_does_not_cover_the_inline_if_after_the_variable_is_set_to_one_entity():
    base = _TWO + "{% if has_value('sun.sun') %}"
    assert _conversions(base + "{% set s = states.sun.sun %}{{ s.state | float }}{% endif %}") == 0
    assert _conversions(base + "{{ s.state | float }}{% endif %}") == 1


# --- 0.8.7: a regex test on a state is a guard when its pattern misses the missing values ----------------------------


@pytest.mark.parametrize("guard", [
    "{r} | regex_match('^[0-9.]+$')",
    "{r} | regex_search('^[0-9]')",
    "{r} | regex_match('[0-9]')",
    "{r} | string | regex_match('^[0-9.]+$')",
    "{r} | string | lower | trim | regex_match('^[0-9.]+$')",
    "{r} | trim() | regex_search(\"^-?[0-9]\")",
    "{r} is match('^[0-9.]+$')",
    "{r} | string is search('^[0-9]')",
    "{r} | regex_match('^-?\\d+(\\.\\d+)?([eE][-+]?\\d+)?$')",
    "{r} | regex_match('^\\s*[+-]?\\d')",
    "{r} | regex_match('^[0-9.]+$', false)",
    "{r} | regex_match('^[0-9.]+$', ignorecase=False)",
    "{r} | regex_match('^[0-9.]+$', ignorecase=true) == true",
    "{r} | regex_match('^[0-9.]+$') is true",
    "{r} | regex_match('^[0-9.]+$') and x",
    "x and {r} | regex_match('^[0-9.]+$')",
    "({r} | regex_match('^[0-9.]+$'))",
    "{r} | regex_match('^[\\d.]+$')",
])
@pytest.mark.parametrize("read", [
    ("states('sun.sun')", "states('sun.sun') | float"),
    ("states.sun.sun.state", "states.sun.sun.state | float"),
    ("s", "{% set s = states('sun.sun') %}s | float"),
    ("s.state", "{% set s = states.sun.sun %}s.state | float"),
    ("e.state", "{% for e in expand('sun.sun') %}e.state | float"),
    ("state_attr('sun.sun', 'x')", "state_attr('sun.sun', 'x') | float"),
])
def test_a_regex_test_that_does_not_match_a_missing_value_guards_the_value_it_tests(guard, read):
    subject, expr = read
    head, _, expr = expr.rpartition("}")
    head = head + "}" if head else ""
    tail = "{% endfor %}" if head.startswith("{% for") else ""
    for text in _shapes(guard.format(r=subject), expr):
        assert _conversions(head + text + tail) == 0, (head + text + tail)


@pytest.mark.parametrize("guard", [
    "{r} | regex_match('.*')",
    "{r} | regex_search('^.*\\d')",
    "{r} | regex_search('\\d')",
    "{r} | regex_search('[0-9]')",
    "{r} | regex_match('^[a-z0-9]')",
    "{r} | regex_match('^[A-Z]+$')",
    "{r} | regex_match('^\\d?')",
    "{r} | regex_match('^\\d*')",
    "{r} | regex_match('^[0-9]{{0,3}}')",
    "{r} | regex_match('^[0-9]{{,3}}')",
    "{r} | regex_match('^[^0-9]')",
    "{r} | regex_match('^(\\d+|\\d+[.]\\d+)$')",
    "{r} | regex_match('^[(]\\d+$')",
    "{r} | regex_match('^\\d|x')",
    "{r} | regex_match('^(\\d)')",
    "{r} | regex_match('')",
    "{r} | regex_match()",
    "{r} | regex_search('')",
    "{r} | regex_search('n')",
    "{r} | regex_search('^u')",
    "{r} | regex_match('[a-z]+')",
    "{r} | regex_match('^[A-Z]+$', true)",
    "{r} | regex_match('^[A-Z]+$', ignorecase=true)",
    "{r} | regex_match('^none$', true)",
    "{r} | regex_match('^None$')",
    "{r} | regex_match('^[0-9.]*$')",
    "{r} | regex_match('(')",
    "{r} | regex_match(p)",
    "{r} | regex_match('^' ~ p)",
    "{r} | regex_match('^[0-9]+$', p)",
    "{r} | regex_match('^[0-9]+$', true, 1)",
    "{r} | regex_match('^[0-9]+$', flags=1)",
    "{r} | regex_match('^[0-9]+$') | bool",
    "{r} | regex_match('^[0-9]+$') == false",
    "{r} | regex_match('^[0-9]+$') == 1",
    "not {r} | regex_match('^[0-9]+$')",
    "{r} is not match('^[0-9]+$')",
    "{r} | regex_match('^[0-9]+$') or x",
    "{r} | regex_replace('^[0-9]+$', '')",
    "{r} | regex_findall('^[0-9]+$')",
    "{r} | regex_findall_index('^[0-9]+$')",
    "iif({r} | regex_match('^[0-9]+$'), false, true)",
    "[{r} | regex_match('^[0-9]+$')]",
    "'{r} | regex_match(1)'",
    "{r} | default('x') | regex_match('^[0-9]+$')",
    "{r} | upper | regex_match('^[0-9]+$')",
])
def test_a_regex_test_that_may_match_a_missing_value_or_is_negated_or_unresolved_is_not_a_guard(guard):
    for text in _shapes(guard.format(r="states('sun.sun')"), "states('sun.sun') | float"):
        assert _conversions(text) == 1, text


def test_a_regex_test_guards_only_the_value_it_tests():
    assert _conversions("{% if states('moon.moon') | regex_match('^[0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}") == 1
    assert _conversions("{% if states('sun.sun') | regex_match('^[0-9]+$') %}{{ states('moon.moon') | float }}{% endif %}") == 1
    assert _conversions("{% if state_attr('sun.sun', 'x') | regex_match('^[0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}") == 1
    assert _conversions("{% if states('sun.sun') | regex_match('^[0-9]+$') %}{{ state_attr('sun.sun', 'x') | float }}{% endif %}") == 1
    # a set between the guard and the read drops it, as for any guard
    assert _conversions("{% set s = states('sun.sun') %}{% if s | regex_match('^[0-9]+$') %}{% set s = states('moon.moon') %}"
                        "{{ s | float }}{% endif %}") == 1


# --- 0.8.7 review: the regex subject, a pattern that cannot be evaluated, loops filtered or skipped by a test -------------


@pytest.mark.parametrize("subject", [
    "states.sun.sun",
    "states('sun.sun')[3:]",
    "states('sun.sun')[0]",
    "states('sun.sun').upper()",
    "states('sun.sun').replace('una', '5')",
    "states('sun.sun').split('a')[0]",
    "(states.sun.sun)",
    "state_attr('sun.sun', 'x') | upper",
    "states.sun.sun.attributes",
])
def test_a_regex_test_on_anything_but_the_state_string_is_not_a_guard(subject):
    for fn in ("regex_match('\\d')", "regex_search('^\\d')"):
        assert _conversions(f"{{% if {subject} | {fn} %}}{{{{ states('sun.sun') | float }}}}{{% endif %}}") == 1, subject
    assert _conversions("{% if " + subject + " is match('\\d') %}{{ states('sun.sun') | float }}{% endif %}") == 1, subject


@pytest.mark.parametrize("origin", ["states.sun.sun", "trigger.to_state", "this", "expand('sun.sun') | first"])
def test_a_regex_test_on_a_variable_holding_a_state_object_is_not_a_guard(origin):
    held = "{% set s = " + origin + " %}"
    assert _conversions(held + "{% if s | regex_search('^\\d') %}{{ s.state | float }}{% endif %}") == 1
    assert _conversions(held + "{% if s.state | string | regex_search('^\\d') %}{{ s.state | float }}{% endif %}") == 0
    assert _conversions("{% set s = states('sun.sun') %}{% if s | regex_search('^\\d') %}{{ s | float }}{% endif %}") == 0
    assert _conversions("{% for s in expand('sun.sun') %}{% if s | regex_search('^\\d') %}{{ s.state | float }}{% endif %}{% endfor %}") == 1


@pytest.mark.parametrize("pattern", [
    "'^a{4294967296}'",
    "'a{99999999999999999999}'",
    "'(?P<n>a)(?P<n>b)'",
    "'(?<=a+)b'",
    "'[z-a]'",
    "'\\\\'",
    "'(' * 3",
    "'a' * 300",
    "'x' ~ 'y'",
    "'^' + '(.*)' * 26 + 'X'",
    "'^(.*)(.*)(.*)(.*)(.*)(.*)(.*)(.*)(.*)(.*)(.*)(.*)X'",
])
def test_a_pattern_that_does_not_start_with_a_digit_is_no_guard_however_odd_it_is(pattern):
    import time

    template = "{% if states('sun.sun') | regex_match(" + pattern + ") %}{{ states('sun.sun') | float }}{% endif %}"
    started = time.monotonic()
    count = _conversions(template)
    assert time.monotonic() - started < 1.0
    assert count == 1, pattern


def test_a_pattern_no_regex_engine_could_compile_does_not_end_the_run(tmp_path, monkeypatch, capsys):
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / "p.yaml").write_text(
        "template:\n  - sensor:\n      - name: a\n        state: \"{{ states('sensor.a') | float }}\"\n"
        "      - name: b\n        state: \"{% if states('sensor.b') | regex_match('^a{4294967296}') %}{{ states('sensor.b') | float }}{% endif %}\"\n"
        "      - name: c\n        state: \"{{ states('sensor.c') | float }}\"\n")
    monkeypatch.chdir(tmp_path)
    from hass_lint.cli import main

    code = main(["check", str(tmp_path)])
    out = capsys.readouterr()
    assert code == 1 and sum(" T102 " in line[:60] for line in out.out.splitlines()) == 3, (code, out)
    assert "internal error" not in out.err


@pytest.mark.parametrize("flt", [
    "selectattr('entity_id', 'has_value')",
    "selectattr('entity_id','is_number')",
    "selectattr('entity_id', 'is_state', 'on')",
    "selectattr('entity_id', \"is_state\", \"on\")",
    "selectattr('entity_id', 'is_state', ['on', 'off'])",
    "selectattr('entity_id', 'is_state', ('on',))",
    "rejectattr('entity_id', 'is_state', ['unknown', 'unavailable'])",
    "rejectattr('entity_id', 'is_state', [\"unavailable\", 'unknown', 'none', ''])",
])
@pytest.mark.parametrize("source", ["expand('group.x')", "states.sensor"])
def test_a_loop_filtered_by_a_test_that_keeps_only_entities_with_a_state_is_left_alone(source, flt):
    assert _conversions("{% for s in " + source + " | " + flt + " %}{{ s.state | float }}{% endfor %}") == 0
    assert _conversions("{% for s in " + source + " | " + flt + " | list %}{{ s.state | float }}{% endfor %}") == 0
    assert _conversions("{% for s in " + source + " | selectattr('attributes.x', 'defined') | " + flt + " %}{{ s.state | float }}{% endfor %}") == 0


@pytest.mark.parametrize("flt", [
    "rejectattr('entity_id', 'has_value')",
    "rejectattr('entity_id', 'is_number')",
    "rejectattr('entity_id', 'is_state', ('unknown', 'unavailable'))",  # a tuple: HA's is_state matches a list only, see the render test
    "rejectattr('entity_id', 'is_state', ['unknown'])",
    "rejectattr('entity_id', 'is_state', ['unavailable', 'on'])",
    "rejectattr('entity_id', 'is_state', ['unknown', v])",
    "rejectattr('entity_id', 'is_state', v)",
    "rejectattr('entity_id', 'is_state', 'unavailable')",
    "rejectattr('entity_id', 'is_state', '6')",
    "selectattr('entity_id', 'is_state', 'unavailable')",
    "selectattr('entity_id', 'is_state', 'unknown')",
    "selectattr('entity_id', 'is_state', ['5', 'unknown'])",
    "selectattr('entity_id', 'is_state', ['on', 'none'])",
    "selectattr('entity_id', 'is_state', ['on', 'None'])",
    "selectattr('entity_id', 'is_state', '')",
    "selectattr('entity_id', 'is_state', [])",
    "selectattr('entity_id', 'is_state', v)",
    "selectattr('entity_id', 'is_state', 5)",
    "selectattr('entity_id', 'is_state', ['on', v])",
    "selectattr('entity_id', 'is_state')",
    "selectattr('entity_id', 'is_state', 'on', 'x')",
    "selectattr('entity_id', 'has_value', 1)",
    "selectattr('entity_id', 'is_state_attr', 'x', 1)",
    "selectattr('entity_id', 'number')",
    "selectattr('entity_id')",
])
@pytest.mark.parametrize("source", ["expand('group.x')", "states.sensor"])
def test_a_loop_filtered_by_any_other_test_on_the_entity_is_reported(source, flt):
    assert _conversions("{% for s in " + source + " | " + flt + " %}{{ s.state | float }}{% endfor %}") == 1


@pytest.mark.parametrize("flt", ["selectattr('entity_id', 'search', 'power')", "rejectattr('entity_id', 'eq', 'x.y')",
                                 "selectattr('entity_id')", "selectattr('domain', 'eq', 'sensor')"])
def test_a_loop_filtered_by_something_that_says_nothing_of_the_state_is_followed(flt):
    assert _conversions("{% for s in expand('group.x') | " + flt + " %}{{ s.state | float }}{% endfor %}") == 1


@pytest.mark.parametrize("skip", [
    "{% if s.state in ['unknown', 'unavailable'] %}{% continue %}{% endif %}",
    "{% if s.state in ['unknown', 'unavailable'] %}{% break %}{% endif %}",
    "{% if not is_number(s.state) %}{% continue %}{% endif %}",
    "{% if not has_value(s.entity_id) %}{% continue %}{% endif %}",
    "{%- if not has_value(s.entity_id) -%}\n  {%- continue -%}\n{%- endif -%}",
    "{% if not is_number(states(s.entity_id)) %}\n{% continue %}\n{% endif %}",
    "{% if s.state == 'unavailable' or s.state == 'unknown' %}{% continue %}{% endif %}",
    "{% if s.state in ['unknown', 'unavailable'] %}{% continue %}{% endif %}{% set t = 1 %}",
])
def test_an_early_continue_on_a_test_of_the_state_guards_the_rest_of_the_loop_body(skip):
    loop = "{% for s in expand('group.x') %}" + skip + "{{ s.state | float }}{% endfor %}"
    assert _conversions(loop) == 0, skip


@pytest.mark.parametrize("skip", [
    "{% if not is_number(s.state) %}x{% continue %}{% endif %}",
    "{% if not is_number(s.state) %}{% continue %}{% else %}{% endif %}",
    "{% if not is_number(s.state) %}{% continue %}{% elif c %}{% endif %}",
    "{% if c %}{% if not is_number(s.state) %}{% continue %}{% endif %}{% endif %}",
    "{% if not is_number(s.state) %}{% if c %}{% continue %}{% endif %}{% endif %}",
    "{% if not has_value('moon.moon') %}{% continue %}{% endif %}",
    "{% if not is_number(s.state) %}{% continue %}{% endif %}{% set s = states.sun.sun %}",
    "{% if is_number(s.state) %}{% continue %}{% endif %}",
    "{% if not is_number(s.state) %}{% set x = 1 %}{% endif %}",
    "{% for t in x %}{% if not is_number(s.state) %}{% continue %}{% endif %}{% endfor %}",
])
def test_a_jump_that_is_not_the_whole_body_of_a_test_directly_in_the_loop_is_not_a_guard(skip):
    assert _conversions("{% for s in expand('group.x') %}" + skip + "{{ s.state | float }}{% endfor %}") == 1, skip


def test_a_jump_after_the_read_does_not_guard_it():
    assert _conversions("{% for s in expand('group.x') %}{{ s.state | float }}{% if not is_number(s.state) %}{% continue %}{% endif %}{% endfor %}") == 1


@pytest.mark.parametrize("origin", ["state_attr('sun.sun', 'd')", "states.sun.sun.attributes", "{}", "x"])
def test_has_value_of_an_entity_id_guards_a_state_only_for_a_state_object(origin):
    for guard in ("has_value(s.entity_id)", "s.entity_id | has_value", "is_number(states(s.entity_id))"):
        text = "{% set s = " + origin + " %}{% if " + guard + " %}{{ s.state | float }}{% endif %}"
        assert _conversions(text) == (1 if origin.startswith("state_attr") else 0), text
    assert _conversions("{% set s = states.sun.sun %}{% if has_value(s.entity_id) %}{{ s.state | float }}{% endif %}") == 0
    assert _conversions("{% macro m(s) %}{% if has_value(s.entity_id) %}{{ s.state | float }}{% endif %}{% endmacro %}") == 0


@pytest.mark.parametrize(("pattern", "count"), [
    ("^[0-9.]+$", 0), ("^-?[0-9]+(\\.[0-9]+)?$", 0), ("^\\d+\\.?\\d*$", 0), ("^\\d+(?:\\.\\d+){3}$", 0),
    ("^.*.*.*.*.*.*$", 1), ("^.*.*.*.*.*.*.*X$", 1), ("^\\*\\+\\?\\{$", 1),
])
def test_the_shape_rule_reads_the_text_of_the_pattern_only(pattern, count):
    template = "{% if states('sun.sun') | regex_match('" + pattern + "') %}{{ states('sun.sun') | float }}{% endif %}"
    assert _conversions(template) == count, pattern


@pytest.mark.parametrize("pattern", [
    "'^(?:.*.*){20}X'",
    "'^(?:.*.*.*.*){40}X'",
    "'^(?:(?:.*)*)*X'",
    "'^' + '.*' * 24 + 'X'",
    "'^' + '.*' * 90 + 'X'",
    "'^' + '.*?' * 20 + 'X'",
    "'(.*)' * 26",
    "'^' + '(.*)' * 26 + 'X'",
    "'(a*)*b'",
    "'^(a+)+$'",
])
@pytest.mark.parametrize("use", [
    "| regex_match({p})", "| regex_search({p})", "is match({p})", "is search({p})", "| string | trim | regex_search({p})",
])
def test_no_pattern_is_ever_run_so_a_slow_one_lints_in_a_blink_and_is_no_guard(pattern, use):
    import time

    literal = repr(eval(pattern))
    template = "{% if states('sun.sun') " + use.format(p=literal) + " %}{{ states('sun.sun') | float }}{% endif %}"
    _conversions(template)  # warm up
    started = time.perf_counter()
    count = _conversions(template)
    assert time.perf_counter() - started < 0.1, pattern
    assert count == 1, pattern


@pytest.mark.parametrize("origin", [
    "states('sun.sun').upper()", "states('sun.sun')[3:]", "states('sun.sun') | upper", "states('sun.sun') | replace('a', 'b')",
    "states.sun.sun | string", "states.sun.sun", "state_attr('sun.sun', 'x') | upper", "states('sun.sun') | float(0)",
])
def test_a_variable_set_from_a_transformed_read_is_not_a_regex_subject(origin):
    text = "{% set v = " + origin + " %}{% if v | regex_match('^[0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}"
    assert _conversions(text) == 1, origin
    text = "{% set s = " + origin + " %}{% set v = s %}{% if v | regex_match('^[0-9]+$') %}{{ states('sun.sun') | float }}{% endif %}"
    assert _conversions(text) == 1, origin


@pytest.mark.parametrize("origin", [
    "states('sun.sun')", "states('sun.sun') | string", "states('sun.sun') | lower | trim", "states.sun.sun.state",
    "states.sun.sun.state | string", "state_attr('sun.sun', 'x')", "(states('sun.sun'))",
])
def test_a_variable_set_directly_from_a_state_read_is_a_regex_subject(origin):
    text = "{% set v = " + origin + " %}{% if v | regex_match('^[0-9]+$') %}{{ v | float }}{% endif %}"
    assert _conversions(text) == 0, origin
    text = "{% set s = " + origin + " %}{% set v = s %}{% if v | regex_match('^[0-9]+$') %}{{ v | float }}{% endif %}"
    assert _conversions(text) == 0, origin


def test_a_skip_before_the_read_does_not_guard_the_for_else_block():
    skip = "{% if not has_value('sun.sun') %}{% continue %}{% endif %}"
    assert _conversions("{% for x in [] %}" + skip + "x{% else %}{{ states('sun.sun') | float }}{% endfor %}") == 1
    assert _conversions("{% for x in [] %}" + skip + "{{ states('sun.sun') | float }}{% else %}y{% endfor %}") == 0
    assert _conversions("{% for s in expand('g.g') %}{% if not is_number(s.state) %}{% continue %}{% endif %}x{% else %}"
                        "{{ states('sun.sun') | float }}{% endfor %}") == 1
