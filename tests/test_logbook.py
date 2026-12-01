"""The events on the bus and their sentences on Home Assistant's activity page."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.core import Context, Event, HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.guest_access.const import EVENT_ACTIVITY
from custom_components.guest_access.engine import GuestEngine
from custom_components.guest_access.logbook import async_describe_events, describe, sentence
from custom_components.guest_access.model import Approval, ApprovalKind

from .conftest import DOOR, TRACKER

ACTIVITY = "event.guest_anna_activity"
APPROVAL = {
    "kind": "permanent",
    "until": None,
    "windows": [{"weekdays": [0, 4], "start": "08:00:00", "end": "12:00:00"}],
}

# Every event type with data as the integration raises them
GUEST_EVENTS: list[tuple[str, dict[str, Any]]] = [
    ("arrived", {"visit_ends": "2026-11-09T13:00:00+00:00", "trackers": [TRACKER]}),
    ("arrived", {"visit_ends": None, "trackers": []}),
    ("returned", {"visit_ends": "2026-11-09T13:00:00+00:00", "trackers": [TRACKER]}),
    ("resumed", {"visit_ends": "2026-11-09T13:00:00+00:00", "trackers": [TRACKER]}),
    *(("left", {"reason": reason}) for reason in ("away", "locked", "restart", "deleted")),
    *(
        (
            "visit_ended",
            {
                "arrived": "2026-11-09T12:00:00+00:00",
                "ended": "2026-11-09T13:10:00+00:00",
                "minutes": minutes,
                "reason": reason,
                "logged": logged,
            },
        )
        for minutes, reason, logged in (
            (70, "away", True),
            (5, "locked", False),
            (5, "approval_changed", False),
            (5, "deleted", False),
        )
    ),
    ("time_up", {"visit_ends": "2026-11-09T13:00:00+00:00"}),
    ("approval_expired", {**APPROVAL, "counting": True}),
    ("approval_expired", {"kind": "until", "until": "2026-11-09T13:00:00+00:00", "windows": [], "counting": False}),
    ("approval_started", {**APPROVAL, "counting": True}),
    ("approval_started", {**APPROVAL, "counting": False}),
    ("approval_changed", {"kind": "once", "until": "2026-11-09T13:00:00+00:00", "windows": [], "reason": "changed", "by": "Sam"}),
    ("approval_changed", {"kind": "off", "until": None, "windows": [], "reason": "visit_over", "by": None}),
    ("arrived_not_approved", {"kind": "off", "until": None, "windows": [], "trackers": [TRACKER]}),
    ("guest_added", {"kind": "off", "until": None, "windows": [], "by": "Sam"}),
    ("guest_changed", {"changed": ["name", "trackers", "note"], "by": "Sam"}),
    ("guest_deleted", {"by": "Sam"}),
]  # fmt: skip
HUB_EVENTS: list[tuple[str, dict[str, Any]]] = [
    ("opened", {"area_id": "bedroom", "area": "Bedroom", "door": DOOR, "guests": ["Anna"]}),
    ("closed", {"area_id": "bedroom", "area": "Bedroom", "door": DOOR, "guests": []}),
    ("started", {"guests": ["Anna"], "locked_rooms": ["Bedroom"], "free_rooms": [], "open_at_start": ["Kids"]}),
    ("started", {"guests": ["Anna"], "locked_rooms": [], "free_rooms": ["Bedroom"], "open_at_start": []}),
    ("ended", {"reason": "resident_home"}),
    ("ended", {"reason": "no_guests"}),
    ("open_at_start", {"area_id": "kids", "area": "Kids", "doors": [DOOR]}),
    ("unreachable", {"entity_id": DOOR, "kind": "door"}),
    ("reachable", {"entity_id": TRACKER, "kind": "tracker"}),
]  # fmt: skip


def _engine(entry: MockConfigEntry) -> GuestEngine:
    engine: GuestEngine = entry.runtime_data
    return engine


@pytest.mark.parametrize("language", ["en", "de"])
async def test_every_event_has_a_sentence(hass: HomeAssistant, language: str) -> None:
    """Each event type and reason gets a sentence of its own, with nothing left to fill."""
    hass.config.language = language
    hass.states.async_set(DOOR, "off", {"friendly_name": "Bedroom door"})
    seen: set[str] = set()
    for event_type, data in GUEST_EVENTS:
        name, message = describe(hass, {"type": event_type, "guest": "Anna", "data": data})
        assert name == "Anna"
        assert message
        assert "{" not in message
        assert message != event_type
        seen.add(message)
    assert len(seen) == len(GUEST_EVENTS)
    for event_type, data in HUB_EVENTS:
        name, message = describe(hass, {"type": event_type, "channel": "x", "data": data})
        assert name
        assert message
        assert "{" not in message
        assert message != event_type


async def test_sentences(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Some sentences in full, in German: names, times, approval and fields."""
    freezer.move_to("2026-11-09T12:30:00+00:00")
    hass.config.language = "de"
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.states.async_set(TRACKER, "home", {"friendly_name": "Anna iPhone"})
    hass.states.async_set(DOOR, "on", {"friendly_name": "Schlafzimmertür"})

    def text(event_type: str, data: dict[str, Any], guest: str | None = "Anna") -> str:
        return describe(hass, {"type": event_type, "guest": guest, "data": data})[1]

    assert text("arrived_not_approved", {**APPROVAL, "trackers": [TRACKER]}) == (
        "ist ohne gültige Freigabe angekommen (dauerhaft, nur Mo,Fr 08:00–12:00) "  # noqa: RUF001
        "und zählt nicht als daheim (erkannt über Anna iPhone)"
    )
    assert text("visit_ended", GUEST_EVENTS[8][1]) == (
        "Besuch beendet: 13:00–14:10 (1 h 10 min), Kulanzzeit abgelaufen, im Besuchsprotokoll"  # noqa: RUF001
    )
    assert text("time_up", {"visit_ends": "2026-11-08T13:00:00+00:00"}) == (
        "hat die Besuchszeit überschritten (Ende 08.11. 14:00) und ist noch daheim"
    )
    assert text("guest_changed", {"changed": ["trackers", "grace_minutes"], "by": "Sam"}) == (
        "wurde von Sam geändert: Tracker, Kulanzzeit"
    )
    assert text("guest_deleted", {"by": None}) == "wurde gelöscht"
    # One sentence: a capital after a colon, else a space
    assert sentence(hass, {"type": "guest_deleted", "guest": "Anna", "data": {}}) == (
        "Anna wurde gelöscht"
    )
    assert sentence(hass, {"type": "opened", "data": HUB_EVENTS[0][1]}) == (
        "Bedroom: Tür Schlafzimmertür geöffnet, der Raum ist für Gäste gesperrt (daheim: Anna)"
    )
    assert describe(hass, {"type": "opened", "data": HUB_EVENTS[0][1]}) == (
        "Bedroom",
        "Tür Schlafzimmertür geöffnet, der Raum ist für Gäste gesperrt (daheim: Anna)",
    )
    assert describe(hass, {"type": "unreachable", "data": HUB_EVENTS[7][1]}) == (
        "Schlafzimmertür",
        "ist für Guest Access nicht erreichbar (Türkontakt)",
    )
    # Something a later version may add: shown by its type, never an error
    assert text("something_new", {}) == "something_new"
    assert describe(hass, {"type": "something_new", "data": {}}) == (
        "Guest Access",
        "something_new",
    )


