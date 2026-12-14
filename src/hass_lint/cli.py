"""`hass-lint check [paths]`. Exit 0 clean, 1 findings, 2 usage or config error.

Each finding is one line, `file:line:col CODE slug message`, and the message is
the fix. `--format github` prints GitHub Actions annotations instead.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import __version__, loader
from . import config as config_mod
from .rules import CODES, REGISTRY, Finding
from .walk import walk

IGNORE = re.compile(r"#\s*hass-lint:\s*ignore\[([A-Za-z0-9,\s]*)\]\s*(.*)$")
RULE_CODES = set(CODES)


ENTRY = "configuration.yaml"


def _entry(base: Path) -> Path | None:
    """A config folder (or its configuration.yaml) is read from the entry point, as HA reads it."""
    if base.is_file() and base.name == ENTRY:
        return base
    if base.is_dir() and (base / ENTRY).is_file():
        return base / ENTRY
    return None


def _roots(cfg, paths):
    """(trees, [(file, data)], [(file, kind, data)]): what the walk visits. A config folder is
    read from configuration.yaml through its includes and packages, plus the automation and
    script blueprints HA loads from its blueprints/ folder; any other folder is a set of
    package files, each read on its own (their includes are still resolved)."""
    trees, roots, blueprints = [], [], []
    for p in paths:
        base = (cfg.root / p) if not Path(p).is_absolute() else Path(p)
        if not base.exists():
            raise config_mod.ConfigError(f"path not found: {p}")
        entry = _entry(base)
        if entry is not None:
            tree = loader.Tree(root=cfg.root, boundary=entry.parent)
            data = tree.load_file(entry)
            roots.append((tree.rel(entry), data))
            roots.extend((tree.rel(entry), body) for body in loader.packages(data))
            for kind in ("automation", "script"):
                for f in tree._dir_files(entry.parent / "blueprints" / kind):
                    blueprints.append((tree.rel(f), kind, tree.load_file(f)))
            other = [f for f in tree._dir_files(entry.parent / "blueprints") if f.parent.relative_to(entry.parent / "blueprints").parts[:1] not in (("automation",), ("script",))]
            if other:
                tree.notes.append(f"{tree.rel(entry.parent / 'blueprints')}: {len(other)} blueprint file(s) not checked (only automation and script blueprints are)")
            trees.append(tree)
            continue
        if base.is_file():
            found = [base] if base.suffix in (".yaml", ".yml") else []
        else:
            found = sorted(x for x in base.rglob("*") if x.suffix in (".yaml", ".yml") and x.is_file())
        found = [x for x in found if not loader.is_secrets_file(x)]
        if not found:
            raise config_mod.ConfigError(f"no YAML files to check in {p}")
        tree = loader.Tree(root=cfg.root, boundary=cfg.root)
        for f in found:
            roots.append((tree.rel(f), tree.load_file(f)))
        trees.append(tree)
    return trees, roots, blueprints


def _inside_scalar(pos, spans) -> bool:
    return any(start <= pos < end for start, end in spans)


def _ignores(text: str, spans):
    """line number -> (codes, reason, comment-only line?), for markers in real YAML comments only:
    a marker inside a quoted string or a block scalar is text, not an opt-out."""
    found = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = IGNORE.search(line)
        if m and not _inside_scalar((n - 1, m.start()), spans):
            codes = {c.strip() for c in m.group(1).split(",") if c.strip()}
            found[n] = (codes, m.group(2).strip(), line.lstrip().startswith("#"))
    return found


def _suppressed(f: Finding, ignores) -> bool:
    for n in (f.line, f.line - 1):
        entry = ignores.get(n)
        if not entry:
            continue
        codes, reason, comment_only = entry
        if n == f.line - 1 and not comment_only:
            continue
        if f.code in codes and reason:
            return True
    return False


def run(cfg, paths) -> list[Finding]:
    ignores, meta = {}, []
    trees, loaded, blueprints = _roots(cfg, paths)
    files = {}
    for tree in trees:
        files.update(tree.files)
    for rel, (text, spans) in sorted(files.items()):
        ignores[rel] = _ignores(text, spans)
        for n, (codes, reason, _c) in ignores[rel].items():
            unknown = sorted(codes - RULE_CODES)
            if unknown or not codes:
                meta.append(
                    Finding(
                        rel,
                        n,
                        1,
                        "H002",
                        "ignore-unknown-code",
                        f"`ignore[{', '.join(unknown)}]` names no rule; use one of {', '.join(sorted(RULE_CODES))}",
                    )
                )
            if not reason:
                meta.append(
                    Finding(
                        rel,
                        n,
                        1,
                        "H001",
                        "ignore-needs-reason",
                        "an ignore must say why: `# hass-lint: ignore[CODE] <reason>`; it suppresses nothing until it does",
                    )
                )
    model = walk(loaded, blueprints)
    findings = [f for code, _slug, _origin, rule in REGISTRY if cfg.enabled(code) for f in rule(model, cfg)]
    findings = [f for f in findings if not _suppressed(f, ignores.get(f.file, {}))] + meta
    notes = [n for tree in trees for n in tree.notes]
    return sorted(set(findings), key=lambda f: (f.file, f.line, f.col, f.code)), notes


def _escape(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hass-lint", description="Lint Home Assistant YAML config before it is live.")
    ap.add_argument("--version", action="version", version=f"hass-lint {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="check package directories (default: `paths` in hass-lint.toml)")
    chk.add_argument("paths", nargs="*")
    chk.add_argument("--config", type=Path, help="config file (default: ./hass-lint.toml if present)")
    chk.add_argument("--inventory", type=Path, help="entity id list, one per line (overrides the config)")
    chk.add_argument("--format", choices=("text", "github"), default="text")
    args = ap.parse_args(argv)

    try:
        cfg = config_mod.load(args.config, args.inventory)
        findings, notes = run(cfg, args.paths or cfg.paths)
    except (config_mod.ConfigError, loader.LoadError) as err:
        print(f"hass-lint: {err}", file=sys.stderr)
        return 2
    except Exception as err:  # noqa: BLE001 - the exit-2 contract: never a traceback, never file content
        print(f"hass-lint: internal error ({type(err).__name__}); please report it", file=sys.stderr)
        return 2
    for note in sorted(set(notes)):
        print(f"hass-lint: note: {note}", file=sys.stderr)
    if cfg.inventory is None:
        print("hass-lint: no inventory given, so R301 unknown-entity did not run", file=sys.stderr)

    for f in findings:
        if args.format == "github":
            print(f"::error file={f.file},line={f.line},col={f.col},title={f.code} {f.slug}::{_escape(f.message)}")
        else:
            print(f"{f.file}:{f.line}:{f.col} {f.code} {f.slug} {f.message}")
    if findings:
        print(f"hass-lint: {len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
