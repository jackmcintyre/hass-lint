"""K203 duplicate-key, K204 script-turn-on-data and L101 unknown-playback-control."""

from __future__ import annotations

import json
import logging
import textwrap

import pytest

from hass_lint import docscan, mdi_icons
from hass_lint.cli import main


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """Write files under a temp folder and run `hass-lint check`: returns (exit code, finding lines)."""
    monkeypatch.chdir(tmp_path)

    def run(files, toml='paths = ["packages"]\n', capsys=None, *args):
        (tmp_path / "hass-lint.toml").write_text(toml)
        for name, body in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip() if isinstance(body, str) else json.dumps(body))
        code = main(["check", *args])
        out = capsys.readouterr()
        return code, out.out.splitlines(), out.err

    return run


def only(lines, code):
    return [line for line in lines if f" {code} " in line]


def at(line):
    """'file:line:col' of a finding line."""
    return line.split(" ", 1)[0]


# --- K203 duplicate-key -------------------------------------------------------------------


def test_k203_merged_anchor_then_override(tree, capsys):
    code, lines, _ = tree(
        {"packages/a.yaml": """
            a: &x
              entity: light.a
              name: A
            b:
              <<: *x
              name: B
            """},
        capsys=capsys,
    )
    got = only(lines, "K203")
    assert code == 1 and [at(g) for g in got] == ["packages/a.yaml:6:3"]
    assert "`name`" in got[0] and "line 3" in got[0] and "line 6" in got[0] and "contains duplicate key" in got[0]
    assert "annotatedyaml" in got[0] and "ignore[K203]" in got[0]


def test_k203_merge_without_override_is_quiet(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            a: &x
              type: tile
            b:
              <<: *x
              entity: light.b
              name: B
            """},
        capsys=capsys,
    )
    assert only(lines, "K203") == []


def test_k203_nested_merge_override(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            q: &q {tap: 1}
            a: &x
              <<: *q
              name: A
            b:
              <<: *x
              tap: 2
            """},
        capsys=capsys,
    )
    got = only(lines, "K203")
    assert [at(g) for g in got] == ["packages/a.yaml:7:3"] and "`tap`" in got[0]


def test_k203_override_inside_an_anchor_is_reported_where_it_is_made(tree, capsys):
    """The anchor `x` repeats `tap` from `q`; `b` merges `x`, so HA warns again for `b`."""
    _, lines, _ = tree(
        {"packages/a.yaml": """
            q: &q {tap: 1}
            a: &x
              <<: *q
              tap: 2
            b:
              <<: *x
              name: B
            """},
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K203")] == ["packages/a.yaml:4:3", "packages/a.yaml:6:3"]


def test_k203_merge_list_with_a_shared_key(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            a: &a {name: A, x: 1}
            b: &b {name: B, y: 2}
            c:
              <<: [*a, *b]
            """},
        capsys=capsys,
    )
    got = only(lines, "K203")
    assert [at(g) for g in got] == ["packages/a.yaml:4:3"] and "`name`" in got[0] and "two merged mappings" in got[0]


def test_k203_merge_list_without_a_shared_key_is_quiet(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            a: &a {name: A}
            b: &b {y: 2}
            c:
              <<: [*a, *b]
              z: 3
            """},
        capsys=capsys,
    )
    assert only(lines, "K203") == []


def test_k203_merge_list_then_override(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            a: &a {name: A}
            b: &b {y: 2}
            c:
              <<: [*a, *b]
              name: C
            """},
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K203")] == ["packages/a.yaml:5:3"]


def test_k203_anchor_on_a_list_item(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            cards:
              - &base
                type: tile
                entity: light.a
              - <<: *base
                type: button
              - <<: *base
                entity: light.b
              - <<: *base
                name: ok
            """},
        capsys=capsys,
    )
    got = only(lines, "K203")
    assert [at(g) for g in got] == ["packages/a.yaml:6:5", "packages/a.yaml:8:5"]
    assert "`type`" in got[0] and "`entity`" in got[1]


