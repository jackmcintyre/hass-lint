"""Custom integrations (0.6.0): discovery, opt-outs, the Q103 warning, and what is never read."""

from __future__ import annotations

import json

import pytest

from hass_lint.cli import main

NO_PU = ("async def async_setup_entry(hass, entry, add):\n"
         "    add([])\n")


def integration(folder, **extra):
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"domain": folder.name, "name": "X", "iot_class": "calculated",
                                                      "config_flow": True, "single_config_entry": True, **extra}))
    (folder / "__init__.py").write_text(
        "async def async_setup_entry(hass, entry):\n    entry.runtime_data = 1\n    return True\n\n\n"
        "async def async_unload_entry(hass, entry):\n    return True\n")
    (folder / "sensor.py").write_text(NO_PU)
    return folder


def run(capsys, argv=("check",)):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err


NAMED = 'integrations = ["custom_components"]\n'


@pytest.fixture
def config(tmp_path, monkeypatch):
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    (tmp_path / "hass-lint.toml").write_text(NAMED)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_named_custom_components_are_checked(config, capsys):
    integration(config / "custom_components" / "thing")
    code, lines, _ = run(capsys)
    assert code == 1 and len(lines) == 1
    assert lines[0].startswith("custom_components/thing/sensor.py:1:1 Q202 parallel-updates ")


def test_a_config_folders_custom_components_is_opt_in(config, capsys):
    # Reviewer item 2: HACS integrations in a config folder never turn CI red by default.
    (config / "hass-lint.toml").unlink()
    integration(config / "custom_components" / "thing")
    code, lines, err = run(capsys)
    assert code == 0 and lines == []
    assert 'custom_components: not checked by the Q rules: thing; to check one, name it in `integrations`' in err


def test_a_standalone_integration_repo_is_checked_by_default(tmp_path, monkeypatch, capsys):
    integration(tmp_path / "custom_components" / "thing")
    (tmp_path / "hacs.json").write_text('{"name": "Thing"}\n')
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("on: push\n")  # not read as a package
    monkeypatch.chdir(tmp_path)
    code, lines, err = run(capsys)
    assert code == 1 and [x.split()[1] for x in lines] == ["Q202"], err


def test_an_integration_repo_with_a_dev_configuration_yaml_is_still_checked(tmp_path, monkeypatch, capsys):
    integration(tmp_path / "custom_components" / "thing")
    (tmp_path / "hacs.json").write_text('{"name": "Thing"}\n')
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'thing'\n")  # as in every HACS repo probed
    monkeypatch.chdir(tmp_path)
    code, lines, err = run(capsys)
    assert code == 1 and [x.split()[1] for x in lines] == ["Q202"] and "not checked by the Q rules" not in err


def test_a_config_folder_with_a_hacs_json_is_still_a_config_folder(tmp_path, monkeypatch, capsys):
    # Review round 2, L1: configuration.yaml + hacs.json and no Python project files is a config folder.
    integration(tmp_path / "custom_components" / "thirdparty")
    (tmp_path / "hacs.json").write_text('{"name": "x"}\n')
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    monkeypatch.chdir(tmp_path)
    code, lines, err = run(capsys)
    assert code == 0 and lines == [] and "not checked by the Q rules: thirdparty" in err


def test_an_integration_repo_with_several_integrations_checks_them_all(tmp_path, monkeypatch, capsys):
    # L3: a HACS repo with two integrations used to say "no YAML files to check".
    integration(tmp_path / "custom_components" / "a")
    integration(tmp_path / "custom_components" / "b")
    (tmp_path / "hacs.json").write_text('{"name": "x"}\n')
    monkeypatch.chdir(tmp_path)
    code, lines, _ = run(capsys)
    assert code == 1 and sorted(x.split(":")[0] for x in lines) == ["custom_components/a/sensor.py",
                                                                    "custom_components/b/sensor.py"]


def test_integrations_out_of_reach_get_a_hint(tmp_path, monkeypatch, capsys):
    # L3: a hacs.json in a subfolder: no YAML, but say how to run the Q rules.
    integration(tmp_path / "sub" / "custom_components" / "one")
    (tmp_path / "sub" / "hacs.json").write_text('{"name": "x"}\n')
    monkeypatch.chdir(tmp_path)
    code, _lines, err = run(capsys)
    assert code == 2 and "it holds custom integrations (sub/custom_components)" in err
    assert 'name them in `integrations` (e.g. integrations = ["sub/custom_components"])' in err


def test_unlisted_integrations_are_named(tmp_path, monkeypatch, capsys):
    # L2: with `integrations` set, a second integration beside the named one is never left out silently.
    integration(tmp_path / "custom_components" / "mine")
    integration(tmp_path / "custom_components" / "added_later")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.yaml").write_text("input_boolean:\n  x:\n")
    (tmp_path / "hass-lint.toml").write_text('paths = ["pkg"]\nintegrations = ["custom_components/mine"]\n')
    monkeypatch.chdir(tmp_path)
    code, lines, err = run(capsys)
    assert code == 1 and all(x.startswith("custom_components/mine/") for x in lines)
    assert "custom_components: not checked by the Q rules: added_later; to check one" in err
    (tmp_path / "hass-lint.toml").write_text('paths = ["pkg"]\nintegrations = ["custom_components"]\n')
    assert "not checked by the Q rules" not in run(capsys)[2]


