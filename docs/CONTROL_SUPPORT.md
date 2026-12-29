# Remote controls and evidence

Controls depend on the car, fitted equipment and regional backend. A server
acknowledgement means the request was accepted; confirm the resulting vehicle
state or check the official app. A visible control alone does not establish
that equipment is fitted.

The full Geely card exposes the existing seat and steering-wheel controls in
its climate panel. The native departure action accepts a vehicle entity
selector, and the script blueprint provides a Start/Stop workflow using the
existing vehicle request.

Lights-only flashing remains unexposed. A captured mapping suggests `RHL` with
`light-flash`. In the pull request that mapped it
([#60](https://github.com/YossiKon/geely-connect/pull/60)), an owner wrote
that Find, lights and windows work with the pull request's mappings on their
Australian EX2, without describing what the car did for a lights-only request.
Catalogue declarations alone do not establish safe command direction: EM doors
and boot use `stop` to open. It needs an owner to run the action and report
what the car actually does before it becomes a button. EM frunk release went
through that step: `RDU start` with target `hood`, run on an Australian EX2,
released the frunk, so the Unlock Frunk button now sends it on the EM
vehicle-token route ([#135](https://github.com/YossiKon/geely-connect/issues/135)).
The E2/EX2's existing frunk button is unchanged.

## Control inventory

“Original” refers to the original Geely backend. “EM” refers to the new app's
vehicle-token route; its older fallback route has different capabilities.
“Mapped” describes software/request support, not a guarantee across models.

| Control | Available surface | Evidence and limits |
| --- | --- | --- |
| Door lock / unlock | Lock entity, cards | Mapped on both routes; EM direction checked by two Australian owners. On the European app, lock and unlock moved an E2 Max+ in France (#97), and a German E2 owner reported both working at the car (#139). |
| Climate on/off, setpoint | Climate entity, cards | Both routes. E2/EX2 1.0 uses its captured request and whole-degree setpoints. A German E2 owner on the European app reported climate on and off working at the car (#139). |
| Rapid warming | Climate preset, cards | Compound request; seat effects vary by car. A spaced follow-up script is supplied for cars that ignore the compound seat request. |
| Rapid cooling | Climate preset, cards | May open windows. EM compound seat ventilation is omitted pending a fitted-car capture. |
| Seat heat | Per-seat select, full card climate panel | Front seats mapped on both routes; rear seats require catalogue and hardware support. Not created on an E2, an EX2 or an EX2 Max on the original route, whose catalogues name none. A German E2 owner on the European app reported seat heat working at the car (#139). |
| Seat ventilation | Per-seat select, full card climate panel | Front seats mapped on original route; rear seats require catalogue and hardware support. Not created on an E2, an EX2 or an EX2 Max, whose catalogues name none. EM standalone translation is inferred; physical support remains unverified ([#63](https://github.com/YossiKon/geely-connect/issues/63)). |
| Steering-wheel heat | Switch, full card climate panel | Confirmed on a real car on the original route ([#4](https://github.com/YossiKon/geely-connect/issues/4)). On EM, switching it on and off worked on one Australian EX2 ([#60](https://github.com/YossiKon/geely-connect/pull/60)). A German E2 owner on the European app reported it working at the car (#139). |
| Windscreen defrost | Switch, cards | Both routes mapped. The EM request follows a capture of the official app on one Australian EX2 ([#60](https://github.com/YossiKon/geely-connect/pull/60)). A German E2 owner on the European app reported it working at the car (#139). No run on the original route is recorded here. |
| Cabin purge / G-Clean | Switch, full card | Both routes mapped, different request shapes; no run on a car is recorded here. |
| All windows | Cover, full card | Group open/close; mapped on both routes. E2 has a separate captured request. On EM, the owner of one Australian EX2 reported the windows working ([#60](https://github.com/YossiKon/geely-connect/pull/60)). A German E2 owner on the European app reported open and close working at the car (#139). |
| Window ventilation | Switch, cards | Mapped on both routes; E2 motion owner-confirmed, read-back still a separate issue. |
| Sunroof | Cover, full card | Fitted hardware required. Not created on an E2, an EX2 or an EX2 Max, whose catalogues name none; what a car read through the new gateway calls one in its catalogue is not known yet. On EM it sends the windows request with the sunroof as its target; the car the EM captures came from has no sunroof (#63). |
| Sunshade | Cover, full card | Same fitted-feature limitation. On EM it sends the windows request with the sunshade as its target; the car the EM captures came from has no sunshade (#63). |
| Boot unlatch | Button, cards | Releases a latch; does not power the gate open. Confirmed on three cars on the original route. On one Australian EX2 on the EM vehicle-token route, Trunk Lock read unlocked seconds after the request. On that car, after Unlock Trunk, as after the app's own tailgate button, a pull by hand did not open the gate and the button on the tailgate did ([#135](https://github.com/YossiKon/geely-connect/issues/135)). On one other car the indicators flash and the latch does not move ([#20](https://github.com/YossiKon/geely-connect/issues/20)). |
| Powered EX5 boot | No supported control | Inspected EX5 firmware lacks a remote open handler ([#20](https://github.com/YossiKon/geely-connect/issues/20)). |
| Frunk release | Button, cards | Owner-confirmed E2/EX2 request preserved. On EM, the catalogue's `hood` unlock target, on the vehicle-token route only; confirmed on one Australian EX2 ([#135](https://github.com/YossiKon/geely-connect/issues/135)). |
| Charging start/stop | Switch, cards | Both routes mapped where supported. E2 1.0 catalogues without an actual charge switch are excluded. A German E2 owner on the European app reported start and stop working at the car (#139). |
| Charging schedule | Switch and start/end time entities, full card | Original slots 6/2 and EM mappings. Off-state edits can be discarded on original APAC ([#123](https://github.com/YossiKon/geely-connect/issues/123)); do not assume an acknowledgement persisted. |
| Charge connector release | No independent control | The reported latch follows door locks; stopping charge is not a separate release command. |
| Native one-off departure | Administrator action and [script blueprint](../blueprints/script/geely_connect/native_departure.yaml) | Original 2.0 request only. Reads current settings before writing. EM and E2 1.0 writes remain refused. |
| Native weekly departure | Official app only | On the one car tested ([#4](https://github.com/YossiKon/geely-connect/issues/4)), `stop` from HA switched off a weekly schedule set in the app (leaving its days as they were, with only the app able to turn it back on). `start` cannot re-arm a weekly schedule set in the app, and what `start` does to an armed weekly schedule has not been measured. |
| Independent battery conditioning | No standalone setter | Native departure preserves the existing battery setting. It does not expose a new independent toggle. |
| HA-timed preconditioning | Existing automation blueprints | HA calls the climate entity at the chosen time. Distinct from a departure stored in the car. |
| Camping / Parking Comfort | Switch where available | State reading demonstrated; accepted remote writes have not demonstrated a vehicle effect ([#45](https://github.com/YossiKon/geely-connect/issues/45)). EM token route suppresses the unmapped switch. |
| Find Car | Button, cards | Horn and flashing lights. On EM, confirmed on two Australian EX2s ([#60](https://github.com/YossiKon/geely-connect/pull/60)); no run on the original route is recorded here. |
| Flash Lights | No exposed control | Captured lights-only mapping. On EM, an owner wrote that Find, lights and windows work with the mappings of [#60](https://github.com/YossiKon/geely-connect/pull/60) on an Australian EX2, without describing what a lights-only request did. Find Car also sounds the horn. |
| Horn only | No dedicated control | Catalogue lead; exact supported request not established here. |
| Cabin fan speed | No setter | Rapid climate uses the car's own programme; no captured remote fan-speed parameter. |
| Individual windows / percentage | No setter | Covers support group open/close, not set-position. A position reading does not establish a writable position. |
| AC charging current limit | No setter | Measured-current sensor exists; no captured cloud setter ([#80](https://github.com/YossiKon/geely-connect/issues/80)). |
| Charge target / V2L floor | No supported setter or curated limit sensor | EU legacy read reported, conversion still needs change-and-read evidence; original setter reports `notSupport` ([#107](https://github.com/YossiKon/geely-connect/issues/107)). |
| Driver profiles / seat position / mirrors | No supported controls | Await official-app controls and captures ([#89](https://github.com/YossiKon/geely-connect/issues/89)). |
| Data / position refresh | Refresh Data button | Gateway contact and actual car/GPS freshness are distinct. Check Car Reported At, not just Last Updated. |
| Raw development actions | Administrator actions | `fire_control` sends any `serviceId` on the original route; only the new platform's token route refuses unmapped ones. Accepted responses do not establish vehicle support. |

## Native departure setup

Import `blueprints/script/geely_connect/native_departure.yaml` as a script
blueprint; the Marketplace and HACS do not install it. It needs Geely Connect
v1.62.0 or later, the first release whose `set_scheduled_trip` accepts
`entity_id`. Select any
entity belonging to the intended Geely and an
`input_datetime` helper with **both date and time** enabled. Set a future date
and time, then run the script as an administrator. Start is the default and
arms a one-off trip (it cannot re-arm a weekly schedule set in the app, and
what Start does to an armed weekly schedule has not been measured). Choose
Stop to disarm using the departure already stored in the car, even if the
helper is unavailable — on the one car tested ([#4](https://github.com/YossiKon/geely-connect/issues/4)),
Stop switched off a weekly schedule set in the app, leaving its days as they
were, with only the app able to turn it back on. Judge the result by the app's
Scheduled trip screen, never by the response. Dates use Home Assistant's time
zone.

The script can be placed on a dashboard alongside the helper. It calls
`geely_connect.set_scheduled_trip` immediately to store the one-off trip; it
is not a timer in HA. The action also accepts `entity_id` directly, and keeps
the existing optional `vin` argument. Supplying both requires them to identify
the same loaded vehicle. Multiple vehicles with neither selector are refused.

Cabin Comfort and Battery Temperature Maintenance retain the values read from
the car (the action's captured defaults apply when a field is absent). Use the
official app to choose those settings. This blueprint does not re-arm or edit
the days of a weekly schedule, and does not provide an independent
battery-conditioning control.

## Live evidence from 17 November 2026

With scheduled charging enabled on one original-APAC EX5, changing its start
from 23:00 to 23:05 was visible in the first raw schedule read, completed
7.98 seconds after the time service returned, and persisted through the last
sample at 102.94 seconds. That is an observed upper bound for this run,
**not a maximum propagation latency**. The disabled 23:00–07:00 schedule was
restored. No candidate code was deployed for this check, so this evidence does
not validate candidate schedule changes. The public schedule
[evidence report](https://github.com/YossiKon/geely-connect/pull/121#issuecomment-6944715025)
records this run and its limits. Not measured yet: propagation on Geely EM
or on a slower car, and what a wake costs the 12 V battery.
