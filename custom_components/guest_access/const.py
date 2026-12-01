"""Constants of Guest Access."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "guest_access"
TITLE: Final = "Guest Access"

STORAGE_KEY: Final = DOMAIN
STORAGE_VERSION: Final = 1
# 2: a lockable room has several door contacts (`doors`), before one (`door`)
STORAGE_MINOR_VERSION: Final = 2

# Defaults and limits; the values themselves are settings of the entry or of a guest
# A return within the grace time continues the visit
DEFAULT_GRACE_MINUTES: Final = 15
MAX_GRACE_MINUTES: Final = 240
# Time per visit, None is unlimited
DEFAULT_VISIT_MINUTES: Final = 60
MAX_VISIT_MINUTES: Final = 24 * 60
# After a restart a guest who counted before keeps the visit when a tracker
# reports home within this time; otherwise the guest has left
DEFAULT_RESUME_MINUTES: Final = 10
MAX_RESUME_MINUTES: Final = 60
# Visit log: grid, how long single visits and monthly totals are kept
DEFAULT_LOG_GRID_MINUTES: Final = 15
MAX_LOG_GRID_MINUTES: Final = 60
DEFAULT_LOG_KEEP_DAYS: Final = 90
MAX_LOG_KEEP_DAYS: Final = 3650
DEFAULT_LOG_KEEP_MONTHS: Final = 13
MAX_LOG_KEEP_MONTHS: Final = 120
# A guest's name: shown on the page, as device name and in attributes
MAX_NAME_LENGTH: Final = 100
# A guest's note, for administrators on the page only
MAX_NOTE_LENGTH: Final = 2000
# A guest's photo is an image uploaded to Home Assistant, served in this size
PICTURE_SIZE: Final = "512x512"
# A photo uploaded on the page but not saved with a guest is deleted after this
# time; long enough for a form left open, checked every PICTURE_CHECK_INTERVAL
PICTURE_UNUSED_KEEP: Final = timedelta(hours=24)
PICTURE_CHECK_INTERVAL: Final = timedelta(hours=1)
# A photo is stored at most this wide and high
PICTURE_MAX_EDGE: Final = 1024
# Larger images are refused before they are decoded; any phone photo is smaller
PICTURE_MAX_PIXELS: Final = 40_000_000
# Written by scripts/deploy.sh: the commit the deployed files come from
BUILD_FILE: Final = "BUILD"

# Every event of Guest Access also goes to the event bus with its details, in the
# context of the event entity's state; logbook.py describes it on the activity page
EVENT_ACTIVITY: Final = "guest_access_activity"
# Events whose data name the guest's trackers that are home
TRACKER_EVENT_TYPES: Final = frozenset({"arrived", "returned", "resumed", "arrived_not_approved"})

# Event types of a guest's event entity
EVENT_ARRIVED: Final = "arrived"
# Back within the grace time: the same visit goes on
EVENT_RETURNED: Final = "returned"
# Back after a restart within the resume time: the same visit goes on
EVENT_RESUMED: Final = "resumed"
EVENT_LEFT: Final = "left"
# A visit is over for good: away past the grace time, locked or deleted
EVENT_VISIT_ENDED: Final = "visit_ended"
EVENT_TIME_UP: Final = "time_up"
# The approval stopped letting the guest count by time: its end, a time window
EVENT_APPROVAL_EXPIRED: Final = "approval_expired"
# The approval lets the guest count again by time: a time window opened
EVENT_APPROVAL_STARTED: Final = "approval_started"
EVENT_APPROVAL_CHANGED: Final = "approval_changed"
# A tracker came home while the approval does not let the guest count
EVENT_ARRIVED_NOT_APPROVED: Final = "arrived_not_approved"
EVENT_GUEST_ADDED: Final = "guest_added"
# Changed by an administrator, apart from the approval
EVENT_GUEST_CHANGED: Final = "guest_changed"
EVENT_GUEST_DELETED: Final = "guest_deleted"
GUEST_EVENT_TYPES: Final = [
    EVENT_ARRIVED,
    EVENT_RETURNED,
    EVENT_RESUMED,
    EVENT_LEFT,
    EVENT_VISIT_ENDED,
    EVENT_TIME_UP,
    EVENT_APPROVAL_EXPIRED,
    EVENT_APPROVAL_STARTED,
    EVENT_APPROVAL_CHANGED,
    EVENT_ARRIVED_NOT_APPROVED,
    EVENT_GUEST_ADDED,
    EVENT_GUEST_CHANGED,
    EVENT_GUEST_DELETED,
]
# Why a guest left, or a visit ended
REASON_AWAY: Final = "away"
REASON_LOCKED: Final = "locked"
REASON_RESTART: Final = "restart"
REASON_DELETED: Final = "deleted"
REASON_APPROVAL_CHANGED: Final = "approval_changed"

# Hub event entities: each has its own channel, so events raised before the
# entity is there wait for it
CHANNEL_ROOM_VIOLATION: Final = "hub:room_violation"
CHANNEL_ROOM_LOCK: Final = "hub:room_lock"
CHANNEL_REACHABILITY: Final = "hub:reachability"
# Event types of the room violation entity
EVENT_OPENED: Final = "opened"
EVENT_CLOSED: Final = "closed"
# Event types of the room lock entity
EVENT_LOCK_STARTED: Final = "started"
EVENT_LOCK_ENDED: Final = "ended"
EVENT_OPEN_AT_START: Final = "open_at_start"
REASON_RESIDENT_HOME: Final = "resident_home"
REASON_NO_GUESTS: Final = "no_guests"
# Event types of the reachability entity
EVENT_UNREACHABLE: Final = "unreachable"
EVENT_REACHABLE: Final = "reachable"

# The page in the sidebar, for administrators
FRONTEND_URL_BASE: Final = "/guest_access_static"
PANEL_FILENAME: Final = "guest-access-panel.js"
# The dashboard card, for every user
CARD_FILENAME: Final = "guest-access-card.js"
PANEL_URL_PATH: Final = "guest-access"
PANEL_ELEMENT: Final = "guest-access-panel"
PANEL_ICON: Final = "mdi:account-key"

# WebSocket commands
WS_SUBSCRIBE: Final = f"{DOMAIN}/subscribe"
WS_SAVE_GUEST: Final = f"{DOMAIN}/save_guest"
WS_DELETE_GUEST: Final = f"{DOMAIN}/delete_guest"
WS_DELETE_VISITS: Final = f"{DOMAIN}/delete_visits"
WS_VISIT_LOG: Final = f"{DOMAIN}/visit_log"
WS_LOCK_GUEST: Final = f"{DOMAIN}/lock_guest"
WS_SAVE_SETTINGS: Final = f"{DOMAIN}/save_settings"
# Sent after every change, for the page
SIGNAL_CHANGED: Final = f"{DOMAIN}_changed"