def test_k203_inline_merge_mapping(tree, capsys):
    _, lines, _ = tree({"packages/a.yaml": "a:\n  <<: {k: 1}\n  k: 2\n"}, capsys=capsys)
    assert [at(g) for g in only(lines, "K203")] == ["packages/a.yaml:3:3"]


def test_k203_same_key_twice_in_one_mapping_with_no_merge(tree, capsys):
    """HA logs this too (the check is on the pairs, not on `<<`)."""
    _, lines, _ = tree({"packages/a.yaml": "a:\n  k: 1\n  other: 1\n  k: 2\n"}, capsys=capsys)
    got = only(lines, "K203")
    assert [at(g) for g in got] == ["packages/a.yaml:4:3"] and "written twice" in got[0] and "lines 2 and 4" in got[0]


def test_k203_key_spelled_two_ways_that_load_equal(tree, capsys):
    """`on` and `true` are both True after loading, so they are one key to HA; `'on'` is a string."""
    _, lines, _ = tree({"packages/a.yaml": "a:\n  on: 1\n  true: 2\nb:\n  on: 1\n  'on': 2\n"}, capsys=capsys)
    assert [at(g) for g in only(lines, "K203")] == ["packages/a.yaml:3:3"]


def test_k203_an_aliased_mapping_is_reported_once(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            q: &q {k: 1}
            a: &x
              <<: *q
              k: 2
            b: *x
            c: *x
            """},
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K203")] == ["packages/a.yaml:4:3"]


def test_k203_anchors_do_not_cross_documents(tree, capsys):
    """Each file has its own anchors: the same names in two files are not a repeat."""
    _, lines, _ = tree(
        {"packages/a.yaml": "a: &x {k: 1}\nb: {<<: *x, j: 2}\n", "packages/b.yaml": "a: &x {k: 1}\nb: {<<: *x, j: 2}\n"},
        capsys=capsys,
    )
    assert only(lines, "K203") == []


def test_k203_is_reported_in_an_included_file(tree, capsys):
    _, lines, _ = tree(
        {
            "configuration.yaml": "automation: !include automations.yaml\n",
            "automations.yaml": """
                - id: a
                  triggers: []
                  actions:
                    - action: light.turn_on
                      target: &t
                        entity_id: light.a
                      data:
                        <<: *t
                        entity_id: light.b
                """,
        },
        toml='paths = ["."]\n',
        capsys=capsys,
    )
    got = only(lines, "K203")
    assert [at(g) for g in got] == ["automations.yaml:9:9"] and "`entity_id`" in got[0]


def test_k203_in_a_blueprint(tree, capsys):
    _, lines, _ = tree(
        {
            "configuration.yaml": "default_config:\n",
            "blueprints/automation/x/a.yaml": """
                blueprint: {name: X, domain: automation}
                triggers: []
                actions:
                  - action: light.turn_on
                    data: &d {brightness: 1}
                  - action: light.turn_on
                    data:
                      <<: *d
                      brightness: 2
                """,
        },
        toml='paths = ["."]\n',
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K203")] == ["blueprints/automation/x/a.yaml:9:7"]


def test_k203_in_a_yaml_dashboard_but_not_in_a_storage_dashboard(tree, capsys):
    _, lines, _ = tree(
        {
            "configuration.yaml": "default_config:\n",
            "boards/a.yaml": "views:\n  - cards:\n      - &c {type: tile}\n      - {<<: *c, type: button}\n",
            ".storage/lovelace": '{"data": {"config": {"views": [{"cards": [{"type": "tile", "type": "button"}]}]}}}',
        },
        toml='paths = ["."]\ndashboards = ["boards"]\n',
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K203")] == ["boards/a.yaml:4:18"]


def test_k203_ignore_with_a_reason_suppresses_it(tree, capsys):
    code, lines, _ = tree(
        {"packages/a.yaml": """
            a: &x {name: A}
            b:
              <<: *x
              # hass-lint: ignore[K203] the override is the point of the anchor
              name: B
            """},
        capsys=capsys,
    )
    assert code == 0 and lines == []


def test_k203_ignore_without_a_reason_suppresses_nothing(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            a: &x {name: A}
            b:
              <<: *x
              # hass-lint: ignore[K203]
              name: B
            """},
        capsys=capsys,
    )
    assert {line.split()[1] for line in lines} == {"K203", "H001"}


