# Home-screen widgets (Android companion app)

These are **not** dashboard cards. They go in the Home Assistant **companion
app's Template widget**, which puts a live line of text on your phone's home
screen.

The cards this integration installs (`custom:geely-card` and its siblings) and
the YAML under [`dashboards/`](../dashboards/) belong on a dashboard. Pasting
dashboard YAML into a Template widget shows you the YAML itself as text - the
widget field takes a **Jinja template**, nothing else.

On iOS there is no Template widget, so the `.jinja` templates here are for
Android. The nearest iOS widget is the Lock Screen **Details** widget, with up
to three template lines that Home Assistant renders only for an administrator
account.

## Adding one

1. Long-press your Android home screen → **Widgets** → **Home Assistant** →
   **Template widget**.
2. Drop it where you want it. If the app has more than one Home Assistant
   server, pick yours.
3. Open one of the `.jinja` files here, copy **the whole file**, and paste it
   into the **Template** field.
4. Search-replace `my_geely_ex5` with your own entity suffix - find it under
   Settings → Devices & Services → Geely Connect → your car; ids look like
   `sensor.my_geely_ex5_battery`.
5. Set **Widget text size** (12-16 reads well) and a theme, then tap
   **Add widget** (**Update widget** when you are changing one already on
   the home screen).

A template you have pasted does not follow an update. To take a newer one, note
the numbers you changed, paste the file again and replace the suffix again.

## Making it actually do something

**A Template widget only displays** - that is a limit of the companion app, not
of the template. Nothing written in the Template field can lock a door. There is
no single widget that shows a rich status *and* carries buttons, so pick one of
these two:

### Option A - one shortcut that opens a full control card

The most capable option, and a single icon on your home screen.

1. Put the built-in **Geely Card** (`type: custom:geely-card`) on a dashboard
   view of its own - lock and unlock, rapid warming and cooling, battery, and
   full status, all interactive.
2. In the companion app: **Settings → Companion app → Manage shortcuts** → add a
   shortcut pointing at that view's path.
3. The shortcut appears on your home screen. One tap opens straight into the
   card - no navigating.

Put the `all-in-one.jinja` Template widget next to it and you have a glanceable
status plus one tap to every control.

### Option B - a row of Action button widgets

Long-press your Android home screen → **Widgets** → **Home Assistant** →
**Action button**. One widget per action, each with its own icon and label.
Sat in a row under the Template widget they read as one block.

[`scripts.yaml`](scripts.yaml) here has one script per button. Paste it into
your `<config>/scripts.yaml`, reload scripts, then point each Action button
widget at **action** `script.turn_on`, **entity** `script.geely_…` (the label
and icon on the home screen are the ones you give the widget):

| Script | Does |
|---|---|
| `script.geely_lock_toggle` | Locks if unlocked, unlocks if locked - one button for both |
| `script.geely_lock` / `script.geely_unlock` | Separate buttons, if you prefer no ambiguity |
| `script.geely_rapid_warm` | Rapid warming, one press |
| `script.geely_rapid_cool` | Rapid cooling, one press |
| `script.geely_climate_off` | Climate off |
| `script.geely_find_car` | Horn and lights |
| `script.geely_refresh` | Pull fresh data now |

Every script but the find-car and refresh ones waits 8 seconds after the
command and then refreshes, so the Template widget above catches up instead of
showing the old state. The toggle refuses to act when the lock state is unknown
rather than guessing - an unlock you did not mean is the worse mistake.

On Android, the Action button widget has a **Require authentication**
checkbox. Tick it on the widgets for `script.geely_unlock`,
`script.geely_lock_toggle` and `script.geely_rapid_cool` (rapid cooling can
ask the car to open the windows a crack), and on any other that unlocks or
opens the car (the list in the iOS part below): the app then asks for the
phone's screen lock (PIN, pattern or password) or biometrics before it runs
the action, and sends nothing when that is cancelled or fails. It guards that
widget's tap only - the action itself, run from a dashboard or an automation,
does not ask.

