"""Generate src/hass_lint/deprecations.py from an extract.json and core's template const.py.

extract.json is the output of `method/extract.py`, which reads one tagged Home
Assistant core release (and the docs) and lists what core raises, renames or
removes. Rerun on each HA release:

    git -C <core> show <tag>:homeassistant/components/template/const.py > <run-dir>/template_const.py
    python3 -I tools/gen_deprecations.py <run-dir>/extract.json <run-dir>/template_const.py \\
        > src/hass_lint/deprecations.py

The extract does not list the options core requires an action or each other for, so those two tables
are read from const.py itself (parsed, never imported), at the same tag as the extract.

Nothing here is typed by hand: every option, replacement, deadline and repair
title comes from the extract. The script stops with an error when an item it
expects is missing, so a release that changes them is noticed, not skipped.
"""

from __future__ import annotations

import ast
import json
import re
import sys


def fail(msg: str):
    print(f"gen_deprecations: {msg}", file=sys.stderr)
    sys.exit(2)


def repair_titles(items) -> dict:
    """`domain.key: Title (placeholder) | body` -> {"domain.key": "Title"}."""
    out = {}
    for i in items:
        if i["kind"] != "repair-issue":
            continue
        key, _, rest = i["text"].partition(": ")
        title = rest.split(" | ", 1)[0]
        out[key] = re.sub(r"\s*\(\{[a-z_]+\}\)", "", title).strip()
    return out


def pairs(text: str) -> dict:
    """`NAME: a->b, c->d` -> {"a": "b", "c": "d"}."""
    body = text.split(": ", 1)[1]
    return dict(p.strip().split("->", 1) for p in body.split(","))


TEMPLATE_CONST = "homeassistant/components/template/const.py"


def template_requirements(source: str, titles: dict) -> tuple[list, list]:
    """The options core only accepts with their action (D104), from the two kinds of deprecation in
    const.py: `DeprecatedTemplateOptions(requires_mapped_option=True)` and
    `IncompleteTemplateOptionGroup`. Every entry of either class has to be a plain `NAME = Class(...)`
    at module level: an annotated or inline one is an error, so none is left out unnoticed."""
    tree = ast.parse(source)
    tables, calls, plain = {}, [], set()
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)):
            continue
        name = node.targets[0].id
        if isinstance(node.value, ast.Dict):
            tables[name] = node
        elif isinstance(node.value, ast.Call):
            plain.add(node.value)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("DeprecatedTemplateOptions", "IncompleteTemplateOptionGroup")):
            continue
        if node not in plain:
            fail(f"{TEMPLATE_CONST}:{node.lineno}: {node.func.id} not as a plain `NAME = ...` assignment")
        calls.append((node.func.id, node.lineno, {k.arg: k.value for k in node.keywords}))
    actions, groups = [], []
    for kind, line, args in calls:
        wanted = kind == "IncompleteTemplateOptionGroup" or (
            "requires_mapped_option" in args and ast.literal_eval(args["requires_mapped_option"]))
        if not wanted:
            continue
        parent = args.get("parent_option")
        if parent is not None and not (isinstance(parent, ast.Constant) and parent.value is None):
            fail(f"{TEMPLATE_CONST}:{line}: parent_option, which D104 does not handle")
        key = f"template.{ast.literal_eval(args['translation_key'])}"
        if key not in titles:
            fail(f"no repair {key}")
        item = {
            "domain": args["platform"].attr.lower(),
            "breaks": ast.literal_eval(args["breaks_in_ha_version"]),
            "repair": titles[key],
        }
        if kind == "IncompleteTemplateOptionGroup":
            item["options"] = ast.literal_eval(args["options"])
            item["list_option"] = ast.literal_eval(args["list_option"])
            groups.append({**item, "ref": f"{TEMPLATE_CONST}:{line}"})
        else:
            table = tables.get(getattr(args["options"], "id", None))
            if table is None:
                fail(f"{TEMPLATE_CONST}:{line}: its options are not a plain `NAME = {{...}}` table")
            item["actions"] = ast.literal_eval(table.value)
            actions.append({**item, "ref": f"{TEMPLATE_CONST}:{table.lineno}"})
    if not actions or not groups:
        fail("no required actions or option groups found in const.py")
    return actions, groups