def test_k203_can_be_switched_off(tree, capsys):
    code, lines, _ = tree(
        {"packages/a.yaml": "a: &x {k: 1}\nb: {<<: *x, k: 2}\n"},
        toml='paths = ["packages"]\nignore = ["K203"]\n',
        capsys=capsys,
    )
    assert code == 0 and lines == []


# --- K204 script-turn-on-data -------------------------------------------------------------


def auto(step):
    """An automation package whose one action is `step` (YAML for the step, without the dash)."""
    return {"packages/a.yaml": "automation:\n  - id: a\n    triggers: []\n    actions:\n      - " + step.replace("\n", "\n        ") + "\n"}


def test_k204_a_script_field_in_data(tree, capsys):
    code, lines, _ = tree(
        auto("action: script.turn_on\ntarget:\n  entity_id: script.x\ndata:\n  tile: sensor.t\n"), capsys=capsys
    )
    got = only(lines, "K204")
    assert code == 1 and [at(g) for g in got] == ["packages/a.yaml:9:11"]
    assert "not a valid option at 'tile'" in got[0] and "`variables`" in got[0] and "services.py" in got[0]


def test_k204_variables_only_is_quiet(tree, capsys):
    _, lines, _ = tree(
        auto("action: script.turn_on\ntarget:\n  entity_id: script.x\ndata:\n  variables:\n    tile: sensor.t\n"),
        capsys=capsys,
    )
    assert only(lines, "K204") == []


def test_k204_direct_call_with_fields_is_quiet(tree, capsys):
    _, lines, _ = tree(auto("action: script.x\ndata:\n  tile: sensor.t\n"), capsys=capsys)
    assert only(lines, "K204") == []


@pytest.mark.parametrize("key", ["entity_id", "device_id", "area_id", "floor_id", "label_id", "exclude", "metadata"])
def test_k204_target_fields_in_data_are_what_the_schema_takes(tree, capsys, key):
    """The schema is an entity service schema: these keys are accepted in `data` as well as in `target`."""
    _, lines, _ = tree(auto(f"action: script.turn_on\ndata:\n  {key}: x\n  variables: {{a: 1}}\n"), capsys=capsys)
    assert only(lines, "K204") == []


@pytest.mark.parametrize("name", ["script.turn_off", "script.toggle", "Script.Turn_On"])
def test_k204_the_other_script_services_share_the_schema(tree, capsys, name):
    _, lines, _ = tree(auto(f"action: {name}\ndata:\n  tile: 1\n"), capsys=capsys)
    assert len(only(lines, "K204")) == 1


def test_k204_service_key_and_data_template(tree, capsys):
    _, lines, _ = tree(
        auto("service: script.turn_on\ndata_template:\n  tile: 1\n  other: 2\n"), capsys=capsys
    )
    assert [at(g) for g in only(lines, "K204")] == ["packages/a.yaml:7:11", "packages/a.yaml:8:11"]


def test_k204_every_extra_key_is_reported(tree, capsys):
    _, lines, _ = tree(
        auto("action: script.turn_on\ndata:\n  variables: {a: 1}\n  tile: 1\n  other: 2\n"), capsys=capsys
    )
    got = only(lines, "K204")
    assert len(got) == 2 and "'tile'" in got[0] and "'other'" in got[1]


