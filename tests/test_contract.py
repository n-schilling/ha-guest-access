"""The interface others build on, pinned: a change here is a breaking change.

Automations, dashboards and scripts use the entity IDs, unique IDs, event types,
event data, attributes and WebSocket commands; the store keeps the guests across
updates. README, section Interface, describes the same; change both together and
note the change in CHANGELOG.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import ClientSessionGenerator

from homeassistant.components.websocket_api import DOMAIN as WS_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.guest_access.const import (
    DOMAIN,
    STORAGE_KEY,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
    TITLE,
)
from custom_components.guest_access.engine import GuestEngine
from custom_components.guest_access.model import AccessData, Approval, ApprovalKind, Guest, Window

from .conftest import DOOR, RESIDENT, TRACKER

ACTIVITY = "event.guest_anna_activity"
GUEST_ACTIVITY = "event.guest_access_guest_activity"
VIOLATION = "event.guest_access_room_violation"
ROOM_LOCK = "event.guest_access_room_lock"
REACHABILITY = "event.guest_access_reachability"
GUESTS_HOME = "binary_sensor.guest_access_guests_home"
# What Home Assistant adds to every event entity; the rest is the event data
EVENT_BASE = {"event_type", "event_types", "friendly_name"}


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Uploaded images go to a directory of their own, not into the repository."""
    return hass_tmp_config_dir


def _engine(entry: MockConfigEntry) -> GuestEngine:
    engine: GuestEngine = entry.runtime_data
    return engine


def _event(hass: HomeAssistant, entity_id: str) -> tuple[str, dict[str, Any]]:
    """The last event of an event entity: its type and its data."""
    current = hass.states.get(entity_id)
    assert current is not None
    data = {key: value for key, value in current.attributes.items() if key not in EVENT_BASE}
    return str(current.attributes["event_type"]), data


