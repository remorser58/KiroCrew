"""``chat_id`` on the sidebar's slot rows (``dashboard/slot_chat_ids.py``).

A row carries ``chat_id`` exactly when the Crew API chat list lists its chat, and the
value is that list's ``id`` for it. An installed app never receives the field.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from kiro_crew.dashboard import crew_api_chat_rows as rows_mod
from kiro_crew.dashboard import slot_chat_ids
from kiro_crew.dashboard.ws_event_scope import _withhold_from_apps
from kiro_crew.shared_crew.contracts import (
    AttributionAvailability,
    Principal,
    PrincipalKind,
    SessionAttribution,
)

SECRET = b"s" * 32
OWNER = Principal(id="p_" + "a" * 32, kind=PrincipalKind.HUMAN)
TEAMMATE = Principal(id="p_" + "b" * 32, kind=PrincipalKind.HUMAN)


@pytest.fixture(autouse=True)
def _gateway(_floor_monkeypatch: pytest.MonkeyPatch) -> None:
    # The floor's own patch stack: a test's ``monkeypatch.undo()`` keeps these.
    _floor_monkeypatch.setattr("kiro_crew.dashboard.token_secret._get_secret", lambda: SECRET)
    _floor_monkeypatch.setattr(
        "kiro_crew.shared_crew.owner.owner_principal_ids", lambda _owner="": frozenset({OWNER.id})
    )
    _floor_monkeypatch.setattr("kiro_crew.shared_crew.preview.preview_enabled", lambda: False)


def _slot(**fields: Any) -> SimpleNamespace:
    base = {
        "_pending_memory_mode": None,
        "_dashboard_card_exempt": False,
        "channel_origin": False,
        "linked_session_key": "",
        "_attribution": None,
    }
    return SimpleNamespace(**{**base, **fields})


def _row(key: str, **fields: Any) -> dict[str, Any]:
    base = {"key": key, "history_key": f"dashboard:{key}", "memory_mode": "persistent", "app": ""}
    return {**base, **fields}


def _public_ids(rows: list[dict], slots: dict) -> dict[str, str]:
    """The id the Crew API chat list gives each chat, by the row's ``key``."""
    built = rows_mod.build(
        [dict(r) for r in rows],
        slots,
        id_key_bytes=rows_mod.id_key(SECRET),
        instance="inst-1",
        titles=False,
        models=frozenset(),
        is_owner=lambda p: p.id == OWNER.id,
        shared=False,
    )
    by_id = {rows_mod.chat_id(rows_mod.id_key(SECRET), r["history_key"]): r["key"] for r in rows}
    return {by_id[b["id"]]: b["id"] for b in built}


def _attributed(creator: Principal) -> SessionAttribution:
    return SessionAttribution(creator=creator, availability=AttributionAvailability.RECORDED)


def test_a_listed_row_gets_the_id_the_public_list_gives_and_an_unlisted_one_none() -> None:
    rows = [
        _row("chat-1"),
        _row("chat-incognito", memory_mode="incognito"),
        _row("chat-temp", memory_mode="temporary"),
        _row("chat-app", app="some-app"),
        _row("chat-switching"),
        _row("chat-channel"),
        _row("chat-card"),
        _row("chat-teammate"),
    ]
    slots = {
        "chat-1": _slot(),
        "chat-incognito": _slot(),
        "chat-temp": _slot(),
        "chat-app": _slot(),
        "chat-switching": _slot(_pending_memory_mode="incognito"),
        "chat-channel": _slot(channel_origin=True),
        "chat-card": _slot(_dashboard_card_exempt=True),
        "chat-teammate": _slot(_attribution=_attributed(TEAMMATE)),
    }
    expected = _public_ids(rows, slots)
    assert set(expected) == {"chat-1"}

    slot_chat_ids.stamp(rows, slots, "owner-subject")

    stamped = {r["key"]: r[slot_chat_ids.FIELD] for r in rows if slot_chat_ids.FIELD in r}
    assert stamped == expected


def test_a_row_whose_chat_stops_being_listed_loses_its_id() -> None:
    rows = [_row("chat-1", chat_id="chat_stale")]
    slots = {"chat-1": _slot(_pending_memory_mode="incognito")}

    slot_chat_ids.stamp(rows, slots, "")

    assert slot_chat_ids.FIELD not in rows[0]


def test_a_new_history_key_gives_a_new_id_in_the_same_pass() -> None:
    slots = {"chat-1": _slot()}
    before = [_row("chat-1")]
    after = [_row("chat-1", history_key="dashboard:chat-1:reset-2")]

    slot_chat_ids.stamp(before, slots, "")
    slot_chat_ids.stamp(after, slots, "")

    assert before[0]["chat_id"] != after[0]["chat_id"]
    assert after[0]["chat_id"] == rows_mod.chat_id(
        rows_mod.id_key(SECRET), "dashboard:chat-1:reset-2"
    )


def test_a_row_without_a_live_slot_gets_no_id() -> None:
    rows = [_row("chat-gone")]

    slot_chat_ids.stamp(rows, {}, "")

    assert slot_chat_ids.FIELD not in rows[0]


def test_a_fault_in_the_pass_leaves_no_row_with_an_id(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row("chat-1", chat_id="chat_stale"), _row("chat-2")]
    slots = {"chat-1": _slot(), "chat-2": _slot()}
    calls = iter([True])

    def listed_then_fails(*_args: Any, **_kw: Any) -> bool:
        return next(calls)  # the second row raises StopIteration

    monkeypatch.setattr(rows_mod, "listed", listed_then_fails)

    slot_chat_ids.stamp_pass(rows, slots, "")

    assert all(slot_chat_ids.FIELD not in row for row in rows)


def test_an_installed_app_never_receives_the_id() -> None:
    row = _row("chat-1")
    slot_chat_ids.stamp([row], {"chat-1": _slot()}, "")
    assert slot_chat_ids.FIELD in row

    assert slot_chat_ids.FIELD not in _withhold_from_apps(row)
    assert slot_chat_ids.FIELD in row  # the person's own row keeps it
