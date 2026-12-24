"""What a `template.reload` does to a template entity, for the S rules (S101 to S105).

HA 2026.12 reloads the template integration by removing every entity of its platform and creating them again
(helpers/reload.py `_resetup_platform`, helpers/entity_platform.py `async_reset`). For the rules that matters in
three ways:

- An entity with a `unique_id` has an entity registry entry, so its removal writes the state `unavailable`
  (helpers/entity.py `__async_remove_impl`); the new entity then writes its first state over that, so a state
  trigger sees `unavailable -> <state>`. An entity without one is removed from the state machine (`new_state` is
  none) and added again with `old_state` none.
- A state trigger tests `from` / `not_from` and `to` / `not_to` against the old and new state's value, with none
  for a missing state (components/homeassistant/triggers/state.py:176-209). A positive list never matches none;
  a `not_` list does (helpers/event.py:1758-1769 `process_state_match`, `invert=True`). So `not_from: [unavailable,
  unknown]` rules the return out only when the entity has a `unique_id`.
- A `for:` wait is cancelled as soon as the entity is no longer in the state that started it, and a missing state
  cancels it too (state.py:255-271 `_check_same_state`, helpers/event.py:1278-1286).

This module replays the reload against one trigger. It reads literal `from`, `to`, `not_from`, `not_to` and
`for` only: a trigger whose filters are a placeholder (`!input`, `!secret`) is left alone, and so is one whose
filters are not strings, which HA refuses outright (the schema says "These are str on purpose. Want to catch YAML
conversions": an unquoted `on` is a boolean, state.py:62-80).
"""

from __future__ import annotations

import re

GAPS = ("unavailable", "unknown")
ANY = "<a real state>"  # stands for any state the entity can really hold
FILTERS = ("from", "not_from", "to", "not_to")


def as_set(value):
    """The strings of a `from` / `to` / `not_from` / `not_to` value, or None when it is not set."""
    if value is None:
        return None
    items = value if isinstance(value, list) else [value]
    return {str(i) for i in items if i is not None}


def readable(trigger) -> bool:
    """False when a filter is not a literal string (an `!input` or `!secret` placeholder, or a YAML boolean or
    number that HA's schema refuses), so it cannot be replayed."""
    for key in FILTERS:
        value = trigger.get(key)
        items = value if isinstance(value, list) else [value]
        if any(i is not None and not isinstance(i, str) for i in items):
            return False
    return True


def fires(trigger, old, new) -> bool:
    """Whether HA's state trigger would fire on old -> new. None is a missing state."""
    frm, not_frm = as_set(trigger.get("from")), as_set(trigger.get("not_from"))
    to, not_to = as_set(trigger.get("to")), as_set(trigger.get("not_to"))
    if frm is not None and old not in frm:
        return False
    if not_frm is not None and old in not_frm:
        return False
    if to is not None and new not in to:
        return False
    return not (not_to is not None and new in not_to)


_ZERO_TIME = re.compile(r"\s*0+(?:\.0+)?(?::0+(?:\.0+)?){0,2}\s*")


def is_wait(value) -> bool:
    """Whether a `for:` or `delay_*` is a real wait: not missing and not a literal zero duration (`0`, `"00:00:00"`,
    `{minutes: "0"}`), which HA runs at once with nothing to cancel (state.py:231, `if not time_delta`)."""
    if isinstance(value, dict):
        return any(is_wait(v) for v in value.values())
    return bool(value) and not _ZERO_TIME.fullmatch(str(value))


def _named(trigger) -> list:
    named = set()
    for key in ("from", "to"):
        named |= as_set(trigger.get(key)) or set()
    return sorted(named - set(GAPS))


def firing(trigger, registered: bool) -> list:
    """Every leg of the reload that fires this trigger, as (old, new) states; None is a missing state. `registered` is
    whether the entity has a `unique_id`. With one, the reload writes `unavailable` over its value and the new entity
    writes the value back; without one the reload removes the entity and adds it back, and it never takes an
    `unavailable` step. A `for:` excuses the way out: it only arms a wait, which the value coming back cancels
    (state.py:255-271)."""
    gone = "unavailable" if registered else None
    held = is_wait(trigger.get("for"))
    out = []
    for real in (ANY, *_named(trigger)):
        if not held and fires(trigger, real, gone):
            out.append((real, gone))
        if fires(trigger, gone, real):
            out.append((gone, real))
    return out


def waits(trigger, registered: bool) -> bool:
    """True when a `for:` on this trigger is lost to a reload: it has a `for:` (not a zero one) and its `to:` is not
    just unavailable or unknown (the hold that guards the way out, which a reload does not break).

    One shape keeps its wait. With a positive `from:` and no `to:` HA keeps the wait while the entity is no longer in
    the `from` state (state.py:264-268, `cur_value != old_value`), and the blip, `unavailable` or the restored state,
    is not that. That needs a state to compare, so only an entity with a `unique_id`: without one the reload removes
    the state (new state none) and `_check_same_state` gives up first (state.py:256). A `from:` that is only
    `unavailable` is the one list the blip itself equals, so the wait is lost; one that also names a real state is
    kept, because the wait was armed from the real one."""
    if not is_wait(trigger.get("for")):
        return False
    to = as_set(trigger.get("to")) or {None}
    if to <= set(GAPS) and "to" in trigger:
        return False
    if registered and "to" not in trigger:
        frm = as_set(trigger.get("from"))
        if frm and not frm <= {"unavailable"}:
            return False
    return True


def restarts(trigger, registered: bool) -> bool:
    """True when the return starts the wait again (it fires the trigger), so a reload restarts it; False when
    from / not_from rule the return out, so a reload loses it for good."""
    to = [s for s in sorted(as_set(trigger.get("to")) or ()) if s not in GAPS] or [ANY]
    back = "unavailable" if registered else None
    return any(fires(trigger, back, state) for state in to)


__all__ = ["ANY", "GAPS", "firing", "fires", "is_wait", "readable", "restarts", "waits"]