def _with_guest(event: tuple[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """A guest's event as "Guest activity" carries it: with the guest's name and ID."""
    return event[0], {"guest": "Anna", "guest_id": "anna", **event[1]}


async def test_entities(hass: HomeAssistant, entry: MockConfigEntry, bedroom: str) -> None:
    """Entity IDs, unique IDs and translation keys of the hub and of a guest."""
    registry = er.async_get(hass)
    entities = {
        item.entity_id: (item.unique_id, item.translation_key, item.disabled_by is None)
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    hub = entry.entry_id
    assert entities == {
        "binary_sensor.guest_access_guests_home": (f"{hub}_guests_home", "guests_home", True),
        "binary_sensor.guest_access_only_guests_home": (
            f"{hub}_only_guests_home",
            "only_guests_home",
            True,
        ),
        "sensor.guest_access_guests_home_since": (
            f"{hub}_guests_home_since",
            "guests_home_since",
            True,
        ),
        "event.guest_access_guest_activity": (f"{hub}_guest_activity", "guest_activity", True),
        "event.guest_access_room_violation": (f"{hub}_room_violation", "room_violation", True),
        "event.guest_access_room_lock": (f"{hub}_room_lock", "room_lock", True),
        "event.guest_access_reachability": (f"{hub}_reachability", "reachability", True),
        "binary_sensor.guest_access_bedroom_locked": (
            f"{hub}_room_locked_{bedroom}",
            "room_locked",
            True,
        ),
        "binary_sensor.guest_access_unreachable": (f"{hub}_unreachable", "unreachable", True),
        "binary_sensor.guest_anna_approved": ("anna_approved", "approved", True),
        "binary_sensor.guest_anna_counts": ("anna_counts", "counts", True),
        "sensor.guest_anna_status": ("anna_status", "status", True),
        "sensor.guest_anna_visit_ends": ("anna_visit_ends", "visit_ends", True),
        "sensor.guest_anna_hours_this_month": ("anna_month_hours", "month_hours", False),
        "sensor.guest_anna_hours_last_month": (
            "anna_last_month_hours",
            "last_month_hours",
            False,
        ),
        "sensor.guest_anna_approval_ends": ("anna_approval_ends", "approval_ends", True),
        "sensor.guest_access_number_of_guests_home": (
            f"{hub}_guests_count",
            "guests_count",
            True,
        ),
        "event.guest_anna_activity": ("anna_activity", "activity", True),
    }
    status = hass.states.get("sensor.guest_anna_status")
    assert status is not None
    assert status.attributes["options"] == [
        "counting",
        "time_up",
        "approval_expired",
        "not_approved",
        "resuming",
        "away",
        "inactive",
    ]
    activity = hass.states.get(ACTIVITY)
    assert activity is not None
    assert activity.attributes["event_types"] == [
        "arrived",
        "returned",
        "resumed",
        "left",
        "visit_ended",
        "time_up",
        "approval_expired",
        "approval_started",
        "approval_changed",
        "arrived_not_approved",
        "guest_added",
        "guest_changed",
        "guest_deleted",
    ]
    guest_activity = hass.states.get(GUEST_ACTIVITY)
    assert guest_activity is not None
    assert guest_activity.attributes["event_types"] == activity.attributes["event_types"]
    violation = hass.states.get(VIOLATION)
    assert violation is not None
    assert violation.attributes["event_types"] == ["opened", "closed"]
    room_lock = hass.states.get("event.guest_access_room_lock")
    assert room_lock is not None
    assert room_lock.attributes["event_types"] == ["started", "ended", "open_at_start"]
    reachability = hass.states.get("event.guest_access_reachability")
    assert reachability is not None
    assert reachability.attributes["event_types"] == ["unreachable", "reachable"]


async def test_guest_events(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """The data each event type of a guest carries."""
    engine = _engine(entry)
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    ends = engine.data.presence_of("anna").visit_ends
    assert ends is not None
    assert _event(hass, ACTIVITY) == (
        "arrived",
        {"visit_ends": ends.replace(microsecond=0).isoformat(), "trackers": [TRACKER]},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    freezer.tick(timedelta(minutes=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "time_up",
        {"visit_ends": ends.replace(microsecond=0).isoformat()},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    until = (dt_util.utcnow() + timedelta(minutes=5)).replace(microsecond=0)
    guest = replace(engine.data.guests["anna"], approval=Approval(ApprovalKind.UNTIL, until))
    engine.async_save_guest(guest, None, "Admin")
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "approval_changed",
        {
            "kind": "until",
            "until": until.isoformat(),
            "windows": [],
            "reason": "changed",
            "by": "Admin",
        },
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "approval_expired",
        {"kind": "until", "until": until.isoformat(), "windows": [], "counting": True},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    hass.states.async_set(TRACKER, "not_home")
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == ("left", {"reason": "away"})
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "arrived_not_approved",
        {"kind": "until", "until": until.isoformat(), "windows": [], "trackers": [TRACKER]},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))


async def test_visit_events(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """Back within the grace time, back after a restart, and the end of a visit."""
    engine = _engine(entry)
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    presence = engine.data.presence_of("anna")
    arrived, ends = presence.arrived, presence.visit_ends
    assert arrived is not None
    assert ends is not None
    hass.states.async_set(TRACKER, "not_home")
    await hass.async_block_till_done()
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "returned",
        {"visit_ends": ends.replace(microsecond=0).isoformat(), "trackers": [TRACKER]},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "resumed",
        {"visit_ends": ends.replace(microsecond=0).isoformat(), "trackers": [TRACKER]},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))

    engine = _engine(entry)
    freezer.tick(timedelta(minutes=30))
    hass.states.async_set(TRACKER, "not_home")
    await hass.async_block_till_done()
    left = dt_util.utcnow()
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "visit_ended",
        {
            "arrived": arrived.replace(microsecond=0).isoformat(),
            "ended": left.replace(microsecond=0).isoformat(),
            "minutes": 30,
            "reason": "away",
            "logged": False,
        },
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))


async def test_approval_started_event(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """A time window that opens, the guest away: approval_started, not counting."""
    engine = _engine(entry)
    now = dt_util.as_local(dt_util.utcnow())
    start = (now + timedelta(minutes=10)).replace(second=0, microsecond=0)
    end = start + timedelta(hours=1)
    window = Window(frozenset(range(7)), start.time(), end.time())
    approval = Approval(ApprovalKind.PERMANENT, None, (window,))
    engine.async_save_guest(replace(engine.data.guests["anna"], approval=approval))
    await hass.async_block_till_done()
    freezer.move_to(start + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "approval_started",
        {**approval.as_dict(), "counting": False},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))
    freezer.move_to(end + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "approval_expired",
        {**approval.as_dict(), "counting": False},
    )


async def test_guest_admin_events(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """A guest added, changed and deleted by an administrator."""
    engine = _engine(entry)
    ben = Guest("ben", "Ben", ("device_tracker.ben",), Approval(ApprovalKind.PERMANENT))
    engine.async_save_guest(ben, None, "Admin")
    await hass.async_block_till_done()
    ben_activity = "event.guest_ben_activity"
    assert _event(hass, ben_activity) == (
        "guest_added",
        {"kind": "permanent", "until": None, "windows": [], "by": "Admin"},
    )
    engine.async_save_guest(replace(ben, rooms=(), grace_minutes=30, note="x"), None, "Admin")
    await hass.async_block_till_done()
    assert _event(hass, ben_activity) == (
        "guest_changed",
        {"changed": ["grace_minutes", "note"], "by": "Admin"},
    )
    assert _event(hass, GUEST_ACTIVITY) == (
        "guest_changed",
        {"guest": "Ben", "guest_id": "ben", "changed": ["grace_minutes", "note"], "by": "Admin"},
    )
    engine.async_delete_guest("ben", None, "Admin")
    await hass.async_block_till_done()
    assert _event(hass, GUEST_ACTIVITY) == (
        "guest_deleted",
        {"guest": "Ben", "guest_id": "ben", "by": "Admin"},
    )


async def test_visit_over_event(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """A once approval ends after the visit, without an administrator."""
    engine = _engine(entry)
    until = (dt_util.utcnow() + timedelta(hours=5)).replace(microsecond=0)
    guest = replace(engine.data.guests["anna"], approval=Approval(ApprovalKind.ONCE, until))
    engine.async_save_guest(guest)
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    hass.states.async_set(TRACKER, "not_home")
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _event(hass, ACTIVITY) == (
        "approval_changed",
        {"kind": "off", "until": None, "windows": [], "reason": "visit_over", "by": None},
    )
    assert _event(hass, GUEST_ACTIVITY) == _with_guest(_event(hass, ACTIVITY))


async def test_hub_events(hass: HomeAssistant, entry: MockConfigEntry, bedroom: str) -> None:
    """Room lock, a door that closes again, and what Guest Access cannot see."""
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    assert _event(hass, ROOM_LOCK) == (
        "started",
        {"guests": ["Anna"], "locked_rooms": ["Bedroom"], "free_rooms": [], "open_at_start": []},
    )
    hass.states.async_set(DOOR, "on")
    hass.states.async_set(DOOR, "off")
    await hass.async_block_till_done()
    assert _event(hass, VIOLATION) == (
        "closed",
        {"area_id": bedroom, "area": "Bedroom", "door": DOOR, "guests": ["Anna"]},
    )
    hass.states.async_set(RESIDENT, "home")
    await hass.async_block_till_done()
    assert _event(hass, ROOM_LOCK) == ("ended", {"reason": "resident_home"})
    hass.states.async_set(DOOR, "on")
    hass.states.async_set(RESIDENT, "not_home")
    await hass.async_block_till_done()
    assert _event(hass, ROOM_LOCK) == (
        "open_at_start",
        {"area_id": bedroom, "area": "Bedroom", "doors": [DOOR]},
    )
    hass.states.async_set(TRACKER, "not_home")
    await hass.async_block_till_done()
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    hass.states.async_set(DOOR, "unavailable")
    await hass.async_block_till_done()
    assert _event(hass, REACHABILITY) == ("unreachable", {"entity_id": DOOR, "kind": "door"})
    hass.states.async_set(DOOR, "off")
    await hass.async_block_till_done()
    assert _event(hass, REACHABILITY) == ("reachable", {"entity_id": DOOR, "kind": "door"})


async def test_room_violation_and_summary(
    hass: HomeAssistant, entry: MockConfigEntry, bedroom: str
) -> None:
    """The data of a room violation and the attributes of "Guests home"."""
    hass.states.async_set(RESIDENT, "not_home")
    hass.states.async_set(TRACKER, "home")
    await hass.async_block_till_done()
    hass.states.async_set(DOOR, "on")
    await hass.async_block_till_done()
    assert _event(hass, VIOLATION) == (
        "opened",
        {"area_id": bedroom, "area": "Bedroom", "door": DOOR, "guests": ["Anna"]},
    )
    current = hass.states.get(GUESTS_HOME)
    assert current is not None
    attributes = {
        key: value
        for key, value in current.attributes.items()
        if key not in {"device_class", "friendly_name"}
    }
    ends = _engine(entry).data.presence_of("anna").visit_ends
    assert ends is not None
    assert attributes == {
        "guests": ["Anna"],
        "free_rooms": [],
        "locked_rooms": ["Bedroom"],
        "guest_list": [
            {
                "name": "Anna",
                "picture": None,
                "status": "counting",
                "status_entity": "sensor.guest_anna_status",
                "visit_ends": ends.replace(microsecond=0).isoformat(),
            }
        ],
    }


async def test_websocket_commands(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The commands of the page, by name."""
    commands = {name for name in hass.data[WS_DOMAIN] if name.startswith("guest_access/")}
    assert commands == {
        "guest_access/subscribe",
        "guest_access/save_guest",
        "guest_access/delete_guest",
        "guest_access/delete_visits",
        "guest_access/visit_log",
        "guest_access/lock_guest",
        "guest_access/save_settings",
    }


# The stored format, version 1: every field a store of this version may hold
STORED_V1: dict[str, Any] = {
    "settings": {
        "residents": ["person.sam"],
        "rooms": [
            {
                "area_id": "bedroom",
                "doors": ["binary_sensor.bedroom_door", "binary_sensor.bedroom_terrace"],
            }
        ],
        "resume_minutes": 10,
        "log_grid_minutes": 15,
        "log_keep_days": 90,
        "log_keep_months": 13,
    },
    "guests": [
        {
            "id": "0123456789abcdef0123456789abcdef",
            "name": "Anna",
            "trackers": ["device_tracker.anna_phone"],
            "approval": {
                "kind": "until",
                "until": "2026-12-31T23:00:00+00:00",
                "windows": [{"weekdays": [0, 4], "start": "08:00", "end": "18:00"}],
            },
            "rooms": ["bedroom"],
            "all_rooms": False,
            "visit_minutes": None,
            "grace_minutes": 15,
            "log_visits": True,
            "picture": "fedcba9876543210fedcba9876543210",
            "note": "Brings the dog",
        }
    ],
    "presence": {
        "0123456789abcdef0123456789abcdef": {
            "counting": True,
            "arrived": "2026-11-09T10:00:00+00:00",
            "visit_ends": None,
            "away_since": None,
            "resume_until": None,
            # Added in 0.4.0: when Home Assistant started, while waiting to resume
            "restarted": None,
            "time_up": False,
            "approval_expired": False,
            "unapproved": False,
            # Added in 0.10.0: whether the approval let the guest count at the last evaluation
            "approval_valid": True,
        }
    },
    "lock": {"active": True, "exempt": ["kitchen"]},
    "visits": [
        {
            "guest_id": "0123456789abcdef0123456789abcdef",
            "start": "2026-11-02T09:00:00+00:00",
            "minutes": 90,
        }
    ],
    "months": {"0123456789abcdef0123456789abcdef": {"2026-11": {"visits": 1, "minutes": 90}}},
    # The photos uploaded through Guest Access, with the time of the upload
    "pictures": {"fedcba9876543210fedcba9876543210": "2026-11-02T08:00:00+00:00"},
}


def test_store_format() -> None:
    """Version 1 of the store reads and writes exactly these fields."""
    assert STORAGE_KEY == "guest_access"
    assert STORAGE_VERSION == 1
    assert STORAGE_MINOR_VERSION == 2
    assert AccessData.from_dict(STORED_V1).as_dict() == STORED_V1


async def test_store_one_door_per_room(
    hass: HomeAssistant, hass_storage: dict[str, Any], bedroom: str
) -> None:
    """A store written before 0.8.0, one door contact per room, is migrated."""
    hass_storage[STORAGE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_KEY,
        "data": {
            "settings": {"residents": [RESIDENT], "rooms": [{"area_id": bedroom, "door": DOOR}]},
            "guests": [],
            "presence": {},
            "lock": {"active": False, "exempt": []},
        },
    }
    entry = MockConfigEntry(domain=DOMAIN, title=TITLE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [room.as_dict() for room in _engine(entry).data.settings.rooms] == [
        {"area_id": bedroom, "doors": [DOOR]}
    ]


def test_store_before_restart_time() -> None:
    """A store written before 0.4.0, without the start time, still reads."""
    presence = {
        guest_id: {key: value for key, value in fields.items() if key != "restarted"}
        for guest_id, fields in STORED_V1["presence"].items()
    }
    data = AccessData.from_dict({**STORED_V1, "presence": presence})
    assert data.presence["0123456789abcdef0123456789abcdef"].restarted is None


def test_store_before_approval_valid() -> None:
    """A store written before 0.10.0 reads without the last validity: no event for it."""
    presence = {
        guest_id: {key: value for key, value in fields.items() if key != "approval_valid"}
        for guest_id, fields in STORED_V1["presence"].items()
    }
    data = AccessData.from_dict({**STORED_V1, "presence": presence})
    assert data.presence["0123456789abcdef0123456789abcdef"].approval_valid is None


async def test_photo_interface(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    hass_tmp_config_dir: str,
) -> None:
    """The upload's address, and where a photo shows: counts, status and guest_list."""
    import io

    import aiohttp
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buffer, format="PNG")
    form = aiohttp.FormData()
    form.add_field("file", buffer.getvalue(), filename="p.png", content_type="image/png")
    response = await (await hass_client()).post("/api/guest_access/picture", data=form)
    assert response.status == 200
    image_id = (await response.json())["id"]
    engine = _engine(entry)
    engine.async_save_guest(replace(engine.data.guests["anna"], picture=image_id))
    await hass.async_block_till_done()
    url = f"/api/image/serve/{image_id}/512x512"
    for entity_id in ("binary_sensor.guest_anna_counts", "sensor.guest_anna_status"):
        current = hass.states.get(entity_id)
        assert current is not None
        assert current.attributes["entity_picture"] == url
    current = hass.states.get(GUESTS_HOME)
    assert current is not None
    assert current.attributes["guest_list"][0]["picture"] == url
