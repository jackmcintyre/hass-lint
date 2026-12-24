"""`hass-lint check [paths]`. Exit 0 clean, 1 findings, 2 usage or config error.

Each finding is one line, `file:line:col CODE slug message`, and the message is
the fix. `--format github` prints GitHub Actions annotations instead.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
from pathlib import Path

from . import __version__, beyond, docscan, integrations, loader, macros, templates
from . import config as config_mod
from .rules import CODES, REGISTRY, Finding
from .walk import StateTest, walk

IGNORE = re.compile(r"#\s*hass-lint:\s*ignore\[([A-Za-z0-9,\s]*)\]\s*(.*?)\s*(?:#\})?\s*$")  # `{# ... #}` in a macro file
RULE_CODES = set(CODES)


ENTRY = "configuration.yaml"
BLUEPRINT_KINDS = ("automation", "script")  # the blueprints hass-lint checks


def _entry(base: Path) -> Path | None:
    """A config folder (or its configuration.yaml) is read from the entry point, as HA reads it."""
    if base.is_file() and base.name == ENTRY:
        return base
    if base.is_dir() and (base / ENTRY).is_file():
        return base / ENTRY
    return None


def _names(folder: Path) -> dict:
    """HA's import name of each `*.jinja` file under a custom_templates folder, as its loader keys them
    (core helpers/template/__init__.py, `_load_custom_templates`: the path under the folder) -> (path,
    over 5 MiB?)."""
    return {f.relative_to(folder).as_posix(): (f.resolve(), f.stat().st_size > beyond.MAX_MACRO_BYTES)
            for f in beyond.macro_files(folder)}


def _library(cfg, config_dirs) -> dict | None:
    """Where each import is looked up: {config folder, relative to the project root ("" for every file):
    its names}. HA reads only its own config folder's custom_templates/, so with config folders those are
    the libraries, one each, and `templates` adds files to lint but no names. Without one, each folder in
    `templates` is a custom_templates folder (or holds one), and together they are the library. Single
    files named in `templates` are not a whole library. None when no library is known: then a missing
    name is not reported."""
    if config_dirs:
        folders = [folder for folder, _data in config_dirs]
        if len(folders) == 1:
            return {"": _names(folders[0] / "custom_templates")}
        out = {}
        for folder in folders:
            try:
                key = folder.resolve().relative_to(cfg.root.resolve()).as_posix()
            except ValueError:
                key = folder.as_posix()
            out[key] = _names(folder / "custom_templates")
        return out
    found = None
    for p in cfg.templates:
        base = (cfg.root / p) if not Path(p).is_absolute() else Path(p)
        if base.is_dir():
            # The folder HA reads is custom_templates/: names are paths under it, so a subfolder of it is
            # keyed from custom_templates/, and a folder holding one uses it. Only the project's own folders
            # are looked at: a checkout that happens to sit under a folder named custom_templates is not one.
            # A path outside the project (`../ha/custom_templates/sub`) is walked up as before.
            root = cfg.root.resolve()
            chain = [base, *base.parents]
            if base.resolve().is_relative_to(root):
                chain = [d for d in chain if d.resolve().is_relative_to(root)]
            up = next((parent for parent in chain if parent.name == "custom_templates"), None)
            folder = up or (base / "custom_templates" if (base / "custom_templates").is_dir() else base)
            found = {**_names(folder), **(found or {})}
    return None if found is None else {"": found}


def _extras(cfg, paths, config_dirs, notes):
    """(macro files, dashboard files, macro library): from `templates` and `dashboards` in the config, plus each
    config folder's custom_templates/, its storage-mode dashboards (.storage/lovelace and
    .storage/lovelace.*), ui-lovelace.yaml, and the files named under `lovelace: dashboards:`."""
    def resolve(p):
        return (cfg.root / p) if not Path(p).is_absolute() else Path(p)

    # Each file with the folder it must stay inside (after symlinks): the config folder it was found
    # in, or the `templates`/`dashboards` path it came from.
    macros, dashboards = [], []
    for p in cfg.templates:
        base = resolve(p)
        if not base.exists():
            raise config_mod.ConfigError(f"templates path not found: {p}")
        bound = base.parent if base.is_file() else base
        macros += [(f, bound) for f in ([base] if base.is_file() else beyond.macro_files(base))]
    for p in cfg.dashboards:
        base = resolve(p)
        if not base.exists():
            raise config_mod.ConfigError(f"dashboards path not found: {p}")
        if base.is_file():
            dashboards.append((base, base.parent))
        else:
            dashboards += [(x, base) for x in sorted(base.rglob("*")) if x.is_file()
                           and (x.suffix in (".yaml", ".yml") or beyond.is_storage_dashboard(x))]
    for folder, data in config_dirs:
        macros += [(f, folder) for f in beyond.macro_files(folder / "custom_templates")]
        storage = folder / ".storage"
        if storage.is_dir():
            dashboards += [(x, folder) for x in sorted(storage.iterdir()) if x.is_file() and beyond.is_storage_dashboard(x)]
        if (folder / "ui-lovelace.yaml").is_file():
            dashboards.append((folder / "ui-lovelace.yaml", folder))
        lovelace = data.get("lovelace") if isinstance(data, dict) else None
        named = lovelace.get("dashboards") if isinstance(lovelace, dict) else None
        if isinstance(named, dict):
            for board in named.values():
                name = board.get("filename") if isinstance(board, dict) else None
                target = folder / name if isinstance(name, str) else None
                if target is not None and target.is_file():
                    dashboards.append((target, folder))

    def kept(found):
        out, refused = [], []
        for f, bound in found:
            if loader.is_secrets_file(f):
                continue
            refusal = _boundary(f.resolve(), bound.resolve())
            if refusal:
                refused.append((f, refusal))
            else:
                out.append(f.resolve())
        # A file refused by one route but read by another (named in `templates`) gets no note.
        notes.extend(f"{_shown(f)}: {why}; not read" for f, why in refused if f.resolve() not in out)
        return list(dict.fromkeys(out))

    return kept(macros), kept(dashboards), _library(cfg, config_dirs)


def _shown(f: Path) -> str:
    try:
        return f.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return f.as_posix()


def _boundary(real: Path, root: Path) -> str | None:
    """Checked on the real path, after symlinks: HA's .storage folder holds credentials and tokens, so
    the only files read there are the storage-mode dashboards (.storage/lovelace, .storage/lovelace.*),
    however a path reaches it (auto discovery, `dashboards`/`templates`, a `lovelace: dashboards:
    filename:`, a symlink). A secrets file is never read, and nothing outside the folder the file was
    found in. Returns why a file is refused, or None; a refusal is a note, and the run goes on."""
    if not real.is_relative_to(root):
        return (f"refusing to read {real.name}: it resolves outside {root.name or root} (a shared folder "
                f"elsewhere can be linted by naming it, e.g. templates = [\"custom_templates\"])")
    if loader.is_secrets_file(real):
        return f"refusing to read {real.name}: secrets files are never read"
    if any(part.lower() == ".storage" for part in real.parts) and not beyond.is_storage_dashboard(real):
        return f"refusing to read {real.name} in .storage: only lovelace and lovelace.* are read there"
    return None


def _beyond(cfg, macro_paths, dashboards, library, model, files, notes):
    """Read macro files and dashboards into the model: their entity ids join model.refs and
    the conversions without a default go to model.conversions (T102); what each macro reads and
    each file imports go to model.library and model.imports (T105, T106)."""
    tree = loader.Tree(root=cfg.root, boundary=cfg.root)
    read, big = {}, []  # resolved path -> macros.MacroFile; files over HA's cap
    for f in macro_paths:
        rel = tree.rel(f)
        if f.stat().st_size > beyond.MAX_MACRO_BYTES:
            big.append((f, rel))
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            notes.append(f"{rel}: is not UTF-8 text; macro file not checked")
            continue
        files[rel] = (text, [])
        refs, conversions = beyond.scan_jinja(text, rel)
        model.refs += refs
        model.conversions += conversions
        pos = beyond.line_col(text)
        model.usages += [(u.code, rel, *pos(u.offset), u.detail) for u in beyond.scan_usages(text)]
        model.state_tests += [StateTest([entity], [(value, rel, *pos(offset)) for offset, value in found], "macro file")
                              for entity, found in beyond.state_tests(text)]
        read[f] = macros.macro_file(text)
        for imp in macros.imports(text):
            imp.file = rel
            imp.line, imp.col = pos(imp.offset)
            model.imports.append(imp)
    if library is not None:
        model.library = {scope: {name: (path, over, read.get(path)) for name, (path, over) in names.items()}
                         for scope, names in library.items()}
    # A file over the cap that something imports is a T105 finding at the import; the rest get a note.
    imported = {entry[0] for imp in model.imports
                if (entry := (model.library_of(imp.file) or {}).get(imp.name)) is not None}
    notes += [f"{rel}: over 5 MiB, so HA skips it; not checked" for f, rel in big if f not in imported]
    # A checkout without custom_templates/ (macro files installed on the host, by HACS or by hand) has every
    # import reported: say why once.
    if model.library is not None and model.imports:
        for scope, names in model.library.items():
            if not names and any(model.library_of(imp.file) is names for imp in model.imports):
                where = f"{scope}/custom_templates" if scope else "custom_templates"
                notes.append(f"{where}: no macro files, so every macro import there is reported (T105); if they "
                             f"are installed on the host instead, opt out with `ignore = [\"T105\"]`")

    def pos(node, fallback):
        if isinstance(node, loader.Node) and node.line:
            return node.file or fallback[0], node.line, node.col
        return fallback

    for f in dashboards:
        before = len(tree.duplicates)
        try:
            data = tree.load_file(f)  # JSON is YAML, so storage dashboards parse here too, with lines
        except loader.LoadError as err:
            notes.append(f"{err}; dashboard not checked")  # one bad dashboard never costs the other findings
            continue
        model.refs += beyond.dashboard_refs(data, tree.rel(f), pos)
        model.usages += docscan.scan([(tree.rel(f), data)])
        if beyond.is_storage_dashboard(f):
            del tree.duplicates[before:]  # HA reads those as JSON, which has no merges to repeat a key through
    model.usages += docscan.duplicates(tree.duplicates)
    files.update(tree.files)
    notes += tree.notes


def _roots(cfg, paths):
    """(trees, [(file, data)], [(file, kind, data)], ..., {file: (text, spans)}): what the walk visits. A config folder is
    read from configuration.yaml through its includes and packages, plus the automation and
    script blueprints HA loads from its blueprints/ folder; any other folder, or a single file,
    is a set of package files, each read on its own (their includes are still resolved), except
    that an automation or script blueprint file among them is walked as a blueprint. Template
    blueprints are only D104's, so those in a config folder are read apart from the rest: no other
    rule sees them, and their text is returned last, for ignore comments."""
    trees, roots, config_dirs, integ_dirs = [], [], [], []
    blueprints = {}  # file -> (kind, data): each is walked once, however many paths reach it
    templates_bp, template_files = {}, {}  # file -> data; file -> (text, spans)
    for p in paths:
        base = (cfg.root / p) if not Path(p).is_absolute() else Path(p)
        if not base.exists():
            raise config_mod.ConfigError(f"path not found: {p}")
        entry = _entry(base)
        if entry is None and base.is_dir():
            if (base / "manifest.json").is_file() or base.name == "custom_components":
                integ_dirs += integrations.folders(base)  # named: a custom integration, or a folder of them
                continue
            repo = _integration_repo(base)
            if repo:
                integ_dirs += repo  # a standalone integration repo: its own integration, on by default
                continue
        if entry is not None:
            tree = loader.Tree(root=cfg.root, boundary=entry.parent)
            data = tree.load_file(entry)
            config_dirs.append((entry.parent, data))
            # An integration repo with a development configuration.yaml is still an integration repo.
            integ_dirs += _integration_repo(entry.parent, config_folder=True)
            roots.append((tree.rel(entry), data))
            roots.extend((tree.rel(entry), body) for body in loader.packages(data))
            for kind in ("automation", "script"):
                for f in tree._dir_files(entry.parent / "blueprints" / kind):
                    blueprints[tree.rel(f)] = (kind, tree.load_file(f))  # the folder says the kind, as for HA
            other = [f for f in tree._dir_files(entry.parent / "blueprints") if f.parent.relative_to(entry.parent / "blueprints").parts[:1] not in (("automation",), ("script",))]
            template_tree = loader.Tree(root=cfg.root, boundary=entry.parent)
            for f in template_tree._dir_files(entry.parent / "blueprints" / "template"):
                try:
                    templates_bp[template_tree.rel(f)] = template_tree.load_file(f)
                except loader.LoadError as err:  # never read before D104: say it, do not fail the run
                    tree.notes.append(f"{err} (a template blueprint, so D104 did not read it)")
            template_files.update(template_tree.files)
            tree.notes += template_tree.notes
            if other:
                tree.notes.append(f"{tree.rel(entry.parent / 'blueprints')}: {len(other)} blueprint file(s) not checked (only automation and script blueprints are)"
                                  + ("; D104 alone reads the template ones" if (entry.parent / "blueprints" / "template").is_dir() else ""))
            trees.append(tree)
            continue
        if base.is_file():
            found = [base] if base.suffix in (".yaml", ".yml") else []
        else:
            found = sorted(x for x in base.rglob("*") if x.suffix in (".yaml", ".yml") and x.is_file())
        found = [x for x in found if not loader.is_secrets_file(x)]
        if not found:
            hint = sorted(x.parent.parent for x in base.glob("**/custom_components/*/manifest.json"))
            if hint:
                raise config_mod.ConfigError(
                    f"no YAML files to check in {p}; it holds custom integrations ({_plain(cfg)(hint[0])}): to run the "
                    f"Q rules on them, name them in `integrations` (e.g. integrations = [\"{_plain(cfg)(hint[0])}\"])")
            raise config_mod.ConfigError(f"no YAML files to check in {p}")
        tree = loader.Tree(root=cfg.root, boundary=cfg.root)
        for f in found:
            data = tree.load_file(f)
            meta = data.get("blueprint") if isinstance(data, dict) else None
            if not isinstance(meta, dict):
                roots.append((tree.rel(f), data))
            elif meta.get("domain") in BLUEPRINT_KINDS:
                blueprints.setdefault(tree.rel(f), (str(meta["domain"]), data))
            else:  # another domain: read as any other file, which checks its templates
                roots.append((tree.rel(f), data))
                only = ""
                if meta.get("domain") == "template":
                    templates_bp[tree.rel(f)] = data
                    only = ", and by D104 as a template blueprint"
                tree.notes.append(f"{tree.rel(f)}: not checked as a blueprint (only automation and script blueprints "
                                  f"are); read as an ordinary YAML file{only}")
        trees.append(tree)
    found_bp = [(f, kind, data) for f, (kind, data) in blueprints.items()]
    found_bp += [(f, "template", data) for f, data in templates_bp.items()]
    return trees, roots, found_bp, config_dirs, integ_dirs, template_files


PROJECT_FILES = ("pyproject.toml", "setup.cfg", "setup.py")


def _integration_repo(base: Path, config_folder: bool = False):
    """A standalone integration repo, as HACS lays one out: hacs.json at the root and its
    integrations under custom_components/. They are checked by default. A folder that also has a
    configuration.yaml is a config folder, unless it carries Python project metadata as well: an
    integration repo with a development configuration.yaml does (all three HACS repos probed for
    0.6.0 have pyproject.toml and setup.cfg), and a Home Assistant config folder does not."""
    cc = base / "custom_components"
    if not ((base / "hacs.json").is_file() and cc.is_dir()):
        return []
    if config_folder and not any((base / f).is_file() for f in PROJECT_FILES):
        return []
    return integrations.folders(cc)


def _unlisted_note(cfg, container: Path, named: set) -> str | None:
    """A note naming each integration in `container` that the Q rules will not check, so one added
    later is never left out silently."""
    left = [f.name for f, _b in integrations.folders(container) if f.resolve() not in named]
    if not left:
        return None
    return (f"{_plain(cfg)(container)}: not checked by the Q rules: {', '.join(left)}; to check one, name it in "
            f"`integrations` (e.g. integrations = [\"{_plain(cfg)(container / left[0])}\"])")


def _plain(cfg):
    """A path as given, never resolved: a refused symlink is named by the link, not by where it points."""
    def shown(path: Path) -> str:
        for base in (cfg.root, Path.cwd()):
            try:
                return path.relative_to(base).as_posix()
            except ValueError:
                pass
        return path.as_posix()
    return shown


def _integrations(cfg, config_dirs, integ_dirs, model, files, notes, meta):
    """The custom integrations the Q rules check: those named in `integrations` or given as a path,
    and a standalone integration repo's own. A config folder's custom_components/ is not checked
    unless named: it usually holds third-party (HACS) integrations its owner cannot fix."""
    found = list(integ_dirs)
    for p in cfg.integrations:
        base = (cfg.root / p) if not Path(p).is_absolute() else Path(p)
        if base.exists() and not base.is_dir():
            raise config_mod.ConfigError(f"integrations entry must be a folder (an integration, or a folder of them): {p}")
        if not base.is_dir():
            raise config_mod.ConfigError(f"integrations path not found: {p}")
        here = integrations.folders(base)
        if not here:
            raise config_mod.ConfigError(f"integrations path has no manifest.json: {p}")
        found += here
    # Each folder of integrations the run can see: a config folder's custom_components/, and the folder
    # holding each named integration. Any integration in one that is not checked gets named in a note.
    named = {f.resolve() for f, _b in found}
    containers = [folder / "custom_components" for folder, _data in config_dirs]
    containers += [f.parent for f, bound in found if f == bound]  # an integration named on its own
    for cc in dict.fromkeys(c for c in containers if c.is_dir()):
        note = _unlisted_note(cfg, cc, named)
        if note:
            notes.append(note)
    shown = _plain(cfg)
    seen = set()
    for folder, bound in found:
        if folder.resolve() in seen:
            continue
        seen.add(folder.resolve())
        integ = integrations.load(folder, bound, shown, files, notes, meta, Finding)
        if integ is not None:
            model.integrations.append(integ)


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
            found[n] = (codes, m.group(2).strip(), line.lstrip().startswith(("#", "{#")))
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
    trees, loaded, blueprints, config_dirs, integ_dirs, template_files = _roots(cfg, paths)
    files, extra_notes = {}, []
    for tree in trees:
        files.update(tree.files)
    model = walk(loaded, blueprints)
    blueprints = [b for b in blueprints if b[1] != "template"]  # the other scans read automation and script ones
    model.usages += docscan.scan(list(loaded) + [(p, d) for p, _kind, d in blueprints])
    model.usages += docscan.duplicates(d for tree in trees for d in tree.duplicates)
    scanned = templates.scan(list(loaded) + [(p, d) for p, _kind, d in blueprints], files)
    model.refs += scanned.refs
    model.conversions += scanned.conversions
    model.usages += scanned.usages
    model.imports += scanned.imports
    model.state_tests += scanned.state_tests
    _beyond(cfg, *_extras(cfg, paths, config_dirs, extra_notes), model, files, extra_notes)
    _integrations(cfg, config_dirs, integ_dirs, model, files, extra_notes, meta)
    files.update(template_files)  # last, so only their ignore comments are read from here on
    for rel, (text, spans) in sorted(files.items()):
        ignores[rel] = _ignores(text, spans)
        ignores[rel].update(scanned.ignores.get(rel, {}))  # `{# hass-lint: ignore[...] #}` inside a YAML template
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
    findings = [f for code, _slug, _origin, rule in REGISTRY if cfg.enabled(code) for f in rule(model, cfg)]
    findings = [dataclasses.replace(f, severity=cfg.severity[f.code]) if f.code in cfg.severity else f for f in findings]
    findings = [f for f in findings if not _suppressed(f, ignores.get(f.file, {}))] + meta
    notes = [n for tree in trees for n in tree.notes] + extra_notes
    return sorted(set(findings), key=lambda f: (f.file, f.line, f.col, f.code, f.message)), notes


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
    chk.add_argument("--options", type=Path, help="each entity's states, `<entity_id> <option>` per line (overrides the config)")
    chk.add_argument("--format", choices=("text", "github"), default="text")
    args = ap.parse_args(argv)

    try:
        cfg = config_mod.load(args.config, args.inventory, args.options)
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
    elif cfg.options is None and cfg.enabled("R302"):  # said only to those who already give HA's entity list
        print("hass-lint: no options file given, so R302 impossible-state did not run", file=sys.stderr)
    if cfg.options == {} and cfg.enabled("R302"):  # a failed export looks like a pass: say it, without failing
        print(f"hass-lint: note: {cfg.options_name} holds no options, so R302 impossible-state checked nothing",
              file=sys.stderr)

    for f in findings:
        warn = f.severity == "warning"
        if args.format == "github":
            kind = "warning" if warn else "error"
            print(f"::{kind} file={f.file},line={f.line},col={f.col},title={f.code} {f.slug}::{_escape(f.message)}")
        else:
            print(f"{f.file}:{f.line}:{f.col} {f.code} {f.slug} {'warning: ' if warn else ''}{f.message}")
    errors = [f for f in findings if f.severity != "warning"]
    if findings:
        warnings = len(findings) - len(errors)
        print(f"hass-lint: {len(findings)} finding(s)" + (f", {warnings} of them warnings" if warnings else ""),
              file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
