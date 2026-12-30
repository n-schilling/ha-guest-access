# Guest Access

[![Marketplace: default](https://img.shields.io/badge/Marketplace-default-41BDF5.svg)](#installation)

A Home Assistant integration to manage guests without making them persons in Home Assistant. Each guest has a profile: any number of trackers, an approval with a validity and optional time windows, the rooms the guest may enter, the time per visit and, if wanted, a visit log. Guest Access tells Home Assistant which guests count as home, whether only guests are home and what happens to each guest; your automations decide what follows, from greeting a guest with light to an alarm system that treats approved guests like residents.

Why not simply add a guest as a user or person in Home Assistant? A person simply follows its trackers, with no approval, no end and no time of day, and every automation that looks at persons treats the guest as a resident. A user account on top gives the guest a login to your Home Assistant. Guest Access keeps guests apart from residents: a guest gets no login, counts only while an approval allows it, and loses it at its end or with one tap on the page. Home Assistant can tell "someone is home" from "only guests are home", knows which rooms each guest may enter and how long a visit lasts, and none of this needs a template or a helper.

Guests are managed on a page in the sidebar, for administrators only. No entity can change an approval. A dashboard card shows every user who is visiting, or welcomes the guests themselves.

What it is for, for example:

- the cleaner counts as home on Tuesdays from 9 to 12, and a visit log keeps the hours;
- grandparents have a permanent approval, a friend one for this weekend only;
- a dashboard shows who is visiting, with photo and since when, next to the residents;
- lights greet a guest, and the TV stays off while only guests are home;
- an alarm system treats approved guests like residents, and a door to a room that is off limits raises an event.

## Screenshots

The guests with their state and approval, made up for these pictures:

<img src="docs/screenshots/guests.png" alt="List of guests: two count as home, one is locked, two are away" width="700">

A guest's approval: once until, permanent until or permanent, the grace time and two weekly time windows:

<img src="docs/screenshots/guest.png" alt="A guest's approval: kind, grace time and two weekly time windows" width="700">

The visit log of a guest, on a 15-minute grid, with monthly totals and a CSV export:

<img src="docs/screenshots/visit-log.png" alt="Visit log: running visit, totals of this and last month, single visits" width="700">

The setup: the lockable rooms, each an area with its door contacts, and the timings with the save button shown while a value is changed:

<img src="docs/screenshots/rooms.png" alt="Lockable rooms: three areas, each with its door contacts and a button to add another" width="700">

<img src="docs/screenshots/settings.png" alt="Timings: resume time, grid of the visit log, how long visits and totals are kept" width="700">

The dashboard card for every user, here while only guests are home (more of it under [Card](#card)):

<img src="docs/screenshots/card-rooms.png" alt="The card: only guests home, two guests with status and visit end, the room lock with one room locked, one open and one free" width="500">

The list at phone width in dark mode:

<img src="docs/screenshots/phone-dark.png" alt="List of guests at phone width in dark mode" width="300">

## Design

### Overview

```mermaid
flowchart LR
    admin(["Administrator"]) -->|"page, admin only"| ws["WebSocket commands"]
    subgraph ha["Home Assistant"]
        trackers["device_tracker<br/>of any integration"]
        persons["person<br/>residents"]
        doors["binary_sensor<br/>door contacts"]
        areas["areas<br/>lockable rooms"]
    end
    subgraph ga["Guest Access"]
        ws --> engine["Engine<br/>rules, deadlines, room lock"]
        store[("Store<br/>profiles and runtime state")] <--> engine
    end
    trackers --> engine
    persons --> engine
    doors --> engine
    areas --> engine
    engine --> entities["Entities<br/>per guest and summary"]
    engine --> repairs["Repair issues"]
    entities --> automations["Your automations"]
    automations --> comfort["Light, media, climate"]
    automations --> notify["Notifications"]
    automations --> security["Alarm system, room lock"]
```

Guest Access reads trackers, residents and door contacts and decides; everything to the right of the entities is up to your automations, not part of the integration. Nothing is polled: Guest Access follows the state changes of these entities and wakes at its own deadlines (visit end, end of an approval, a time window opening or closing, the grace time), so its entities change the moment something happens.

### Guests

A guest is a profile with:

| Field | Meaning |
|---|---|
| Name | up to 100 characters; shown on the page and in events |
| Trackers | one or more `device_tracker` entities of any integration (a Bluetooth beacon, a phone on Wi-Fi); the guest is home when one of them is `home`; `unknown` and `unavailable` never count |
| Approval | `off`, `once until <datetime>`, `permanent until <datetime>`, `permanent` |
| Time windows | optional for permanent approvals (with or without an end): any number of windows, each weekdays and a time range; the approval applies within any of them, e.g. Mon–Fri 08:00–18:00 and Sat 10:00–14:00 |
| Grace time | how long all trackers may be away and the visit still goes on when one returns; for a once approval also when it ends (default 15 min) |
| Rooms | the lockable rooms (see Room lock) the guest may enter on top of the unlockable ones, or everything |
| Time per visit | 1 to 1440 minutes (default 60) or unlimited, counted from the arrival that starts the visit |
| Visit log | off by default; see Visit log |
| Photo | optional, uploaded on the page into Home Assistant's images like a person's picture; shown by the guest's counts and status entities and in `guest_list`, so dashboards show the guest as they show a person |
| Note | optional, up to 2000 characters, for administrators: shown on the page only, in no entity |

### When a guest counts

A guest counts while all of these hold:

1. the approval is not `off` and its end, if any, has not passed,
2. the time window, if any, contains the current time,
3. one of the guest's trackers is `home`.

When no tracker is home any more, the guest stops counting at once (`left`). A return within the grace time continues the same visit: its end stays, and `returned` is raised instead of `arrived`. A return later is a new visit with a new end. Once the grace time has passed, or the guest is locked or deleted, the visit is over for good and `visit_ended` says when it began and ended; so does any change of the approval while the guest is away, the visit ending when the guest left.

Guest Access raises an event for every change it notices rather than too few; an automation picks the ones it needs by type and data.

A tracker that comes home while the approval does not let the guest count (off, ended, outside its time windows) makes the guest `not_approved` and raises `arrived_not_approved`, once per arrival.

A `once` approval is one visit: when no tracker of the guest has been home for the grace time, the approval switches to `off`. A guest who returns later needs a new approval.

The status sensor of a guest follows these rules:

```mermaid
stateDiagram-v2
    [*] --> away
    away --> counting: tracker home, approval valid
    away --> not_approved: tracker home, approval not valid
    not_approved --> counting: approval becomes valid
    counting --> time_up: visit time over
    counting --> approval_expired: end passed or window closed
    time_up --> approval_expired: end passed or window closed
    counting --> away: all trackers away (left)
    time_up --> away: all trackers away (left)
    approval_expired --> away: all trackers away (left)
    counting --> not_approved: locked on the page
    time_up --> not_approved: locked on the page
    approval_expired --> not_approved: locked on the page
    not_approved --> inactive: all trackers away
    away --> inactive: approval locked or ended
    inactive --> away: approved again
    inactive --> not_approved: tracker home
    counting --> resuming: Home Assistant restarts
    resuming --> counting: tracker home within the resume time
    resuming --> away: no tracker home in the resume time
```

`away` is an approved guest who is not home, including the grace time: the guest does not count, but a return within it continues the visit. `inactive` is a guest without an approval (locked, or its end has passed) who is not home. A visit with a `once` approval, step by step:

```mermaid
sequenceDiagram
    actor Admin
    participant T as Trackers
    participant GA as Guest Access
    participant A as Automations
    Admin->>GA: approval once until Sunday 18:00
    GA-->>A: approval_changed (reason changed, by Admin)
    T->>GA: phone home
    GA-->>A: arrived, counts on, visit ends at +60 min
    T->>GA: phone away (taking out the rubbish)
    GA-->>A: left, counts off
    T->>GA: phone home again after 5 min
    Note over GA: within the grace time:<br/>same visit, same end
    GA-->>A: returned, counts on
    Note over GA: visit time over while home
    GA-->>A: time_up, guest keeps counting
    T->>GA: phone away
    GA-->>A: left, counts off
    Note over GA: grace time over
    GA-->>A: visit_ended (reason away)
    GA-->>A: approval_changed (reason visit_over), approval off
```

### Several guests

If only guests are home, their rooms add up, because an opened door cannot be told apart by guest: the free rooms are the union of the rooms of all guests who count. Time is per guest.

### Expiry while the guest is home

When the visit time of a guest runs out, or the approval ends (its end passes or its time window closes) while the guest is home, the guest keeps counting until they leave or are locked, and the guest's event entity fires `time_up` or `approval_expired`.

An approval that ends or begins by time raises its event whether the guest is home or not: `approval_expired` when its end passes or a time window closes, `approval_started` when a time window opens. The data say with `counting` whether the guest counts at that moment. A change by an administrator raises `approval_changed` instead; `approval_expired` follows only when it gives a guest who counts an approval that does not apply now.

### Room lock

Rooms are set once on the page: each lockable room is a Home Assistant area with the contacts of its doors (`binary_sensor`), so names follow the area registry. A room with several doors, as a walk-through room or a basement room with a second entrance, gets all of them, and any of them opening counts; a door between two lockable rooms belongs to both and raises a violation for each that is locked. A room that stops being lockable is removed from every guest. The lock starts when guests count and no resident is home, given as a list of `person` entities on the page. A room is locked while its doors are closed, and an opening is a change to open from the last known real state closed (a door opened while its contact was unavailable counts once the contact reports; a contact that returns to a door already open before does not); guests waiting to resume after a restart keep their rooms free unless they were locked; a room with a door open when the lock starts stays free for that visit. The lock ends when a resident comes home or no guest counts any more. The event entity "Room lock" fires `started` and `ended` (with the reason), and `open_at_start` for each room that stays free because a door was open; "Room violation" fires `closed` when a door that raised `opened` closes again during the same lock. Each lockable room has a sensor "<room> locked" that tells whether it is locked and, with its attribute `reason`, why or why not.

```mermaid
flowchart TD
    change["tracker, resident or door changes"] --> counts{"a guest counts?<br/>a guest resuming after a restart<br/>keeps a running lock"}
    counts -->|no| off["no lock"]
    counts -->|yes| resident{"a resident<br/>home?"}
    resident -->|yes| off
    resident -->|no| start["lock active<br/>doors open now stay free"]
    start --> door{"a door opens<br/>closed to open"}
    door --> free{"room free?<br/>open at lock start, or in the rooms<br/>of a guest who counts or resumes"}
    free -->|yes| nothing["nothing happens"]
    free -->|no| violation["Room violation: opened<br/>area, door, guests"]
```

### What Home Assistant gets

Each guest is a device with its entities.

| Kind | Entity | Purpose |
|---|---|---|
| Per guest | `binary_sensor` "<guest> counts" (presence), with the guest's photo as its picture | automations, the guest's state on dashboards |
| Per guest | `binary_sensor` "<guest> approved" (on while the approval lets the guest count, home or not: not `off`, its end not passed, within its time windows) | what should work only while a guest is welcome: a door code, the guest Wi-Fi |
| Per guest | `sensor` "<guest> status" (enum: `counting`, `time_up`, `approval_expired`, `not_approved`, `resuming`, `away`, `inactive`), with the guest's photo as its picture | dashboards show it as it is, no template; `inactive` (no approval and not home) lets them leave such guests out |
| Per guest | `sensor` "<guest> visit ends" (timestamp; unknown while the guest does not count or the time is unlimited) | dashboards, time triggers |
| Per guest | `sensor` "<guest> approval ends" (timestamp: the end of a once or permanent-until approval; unknown without an end) | a reminder before an approval runs out |
| Per guest | `sensor` "<guest> hours this month" and "<guest> hours last month" (hours of the finished visits of that month from the visit log; unknown without a log; disabled by default, see Privacy) | the hours on a dashboard; last month's to settle them at the start of a month |
| Per guest | `event` "<guest> activity": coming and going (`arrived`, `returned`, `resumed`, `left`, `visit_ended`), expiries (`time_up`, `approval_expired`, `approval_started`), `arrived_not_approved` (a tracker came home while the approval does not let the guest count) and the changes of administrators (`approval_changed`, `guest_added`, `guest_changed`, `guest_deleted`, each with `by`: the administrator; the logbook names that user too); the data per type are under Interface | push and log stay in automations |
| All guests | `event` "Guest activity": the events of every guest in one entity, with the same types and data plus `guest` (name) and `guest_id` | one trigger for all guests, also for those added later |
| Only guests | `binary_sensor` "Only guests home" (on while guests count and no resident is home) | anything that should behave differently when guests are alone |
| Summary | `binary_sensor` "Guests home" (presence) with attributes: guests who count, free rooms, locked rooms, and `guest_list` (every guest but inactive ones, by name: `name`, `picture`, `status`, `status_entity`, `visit_ends` while the guest counts with time left or time up) | the one entity automations read to treat guests as home; `guest_list` lets a dashboard list the guests without searching the entity registry |
| Summary | `sensor` "Number of guests home" (how many guests count) | conditions and dashboards that need the number, without a template |
| Summary | `sensor` "Guests home since" (timestamp: the earliest arrival of the guests who count; unknown while none counts; a restart or a return within the grace time does not move it) | dashboards showing since when guests are home |
| Room lock | `event` "Room violation" with the types `opened` and `closed`, carrying the area, the door and the guests who count | push, log and image series stay in automations |
| Room lock | `event` "Room lock" with the types `started`, `ended` and `open_at_start` | log when the lock starts and ends, a warning for a room the lock leaves free |
| Room lock | `binary_sensor` "<room> locked" per lockable room (on while the room is locked), named after the area, with the attributes `area_id` and `reason` (`locked`, `no_lock`, `guest_may_enter`, `open_at_start`) | a lock on the room's door, a light beside it, a dashboard; `open_at_start` tells that a room stayed free because a door was open |
| Summary | `binary_sensor` "Unreachable" (problem: on while a tracker, resident or door contact is unavailable or has no state), with the attribute `entities` | a warning that the room lock cannot see a door, or that a guest or resident would not be seen coming home |
| Summary | `event` "Reachability" with the types `unreachable` and `reachable`, one per tracker, resident or door contact | a message naming the entity that went or came back |

A guest's entities get the IDs `guest_<name>_<entity name>` when the guest is added, in the language of Home Assistant, so a guest's entities stand together; renaming a guest keeps the IDs.

The integration only provides state and triggers; it notifies nobody and switches nothing. Every reaction (turning on lights on arrival, keeping the TV off while only guests are home, an alarm system that counts approved guests as home) is an automation that uses state triggers on these entities. No template is needed for that.

No entity changes an approval: Home Assistant cannot limit an entity to administrators, so approvals are changed only on the page.

### Visit log

For guests whose hours matter (a cleaner, a babysitter) Guest Access can keep a visit log, not a surveillance record. It is off by default and switched on per guest; switched off, the log kept so far is deleted. Each finished visit is logged with its date, start and length, both on a grid (default 15 minutes) counted from local midnight; a return within the grace time is the same visit, while a change of the approval ends a visit whose guest is away. Rooms, doors, places and overruns are not logged. Single visits are kept for 90 days and monthly totals (visits, hours) for 13 months by default. The log shows only on the page, with a CSV export and a delete button; the sensors "<guest> hours this month" and "<guest> hours last month" carry the hours of the finished visits of those months.

### Settings

On the page, area "Setup", pages Residents, Rooms and Timings:

| Setting | Default | Meaning |
|---|---|---|
| Residents | none | `person` entities; the room lock applies while none of them is home |
| Lockable rooms | none | areas, each with one or more door contacts |
| Resume time | 10 min (1–60) | after a restart, how long a guest who counted may take to be seen again and continue the visit |
| Grid of the visit log | 15 min (1–60) | start and length of a logged visit are rounded to it |
| Keep single visits | 90 days (1–3650) | then a visit is deleted, its monthly total stays |
| Keep monthly totals | 13 months (1–120) | then the total is deleted; "<guest> hours last month" needs at least 2 |

### Privacy

Guest Access stores only the profiles with their notes, the visit in progress, for guests with a visit log the rounded visits, and which images in Home Assistant are guests' photos. It writes nothing about guests to the Home Assistant log.

- The recorder keeps the bus event `guest_access_activity` with its details (names, rooms, administrator) for the activity page, as long as it keeps events. To leave it out, exclude it: `recorder: exclude: event_types: [guest_access_activity]`; the activity page then shows the entries without their sentence.
- The names, rooms, guest list, administrator and changed fields in the attributes of "Guests home", the room violation, the room lock, "Guest activity" (there also the guest) and the guests' events, and the entities of "Unreachable", are not recorded in the history.
- A guest's photo is stored and served by Home Assistant like the picture of a person: every user sees it on dashboards, and Home Assistant hands it out without a login to whoever knows its address, which contains a random ID. Because of that Guest Access stores a photo without its metadata (where and when it was taken, the device), at most 1024 pixels wide and high and without its file name. Guest Access deletes only the photos uploaded through it: a replaced or removed photo, the photo of a deleted guest, an upload never saved with a guest (after a day) and all of them when the integration is removed; an image of a person or an area is never taken as a guest's photo nor deleted. The photo's address is not recorded in the history. Leave the photo out if that is too much.
- A guest's note stays on the page; it is in no entity, attribute, history or diagnostics, only in the store (and so in backups).
- The sensors "<guest> hours this month" and "<guest> hours last month" are disabled when they are created: every user can read an entity, while the visit log is meant for administrators. Enable them where you need the hours.
- Home Assistant still records the state of each guest's entities (counts, status, events) to the minute for as long as your recorder keeps history. If the history should not hold more than the visit log, exclude the guests' entities from the recorder, for example:

  ```yaml
  recorder:
    exclude:
      entity_globs:
        - binary_sensor.guest_*_counts
        - binary_sensor.guest_*_approved
        - sensor.guest_*_status
        - sensor.guest_*_visit_ends
        - sensor.guest_*_approval_ends
        - event.guest_*_activity
  ```

  The endings follow the language of Home Assistant (in German `_zahlt`, `_freigegeben`, `_status`, `_besuchsende`, `_freigabe_endet`, `_aktivitat`). The summary entities (`guest_access_*`) stay recorded, for automations or dashboards that use their history. Exclude the trackers of guests too if their integration records more than home or away, for example a room.

### Diagnostics

**Settings → Devices & services → Guest Access → ⋮ → Download diagnostics** gives the version, the settings, whether the room lock runs and which rooms stay free because a door was open at its start, every guest with status, approval, rooms and visit state, whether it has a photo and a note (not what they show or say), the state of each tracker, resident and door, and the open repair kinds. Names, entity IDs and areas are replaced by placeholders (Guest 1, Room 1), a zone a tracker or resident is in by `zone`, times by minutes from now and the visit log by its size, so the file can be attached to an issue as it is.

### Repairs

Once Home Assistant has started, Guest Access opens a repair issue for every tracker, resident or door contact that is neither registered nor has a state, and for every lockable room whose area is gone; doors and areas as errors, because the room lock cannot see them. An issue closes by itself when the entity or area is back or no longer used. An entity that is still there but `unavailable`, as a door contact with an empty battery, is no repair: "Unreachable" is on for as long as it lasts.

### Page

A sidebar page for administrators only, in the language of the user's profile (English or German), built in Home Assistant's own frame with two areas as tabs in the header (at the bottom on a phone):

| Area | Page | Address | Content |
|---|---|---|---|
| Guests | Guests | `/guest-access/guests/list` | the guests with photo and state, a "lock" button that sets the approval to `off` after asking, "Add guest", and the room lock in one line |
| | a guest | `…/guests/list?key=<guest>` (new: `?key=new`), view `&view=details\|approval\|rooms\|log` | a subpage with back arrow and the guest's name; views Guest (name, trackers, photo and note), Approval (kind, end, grace time, time windows), Rooms and time, Visit log |
| Setup | Overview | `/guest-access/setup/overview` | the steps (residents, lockable rooms, guests) with their state, "Continue" to the first open one, and the version |
| | Residents, Rooms, Timings | `/guest-access/setup/residents`, `…/rooms`, `…/timings` | the settings |

Settings are rows with their explanation behind an (i); one save button shows at the bottom right while something differs from what is saved, on a guest as on the setup pages. Numbers follow the number format of the profile, and a number field takes a point or a comma. An error reads one line by its kind, Home Assistant's message behind the (i). Opened without an address the page shows the guests, or the setup overview while nothing is set up.

At the end of the header: when the page last got its data ("As of 14:52:40", hidden at phone width), a refresh button that fetches the data again without reloading the page, a button to Home Assistant's activity page (logbook) for the last seven days, filtered to the events of Guest Access (on a guest's page to that guest's), and a button to Home Assistant's page of the integration. Non-administrators get no page.

### Card

The integration brings a dashboard card, "Guest Access" in the card picker (`custom:guest-access-card`). It is for every user: it reads entities only, changes nothing and shows neither notes, visit logs, time windows nor trackers. It has two views:

| View | For | Shows |
|---|---|---|
| Overview (`mode: overview`) | residents | the overall state (nobody visiting, guests home, only guests home), the guests who count with photo and visit end, their status, the room lock with each room locked, free or open, and on request the unreachable sensors and how many guests have no approval |
| Welcome (`mode: guest`) | the guests, on a wall display | a welcome by name, the visit end with the time left, the rooms that are open and the rooms to keep closed |

The card is as high as what it shows. Given fewer rows in a sections view, it shows what fits, in this order: first the overall state with the guests' names and the earliest visit end (one row), then each guest with the visit end, then the status, the rooms and the optional lines; the welcome leaves out the rooms first, then the second lines. Where the one row is narrow as well, its second line keeps the visit end and drops the number of guests. `size` sets a size instead: `small`, `medium` or `large`.

The overview in one row, three rows and six rows:

<img src="docs/screenshots/card.png" alt="The card in one row with the guests' names and the earliest visit end, in three rows with each guest, in six rows with status and room lock" width="500">

The welcome, while only guests are home:

<img src="docs/screenshots/card-guest.png" alt="The card as a welcome: the guests by name, the visit end, rooms that are open and rooms to keep closed" width="500">

Every part can be switched on or off, in the card's editor or in YAML. The card's texts follow the language of the user's profile (English or German); the defaults below are the English ones:

| Option | Default | Meaning |
|---|---|---|
| `mode` | `overview` | `overview` or `guest` |
| `title` | "Guests" | the heading of the overview |
| `size` | `auto` | `auto`, `small`, `medium` or `large` |
| `show_summary`, `show_guests`, `show_visit_end`, `show_status`, `show_rooms` | on | the parts of the overview |
| `show_unreachable`, `show_unapproved` | off | a line while a sensor is unreachable; the number of guests without an approval |
| `show_visit`, `show_guest_rooms` | on | the parts of the welcome |
| `greeting_text` | "Good to have you here." | the line under the welcome; empty leaves it out |
| `other_rooms_text` | "all other rooms" | named with the rooms that are open, because Guest Access knows only the lockable rooms; empty leaves it out |
| `time_up_text` | "Your visit time is up." | shown instead of the visit end once the time is up |

A guest whose tracker is home without an approval is no guest who is visiting: the card leaves it out, as it does a guest who is away. To show the welcome only while guests are alone, give the card a visibility condition on "Only guests home".

### State

Profiles and the runtime state (approval, last time a tracker was home, deadlines, lock) live in the integration's store, photos in Home Assistant's images, so a restart neither loses nor extends anything. After a restart a guest counts again only once a tracker reports `home`; when that happens within the resume time, the visit goes on with its end and without a new `arrived`, otherwise the guest has left.

## Examples

Guests count as home wherever "someone home" matters, without a template: put "Guests home" next to the residents, for example in a group.

```yaml
group:
  anyone_home:
    name: Anyone home
    entities:
      - person.sam
      - person.robin
      - binary_sensor.guest_access_guests_home
```

A notification when a guest's time is up while the guest is still there, cleared once the guest has left or got more time:

```yaml
automation:
  - alias: Guest time up
    triggers:
      - trigger: state
        entity_id: sensor.guest_anna_status
        to:
          - time_up
          - counting
          - not_approved
          - away
          - inactive
      - trigger: homeassistant
        event: start
    actions:
      - choose:
          - conditions:
              - condition: state
                entity_id: sensor.guest_anna_status
                state: time_up
            sequence:
              - action: notify.mobile_app_sams_phone
                data:
                  message: "Anna's visit time is up."
                  data:
                    tag: guest-anna-time-up
          - conditions:
              - condition: state
                entity_id: sensor.guest_anna_status
                state:
                  - counting
                  - not_approved
                  - away
                  - inactive
            sequence:
              - action: notify.mobile_app_sams_phone
                data:
                  message: clear_notification
                  data:
                    tag: guest-anna-time-up
```

A light for whichever guest arrives, also for guests added later:

```yaml
automation:
  - alias: Light when a guest arrives
    triggers:
      - trigger: event.received
        target:
          entity_id: event.guest_access_guest_activity
        options:
          event_type: [arrived]
    actions:
      - action: light.turn_on
        target:
          entity_id: light.hallway
      - action: notify.mobile_app_sams_phone
        data:
          message: "{{ trigger.to_state.attributes.guest }} has arrived."
          data:
            # The next arrival of this guest replaces the message
            tag: "guest-arrived-{{ trigger.to_state.attributes.guest_id }}"
```

A door code that works only while the cleaner is welcome, home or not yet (and the same with `"off"` and `switch.turn_off` to take it away):

```yaml
automation:
  - alias: Door code of the cleaner on
    triggers:
      - trigger: state
        entity_id: binary_sensor.guest_cleaner_approved
        to: "on"
    actions:
      - action: switch.turn_on
        target:
          entity_id: switch.front_door_code_cleaner
```

Keep the TV off while only guests are home:

```yaml
automation:
  - alias: TV off while only guests are home
    triggers:
      - trigger: state
        entity_id: binary_sensor.guest_access_only_guests_home
        to: "on"
    actions:
      - action: switch.turn_off
        target:
          entity_id: switch.tv_plug
```

A room violation, with the room and the guests who count, cleared once the door is closed or the room lock ends:

```yaml
automation:
  - alias: Guest opened a locked room
    mode: queued
    triggers:
      - trigger: event.received
        target:
          entity_id: event.guest_access_room_violation
        options:
          event_type: [opened]
        id: opened
      - trigger: state
        entity_id: &doors
          - binary_sensor.study_door
          - binary_sensor.bedroom_door
        to: "off"
      # The room lock ends
      - trigger: state
        entity_id: binary_sensor.guest_access_only_guests_home
        from: "on"
        to: "off"
        id: lock_ended
      - trigger: homeassistant
        event: start
    actions:
      - choose:
          - conditions:
              - condition: trigger
                id: opened
            sequence:
              - action: notify.mobile_app_sams_phone
                data:
                  message: >-
                    {{ trigger.to_state.attributes.guests | join(', ') }} opened
                    {{ trigger.to_state.attributes.area }}.
                  data:
                    tag: "{{ trigger.to_state.attributes.door }}"
        default:
          - repeat:
              for_each: *doors
              sequence:
                - if: "{{ trigger.id == 'lock_ended' or is_state(repeat.item, 'off') }}"
                  then:
                    - action: notify.mobile_app_sams_phone
                      data:
                        message: clear_notification
                        data:
                          tag: "{{ repeat.item }}"
```

## Known limitations

- A tracker with a valid approval is a key: wherever Guest Access counts guests as residents, for example in an alarm system, carrying the tracker is enough. A Bluetooth beacon can be imitated with its address. Keep approvals as narrow as possible (an end, time windows) and lock a lost tracker at once.
- Guest Access knows trackers, not people: a guest who stays while the tracker leaves no longer counts, and neither does a guest whose tracker loses reception; a return within the grace time continues the visit.
- After a restart, guests count again only once a tracker reports home.
- Rooms are locked by their door contacts only: a room without a door contact cannot be locked, a door without a contact is not seen, and windows are not watched. A door contact that is unavailable is not seen either; "Unreachable" says so.
- Only administrators see the page and change approvals; Home Assistant cannot limit entities or actions to administrators, so there is no entity or action for it.

## Troubleshooting

- **A guest does not count:** the status sensor says why: `not_approved` (approval off, ended or outside its time windows), `away` (no tracker home; `unknown` and `unavailable` never count), `resuming` (waiting for a tracker after a restart).
- **"Unreachable" is on:** its attribute `entities` names the trackers, residents or door contacts that are unavailable; a door contact with an empty battery is the usual cause. Until it is back the room lock does not see that door.
- **A repair issue names a tracker, resident, door or area:** it was removed or renamed; choose the new one on the page.
- **The page is missing:** it is shown to administrators only, after the integration is set up.
- **Saving says "no photo uploaded through Guest Access":** the photo was chosen more than a day ago without saving, or deleted meanwhile; choose it again.
- **Something else:** download the diagnostics (see Diagnostics) and attach them to an issue; they contain no names, entities or areas.

## Interface

Automations, dashboards and scripts build on what this section lists. From 1.0.0 on it changes only with a new major version: a later minor version may add entities, attributes, event types, event data, status values or optional command parameters, but renames, removals and changed meanings wait for the next major version and are listed in the changelog. Before 1.0.0 it may still change between minor versions. `tests/test_contract.py` pins all of it.

Times are ISO 8601 with offset, to the second. Guest names in attributes and event data are the name of the guest's device, so a name given to the device in Home Assistant wins over the name on the page.

### Entities

IDs as created in English; Home Assistant takes the entity name in its own language for new IDs (in German `binary_sensor.guest_anna_zahlt`). Renaming keeps an ID. The unique IDs do not change: `<entry>` is the config entry, `<guest>` the guest's ID (32 hex digits, also the device identifier `(guest_access, <guest>)`).

| Entity ID | Unique ID | State |
|---|---|---|
| `binary_sensor.guest_access_guests_home` | `<entry>_guests_home` | `on` while any guest counts |
| `binary_sensor.guest_access_only_guests_home` | `<entry>_only_guests_home` | `on` while guests count and no resident is home |
| `sensor.guest_access_guests_home_since` | `<entry>_guests_home_since` | earliest arrival of the guests who count, else unknown |
| `sensor.guest_access_number_of_guests_home` | `<entry>_guests_count` | number of guests who count |
| `event.guest_access_guest_activity` | `<entry>_guest_activity` | event types below, for every guest |
| `event.guest_access_room_violation` | `<entry>_room_violation` | event types `opened`, `closed` |
| `event.guest_access_room_lock` | `<entry>_room_lock` | event types `started`, `ended`, `open_at_start` |
| `event.guest_access_reachability` | `<entry>_reachability` | event types `unreachable`, `reachable` |
| `binary_sensor.guest_access_<room>_locked` | `<entry>_room_locked_<area ID>` | `on` while the room is locked; attributes `area_id` and `reason`: `locked`, `no_lock` (no room lock right now), `guest_may_enter` (in the rooms of a guest who counts or resumes), `open_at_start` (a door was open when the lock started); one per lockable room, removed when the room stops being lockable |
| `binary_sensor.guest_access_unreachable` | `<entry>_unreachable` | `on` while a tracker, resident or door contact is `unavailable` or has no state, once Home Assistant has started; attribute `entities`: their entity IDs, sorted |
| `binary_sensor.guest_<name>_counts` | `<guest>_counts` | `on` while the guest counts; `entity_picture`: the guest's photo |
| `binary_sensor.guest_<name>_approved` | `<guest>_approved` | `on` while the approval lets the guest count, home or not |
| `sensor.guest_<name>_status` | `<guest>_status` | `counting`, `time_up`, `approval_expired`, `not_approved`, `resuming`, `away`, `inactive`; `entity_picture`: the guest's photo |
| `sensor.guest_<name>_visit_ends` | `<guest>_visit_ends` | end of the visit while the guest counts with a time per visit, else unknown |
| `sensor.guest_<name>_approval_ends` | `<guest>_approval_ends` | end of the approval, unknown without an end |
| `sensor.guest_<name>_hours_this_month` | `<guest>_month_hours` | hours of the finished visits this month; unknown without a visit log; disabled by default |
| `sensor.guest_<name>_hours_last_month` | `<guest>_last_month_hours` | hours of the visits last month; unknown without a visit log or while monthly totals are kept for one month only; disabled by default |
| `event.guest_<name>_activity` | `<guest>_activity` | event types below |

### Events

| Entity | Event type | Data |
|---|---|---|
| guest | `arrived` | `visit_ends`: end of the visit, `null` when unlimited; `trackers`: the guest's trackers that are home |
| guest | `returned` | `visit_ends`, `trackers`: back within the grace time, the same visit goes on with its end |
| guest | `resumed` | `visit_ends`, `trackers`: back after a restart within the resume time, the same visit goes on with its end; also after a reload of the integration |
| guest | `left` | `reason`: `away` (no tracker home any more), `locked` (by an administrator, also while the guest is home), `restart` (not back after a restart; the guest left at the latest at the start) or `deleted` |
| guest | `visit_ended` | the visit is over for good: `arrived`, `ended` (when the guest left or was locked), `minutes` (to the minute), `reason`: `away` (the grace time passed), `locked`, `approval_changed` (changed while the guest was away within the grace time) or `deleted`; `logged`: whether it went into the visit log |
| guest | `time_up` | `visit_ends` |
| guest | `approval_expired` | `kind`, `until`, `windows`: the approval that no longer applies; `counting`: whether the guest counts (home) at that moment. Raised when its end passes or a time window closes, home or away, and when an administrator gives a guest who counts an approval that does not apply now |
| guest | `approval_started` | `kind`, `until`, `windows`, `counting`: a time window opened, home or away |
| guest | `approval_changed` | `kind`, `until`, `windows`: the new approval; `reason`: `changed` (by an administrator) or `visit_over` (a once approval after its visit); `by`: name of the administrator, `null` for `visit_over` |
| guest | `arrived_not_approved` | `kind`, `until`, `windows`: the approval that does not let the guest count; `trackers`: those that are home; raised when a tracker comes home, once per arrival: not when a guest who is home is locked, and not again after a restart or a tracker that dropped out |
| guest | `guest_added` | `kind`, `until`, `windows`: the approval the guest starts with; `by` |
| guest | `guest_changed` | `changed`: the fields changed apart from the approval, a list of `name`, `trackers`, `rooms`, `all_rooms`, `visit_minutes`, `grace_minutes`, `log_visits`, `picture`, `note` (only that the note changed, never its text); `by` |
| guest | `guest_deleted` | `by`; raised last, after `left` and `visit_ended` of a visit the deletion ends, while the guest's entity is still there. Its entity goes with the guest, so "Guest activity" is the trigger for it |
| guest activity | every type of a guest | the data of that type, and `guest`: name of the guest, `guest_id`: the guest's ID |
| room violation | `opened` | `area_id`, `area` (name), `door` (entity ID of the door that opened), `guests`: names of the guests who count |
| room violation | `closed` | the same, when that door closes again during the same lock |
| room lock | `started` | `guests`, `locked_rooms`, `free_rooms`, `open_at_start`: names |
| room lock | `ended` | `reason`: `resident_home` or `no_guests` |
| room lock | `open_at_start` | `area_id`, `area`, `doors`: the doors that are open; one per room that stays free for this lock, also for a room made lockable while the lock runs |
| reachability | `unreachable`, `reachable` | `entity_id`, `kind`: `tracker`, `resident` or `door`; raised once Home Assistant has started, and again after a restart for what is unreachable then |

An administrator's change raises `approval_changed`, `guest_changed` or both first, then what follows from it (`left`, `visit_ended`, `arrived`). `kind` is `off`, `once`, `until` or `permanent`; `until` a time or `null`; `windows` a list of `{"weekdays": [0–6, Monday 0], "start": "HH:MM", "end": "HH:MM"}` in local time, an end before the start reaching past midnight. `by` names the administrator of a change; the event's context descends from the change but carries no user (see Activity page).

### Attributes of "Guests home"

| Attribute | Value |
|---|---|
| `guests` | names of the guests who count |
| `free_rooms`, `locked_rooms` | names of the lockable rooms that are free or locked right now |
| `guest_list` | every guest but inactive ones, sorted by name: `name`, `picture` (address of the photo or `null`), `status` (as the status sensor), `status_entity` (its entity ID), `visit_ends` (while the guest counts with time left or time up, else `null`) |

### WebSocket commands

For administrators only; the page uses them, and so can a script with an administrator's token.

| Command | Parameters |
|---|---|
| `guest_access/subscribe` | none; sends the page's data now and after every change. Its content serves the page and is not part of this interface |
| `guest_access/save_guest` | `guest_id` (to change a guest, left out for a new one), `name`, `trackers`, `approval` (`kind`, `until`, `windows`), `rooms`, `all_rooms`, `visit_minutes` (1–1440 or `null`), `grace_minutes` (1–240), `log_visits`, `picture` (ID from the photo upload below, or `null` to remove it), `note`; left out, `picture` and `note` keep their value; returns `guest_id` |
| `guest_access/lock_guest` | `guest_id`; sets the approval to `off` |
| `guest_access/delete_guest` | `guest_id`; removes the guest with its device and visit log |
| `guest_access/delete_visits` | `guest_id`; deletes the guest's visit log |
| `guest_access/visit_log` | `guest_id`; returns the guest's visit log: `visits` (newest first, each with `start` and `minutes`), `months` (per local month `YYYY-MM`: `visits`, `minutes`) and `this_month` (the current local month) |
| `guest_access/save_settings` | `residents`, `rooms` (`area_id`, `doors`: one or more entity IDs), optionally `resume_minutes` (1–60), `log_grid_minutes` (1–60), `log_keep_days` (1–3650), `log_keep_months` (1–120); left out, they keep their value |

### Activity page

Every event also goes to the event bus as `guest_access_activity`, with `type` (the event type), `guest` and `guest_id` for a guest's event or `channel` (`room_violation`, `room_lock`, `reachability`) for the hub's, and `data` (the event data above). It comes first, in a context of its own whose parent is the state change or the administrator's change that caused it; the event entity then writes its state in the same context. Home Assistant's activity page therefore shows each entry of an event entity with one sentence of Guest Access as its cause, in the language of Home Assistant, for example "Via Anna arrived without a valid approval (locked) and does not count as home (seen by Anna's phone)", and the same sentence under "What happened" in its details. Without a filter the page lists the sentence on its own as well. The context carries no user: the page would show the user in place of the sentence, which names the administrator itself. An automation that wants the administrator reads `by`.

### Photo upload

`POST /api/guest_access/picture` with a multipart field `file` (PNG, JPEG or GIF), for administrators only, stores the image in Home Assistant's images and answers `{"id": "<image ID>"}`. Only such an ID is accepted as a guest's `picture`; an upload not saved with a guest within a day is deleted. The image is not stored as it comes: it is encoded anew without its metadata, made at most 1024 pixels wide and high, and stored under a fixed file name. An image of more than 40 megapixels is refused.

### Store

`.storage/guest_access`, version 1.2, holds the settings, the guests, their runtime state, the room lock, the visit log and the IDs of the guests' photos. A new version, also a minor one, comes with a migration from the one before; Home Assistant backups include the file.

## Installation

Guest Access is part of the official catalog of the [Home Assistant Marketplace](https://www.home-assistant.io/integrations/marketplace/): you find it there by its name, with nothing to add first. There are three ways to install it, and each one is complete in itself. All need Home Assistant 2026.12 or later and nothing outside Home Assistant.

### Easy installation

Through the search in the Marketplace, the way for almost everyone.

1. Open **Settings → Marketplace** and search for **Guest Access**.
2. Install it and restart Home Assistant.
3. **Settings → Devices & services → Add integration → Guest Access.**
4. Open **Guest Access** in the sidebar, set residents and rooms, and add the first guest.

### Alternative installation

By the link of the repository, if the search does not show Guest Access.

1. Open **Settings → Marketplace → Add from link** (top right), enter `https://github.com/n-schilling/ha-guest-access` as GitHub link and add it. This asks you to connect GitHub once.
2. Install **Guest Access** and restart Home Assistant.
3. **Settings → Devices & services → Add integration → Guest Access.**
4. Open **Guest Access** in the sidebar, set residents and rooms, and add the first guest.

### Fully manual installation

Without the Marketplace, by copying the files yourself. Home Assistant then does not tell you about new versions: to update, repeat steps 1 to 4 with the newer release.

1. Open the [latest release](https://github.com/n-schilling/ha-guest-access/releases/latest) and download **Source code (zip)**.
2. Unpack it. Inside is the folder `custom_components/guest_access`.
3. Copy the folder `guest_access` into the `custom_components` folder of your configuration directory, the one that holds `configuration.yaml`, so that it ends up as `custom_components/guest_access`. Create `custom_components` if it does not exist yet.
4. Restart Home Assistant.
5. **Settings → Devices & services → Add integration → Guest Access.**
6. Open **Guest Access** in the sidebar, set residents and rooms, and add the first guest.

### Removal

**Settings → Devices & services → Guest Access → ⋮ → Delete** removes the guests, their devices and entities, their photos, the visit log, the page and the card's dashboard resource. Then remove the integration in the Marketplace and restart. After a fully manual installation, delete the folder `custom_components/guest_access` instead and restart.

## Development

```bash
uv venv --python 3.14 && uv pip install -r requirements_test.txt \
  -c "https://raw.githubusercontent.com/home-assistant/core/$(sed -n 's/^pytest-homeassistant==//p' requirements_test.txt)/homeassistant/package_constraints.txt"
scripts/check.sh
```

`scripts/check.sh` runs what CI runs: ruff, the changelog, link and translation checks (every language has every text), mypy, the tests with their coverage threshold, the page checks and hassfest in Docker. The page check is not part of CI: run `scripts/check.sh` before a release that changes the page.

The page checks start a throwaway Home Assistant with made-up guests, reachable from this machine only, drive the page in a headless browser (the card for a user without administrator rights in its sizes and as a welcome, Home Assistant's frame with its areas and tabs on every page, the addresses with their query, the setup overview, settings rows with their (i) and the save button, rooms with several door contacts, list, guest views, visit log, lock, rename, photo and note, errors, numbers in German, phone width, dark mode, no page for non-administrators) and stop Home Assistant again. They need their own environment:

```bash
uv venv --python 3.14 .venv-panel && uv pip install --python .venv-panel/bin/python -r requirements_panel.txt \
  -c "https://raw.githubusercontent.com/home-assistant/core/$(sed -n 's/^homeassistant==//p' requirements_panel.txt)/homeassistant/package_constraints.txt"
```

They use an installed Google Chrome, otherwise Playwright's Chromium (`.venv-panel/bin/python -m playwright install chromium`). `--only <text>` runs just the checks whose name contains that text. The pictures in this README come from the same run:

```bash
.venv-panel/bin/python -I scripts/panel/check_panel.py --screenshots docs/screenshots
```

Releases: CI runs on `dev`; once it is green, push that commit to `main`. CI does not run again there: the release workflow checks that CI passed for the commit, then tags the version from `manifest.json` and publishes a GitHub release with its CHANGELOG section; the Marketplace offers it as an update.

## License

Apache License 2.0, see [LICENSE](LICENSE).
