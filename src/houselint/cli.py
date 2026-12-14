"""`houselint check [paths]`. Exit 0 clean, 1 findings, 2 usage or config error.

Each finding is one line, `file:line:col CODE slug message`, and the message is
the fix. `--format github` prints GitHub Actions annotations instead.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import sys
from pathlib import Path

import yaml

from . import __version__, loader
from . import config as config_mod
from .rules import RULES, Finding
from .walk import walk

IGNORE = re.compile(r"#\s*houselint:\s*ignore\[([A-Za-z0-9,\s]*)\]\s*(.*)$")
RULE_CODES = {"T101", "A201", "R301"}


def _is_secrets_file(path: Path) -> bool:
    """Never read: secrets.yaml and anything named like it (E5)."""
    return fnmatch.fnmatch(path.name.lower(), "*secrets*.y*ml")


def _files(cfg, paths):
    out = []
    for p in paths:
        base = (cfg.root / p) if not Path(p).is_absolute() else Path(p)
        if base.is_file():
            found = [base] if base.suffix in (".yaml", ".yml") else []
        elif base.is_dir():
            found = sorted(x for x in base.rglob("*") if x.suffix in (".yaml", ".yml") and x.is_file())
        else:
            raise config_mod.ConfigError(f"path not found: {p}")
        found = [x for x in found if not _is_secrets_file(x)]
        if not found:
            raise config_mod.ConfigError(f"no YAML files to check in {p}")
        out.extend(found)
    return out


def _rel(cfg, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(cfg.root))
    except ValueError:
        return str(path)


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
    loaded, ignores, meta = [], {}, []
    for path in _files(cfg, paths):
        rel = _rel(cfg, path)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise config_mod.ConfigError(f"{rel}: is not UTF-8 text") from None
        try:
            data, spans = loader.load_with_spans(text, rel)
        except yaml.YAMLError as err:
            # Never PyYAML's own message: it quotes the offending line.
            mark = getattr(err, "problem_mark", None) or getattr(err, "context_mark", None)
            where = f"{rel}:{mark.line + 1}" if mark else rel
            raise config_mod.ConfigError(f"{where}: does not parse ({type(err).__name__})") from None
        loaded.append((rel, data))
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
    except (config_mod.ConfigError, loader.LoadError) as err:
        print(f"houselint: {err}", file=sys.stderr)
        return 2
    except Exception as err:  # noqa: BLE001 - the exit-2 contract: never a traceback, never file content
        print(f"houselint: internal error ({type(err).__name__}); please report it", file=sys.stderr)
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