The Android app's Quick Settings tiles and device controls can also run a
script, lock or unlock a lock, press a button, open or close a cover and
flip a switch with one tap (the companion docs on
[Quick Settings](https://companion.home-assistant.io/docs/integrations/android-quick-settings)
and
[device controls](https://companion.home-assistant.io/docs/integrations/android-device-controls)).
Turn on **Requires unlocked device** on any tile that unlocks or opens the
car: a locked phone then asks to be unlocked before the tile acts.

On Android 13 and later, built-in device controls can be used while the
phone is locked once the phone's lock-screen settings allow device controls
there, and the app (2026.11.1) lets every entity be used that way until it
is unticked in **Settings** > **Companion app** > **Manage device controls**.
Untick there everything that unlocks or opens the car (the list in the iOS
part below), or keep it off device controls - the only choice below Android
13, where the app has no such list. In **Dashboard** mode (Android 14 and
later) there is no list either: once the phone's lock-screen settings allow
device controls, the app opens the whole dashboard over the lock screen, so
pick **Built-in**, or leave those settings off.

The Android app's **Entity state** widget, on the companion docs'
[Android widgets page](https://companion.home-assistant.io/docs/integrations/android-widgets),
can act on what it shows with one tap too, and has no authentication
option. With its **Tap action** on **Toggle**, a tap unlocks a locked lock,
presses a button, opens or closes a cover, flips a switch or runs a script,
and the app (2026.11.1) picks **Toggle** whenever one of those is chosen in
the widget's entity field. On a lock screen that holds widgets (Android 16),
that tap acts without an unlock. Set **Tap action** to **Refresh** on any
Entity state widget that shows something that unlocks or opens the car (the
list in the iOS part below).

On iOS, these run with one tap, and the
[iOS widgets page](https://companion.home-assistant.io/docs/integrations/ios-widgets)
lists no authentication or confirmation option for any of them:

- the **Scripts** widget, and the **Run Script** option of the **Details**
  and **Gauge** widgets;
- a tile's icon in the **Entities** and **Common Controls** widgets, which
  runs a script, locks or unlocks a lock, presses a button, opens or
  closes a cover, or turns a switch on or off. Common Controls picks its
  entities from your usage; its **Exclude domains** keeps a whole domain,
  such as `script` or `lock`, off it.

The app's iOS 18 controls - in Control Center, on the Lock Screen and on
the Action button - also run a script, press a button, open or close a
cover or flip a switch with one tap, and the app (2026.12.0) asks for no
authentication before any of them.

Keep everything that unlocks or opens the car - `script.geely_unlock`,
`script.geely_lock_toggle`, `script.geely_rapid_cool` (rapid cooling can
ask the car to open the windows a crack), and the car's
**Doors** lock, **Unlock Trunk** and **Unlock Frunk** buttons, **All
Windows** and **Sunroof** covers, and **Window Ventilation** switch - off
all of these. In a **Custom** widget,
an item with **Require confirmation** on asks "Are you sure?" before its
action runs - that stops a stray tap, but does not check who is holding the
phone.

## What's here

| File | Shows | Fits |
|---|---|---|
| **`all-in-one.jinja`** | ⭐ Everything below in one widget | 4×3 |
| `status.jinja` | Lock, battery, range, charging, anything open, data age | 4×2 |
| `battery.jinja` | Battery and range, with charging progress and finish time | 2×2 |
| `attention.jinja` | Nothing at all unless something needs you | 4×1 |
| `one-line.jinja` | A single line, for a narrow widget | 2×1 |

Start with **`all-in-one.jinja`** - one widget, everything in it:

```
🔒 Locked · 58% · 247 km
█████░░░░░
⚡ Full at 13:46 · in 1h 35m
✅ All shut
🛞 RR 26.5 psi · 🔧 service in 12d
5 min ago · 4646 km total
```

The warning line only appears when there is something to warn about. Each
section is independent - on a smaller widget, delete a whole `SECTION` block.

## Formatting notes

The companion app renders a small subset of HTML, so `<b>`, `<i>` and `<br>`
work and markdown does not. Every template guards its values, so a car that has
not reported yet is described in words rather than printing `unknown`.

The templates call `now()`, which makes Home Assistant re-render them every
minute - so "in about 40 minutes" and "updated 3 minutes ago" stay honest with
no automation behind them.
