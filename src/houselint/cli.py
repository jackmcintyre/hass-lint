"""`houselint check [paths]`. Exit 0 clean, 1 findings, 2 usage or config error.

Each finding is one line, `file:line:col CODE slug message`, and the message is
the fix. `--format github` prints GitHub Actions annotations instead.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

from . import __version__, loader
from . import config as config_mod
from .rules import RULES, Finding
from .walk import walk

IGNORE = re.compile(r"#\s*houselint:\s*ignore\[([A-Z0-9,\s]+)\]\s*(.*)$")


def _files(cfg, paths):
    out = []
    for p in paths:
        base = (cfg.root / p) if not Path(p).is_absolute() else Path(p)
        if base.is_file():
            out.append(base)
        elif base.is_dir():
            out.extend(sorted(x for x in base.rglob("*") if x.suffix in (".yaml", ".yml") and x.is_file()))
        else:
            raise config_mod.ConfigError(f"path not found: {p}")
    return out


def _rel(cfg, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(cfg.root))
    except ValueError:
        return str(path)


def _ignores(text: str):
    """line number -> (codes, reason, comment-only line?)"""
    found = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = IGNORE.search(line)
        if m:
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
    loaded, ignores, meta = [], {}, []
    for path in _files(cfg, paths):
        rel = _rel(cfg, path)
        text = path.read_text()
        try:
            loaded.append((rel, loader.load(text, rel)))
        except yaml.YAMLError as err:
            raise config_mod.ConfigError(f"{rel}: does not parse: {err}") from None
        ignores[rel] = _ignores(text)
        for n, (_codes, reason, _c) in ignores[rel].items():
            if not reason:
                meta.append(
                    Finding(
                        rel,
                        n,
                        1,
                        "H001",
                        "ignore-needs-reason",
                        "an ignore must say why: `# houselint: ignore[CODE] <reason>`; it suppresses nothing until it does",
                    )
                )
    model = walk(loaded)
    findings = [f for rule in RULES for f in rule(model, cfg)]
    findings = [f for f in findings if not _suppressed(f, ignores.get(f.file, {}))] + meta
    return sorted(set(findings), key=lambda f: (f.file, f.line, f.col, f.code))


def _escape(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="houselint", description="Lint Home Assistant YAML config before it is live.")
    ap.add_argument("--version", action="version", version=f"houselint {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="check package directories (default: `paths` in houselint.toml)")
    chk.add_argument("paths", nargs="*")
    chk.add_argument("--config", type=Path, help="config file (default: ./houselint.toml if present)")
    chk.add_argument("--inventory", type=Path, help="entity id list, one per line (overrides the config)")
    chk.add_argument("--format", choices=("text", "github"), default="text")
    args = ap.parse_args(argv)

    try:
        cfg = config_mod.load(args.config, args.inventory)
        findings = run(cfg, args.paths or cfg.paths)
    except (config_mod.ConfigError, loader.IncludeNotSupported) as err:
        print(f"houselint: {err}", file=sys.stderr)
        return 2
    if cfg.inventory is None:
        print("houselint: no inventory given, so R301 unknown-entity did not run", file=sys.stderr)

    for f in findings:
        if args.format == "github":
            print(f"::error file={f.file},line={f.line},col={f.col},title={f.code} {f.slug}::{_escape(f.message)}")
        else:
            print(f"{f.file}:{f.line}:{f.col} {f.code} {f.slug} {f.message}")
    if findings:
        print(f"houselint: {len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
