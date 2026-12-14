"""Read Home Assistant package YAML into plain Python values that remember their line.

Slice 1 reads package directories only. `!secret`, `!input` and `!env_var` become
placeholders: the secret is never looked up and `secrets.yaml` is never read. Any
`!include` tag stops the run with a clear error, because a half-resolved include
would give wrong findings silently.
"""

from __future__ import annotations

from dataclasses import dataclass

import yaml


class LoadError(Exception):
    """A file houselint cannot read as HA package YAML. The message never quotes file content."""


class IncludeNotSupported(LoadError):
    """An `!include` family tag, which slice 1 refuses instead of guessing."""


class Node:
    """Mixin: where a value starts in its file (1-based line and column)."""

    line: int = 0
    col: int = 0


class LDict(dict, Node):
    key_lines: dict


class LList(list, Node):
    pass


class LStr(str, Node):
    pass


@dataclass(frozen=True)
class Placeholder:
    """A `!secret`, `!input`, `!env_var` or unknown tag: never resolved."""

    tag: str
    value: str
    line: int
    col: int


PLACEHOLDER_TAGS = {"!secret", "!input", "!env_var"}


class _Loader(yaml.SafeLoader):
    pass


def _mark(obj, node):
    obj.line = node.start_mark.line + 1
    obj.col = node.start_mark.column + 1
    return obj


def _build(node, loader, path):
    tag = node.tag or ""
    if tag.startswith("!include"):
        raise IncludeNotSupported(
            f"{path}:{node.start_mark.line + 1}:{node.start_mark.column + 1}: "
            f"{tag} is not supported yet; point houselint at the package directories instead"
        )
    if isinstance(node, yaml.ScalarNode):
        loader.spans.append(((node.start_mark.line, node.start_mark.column), (node.end_mark.line, node.end_mark.column)))
        if tag.startswith("!"):
            return Placeholder(tag, node.value, node.start_mark.line + 1, node.start_mark.column + 1)
        value = loader.construct_object(node)
        if isinstance(value, str):
            return _mark(LStr(value), node)
        return value
    if isinstance(node, yaml.SequenceNode):
        out = _mark(LList(), node)
        out.extend(_build(child, loader, path) for child in node.value)
        return out
    if isinstance(node, yaml.MappingNode):
        loader.flatten_mapping(node)
        out = _mark(LDict(), node)
        out.key_lines = {}
        for key_node, value_node in node.value:
            key = _build(key_node, loader, path)
            if isinstance(key, Placeholder):
                key = f"{key.tag} {key.value}"
            if isinstance(key, (dict, list)):
                raise LoadError(
                    f"{path}:{key_node.start_mark.line + 1}:{key_node.start_mark.column + 1}: "
                    "a mapping key must be a plain value, not a list or a mapping"
                )
            out[key] = _build(value_node, loader, path)
            out.key_lines[key] = key_node.start_mark.line + 1
        return out
    raise TypeError(f"unexpected YAML node {node!r}")


def load_with_spans(text: str, path: str = "<string>"):
    """(data, spans): data is None for an empty file; spans are every scalar's
    ((line, col), (end line, end col)), 0-based, so a caller can tell a real
    comment from a `#` inside a string or block scalar."""
    loader = _Loader(text)
    loader.spans = []
    try:
        node = loader.get_single_node()
        if node is None:
            return None, []
        return _build(node, loader, path), loader.spans
    finally:
        loader.dispose()


def load(text: str, path: str = "<string>"):
    """Parse one YAML document. Returns None for an empty file."""
    return load_with_spans(text, path)[0]