def test_k204_templated_data_and_names_are_not_resolved(tree, capsys):
    for step in (
        'action: script.turn_on\ndata: "{{ payload }}"\n',
        'action: script.turn_on\ndata:\n  "{{ key }}": 1\n',
        'action: "{{ svc }}"\ndata:\n  tile: 1\n',
        'action: "script.{{ verb }}"\ndata:\n  tile: 1\n',
        "action: script.turn_on\n",
        "action: script.turn_on\ndata:\n",
        "action: script.turn_on\ndata: []\n",
    ):
        _, lines, _ = tree(auto(step), capsys=capsys)
        assert only(lines, "K204") == [], step


def test_k204_a_templated_value_under_a_plain_key_is_still_a_key(tree, capsys):
    _, lines, _ = tree(auto('action: script.turn_on\ndata:\n  tile: "{{ states(\'sensor.t\') }}"\n'), capsys=capsys)
    assert len(only(lines, "K204")) == 1


def test_k204_data_built_by_a_merge(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            script:
              s:
                sequence:
                  - action: script.turn_on
                    data: &d
                      variables: {a: 1}
                  - action: script.turn_on
                    data:
                      <<: *d
                      tile: 1
            """},
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K204")] == ["packages/a.yaml:10:11"]


def test_k204_inside_choose_if_repeat_and_parallel(tree, capsys):
    body = "action: script.turn_on\ndata:\n  tile: 1"
    _, lines, _ = tree(
        auto(
            "choose:\n  - conditions: []\n    sequence:\n      - " + body.replace("\n", "\n        ") + "\n"
            "default:\n  - if: []\n    then:\n      - " + body.replace("\n", "\n        ") + "\n"
        ),
        capsys=capsys,
    )
    assert len(only(lines, "K204")) == 2


def test_k204_in_a_blueprint_with_an_input(tree, capsys):
    _, lines, _ = tree(
        {
            "configuration.yaml": "default_config:\n",
            "blueprints/script/x/s.yaml": """
                blueprint: {name: X, domain: script, input: {d: {}}}
                sequence:
                  - action: script.turn_on
                    data: !input d
                  - action: script.turn_on
                    data:
                      tile: 1
                """,
        },
        toml='paths = ["."]\n',
        capsys=capsys,
    )
    assert [at(g) for g in only(lines, "K204")] == ["blueprints/script/x/s.yaml:7:7"]


TAP = "type: tile\nentity: light.a\ntap_action:\n  action: perform-action\n  perform_action: script.turn_on\n  target:\n    entity_id: script.x\n  data:\n    tile: sensor.t\n"


def board(card):
    return {
        "configuration.yaml": "default_config:\n",
        "boards/a.yaml": "views:\n  - cards:\n      - " + card.replace("\n", "\n        ") + "\n",
    }


def test_k204_dashboard_tap_action_perform_action(tree, capsys):
    _, lines, _ = tree(board(TAP), toml='paths = ["."]\ndashboards = ["boards"]\n', capsys=capsys)
    assert [at(g) for g in only(lines, "K204")] == ["boards/a.yaml:11:13"]


def test_k204_dashboard_legacy_call_service_key(tree, capsys):
    card = TAP.replace("action: perform-action", "action: call-service").replace("perform_action", "service")
    _, lines, _ = tree(board(card), toml='paths = ["."]\ndashboards = ["boards"]\n', capsys=capsys)
    assert len(only(lines, "K204")) == 1


def test_k204_dashboard_direct_script_call_and_variables_are_quiet(tree, capsys):
    for card in (
        TAP.replace("perform_action: script.turn_on", "perform_action: script.x"),
        TAP.replace("tile: sensor.t", "variables: {tile: sensor.t}"),
    ):
        _, lines, _ = tree(board(card), toml='paths = ["."]\ndashboards = ["boards"]\n', capsys=capsys)
        assert only(lines, "K204") == []


def test_k204_storage_dashboard(tree, capsys):
    card = {"type": "tile", "tap_action": {"action": "perform-action", "perform_action": "script.turn_on",
                                           "data": {"tile": "x"}}}
    storage = {"version": 1, "key": "lovelace", "data": {"config": {"views": [{"cards": [card]}]}}}
    _, lines, _ = tree({"configuration.yaml": "default_config:\n", ".storage/lovelace": storage}, toml='paths = ["."]\n',
                       capsys=capsys)
    assert len(only(lines, "K204")) == 1


def test_k204_ignore(tree, capsys):
    code, lines, _ = tree(
        {"packages/a.yaml": """
            script:
              s:
                sequence:
                  - action: script.turn_on
                    data:
                      # hass-lint: ignore[K204] fields are passed on purpose
                      tile: 1
            """},
        capsys=capsys,
    )
    assert code == 0 and lines == []


# --- L101 unknown-playback-control --------------------------------------------------------


def feature(controls):
    return board(f"type: tile\nentity: media_player.a\nfeatures:\n  - type: media-player-playback\n    controls: {controls}\n")


YAML_BOARD = 'paths = ["."]\ndashboards = ["boards"]\n'


def test_l101_short_names(tree, capsys):
    code, lines, _ = tree(feature("[previous, play_pause, next]"), toml=YAML_BOARD, capsys=capsys)
    got = only(lines, "L101")
    assert code == 1 and [at(g) for g in got] == ["boards/a.yaml:7:24", "boards/a.yaml:7:34", "boards/a.yaml:7:46"]
    assert "`previous`" in got[0] and "Did you mean `media_previous_track`" in got[0]
    assert "20261125.4" in got[0] and "types.ts" in got[0]


def test_l101_service_style_names_are_quiet(tree, capsys):
    _, lines, _ = tree(feature("[media_previous_track, media_play_pause, shuffle]"), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L101") == []


def test_l101_every_allowed_name_is_quiet(tree, capsys):
    _, lines, _ = tree(feature("[" + ", ".join(docscan.PLAYBACK_CONTROLS) + "]"), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L101") == []


def test_l101_default_controls_and_other_features_are_quiet(tree, capsys):
    card = (
        "type: tile\nentity: media_player.a\nfeatures:\n  - type: media-player-playback\n"
        "  - type: media-player-volume-slider\n    controls: [bogus]\n"
    )
    _, lines, _ = tree(board(card), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L101") == []


def test_l101_a_templated_item_is_not_resolved(tree, capsys):
    _, lines, _ = tree(feature("['{{ c }}', '[[c]]', '${c}']"), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L101") == []


def test_l101_a_number_boolean_or_null_is_no_name(tree, capsys):
    _, lines, _ = tree(feature("[3, null, true]"), toml=YAML_BOARD, capsys=capsys)
    got = only(lines, "L101")
    assert len(got) == 3 and "`3`" in got[0] and "`null`" in got[1] and "`true`" in got[2]


def test_l101_an_input_placeholder_is_not_a_name(tree, capsys):
    _, lines, _ = tree(
        {
            "configuration.yaml": "default_config:\n",
            "blueprints/script/x/s.yaml": """
                blueprint: {name: X, domain: script}
                sequence:
                  - action: x.y
                    data:
                      features:
                        - type: media-player-playback
                          controls: [!input c]
                """,
        },
        toml='paths = ["."]\n',
        capsys=capsys,
    )
    assert only(lines, "L101") == []


def test_l101_controls_that_is_not_a_list_is_left_to_the_frontend(tree, capsys):
    _, lines, _ = tree(feature("play_pause"), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L101") == []


def test_l101_names_are_case_sensitive(tree, capsys):
    _, lines, _ = tree(feature("[Shuffle]"), toml=YAML_BOARD, capsys=capsys)
    assert len(only(lines, "L101")) == 1


def test_l101_inside_a_stack_and_a_storage_dashboard(tree, capsys):
    cards = [{"type": "vertical-stack", "cards": [{"type": "tile", "features": [
        {"type": "media-player-playback", "controls": ["previous", "media_stop"]}]}]}]
    storage = {"version": 1, "key": "lovelace", "data": {"config": {"views": [{"cards": cards}]}}}
    _, lines, _ = tree({"configuration.yaml": "default_config:\n", ".storage/lovelace": storage}, toml='paths = ["."]\n',
                       capsys=capsys)
    assert len(only(lines, "L101")) == 1


def test_l101_ignore(tree, capsys):
    card = (
        "type: tile\nentity: media_player.a\nfeatures:\n  - type: media-player-playback\n"
        "    # hass-lint: ignore[L101] a newer frontend adds this name\n    controls: [previous]\n"
    )
    code, lines, _ = tree(board(card), toml=YAML_BOARD, capsys=capsys)
    assert code == 0 and lines == []


def test_the_new_rules_are_registered_and_on_by_default(tree, capsys):
    from hass_lint.config import DEFAULT_OFF
    from hass_lint.rules import CODES

    assert {"K203", "K204", "L101"} <= set(CODES) and not {"K203", "K204", "L101"} & DEFAULT_OFF


# --- K203 fix round: one run, many files; labels; the key as HA logs it -------------------


def test_k203_every_file_of_many_is_checked(tree, capsys):
    """Node ids are reused once a file's nodes are freed; a repeat in a later file must still be reported."""
    texts = {f"packages/f{n}.yaml": "b1: {name: x, name: y}\n" for n in range(40)}
    _, lines, _ = tree(texts, capsys=capsys)
    got = only(lines, "K203")
    assert len(got) == 40 and len({at(g).split(":")[0] for g in got}) == 40
    annotatedyaml = pytest.importorskip("annotatedyaml")
    records = []

    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record)

    log = logging.getLogger("annotatedyaml.constructors")
    handler = Catch(logging.WARNING)
    log.addHandler(handler)
    try:
        for text in texts.values():
            annotatedyaml.parse_yaml(text)
    finally:
        log.removeHandler(handler)
    warned = len(records)
    assert warned == len(got)