def main(path: str, const_path: str) -> None:
    data = json.load(open(path))
    meta, items = data["meta"], data["items"]
    titles = repair_titles(items)

    # Removal versions by file, from `breaks_in_ha_version=` in core.
    breaks_by_file = {}
    for i in items:
        if i["kind"] == "breaks_in_ha_version":
            breaks_by_file[i["ref"].rsplit(":", 1)[0]] = i["text"].rsplit(" ", 1)[1]

    # D101: trigger behavior.
    raised = [i for i in items if i["kind"] == "repair-raised" and "deprecated_trigger_behavior" in i["text"]]
    if len(raised) != 1:
        fail("expected one repair-raised item for deprecated_trigger_behavior")
    behavior_breaks = re.search(r"breaks in ([0-9.]+)", raised[0]["text"]).group(1)
    renames = {}
    for i in items:
        m = re.match(r"editor rewrites trigger behavior `(\w+)` to `(\w+)`", i["text"])
        if i["kind"] == "editor-migration" and m:
            renames[m.group(1)] = m.group(2)
    if not renames:
        fail("no trigger behavior renames found")
    behavior = {
        "renames": renames,
        "breaks": behavior_breaks,
        "repair": titles["homeassistant.deprecated_trigger_behavior"],
        "ref": raised[0]["ref"],
    }

    # D102: template entity options that have a replacement.
    template_options = []
    for i in items:
        if i["kind"] != "deprecated-option-map":
            continue
        name = i["text"].split(":", 1)[0]
        m = re.match(r"([A-Z_]+?)_DEPRECATED_([A-Z_]+?)_OPTIONS$", name)
        if not m:
            fail(f"unexpected option map name {name}")
        domain, what = m.group(1).lower(), m.group(2).lower()
        file = i["ref"].rsplit(":", 1)[0]
        if file not in breaks_by_file:
            fail(f"no removal version for {file}")
        key = f"template.deprecated_{domain}_{what}"
        if key not in titles:
            key += "_options"
        if key not in titles:
            fail(f"no repair title for {name}")
        template_options.append(
            {
                "domain": domain,
                "parent": "attributes" if what == "attributes" else None,
                "renames": pairs(i["text"]),
                "breaks": breaks_by_file[file],
                "repair": titles[key],
                "ref": i["ref"],
            }
        )
    if not template_options:
        fail("no template option maps found")

    # D103: template actions without a trigger.
    actions_key = "template.config_format_actions"
    if actions_key not in titles:
        fail(f"no repair {actions_key}")
    actions = {"repair": titles[actions_key], "breaks": None, "ref": f"homeassistant/components/template/strings.json#issues.{actions_key.split('.', 1)[1]}"}

    with open(const_path, encoding="utf-8") as fh:
        required_actions, option_groups = template_requirements(fh.read(), titles)

    print('"""Deprecations with a deadline, generated from Home Assistant core. Do not edit.')
    print()
    print(f"Generated by tools/gen_deprecations.py from method/extract.py output for core {meta['core_version']}")
    print(f'(core {meta["core"][:12]}), and core\'s components/template/const.py. Rerun both on each HA release."""')
    print()
    print(f"CORE_VERSION = {meta['core_version']!r}")
    print(f"TRIGGER_BEHAVIOR = {behavior!r}")
    print("TEMPLATE_OPTIONS = [")
    for opt in sorted(template_options, key=lambda o: (o["domain"], o["parent"] or "")):
        print(f"    {opt!r},")
    print("]")
    print(f"TEMPLATE_ACTIONS_WITHOUT_TRIGGER = {actions!r}")
    for name, table in (("TEMPLATE_REQUIRED_ACTIONS", required_actions), ("TEMPLATE_OPTION_GROUPS", option_groups)):
        print(f"{name} = [")
        for item in sorted(table, key=lambda o: o["domain"]):
            print(f"    {item!r},")
        print("]")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        fail("usage: gen_deprecations.py <extract.json> <core template const.py>")
    main(sys.argv[1], sys.argv[2])
