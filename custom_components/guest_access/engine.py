"""Runs the rules: watches trackers, residents and doors, keeps the state, raises the events."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
import logging
from pathlib import Path
from typing import Any
import uuid

from homeassistant.components.image_upload import DOMAIN as IMAGE_UPLOAD_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    STATE_HOME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.collection import CHANGE_REMOVED
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import async_get_translations
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    BUILD_FILE,
    CHANNEL_REACHABILITY,
    CHANNEL_ROOM_LOCK,
    CHANNEL_ROOM_VIOLATION,
    DOMAIN,
    EVENT_ACTIVITY,
    EVENT_APPROVAL_CHANGED,
    EVENT_CLOSED,
    EVENT_GUEST_ADDED,
    EVENT_GUEST_CHANGED,
    EVENT_GUEST_DELETED,
    EVENT_LOCK_ENDED,
    EVENT_LOCK_STARTED,
    EVENT_OPEN_AT_START,
    EVENT_OPENED,
    EVENT_REACHABLE,
    EVENT_UNREACHABLE,
    PICTURE_CHECK_INTERVAL,
    PICTURE_UNUSED_KEEP,
    REASON_NO_GUESTS,
    REASON_RESIDENT_HOME,
    SIGNAL_CHANGED,
    STORAGE_KEY,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
    TRACKER_EVENT_TYPES,
)
from .issues import async_update_issues
from .logic import (
    GuestStatus,
    Observed,
    counting_guests,
    delete_guest,
    end_absent_visit,
    evaluate,
    forget_log,
    free_rooms,
    guest_status,
    iso_seconds,
    locked_rooms,
    month_key,
    next_wake,
    only_guests_home,
    prepare_restart,
)
from .model import AccessData, Approval, Guest, Lock, Settings

_LOGGER = logging.getLogger(__name__)

# Guest id (None for an event of the hub), event type, event data, and the
# context the event entity writes its state in: a child of the administrator's
# change or of the state change that caused it, shared with the bus event
type EventListener = Callable[[str | None, str, dict[str, Any], Context | None], None]

SAVE_DELAY = 1
# Events kept for an event entity that is not there yet, per guest or channel
QUEUE_LIMIT = 10
# Fields of a guest whose change raises guest_changed; the approval has its own event
GUEST_FIELDS = (
    "name",
    "trackers",
    "rooms",
    "all_rooms",
    "visit_minutes",
    "grace_minutes",
    "log_visits",
    "picture",
    "note",
)


class GuestStore(Store[dict[str, Any]]):
    """The store, with the migration from the minor version before."""

    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        if old_major_version == 1 and old_minor_version < 2:
            # A lockable room had one door contact
            for room in old_data.get("settings", {}).get("rooms", []):
                if "doors" not in room and "door" in room:
                    room["doors"] = [room.pop("door")]
        return old_data


class GuestEngine:
    """The guests, their state and the room lock of one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the engine; async_start loads and starts it."""
        self.hass = hass
        self.entry = entry
        self.data = AccessData()
        self._store = GuestStore(
            hass, STORAGE_VERSION, STORAGE_KEY, minor_version=STORAGE_MINOR_VERSION
        )
        self._listeners: list[CALLBACK_TYPE] = []
        # Per guest id, or per channel of a hub event entity
        self._event_listeners: dict[str, list[EventListener]] = {}
        self._queued: dict[str, list[tuple[str, dict[str, Any], Context | None]]] = {}
        # For the events of every guest; raised before the first listener, they wait
        self._guest_event_listeners: list[EventListener] = []
        self._queued_guest_events: list[tuple[str, str, dict[str, Any], Context | None]] = []
        self._unsub_states: CALLBACK_TYPE | None = None
        self._unsub_wake: CALLBACK_TYPE | None = None
        self._unsub_other: list[CALLBACK_TYPE] = []
        self._issues_active = False
        # Home Assistant has started: the entities of other integrations are there
        self._started = False
        # What the last evaluation observed
        self._observed: Observed | None = None
        # Door contact: its last real state, on or off
        self._doors: dict[str, str] = {}
        # The state change being handled: the parent of the events it causes
        self._trigger: Context | None = None
        # Doors of locked rooms that opened in this lock and are not closed yet: (area, door)
        self._violations: set[tuple[str, str]] = set()
        # Shown on the page: the version and the commit it was deployed from
        self.about: dict[str, str | None] = {"version": None, "commit": None}
        # Entity names in the language of Home Assistant, for the IDs of new entities
        self._entity_names: dict[str, str] = {}
        # Photos of the integration deleted elsewhere in this run: a page opened
        # before may still send one, which then just means no photo
        self.gone_pictures: set[str] = set()

    # Life cycle

    async def async_start(self) -> None:
        """Load the stored state, carry visits over the restart and evaluate once.

        The evaluation comes before the entities are added, so they start with the
        right state: on a reload a guest who is home never shows as gone. Events
        raised now wait for their entity.
        """
        if (stored := await self._store.async_load()) is not None:
            self.data = AccessData.from_dict(stored)
        if self._reconcile_pictures():
            self._save()
        self._entity_names = await async_get_translations(
            self.hass, self.hass.config.language, "entity", {DOMAIN}
        )
        integration = await async_get_integration(self.hass, DOMAIN)
        commit = await self.hass.async_add_executor_job(_read_commit)
        self.about = {"version": str(integration.version), "commit": commit}
        prepare_restart(self.data, dt_util.utcnow())
        self._evaluate()

    @callback
    def async_begin(self) -> None:
        """Start watching and evaluating, once the entities are there to raise events.

        Repairs are checked only once Home Assistant has started, when every
        integration had the chance to create its entities.
        """
        self._watch()
        self._evaluate()

        @callback
        def _registry_changed(_event: Event[Any]) -> None:
            self._check_issues()

        @callback
        def _started(_hass: HomeAssistant) -> None:
            self._issues_active = True
            self._started = True
            self._check_issues()
            # What is unreachable shows from now on
            self._evaluate()

        @callback
        def _device_changed(event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
            # A device name given in Home Assistant is the name dashboards show
            if event.data["action"] != "update" or "name_by_user" not in event.data["changes"]:
                return
            device = dr.async_get(self.hass).async_get(event.data["device_id"])
            if device is not None and any(ident[0] == DOMAIN for ident in device.identifiers):
                self._notify()

        async def _image_changed(change_type: str, item_id: str, _item: Any) -> None:
            if change_type == CHANGE_REMOVED:
                self._picture_gone(item_id)

        self._unsub_other.extend(
            [
                self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _registry_changed),
                self.hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, _registry_changed),
                self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _device_changed),
                self.hass.data[IMAGE_UPLOAD_DOMAIN].async_add_listener(_image_changed),
                async_track_time_interval(
                    self.hass,
                    self._collect_pictures,
                    PICTURE_CHECK_INTERVAL,
                    cancel_on_shutdown=True,
                ),
                async_at_started(self.hass, _started),
            ]
        )
        self._collect_pictures()

    def _check_issues(self) -> None:
        if self._issues_active:
            async_update_issues(self.hass, self.data)

    async def async_stop(self) -> None:
        """Stop watching and save the state, so the next start reads it."""
        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None
        if self._unsub_wake is not None:
            self._unsub_wake()
            self._unsub_wake = None
        while self._unsub_other:
            self._unsub_other.pop()()
        self._issues_active = False
        await self._store.async_save(self.data.as_dict())

    # Listeners

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call the listener after every change; returns the function that removes it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def async_add_event_listener(self, listener: EventListener, key: str) -> CALLBACK_TYPE:
        """Call the listener for the events of a guest, or of a hub channel.

        Events raised before the first listener of their guest or channel was
        there, as for entities still being added, reach it now.
        """
        self._event_listeners.setdefault(key, []).append(listener)
        guest_id = None if key.startswith("hub:") else key
        for event_type, data, context in self._queued.pop(key, []):
            listener(guest_id, event_type, data, context)

        def _remove() -> None:
            self._event_listeners[key].remove(listener)

        return _remove

    @callback
    def async_add_guest_event_listener(self, listener: EventListener) -> CALLBACK_TYPE:
        """Call the listener for the events of every guest.

        Events raised before the first listener was there, as by the evaluation
        at the start, reach it now.
        """
        self._guest_event_listeners.append(listener)
        queued, self._queued_guest_events = self._queued_guest_events, []
        for guest_id, event_type, data, context in queued:
            listener(guest_id, event_type, data, context)
        return lambda: self._guest_event_listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()
        async_dispatcher_send(self.hass, SIGNAL_CHANGED)

    def _raise(
        self,
        guest_id: str,
        event_type: str,
        data: dict[str, Any],
        context: Context | None = None,
    ) -> None:
        """Raise a guest's event, on the guest's entity and on "Guest activity"."""
        guest = self.data.guests.get(guest_id)
        if guest is not None and event_type in TRACKER_EVENT_TYPES:
            data = {
                **data,
                "trackers": [t for t in guest.trackers if self._is(t, STATE_HOME)],
            }
        context = self._fire(
            event_type,
            data,
            context,
            guest=None if guest is None else self.display_name(guest),
            guest_id=guest_id,
        )
        if not self._guest_event_listeners:
            self._queued_guest_events.append((guest_id, event_type, data, context))
            del self._queued_guest_events[:-QUEUE_LIMIT]
        for listener in list(self._guest_event_listeners):
            listener(guest_id, event_type, data, context)
        self._deliver(guest_id, guest_id, event_type, data, context)

    def _raise_hub(self, channel: str, event_type: str, data: dict[str, Any]) -> None:
        """Raise an event of a hub entity: room violation, room lock, reachability."""
        context = self._fire(event_type, data, None, channel=channel.removeprefix("hub:"))
        self._deliver(channel, None, event_type, data, context)

    def _fire(
        self, event_type: str, data: dict[str, Any], context: Context | None, **about: Any
    ) -> Context:
        """Put the event on the bus with its details, in a context of its own.

        The context is a child of the administrator's change or of the state
        change that caused the event. The event entity writes its state in the
        same context, so the activity page shows the bus event's sentence as the
        cause. The context carries no user: the page would show the user instead
        of the sentence, which names the administrator itself.
        """
        parent = context or self._trigger
        child = Context(parent_id=None if parent is None else parent.id)
        self.hass.bus.async_fire(
            EVENT_ACTIVITY, {"type": event_type, **about, "data": data}, context=child
        )
        return child

    def _deliver(
        self,
        key: str,
        guest_id: str | None,
        event_type: str,
        data: dict[str, Any],
        context: Context | None,
    ) -> None:
        listeners = self._event_listeners.get(key)
        if not listeners:
            queue = self._queued.setdefault(key, [])
            queue.append((event_type, data, context))
            del queue[:-QUEUE_LIMIT]
            return
        for listener in list(listeners):
            listener(guest_id, event_type, data, context)

    # Observation

    def _is(self, entity_id: str, state: str) -> bool:
        current = self.hass.states.get(entity_id)
        return current is not None and current.state == state

    def observe(self) -> Observed:
        """What Home Assistant reports right now; unknown and unavailable never count."""
        settings = self.data.settings
        return Observed(
            home={
                guest.id: any(self._is(tracker, STATE_HOME) for tracker in guest.trackers)
                for guest in self.data.guests.values()
            },
            residents_home=any(self._is(person, STATE_HOME) for person in settings.residents),
            open_doors=frozenset(
                room.area_id
                for room in settings.rooms
                if any(self._is(door, STATE_ON) for door in room.doors)
            ),
            unreachable=frozenset(self.unreachable()),
            unseen=frozenset(
                guest.id
                for guest in self.data.guests.values()
                if not any(self._reports(tracker) for tracker in guest.trackers)
            ),
        )

    def _reports(self, entity_id: str) -> bool:
        """Whether the entity has a real state: there, not unknown and not unavailable."""
        current = self.hass.states.get(entity_id)
        return current is not None and current.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    def _watched(self) -> set[str]:
        """The trackers, residents and door contacts that are configured now."""
        settings = self.data.settings
        entities = {tracker for guest in self.data.guests.values() for tracker in guest.trackers}
        entities.update(settings.residents)
        entities.update(door for room in settings.rooms for door in room.doors)
        return entities

    def _unreachable(self, entity_id: str) -> bool:
        """Unavailable or without a state: Guest Access cannot see what it reports."""
        current = self.hass.states.get(entity_id)
        return current is None or current.state == STATE_UNAVAILABLE

    def unreachable(self) -> list[str]:
        """The configured entities Guest Access cannot see right now, sorted.

        None while Home Assistant starts: the entities of other integrations are
        not there yet, which is no problem to report.
        """
        if not self._started:
            return []
        return sorted(e for e in self._watched() if self._unreachable(e))

    def _watch(self) -> None:
        """Follow the trackers, the residents and the doors that are configured now."""
        if self._unsub_states is not None:
            self._unsub_states()
        settings = self.data.settings
        entities = self._watched()
        doors = {door for room in settings.rooms for door in room.doors}
        for door in doors:
            if (current := self.hass.states.get(door)) is not None:
                self._remember_door(door, current.state)
        self._unsub_states = async_track_state_change_event(
            self.hass, sorted(entities), self._state_changed
        )

    def _remember_door(self, entity_id: str, state: str) -> None:
        """Keep the last real state of a door; unavailable and unknown keep the one before."""
        if state in (STATE_ON, STATE_OFF):
            self._doors[entity_id] = state

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        new, old = event.data["new_state"], event.data["old_state"]
        if new is not None and old is not None and new.state == old.state:
            # Only attributes changed, as with a tracker's position: nothing to decide
            return
        self._trigger = event.context
        try:
            self._check_door(event)
            self._evaluate(quiet=True)
        finally:
            self._trigger = None
        if new is None or old is None:
            # An entity appeared or went away: a repair may open or close. Other
            # state changes cannot change what is missing.
            self._check_issues()

    def _check_door(self, event: Event[EventStateChangedData]) -> None:
        """Raise a room violation when a door of a locked room opens, and when it closes.

        Any door of the room counts; a door between two locked rooms raises one
        violation for each. `closed` follows an `opened` of the same lock only.
        """
        new = event.data["new_state"]
        entity_id = event.data["entity_id"]
        if new is None:
            return
        # An opening is closed to open against the last known real state, so a
        # door opened while its contact was unavailable counts once it reports,
        # and a contact that returns to the same open door does not
        was = self._doors.get(entity_id)
        self._remember_door(entity_id, new.state)
        if new.state == STATE_OFF and was == STATE_ON:
            for area_id, door in sorted(self._violations):
                if door == entity_id:
                    self._violations.discard((area_id, door))
                    self._raise_hub(
                        CHANNEL_ROOM_VIOLATION, EVENT_CLOSED, self._door_data(area_id, door)
                    )
            return
        if new.state != STATE_ON or was != STATE_OFF:
            return
        locked = locked_rooms(self.data)
        for room in self.data.settings.rooms:
            if entity_id not in room.doors or room.area_id not in locked:
                continue
            self._violations.add((room.area_id, entity_id))
            self._raise_hub(
                CHANNEL_ROOM_VIOLATION, EVENT_OPENED, self._door_data(room.area_id, entity_id)
            )

    def _door_data(self, area_id: str, door: str) -> dict[str, Any]:
        return {
            "area_id": area_id,
            "area": self.area_name(area_id),
            "door": door,
            "guests": [self.display_name(guest) for guest in counting_guests(self.data)],
        }

    # Evaluation

    @callback
    def _evaluate(self, _now: datetime | None = None, *, quiet: bool = False) -> None:
        """Apply the rules; quiet: tell the entities and the page only about a change.

        A state change of a tracker, resident or door is quiet: most of them, a
        tracker moving between zones say, change nothing that is shown.
        """
        now = dt_util.utcnow()
        before = self.data.as_dict()
        lock_before = self.data.lock
        observed = self.observe()
        raised = evaluate(self.data, observed, now)
        self._schedule(now)
        changed = self.data.as_dict() != before
        if changed:
            self._save()
        if changed or not quiet or observed != self._observed:
            self._notify()
        unreachable_before = frozenset() if self._observed is None else self._observed.unreachable
        self._observed = observed
        for item in raised:
            self._raise(item.guest_id, item.event_type, item.data)
        self._raise_lock(lock_before, observed)
        self._raise_reachability(unreachable_before, observed.unreachable)

    def _raise_lock(self, before: Lock, observed: Observed) -> None:
        """Raise when the room lock starts or ends."""
        lock = self.data.lock
        if lock.active and not before.active:
            self._raise_hub(
                CHANNEL_ROOM_LOCK,
                EVENT_LOCK_STARTED,
                {
                    "guests": [self.display_name(guest) for guest in counting_guests(self.data)],
                    "locked_rooms": sorted(self.area_name(a) for a in locked_rooms(self.data)),
                    "free_rooms": sorted(self.area_name(a) for a in free_rooms(self.data)),
                    "open_at_start": sorted(self.area_name(a) for a in lock.exempt),
                },
            )
            for area_id in sorted(lock.exempt):
                self._raise_open_at_start(area_id)
        elif before.active and not lock.active:
            self._violations.clear()
            self._raise_hub(
                CHANNEL_ROOM_LOCK,
                EVENT_LOCK_ENDED,
                {"reason": REASON_RESIDENT_HOME if observed.residents_home else REASON_NO_GUESTS},
            )

    def _raise_open_at_start(self, area_id: str) -> None:
        """A room stays free for this lock: one of its doors was open when it started."""
        room = next(room for room in self.data.settings.rooms if room.area_id == area_id)
        self._raise_hub(
            CHANNEL_ROOM_LOCK,
            EVENT_OPEN_AT_START,
            {
                "area_id": area_id,
                "area": self.area_name(area_id),
                "doors": [door for door in room.doors if self._is(door, STATE_ON)],
            },
        )

    def _raise_reachability(self, before: frozenset[str], now: frozenset[str]) -> None:
        """Raise for every tracker, resident or door contact that went or came back."""
        for entity_id, event_type in sorted(
            [(e, EVENT_UNREACHABLE) for e in now - before]
            + [(e, EVENT_REACHABLE) for e in before - now]
        ):
            self._raise_hub(
                CHANNEL_REACHABILITY,
                event_type,
                {"entity_id": entity_id, "kind": self._kind(entity_id)},
            )

    def _kind(self, entity_id: str) -> str:
        """What a watched entity is to Guest Access: tracker, resident or door."""
        if entity_id in self.data.settings.residents:
            return "resident"
        if any(entity_id in room.doors for room in self.data.settings.rooms):
            return "door"
        return "tracker"

    def _schedule(self, now: datetime) -> None:
        if self._unsub_wake is not None:
            self._unsub_wake()
            self._unsub_wake = None
        # The month's hours start again at the first of the month
        wakes = [_next_month(now)]
        if (wake := next_wake(self.data, now)) is not None:
            wakes.append(wake)
        self._unsub_wake = async_track_point_in_utc_time(self.hass, self._wake, min(wakes))

    @callback
    def _wake(self, now: datetime) -> None:
        self._unsub_wake = None
        self._evaluate()

    def _save(self) -> None:
        self._store.async_delay_save(self.data.as_dict, SAVE_DELAY)

    # What the entities and the page read

    def entity_name(self, platform: str, key: str) -> str:
        """The name of an entity in the language of Home Assistant, or its key."""
        return self._entity_names.get(f"component.{DOMAIN}.entity.{platform}.{key}.name", key)

    def guest(self, guest_id: str) -> Guest | None:
        """A guest, or None when there is no such guest."""
        return self.data.guests.get(guest_id)

    def status(self, guest_id: str) -> GuestStatus:
        """The status of a guest."""
        guest = self.data.guests[guest_id]
        home = any(self._is(tracker, STATE_HOME) for tracker in guest.trackers)
        return guest_status(
            self.data.guests[guest_id], self.data.presence_of(guest_id), home, dt_util.utcnow()
        )

    @property
    def only_guests_home(self) -> bool:
        """Whether guests count and no resident is home."""
        return only_guests_home(self.data, self.observe())

    def area_name(self, area_id: str) -> str:
        """The name of an area, or its id when the area is gone."""
        area = ar.async_get(self.hass).async_get_area(area_id)
        return area_id if area is None else area.name

    def display_name(self, guest: Guest) -> str:
        """The name to show for a guest: a device name given in Home Assistant wins."""
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, guest.id), self.entry.entry_id
        )
        return device.name_by_user if device is not None and device.name_by_user else guest.name

    def summary(self) -> dict[str, Any]:
        """Who counts and which rooms are free or locked, by name; the guests to show."""
        return {
            "guests": [self.display_name(guest) for guest in counting_guests(self.data)],
            "free_rooms": sorted(self.area_name(area) for area in free_rooms(self.data)),
            "locked_rooms": sorted(self.area_name(area) for area in locked_rooms(self.data)),
            "guest_list": self.guest_list(),
        }

    def guest_list(self) -> list[dict[str, Any]]:
        """Every guest except inactive ones, by name, for a dashboard to show as it is.

        Each entry has the guest's name (as the device is named), the status, the
        status sensor to show the status in the user's language, and the end of the
        visit while the guest counts with time left or time up.
        """
        entities = er.async_get(self.hass)
        shown = []
        for guest in self.data.guests.values():
            status = self.status(guest.id)
            if status is GuestStatus.INACTIVE:
                continue
            presence = self.data.presence_of(guest.id)
            ends = (
                presence.visit_ends
                if presence.counting and status in (GuestStatus.COUNTING, GuestStatus.TIME_UP)
                else None
            )
            shown.append(
                {
                    "name": self.display_name(guest),
                    "picture": guest.picture_url,
                    "status": status.value,
                    "status_entity": entities.async_get_entity_id(
                        Platform.SENSOR, DOMAIN, f"{guest.id}_status"
                    ),
                    "visit_ends": iso_seconds(ends),
                }
            )
        return sorted(shown, key=lambda item: item["name"])

    def snapshot(self) -> dict[str, Any]:
        """Everything the page shows."""
        now = dt_util.utcnow()
        observed = self.observe()
        entities = er.async_get(self.hass)
        guests = []
        for guest in self.data.guests.values():
            presence = self.data.presence_of(guest.id)
            guests.append(
                {
                    **guest.as_dict(),
                    "activity_entity": entities.async_get_entity_id(
                        Platform.EVENT, DOMAIN, f"{guest.id}_activity"
                    ),
                    "state": {
                        **presence.as_dict(),
                        "home": observed.home.get(guest.id, False),
                        "approval_valid": guest.approval.valid(now),
                        "status": guest_status(
                            guest, presence, observed.home.get(guest.id, False), now
                        ).value,
                    },
                }
            )
        # The hub's event entities, for the page's link to Home Assistant's activity
        # page; "Guest activity" has the events of every guest, so theirs would repeat them
        activity = [
            entity_id
            for key in ("guest_activity", "room_violation", "room_lock", "reachability")
            if (
                entity_id := entities.async_get_entity_id(
                    Platform.EVENT, DOMAIN, f"{self.entry.entry_id}_{key}"
                )
            )
            is not None
        ]
        return {
            "about": self.about,
            "activity_entities": activity,
            "settings": self.data.settings.as_dict(),
            "guests": sorted(guests, key=lambda guest: str(guest["name"]).casefold()),
            "lock": {
                **self.data.lock.as_dict(),
                "only_guests_home": only_guests_home(self.data, observed),
                "free_rooms": sorted(free_rooms(self.data)),
                "locked_rooms": sorted(locked_rooms(self.data)),
            },
        }

    def visit_log(self, guest_id: str) -> dict[str, Any]:
        """A guest's visit log: single visits, newest first, and the monthly totals."""
        visits = sorted(
            (visit for visit in self.data.visits if visit.guest_id == guest_id),
            key=lambda visit: visit.start,
            reverse=True,
        )
        return {
            "visits": [
                {"start": visit.start.isoformat(), "minutes": visit.minutes} for visit in visits
            ],
            "months": {
                month: total.as_dict()
                for month, total in sorted(self.data.months.get(guest_id, {}).items())
            },
            "this_month": month_key(dt_util.utcnow()),
        }

    # Changes by administrators

    def new_guest_id(self) -> str:
        """An id for a new guest."""
        return uuid.uuid4().hex

    @callback
    def async_save_guest(
        self, guest: Guest, context: Context | None = None, by: str | None = None
    ) -> None:
        """Add or change a guest; context and name of the administrator go with the event."""
        old = self.data.guests.get(guest.id)
        self.data.guests[guest.id] = guest
        presence = self.data.presence_of(guest.id)
        raised = []
        if (
            old is not None
            and old.visit_minutes != guest.visit_minutes
            and presence.arrived is not None
        ):
            # A new time per visit counts from the arrival, also for a visit that
            # goes on after the grace time or a restart
            presence.visit_ends = None if guest.visit is None else presence.arrived + guest.visit
            presence.time_up = False
        if old is not None and old.approval != guest.approval:
            # A new approval starts afresh, also the grace time of a once approval.
            # An expiry already raised for this visit is not raised again; a valid
            # approval clears it in the evaluation. A guest away within the grace
            # time has left: that visit ends where it did.
            raised = end_absent_visit(self.data, old, presence)
        if old is not None and old.name != guest.name:
            self._rename_device(guest)
        if old is not None and old.log_visits and not guest.log_visits:
            # No log means none at all: the one kept so far goes
            forget_log(self.data, guest.id)
        if old is not None and old.picture not in (None, guest.picture):
            self._delete_picture(old.picture)
        if old is None or old.approval != guest.approval:
            # A change by an administrator is no change by time: no approval_started
            # or approval_expired for it (an expiry while counting excepted)
            presence.approval_valid = guest.approval.valid(dt_util.utcnow())
        # First the change, then what follows from it (arrived, left); a new
        # guest's event waits until its entity is there
        if old is None:
            self._raise(
                guest.id, EVENT_GUEST_ADDED, {**guest.approval.as_dict(), "by": by}, context
            )
        else:
            changed = [
                field for field in GUEST_FIELDS if old.as_dict()[field] != guest.as_dict()[field]
            ]
            if changed:
                self._raise(guest.id, EVENT_GUEST_CHANGED, {"changed": changed, "by": by}, context)
            if old.approval != guest.approval:
                self._raise(
                    guest.id,
                    EVENT_APPROVAL_CHANGED,
                    {**guest.approval.as_dict(), "reason": "changed", "by": by},
                    context,
                )
        for item in raised:
            self._raise(item.guest_id, item.event_type, item.data)
        self._watch()
        self._evaluate()
        # The evaluation saves only what it changes itself, not this change
        self._save()
        self._check_issues()

    @callback
    def async_lock_guest(
        self, guest_id: str, context: Context | None = None, by: str | None = None
    ) -> None:
        """Take a guest's approval away; the guest no longer counts."""
        guest = self.data.guests[guest_id]
        self.async_save_guest(replace(guest, approval=Approval()), context, by)

    @callback
    def async_delete_guest(
        self, guest_id: str, context: Context | None = None, by: str | None = None
    ) -> None:
        """Remove a guest with the device and its entities.

        The events come first, while the guest and its entity are still there: a
        guest who counts leaves, a visit ends, then `guest_deleted`.
        """
        guest = self.data.guests[guest_id]
        for item in delete_guest(self.data, guest, dt_util.utcnow()):
            self._raise(item.guest_id, item.event_type, item.data)
        self._raise(guest_id, EVENT_GUEST_DELETED, {"by": by}, context)
        del self.data.guests[guest_id]
        if guest.picture is not None:
            self._delete_picture(guest.picture)
        self.data.presence.pop(guest_id, None)
        self._queued.pop(guest_id, None)
        forget_log(self.data, guest_id)
        registry = dr.async_get(self.hass)
        if (
            device := registry.async_get_device_by_identifier(
                (DOMAIN, guest_id), self.entry.entry_id
            )
        ) is not None:
            registry.async_remove_device(device.id)
        self._watch()
        self._evaluate()
        self._save()
        self._check_issues()

    # Photos: images uploaded through the integration's own upload, and only those

    def has_picture(self, image_id: str) -> bool:
        """Whether this is one of the integration's photos and Home Assistant still has it."""
        return (
            image_id in self.data.pictures and image_id in self.hass.data[IMAGE_UPLOAD_DOMAIN].data
        )

    def _reconcile_pictures(self) -> bool:
        """Forget photos Home Assistant no longer has, deleted while nobody listened.

        A guest keeps a photo only while it is one of the integration's own
        and still there. Returns whether anything changed.
        """
        images = self.hass.data[IMAGE_UPLOAD_DOMAIN].data
        changed = False
        for image_id in [image_id for image_id in self.data.pictures if image_id not in images]:
            del self.data.pictures[image_id]
            changed = True
        for guest in list(self.data.guests.values()):
            if guest.picture is not None and guest.picture not in self.data.pictures:
                self.data.guests[guest.id] = replace(guest, picture=None)
                changed = True
        return changed

    @callback
    def async_add_picture(self, image_id: str) -> None:
        """Note an image uploaded on the page as one of the integration's photos."""
        self.data.pictures[image_id] = dt_util.utcnow()
        self._save()

    @callback
    def _delete_picture(self, image_id: str) -> None:
        """Delete one of the integration's photos that no guest uses any more."""
        if any(guest.picture == image_id for guest in self.data.guests.values()):
            return
        if self.data.pictures.pop(image_id, None) is None:
            # Not uploaded through Guest Access: someone else's image, never deleted here
            return
        self._save()
        images = self.hass.data[IMAGE_UPLOAD_DOMAIN]
        if image_id in images.data:
            # Not bound to the entry, so a reload right after does not cancel it
            self.hass.async_create_task(
                images.async_delete_item(image_id), f"{DOMAIN} delete picture"
            )

    @callback
    def _collect_pictures(self, _now: datetime | None = None) -> None:
        """Delete photos uploaded on the page but never saved with a guest."""
        now = dt_util.utcnow()
        for image_id, uploaded in list(self.data.pictures.items()):
            if now - uploaded > PICTURE_UNUSED_KEEP:
                self._delete_picture(image_id)

    @callback
    def _picture_gone(self, image_id: str) -> None:
        """An image was deleted elsewhere: a guest who showed it has no photo any more."""
        if self.data.pictures.pop(image_id, None) is None:
            return
        self.gone_pictures.add(image_id)
        for guest in list(self.data.guests.values()):
            if guest.picture == image_id:
                self.data.guests[guest.id] = replace(guest, picture=None)
        self._save()
        self._notify()

    @callback
    def async_save_settings(self, settings: Settings) -> None:
        """Change the residents and the lockable rooms."""
        before = {room.area_id for room in self.data.settings.rooms}
        self.data.settings = settings
        configured = {room.area_id for room in settings.rooms}
        lock = self.data.lock
        if lock.active:
            # A room that becomes lockable during the lock is treated like one at its
            # start: free for this lock when one of its doors is open now
            opened = {
                room.area_id
                for room in settings.rooms
                if room.area_id not in before
                and any(self._is(door, STATE_ON) for door in room.doors)
            }
            self.data.lock = replace(lock, exempt=(lock.exempt | opened) & configured)
            for area_id in sorted(opened - lock.exempt):
                self._raise_open_at_start(area_id)
        for guest in list(self.data.guests.values()):
            if not set(guest.rooms) <= configured:
                # A room that is no longer lockable leaves the guests' rooms
                kept = tuple(area for area in guest.rooms if area in configured)
                self.data.guests[guest.id] = replace(guest, rooms=kept)
        self._watch()
        self._evaluate()
        self._save()
        self._check_issues()

    @callback
    def async_delete_visits(self, guest_id: str) -> None:
        """Delete a guest's visit log."""
        forget_log(self.data, guest_id)
        self._save()
        self._notify()

    def _rename_device(self, guest: Guest) -> None:
        registry = dr.async_get(self.hass)
        if (
            device := registry.async_get_device_by_identifier(
                (DOMAIN, guest.id), self.entry.entry_id
            )
        ) is not None:
            registry.async_update_device(device.id, name=guest.name)


def _next_month(now: datetime) -> datetime:
    """The start of the next local month, in UTC."""
    local = dt_util.as_local(now)
    year, month = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
    return dt_util.as_utc(
        local.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0)
    )


def _read_commit() -> str | None:
    """The commit the integration was deployed from, written by the deploy script."""
    try:
        return (Path(__file__).parent / BUILD_FILE).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None