def test_k203_a_merge_source_reached_early_is_not_called_written_twice(tree, capsys):
    _, lines, _ = tree(
        {"packages/a.yaml": """
            base: &base {k: 1}
            top:
              <<: &mid
                <<: *base
                k: 2
            other: *mid
            """},
        capsys=capsys,
    )
    got = only(lines, "K203")
    assert len(got) == 2 and not any("written twice" in g for g in got)


@pytest.mark.parametrize("written, logged", [("on", "True"), ("yes", "True"), ("off", "False"), ("0x1", "1"), ("~", "None")])
def test_k203_names_the_key_as_ha_logs_it(tree, capsys, written, logged):
    first = {"on": "true", "yes": "true", "off": "false", "0x1": "1", "~": "null"}[written]
    _, lines, _ = tree({"packages/a.yaml": f"a:\n  {first}: 1\n  {written}: 2\n"}, capsys=capsys)
    got = only(lines, "K203")
    assert len(got) == 1 and f'contains duplicate key "{logged}"' in got[0]
    assert (f"`{written}` (HA reads it as `{logged}`)" in got[0]) == (written != logged)


def test_a_key_that_cannot_be_constructed_is_a_parse_error(tree, capsys):
    code, _, err = tree({"packages/a.yaml": "x: {2020-13-45: 1}\n"}, capsys=capsys)
    assert code == 2 and "a.yaml:1: does not parse" in err


