"""tools/gen_deprecations.py reads two tables from core's template const.py: an entry written in a way
it cannot read stops it, so none is left out of D104 unnoticed."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "gen_deprecations", Path(__file__).resolve().parent.parent / "tools" / "gen_deprecations.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

TITLES = {"template.cover_key": "Cover title", "template.fan_key": "Fan title"}
TABLE = 'ACTIONS = {"tilt": "set_tilt"}\n'
COVER = ('DeprecatedTemplateOptions(platform=Platform.COVER, options=ACTIONS, translation_key="cover_key",\n'
         '    breaks_in_ha_version="2027.6.0", requires_mapped_option=True)')
FAN = ('IncompleteTemplateOptionGroup(platform=Platform.FAN, options=("a", "b", "c"), list_option="b",\n'
       '    translation_key="fan_key", breaks_in_ha_version="2027.6.0")')
GOOD = f"{TABLE}COVER = {COVER}\nFAN = {FAN}\n"


def test_both_classes_are_read():
    actions, groups = gen.template_requirements(GOOD, TITLES)
    assert [(a["domain"], a["actions"], a["repair"]) for a in actions] == [
        ("cover", {"tilt": "set_tilt"}, "Cover title")]
    assert [(g["domain"], g["options"], g["list_option"]) for g in groups] == [("fan", ("a", "b", "c"), "b")]


@pytest.mark.parametrize("extra, said", [
    (f"MORE: TemplateOptionsDeprecation = {FAN}", "plain `NAME = ...`"),
    (f"MORE: TemplateOptionsDeprecation = {COVER}", "plain `NAME = ...`"),
    (f"ALL = ({FAN},)", "plain `NAME = ...`"),
    (f"ALL = ({COVER},)", "plain `NAME = ...`"),
    (f"MORE = {FAN[:-1]}, parent_option=CONF_ATTRIBUTES)", "parent_option"),
    (f"MORE = {COVER[:-1]}, parent_option=CONF_ATTRIBUTES)", "parent_option"),
    (f"MORE = {COVER.replace('options=ACTIONS', 'options=OTHER')}", "not a plain `NAME = {...}` table"),
])
def test_an_entry_it_cannot_read_stops_it(capsys, extra, said):
    with pytest.raises(SystemExit) as stop:
        gen.template_requirements(GOOD + extra + "\n", TITLES)
    assert stop.value.code == 2 and said in capsys.readouterr().err
