"""Triggers: what happens to a guest, to any guest, to the room lock and to what it watches."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.const import Platform
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GuestAccessConfigEntry
from .const import (
    CHANNEL_REACHABILITY,
    CHANNEL_ROOM_LOCK,
    CHANNEL_ROOM_VIOLATION,
    EVENT_CLOSED,
    EVENT_LOCK_ENDED,
    EVENT_LOCK_STARTED,
    EVENT_OPEN_AT_START,
    EVENT_OPENED,
    EVENT_REACHABLE,
    EVENT_UNREACHABLE,
    GUEST_EVENT_TYPES,
)
from .engine import GuestEngine
from .entity import GuestEntity, HubEntity, add_guest_entities

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GuestAccessConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hub's event entities and the event entity of every guest."""
    engine = entry.runtime_data
    async_add_entities(
        [
            GuestActivityEvent(engine),
            RoomViolationEvent(engine),
            RoomLockEvent(engine),
            ReachabilityEvent(engine),
        ]
    )

    def _create(engine: GuestEngine, guest_id: str) -> list[Entity]:
        return [GuestEvent(engine, guest_id)]

    add_guest_entities(entry, async_add_entities, _create)


class GuestEvent(GuestEntity, EventEntity):
    """What happens to one guest: arrivals, leaving, expiries, changes."""

    # Who changed a guest is in the logbook; the history keeps only the event
    _unrecorded_attributes = frozenset({"by", "changed"})

    _attr_event_types = GUEST_EVENT_TYPES

    def __init__(self, engine: GuestEngine, guest_id: str) -> None:
        """Initialize the entity."""
        super().__init__(engine, guest_id, "activity", Platform.EVENT)

    async def async_added_to_hass(self) -> None:
        """Follow the events of this guest."""
        await super().async_added_to_hass()
        self.async_on_remove(self.engine.async_add_event_listener(self._event, self.guest_id))

    @callback
    def _changed(self) -> None:
        """Only events change this entity."""

    @callback
    def _event(
        self,
        guest_id: str | None,
        event_type: str,
        data: dict[str, Any],
        context: Context | None,
    ) -> None:
        if guest_id == self.guest_id and event_type in GUEST_EVENT_TYPES:
            # The activity page shows the bus event of this context as what happened,
            # and the administrator who made a change
            if context is not None:
                self.async_set_context(context)
            self._trigger_event(event_type, data)
            self.async_write_ha_state()


class GuestActivityEvent(HubEntity, EventEntity):
    """The events of every guest in one entity, with the guest in the data.

    One trigger for all guests, also for those added later.
    """

    # The guest and the administrator are for automations now, not for the history
    _unrecorded_attributes = frozenset({"guest", "guest_id", "by", "changed"})

    _attr_event_types = GUEST_EVENT_TYPES

    def __init__(self, engine: GuestEngine) -> None:
        """Initialize the entity."""
        super().__init__(engine, "guest_activity")

    async def async_added_to_hass(self) -> None:
        """Follow the events of every guest."""
        await super().async_added_to_hass()
        self.async_on_remove(self.engine.async_add_guest_event_listener(self._event))

    @callback
    def _changed(self) -> None:
        """Only events change this entity."""

    @callback
    def _event(
        self,
        guest_id: str | None,
        event_type: str,
        data: dict[str, Any],
        context: Context | None,
    ) -> None:
        guest = None if guest_id is None else self.engine.guest(guest_id)
        if guest is None or event_type not in GUEST_EVENT_TYPES:
            return
        if context is not None:
            # The activity page shows the bus event of this context as what happened
            self.async_set_context(context)
        self._trigger_event(
            event_type,
            {"guest": self.engine.display_name(guest), "guest_id": guest.id, **data},
        )
        self.async_write_ha_state()


class HubEvent(HubEntity, EventEntity):
    """An event entity of the hub, fed by its own channel."""

    _channel: str
    _key: str

    def __init__(self, engine: GuestEngine) -> None:
        """Initialize the entity."""
        super().__init__(engine, self._key)

    async def async_added_to_hass(self) -> None:
        """Follow the events of the channel."""
        await super().async_added_to_hass()
        self.async_on_remove(self.engine.async_add_event_listener(self._event, self._channel))

    @callback
    def _changed(self) -> None:
        """Only events change this entity."""

    @callback
    def _event(
        self,
        _guest_id: str | None,
        event_type: str,
        data: dict[str, Any],
        context: Context | None,
    ) -> None:
        if context is not None:
            # The activity page shows the bus event of this context as what happened
            self.async_set_context(context)
        self._trigger_event(event_type, data)
        self.async_write_ha_state()


class RoomViolationEvent(HubEvent):
    """A door of a locked room opened while only guests are home, and closed again."""

    _unrecorded_attributes = frozenset({"guests"})

    _attr_event_types = [EVENT_OPENED, EVENT_CLOSED]
    _channel = CHANNEL_ROOM_VIOLATION
    _key = "room_violation"


class RoomLockEvent(HubEvent):
    """The room lock started or ended, a room stayed free because a door was open."""

    _unrecorded_attributes = frozenset({"guests", "locked_rooms", "free_rooms", "open_at_start"})

    _attr_event_types = [EVENT_LOCK_STARTED, EVENT_LOCK_ENDED, EVENT_OPEN_AT_START]
    _channel = CHANNEL_ROOM_LOCK
    _key = "room_lock"


class ReachabilityEvent(HubEvent):
    """A tracker, resident or door contact became unreachable, or reachable again."""

    _attr_event_types = [EVENT_UNREACHABLE, EVENT_REACHABLE]
    _channel = CHANNEL_REACHABILITY
    _key = "reachability"
