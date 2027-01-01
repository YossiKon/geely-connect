# Geely Connect

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/default)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) <!-- ha-marketplace:exclude-start -->
[![Add to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=YossiKon&repository=geely-connect&category=integration) <!-- ha-marketplace:exclude-end -->

> ⚠️ **Unofficial, community-built integration.** Not affiliated with, endorsed
> by, or supported by Geely. Use at your own risk.

A **security-hardened** [Home Assistant](https://www.home-assistant.io/)
integration for Geely cars that use the **Geely Global / International** app.
It talks directly to Geely's own cloud, the same servers the official app uses,
and adds a hardened transport, full data exposure, efficient polling and a set
of dashboard cards on top.

**Tested by owners on** the **Geely EX5** (Europe, the UAE, Australia and
Brazil), the **EX2** (Colombia, and Australia on the
[new Geely EM platform](#the-new-geely-em-zeekr-platform--a-different-experimental-model)),
which is the **E2** elsewhere (South Africa, and on that platform Germany, Spain
and, as the E2 Max+, France), the **EX2 Max** (Brazil and Chile) and the
**Starray PHEV** (Australia). The integration is capability-driven, so other
Geely models should work too: only the entities your car reports are created, and
a car with a tank gets the fuel and engine ones on top.

> **What the app cannot do remotely, this cannot either.** Every command goes
> through the same cloud the official app talks to, so the app is the ceiling.
> The powered tailgate is the example: the car opens it from the key fob and its
> own screen, and neither the app nor this integration can
> ([#20](https://github.com/YossiKon/geely-connect/issues/20)). On an Australian
> EX2 on Geely EM, too, the app's own tailgate button behaved the same as
> **Unlock Trunk**: after either, a pull by hand did not open the gate, and the
> button on the tailgate did
> ([#135](https://github.com/YossiKon/geely-connect/issues/135)).

---

## ✨ Highlights

- 🔒 **Security-first** - verified TLS plus public-key pinning, and secrets
  masked in logs and in the diagnostics report.
- 📊 **Everything enabled** - all 88 entities are on from the start (101 on a
  hybrid), no duplicates, nothing to switch on by hand.
- 🧮 **Computed extras** - charging power, charge completion time and efficiency,
  none of which the car reports itself, and the range at full charge.
- ⛽ **Hybrids and PHEVs** - fuel level and range, engine state, oil and coolant,
  the fuel flap, and the split of the odometer between petrol and battery, added
  automatically when the car has a tank.
- 🔋 **Efficient polling** - Super Eco, Eco, Normal, Live or Manual, changeable
  at any time.
- 🌍 **EU, North-American and APAC** backends, detected from the vehicle, plus
  the new Geely EM platform as an experimental option.
- 🖥️ **Six built-in dashboard cards**, registered automatically. The top view
  and the 3D car open each door, window, the hood, the tailgate and the sunroof
  as the car reports them, and flag a low or flat tire.
- 🚗 **Cards that know the car** - they stand down while you drive, space
  commands out because the car drops one that arrives while it is busy, and link
  to the car in Google Maps, Waze, Apple Maps or HERE WeGo.
- 📱 **Your phone as the key (beta)** - [Proximity Lock](#-proximity-lock-beta---a-phone-as-the-key-optional)
  locks the car as your phone leaves it, and can unlock it as you walk back.
  Only for those who ask for [beta features](#-beta-features).
- 🗣️ **Translated** - the setup and the cards in thirty languages; they
  follow Home Assistant's language.
- 🩺 **A diagnostics report worth reading** - poll health, the last 25 commands
  with their outcomes, and the raw capability catalogue, all redacted.
- 📈 **Long-term statistics** on every numeric entity, so history survives the
  recorder's purge window.

---

## 📚 Contents

- [Installation](#-installation) · [Updating](#-updating)
- [Dashboard cards](#%EF%B8%8F-dashboards--cards)
- [Sensors](#-what-you-can-see-sensors) · [Controls](#%EF%B8%8F-what-you-can-do-controls) · [Proximity Lock (beta)](#-proximity-lock-beta---a-phone-as-the-key-optional)
- [Polling modes](#-efficient-adaptive-polling) · [Changing settings later](#%EF%B8%8F-changing-settings-later) · [Beta features](#-beta-features)
- [Automations, dashboards & widgets](#-automations-dashboards--widgets)
- [The Geely EM platform](#the-new-geely-em-zeekr-platform--a-different-experimental-model) · [Supported regions](#-supported-regions)
- [Security](#-security) · [Troubleshooting & debugging](#-troubleshooting--debugging)
- [Known limitations](#%EF%B8%8F-known-limitations) · [Repository structure](#-repository-structure) · [License & credits](#-license--credits)

---

## 📥 Installation

<!-- ha-marketplace:exclude-start -->
Geely Connect is in the catalog of the **Marketplace**, which Home Assistant has
built in since 2026.11, and of **HACS**, which the Marketplace replaced. There is
no repository URL to add.

**One click:** [![Add to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=YossiKon&repository=geely-connect&category=integration)
opens it in the Marketplace, or in HACS where that is what you have.

Or step by step:

- **Home Assistant 2026.11 or newer:** Settings → **Marketplace** → search
  **Geely Connect** → open it → **Install**. The setup opens right after, with
  no restart.
- **An older one, with HACS:** HACS → search **Geely Connect** → open it →
  **Download**, then **restart Home Assistant**.
<!-- ha-marketplace:exclude-end -->

To set it up:

1. Settings → Devices & Services → **Add Integration** → **Geely Connect**,
   unless its first question is on the screen already.
2. Pick the platform (the existing Geely backend unless your account uses the
   new Geely EM app), enter your email, choose **country / tire-pressure unit /
   polling mode**, then enter the 6-digit code sent to your inbox. The country
   starts as the one Home Assistant is set to, where the list has it. On the
   existing backend an owner whose country is not there can pick United Kingdom,
   as in South Africa and Chile: the car's own region comes with the sign-in,
   and [Supported regions](#-supported-regions) says where the setup may still
   stop. A **Geely EM**
   entry asks for your Geely account password instead of a code, and stores it
   unless you untick that option; to have it encrypted, add a
   `geely_password_key` to `secrets.yaml` before this step (see
   [its section](#the-new-geely-em-zeekr-platform--a-different-experimental-model)).

<!-- ha-marketplace:exclude-start -->
### It doesn't show up in the search?

- Clear any active filters. In HACS, make sure you are looking under
  **Integrations**.
- HACS caches its repository list. Force a refresh with ⋮ → **Reload data** on
  the HACS main page.
- Added it as a custom repository, or from a link, before? It still works, and
  in the Marketplace there is nothing to tidy up. In HACS, open ⋮ → **Custom
  repositories** → 🗑 next to this repository. Removing the *custom repository
  entry* does not uninstall the integration: the store copy takes over and
  updates continue normally.

### Manual installation

Copy `custom_components/geely_connect/` into `config/custom_components/` and
restart.
<!-- ha-marketplace:exclude-end -->

### 🛜 Setup times out? Check these hosts are reachable

Setup runs **from the Home Assistant machine**, not from your browser, so only
the network the Home Assistant box is on matters. On the existing platform it
must reach these hosts; a Geely EM entry talks to a different set.

| Host | Where | When |
|---|---|---|
| `captcha4.geely.com` | 🇨🇳 China (Alibaba, Hangzhou) | **Login only** - the captcha that runs before the email code |
| `access-app-global.geely.com` | 🇩🇪 Frankfurt | Login only - sends the email code, exchanges the OTP |
| `m-lcmsam-eu.geely.com` | 🇩🇪 Frankfurt | Login - the vehicle list. On a car on the EU backend (South African accounts included) also **ongoing**: every session renewal takes a one-time code from it, unless [*Sign in less often*](#sign-in-less-often) is on |
| `api.ecloudeu.com` | 🇩🇪 Frankfurt (AWS) | Once at setup - provisions the certificate |
| `apis.ecloudeu.com` | 🇩🇪 Frankfurt (AWS) | **Ongoing** - every poll and every command |

An APAC-market car uses the Korean pair instead: `api.ecloudkr.com` and
`apis.ecloudkr.com` (AWS, Seoul/Incheon), plus `m-lcmsam-kr.geely.com`. Its
session renewals go to `m-lcmsam-kr.geely.com` and `api.ecloudkr.com`, so both
stay in use after setup. A North-American car, and a Brazilian account, which
resolves there, uses `api.ecloudus.com` and `apis.ecloudus.com`, and renews its
session through `m-lcmsam-us.geely.com`.

**Blocking China after setup is fine.** Only the captcha lives there, and only
the login touches it. Lift the block when you add a car, or if Home Assistant
asks you to re-authenticate. The captcha host resolves through
`*.geely-auto-gtm.com` to rotating Alibaba addresses, so a static IP allowlist
will not hold; scope a firewall rule to the Home Assistant machine instead.

If the form spins and then reports the captcha server as unreachable, the usual
culprits are DNS filtering (Pi-hole, AdGuard or router blocklists that include
Chinese domains) or firewall geo-blocking. Test from the Home Assistant box
itself:

```sh
curl -sv --connect-timeout 10 https://captcha4.geely.com/ -o /dev/null
# or, if curl is missing:
python3 -c "import socket;s=socket.create_connection(('captcha4.geely.com',443),10);print('TCP OK ->',s.getpeername());s.close()"
```

The captcha's pictures can come from a host of GeeTest, its provider
(`*.geetest.com`), before `captcha4.geely.com` is asked for them. When neither
gives one, the line in the log says what went wrong at each, or names the one
that did not answer in time.

A healthy DNS answer chains through `geely-auto-gtm.com` to
`*.cn-shanghai.alb.aliyuncsslb.com`. If your resolver returns `0.0.0.0` or a
private address instead, allowlist `captcha4.geely.com`, `*.geely-auto-gtm.com`
and `*.aliyuncsslb.com` and try again.

### The code is accepted, but the vehicle is not found?

An account that moved to the new Geely app can still sign in on the existing
backend, where its car no longer is. If the new Geely app shows your car, start
again - with **Reconfigure** in its entry's menu, if it has one here already -
and pick **New Geely EM app platform**: it asks for your Geely email and
password instead of a code, and a European account also needs
[app keys of its own](docs/LOCAL-EU-KEYS.md). If the app does not show the car,
link it to your account there first.

---

## 🔄 Updating

**You never need to remove and re-add the integration.** Your vehicle, history,
automations and dashboards all survive an update.

1. **Home Assistant 2026.11 or newer:** Settings → **Updates** → **Geely
   Connect** → **Update**. What HACS installed moved to the Marketplace by itself
   with that version, and is updated the same way. **An older one, with HACS:**
   HACS → **Geely Connect** → **Update**.
2. **Restart Home Assistant** - always required. *Reload* on the integration
   rebuilds the entities from the code already in memory and does not pick up a
   new version. The Marketplace puts a notice with a restart button under
   Settings → System → **Repairs**.

### No update showing?

A new release takes some hours to reach you: the catalog is rebuilt every four,
and the Marketplace reads it every six. HACS refreshes on a timer too; force it
with HACS → **Geely Connect** → ⋮ → **Update information**, or ⋮ → **Reload
data** on the HACS main page. Updates arrive as tagged releases: a fix that has
landed on `main` reaches you with the next release.

### Trying a branch

When you are asked in an issue to try a branch of this repository, there are no
files to copy: Developer tools → Actions → **Update: Install update**
(`update.install`), the update entity of Geely Connect as the target, the name of
the branch as the *Version*, and a restart. The name of a release there, such as
`v1.72.1`, takes you back. The Marketplace and HACS both do this.

---

## 🖥️ Dashboards & cards

This section covers the cards built into the integration. Full dashboards,
automations and blueprints are under [Automations, dashboards & widgets](#-automations-dashboards--widgets).

### 🚙 The built-in cards - zero setup

The integration ships **six cards** and registers them by itself - no separate
card to install, no resource to add, nothing to copy. Open any dashboard, **Add
card**, and search "Geely". A page that was already open when you set the
integration up needs one hard refresh first (Ctrl+F5, Cmd+Shift+R in Chrome or Firefox on a Mac, or
*Reset frontend cache* in the companion app), because it reads the dashboard
resources only when it loads
([#115](https://github.com/YossiKon/geely-connect/issues/115)).

| Card | What it is |
|---|---|
| **Geely Card** (`custom:geely-card`) | The full cockpit: range and battery up top, the car that glows while charging and flags every opening, one-tap Lock / Unlock / Climate / Defrost / Vent / Trunk / Find / Sync (and Frunk, on a car with an **Unlock Frunk** button), a full climate panel, charging and schedule controls, links to the car in your map app, then charging, tires, trip and service health. Each block hides itself when the car doesn't report it |
| **Geely Card (top view)** (`custom:geely-card-top`) | The car from above, drawn as it stands. Each door swings open on its own side, an open window is outlined in amber, the hood and the tailgate lift, and the sunroof slides back. The lamps light while driving, the charging cable shows while the car is plugged in, the mirrors fold while it is parked and locked, and Find flashes the indicators. Tire pressure sits beside each wheel: a low tire (under 190 kPa) turns amber and a puncture (under 100 kPa) red. A puncture also leads the status line, and a low tire is named there whenever nothing more pressing is. Changes move rather than jump (`animations: false` keeps it still). It has the same header, actions and climate panel as the full card. The driver's door follows your market automatically (right-hand-drive countries show it on the right; `rhd: true/false` in the card config overrides) |
| **Geely Card (3D)** (`custom:geely-card-3d`) | The car itself, to turn, tilt and zoom, with each part's state on it. Doors, windows, the hood, the tailgate, the sunroof and its shade move as the car's do; the charging cable, a low or flat tire, the climate's warm or cool air and each front seat's level show as well, and the lamps are lit while it drives. Tap a part for its readings, hold it for its actions, each asked before it is sent. More under [The 3D card](#the-3d-card) |
| **Geely Card (compact)** (`custom:geely-card-compact`) | The essentials in one tile: battery and cabin temperature, range, status chips, and Lock, Unlock, rapid Heat / Cool, Defrost and Trunk, or the buttons you pick with `buttons:`. Tapping the car opens the full card in a pop-up |
| **Geely Card (mini)** (`custom:geely-card-mini`) | A small square: range, battery and cabin temperature, status, a lock button that follows the car (locked offers Unlock, unlocked offers Lock), and one-tap quick heat / quick cool |
| **Geely Card (strip)** (`custom:geely-card-strip`) | One row: range, battery and lock state, with lock, rapid heat / cool, trunk and find as icon buttons - for the top of a dashboard or a narrow column |

| Full | Top view |
|---|---|
| ![Geely Card](docs/images/card-full.png) | ![Geely Card top view](docs/images/card-top.png) |

| Compact | Mini |
|---|---|
| ![Geely Card compact](docs/images/card-compact.png) | ![Geely Card mini](docs/images/card-mini.png) |

![Geely Card strip](docs/images/card-strip.png)

### The 3D card

![The 3D card at rest, and with a door's actions open](docs/images/card-3d.png)

- **Turning it.** Drag to turn and tilt the car, and pinch to come closer. Once
  closer, two fingers move it too. With a mouse, Ctrl and the wheel zoom, and
  once closer Shift and a drag move it. A plain wheel and a swipe up or down
  scroll the page, as anywhere on it. The arrow keys, `+`, `-` and `0` work
  once the car has the focus.
- **A tap informs.** Tap a part, its marker or its tile under the car: the car
  turns to it, and its readings and controls show below, with the same two
  taps to open the car as on the other cards.
- **A long press acts.** Hold a part, or right-click it, for what it can be
  told: Lock, Unlock and the windows on a door; the tailgate; the front trunk;
  the sunroof and its shade; charging and its schedule at the port; climate,
  rapid heat and cool, and defrost in the cabin; Find on the lamps. With the
  keyboard on its marker, the menu key or Shift+F10 does the same, on Windows
  and Linux. Nothing goes out before you confirm it. The part then pulses for 12
  seconds and stays lit after that, until its state changes or for 45 seconds in
  all; for Find the lamps flash.
- **Asked is not done.** The doors, the lids and the glass move when the car
  reports it, not when you ask, and the mirrors follow the lock it reports.
  The climate, the seats, the wheel and the defrost show what you set for up
  to 45 seconds before the car has reported it, as on every card.
- **What it does not know, it does not claim.** A part with no reading, as in
  an outage, has a dash for its state, and the doors, the lids, the windows,
  the tires and the charge port are then drawn grey and striped. A sunroof
  your car never reports, such as an E2's, is left off the card.
- **The rest of the car.** The odometer, the trip, the efficiency, the 12 V
  battery and the next service open under the actions with **Trip & health**,
  and the fuel with them on a car with a tank.
- **A Geely, not your exact model.** The body is drawn for this card, between an
  EX2, an EX5 and a Starray. `color:` sets its paint and `charge_port:` the
  corner its cable goes in.
- **Only the car, if you like.** `hide: [details]` leaves off everything under
  the car: the part buttons, the actions, the readings and the last line. With
  `hide: [header, details]` what is above it goes too - the name, the status,
  the range and the banner that says the car is being driven - and the car is
  alone on the card. Its markers still say each part's state, a tap still goes
  to a part, and a long press still offers the actions above. What only the
  panel has is then left to the other cards: the temperature, the seats, wheel
  heat, vent, fresh air, parking comfort, the schedule's times, Sync and the map
  links. `transparent: true` takes away the card's background and frame, so the
  dashboard shows behind the car:

  ```yaml
  type: custom:geely-card-3d
  hide: [header, details]
  transparent: true
  ```
- **It costs nothing where it is not used.** The model, its drawing and its
  words are in a file of their own, about 190 KB, that a page asks for only when
  a 3D card is about to be seen. Without one, no page loads it - the card picker
  lists the card without a live preview for that reason - and Home Assistant
  itself only gains an address to serve the file from. Where the card is used,
  the model is built once, off the page's own thread, and a frame is drawn only
  when something moves or changes: at rest it draws none.
- **No WebGL?** Where the browser cannot draw it, the top view takes its place.

### How the cards behave

- **One command at a time.** The car drops a command that arrives while it is
  still executing the last one, so the cards hold every control for three
  seconds after each press, and again for three seconds after the gateway
  answers, and grey them out meanwhile (`cooldown:` changes the wait). A slow answer
  does not hold them longer: Lock can go out while a Refresh Data, which asks
  for fresh data and can wake the car to get it, is still waiting. The
  temperature stepper shows your number at once and tells the car when you
  stop tapping. A command refused because the car was busy is retried once,
  quietly. A command that opens something is not retried: unlock, the
  tailgate and front trunk, opening the windows, roof or shade, the window
  vent, and rapid cooling. When the car is busy the card says so
  instead, and you press again. That way it can never go out after a Lock
  sent in the meantime. Nothing reports when the car has actually *finished* -
  the gateway acknowledges receipt, not execution - so this is a spacing, not
  a status.
- **A retry gives way.** A retry is dropped if a card in the same browser tab
  sends the car a newer command first, or if the controls are still held for
  another command when it comes due, and a toast says so, even when the car
  refused that newer command too. No toast comes if that newer command was the
  same one again. Lock and the closes are the exception, so that the car is not
  left open for nothing: they give way only to a newer command that would undo
  them (Lock to Unlock, the tailgate or the front trunk; closing the windows to
  opening them, the window vent or rapid cooling; closing the sunroof or the
  sunshade to opening it). When the controls are held for another command,
  they wait for up to three holds to end and then go, or after the third are
  dropped with a toast. The cards see only what these cards sent from the same
  tab, not a command from Home Assistant's own controls, the Geely app, an
  automation, Assist or another device. Refresh Data is not a newer command,
  and its hold does not stop a retry. A temperature gives way only to a newer
  number, Climate off, a rapid preset or held controls, and quietly. Any retry,
  a temperature too, is dropped with a toast if the car is being driven when
  it comes due, and quietly if the card was changed to another car.
- **Locked while driving.** While the car is being driven, the larger cards show
  a banner and grey out the buttons the car would refuse, and the one-row cards
  say so on their status line. **Refresh Data stays live**, because it locks, opens
  and starts nothing, and so do the map links. Driving means *engine
  running or any speed*: speed alone reads 0 at every red light. An E2 reports
  its engine running while remote climate runs, so with no speed, the park brake
  on and remote climate on, it counts as parked
  ([#72](https://github.com/YossiKon/geely-connect/issues/72)).
- **A car with a tank reads differently.** On a hybrid or plug-in hybrid the
  headline becomes the **combined** range, with the two halves under it
  (*"51 EV · 620 fuel"*), a second bar for the tank and a Fuel section. Nothing
  to configure: the cards go by whether the fuel entities exist.
- **Two taps to open the car.** Unlock, Trunk and Frunk, and Open for the
  windows and the sunroof (on the full, top and 3D cards, and in the compact
  card's windows menu), arm on the first tap ("sure?") and fire on the
  second, so a stray touch on a wall tablet can't open the car. The second tap
  counts only if it comes 0.5 s or more after the first, timed between the
  taps themselves, so a double tap does not confirm itself even on a slow
  tablet. The sunshade, the window vent, starting rapid cooling and every
  close still take one tap.
- **A press is not lost to a new reading.** A reading that comes while a
  button is held down, by a mouse, a finger or Space, is shown once the
  press is done, so the press reaches the button you pressed. A button
  that follows the car's state - Climate, Rapid heat and cool, Defrost,
  Vent, Charging, Schedule, Fresh air, Wheel heat, Parking comfort, a
  seat and the temperature - acts on what it shows: if the car changed
  while the card waited to show it, the press sends nothing and the card
  shows the car as it is, to be pressed again.
- **The keyboard.** Enter arms a button and, pressed again, confirms it; the
  focus stays on the button in between. A held key does not repeat a press.
  The pop-up and the compact card's windows menu open with the focus on
  themselves rather than on a button, so a stray Enter sends nothing. A
  time typed into the schedule's start or end goes to the car once, when
  you leave the field; Enter leaves it, and so does closing the pop-up. A
  new reading that comes while you type waits: it is shown with the next
  update after you leave the field, or when the press that left it is
  done, and half a minute after your last key at the latest - which puts
  the car's time back in a field still being typed in, as the car
  starting to move does at once. A field left showing the time it had
  sends nothing. Each time goes as a command, so both fields wait with
  the other controls for the cooldown after it: set the start, then the
  end once they come back. A field left by pressing another of the
  card's buttons sends that button first; a command it sends holds the
  controls, so the typed time is not sent and the field shows the car's
  time again (with `cooldown: 0` both go). A time set in a picker goes at
  once.
- **Not another integration's entity.** An id that Home Assistant's registry
  gives to another integration is skipped, even where the card expects its
  own entity, so a template entity registered there is not used either. An
  entity defined in YAML without a unique id is not in the registry, and the
  card cannot tell it apart. A card without `prefix:` finds its car only
  through Geely Connect's own entities in the registry; with none there, it
  shows "No Geely vehicle found".
- **Colours with meaning.** The accent is teal while charging and amber when
  something needs a look; the `--geely-accent` and `--geely-warn` theme
  variables override both. Words in either are drawn darker on a light theme,
  where the colours themselves are too pale to read.
- **Your language.** Every label follows the language of your Home Assistant
  profile, in thirty of them: English, Arabic, Bulgarian, Chinese (in simplified
  characters, for a traditional profile too), Croatian, Czech, Danish, Dutch,
  Finnish, French, German, Greek, Hebrew, Hungarian, Indonesian, Italian,
  Norwegian (Bokmål), Polish, Portuguese (in its Brazilian wording), Romanian,
  Russian, Serbian (in Latin letters), Slovak, Slovenian, Spanish, Swedish, Thai,
  Turkish, Ukrainian and Vietnamese. In any other the cards are in English. One
  card can have a language of its own, whatever the profile's, with `language:`
  (see the options below). Most of these were not written by a native speaker: if
  a word reads wrong to you, an issue or a PR is welcome. A Lovelace card cannot
  read the integration's `translations/` files, so the cards bring their own: six
  languages inside the cards' own files, and a file each for the others in
  [`card_words/`](custom_components/geely_connect/card_words), of which a page
  fetches the ones its cards are read in and no other. A new language is one more
  file there, and its code in `MORE_WORDS` in `geely-card.js`. In a page that
  reads right to left, such as a Hebrew or an Arabic one, the cards are laid out
  from the right, and each line of them keeps the order of its own words. So is a
  card whose own language reads that way, in any page.
- **Your clock.** The compact card's ready time and the Complete at,
  Synced and charging schedule times of the full and top cards follow the
  12- or 24-hour clock set in your Home Assistant profile, and its server
  time zone when the profile picks that; the schedule's start and end are
  the car's own times, which no time zone moves. Left on the language's
  own format (the default), they take the clock Home Assistant reads for
  that language; on the system's, your browser's. They are written in the
  card's `language:`, or in your profile's, as Home Assistant writes its own
  (an English profile reads 06:05 PM in a browser in any language, where Home
  Assistant drops the leading zero), except on the system's format, which
  keeps your browser's language. The Start and End fields that set the
  schedule are your browser's own and follow its clock and language.
- **Your units.** Every card shows Charging Power as Home Assistant does: in
  the unit picked in its settings, such as W, with its display precision and
  your profile's number format (7.68 kW, or 7,68 kW in German), and decides
  whether the car is charging the same way in any unit. While the page is
  still loading, the compact, strip and mini cards show kW with one decimal,
  and so do the 3D card's marker and tile.
- **A narrow card.** When a row of buttons in the full, top, 3D or compact card
  no longer fits the card's width - long words in some languages, or a
  narrow phone - its labels first set their letters closer. The compact card's
  line of buttons then goes in two. If a row still does not fit, its buttons
  share the width equally and a label too long for its button ends in "…",
  instead of the last buttons running past the card's edge. A row that fits is
  left as it was. Rapid heat and Rapid cool stay beside the temperature as long
  as their words fit there, on two lines if need be, and go to a line of their
  own together where they do not, as in a column of 300 px. The readings below,
  two to a row on a wider full or top card, go to one column when two side
  by side no longer fit, as on a narrower card. The strip card keeps
  its one row and its height: when the range and its buttons no longer fit
  side by side, the buttons first narrow, down to 24px, and if that is not
  enough the percentages beside the range make way - the bars under it
  still show the levels. Only on a card narrower still, such as a strip at
  half a section's width, does the range run under the buttons; fewer
  buttons (`buttons:`) leave it room there.

**The full card while the car is being driven**, and **the same card on a
battery-only car and on a plug-in hybrid**:

![The full card while the car is being driven](docs/images/card-driving.png)

![The full card on a battery-only car and on a plug-in hybrid](docs/images/card-propulsion.png)

### Card options

To add a card, edit the dashboard and press its plus. From Home Assistant 2026.6
on that dialog starts from an entity: pick one of the car's, such as Battery or
Doors, and the cards are there under **Community**; in any version they are in the
list of all cards, by the name Geely.

Every card has a form for its options: edit the dashboard, then the card. It
shows what holds now, and writes only what you change into the card's YAML. The
form is a file of its own, asked for when a card is edited.
The names below are the ones in the YAML (**Show code editor**). The form does
not have `car_image_hotspots:`, which is set there.

![The form for a card's options in Home Assistant's card editor](docs/images/card-form.png)

With one Geely on the account the cards find their entities on their own, even
after you rename them. With several cars, point each card at one, in the form or
in the YAML:

```yaml
type: custom:geely-card
prefix: my_geely_ex5      # the slug in sensor.my_geely_ex5_battery
```

Everything else is optional:

| Option | Default | What it does |
|---|---|---|
| `language:` | *the profile's* | The language of this card, whatever your Home Assistant profile's is: `ar`, `bg`, `cs`, `da`, `de`, `el`, `en`, `es`, `fi`, `fr`, `he`, `hr`, `hu`, `id`, `it`, `nb`, `nl`, `pl`, `pt`, `ro`, `ru`, `sk`, `sl`, `sr`, `sv`, `th`, `tr`, `uk`, `vi` or `zh`. The 12- or 24-hour clock and the way numbers are written stay the profile's |
| `nav:` | `[maps, waze]` | Which navigate-to-the-car links to show, in this order: any of **`maps`** (Google Maps), **`waze`**, **`apple`** (Apple Maps), **`here`** (HERE WeGo). An empty list hides the row |
| `nav_travel:` | *the app's own default* | `walking`, `driving`, `transit` or `bicycling`. Google Maps gets it as given; Apple Maps gets walking or transit, and driving for anything else; HERE gets walking, and driving otherwise; Waze takes no mode |
| `nav_mode:` | `navigate` | `locate` shows the car as a pin instead of a route to it. Apple Maps does this from iOS 18.4 |
| `cooldown:` | `3` | Seconds to hold the controls after a command. `0` turns the wait off |
| `driving_lock:` | `true` | `false` keeps the controls live while the car reports itself moving - the way to get the buttons back if the engine flag ever sticks on. The top view and the 3D card then draw no lamps either |
| `boot:` | by country | `true` labels the tailgate *Boot*, `false` *Trunk* |
| `rhd:` | by country | `true` draws the driver on the right in the top view and the 3D card, `false` on the left |
| `animations:` | `true` | `false` keeps the top view still: doors, hood, tailgate and roof show their state without moving, and nothing blinks or flows. The 3D card shows each change at once as well, and turns only by your hand. A system set to reduce motion gets the same |
| `tire_low:` / `tire_flat:` | `190` / `100` | The pressures in kPa under which the top view and the 3D card mark a tire low (amber) or flat (red). They are compared in kPa whatever unit the tire sensors show, and a reading of 0 is never a puncture. `0` turns that alarm off |
| `color:` | silver | 3D card only. The car's paint: a CSS colour name such as `darkred`, a code in quotes such as `"#2f5f8f"`, or `rgb()` or `hsl()` |
| `transparent:` | `false` | 3D card only. `true` draws the card with no background and no frame of its own |
| `charge_port:` | by the car's name | 3D card only. The corner the charging cable goes in: `fl`, `fr`, `rl` or `rr` - front or rear, left or right. Without it, a car with EX2 or E2 in its name has it at the rear left, a Starray at the rear right, and any other at the front right, as an EX5 |
| `name:` | the device name | A different title for this card |
| `hide_name:` | `false` | `true` removes the vehicle name **and the status dot** from the header (the mini card hides the name only) |
| `battery_size:` | *unset* | Compact card only. A pixel size (e.g. `26`) shows the battery **percentage as a headline above the range** at that size, instead of small in the top-right |
| `battery_bold:` | `true` | `false` draws that battery headline in a regular weight |
| `charge_time_format:` | `min` | How **Time to full** reads while charging: `min` (e.g. `249 min`) or `hm` (e.g. `4h 9m`) |
| `show_parked:` | `false` | Compact card only. `true` adds a **Parked** chip next to Locked while the car is stationary |
| `charging_countdown:` | `false` | Compact card only. `true` moves the charging power to a status line under the title and turns the charging chip into a **ready-by time and countdown** (e.g. `Ready 10:22 · 2h 15m left`) |
| `buttons:` | strip `[lock, heat, cool, trunk, find]`, mini `[lock, heat, cool]`, compact Lock, Unlock, heat, cool, defrost, trunk | Strip, mini and compact cards. Which buttons to draw, in order: any of **`lock`** (follows the car - Lock or Unlock), **`heat`**, **`cool`**, **`defrost`**, **`trunk`**, **`frunk`** (on a car with an Unlock Frunk button), **`find`**, **`charging`** (Stop / Start charging, on a car that has the Charging switch), **`climate`**, **`refresh`**, and the map apps **`maps`**, **`waze`**, **`apple`**, **`here`**. `defrost`, `frunk`, `charging` and `climate` are skipped on a car that has no such entity, rather than drawn dead, and a map link until the car has reported where it is; an unknown name is skipped too. `buttons: [lock, charging]` is the morning strip from [#83](https://github.com/YossiKon/geely-connect/issues/83) |
| `hide:` | *none* | Full, top and 3D cards. What to leave off: any of the action row's **`lock`**, **`unlock`**, **`climate`**, **`defrost`**, **`vent`**, **`trunk`**, **`frunk`** (drawn only on a car with an Unlock Frunk button, [#135](https://github.com/YossiKon/geely-connect/issues/135)), **`find`**, **`refresh`**, and the climate panel's **`seat_heating`** and **`seat_cooling`** rows. `hide: [trunk, seat_heating]` suits a car without heated seats ([#92](https://github.com/YossiKon/geely-connect/issues/92)). The 3D card also takes **`header`**, all that is above the car, and **`details`**, all that is under it. The entities stay in Home Assistant |
| `car_image:` | *none* | Path or URL to your own photo of the car (e.g. `/local/geely/mycar.png` for a file in `config/www/geely/`). It replaces the drawn car on the side-view cards and keeps the live overlay: headlights, tail lights, charge port and the open-panel markers. Use a transparent PNG/WebP, side-on, cropped at the tyres |
| `car_image_facing:` | `left` | Which way the car in your image points. Set `right` for an image facing the other way, and the overlay is mirrored to match. Positions you set in `car_image_hotspots` are used as given |
| `car_image_hotspots:` | *sensible defaults* | Fine-tune where the overlay lights sit on your image, as percentages - e.g. `{headlight: [8, 46], taillight: [94, 37], port: [86, 40]}`. `ground` (default `[50, 100]`, the bottom edge) is where the shadow sits |
| `charger:` | *none* | Home charger on the full, top, compact and 3D cards. Shown only when this is set. An object names the entities below. Without it the cards look as they always did, and the charger panel's file is not loaded |
| `charger_switch:` | *none* | Start/stop switch of the home charger, written as `charger: { switch: ... }` |
| `charger_start:` | *none* | Start button of the home charger, used with the stop button when there is no switch |
| `charger_stop:` | *none* | Stop button of the home charger |
| `charger_status:` | *none* | Status sensor or binary sensor of the home charger |
| `charger_power:` | *none* | Power sensor of the home charger |
| `charger_energy:` | *none* | Session energy sensor of the home charger |

```yaml
type: custom:geely-card
car_image: /local/geely/mycar.webp   # your photo in config/www/geely/
car_image_facing: right              # only if your car points to the right
nav: [apple, here]                   # an iPhone with HERE WeGo on it
```

### The climate panel

The full and top-view cards carry a complete **Climate** section, and the 3D
card shows the same one when its cabin is picked:

- **Temperature stepper** - bound to the climate entity's own min / max / step
  (15.5-28.5 °C in 0.5° steps on the EX5), so it can never send a value the car
  refuses.
- **Rapid heat / Rapid cool** - the car's own *Rapid Warming* / *Rapid Cooling*
  presets, which drive the setpoint to its maximum or minimum and run the seats
  too, exactly as the official app does.
- **Seat heating / Seat cooling** per front seat - each tap steps Off → Low →
  Medium → High → Off.
- **Fresh air** (G-Clean), **Parking comfort**, **Wheel heat** (on cars with a
  heated steering wheel), and **Open / Close** for the windows, the sunroof and
  the sunshade.

Every block hides itself on a trim that lacks the entity. There is no fan-speed
control, because the car's cloud API has none.

### Home charger

The full, top, compact and 3D cards can show a compact **Home charger** panel:
the charger's state in Home Assistant's own words, power, session energy, and
Start / Stop. Start and Stop arm on the first tap and fire on a second one
at least half a second later, the same confirmation the cards use for Unlock.
A double tap does not confirm, and nothing is sent when the card is drawn.

The panel is shown only when `charger:` is set. Without it the cards look
exactly as they did before, and the panel's file is not loaded. The same
fields are in the card editor.

```yaml
type: custom:geely-card-compact
charger:
  switch: switch.wallbox          # or start: button.wallbox_start and stop: button.wallbox_stop
  status: sensor.wallbox_status
  power: sensor.wallbox_power
  energy: sensor.wallbox_session_energy
```

### If a card ever misbehaves

The card picker holds one more entry, **Geely Card (status vX.Y.Z)**: a plain
text tile that always renders, shows which version of the card script is
running in *your* browser, and reports the registration timeline. If a card
sticks on a spinner or looks outdated after an update, a screenshot of that tile
is the whole bug report. Old cards after an update usually mean a cached copy:
update, **restart Home Assistant**, then hard refresh. No Geely entry in the
picker at all means the card script has not run in that page yet: the same hard
refresh usually brings it up, and if not, the Home Assistant log says why.

---

## 📊 What you can see (sensors)

All of these are created **enabled** - nothing to switch on by hand.

### Battery & charging

| Entity | Description |
|---|---|
| Battery | State of charge (%) |
| Electric Range | Remaining driving range (km) |
| Charger Connection | Disconnected / Plugged in / Charging. Reads *Charging* whenever the car actually is, including DC fast charges, where some cars leave the underlying field on "Plugged in" for the whole session |
| Charger Plug | Binary - cable connected |
| Plugged In (reported) | Binary - the car's own word that the cable is in. Only on cars whose capability catalogue declares the E2's charging scheme (the South African E2, the Colombian EX2, the EX2 Max). On a South African E2 whose wallbox a relay switches off, Charger Plug read unplugged while this field said plugged in ([#129](https://github.com/YossiKon/geely-connect/issues/129)). So far it has been right on two South African E2s; the only EX2 Max file seen reads unplugged |
| Time To Full Charge | Minutes remaining while charging (the car's own countdown, blank when it has no estimate) |
| Average Consumption | Energy use (kWh/100 km), lifetime. Unknown where the car sends no measurement: 0, or the 199.9 one EX2 Max sends in place of an average |
| Trip Consumption | kWh/100 km for the current trip. In mi/kWh or km/kWh a trip that has used nothing reads unknown |

### 🔋 Range at full charge - two honest answers

This entity can be read two ways, and they can differ by more than half on the
same car. One owner's card said **426 km** while their lifetime consumption was
**22.7 kWh/100 km** - which on a 60.22 kWh pack is **265 km**. Both numbers are
real:

- **The car's own estimate at 100%** (the default): the figure the car sends for
  a full battery, or the range it has left scaled up where it sends none. It
  inherits what the car assumes about the driving to come, which lands near the
  *rated* figure.
- **The range at this car's measured consumption** - pack size × the efficiency
  the car itself reports.

The second needs the pack size, and **nothing in the payload carries it**. It is
not one number per model either:

| Pack | Claimed range | Which cars |
|---|---|---|
| **49.52 kWh** | 440 km CLTC · ~275 km WLTP | standard-range EX5 |
| **60.22 kWh** | 530 km CLTC · ~495 km NEDC · ~425 km WLTP | the long-range EX5 most export markets got first |
| **68.39 kWh** (2025→) | 610 km CLTC · **475 km WLTP** on Complete (18-inch wheels) · **450 km WLTP** on Inspire (19-inch wheels, glass roof) | the bigger pack from the 2025/26 update |

Set **usable battery capacity (kWh)** under [Configure](#%EF%B8%8F-changing-settings-later)
and the entity switches to the measured figure; leave it at 0 and nothing
changes. Either way both numbers, and which one is shown, are in the entity's
attributes (`method`, `at_measured_consumption_km`, `car_estimate_scaled_km`).

**A plug-in hybrid always shows the first answer**, whatever capacity is set. Its
average consumption counts the kilometres driven on fuel as well, so the second
comes out far too high: 146 km on a Starray that itself says 83 at 100%. A hybrid
also keeps part of its battery for driving as a hybrid, and its electric range
ends there. On the three Starrays seen so far that is a quarter of the charge,
and the estimate allows for as much. Below 40% of charge it reads unknown, since
a percent lost to rounding would move it by several kilometres.

### Driving & trip

| Entity | Description |
|---|---|
| Speed / Average Speed | Current and average speed (km/h) |
| Trip Meter | The car's own trip meter A - the one the driver resets on the dash |
| Total Mileage | Odometer (km) |
| Engine State | Off / Running. On a Geely EM entry read through its vehicle token the state underneath is `engine-off` / `engine-running`, and that is what an automation compares with |
| Park Brake | Engaged / Released |

### Climate

| Entity | Description |
|---|---|
| Interior Temperature | Cabin temperature (°C) |
| Cabin Humidity | Relative humidity inside the car (%). Geely's European server counts it in half percents, which is allowed for ([#136](https://github.com/YossiKon/geely-connect/issues/136)) |
| Exterior Temperature | Outside temperature (°C) - **treat with suspicion**, see [Outside temperature](#outside-temperature) |
| Steering Wheel Heating | On / off, on the trims that have it. A car that reports 0 does not have the feature, and the entity reads unknown rather than a confident "off" ([#4](https://github.com/YossiKon/geely-connect/issues/4)) |

### Tires

Three sets of four, one reading per corner:

| Entity | Unit |
|---|---|
| **Tire Front-Left / Front-Right / Rear-Left / Rear-Right** | Always the unit you picked at setup |
| Tire Pressure FL / FR / RL / RR | Whatever Home Assistant decides |
| Tire Temperature FL / FR / RL / RR | °C, from the same TPMS sensors |

**Use the first set.** The second carries `device_class: pressure`, which hands
the display unit to Home Assistant, and Home Assistant applies the suggested
unit only when the entity is first registered. The first set has no device
class, so the unit you chose at setup is honoured on a fresh install and on an
existing one, and again whenever you change it under **Configure**. The second
set stays so that anything already pointing at it keeps working.

> **If the card shows `—` for all four tires**, check that the **first** set is
> enabled: the cards read those four and nothing else
> ([#39](https://github.com/YossiKon/geely-connect/issues/39)).

Each of the four also carries `psi`, `bar` and `kPa` attributes, whatever the
state itself shows:

```yaml
# psi regardless of what the sensor's own unit is
{{ state_attr('sensor.my_geely_ex5_tire_front_left', 'psi') }}
```

### Miles instead of kilometres

There is no setting for this, because Home Assistant does the conversion itself:
every distance and speed entity carries `device_class: distance` or `speed`, and
the conversion carries into long-term statistics.

- **One entity** - open it, press the gear, set **Unit of measurement** to `mi`
  (or `mph`).
- **All of them** - Settings → System → General → **Unit system → US customary**.

The cards follow whatever the entity says, so the range tile and the driving
banner print `mi` and `mph` when that is what the entity is in
([#37](https://github.com/YossiKon/geely-connect/issues/37)).

### Body (open / closed)

| Entity | Description |
|---|---|
| Door Driver / Passenger / Rear-Left / Rear-Right, Trunk, Hood | Open / closed. On an EX2 Max and an E2, **Hood** reads open while the frunk is up ([#72](https://github.com/YossiKon/geely-connect/issues/72)), and so it did on an Australian EX2 on Geely EM ([#135](https://github.com/YossiKon/geely-connect/issues/135)) |
| Driver Seatbelt | *Safe* / *Unsafe* ([#72](https://github.com/YossiKon/geely-connect/issues/72)) |
| Trunk Lock | The tailgate's own latch, not whether the gate is open - the way to tell whether **Unlock Trunk** did anything on your car ([#20](https://github.com/YossiKon/geely-connect/issues/20)) |
| Park Brake Engaged | On / off for automations, beside the *Park Brake* text sensor. A code the integration doesn't know reads unknown rather than *released* ([#41](https://github.com/YossiKon/geely-connect/issues/41)) |
| Battery Temperature Maintenance | The app's *Scheduled trip → Battery Temperature Maintenance* toggle - a setting, not a live activity ([#4](https://github.com/YossiKon/geely-connect/issues/4)) |
| Scheduled Trip Weekly / Scheduled Trip One-off | Whether the app's weekly schedule, or a one-off departure, is armed |

### Maintenance & health

| Entity | Description |
|---|---|
| 12V Battery / 12V Voltage | Auxiliary battery level and voltage |
| Days To Service / Distance To Service | Maintenance intervals. On cars whose capability catalogue declares the E2's charging scheme, the cloud sends a constant 1 for the days (one owner's car showed about 220 at the time), so there a 1 reads unknown. The distance is real and still shows ([#130](https://github.com/YossiKon/geely-connect/issues/130)) |

### Location

**Location** (device tracker) - GPS position on the map, with altitude.

### 🧮 Computed - not reported by the car

| Entity | Description |
|---|---|
| **Efficiency** | km per kWh, derived from average consumption |
| **Charge Complete** | When charging finishes, as a time - so a notification can fire on it |
| **Charging Power** | How fast the car is charging, in kW. The car reports volts and amps but never their product. Reads 0 kW unless the car is genuinely charging, so a drive never shows up as a "charge" |
| **Charge Voltage** / **Charge Current** | The two halves behind that number (diagnostic). A derated circuit shows up as low current, not low voltage |
| **DC Charge Current** / **DC Charge Voltage** | The same, for a DC fast charge only (diagnostic). Blank on an AC session and when idle. The voltage is the pack's, which a fast charger works against |
| **Pack Power** | The battery's own power flow in kW: positive leaving the pack, negative going in - the figure the car's dashboard shows while driving. Reads unknown when the pack voltage the car reports is physically impossible |
| **Range At Full Charge** | The range on a full battery - see [above](#-range-at-full-charge---two-honest-answers). Some cars send this figure themselves. On the others it is worked out from the range left, and unknown at a low charge, where that is too rough: below 10%, or 40% on a plug-in hybrid |
| **Last Trip** | How far the last completed journey went, from the odometer between engine-on and engine-off. A start that does not move the odometer, such as remote climate on an E2, leaves it as it was |
| **Trip In Progress** | How far the current journey has gone; 0 when parked |
| **Connected** | Whether the last status read from Geely's server succeeded. Off from the first read that fails |
| **Last Updated** | When a status read from Geely's server last succeeded |

### ⛽ Hybrid & PHEV only

These appear **only on a car with a fuel tank**. Which set you get is decided by
the `powerType` your account reports; if that is missing or a wording the
integration hasn't seen yet, the car's own telemetry decides, and the raw string
is written to the log so it can be added.

| Entity | Description |
|---|---|
| Fuel Level / Fuel Level Percent | Litres in the tank, and the same as a percentage |
| Fuel Consumption / Trip Fuel Consumption | L/100 km, lifetime average and current trip |
| Mileage On Fuel / Mileage On Battery | How far the car has *ever* run on petrol and on the battery. The two add up to the odometer |
| Engine Coolant Temperature | °C |
| Engine Speed | rpm - 0 whenever the engine is off |
| Engine Oil Health / Engine Hours To Service | Oil condition %, and engine hours until the next service |
| Fuel Flap | Open / closed |
| **Fuel Range** | The car's own figure where it reports one; otherwise tank litres ÷ average consumption, which runs high on a plug-in hybrid. Blank when neither is available |
| **Combined Range** | Computed: electric range + fuel range. Blank unless *both* halves are known |

Two of the odometers (`odometerOnFuelOnly`, `odometerOnBatteryOnly`) arrive in
units of 0.1 km and are scaled here, so expect a factor of ten against the raw
diagnostics.

### 🔍 Full exposure (optional)

Every other field the server returns can be exposed as an auto-generated
diagnostic sensor. It is **off by default** - on an EX5 it is around 180
entities, which buries the ones worth looking at. Turn it on under
**Configure** if you are hunting for a field that isn't exposed yet; turning it
off removes them again. They arrive **disabled**: enable the ones you are after
under Settings → Devices & Services → **Entities**, filtered to Geely Connect
and to disabled ones, and Home Assistant brings them up within a minute.

---

## 🎛️ What you can do (controls)

| Control | Actions |
|---|---|
| **Lock** | Lock / unlock the doors |
| **Trunk** | Releases the tailgate latch - the same action as the official app's tailgate button - and the gate re-locks itself after a short window if nobody opens it. The latch is confirmed releasing on the EX5 Tech, the EX5 Inspire standard range and the P145 PHEV. On an Australian EX2 on Geely EM, Trunk Lock read unlocked seconds after the request this button sends there. On that car, after a later press of this button, as after the app's own tailgate button, a pull by hand did not open the gate and the button on the tailgate did ([#135](https://github.com/YossiKon/geely-connect/issues/135)). On one other car the indicators flash and the latch does not move, so watch the **Trunk Lock** sensor to see which your car does. The powered open cannot be reached remotely: the car's control module has no handler for it, so neither the app nor this button can power the gate open; the key fob and the car's own screen do ([#20](https://github.com/YossiKon/geely-connect/issues/20)). On the E2, the Colombian EX2 and the EX2 Max it sends the E2 app's own request. **Confirmed on an E2**: the boot unlocks and the other doors stay locked ([#72](https://github.com/YossiKon/geely-connect/issues/72)) |
| **Frunk** | Releases the front trunk. On the E2 and the EX2 Max it sends the request the E2's own app sends: it popped the frunk on an EX2 Max, and opens it on an E2 ([#72](https://github.com/YossiKon/geely-connect/issues/72)). On Geely EM it sends the new platform's front-trunk unlock, through the vehicle token only: **confirmed on an Australian EX2**, where the frunk released and the **Hood** sensor read open ([#135](https://github.com/YossiKon/geely-connect/issues/135)). Only on a car whose capability catalogue names a front trunk |
| **Climate (remote pre-conditioning)** | On / off, set temperature (15.5-28.5 °C), Rapid Warming and Rapid Cooling. The rapid presets drive the setpoint to the extreme the car allows and, inside the same single request, ask for both front seats at the highest level - heat when warming, ventilation when cooling. On a car with a heated steering wheel, rapid warming asks for the wheel too, **confirmed on a real car to heat the wheel** ([#4](https://github.com/YossiKon/geely-connect/issues/4)). If the cabin obeys and the seats do not, see [Rapid warming / cooling and the seats](#rapid-warming--cooling-and-the-seats). It reflects remote pre-climate only: the cloud does not report manual cabin HVAC. On the E2, the Colombian EX2 and the EX2 Max it uses the E2 app's request, in whole degrees from 16 to 28 °C; the rapid presets did nothing on the E2 ([#72](https://github.com/YossiKon/geely-connect/issues/72)) |
| **Seat heating** | Driver and passenger (rear if supported): Off / Low / Medium / High |
| **Seat ventilation** | Driver and passenger (rear if supported) |
| **Defrost** | Windscreen defrost on / off |
| **Steering Wheel Heat** | On / off, on cars that show evidence of the feature - the official app's own command, **confirmed on a real car** ([#4](https://github.com/YossiKon/geely-connect/issues/4)). The car's status is slow to catch up, so the button holds the requested state for a moment and re-checks the car twice |
| **Windows** | Open / close / ventilate. On the E2, the Colombian EX2 and the EX2 Max, with the E2 app's own request - **confirmed on an E2** in both directions, where the cover shows the windows open 10-15 s after a press ([#72](https://github.com/YossiKon/geely-connect/issues/72)). The cover's `open_windows` attribute names each open window in the doors' words (`driver`, `passenger`, `rear_left`, `rear_right`), and the top-view card opens those on the drawing |
| **Sunroof / Sunshade** | Open / close |
| **Charging** | Start / stop, plus scheduled charging (start and end time). Stopping a charge does not release the cable: the charge-port latch follows the doors, so to let someone unplug remotely, stop the charge **and** unlock the car - it re-locks itself afterwards if no door is opened. The car keeps a new start or end only while Scheduled Charging is on, so one set while it is off waits in Home Assistant, marked `not_sent_yet`, and goes out when the switch is turned on ([#123](https://github.com/YossiKon/geely-connect/issues/123)); if the app sets the schedule meanwhile, the app's stands once Home Assistant has read it. The South African E2 and the Colombian EX2 get no start/stop switch: their catalogue offers only a charge start time, their own app has no start/stop either, and the command did nothing there. An EX2 Max's catalogue reads the same, so it gets none either. Their schedule is written the way the E2 app writes it. On one E2, a start from here turned the schedule on in the car's own settings and in the app, and the car, plugged in outside the window, did not start charging. On an E2 a time change goes out at once here, where the app sends one only with the toggle; with no window on the car yet, set the start and end once in the app first ([#72](https://github.com/YossiKon/geely-connect/issues/72)) |
| **Parking Comfort** | Shows the car's own Parking Comfort (Camping mode) state, read the way the official app reads it ([#45](https://github.com/YossiKon/geely-connect/issues/45)). The remote on/off has not yet been seen to change a car, so a press shows the requested state for 45 s and then follows the car again. Not created on the E2, the Colombian EX2 and the EX2 Max, which have no such option ([#72](https://github.com/YossiKon/geely-connect/issues/72)) |
| **Cabin purge (G-Clean)** | On / off |
| **Find Car** | Horn and lights |
| **Refresh Data** | Fetches everything at once - status, secondary data and a fresh GPS fix - in any polling mode |

> The window, sunroof and sunshade controls are live. They are ordinary dashboard
> controls, so put them somewhere you won't hit them by accident.

> **Voice.** Home Assistant hands its own assistant, Assist, every new cover,
> switch and climate entity that has no entity category, unless you change
> that. Here that means the **All Windows**, **Sunroof** and **Sunshade**
> covers, the **Window Ventilation**, **Charging**, **Defrost**, **Steering
> Wheel Heat**, **G-Clean** and **Parking Comfort** switches, and **Remote
> Pre-Conditioning**; Scheduled Charging is a configuration entity, so it is
> not handed over. So anyone who can talk to Assist - any Home Assistant user,
> or anyone near a voice satellite - can open the windows or the roof. Assist
> also gets the door, trunk, hood, fuel flap and lock sensors, the cabin,
> outside and tire temperature sensors and the cabin humidity sensor, so it
> will tell anyone who asks whether the car is locked. It does not get the
> **Doors** lock, the **Unlock Trunk** and **Unlock Frunk** buttons or the
> car's location. To keep an entity away from voice, un-expose it under
> **Settings → Voice assistants → Expose**.

See the [control support and evidence guide](docs/CONTROL_SUPPORT.md) for the
full API inventory and model/backend limits. The
[native departure script blueprint](blueprints/script/geely_connect/native_departure.yaml)
provides Start/Stop for an original-backend one-off trip, with a vehicle entity
selector and a date-and-time helper. It preserves the trip's cabin/battery
settings; EM trip writes remain unavailable. On the one car tested
([#4](https://github.com/YossiKon/geely-connect/issues/4)), `stop` switched off
a weekly schedule set in the app (leaving its days as they were, with only the
app able to turn it back on); `start` cannot re-arm a weekly schedule set in
the app, and what `start` does to an armed weekly schedule has not been
measured. Judge it by the app's Scheduled trip screen, never by the response.

### 📱 Proximity Lock (beta) - a phone as the key (optional)

The car can lock as your phone leaves it and unlock as the phone comes near, the
way cars with a phone for a key do. It needs nothing but the phone and the car,
and nobody gets it without asking for it.

> **This is a beta.** It goes by where your phone says it is, and that can be tens
> of metres off. So now and then it may be late, miss you, lock when you did not
> expect it or, rarely, unlock when nobody came; then it is locked again after two
> to ten minutes. Keep your key with you, have a look that the car is locked, and
> [tell us](https://github.com/YossiKon/geely-connect/issues) how it went: every
> report makes it better. Best with the file from
> [Download diagnostics](#1-download-the-diagnostics), saved the same day and before
> a restart: it says when the phone came and left, how far from the car it was, and
> what was made of that.

1. **Configure** → tick *Beta features, before everybody else (at your own risk)*,
   submit, and say yes to the question that follows ([why](#-beta-features)).
2. On the page after it, *Phones for Proximity Lock*: choose one phone or more with
   the Home Assistant app, and allow the app the precise location at all times.
3. Turn on **Proximity Lock (beta)**, which starts off. While it is off nothing
   is checked and nothing is sent.

| Entity | What it sets |
|---|---|
| `switch` Proximity Lock (beta) | On or off |
| `switch` Proximity Unlock At Home | Whether it unlocks the car at home, too. Off to begin with |
| `number` Proximity Radius | How near is near: 5 to 500 m, 10 m to begin with |
| `select` Proximity Lock Mode | Unlock and lock, Lock only, or Unlock only |
| `time` Proximity Lock From, Until | The hours it works between, over midnight too. The same hour in both is all day |

![Proximity Lock and its settings in Home Assistant](docs/images/proximity-lock.png)

- **It locks** when the phone is surely outside the radius, or outside of 20 m if
  the radius is smaller; with several phones, when the last of them has left. While
  a door, the trunk or the hood is open, or the car is still switched on, it waits,
  and tries again for about an hour.
- **At home it only locks.** While the car stands in Home Assistant's *Home* zone
  it is not unlocked, so that a phone in the house does not open the car in front
  of it. *Proximity Unlock At Home* lifts that; a phone in the house may then open
  the car now and then, at night too.
- **Elsewhere it unlocks** once for each time you walk back from at least 50 m
  beyond the radius: by two reports in a row from within it, or from within 20 m
  if the radius is wider. The command goes out 10 m before that, as the car takes
  some seconds. With the 10 m it begins with, the car opens in the last metres before
  the door, or a few seconds after you are there; with 20 m it is open sooner.
  If nobody opens it, the car is locked again after two minutes, or
  after ten with the phone still beside it. A phone that has stayed in one place
  for five minutes, at work or with friends, does not open a car within some 150 m
  of there: only one that went further away and comes back on foot does.
- **A car left open is locked too**, once it has stood switched off, closed and
  unlocked for ten minutes and no door was seen to open: a house within the
  radius, or a phone that is off, gives no leaving to see. The ten minutes begin
  when Home Assistant reads the car. In Super Eco that can be two hours later, and
  in Manual it is not read just because it was opened.
- **Only a parked car.** It is read before every command, and asked where it
  stands when it has been parked, or used there. One on the road is left alone.
- **When it cannot be locked,** a notification in Home Assistant says so, and why:
  the lock failed, a door has stood open or the car has been switched on for half
  an hour, the server does not answer, or the car was on the road when it was last
  heard of and has said nothing since. Another one says when a phone you chose is
  gone from Home Assistant, or disabled there.
- **A new phone,** or the app set up anew, can be there in Home Assistant beside the
  old one: choose the new one under **Configure**. A phone you rename stays chosen.

**It is as good as what the phone reports.** A simulation with the limits of the
two apps gave this; a real street can be worse:

| The phone | Locks after you leave | Opens as you come back |
|---|---|---|
| Android, high accuracy mode on | In about a minute | Yes, as you reach it, from about 150 m away or more |
| Android otherwise | In one to four minutes | Hardly ever |
| iPhone | In one to three minutes | Hardly ever: use *Lock only* |

- *High accuracy mode* is in the Android app under Settings → Companion app →
  Manage sensors → Background location. It reports every few seconds, and costs
  battery. Without it, turn on *Single accurate location* there, so that Home
  Assistant can ask the phone where it is after you have parked.
- *Bluetooth, on Android:* turn on the app's *Bluetooth connection* sensor, and
  open **Configure** again once the phone is chosen and saved: the page of the beta
  features has one more field then, for the car among the phone's Bluetooth
  devices. As the phone loses
  that connection the car is looked at right away, and where no location is exact,
  in a garage, it is locked two minutes later. While the phone is connected, the
  ten minutes above are thirty. The connection never unlocks the car: a locked
  Geely is asleep, and there is nothing to connect to before a door is opened.
- *Bluetooth, on an iPhone:* the app has no such sensor. A personal automation of
  the Shortcuts app can do its part: when the iPhone disconnects from the car, run
  immediately, *Perform action* of Home Assistant with `button.press` on the car's
  *Refresh Data*. Then the car is looked at as you leave it, and the phone asked.

**Before you rely on it:** it has run in a simulation and on no car yet. Whoever
holds the phone opens the car, as with any phone key; and without the phone, Home
Assistant or Geely's server nothing opens it, so keep the key with you. It cannot
know who sits in the car when the phone leaves, or after ten minutes with the
doors closed. Locked in like that, whoever opens a door from inside can set off
the alarm: turn it off, or to *Unlock only*, while somebody stays in the car. And
it stays yours to see that the car is locked.

Some Geely cars do all of this by themselves with the key fob in your pocket: look
for *Proximity Sensor* in the car, under Vehicle Settings → Vehicle Controls →
Doors and Windows.

---

## ⚡ Efficient, adaptive polling

Geely's backend allows **one active session per account**: a sign-in from one
client invalidates the other's access token, which is the `1402` both sides then
see and renew from (measured on the EU backend,
[#101](https://github.com/YossiKon/geely-connect/issues/101)). A poll does not
sign in (a Geely EM entry renews its own session from the stored password about
every two days, which does), and polling is kept as light as possible: few calls
per cycle, GPS wake-ups and secondary data fetched sparingly, and long intervals
whenever nothing changes, with an overnight quiet period. You pick a profile at
setup and can change it any time under [Configure](#%EF%B8%8F-changing-settings-later):

| Mode | Charging / driving | Parked (base → cap) | Secondary data | GPS wake |
|---|---|---|---|---|
| 🌙 **Super Eco** - barely polls | every 5 min | 30 min → 2 h | every 2nd cycle | when it moves |
| 🔋 **Eco** - few interruptions | every 90 s | 300 s → 30 min | every 6th cycle | when it moves |
| ⚖️ **Normal** - balanced | every 30 s | 90 s → 15 min | every 4th cycle | when it moves |
| ⚡ **Live** - freshest | every 15 s | 45 s → 5 min | every 3rd cycle | when it moves |
| ✋ **Manual** - you sync | never | never | on every sync | when it moves |

**"When it moves"** means the GPS wake fires while the car is driving, once more
on the poll after it parks - so the parked location is always the last thing
recorded - and again if the odometer moves without the integration seeing the
trip. A car that has not moved is never woken to be asked where it is (a car
whose odometer cannot be read keeps the old per-cycle cadence). While Geely's
server does not answer, the wake waits until the car has been read again, and
the polls come less often the longer that lasts, up to the mode's cap. In
Manual mode a sync is the poll, so after a trip it did not see, it is the second
sync that asks.
**Refresh Data** forces a fix in any mode, which is also the answer for a car
that was towed rather than driven.

### 🌙 Super Eco - data still arrives, barely

Super Eco keeps updating on its own, but starts where Eco tops out and
reaches a two-hour ceiling after two quiet polls: roughly a dozen sessions a day
for a parked car, against Eco's ~fifty, and a car parked for a fortnight is
never woken at all, which spares its 12 V battery as well as your phone-app
session. While charging or driving it speeds up to every 5 minutes.
Pair it with **Refresh Data** in an automation when you want fresh data on your
own schedule.

### ✋ Manual mode - sync only when you ask

*(With [Proximity Lock](#-proximity-lock-beta---a-phone-as-the-key-optional) on, the
car is read in Manual as well: before every command, and when a chosen phone may
have driven off with it, about once a minute until it is parked.)*

Manual runs **no timer at all**: Home Assistant never contacts the car on its
own, so the integration never signs the phone app out. A sync happens only when you press **Refresh Data**, when something
calls `homeassistant.update_entity` on any of the car's entities, or after a
command you send. Each sync fetches **everything** Geely's server holds on the
car; when the car itself is asked for a new position is under *When it moves*,
above. Automations that read car state act on stale data unless they sync first.
A failed sync turns
**Connected** off at once. The Refresh Data press can stay quiet for up to two
failed syncs in a row (like every mode, Manual can ride those out on the last
snapshot), so Connected, not the press, is the signal to watch. Sync on your
own schedule - this polls once an hour, during the day:

```yaml
automation:
  - alias: Geely - hourly sync
    triggers:
      - trigger: time_pattern
        hours: "/1"
    conditions:
      - condition: time
        after: "07:00:00"
        before: "23:00:00"
    actions:
      - action: homeassistant.update_entity
        target:
          entity_id: sensor.geely_ex5_4143_battery
```

---

## 🎚️ Changing settings later

Settings → Devices & Services → **Geely Connect** → **Configure** changes these
at any time - no reinstall, no restart:

- **Polling mode** (Super Eco / Eco / Normal / Live / Manual). Switching to
  Manual stops the timer at once; switching away starts it again. No entity is
  created or removed either way.
- **Tire-pressure unit.** The four tire sensors are re-pointed, so their history
  is kept.
- **Usable battery capacity (kWh)** - optional, 0 by default. A real figure
  switches *Range At Full Charge* to the range at this car's measured
  consumption, except on a plug-in hybrid; see
  [Range at full charge](#-range-at-full-charge---two-honest-answers).
- **Exterior temperature offset** - degrees added to that one entity, 0 by
  default. Only worth setting if you have compared your own car against its own
  cluster; see [Outside temperature](#outside-temperature).
- **Full exposure** of every raw field - see [above](#-full-exposure-optional).
- **Beta features (at your own risk)** - off by default; see [below](#-beta-features).

### 🧪 Beta features

What is still being tested is not for everybody, so it is behind a box of its own:
**Configure** → *Beta features, before everybody else (at your own risk)*. As you
tick it and submit, you are asked once whether you mean it. Only after your yes are
the settings of those features there, on the next page; without it nothing of them
is to be seen. They can have errors and faults, do something other than you expect,
change or go away again, and they can act on your car by themselves: you use them
at your own risk. Untick the box and submit, and they are gone with their entities
and with what those were set to: ticked again, they begin anew, switched off.

![The question that follows the box for beta features](docs/images/beta-question.png)

In it now, each of them off until you turn it on there:

- [Proximity Lock](#-proximity-lock-beta---a-phone-as-the-key-optional) locks the
  car as your phone leaves it and unlocks it as the phone comes near.
- [Commands one after the other](#commands-one-after-the-other): a scene reaches
  the car whole.
- [Sign in less often](#sign-in-less-often): the session is renewed for up to 30
  days.

The last two have not run on a car in this form yet, only against a stand-in for
Geely's servers. Please [tell us](https://github.com/YossiKon/geely-connect/issues) how they do, best with
the file from [Download diagnostics](#1-download-the-diagnostics).

#### Commands one after the other

The car carries out one remote command at a time and refuses what comes meanwhile.
So a scene, a script without pauses or one action on both front seats loses all but
its first command. With this ticked, the commands for the cabin - climate, seats,
steering wheel, defrost and G-Clean - wait their turn. They go out one after the
other, in the order they were given, at least three seconds apart and, but for the
climate itself, half a minute after a rapid preset, and one the car is still too
busy for is sent again, until the car has taken none for a minute and a half: then
the rest is given up with an error. A scene takes that much longer, and a command
that still waits when its entity is given another is not sent.

The other controls send at once, ahead of these, and so does *Rapid Cooling*. *Lock*
is sent again while the car is busy, for some twenty seconds, and closing the
windows, the sunroof or the sunshade for about twelve, unless something that opens
them was asked for in Home Assistant since; after that they fail with an error, as
without this. What opens the car goes out once. What was asked for in the Geely app,
nobody here sees. And nobody has seen yet what a busy car answers on Geely EM, so a
refused command may not be sent again there
([#137](https://github.com/YossiKon/geely-connect/issues/137)).

#### Sign in less often

The session with Geely's server ends after two hours. Each new one takes a one-time
code from the sign-in that Home Assistant has stored, and that sign-in dies after
some days: ten on the one car where it was measured. Then Home Assistant asks you for
a new code from your email.

With this ticked, the session is renewed with the refresh token that the server gives
out beside it, on the host the polls use. The stored sign-in is needed only to start a
session, and when the refresh token does not bring one back. The refresh token lasts
30 days and renewing does not replace it, so a new code should be due about once a
month.

- It can be sooner: if Home Assistant was off for some hours, if nothing was pressed
  for hours in Manual mode, and perhaps after a sign-in in the phone app.
- When two polls are more than an hour apart, a timer renews the session in between,
  except in Manual mode and where **Enable polling for changes** (*for updates* in
  older versions) is off in Home Assistant. It never starts a session and never wakes
  the car.
- Once a session was ended, by a sign-in in the phone app, and the server does not
  answer its renewal, the next command can take half a minute longer: a code is taken
  then.
- Only on the existing Geely backend, and not in its Asia-Pacific region, whose server
  gives out no refresh token.
- The session and its refresh token are kept beside the sign-in, in Home Assistant's
  own storage. Unticked, they are removed and all is as before. The stored sign-in may
  have died meanwhile; Home Assistant then asks for a new code. Untick it before you go
  back to an older version.
- `session` in a diagnostics report says how often the session was renewed, and what
  the server answered.

It is the work of [alekc](https://github.com/alekc)
([#138](https://github.com/YossiKon/geely-connect/pull/138)), whose EX5 renewed its
session this way for 19 days on an earlier build.

### Which entities appear

**Everything is on from the start** - everything the car reports, plus the
computed extras. The main thing that varies by car is propulsion: the thirteen
fuel and engine entities are created only for a car with a tank, so a
battery-electric EX5 gets 88 entities and a PHEV gets 101. That is decided once
at startup from your account's `powerType` and the car's own telemetry.

- A car on the new **Geely EM** platform gets a few fewer; see
  [the platform's own section](#the-new-geely-em-zeekr-platform--a-different-experimental-model).
- **Unlock Frunk** appears only on a car whose capability catalogue names a front
  trunk - so far the E2 and the EX2 Max
  ([#72](https://github.com/YossiKon/geely-connect/issues/72)), and, through the
  vehicle token, an Australian EX2 on Geely EM
  ([#135](https://github.com/YossiKon/geely-connect/issues/135)).
- An **E2**, an **EX2** and an **EX2 Max** get no sunroof, no sunshade and no
  seat ventilation, and on the original platform no seat heating either. Owners
  say there is none, and no catalogue of theirs names one
  ([#63](https://github.com/YossiKon/geely-connect/issues/63),
  [#72](https://github.com/YossiKon/geely-connect/issues/72)). On any other car
  these stay when the catalogue does not name them.
- **Proximity Lock (beta)** and its five settings appear once a phone is chosen
  for it among the [beta features](#-beta-features), and go when none is.
- **Plugged In (reported)** appears only on cars whose catalogue declares the
  E2's charging scheme ([#129](https://github.com/YossiKon/geely-connect/issues/129)).

---

## 💡 Automations, dashboards & widgets

### 📐 Finding your entity suffix

Settings → Devices & Services → Geely Connect → your car → click any entity.
Your ids look like `sensor.geely_ex5_4143_battery` - the device name ends in the
last four VIN characters - so there the suffix is `geely_ex5_4143`.
`my_geely_ex5` in every file and example below is a **placeholder**:
search-replace it with your own suffix.

### 🤖 Automations - [`automations/`](automations/)

Ready-to-paste automations. Append a file to your `automations.yaml`, or copy one
entry at a time through the automation editor's ⋮ → **Edit in YAML**. Replace
`notify.mobile_app_your_phone` with your own notifier.

- **`automations/charging.yaml`** - charge finished, charge nearly finished, a
  live lock-screen charging countdown (Android companion app), low battery, and
  "you forgot to plug in".
- **`automations/security.yaml`** - something left open, left unlocked after
  leaving, windows open with rain forecast, and a bedtime check.
- **`automations/comfort-and-maintenance.yaml`** - weekday pre-heat, hot-cabin
  pre-cool, low tire pressure, service due, and 12V battery health.

> The tire-pressure limit is in **psi**, whichever unit you picked at setup: it
> is compared with the `psi` attribute the tire sensors carry.

### 🧩 Blueprints - [`blueprints/`](blueprints/)

The same ideas as importable blueprints: charging complete, a live lock-screen
charging countdown, low battery, door or trunk left open, tire pressure out of
range, left unlocked away from home, and pre-conditioning before departure -
weekly, or for a single trip you set the night before. Two script blueprints
sit beside them:

- **`blueprints/script/geely_connect/rapid_climate_with_seats.yaml`** builds
  a button that fires Rapid Cooling (or Warming) and then the seat vents or
  heaters, spaced out so the car accepts every command.
- **`blueprints/script/geely_connect/native_departure.yaml`** arms a one-off
  departure stored in the car on the original platform, or switches the
  scheduled trip off. On the one car tested, Stop also switched off a weekly
  schedule set in the app (see
  [the control guide](docs/CONTROL_SUPPORT.md#native-departure-setup)). It
  needs Geely Connect v1.62.0 or later, and an administrator to run it.

The Marketplace and HACS install only the integration, not the blueprints. To
import one, open
**Settings → Automations & scenes → Blueprints → Import blueprint** in Home
Assistant and paste the link to the blueprint's file in this repository.

### 🖥️ Full dashboards - [`dashboards/`](dashboards/)

A **dashboard** starts with `title:` / `views:` and is pasted via **Settings →
Dashboards → Add dashboard → New dashboard from scratch → open → ⋮ Edit → ⋮ Raw
configuration editor → paste → Save** (not "Add card").

- **`dashboards/dashboard-premium.yaml`** - ⭐ four views (Overview with a map,
  Charging, Climate, Trip & Health), built-in Home Assistant cards only. The
  Geely cards drop straight into any of them.
- **`dashboards/dashboard-builtin.yaml`** - a complete multi-section dashboard
  using only built-in cards.

What only some cars have hides itself on the others: the fuel, engine and
petrol-versus-battery sections, heated and cooled seats, the sunroof and its
shade, parking comfort, and the charging switch and schedule. Any other tile that
says "Entity not found" is for something your car does not have - just delete it.

### 📱 Home-screen widgets - [`android-widgets/`](android-widgets/)

**Jinja templates** for the companion app's **Template widget**, which puts a
live line of text on your phone's home screen - not dashboard cards. Start with
**`all-in-one.jinja`**: lock, charge bar, charging and its finish time, what's
open, any warning, and data age, in one widget.

### ✍️ Copy-paste examples

Replace `my_geely_ex5` with your suffix and `notify.mobile_app_xxxx` with your
phone's notify action.

**Notify when charging finishes**
```yaml
automation:
  - alias: Geely - charging complete
    triggers:
      - trigger: state
        entity_id: sensor.my_geely_ex5_charger_connection
        from: "Charging"
        to: "Plugged in"
    actions:
      - action: notify.mobile_app_xxxx
        data:
          title: "🔋 Geely"
          message: "Charging done - battery at {{ states('sensor.my_geely_ex5_battery', rounded=True) }}%."
```

**Warm up the car on weekday mornings**

Home Assistant expects `temperature` in its configured temperature unit. This
example targets 22°C: keep `22` for Celsius, or change it to `71.6` for Fahrenheit.

```yaml
automation:
  - alias: Geely - pre-heat before work
    triggers:
      - trigger: time
        at: "07:20:00"
    conditions:
      - condition: time
        weekday: [mon, tue, wed, thu, fri]
      - condition: state
        entity_id: device_tracker.my_geely_ex5_location
        state: home
    actions:
      # One command: setting the temperature also starts the climate. A second
      # one sent straight after it is refused while the car handles the first.
      - action: climate.set_temperature
        target: { entity_id: climate.my_geely_ex5_climate }
        data: { temperature: 22 }
```

**Auto-lock when you leave home**

For a car that stays at home unlocked. [Proximity Lock](#-proximity-lock-beta---a-phone-as-the-key-optional)
goes by your distance from the car instead, wherever it is parked.

```yaml
automation:
  - alias: Geely - lock on leaving home
    triggers:
      - trigger: state
        entity_id: person.your_name
        from: home
    actions:
      # What was last read can be half an hour old, and you may be driving off.
      - action: button.press
        target: { entity_id: button.my_geely_ex5_refresh_data }
      - condition: state
        entity_id: sensor.my_geely_ex5_engine_state
        state: ["Off", "engine-off"]
      - condition: state
        entity_id: lock.my_geely_ex5_doors
        state: unlocked
      - action: lock.lock
        target: { entity_id: lock.my_geely_ex5_doors }
```

**Alert if a door or the trunk is left open**
```yaml
automation:
  - alias: Geely - left open
    triggers:
      - trigger: state
        entity_id:
          - binary_sensor.my_geely_ex5_door_driver
          - binary_sensor.my_geely_ex5_trunk
          - binary_sensor.my_geely_ex5_hood
        to: "on"
        for: { minutes: 3 }
    actions:
      - action: notify.mobile_app_xxxx
        data:
          title: "⚠️ Geely"
          message: "{{ trigger.to_state.attributes.friendly_name }} has been open for 3 minutes."
```

**Low-battery reminder**
```yaml
automation:
  - alias: Geely - low battery
    triggers:
      - trigger: numeric_state
        entity_id: sensor.my_geely_ex5_battery
        below: 20
    actions:
      - action: notify.mobile_app_xxxx
        data:
          title: "🔋 Geely"
          message: "Battery low ({{ states('sensor.my_geely_ex5_battery', rounded=True) }}%). Time to charge."
```

Tip: press **Refresh Data** (or call `button.press` on
`button.my_geely_ex5_refresh_data`) whenever you want an immediate update.

---

## The new Geely EM (Zeekr) platform — a different, experimental model

Geely released a separate new app on a new backend, so the setup form opens with
a **platform picker**. The default is the existing backend, and an entry with no
platform marker stays on it. The **Geely EM (Zeekr)** option is
**experimental**.

**What is verified.** On real Australian **EX2s**: the vehicle read (status,
position and capabilities) and - for a migrated car addressed by its vehicle
token - remote commands through the new gateway's own control route. Owners
ran these on their cars: Find Car (horn and lights) on two; windows,
steering-wheel heat on and off, and the GPS position wake on one; and door
lock / unlock, held back until a second owner had run the cycle on their own
car, because a reversed mapping there would open a car instead of securing it.
Rapid heat / cool, seat heat, defrost, window vent and G-Clean are built from
captures of the official app on one of these cars
([#60](https://github.com/YossiKon/geely-connect/pull/60)). That car has
neither a sunshade nor a sunroof, so neither request was among the captures, and
it gets no cover for them. On another car the Sunshade and Sunroof covers send
the windows request with the sunshade or the sunroof as its target
([#63](https://github.com/YossiKon/geely-connect/issues/63)). Another
owner confirmed the frunk release at the car, and on the same car Trunk Lock
read unlocked seconds after the tailgate request. There, after **Unlock Trunk**,
as after the app's own tailgate button, a pull by hand did not open the gate and
the button on the tailgate did
([#135](https://github.com/YossiKon/geely-connect/issues/135)). A
service with no mapping for the vehicle-token route answers with a clear
"not mapped" error rather than a guessed body.

**European Geely app.** Accounts using `com.geely.global` need the European
identity and vehicle gateways, plus app keys supplied by the installation owner
in a local file. Choose **Europe (requires local app keys)** in the new-app
login's **New-app server region** field, both in your own language there; country alone does not change servers,
and existing new-app entries and the default selection stay on SEA. See
[European setup](docs/LOCAL-EU-KEYS.md). Discovery and status reads were
verified on an E2 in Spain and an E2 Max+ in France, where lock and unlock also
moved the car (#97). On an E2 in Germany its owner reported the status reads
coming in and these commands working at the car: lock / unlock, charging
start / stop, climate on / off, defrost, steering-wheel and seat heat, and
windows open / close (#139). Other European markets and the remote commands
not named here still need independent validation.

**Migrated accounts.** When the official app moves an account onto the new
platform, the old backend stops knowing the car, and every read answers
`8060 The vehicle corresponding to the VIN does not exist`. Paste the app's
`x-vin` header value into the advanced **Vehicle token** field (`zeekr_enc_vin`)
at setup, or later under **Configure**, and the vehicle read and the commands
above run against the new gateway directly. The token is redacted from logs and
from the diagnostics report like every other credential. An entry still set up on
the existing backend gets a Repairs notice for such a car, which points to
**Reconfigure** and this platform; a European account also needs
[app keys of its own](docs/LOCAL-EU-KEYS.md) there.

**A car the new gateway does not hold.** An account can sign in on the new app
while the new gateway lists no car for it, or turns its car away (`079001`).
On the cars seen so far the app then reaches that car by its plain VIN on the old
route, and so does this integration: there is no token to paste, and neither the
log nor a Repairs issue asks for one, unless the new gateway's vehicle list could
not be read at that start. On such a car, an Australian EX5, the GPS position
wake brought a fresh fix within 10 seconds of a 38-minute sleep, and rapid
climate came on in the car ([#106](https://github.com/YossiKon/geely-connect/pull/106)).

**Which entities differ.** The new platform's secondary-status endpoint is not
mapped yet. With a vehicle token, *Scheduled Charging* (the switch and its two
times), *Battery Temperature Maintenance* and the two *Scheduled Trip* sensors
are built, read and written through the charge service - the gateway stores a
new charging window only while the schedule is on, so a time set with it off
waits for the switch, as on the existing platform - and *Parking Comfort* is left
out. Without a token
those six are left out instead, and Parking Comfort reads unknown.

**Its security model is different**, and it is fair to say so plainly:

- **No per-device mTLS certificate and no SPKI pins.** Connections are validated
  against the public CAs with hostname checking, but the private-CA pinning that
  protects the existing platform's control gateways does not apply here.
- **It stores your Geely *account* password**, not a device key. The new
  platform has no OTP-only login, and its session lasts about two days; the
  integration renews it from the stored password, as the app does. The password
  is redacted from logs and from the diagnostics report, and **encrypted at rest
  (AES-256-GCM)** if you add a `geely_password_key` to `secrets.yaml` before
  adding the entry - otherwise it is stored in plain text in Home Assistant's
  `.storage`. The encryption key is a single SHA-256 of that value, with no
  salt and no stretching, so it is only as strong as the value you choose:
  make it long and random, such as 32 or more random letters and digits (YAML
  reads those as written), never a word or a password you use elsewhere. The
  encryption protects the password in a copy of `.storage` that leaves
  without `secrets.yaml` (the session tokens beside it stay readable), not in
  one that leaves with it. A value added after the entry applies from the next
  restart: the stored password is encrypted then, and the log says so once. A
  backup made before that still holds it in plain text. A changed or removed
  value leaves the stored password unreadable from the integration's next
  start, and the log says so; Home Assistant then asks you to re-authenticate
  when the session next needs renewing, and the password you enter is stored
  under the new value, or in plain text if there is none. A `secrets.yaml` that
  can no longer be read has the same effect until it is repaired; meanwhile a
  sign-in that would store the password is refused. You can decline to store it
  and re-authenticate by hand every couple of days instead, or stay on the
  existing backend.

---

## 🌍 Supported regions

This table describes the existing platform. For the new Geely app, see [the
section above](#the-new-geely-em-zeekr-platform--a-different-experimental-model).

| Area | Backend | Status |
|---|---|---|
| **EU / International** (and South African accounts, which resolve here) | `api.ecloudeu.com` | ✅ supported |
| **NA** (US, CA, MX - and Brazilian accounts, which resolve here) | `api.ecloudus.com` | ✅ supported |
| **APAC** (AU, NZ, JP, KR, SG, TH…) | `api.ecloudkr.com` | ✅ supported |
| **UAE** (vehicle record names `AE`) | `tsp-geely-api-uae.xcloudsvc.com` | ⚠️ with your own app keys in a local file, reported working on one EX5, commands such as locking, unlocking and climate control included (#105, [setup](docs/LOCAL-REGION-KEYS.md)) |
| **SA** (not South Africa, Brazil, Colombia or Chile, whose cars set up) | `tsp-geely-api-sa.xcloudsvc.com` | ❌ credentials not public |

The area belongs to the **vehicle**, not to the country you pick at setup, so it
is read from the login response and stored on the config entry. Login, the email
code and the vehicle list are not regional in practice; certificate
provisioning, the session exchange and control commands are. The login code must
be minted by the same regional backend that will exchange it - a code from the
wrong region is refused with an opaque `8500` - so NA accounts mint on
`m-lcmsam-us.geely.com`, APAC on `m-lcmsam-kr.geely.com`, and everyone else on
the EU host; a UAE car with local keys mints on `m-lcmsam-ae.geely.com` by the
same rule, which worked on an EX5 there (#105). APAC details are in
[`docs/APAC-SUPPORT.md`](docs/APAC-SUPPORT.md).

A car in an area whose credentials are unknown stops the setup with a clear
message naming the area, rather than failing later with the opaque
`1501 geelyos verify error`. A UAE car does the same unless its owner has put that
area's app id and secret in `geely_region_keys.json`; see [UAE and local app
keys](docs/LOCAL-REGION-KEYS.md).

---

## 🔒 Security

This section describes the existing platform. The new Geely EM platform has a
different model, with no device certificate, no pins and a stored account
password, set out in [its own section](#the-new-geely-em-zeekr-platform--a-different-experimental-model).

Because this account can unlock and start your car, the transport is treated
like a credential path rather than a convenience. Every connection is validated
against the public CAs. The four Geely control gateways that use Geely's own
private CA - `apis.ecloudeu.com`, `apis.ecloudus.com`, `apis.ecloudkr.com` and
the UAE gateway `tsp-geely-apis-uae.xcloudsvc.com` - are each verified against a
public-key pin that ships with the integration, so a man-in-the-middle is refused
from the very first connection. All traffic goes to Geely's own servers, with
no telemetry and no analytics. The one exception is the captcha at login: when
Geely's captcha names an image host of GeeTest, the captcha's provider
(`*.geetest.com`), its images are fetched from there.

### What "hardened" means here

| | How this integration handles it |
|---|---|
| **Certificate validation** | Strict public-CA validation with hostname checking on every connection. The private-CA fallback is allowlisted to the four known gateways, requires a private-CA verify code, and is permanently disabled for any host that has ever validated publicly, so a bad certificate cannot force a downgrade |
| **Server identity** | SPKI public-key pins ship with the integration and are remembered on disk, so a swapped server key is caught across restarts, before any credential is sent |
| **Logs & diagnostics** | Tokens, certificates and the captcha secret are masked; VIN, user ID, e-mail and device IDs are reduced to their last four characters - by key name, and also inside `{key, value}` parameter lists. The diagnostics download runs a second, independent pass and scrubs the VIN from free-text error messages. A log line or an error quotes at most the first 2,000 characters of an answer, cut after the masking. The captcha's other values stay out of the log too, whatever its level: the sign-in words its errors without them, header lines of its answers that cannot be read are not quoted, and the lines urllib3 writes about its requests at debug level are cut at the query |
| **Request building** | The VIN, user ID and server-supplied headers are rejected if they contain CR/LF, so a hostile backend value cannot smuggle a second request onto the authenticated socket |
| **Redirects** | The login, vehicle-list and captcha calls refuse a redirect that leaves https before sending anything, so a redirect cannot carry the e-mail, the one-time code or the login token off https |
| **Answer size** | The body of an answer from the Geely EM platform is read to 1 MiB at most - the largest seen in the diagnostics files reporters attached is under 30 KB - and a longer one is refused, as a failed connection rather than a refused sign-in. That 1 MiB, like the sign-in's caps below, counts the body alone. What comes before a body - the status line, the header lines and any interim answers (100 Continue) - is read to 256 KiB in all - the size of the header limit in Chromium and in OkHttp - on the Geely EM platform and, except through a SOCKS proxy (Answer time, below), in the sign-in; an answer whose head runs past that is refused as a failed connection, the way Python's http.client refuses one with a header line past 64 KiB. Before it, the only bounds were http.client's - each line to 64 KiB, fewer than 100 header lines (100 from Python 3.15) - and parsing the header lines it keeps can take many times their size, in time that the 60 s below does not cut short: about 6 MB of them took from tens of MB of memory to about 700 MB, by what they held, the heaviest in about 25 s, in the measure here. Within 256 KiB the heaviest of seven contents tried took about 32 MB and 2 s, the sign-in's connection included - seven contents, so neither figure is the most. Each chunk's size line with its extensions and a trailer are read a line at a time and dropped, and are not counted: 18 MB of chunk-size lines around a 300-byte body, and 30 MB or more of trailer, were each read whole on the Geely EM platform with Python 3.14.4 in under 7 MB of memory. Except through a SOCKS proxy, no read of an answer is begun once 60 s have passed since its request. The original platform's sign-in keeps at most 1 MiB of each answer as well - the captcha's, the code send's, the login's and the vehicle list's - and at most 2 MiB of a captcha picture, and a longer one fails that step. The sign-in's two caps count what an answer decodes to, read 1 KiB at a time: with urllib3 1.26, which Home Assistant 2025.6 and older install, one read of a gzip answer decoded to 1,056,768 bytes at most in the measure here before it was counted, where urllib3 2.7.0 decodes the 1 KiB asked; the releases between were not measured. The caps bound what is kept, not what is read: a gzip answer that decodes to nothing is read to its end or for a minute after its request (Answer time), in little memory. The sign-in asks for gzip alone, where requests' default also asks for deflate, for br wherever a brotli package is installed - Home Assistant's images install one, with yt-dlp - and for zstd where urllib3 2 finds a zstd module (Python 3.14's own, for urllib3 2.7.0); an answer in br, deflate or zstd is refused before its body is read, and that step fails: urllib3 decodes br with no limit under urllib3 1.26, nor under 2.7.0 with a Brotli older than 1.2 (read, not measured), and of deflate it keeps every byte read while none of it decodes - 8 MiB that decoded to nothing were read whole here, to three times their size in memory, with urllib3 1.26.20 and 2.7.0 alike. An answer whose Content-Encoding is a list - a comma in it - is refused before its body is read as well: urllib3 decodes the codings listed one inside another once one is a coding it decodes - with urllib3 1.26, 266 bytes of gzip within gzip decoded to 64 MiB in one read - and a list naming none it decodes, which requests reads as it came, is refused too. Of a redirect answer in these calls no more is read than came in with its headers; only a PNG, JPEG, WebP or GIF picture is opened, and one over 4,000,000 pixels is refused by the size its header declares, before its pixels are decoded |
| **Answer time** | Every answer the integration reads - from the Geely EM platform, and on the original platform both over its own pinned connection (the vehicle calls, the token exchanges and the certificate's) and in the sign-in (the captcha, its pictures, the code send, the login and the vehicle list) - has 60 s from when its request was sent: no read of it is begun once they have passed, and it fails then as a read that timed out does, with the same words in the sign-in. Each read still waits up to the call's timeout - 20 s on the Geely EM platform and for the login, 15 s for the captcha, 15 to 30 s on the pinned connection - which before was the only bound: an answer sent a byte at a time, each byte within the timeout, was read for as long as it kept coming - 25 bytes sent 2 s apart were read for 50 s on each of these paths in the measure here, in the sign-in with urllib3 1.26.20 and 2.7.0 alike - and interim answers (100 Continue) and a chunked answer's trailer, which http.client reads one line after another with no count, were read for as long as they kept coming, at any pace, on the Geely EM platform and in the sign-in. The time is each answer's: a redirect hop, a call made again or another captcha host has its own - and a picture is asked of four hosts of the captcha's own list at most, then of `captcha4.geely.com`. Connecting, the TLS handshake and sending keep their own timeouts. Through an HTTP proxy the sign-in's answers have this time too. A SOCKS proxy, which needs PySocks, has connections of its own, which neither this time reaches nor the bound on an answer's head. The sign-in's own TLS context is not used past either, before or now |
| **Stored secrets** | The mTLS private key is created `0600` from the first byte, inside a `0700` directory |
| **Identifiers** | VIN and user ID must match a strict charset before they reach a filesystem path or a request line |
| **Re-authentication** | Signing in as a different Geely account is refused rather than silently rebinding the entry |
| **Proximity Lock (beta)** | Not there until its owner asks for beta features, confirms that and chooses a phone, and off then. It goes by the phone's place in Home Assistant, so whoever holds the phone, or can set that place, can open the car; who can set it there can press Unlock there as well. No place and no phone's name goes into the log or a diagnostics report, only when a phone came or left and how far from the car it was |
| **Sign in less often (beta)** | Only where its owner ticked it, the session's token and its 30-day refresh token are stored in Home Assistant beside the sign-in's, which can open a session as well. Both are masked in the log and in diagnostics reports, and removed when it is unticked |

**If Geely ever rotates a gateway's key**, you will see a `GeelyTLSPinError`
naming the host and the key it presented. That is the pin doing its job: it
cannot tell a legitimate rotation from an attacker, and neither can you from the
error alone. So:

1. **Do not pin the reported key.** If someone is intercepting your connection,
   that key is *theirs*.
2. [Open an issue](https://github.com/YossiKon/geely-connect/issues) with the
   host and key from the error. A rotation hits everyone at once, so it is
   quickly confirmed, and a release with the new pin ships. Meanwhile the
   integration keeps showing the last known data - you lose remote commands, not
   the car.
3. Only if you must unblock yourself sooner: confirm the same key is reported
   from a **different network** (e.g. a mobile hotspot instead of home Wi-Fi),
   and only then add it to the `pins` list for that host in
   `.storage/geely_connect/<VIN>/server_pins.json` and restart.

**Found a security problem?** Report it privately, not in a public issue - see
[SECURITY.md](SECURITY.md).

---

## 🩺 Troubleshooting & debugging

The car takes **one remote command at a time** and drops - not queues, unless you
turned on [the beta feature for that](#commands-one-after-the-other) - whatever
arrives while it is busy (Home Assistant says it is still busy with the previous
command; the log and the diagnostics have the server's words, "the last request
has not yet been executed"), so most puzzling behaviour is a timing story, and a
timing story needs a timeline. Everything here is designed so a report can be
complete on the first try.

### 1. Download the diagnostics

**Settings → Devices & Services → Geely Connect → ⋮ → Download diagnostics.** It
is a redacted JSON file, safe to attach to an issue. Home Assistant adds its own
version, your custom components and this integration's manifest. Under `data`:

| Section | What it answers |
|---|---|
| `polling` | Why the data is as old as it is: poll cycle, how many polls in a row saw nothing change, the interval the adaptive logic settled on, and the last error |
| `recent_commands` | The last 25 remote commands: what was sent, what came back, and how far apart. **This is what shows a command the car refused because it was still busy**, and `position_asked_s_before` whether the integration itself had just asked it for its position |
| `proximity` | With a phone chosen for [Proximity Lock](#-proximity-lock-beta---a-phone-as-the-key-optional): how it is set, what was asked for and what came of it, how often the phone speaks, and what it said around the last ten times it came to the car or left it - when, how many metres from it, how exact, how fast, and what was made of that |
| `session` | How the session with Geely's server was renewed since Home Assistant started, by a login code or by its refresh token ([a beta feature](#sign-in-less-often)): counts, times and answer codes, none of its values ([#101](https://github.com/YossiKon/geely-connect/issues/101)) |
| `logging` | Whether debug logging is actually on |
| `capabilities` / `capabilities_raw` | The feature flags this trim advertises, and the catalogue exactly as the server sent it - "does this car support X at all, or is it only missing from the integration?" |
| `capabilities_new_raw` | On a Geely EM entry read through its vehicle token, the new gateway's catalogue rows before translation ([#63](https://github.com/YossiKon/geely-connect/issues/63)) |
| `catalogue_kept` | True when no catalogue came at the last start, and the one above is an earlier start's |
| `vehicle_token` | On a Geely EM entry: whether a vehicle token is set and in use - never the token itself. `car_refused` is true when the new gateway turned the car away (`079001`) |
| `status` | The full vehicle payload behind every sensor |
| `charge_server` | The car's schedule slots, read live when you download |
| `charge_soc` | What the server says of the charge limit and the discharge floor, read live too, on the EU backend ([#107](https://github.com/YossiKon/geely-connect/issues/107)) |
| `cards` | Whether the dashboard cards are being served, and from where |

**What is removed:** tokens, certificates, the captcha secret and the mTLS key
material outright; VIN, user ID, e-mail and device IDs down to their last four
characters; and the GPS location. Two independent passes run over the whole
report, and error messages are scrubbed for the VIN separately; tests assert
that none of it survives (`tests/test_diagnostics.py`, `tests/test_redaction.py`).

**What stays, so you know what you are sharing:** which commands you sent and when, your polling mode, your car's
feature list, its current state (tire pressures, battery level and so on), and
any charging or comfort schedule times the car holds, and when the session was
renewed. With Proximity Lock on, also when a phone came to the car or left it, and
how far from it that phone was.

### 2. Turn on debug logging when the timing matters

The integration page's ⋮ menu has **Enable debug logging**: press it, reproduce
the problem, then **Disable debug logging**, and Home Assistant hands you the log
as a download. For a longer window, put this in `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    custom_components.geely_connect: debug
```

Command responses are logged with every secret masked, so a debug log is as safe
to attach as the diagnostics file.

### 3. Probe a control the integration doesn't expose yet

Three admin-only actions in **Developer Tools → Actions**, for feature work rather
than daily use:

- **`geely_connect.fire_control`** - any `serviceId` and parameters through the
  telematics endpoint. `latest: true` sends the app's other body shape.
- **`geely_connect.fire_rapid`** - the compound rapid warm / cool body, with the
  seat positions, level and any extra field you choose.
- **`geely_connect.set_scheduled_trip`** - the app's **Scheduled trip** toggle,
  `start` or `stop`, with an optional `departure`. The car's current schedule is
  read first and sent back unchanged apart from what you set, so a departure is
  never invented. Confirmed on a Starray EM-i in both directions
  ([#4](https://github.com/YossiKon/geely-connect/issues/4)).

> ⚠️ **A "Success" here proves nothing.** The gateway answers `code 1000` to any
> well-formed request, including one naming a seat position the car does not
> recognise ([#19](https://github.com/YossiKon/geely-connect/issues/19)). Fire it, wait, then
> look at whether an **entity actually moved** - both actions poll the car twice
> afterwards so the answer lands in the entity history.

### Rapid warming / cooling and the seats

The rapid presets ask for the front seats inside the same single request they
use for the cabin, which is what the official app does. If the cabin warms but a
seat entity reads Off, give it a moment: the seat state arrives in the car's own
time, and the presets poll twice afterwards to catch it. If your car genuinely
ignores the bundled seat request,
[`blueprints/script/geely_connect/rapid_climate_with_seats.yaml`](blueprints/script/geely_connect/rapid_climate_with_seats.yaml)
fires the preset and then the individual seat entities, spaced out so the car
accepts every command.

**Fan speed is not available.** No field for the blower exists anywhere in this
API. When the app's rapid cooling runs the fan hard, that is the car's own
program, not something the request asks for.

---

## ⚠️ Known limitations

### One session per account

When Home Assistant signs in, the phone app is signed out, and the other way
round. Home Assistant signs in again by itself for as long as Geely takes the
sign-in it has stored. When that is over, it shows a **Reconfigure** prompt:
request a fresh code and sign in again; [a beta feature](#sign-in-less-often) is there
to make that rarer. Tip: run the first setup on a network you trust.

### Temperature: the car stops reporting when it sleeps

**A parked Geely stops reporting.** The cloud keeps serving its last snapshot,
every poll faithfully republishes it, and Home Assistant draws that as a
confident flat line that reads like a live measurement. One owner graphed their
EX5's exterior and interior temperatures against two real sensors over a day:
both Geely lines sat flat from midnight until 14:00 while the real air moved by
ten degrees.

Two things let you see this rather than guess at it:

- **Car Reported At** - the car's own timestamp on the snapshot. *Last Updated*
  is the integration's clock and advances on every successful status read from
  Geely's server; this one advances only when the car actually says something.
- **Interior / Exterior Temperature** carry `car_reported_at` and `age_minutes`
  attributes. These two are not kept in the history; *Car Reported At* is.

If a temperature looks wrong, check its age first.

### Outside temperature

On top of the staleness, the `exteriorTemp` field is also offset on every car
anyone has measured. Six synchronised readings - a photo of the car's own cluster
beside the same minute's payload:

| Car | Situation | Cluster / real | Reported | Delta |
|---|---|---|---|---|
| Starray (P145) | after driving | 15 °C | 25.0 | **+10.0** |
| Starray (P145) | after driving | 15 °C | 25.0 | **+10.0** |
| Starray (P145) | after driving | 24 °C | 34.0 | **+10.0** |
| Starray (P145) | after a short trip | 19 °C | 29 | **+10** |
| EX5 (E245) | after driving | 22 °C | 32.0 | **+10.0** |
| Starray (P145) | **parked for hours** | 19.7 °C | 10 | **−9.7** |

Five of the six are exactly +10.0, on two platforms; the sixth went ten degrees
the **other** way on a car that had stood for hours. A blanket correction would
have turned that reading into 0 °C, so the value is **passed through untouched**.
The exception is a reading the car itself disowns: the EX2 and the E2 send
`exteriorTempValidity`, and while it is false the entity reads **unknown** - those
cars published 110-131 °C on mild days with the flag false
([#24](https://github.com/YossiKon/geely-connect/issues/24),
[#72](https://github.com/YossiKon/geely-connect/issues/72)).

What you can do:

- **If you have measured your own car** against its cluster and the offset is
  consistent, set **Exterior temperature offset** under
  [Configure](#%EF%B8%8F-changing-settings-later).
- **On a car that has stood a while, the tire temperatures are a better ambient
  proxy** - they come from the same TPMS sensors as the pressures. A drive warms
  them, though.
- **For automations that need real outside air**, use one of Home Assistant's
  [weather integrations](https://www.home-assistant.io/integrations/#weather).

### Inside temperature

Nobody has reported the cabin reading being wrong, and it holds up in the same
diagnostics that condemn the outside one. It updates on the same poll as
everything else, so a parked car's cabin reading ages with the rest of the data.

---

## 📁 Repository structure

```
custom_components/geely_connect/   the integration itself (what gets installed)
├── brand/                         icon.png / logo.png shown in the HA UI
├── translations/                  the setup's texts, a file for each language
├── geely-card.js                  the built-in dashboard cards
├── geely-card-3d.js               the 3D card's model, drawing and words
├── geely-card-form.js            the form for a card's options in the card editor
├── geely-card-charger.js         the home charger panel, loaded only when `charger:` is set
├── card_words/                    the cards' other languages, a file each
├── manifest.json                  integration metadata
└── *.py                           platforms, API client, config flow, …
automations/                       ready-to-paste automations
blueprints/automation/             the same ideas as importable blueprints
blueprints/script/                 rapid warm / cool including the seats, a one-off departure
dashboards/                        full dashboards (paste in the Raw configuration editor)
android-widgets/                   home-screen widget templates for the companion app
docs/                              regional setup notes, the control guide and the card screenshots
hacs.json                          Marketplace and HACS metadata
```

Since Home Assistant 2026.3 a custom integration serves its own brand images from
`brand/`, so no `home-assistant/brands` submission is needed; older versions
simply ignore the folder.

---

## 📜 License & credits

The reverse-engineered Geely protocol and vehicle field mappings are derived
from [`nitaybz/geely-global-ha`](https://github.com/nitaybz/geely-global-ha)
under the MIT License - the protocol research that made any of this possible.
That credit and the full license text are in `NOTICE.txt`.

Everything built on top of it is original work under MIT (see `LICENSE`):

- **Transport and security** - strict CA validation with allowlisted public-key
  pinning, a persistent pin store, log and diagnostics redaction, CR/LF request
  guards, owner-only key storage and identifier validation (see
  [Security](#-security))
- **Multi-region support** - EU, North-American and APAC backends with
  per-vehicle region detection, the UAE with owner-supplied app keys, and a
  clear error for regions with no public credentials
- **Adaptive polling** - Super Eco / Eco / Normal / Live profiles with idle
  back-off and quiet hours, and Manual, which matters because Geely allows one
  session per account
- **Proximity Lock** - a phone as the car's key, by its place in Home Assistant
- **Computed sensors** - efficiency, trip distance and charge-completion time,
  none of which the car reports directly, and range-at-full-charge
- **Setup and upkeep** - options flow, config-entry migrations, diagnostics,
  tyre-pressure unit choice, and the setup and the cards in thirty languages
- **Ready-made dashboards** - cards, views, blueprints, automations and
  home-screen widgets

Unofficial, provided "as is" with no warranty. Not affiliated with Geely or
ECARX. Remote commands are used at your own risk.
