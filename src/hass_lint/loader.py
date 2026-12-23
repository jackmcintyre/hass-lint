"""Read Home Assistant YAML into plain Python values that remember their file and line.

The `!include` family is resolved the way Home Assistant resolves it (its loader is
the `annotatedyaml` library, home-assistant-libs/annotatedyaml, `loader.py`):

- `!include f` loads one file relative to the including file; an empty file is `{}`.
- `!include_dir_list d` is a list of each file's content; empty files are dropped.
- `!include_dir_merge_list d` concatenates the files that hold lists.
- `!include_dir_named d` maps each file's basename (no extension) to its content.
- `!include_dir_merge_named d` merges the files that hold mappings.
- Directory includes read only `*.yaml` (not `.yml`), skip hidden files and
  folders, and walk each folder's files in sorted order. A missing folder is empty.

hass-lint's own promises on top of that (plan E5):

- Secrets files are never read: `secrets.yaml`, and anything named like
  `*secrets*.yaml` or `.yml`, wherever an include points.
- `!secret`, `!input` and `!env_var` stay opaque placeholders.
- An include that points outside the config folder, at a file that is not YAML
  (a JSON credentials file, say), or at a file that is not in the checkout (often
  gitignored) is not read either. It becomes a placeholder and a note on stderr.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


class LoadError(Exception):
    """A file hass-lint cannot read as HA YAML. The message never quotes file content."""


class Node:
    """Mixin: where a value starts (file relative to the root, 1-based line and column)."""

    file: str = ""
    line: int = 0
    col: int = 0


class LDict(dict, Node):
    key_lines: dict


class LList(list, Node):
    pass


class LStr(str, Node):
    style: str | None = None  # the YAML scalar style: None (plain), "'", '"', "|" or ">"
    end: tuple | None = None  # where the scalar ends in its file: (0-based line, 0-based column)


@dataclass(frozen=True)
class DuplicateKey:
    """A key HA's loader warns about: `YAML file ... contains duplicate key "<key>". Check lines A and B`.
    `line` and `col` are where to act: the later key if the mapping writes it itself, else the `<<` merge."""

    file: str
    key: str
    first: int  # 1-based line of the earlier of the two keys
    second: int  # 1-based line of the later one
    line: int
    col: int
    first_merged: bool  # the earlier key comes in through `<<`
    second_merged: bool
    logged: str = ""  # the key as HA logs it (`True` for `on`), when that is not how it is written


MERGE_TAG = "tag:yaml.org,2002:merge"


@dataclass(frozen=True)
class Placeholder:
    """A `!secret`, `!input`, `!env_var`, an unread include, or an unknown tag: never resolved."""

    tag: str
    value: str
    line: int
    col: int


PLACEHOLDER_TAGS = {"!secret", "!input", "!env_var"}
INCLUDE_TAGS = {
    "!include",
    "!include_dir_list",
    "!include_dir_merge_list",
    "!include_dir_named",
    "!include_dir_merge_named",
}


def is_secrets_file(path: Path) -> bool:
    """Never read: secrets.yaml and anything named like it (E5)."""
    return fnmatch.fnmatch(path.name.lower(), "*secrets*.y*ml")


# `_Loader.flatten_mapping` below is PyYAML 6.0.3's `SafeConstructor.flatten_mapping` (lib/yaml/constructor.py),
# copied with the error text written as f-strings and `MERGE_TAG` for the merge tag.
#   Copyright (c) 2017-2021 Ingy döt Net
#   Copyright (c) 2006-2016 Kirill Simonov
# PyYAML is MIT licensed; the full licence text is in LICENSES/PyYAML-MIT.txt, which ships in the sdist and the wheel.
class _Loader(yaml.SafeLoader):
    def flatten_mapping(self, node):
        """PyYAML 6.0.3's merge flattening, which is what HA 2026.12 runs (it pins PyYAML==6.0.3). PyYAML 6.0.4
        changed it: a merged key is kept once when its key text is the same Python string object (`id()` of the key
        node's value, so distinct keys with the same text can be dropped too), and a merge list is no longer
        reversed. Using one algorithm here keeps hass-lint's findings, and the data it reads, the same whichever
        PyYAML is installed, and the same as HA's."""
        merge = []
        index = 0
        while index < len(node.value):
            key_node, value_node = node.value[index]
            if key_node.tag == MERGE_TAG:
                del node.value[index]
                if isinstance(value_node, yaml.MappingNode):
                    self.flatten_mapping(value_node)
                    merge.extend(value_node.value)
                elif isinstance(value_node, yaml.SequenceNode):
                    submerge = []
                    for subnode in value_node.value:
                        if not isinstance(subnode, yaml.MappingNode):
                            raise yaml.constructor.ConstructorError(
                                "while constructing a mapping", node.start_mark,
                                f"expected a mapping for merging, but found {subnode.id}", subnode.start_mark)
                        self.flatten_mapping(subnode)
                        submerge.append(subnode.value)
                    submerge.reverse()
                    for value in submerge:
                        merge.extend(value)
                else:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        f"expected a mapping or list of mappings for merging, but found {value_node.id}",
                        value_node.start_mark)
            elif key_node.tag == "tag:yaml.org,2002:value":
                key_node.tag = "tag:yaml.org,2002:str"
                index += 1
            else:
                index += 1
        if merge:
            node.value = merge + node.value


