"""Generate src/hass_lint/attributes.py: the state attribute names HA core does not hold as a boolean.

T108 reports a chain ending in state_attr() only for these, so a name left out is a miss, never a false alarm.
Needs a git checkout of core, tests included. It is read through git objects and never changed:

    python3 -I tools/gen_attributes.py <core> <tag>    # writes src/hass_lint/attributes.py

The list is every member of a core `...Attribute(StrEnum)` class, less each one that
- core sets to True, False or a comparison, or from a name annotated `bool` in that module,
- a test snapshot records as True or False under any key of that name,
- or is in BY_HAND.
Names that are new since the committed list are printed to stderr. Read where core sets each one, and add it to
BY_HAND if it is a boolean.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parent.parent / "src" / "hass_lint" / "attributes.py"
# Booleans that neither an annotation nor a snapshot shows.
BY_HAND = {
    "restore",  # components/timer/entity.py
    "wifi_led",  # components/xiaomi_miio/switch.py
}
MINIMUM = 150  # core 2026.12.3 gives over 200: far fewer means its layout changed


def fail(msg: str):
    print(f"gen_attributes: {msg}", file=sys.stderr)
    sys.exit(2)


def git(core: str, *args: str) -> str:
    run = subprocess.run(["git", "-C", core, *args], capture_output=True, text=True)
    if run.returncode:
        fail(f"git {args[0]} failed in {core}: {run.stderr.strip() or 'nothing matched'}")
    return run.stdout


def files(core: str, tag: str, pattern: str) -> dict[str, ast.Module]:
    paths = git(core, "grep", "-lE", pattern, tag, "--", "homeassistant").splitlines()
    return {p: ast.parse(git(core, "show", p)) for p in paths}


def members(core: str, tag: str) -> dict:
    """(class, member) -> attribute name."""
    out = {}
    for tree in files(core, tag, r"^class \w*Attribute\(StrEnum\)").values():
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and cls.name.endswith("Attribute"):
                for line in cls.body:
                    if isinstance(line, ast.Assign) and isinstance(line.value, ast.Constant):
                        out[cls.name, line.targets[0].id] = line.value.value
    return out


def plain(name: str) -> str:
    """`_attr_x`, `_x` and `x` are one name."""
    return name.removeprefix("_attr_").lstrip("_")


def set_as_boolean(core: str, tag: str, names: dict) -> set:
    """The attributes a `{member: value}`, `data[member] = value` or `{"prop": member}` shows to be a boolean."""
    found = set()
    for tree in files(core, tag, r"Attribute\.[A-Z]").values():
        booleans = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                name, note = node.name, node.returns
            elif isinstance(node, ast.AnnAssign):
                name, note = getattr(node.target, "attr", getattr(node.target, "id", "")), node.annotation
            elif isinstance(node, ast.arg):
                name, note = node.arg, node.annotation
            else:
                continue
            if note is not None and re.search(r"\bbool\b", ast.unparse(note)):
                booleans.add(plain(name))

        def member(node):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                return names.get((node.value.id, node.attr))
            return None

        def is_boolean(value):
            if isinstance(value, ast.Constant):
                return isinstance(value.value, bool)
            leaf = getattr(value, "attr", getattr(value, "id", getattr(getattr(value, "func", None), "attr", "")))
            return isinstance(value, ast.Compare) or plain(leaf) in booleans

        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if member(key) and is_boolean(value):
                        found.add(member(key))
                    elif member(value) and isinstance(key, ast.Constant) and key.value in booleans:
                        found.add(member(value))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Subscript) and member(target.slice) and is_boolean(node.value):
                        found.add(member(target.slice))
    return found


def main(core: str, tag: str) -> None:
    names = members(core, tag)
    snapshots = git(core, "grep", "-hE", r"^\s*'[a-z0-9_]+': (True|False),?$", tag, "--", "tests/*.ambr")
    recorded = set(re.findall(r"'([a-z0-9_]+)':", snapshots))
    keep = sorted(set(names.values()) - set_as_boolean(core, tag, names) - recorded - BY_HAND)
    if len(keep) < MINIMUM:
        fail(f"only {len(keep)} names; core's attribute enums or its snapshots have changed shape")
    was = MODULE.is_file() and re.search(r'"""\n(.*?)"""\.split', MODULE.read_text(), re.S)
    if was and (new := [n for n in keep if n not in was.group(1).split()]):
        print(f"gen_attributes: new, read each: {' '.join(new)}", file=sys.stderr)
    lines, line = [], ""
    for name in keep:
        if line and len(line) + len(name) >= 116:
            lines, line = lines + [line], ""
        line = f"{line} {name}" if line else name
    MODULE.write_text("\n".join([
        '"""Generated by tools/gen_attributes.py; do not edit. State attribute names HA core does not hold as a boolean."""',
        "", f'CORE_VERSION = "{tag}"', "", 'NOT_BOOLEAN = frozenset("""', *lines, line, '""".split())', ""]))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        fail("usage: gen_attributes.py <core checkout> <tag>")
    main(sys.argv[1], sys.argv[2])