def test_a_repo_without_hacs_json_is_not_an_integration_repo(tmp_path, monkeypatch, capsys):
    integration(tmp_path / "custom_components" / "thing")
    monkeypatch.chdir(tmp_path)
    code, _lines, err = run(capsys)
    assert code == 2 and "no YAML files to check" in err


def test_message_names_rule_tier_page_core_check_and_that_it_is_advisory(config, capsys):
    integration(config / "custom_components" / "thing")
    msg = run(capsys)[1][0]
    for part in ("Quality Scale Silver rule parallel-updates",
                 "https://contributors.home-assistant.io/core/quality-scale/parallel-updates/",
                 "`home-assistant-missing-parallel-updates`", "a guide for custom integrations",
                 "the rules of the scale are still a good guide", "`# hass-lint: ignore[Q202] <reason>`"):
        assert part in msg, part


@pytest.mark.parametrize("arg", ["custom_components", "custom_components/thing"])
def test_integration_or_custom_components_folder_as_a_path(tmp_path, monkeypatch, capsys, arg):
    folder = integration(tmp_path / "custom_components" / "thing")
    (folder / "services.yaml").write_text("refresh:\n  fields: {}\n")  # not read as a package
    monkeypatch.chdir(tmp_path)
    code, lines, err = run(capsys, ["check", arg])
    assert code == 1 and [x.split()[1] for x in lines] == ["Q202"], err


def test_integrations_key(tmp_path, monkeypatch, capsys):
    integration(tmp_path / "vendor" / "thing")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.yaml").write_text("input_boolean:\n  x:\n")
    (tmp_path / "hass-lint.toml").write_text('paths = ["pkg"]\nintegrations = ["vendor"]\n')
    monkeypatch.chdir(tmp_path)
    code, lines, _ = run(capsys)
    assert code == 1 and lines[0].startswith("vendor/thing/sensor.py:")


@pytest.mark.parametrize("value, why", [('["nope"]', "integrations path not found: nope"),
                                        ('["file.py"]', "integrations entry must be a folder (an integration, or a folder of them): file.py"),
                                        ('["empty"]', "integrations path has no manifest.json: empty")])
def test_integrations_key_must_name_integrations(tmp_path, monkeypatch, capsys, value, why):
    (tmp_path / "empty").mkdir()
    (tmp_path / "file.py").write_text("X = 1\n")
    (tmp_path / "configuration.yaml").write_text("default_config:\n")
    (tmp_path / "hass-lint.toml").write_text(f"integrations = {value}\n")
    monkeypatch.chdir(tmp_path)
    code, _, err = run(capsys)
    assert code == 2 and why in err


def test_exempt_with_a_comment_is_an_opt_out(config, capsys):
    folder = integration(config / "custom_components" / "thing")
    (folder / "quality_scale.yaml").write_text(
        "rules:\n  parallel-updates:\n    status: exempt\n    comment: Entities never poll.\n  runtime-data: done\n")
    assert run(capsys)[0] == 0


@pytest.mark.parametrize("entry", ["  parallel-updates: exempt\n",
                                   "  parallel-updates:\n    status: exempt\n    comment: ''\n"])
def test_exempt_without_a_comment_suppresses_nothing(config, capsys, entry):
    folder = integration(config / "custom_components" / "thing")
    (folder / "quality_scale.yaml").write_text("rules:\n" + entry)
    code, lines, _ = run(capsys)
    assert code == 1 and sorted(x.split()[1] for x in lines) == ["H001", "Q202"]
    assert any(x.startswith("custom_components/thing/quality_scale.yaml:2:3 H001") for x in lines)


def test_inline_ignore_in_python(config, capsys):
    folder = integration(config / "custom_components" / "thing")
    (folder / "sensor.py").write_text("# hass-lint: ignore[Q202] updates are pushed, never polled\n" + NO_PU)
    assert run(capsys)[0] == 0
    (folder / "sensor.py").write_text('X = "# hass-lint: ignore[Q202] in a string"\n' + NO_PU)
    code, lines, _ = run(capsys)
    assert code == 1 and "Q202" in lines[0]
    (folder / "sensor.py").write_text('X = f"""\n# hass-lint: ignore[Q202] in an f-string {1}\n"""\n' + NO_PU)
    assert run(capsys)[0] == 1


def test_q103_is_a_warning(config, capsys):
    folder = integration(config / "custom_components" / "thing", single_config_entry=False)
    (folder / "sensor.py").write_text("PARALLEL_UPDATES = 0\n" + NO_PU)
    (folder / "config_flow.py").write_text(
        "class Flow(ConfigFlow, domain='thing'):\n    async def async_step_user(self, user_input=None):\n"
        "        return self.async_create_entry(title='x', data={})\n")
    code, lines, err = run(capsys)
    assert code == 0 and len(lines) == 1 and " Q103 unique-config-entry warning: " in lines[0]
    assert "1 finding(s), 1 of them warnings" in err
    code, lines, _ = run(capsys, ["check", "--format", "github"])
    assert code == 0 and lines[0].startswith("::warning file=custom_components/thing/config_flow.py,line=1,")