def _mark(obj, node, rel):
    obj.file = rel
    obj.line = node.start_mark.line + 1
    obj.col = node.start_mark.column + 1
    return obj


_UNUSABLE = object()


def _key_value(key_node, loader):
    """The value HA's loader would hash for this key, or _UNUSABLE (a key _build reports as before)."""
    if key_node.tag.startswith("!"):
        return (key_node.tag, key_node.value)
    try:
        key = loader.construct_object(key_node)
        hash(key)
    except Exception:  # noqa: BLE001
        loader.recursive_objects.pop(key_node, None)  # else _build's own construct_object reports "recursive node"
        return _UNUSABLE
    return key


@dataclass
class Tree:
    """Every file read for one run, and the notes about includes that were not followed.

    `files` maps the relative path of each file read to (text, scalar spans); the CLI
    uses them to find opt-out comments. `boundary` is the folder includes may not leave.
    """

    root: Path
    boundary: Path
    files: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)  # DuplicateKey, found as each mapping's merges are applied (K203)
    _cache: dict = field(default_factory=dict)
    _stack: list = field(default_factory=list)
    _dup_seen: set = field(default_factory=set)  # repeats already recorded: a merge bomb repeats one finding millions of times
    _doc: dict = field(default_factory=dict)  # the file being parsed: {id(mapping node): (own keys, merge key, node, checked?)}
    _building: set = field(default_factory=set)  # ids of the lists and mappings being built: meeting one again is a cycle

    def rel(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.root.resolve()))
        except ValueError:
            return str(path)

    # --- one file -----------------------------------------------------------

    def load_file(self, path: Path):
        """Parse one file and resolve its includes. Returns None for an empty file."""
        path = path.resolve()
        if path in self._cache:
            return self._cache[path]
        rel = self.rel(path)
        if path in self._stack:
            raise LoadError(f"{rel}: includes itself (an include loop)")
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise LoadError(f"{rel}: is not UTF-8 text") from None
        self._stack.append(path)
        try:
            data, spans = self._parse(text, path, rel)
        finally:
            self._stack.pop()
        self.files[rel] = (text, spans)
        self._cache[path] = data
        return data

    def _parse(self, text: str, path: Path, rel: str):
        loader = None
        spans = []
        outer, self._doc = self._doc, {}  # includes are parsed inside this one: each file keeps its own
        outer_path, self._building = self._building, set()
        try:
            try:
                loader = _Loader(text)  # reads the text too: a control character raises here
                node = loader.get_single_node()
                if node is None:
                    return None, spans
                self._record_mappings(node)
                return self._build(node, loader, path, rel, spans), spans
            except yaml.YAMLError as err:  # from composing, or from building: a bad merge, a recursive alias
                # Never PyYAML's own message: it quotes the offending line.
                mark = getattr(err, "problem_mark", None) or getattr(err, "context_mark", None)
                where = f"{rel}:{mark.line + 1}" if mark else rel
                raise LoadError(f"{where}: does not parse ({type(err).__name__})") from None
        finally:
            self._doc, self._building = outer, outer_path
            if loader:
                loader.dispose()

    def _record_mappings(self, root):
        """Which keys each mapping of this file writes itself, before any merge is flattened: flattening a
        merge source early (an anchor reached through `<<` before it is built) would make its merged keys
        look written there. The nodes are held, so no id is reused while the file is parsed."""
        stack, lists = [root], set()
        while stack:
            node = stack.pop()
            if isinstance(node, yaml.MappingNode):
                if id(node) in self._doc:
                    continue
                own = {id(k) for k, _ in node.value if k.tag != MERGE_TAG}
                merge = next((k for k, _ in node.value if k.tag == MERGE_TAG), None)
                self._doc[id(node)] = [own, merge, node, False]
                for k, v in node.value:
                    stack += [k, v]
            elif isinstance(node, yaml.SequenceNode) and id(node) not in lists:
                lists.add(id(node))  # an alias can make a list hold itself
                stack += node.value

    def _build(self, node, loader, path, rel, spans):
        tag = node.tag or ""
        if tag in INCLUDE_TAGS or tag.startswith("!include"):
            return self._include(tag, node, path, rel)
        if isinstance(node, yaml.ScalarNode):
            spans.append(((node.start_mark.line, node.start_mark.column), (node.end_mark.line, node.end_mark.column)))
            if tag.startswith("!"):
                return Placeholder(tag, node.value, node.start_mark.line + 1, node.start_mark.column + 1)
            try:
                value = loader.construct_object(node)
            except yaml.YAMLError:
                raise
            except Exception:  # noqa: BLE001 - `2026-13-45`, `!!int abc`: HA refuses the file too
                raise yaml.constructor.ConstructorError(None, None, "bad value", node.start_mark) from None
            if isinstance(value, str):
                out = _mark(LStr(value), node, rel)
                out.style, out.end = node.style, (node.end_mark.line, node.end_mark.column)
                return out
            return value
        if id(node) in self._building:  # `&x [*x]`: an anchor that holds an alias to itself, which HA refuses
            raise yaml.constructor.ConstructorError(None, None, "found unconstructable recursive node", node.start_mark)
        if isinstance(node, yaml.SequenceNode):
            out = _mark(LList(), node, rel)
            self._building.add(id(node))
            out.extend(self._build(child, loader, path, rel, spans) for child in node.value)
            self._building.discard(id(node))
            return out
        if isinstance(node, yaml.MappingNode):
            # HA's loader (annotatedyaml, constructors.py) flattens the merges and then warns about a key that
            # appears twice. The check has to run on the pairs in that order, before they are turned into a dict.
            loader.flatten_mapping(node)
            self._find_duplicates(node, loader, rel)
            self._building.add(id(node))
            out = _mark(LDict(), node, rel)
            out.key_lines = {}
            for key_node, value_node in node.value:
                key = self._build(key_node, loader, path, rel, spans)
                if isinstance(key, Placeholder):
                    key = f"{key.tag} {key.value}"
                if isinstance(key, (dict, list)):
                    raise LoadError(
                        f"{rel}:{key_node.start_mark.line + 1}:{key_node.start_mark.column + 1}: "
                        "a mapping key must be a plain value, not a list or a mapping"
                    )
                out[key] = self._build(value_node, loader, path, rel, spans)
                out.key_lines[key] = key_node.start_mark.line + 1
            self._building.discard(id(node))
            return out
        raise LoadError(f"{rel}: unexpected YAML node")

    def _find_duplicates(self, node, loader, rel):
        """Record each key a mapping repeats once its merges are applied, as annotatedyaml does: it walks the
        flattened pairs (merged keys first, then the mapping's own) and warns when a key was seen before."""
        entry = self._doc[id(node)]
        if entry[3]:
            return  # an anchored mapping reached again through an alias
        entry[3] = True
        own, merge = entry[0], entry[1]
        seen = {}  # key -> (line, merged?)
        for key_node, _ in node.value:
            if not isinstance(key_node, yaml.ScalarNode):
                continue
            key = _key_value(key_node, loader)
            if key is _UNUSABLE:
                continue
            line, merged = key_node.start_mark.line + 1, id(key_node) not in own
            if key in seen:
                first, first_merged = seen[key]
                if merged and merge is not None:
                    where = (merge.start_mark.line + 1, merge.start_mark.column + 1)
                else:
                    where = (line, key_node.start_mark.column + 1)
                written = str(key_node.value)
                logged = str(key) if not isinstance(key, tuple) else written
                dup = DuplicateKey(rel, written, first, line, *where, first_merged, merged, "" if logged == written else logged)
                if dup not in self._dup_seen:  # the same finding again adds nothing
                    self._dup_seen.add(dup)
                    self.duplicates.append(dup)
            seen[key] = (line, merged)

    # --- includes -----------------------------------------------------------

    def _skip(self, tag, node, rel, why):
        where = f"{rel}:{node.start_mark.line + 1}"
        self.notes.append(f"{where}: {tag} {node.value} not read ({why})")
        return Placeholder(tag, str(node.value), node.start_mark.line + 1, node.start_mark.column + 1)

    def _inside(self, target: Path) -> bool:
        try:
            target.resolve().relative_to(self.boundary.resolve())
            return True
        except ValueError:
            return False

    def _include(self, tag, node, path, rel):
        if tag not in INCLUDE_TAGS:
            raise LoadError(f"{rel}:{node.start_mark.line + 1}: unknown tag {tag}")
        if not isinstance(node, yaml.ScalarNode) or not str(node.value).strip():
            raise LoadError(f"{rel}:{node.start_mark.line + 1}: {tag} needs a file or folder name")
        target = path.parent / str(node.value).strip()
        if target.is_absolute() and target.parts[1:2] == ("config",) and not self._inside(target):
            # HA OS and the HA container mount the config folder at /config, so configs
            # write `!include /config/x`. Read that as the config folder being checked.
            target = self.boundary.joinpath(*target.parts[2:])
        if not self._inside(target):
            return self._skip(tag, node, rel, "outside the config folder")
        if tag == "!include":
            if is_secrets_file(target):
                return self._skip(tag, node, rel, "a secrets file is never read")
            if target.suffix.lower() not in (".yaml", ".yml"):
                return self._skip(tag, node, rel, "not a YAML file")
            if not target.is_file():
                return self._skip(tag, node, rel, "not in this checkout")
            data = self.load_file(target)
            return LDict() if data is None else data
        files = list(self._dir_files(target))
        loaded = [(f, self.load_file(f)) for f in files]
        if tag == "!include_dir_list":
            return _mark(LList(d for _, d in loaded if d is not None), node, rel)
        if tag == "!include_dir_merge_list":
            out = _mark(LList(), node, rel)
            for _, d in loaded:
                if isinstance(d, list):
                    out.extend(d)
            return out
        out = _mark(LDict(), node, rel)
        out.key_lines = {}
        for f, d in loaded:
            if tag == "!include_dir_named":
                out[f.stem] = LDict() if d is None else d
                out.key_lines[f.stem] = 1
            elif isinstance(d, dict):
                out.update(d)
                out.key_lines.update(getattr(d, "key_lines", {}))
        return out

    def _dir_files(self, folder: Path):
        """HA's order: os.walk top-down, hidden names skipped, each folder's files sorted."""
        if not folder.is_dir():
            return
        for here, dirs, names in os.walk(folder, topdown=True):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(names):
                f = Path(here) / name
                if name.startswith(".") or not fnmatch.fnmatch(name, "*.yaml"):
                    continue
                if is_secrets_file(f) or not self._inside(f):
                    continue
                yield f


def packages(config) -> list:
    """The package bodies under `homeassistant: packages:`, each walked like a top-level config.

    Walking each package separately finds the same automations, scripts and entities as
    HA's merge: list domains are concatenated and keyed domains must not overlap, so no
    item changes by merging."""
    if not isinstance(config, dict):
        return []
    core = config.get("homeassistant")
    if not isinstance(core, dict):
        return []
    pkgs = core.get("packages")
    if not isinstance(pkgs, dict):
        return []
    return [body for body in pkgs.values() if isinstance(body, dict)]