async def test_describe_registered(hass: HomeAssistant) -> None:
    """The logbook gets one description, for the bus event of Guest Access."""
    registered: list[tuple[str, str, Any]] = []
    async_describe_events(hass, lambda *args: registered.append(args))
    assert [(domain, event) for domain, event, _ in registered] == [
        ("guest_access", EVENT_ACTIVITY)
    ]

    class _Event:
        data = {"type": "guest_deleted", "guest": "Anna", "data": {}}

    # The whole sentence is the name: the activity page shows only the name of a cause
    assert registered[0][2](_Event()) == {"name": "Anna was deleted"}


async def test_bus_event_shares_the_context(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The bus event comes first, in the context the event entity then writes its state in.

    Its parent is the state change or the administrator's change that caused it; it
    carries no user, so the activity page shows the sentence, which names the user.
    """
    fired: list[Event[Any]] = []
    hass.bus.async_listen(EVENT_ACTIVITY, fired.append)
    tracker_context = Context()
    hass.states.async_set(TRACKER, "home", context=tracker_context)
    await hass.async_block_till_done()
    arrived = next(event for event in fired if event.data["type"] == "arrived")
    assert arrived.data == {
        "type": "arrived",
        "guest": "Anna",
        "guest_id": "anna",
        "data": {
            "visit_ends": _engine(entry)
            .data.presence_of("anna")
            .visit_ends.replace(  # type: ignore[union-attr]
                microsecond=0
            )
            .isoformat(),
            "trackers": [TRACKER],
        },
    }
    assert arrived.context.parent_id == tracker_context.id
    state = hass.states.get(ACTIVITY)
    assert state is not None
    assert state.context.id == arrived.context.id
    started = next(event for event in fired if event.data["type"] == "started")
    assert started.data["channel"] == "room_lock"
    assert hass.states.get("event.guest_access_room_lock").context.id == started.context.id  # type: ignore[union-attr]

    fired.clear()
    admin = Context(user_id="admin-user")
    engine = _engine(entry)
    until = dt_util.utcnow() + timedelta(hours=1)
    engine.async_save_guest(
        replace(engine.data.guests["anna"], approval=Approval(ApprovalKind.UNTIL, until)),
        admin,
        "Sam",
    )
    await hass.async_block_till_done()
    changed = fired[0]
    assert changed.data["type"] == "approval_changed"
    assert changed.context.user_id is None
    assert changed.context.parent_id == admin.id
    assert changed.data["data"]["by"] == "Sam"
    state = hass.states.get(ACTIVITY)
    assert state is not None
    assert state.context.id == changed.context.id