def test_a_module_outside_the_folder_is_not_read(config, capsys, tmp_path_factory):
    folder = integration(config / "custom_components" / "thing")
    outside = tmp_path_factory.mktemp("elsewhere") / "light.py"
    outside.write_text(NO_PU)
    (folder / "light.py").symlink_to(outside)
    _code, lines, err = run(capsys)
    assert [x.split()[1] for x in lines] == ["Q202"] and "sensor.py" in lines[0]
    assert "light.py: refusing to read light.py: it resolves outside thing; not read" in err


def test_bad_python_or_manifest_is_a_note(config, capsys):
    folder = integration(config / "custom_components" / "thing")
    (folder / "broken.py").write_text("def (:\n")
    integration(config / "custom_components" / "other")
    (config / "custom_components" / "other" / "manifest.json").write_text("{ nope")
    code, lines, err = run(capsys)
    assert code == 1 and [x.split()[1] for x in lines] == ["Q202"]
    assert "broken.py: not valid Python 3 source; module not checked" in err
    assert "other/manifest.json: not valid JSON; integration not checked" in err


def test_q_rules_can_be_selected_and_ignored(config, capsys):
    integration(config / "custom_components" / "thing")
    (config / "hass-lint.toml").write_text(NAMED + 'ignore = ["Q2"]\n')
    assert run(capsys)[0] == 0


def test_an_integration_folder_symlinked_outside_is_refused(config, capsys, tmp_path_factory):
    # Reviewer item 1: read in full before, and reported at a path outside the repo.
    outside = integration(tmp_path_factory.mktemp("elsewhere") / "evil")
    (config / "custom_components").mkdir()
    (config / "custom_components" / "evil").symlink_to(outside)
    code, lines, err = run(capsys)
    assert code == 0 and lines == []
    assert "custom_components/evil: refusing to read evil: it resolves outside custom_components; not read" in err
    assert str(outside) not in err


def test_a_manifest_symlinked_outside_is_refused(config, capsys, tmp_path_factory):
    folder = integration(config / "custom_components" / "thing")
    outside = tmp_path_factory.mktemp("elsewhere") / "m.json"
    outside.write_text((folder / "manifest.json").read_text())
    (folder / "manifest.json").unlink()
    (folder / "manifest.json").symlink_to(outside)
    code, lines, err = run(capsys)
    assert code == 0 and lines == [] and "refusing to read manifest.json: it resolves outside thing" in err
    assert str(outside) not in err


@pytest.mark.parametrize("name, body, note", [
    ("deep.py", "x = " + "+".join(["1"] * 200_000) + "\n", "deep.py: not valid Python 3 source"),
    ("manifest.json", "[" * 100_000 + "]" * 100_000, "manifest.json: not "),  # 3.12 raises; 3.14 parses a list
    ("quality_scale.yaml", "rules: " + "[" * 50_000 + "]" * 50_000 + "\n", "quality_scale.yaml: does not parse"),
])
def test_a_deeply_nested_file_is_a_note_not_an_exit(config, capsys, name, body, note):
    # Reviewer item 4: RecursionError used to end the run with "internal error", exit 2.
    folder = integration(config / "custom_components" / "thing")
    integration(config / "custom_components" / "other")
    (folder / name).write_text(body)
    code, lines, err = run(capsys)
    assert code == 1 and "Q202" in lines[-1] and note in err, err


def test_an_unreadable_module_is_a_note(config, capsys):
    import os

    folder = integration(config / "custom_components" / "thing")
    (folder / "secret.py").write_text("X = 1\n")
    (folder / "secret.py").chmod(0)
    try:
        if os.access(folder / "secret.py", os.R_OK):
            pytest.skip("running as a user who can read anything")
        code, _lines, err = run(capsys)
    finally:
        (folder / "secret.py").chmod(0o644)
    assert code == 1 and "secret.py: cannot be read (PermissionError); module not checked" in err
    assert "internal error" not in err


def test_a_module_with_a_bom_is_read(config, capsys):
    # Reviewer item 6: a BOM read as "not valid Python", so the module was skipped and its finding lost.
    folder = integration(config / "custom_components" / "thing")
    (folder / "sensor.py").write_bytes(b"\xef\xbb\xbf" + NO_PU.encode())
    code, lines, err = run(capsys)
    assert code == 1 and "sensor.py:1:1 Q202" in lines[0] and "not valid" not in err


def test_q201_cites_only_the_check_core_has(config, capsys):
    folder = integration(config / "custom_components" / "thing")
    (folder / "sensor.py").write_text("PARALLEL_UPDATES = 0\n" + NO_PU)
    (folder / "__init__.py").write_text("async def async_setup_entry(hass, entry):\n    entry.runtime_data = 1\n")
    lines = run(capsys)[1]
    assert " Q201 " in lines[0] and "home-assistant-missing-config-entry-unloading" in lines[0]
    assert "hassfest" not in lines[0]
