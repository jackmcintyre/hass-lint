"""tools/gen_attributes.py lists a core checkout's attribute names, leaving out every one it shows to be a boolean."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "gen_attributes", Path(__file__).resolve().parent.parent / "tools" / "gen_attributes.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

NAMES = ["title", "level", "annotated", "private", "mapped", "constant", "compared", "recorded", "restore", "wifi_led"]
CONST = "class XStateAttribute(StrEnum):\n" + "".join(f'    {n.upper()} = "{n}"\n' for n in NAMES)
ENTITY = """PROP_TO_ATTR = {"mapped_prop": XStateAttribute.MAPPED}

class X:
    _attr_private: bool | None = None

    @property
    def title(self) -> str: ...
    @property
    def annotated(self) -> bool: ...
    @property
    def mapped_prop(self) -> bool: ...

    def state_attributes(self):
        data = {XStateAttribute.TITLE: self.title, XStateAttribute.ANNOTATED: self.annotated}
        data[XStateAttribute.PRIVATE] = self._attr_private
        data[XStateAttribute.CONSTANT] = True
        data[XStateAttribute.COMPARED] = self.title == ""
        data[XStateAttribute.LEVEL] = 3
        return data
"""


@pytest.fixture
def core(tmp_path, monkeypatch):
    for name, text in {"homeassistant/components/x/const.py": CONST, "homeassistant/components/x/entity.py": ENTITY,
                       "tests/components/x/snapshots/test_x.ambr": "      'recorded': False,\n      'level': 3,\n"}.items():
        path = tmp_path / "core" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git = ["git", "-C", str(tmp_path / "core"), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"], ["tag", "1.0"]):
        subprocess.run(git + args, check=True)
    monkeypatch.setattr(gen, "MODULE", tmp_path / "attributes.py")
    monkeypatch.setattr(gen, "MINIMUM", 2)
    return str(tmp_path / "core")


def made(module) -> dict:
    out: dict = {}
    exec(module.read_text(), out)
    return out


def test_every_kind_of_boolean_is_left_out(core):
    gen.main(core, "1.0")
    assert made(gen.MODULE)["NOT_BOOLEAN"] == {"title", "level"}
    assert made(gen.MODULE)["CORE_VERSION"] == "1.0"


def test_a_name_new_since_the_last_list_is_named(core, capsys):
    gen.MODULE.write_text('NOT_BOOLEAN = frozenset("""\ntitle\n""".split())\n')
    gen.main(core, "1.0")
    assert "new, read each: level\n" in capsys.readouterr().err


def test_a_short_list_writes_nothing(core, monkeypatch, capsys):
    monkeypatch.setattr(gen, "MINIMUM", 3)
    with pytest.raises(SystemExit) as stop:
        gen.main(core, "1.0")
    assert stop.value.code == 2 and not gen.MODULE.exists()
    assert "only 2 names" in capsys.readouterr().err
