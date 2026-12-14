# houselint

Guardrails for AI-built Home Assistant config.

houselint is a static linter for Home Assistant YAML packages. It runs before a merge, in CI or in an agent's loop, and every finding is one line whose message is the fix. It sits between Home Assistant's `check_config`, which checks schema only, and Spook, which finds the same class of problem at runtime, after the change is live.

**Status: experimental (0.1).** Three rules, package directories only. It is largely AI-built, and its first user is one AI-built house. Not affiliated with Home Assistant or the Open Home Foundation.

## Install and run

```bash
pip install git+https://github.com/jackmcintyre/houselint@v0.1.2
houselint check            # reads ./houselint.toml
houselint check packages/ --inventory entities.txt --format github
```

Exit 0 means clean, 1 means findings, 2 means a usage, config or read error (always one line on stderr, never a traceback). Service and entity ids are case-folded, as HA does. Each finding is printed as `file:line:col CODE slug message`, or as a GitHub Actions annotation with `--format github`.

## Rules

| Code | Slug | Flags |
|---|---|---|
| T101 | native-first-condition | A template condition whose whole body is one `is_state(...)`, `not is_state(...)` or `states(...)\|float` compared with `<` or `>`. The message gives the native `state`, `not` or `numeric_state` form, and says where the two behave differently (a missing or unavailable entity). `>=` and `<=` are left alone: `numeric_state` excludes the limit, and HA's docs recommend a template for that case. |
| A201 | route-via-script | A call to a service that must go through a named script (configured in `routes`), written under either `action:` or `service:`. |
| R301 | unknown-entity | A literal entity id in a trigger, condition or action target that is neither in the entity inventory nor declared by the packages. Ids inside templates are not checked. |

Sources, official first:

- T101: the [Template condition](https://www.home-assistant.io/conditions/template/) page ("Use it when no other condition can check what you need") and the contributors [YAML style guide](https://contributors.home-assistant.io/writing/reference/yaml/) ("If plain YAML can do the job, use that instead").
- R301: Home Assistant core logs a warning at runtime when an action targets an unknown entity (`homeassistant/helpers/target.py`), and [Spook](https://github.com/frenck/spook) reports the same problem at runtime. houselint catches it before the merge.
- A201: Home Assistant's advice to put shared steps in a script. Which services need a route is each repo's own policy.

Several rule ideas also come from the community [`home-assistant-best-practices`](https://github.com/homeassistant-ai/skills) skill (MIT).

## Config: `houselint.toml`

```toml
paths = ["packages"]          # package directories, relative to this file
inventory = "entities.txt"    # optional; R301 runs only with one (--inventory overrides)

[routes."notify.mobile_app_*"]
via = "script.notify_everyone"
allow = { "packages/notifications/notify_everyone.yaml" = ["notify.mobile_app_phone"] }
```

A route can also be a plain string: `"notify.mobile_app_*" = "script.notify_everyone"`. `allow` maps a file glob to the action globs that file may call directly.

The inventory is one entity id per line (`#` comments allowed). One way to make it:

```bash
curl -s -H "Authorization: Bearer $HA_TOKEN" http://homeassistant.local:8123/api/states | jq -r '.[].entity_id' | sort > entities.txt
```

## Opting out

Put a comment at the end of the line, or on its own line just above it:

```yaml
# houselint: ignore[T101] must fail open if the helper is missing: safety path
- condition: template
  value_template: "{{ not is_state('input_boolean.vacation_mode', 'on') }}"
```

The reason is required. An ignore without one is itself a finding (`H001 ignore-needs-reason`) and suppresses nothing, and an ignore naming no known rule is `H002 ignore-unknown-code`. Only a real YAML comment counts: the same text inside a string or a block scalar is ignored.

## What it reads

The package directories named in the config. `!secret`, `!input` and `!env_var` are treated as placeholders. Any file named like `*secrets*.yaml` is skipped unread, wherever it sits, and a parse error reports the file and line but never quotes the line. `!include` tags are not supported yet: houselint stops with exit 2 rather than guess.

## Development

```bash
uv run --no-project --python 3.12 --with pyyaml --with pytest pytest
```

Tests run in one process (`-p no:xdist` in `pyproject.toml`).

## Licence

Apache-2.0. See `LICENSE`.