def test_a_list_that_holds_itself_does_not_hang_k203(tree, capsys):
    code, _, err = tree({"packages/a.yaml": "a: &a [1, *a]\n"}, capsys=capsys)
    assert code == 2 and "a.yaml:1: does not parse" in err


def test_k203_a_merge_bomb_records_each_repeat_once(tmp_path):
    """`a_n: {<<: [*a_n-1, *a_n-1]}` repeats `k` 2**n times as it is flattened; the loader keeps one record per
    distinct finding, so memory follows the findings and not the flattening. Counted, not measured."""
    from hass_lint.loader import Tree

    levels = 12
    lines = ["a0: &a0 {k: 1}"] + [f"a{n}: &a{n} {{<<: [*a{n - 1}, *a{n - 1}]}}" for n in range(1, levels + 1)]
    (tmp_path / "bomb.yaml").write_text("\n".join(lines) + "\n")
    tree = Tree(root=tmp_path, boundary=tmp_path)
    tree.load_file(tmp_path / "bomb.yaml")
    assert len(tree.duplicates) == levels


def test_k203_the_same_anchor_merged_twice_is_a_repeat_on_any_pyyaml(tree, capsys):
    """HA runs PyYAML 6.0.3, where `<<: [*a, *a]` repeats `k`; 6.0.4 would merge the shared key once.
    hass-lint flattens merges itself, so the finding does not depend on the installed PyYAML."""
    _, lines, _ = tree({"packages/a.yaml": "a: &a {k: 1}\nb:\n  <<: [*a, *a]\n"}, capsys=capsys)
    assert [at(g) for g in only(lines, "K203")] == ["packages/a.yaml:3:3"]


