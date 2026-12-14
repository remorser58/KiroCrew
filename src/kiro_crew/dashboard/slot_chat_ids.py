"""``chat_id`` on the sidebar's slot rows: the id ``GET /v1/crew/chats`` gives the chat.

A row gets ``chat_id`` exactly when :func:`crew_api_chat_rows.listed` lists its chat,
and the value is the ``id`` of that chat's row in the Crew API chat list. So the
dashboard's own list and the Public list can be compared row by row
(``test/e2e/test_crew_api_dashboard_read_parity.py``). A chat the Public list leaves out
(incognito, temporary, channel-born, app-owned, another person's, a result tab) gets
no ``chat_id``.

The id is stamped once per slot pass in ``state_parts/slots_frame._finish_rows``, so
every full frame and every ``slots_diff`` built from it carries it. It is a field for a
person's dashboard: ``ws_event_scope._withhold_from_apps`` takes it off every row an
installed app receives.

The pass runs on the loop. The owner matcher reads the owner's principal ids from
process memory and the Shared Crew flag from the start snapshot; the signing secret is
memoized after its first use (``token_secret._get_secret``).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

from kiro_crew.dashboard import crew_api_chat_rows

logger = logging.getLogger(__name__)

FIELD: Final = "chat_id"


def stamp_pass(rows: list[dict[str, Any]], slots: Mapping[str, Any], owner_id: str) -> None:
    """:func:`stamp` for the slot pass: a fault costs the ids, never the sidebar.

    On a fault no row keeps an id, so a row never carries one :func:`stamp` did not
    judge in this pass.
    """
    try:
        stamp(rows, slots, owner_id)
    except Exception as exc:
        # The class name only: the message could carry a chat key.
        logger.warning("chat ids not stamped: %s", type(exc).__name__)
        for row in rows:
            row.pop(FIELD, None)


def stamp(rows: list[dict[str, Any]], slots: Mapping[str, Any], owner_id: str) -> None:
    """Set :data:`FIELD` on each row of *rows* whose chat the Crew API chat list lists.

    *slots* is the live slot registry and *owner_id* the owner's token subject. A row
    whose chat is not listed carries no :data:`FIELD`.
    """
    from kiro_crew.dashboard.crew_api_chats import owner_test
    from kiro_crew.dashboard.token_secret import _get_secret
    from kiro_crew.shared_crew.owner import owner_principal_ids
    from kiro_crew.shared_crew.preview import preview_enabled

    key = crew_api_chat_rows.id_key(_get_secret())
    is_owner = owner_test(owner_principal_ids(owner_id))
    shared = preview_enabled()
    for row in rows:
        row.pop(FIELD, None)
        slot = slots.get(str(row.get("key") or ""))
        if crew_api_chat_rows.listed(row, slot, is_owner, shared=shared):
            row[FIELD] = crew_api_chat_rows.chat_id(key, row["history_key"])
