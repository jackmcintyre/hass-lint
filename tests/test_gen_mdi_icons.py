"""tools/gen_mdi_icons.py follows a Home Assistant release to the icon set it draws, and stops when a file
has changed shape, so a short or wrong list is never written."""

import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest

from hass_lint import mdi_icons

spec = importlib.util.spec_from_file_location(
    "gen_mdi_icons", Path(__file__).resolve().parent.parent / "tools" / "gen_mdi_icons.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

HA_ICON = """const mdiDeprecatedIcons: DeprecatedIcon = {};
const CUSTOM_ICONS: Record<string, () => Promise<string>> = {
  "home-assistant": () =>
    import("../x").then((mod) => mod.a),
  esphome: () =>
    import("../y").then((mod) => mod.b),
};
"""


def npm(*names):
    body, out = json.dumps([{"name": n} for n in names]).encode(), io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        info = tarfile.TarInfo("package/meta.json")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def release(monkeypatch, ha_icon=HA_ICON):
    files = {
        "core/2030.1.0/homeassistant/components/frontend/manifest.json": {"requirements": ["home-assistant-frontend==9.9"]},
        "frontend/9.9/package.json": {"dependencies": {"@mdi/svg": "8.0.1"}},
        "frontend/9.9/build-scripts/removedIcons.json": [{"name": "old-one"}],
    }

    def fetch(url):
        if url == gen.NPM.format("8.0.1"):
            return npm("abacus", "home-assistant")
        path = url.removeprefix(gen.RAW + "/")
        return ha_icon.encode() if path.endswith("ha-icon.ts") else json.dumps(files[path]).encode()

    monkeypatch.setattr(gen, "fetch", fetch)
    monkeypatch.setattr(gen, "MINIMUM", 2)


def test_the_list_holds_mdi_the_frontends_own_and_the_ones_it_adds_back(monkeypatch, capsys):
    release(monkeypatch)
    gen.main("2030.1.0")
    made: dict = {}
    exec(capsys.readouterr().out, made)
    assert made["NAMES"] == {"abacus", "home-assistant", "esphome", "old-one"}
    assert (made["HA_VERSION"], made["FRONTEND_VERSION"], made["MDI_VERSION"]) == ("2030.1.0", "9.9", "8.0.1")


@pytest.mark.parametrize("source, said", [
    (HA_ICON.replace("= {};", '= { old: { removeIn: "1" } };'), "renamed or removed"),
    (HA_ICON.replace("CUSTOM_ICONS", "OWN_ICONS"), "no CUSTOM_ICONS"),
    (HA_ICON.replace("esphome:", "'esphome':"), "could not be read"),
    (HA_ICON.replace("esphome:", "esp_home:"), "could not be read"),
])
def test_a_changed_frontend_stops_it(monkeypatch, capsys, source, said):
    release(monkeypatch, source)
    with pytest.raises(SystemExit) as stop:
        gen.main("2030.1.0")
    out = capsys.readouterr()
    assert stop.value.code == 2 and said in out.err and out.out == ""


def test_a_short_icon_set_stops_it(monkeypatch, capsys):
    release(monkeypatch)
    monkeypatch.setattr(gen, "MINIMUM", 3)
    with pytest.raises(SystemExit) as stop:
        gen.main("2030.1.0")
    out = capsys.readouterr()
    assert stop.value.code == 2 and "only 2 names" in out.err and out.out == ""


def test_the_shipped_list_is_whole():
    assert len(mdi_icons.NAMES) > 7000 and {"home", "home-assistant", "music-assistant", "mqtt"} <= mdi_icons.NAMES