# --- L102 unknown-icon --------------------------------------------------------------------


def test_l102_a_name_that_is_not_in_the_set(tree, capsys):
    code, lines, _ = tree(board("type: tile\nentity: light.a\nicon: mdi:bell-question-outline\n"), toml=YAML_BOARD,
                          capsys=capsys)
    got = only(lines, "L102")
    assert code == 0 and len(got) == 1 and at(got[0]).startswith("boards/a.yaml:")
    assert "`mdi:bell-question-outline`" in got[0] and " warning: " in got[0]
    assert mdi_icons.MDI_VERSION in got[0] and mdi_icons.HA_VERSION in got[0] and "Did you mean `mdi:" in got[0]


def test_l102_can_be_made_an_error(tree, capsys):
    code, lines, _ = tree(board("type: tile\nicon: mdi:nope-nope\n"), toml=YAML_BOARD + '[severity]\nL102 = "error"\n',
                          capsys=capsys)
    assert code == 1 and len(only(lines, "L102")) == 1


@pytest.mark.parametrize("icon", [
    "mdi:bell-outline", "mdi:home-assistant",
    # drawn by the frontend itself, and not in @mdi/svg
    "mdi:music-assistant", "mdi:esphome", "mdi:matter", "mdi:mqtt",
    "mdi:home:anything",  # ha-icon takes the text between the first two colons
    "'mdi:bell-outline '",  # cv.icon strips it
    # not written out: a template, a card's own placeholder, the start of a name, another prefix
    "\"mdi:{{ x }}\"", "\"{% if x %}mdi:nope{% endif %}\"", "mdi:battery-[[level]]", "mdi:weather-${state}",
    "mdi:battery-", "\"[[[ return 'mdi:nope' ]]]\"", "phu:nope", "hass:nope", "'mdi:'",
    # not read (README, Known limits)
    "'mdi:home assistant'", "mdi:bell.outline",
])
def test_l102_quiet(tree, capsys, icon):
    _, lines, _ = tree(board(f"type: tile\nicon: {icon}\n"), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L102") == []


@pytest.mark.parametrize("icon", ["mdi:mdi:home", "mdi:Home", "mdi:home_outline", "'mdi:nope '"])
def test_l102_reported(tree, capsys, icon):
    _, lines, _ = tree(board(f"type: tile\nicon: {icon}\n"), toml=YAML_BOARD, capsys=capsys)
    assert len(only(lines, "L102")) == 1


def test_l102_reads_keys_that_name_an_icon_and_not_prose_or_comments(tree, capsys):
    card = (
        "type: custom:x\nsidebar_icon: mdi:nope-a\nicon_on: mdi:nope-b\n# icon: mdi:nope-c\n"
        "content: mdi:nope-d\nname: an icon like mdi:nope-e\nnotification_icon: mdi:nope-f\nicons: [mdi:nope-g]\n"
    )
    _, lines, _ = tree(board(card), toml=YAML_BOARD, capsys=capsys)
    assert [line.split("`")[1] for line in only(lines, "L102")] == ["mdi:nope-a", "mdi:nope-b"]


def test_l102_in_a_package_and_a_storage_dashboard(tree, capsys):
    storage = {"version": 1, "key": "lovelace", "data": {"config": {"views": [{"icon": "mdi:nope-view"}]}}}
    _, lines, _ = tree(
        {"configuration.yaml": "input_boolean:\n  a:\n    icon: mdi:nope-helper\n", ".storage/lovelace": storage},
        toml='paths = ["."]\n', capsys=capsys)
    assert [at(g).rsplit(":", 2)[0] for g in only(lines, "L102")] == [".storage/lovelace", "configuration.yaml"]


def test_l102_ignore_with_a_reason(tree, capsys):
    card = "type: tile\n# hass-lint: ignore[L102] added in a newer MDI\nicon: mdi:nope-nope\n"
    _, lines, _ = tree(board(card), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "L102") == []


# --- K205 boolean-in-mode-list ------------------------------------------------------------


def climate(feature_type, key, modes):
    return board(f"type: tile\nentity: climate.a\nfeatures:\n  - type: {feature_type}\n    {key}: {modes}\n")


@pytest.mark.parametrize("key", ["hvac_modes", "fan_modes", "preset_modes", "swing_modes"])
def test_k205_an_unquoted_off(tree, capsys, key):
    code, lines, _ = tree(climate("x", key, "[off, heat]"), toml=YAML_BOARD, capsys=capsys)
    got = only(lines, "K205")
    assert code == 0 and len(got) == 1 and at(got[0]).startswith("boards/a.yaml:") and " warning: " in got[0]
    assert f"`{key}` holds the boolean `false`" in got[0]
    assert ("cannot be selected" in got[0]) == (key != "hvac_modes")  # no entity takes a written-out hvac list


def test_k205_one_finding_names_each_boolean_once(tree, capsys):
    _, lines, _ = tree(climate("x", "fan_modes", "[off, on, no, low]"), toml=YAML_BOARD, capsys=capsys)
    got = only(lines, "K205")
    assert len(got) == 1 and "the boolean `false` and `true`:" in got[0]


@pytest.mark.parametrize("key, modes", [
    ("hvac_modes", "['off', \"on\", heat]"),
    ("hvac_modes", "off"),  # not a list
    ("hvac_modes", "\"{{ ['off', 'heat'] }}\""),
    ("hvac_modes", "[null, 0, heat]"),  # not what this rule is about
    ("swing_horizontal_modes", "[off]"),
    ("options", "[off]"),
])
def test_k205_quiet(tree, capsys, key, modes):
    _, lines, _ = tree(climate("x", key, modes), toml=YAML_BOARD, capsys=capsys)
    assert only(lines, "K205") == []


def test_k205_in_a_package_and_can_be_made_an_error(tree, capsys):
    code, lines, _ = tree(
        {"configuration.yaml": "mqtt:\n  - fan:\n      name: a\n      command_topic: a/set\n      preset_mode_command_topic: a/p\n"
                               "      preset_modes: [off, low]\n"},
        toml='paths = ["."]\n[severity]\nK205 = "error"\n', capsys=capsys)
    assert code == 1 and [at(g) for g in only(lines, "K205")] == ["configuration.yaml:6:21"]
