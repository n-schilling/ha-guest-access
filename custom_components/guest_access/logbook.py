"""Describe the events of Guest Access on Home Assistant's activity page.

Every event of Guest Access goes to the event bus as `guest_access_activity`
with its details, in the same context in which the event entity then writes
its state. The activity page lists the event entity's state change with the
sentence below as its cause ("Via Anna arrived …"), also in the details of an
entry; without a filter it lists the sentence on its own too. The sentences
follow the language of Home Assistant (German or English).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from homeassistant.components.logbook import LOGBOOK_ENTRY_NAME, LazyEventPartialState
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, EVENT_ACTIVITY, TITLE

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "arrived": "arrived and counts as home{ends}{trackers}",
        "returned": "is back within the grace time, the visit goes on{ends}{trackers}",
        "resumed": "was seen again after a restart, the visit goes on{ends}{trackers}",
        "left_away": "left and no longer counts as home",
        "left_locked": "was locked and no longer counts as home",
        "left_restart": "was not back after a restart and no longer counts as home",
        "left_deleted": "was deleted and no longer counts as home",
        "visit_ended": "Visit over: {start}–{end} ({length}), {reason}{logged}",  # noqa: RUF001
        "ended_away": "the grace time passed",
        "ended_locked": "locked",
        "ended_approval_changed": "approval changed",
        "ended_deleted": "guest deleted",
        "logged": ", in the visit log",
        "time_up": "is past the visit time (end {end}) and still home",
        "approval_expired_home": "no longer has a valid approval ({approval}) and is still home",
        "approval_expired_away": "no longer has a valid approval ({approval})",
        "approval_started_home": "has a valid approval again ({approval}) and counts as home",
        "approval_started_away": "has a valid approval again ({approval})",
        "approval_changed": "has a new approval{by}: {approval}",
        "visit_over": "has no approval any more: the one visit is over",
        "arrived_not_approved": (
            "arrived without a valid approval ({approval}) and does not count as home{trackers}"
        ),
        "guest_added": "was added{by}, approval: {approval}",
        "guest_changed": "was changed{by}: {fields}",
        "guest_deleted": "was deleted{by}",
        "opened": "Door {door} opened while the room is off limits to guests{guests}",
        "closed": "Door {door} closed again{guests}",
        "started": "started, only guests home{guests}; locked: {locked}; free: {free}{open}",
        "open_part": "; free because a door was open: {rooms}",
        "ended_resident_home": "ended, a resident came home",
        "ended_no_guests": "ended, no guest counts any more",
        "open_at_start": "stays free for guests: open when the room lock started ({doors})",
        "unreachable": "cannot be seen by Guest Access ({kind})",
        "reachable": "can be seen by Guest Access again ({kind})",
        "room_lock": "Room lock",
        "ends": ", visit until {end}",
        "unlimited": ", visit without a time limit",
        "trackers": " (seen by {names})",
        "by": " by {name}",
        "guests": " (home: {names})",
        "none": "none",
        "off": "locked",
        "once": "once until {until}",
        "until": "permanent until {until}",
        "permanent": "permanent",
        "windows": ", only {windows}",
        "days": "Mon,Tue,Wed,Thu,Fri,Sat,Sun",
        "minutes": "{minutes} min",
        "hours": "{hours} h {minutes} min",
        "date": "%b %d, %H:%M",
        "tracker": "tracker",
        "resident": "resident",
        "door": "door contact",
        "name": "name",
        "trackers_field": "trackers",
        "rooms": "rooms",
        "all_rooms": "all rooms",
        "visit_minutes": "visit time",
        "grace_minutes": "grace time",
        "log_visits": "visit log",
        "picture": "photo",
        "note": "note",
    },
    "de": {
        "arrived": "ist angekommen und zählt als daheim{ends}{trackers}",
        "returned": "ist innerhalb der Kulanz zurück, der Besuch läuft weiter{ends}{trackers}",
        "resumed": "ist nach dem Neustart wieder erkannt, der Besuch läuft weiter{ends}{trackers}",
        "left_away": "ist gegangen und zählt nicht mehr als daheim",
        "left_locked": "wurde gesperrt und zählt nicht mehr als daheim",
        "left_restart": "war nach dem Neustart nicht mehr da und zählt nicht mehr als daheim",
        "left_deleted": "wurde gelöscht und zählt nicht mehr als daheim",
        "visit_ended": "Besuch beendet: {start}–{end} ({length}), {reason}{logged}",  # noqa: RUF001
        "ended_away": "Kulanzzeit abgelaufen",
        "ended_locked": "gesperrt",
        "ended_approval_changed": "Freigabe geändert",
        "ended_deleted": "Gast gelöscht",
        "logged": ", im Besuchsprotokoll",
        "time_up": "hat die Besuchszeit überschritten (Ende {end}) und ist noch daheim",
        "approval_expired_home": "hat keine gültige Freigabe mehr ({approval}) und ist noch daheim",
        "approval_expired_away": "hat keine gültige Freigabe mehr ({approval})",
        "approval_started_home": "hat wieder eine gültige Freigabe ({approval}) und zählt als daheim",
        "approval_started_away": "hat wieder eine gültige Freigabe ({approval})",
        "approval_changed": "hat eine neue Freigabe{by}: {approval}",
        "visit_over": "hat keine Freigabe mehr: der einmalige Besuch ist vorbei",
        "arrived_not_approved": (
            "ist ohne gültige Freigabe angekommen ({approval}) und zählt nicht als daheim{trackers}"
        ),
        "guest_added": "wurde{by} angelegt, Freigabe: {approval}",
        "guest_changed": "wurde{by} geändert: {fields}",
        "guest_deleted": "wurde{by} gelöscht",
        "opened": "Tür {door} geöffnet, der Raum ist für Gäste gesperrt{guests}",
        "closed": "Tür {door} wieder geschlossen{guests}",
        "started": "hat begonnen, nur Gäste daheim{guests}; gesperrt: {locked}; frei: {free}{open}",
        "open_part": "; frei, weil eine Tür offen war: {rooms}",
        "ended_resident_home": "ist beendet, ein Bewohner ist heimgekommen",
        "ended_no_guests": "ist beendet, kein Gast zählt mehr",
        "open_at_start": "bleibt für Gäste frei: beim Beginn der Raumsperre offen ({doors})",
        "unreachable": "ist für Guest Access nicht erreichbar ({kind})",
        "reachable": "ist für Guest Access wieder erreichbar ({kind})",
        "room_lock": "Raumsperre",
        "ends": ", Besuch bis {end}",
        "unlimited": ", Besuch ohne Zeitlimit",
        "trackers": " (erkannt über {names})",
        "by": " von {name}",
        "guests": " (daheim: {names})",
        "none": "keine",
        "off": "gesperrt",
        "once": "einmalig bis {until}",
        "until": "dauerhaft bis {until}",
        "permanent": "dauerhaft",
        "windows": ", nur {windows}",
        "days": "Mo,Di,Mi,Do,Fr,Sa,So",
        "minutes": "{minutes} min",
        "hours": "{hours} h {minutes} min",
        "date": "%d.%m. %H:%M",
        "tracker": "Tracker",
        "resident": "Bewohner",
        "door": "Türkontakt",
        "name": "Name",
        "trackers_field": "Tracker",
        "rooms": "Räume",
        "all_rooms": "alle Räume",
        "visit_minutes": "Besuchsdauer",
        "grace_minutes": "Kulanzzeit",
        "log_visits": "Besuchsprotokoll",
        "picture": "Foto",
        "note": "Notiz",
    },
}


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[
        [str, str, Callable[[LazyEventPartialState], dict[str, Any]]], None
    ],
) -> None:
    """Describe the events of Guest Access."""

    @callback
    def _describe(event: LazyEventPartialState) -> dict[str, Any]:
        # The whole sentence is the name: the activity page shows the name of the
        # event that caused an entry ("Via …"), not its message
        return {LOGBOOK_ENTRY_NAME: sentence(hass, event.data)}

    async_describe_event(DOMAIN, EVENT_ACTIVITY, _describe)


def describe(hass: HomeAssistant, event: Mapping[str, Any]) -> tuple[str, str]:
    """Who or what an event is about, and what happened, in the language of Home Assistant."""
    return _Text(hass).describe(event)


def sentence(hass: HomeAssistant, event: Mapping[str, Any]) -> str:
    """One sentence: who or what, then what happened; a capital after a colon."""
    name, message = describe(hass, event)
    return f"{name}{': ' if message[:1].isupper() else ' '}{message}"


class _Text:
    """The sentences in one language."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        language = (hass.config.language or "en").split("-")[0]
        self.text = TEXT.get(language, TEXT["en"])

    def t(self, key: str, **values: Any) -> str:
        return self.text[key].format(**values)

    def describe(self, event: Mapping[str, Any]) -> tuple[str, str]:
        kind = str(event.get("type", ""))
        data: dict[str, Any] = event.get("data") or {}
        guest = event.get("guest")
        if guest is not None:
            return str(guest), self._guest(kind, data)
        return self._hub(kind, data)

    # A guest's events: the guest's name, then what happened

    def _guest(self, kind: str, data: dict[str, Any]) -> str:
        if kind in ("arrived", "returned", "resumed"):
            return self.t(kind, ends=self._ends(data), trackers=self._trackers(data))
        if kind == "left":
            return self.t(f"left_{data.get('reason', 'away')}")
        if kind == "visit_ended":
            minutes = int(data.get("minutes", 0))
            return self.t(
                "visit_ended",
                start=self._time(data.get("arrived")),
                end=self._time(data.get("ended")),
                length=self._length(minutes),
                reason=self.t(f"ended_{data.get('reason', 'away')}"),
                logged=self.t("logged") if data.get("logged") else "",
            )
        if kind == "time_up":
            return self.t("time_up", end=self._time(data.get("visit_ends")))
        if kind in ("approval_expired", "approval_started"):
            where = "home" if data.get("counting") else "away"
            return self.t(f"{kind}_{where}", approval=self._approval(data))
        if kind == "approval_changed":
            if data.get("reason") == "visit_over":
                return self.t("visit_over")
            return self.t("approval_changed", approval=self._approval(data), by=self._by(data))
        if kind == "arrived_not_approved":
            return self.t(kind, approval=self._approval(data), trackers=self._trackers(data))
        if kind == "guest_added":
            return self.t(kind, approval=self._approval(data), by=self._by(data))
        if kind == "guest_changed":
            fields = [
                self.t("trackers_field" if field == "trackers" else field)
                for field in data.get("changed", [])
            ]
            return self.t(kind, fields=", ".join(fields), by=self._by(data))
        return self.t("guest_deleted", by=self._by(data)) if kind == "guest_deleted" else kind

    # The hub's events: the room, the room lock or the entity, then what happened

    def _hub(self, kind: str, data: dict[str, Any]) -> tuple[str, str]:
        if kind in ("opened", "closed"):
            return str(data.get("area", "")), self.t(
                kind, door=self._name(str(data.get("door", ""))), guests=self._guests(data)
            )
        if kind == "started":
            rooms = data.get("open_at_start") or []
            return self.t("room_lock"), self.t(
                "started",
                guests=self._guests(data),
                locked=self._list(data.get("locked_rooms")),
                free=self._list(data.get("free_rooms")),
                open=self.t("open_part", rooms=", ".join(rooms)) if rooms else "",
            )
        if kind == "ended":
            return self.t("room_lock"), self.t(f"ended_{data.get('reason', 'no_guests')}")
        if kind == "open_at_start":
            doors = ", ".join(self._name(door) for door in data.get("doors", []))
            return str(data.get("area", "")), self.t(kind, doors=doors)
        if kind in ("unreachable", "reachable"):
            entity_id = str(data.get("entity_id", ""))
            return self._name(entity_id), self.t(
                kind, kind=self.t(str(data.get("kind", "tracker")))
            )
        return TITLE, kind

    # Parts

    def _ends(self, data: dict[str, Any]) -> str:
        if data.get("visit_ends"):
            return self.t("ends", end=self._time(data["visit_ends"]))
        return self.t("unlimited")

    def _by(self, data: dict[str, Any]) -> str:
        return self.t("by", name=data["by"]) if data.get("by") else ""

    def _trackers(self, data: dict[str, Any]) -> str:
        trackers = data.get("trackers") or []
        if not trackers:
            return ""
        return self.t("trackers", names=", ".join(self._name(e) for e in trackers))

    def _guests(self, data: dict[str, Any]) -> str:
        guests = data.get("guests") or []
        return self.t("guests", names=", ".join(guests)) if guests else ""

    def _list(self, items: list[str] | None) -> str:
        return ", ".join(items) if items else self.t("none")

    def _approval(self, data: dict[str, Any]) -> str:
        kind = str(data.get("kind", "off"))
        text = self.t(kind, until=self._time(data.get("until")))
        windows = data.get("windows") or []
        if windows:
            days = self.t("days").split(",")
            parts = [
                f"{','.join(days[day] for day in sorted(window['weekdays']))} "
                f"{str(window['start'])[:5]}–{str(window['end'])[:5]}"  # noqa: RUF001
                for window in windows
            ]
            text += self.t("windows", windows="; ".join(parts))
        return text

    def _time(self, value: Any) -> str:
        """A time of today as HH:MM, of another day with the date in front."""
        if not value:
            return ""
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        local = dt_util.as_local(moment)
        if local.date() == dt_util.now().date():
            return local.strftime("%H:%M")
        return local.strftime(self.text["date"])

    def _length(self, minutes: int) -> str:
        if minutes < 60:
            return self.t("minutes", minutes=minutes)
        return self.t("hours", hours=minutes // 60, minutes=minutes % 60)

    def _name(self, entity_id: str) -> str:
        """The name Home Assistant shows for an entity, or its ID."""
        state = self.hass.states.get(entity_id)
        return state.name if state is not None else entity_id
