/* Geely Connect dashboard cards.
 *
 * Six custom Lovelace cards, served and registered automatically by the
 * integration - no HACS frontend package, no resource to add by hand:
 *
 *   type: custom:geely-card           the full cockpit
 *   type: custom:geely-card-compact   key numbers + key actions
 *   type: custom:geely-card-top       the car from above
 *   type: custom:geely-card-3d        the car in 3D (drawn by geely-card-3d.js)
 *   type: custom:geely-card-mini      a small square
 *   type: custom:geely-card-strip     one row
 *
 * Zero-config: with a single Geely vehicle the cards find their entities on
 * their own (by the integration's platform). With several cars, point the
 * card at one:
 *
 *   type: custom:geely-card
 *   prefix: my_geely_ex5     # the entity slug, e.g. sensor.<prefix>_battery
 *
 * Design language: automotive instrument cluster. A painted generic-EV
 * illustration (drawn inline - no external assets), ultra-light oversized
 * numerals, letter-spaced micro-labels, hairline dividers, one electric
 * accent that follows the car's state (teal while charging, amber on
 * warnings). Open doors light amber markers on the car itself. Actions that
 * open the car (unlock, trunk, frunk, opening the windows or the sunroof) arm
 * on first tap and fire on a second one at least CONFIRM_GAP_MS later, so a
 * stray touch on a wall tablet cannot open the car.
 */
"use strict";

(() => {
  /* Every entity suffix the cards may touch, longest first so a longer
   * suffix always wins the match (_12v_battery before _battery). */
  const SUFFIXES = [
    "scheduled_charging_start", "scheduled_charging_end", "engine_coolant_temperature",
    "range_at_full_charge", "interior_temperature", "exterior_temperature",
    "time_to_full_charge", "average_consumption", "window_ventilation",
    "distance_to_service", "days_to_service", "last_updated",
    "scheduled_charging", "charger_connection", "tire_front_right",
    "tire_front_left", "tire_rear_right", "door_rear_right", "charging_power",
    "seat_heat_passenger", "seat_vent_passenger", "seat_heat_driver",
    "seat_vent_driver", "sunshade", "all_windows", "g_clean", "parking_comfort",
    "steering_wheel_heat",
    // Read for the driving lock, so a renamed one has to resolve as well: left
    // unresolved, a car on its park brake read as driving the moment the engine
    // ran, and every control locked during remote climate (#72).
    "park_brake_engaged",
    // Read for the photo's charge port and the top view's cable (#129), so a
    // renamed one has to resolve too.
    "plugged_in_reported",
    "tire_rear_left", "door_rear_left", "combined_range", "charge_complete",
    "charge_voltage", "electric_range", "charge_current", "door_passenger",
    "charger_plug", "total_mileage", "refresh_data", "unlock_trunk",
    // The Frunk button is drawn only where the car has this one (#135), so a
    // renamed one has to resolve too, or the button would vanish with it.
    "unlock_frunk",
    "door_driver", "12v_battery", "trip_meter", "fuel_level", "fuel_range",
    "location",
    // "Fuel Level Percent" by its name; looked for by its key, fuel_level_pct,
    // it was on no hybrid's card.
    "fuel_level_percent",
    "pack_power", "efficiency", "find_car", "connected", "defrost", "sunroof",
    // Average Speed and Engine Speed both produce ids ending in "_speed", and
    // Engine State is read for the driving lock, so all three are listed: the
    // sort below is longest-first, which is what stops a renamed trip-average
    // entity resolving as the live speed and pinning every card to "Driving".
    // These are entity-id spellings, not the definition keys - the sensors set
    // has_entity_name, so the id comes from the friendly name ("Average Speed"
    // is keyed `avg_speed` and lands at `..._average_speed`).
    "average_speed", "engine_speed", "engine_state",
    "charging", "climate", "battery", "trunk", "doors", "speed", "hood",
  ].sort((a, b) => b.length - a.length);

  /* Markets that drive on the left put the driver's door on the RIGHT of a
   * top-down drawing. The car's own door sensors are role-named (driver /
   * passenger), so the top view must know which side the role sits on. */
  const RHD_COUNTRIES = new Set([
    "AU", "BD", "BN", "BT", "BW", "CY", "FJ", "GB", "GY", "HK", "ID", "IE",
    "IN", "JM", "JP", "KE", "LK", "LS", "MO", "MT", "MU", "MV", "MW", "MY",
    "MZ", "NA", "NP", "NZ", "PG", "PK", "SG", "SR", "SZ", "TH", "TT", "TZ",
    "UG", "ZA", "ZM", "ZW",
  ]);

  /* Where English-speakers call it a boot rather than a trunk. Not the same
   * list as RHD_COUNTRIES - India drives on the left and says boot, the
   * Philippines drives on the right and says trunk - so it is its own set.
   * Only the card's own wording; the entity keeps its name. */
  const BOOT_COUNTRIES = new Set([
    "AU", "BD", "BW", "CY", "FJ", "GB", "GH", "GY", "HK", "IE", "IN", "JM",
    "KE", "LK", "LS", "MT", "MU", "MW", "MY", "NA", "NG", "NP", "NZ", "PG",
    "PK", "SG", "SZ", "TT", "TZ", "UG", "ZA", "ZM", "ZW",
  ]);

  /* Engine-state readings that mean the car is live. Mirrors _ENGINE_RUNNING in
   * __init__.py, plus "running" as the mapped display value the sensor shows. */
  const DRIVING_STATES = new Set([
    "engine_running", "running", "on", "1", "true",
  ]);

  /* Folded into every card's change signature on top of its own list, because
   * the driving banner is drawn for all of them by the base class. */
  /* Wait after a command before another may be sent, in seconds. Long enough
   * that a second tap does not arrive while the car is still executing the
   * first, short enough that the card does not feel broken. `cooldown:` in the
   * card config overrides it, and 0 turns the wait off. */
  /* Where "navigate to the car" can send you. Requested per app - Apple Maps on
   * #26, HERE WeGo on #27, the latter with the URL its own user had already
   * worked out - so it is a list rather than a fixed pair, and asking for a
   * fifth is a one-line change.
   *
   * No travel mode is sent unless `nav_travel:` asks for one: each app then uses
   * its own default. Guessing is wrong in both directions - you walk to a car
   * parked round the corner and drive to one left at the airport - and the app
   * knows better than the card does.
   *
   * `locate` is the other link each app offers: the car as a pin on the map,
   * no route (#87, `nav_mode: locate`). Each one is the app's documented
   * show-a-place URL. Apple's `place?coordinate=` needs iOS 18.4 or later,
   * because the older scheme has no way to ask for just a pin.
   */
  const NAV_APPS = {
    maps: {
      label: "Maps",
      url: (at, mode) => "https://www.google.com/maps/dir/?api=1&destination=" + at
        + (mode ? "&travelmode=" + encodeURIComponent(mode) : ""),
      locate: (at) => "https://www.google.com/maps/search/?api=1&query=" + at,
    },
    waze: {
      // Waze navigates by car by definition; it has no walking mode to pass.
      label: "Waze",
      url: (at) => "https://www.waze.com/ul?ll=" + at + "&navigate=yes",
      locate: (at) => "https://www.waze.com/ul?ll=" + at,
    },
    apple: {
      label: "Apple Maps",
      url: (at, mode) => "https://maps.apple.com/?daddr=" + at
        + (mode === "walking" ? "&dirflg=w"
          : mode === "transit" ? "&dirflg=r"
          : mode ? "&dirflg=d" : ""),
      locate: (at) => "https://maps.apple.com/place?coordinate=" + at,
    },
    here: {
      // share.here.com opens the HERE WeGo app when it is installed and the web
      // map when it is not. `m=w` is its walking flag; `/l/` is a location
      // where `/r/` is a route.
      label: "HERE",
      url: (at, mode) => "https://share.here.com/r/" + at
        + (mode === "walking" ? "?m=w" : mode ? "?m=d" : ""),
      locate: (at) => "https://share.here.com/l/" + at,
    },
  };

  /* Unchanged for anyone who has not asked: two links, not four. */
  const DEFAULT_NAV = ["maps", "waze"];

  /* Own keys only: `buttons: [constructor]` must not find Object's. */
  const IS_NAV = (k) => Object.prototype.hasOwnProperty.call(NAV_APPS, k);

  /* The button lights with the switch, which reads the car's own state since
   * #45. A car whose payload lacks the field - a Geely EM entry reads no state
   * block - leaves the switch unknown and the button unlit. */
  const PCOMFORT_HINT = "Parking Comfort: shows the car's Camping mode; the "
    + "remote on/off has not yet been seen to change a car.";

  /* These two buttons fire the car's own Rapid Warming / Rapid Cooling presets,
   * not a plain "start heating". Labelled Heat and Cool they read as the latter -
   * an owner said so: "I initially thought heat just turned on heating, not rapid
   * heating" (#29). So the label says rapid and the tooltip says what that
   * actually does to the car. */
  const RAPID_HEAT_HINT = "Rapid warming: the car's own preset - drives the "
    + "setpoint to its maximum and heats both front seats, plus the steering "
    + "wheel where fitted";
  /* Read off the card by an owner who compared it with their car's screen and
   * reported the integration as wrong by a factor of two (#50). Both numbers
   * were right: this row is the average since the car was new, and a car
   * screen almost always shows the current trip. A real payload has the two
   * 48% apart in the same poll. The label now says which one this is, and the
   * tooltip says where the other one lives. */
  const LIFETIME_HINT = "Average since the car was new. Your car's screen "
    + "usually shows the current trip instead, which reads lower - that is "
    + "the Trip Consumption entity, not this one.";
  const RAPID_COOL_HINT = "Rapid cooling: the car's own preset - drives the "
    + "setpoint to its minimum, ventilates both front seats and cracks the windows";
  /* The steering-wheel command is a capture of the official app's own button,
   * confirmed on a real car to turn the wheel on. Its status field is slow to
   * catch up, so the switch holds its requested state briefly (optimistic). */
  const SWHEEL_HINT = "Steering wheel heating on / off. Confirmed on a real "
    + "car; the reading is slow, so the button holds its state for a moment.";

  /* Card UI strings, bundled here because a custom `card` translation
   * category is never fetched into the Home Assistant frontend store -
   * only the fixed set it knows about (config, options, entity, state,
   * services, selector, exceptions, title...) - so `hass.localize()` would
   * silently return "" for every key here. Lovelace cards that ship their
   * own translations (mushroom, mini-graph-card, ...) all bundle strings
   * this way instead. `_t()` below picks the dictionary by the frontend's
   * own language, falling back to English, then to the coded fallback.
   * More languages come in files of their own (MORE_WORDS). */
  const STR = {
    en: {
      "action.charging": "Charging",
      "action.climate": "Climate",
      "action.close": "Close",
      "action.confirm_tap": "sure?",
      "action.defrost": "Defrost",
      "action.find": "Find",
      "action.frunk": "Frunk",
      "action.lock": "Lock",
      "action.open": "Open",
      "action.rapid_cool": "Rapid cool",
      "action.rapid_heat": "Rapid heat",
      "action.schedule": "Schedule",
      "action.start_charging": "Start charging",
      "action.stop_charging": "Stop charging",
      "action.sync": "Sync",
      "action.unlock": "Unlock",
      "action.vent": "Vent",
      "boot.boot": "Boot",
      "boot.trunk": "Trunk",
      "chip.charge_ready": "Ready {at} · {left} left",
      "chip.climate_on": "Climate on",
      "chip.driving": "Driving",
      "chip.locked": "Locked",
      "chip.n_open": "{count} open",
      "chip.parked": "Parked",
      "chip.plugged_in": "Plugged in",
      "chip.unlocked": "Unlocked",
      "label.battery_fuel_pct": "{batt}% · {fuel}% fuel",
      "label.driver": "Driver",
      "label.electric_range": "Electric range",
      "label.end": "End",
      "label.ev_short": "{n} EV",
      "label.fresh_air": "Fresh air",
      "label.fuel_short": "{n} fuel",
      "label.hood": "Hood",
      "label.inside": "inside",
      "label.maps": "Maps",
      "label.parking_comfort": "Parking comfort",
      "label.passenger": "Passenger",
      "label.range": "Range",
      "label.seat_cooling": "Seat cooling",
      "label.seat_heat": "Seat heat",
      "label.shade": "Shade",
      "label.start": "Start",
      "label.sunroof": "Sunroof",
      "label.windows": "Windows",
      "label.synced": "Synced {time}",
      "label.temp_in": "{temp}° in",
      "label.temp_out": "{temp}° out",
      "label.wheel_heat": "Wheel heat",
      "level.high": "High",
      "level.low": "Low",
      "level.medium": "Medium",
      "level.off": "Off",
      "row.battery_12v": "12 V battery",
      "row.charger": "Charger",
      "row.combined_range": "Combined range",
      "row.complete_at": "Complete at",
      "row.efficiency": "Efficiency",
      "row.engine": "Engine",
      "row.fuel_level": "Fuel level",
      "row.fuel_range": "Fuel range",
      "row.lifetime_avg": "Lifetime avg",
      "row.odometer": "Odometer",
      "row.pack_power": "Pack power",
      "row.power": "Power",
      "row.range_at_full": "Range at 100%",
      "row.schedule": "Schedule",
      "row.schedule_off": "{range} (off)",
      "row.service_in": "Service in",
      "row.time_to_full": "Time to full",
      "row.trip_meter": "Trip meter",
      "section.charging": "Charging",
      "section.fuel": "Fuel",
      "section.locate": "Where the car is",
      "section.navigate": "Navigate to the car",
      "section.seat_cooling": "Seat cooling",
      "section.seat_heating": "Seat heating",
      "section.tires": "Tires",
      "section.trip_health": "Trip & health",
      "state.engine_off": "Off",
      "state.engine_running": "Running",
      "state.locking": "Locking",
      "state.unavailable": "Unavailable",
      "state.unknown": "Unknown",
      "state.unlocking": "Unlocking",
      "state.unplugged": "Disconnected",
      "status.charging_line": "Charging{power}",
      "status.driving_body": "Remote actions are unavailable until the car is parked",
      "status.driving_line": "Driving{speed}",
      "status.driving_locked": "Driving · actions locked",
      "status.driving_title": "Driving",
      "status.n_openings_open": "{count} opening{plural} open",
      "status.no_vehicle_body": "No Geely vehicle found. Set <code>prefix:</code> to your entity slug, e.g. <code>my_geely_ex5</code> for <code>sensor.my_geely_ex5_battery</code>.",
      "status.no_vehicle_title": "Geely Connect",
      "status.parked_locked": "Parked · Locked",
      "status.tire_low": "Tire pressure low",
      "status.tire_flat": "Puncture · check tire",
      "status.render_failed": "Render failed: {error}",
      "time.hours_minutes": "{h}h {m}m",
      "time.minutes": "{m}m",
      "tooltip.charging_toggle": "Start / stop charging",
      "tooltip.cooler": "Cooler",
      "tooltip.cover_close": "Close {label}",
      "tooltip.cover_open": "Open {label}",
      "tooltip.fresh_air": "Fresh air (G-Clean)",
      "tooltip.lifetime_avg": "Average since the car was new. Your car's screen usually shows the current trip instead, which reads lower - that is the Trip Consumption entity, not this one.",
      "tooltip.navigate_with": "Navigate to the car with {app}",
      "tooltip.open_the_full_card": "Open the full card",
      "tooltip.parking_comfort": "Parking Comfort: shows the car's Camping mode; the remote on/off has not yet been seen to change a car.",
      "tooltip.rapid_cool": "Rapid cooling: the car's own preset - drives the setpoint to its minimum, ventilates both front seats and cracks the windows",
      "tooltip.rapid_heat": "Rapid warming: the car's own preset - drives the setpoint to its maximum and heats both front seats, plus the steering wheel where fitted",
      "tooltip.schedule_toggle": "Scheduled charging on / off",
      "tooltip.show_in": "Show the car in {app}",
      "tooltip.trunk_release": "Unlocks the {word} latch - it does not open the {word} electrically. Lift it by hand, or use the key fob, within a few seconds before it re-locks itself. If it does not lift, try the button on the {word}.",
      "tooltip.warmer": "Warmer",
      "tooltip.wheel_heat": "Steering wheel heating on / off. Confirmed on a real car; the reading is slow, so the button holds its state for a moment.",
      "tooltip.windows_menu": "Open or close the windows",
      "topview.closed": "Closed",
      "topview.open": "Open",
      "topview.unknown": "—",
      "topview.tire_low": "LOW",
      "toast.command": "Command",
      "toast.retry_dropped": "{command} was not retried: another command was sent",
      "toast.retry_driving": "{command} was not retried: the car is being driven",
      "toast.busy": "{command} was not carried out: the car is still busy with the previous command. Try again in about a minute",
      "topview.tire_flat": "FLAT",
      "section.home_charger": "Home charger",
      "charger.available": "Available",
      "charger.plugged": "Plugged",
      "charger.charging": "Charging",
      "charger.finished": "Finished",
      "charger.fault": "Fault",
      "charger.start": "Start",
      "charger.stop": "Stop",
      "charger.ask_start": "Start the home charger?",
      "charger.ask_stop": "Stop the home charger?",
      "charger.power": "Power",
      "charger.energy": "Session",
      "charger.current": "Current",
    },
    th: {
      "action.charging": "ชาร์จ",
      "action.climate": "แอร์",
      "action.close": "ปิด",
      "action.confirm_tap": "แน่ใจ?",
      "action.defrost": "ไล่ฝ้า",
      "action.find": "ค้นหา",
      "action.frunk": "กระโปรงหน้า",
      "action.lock": "ล็อก",
      "action.open": "เปิด",
      "action.rapid_cool": "เย็นเร็ว",
      "action.rapid_heat": "อุ่นเร็ว",
      "action.schedule": "ตั้งเวลา",
      "action.start_charging": "เริ่มชาร์จ",
      "action.stop_charging": "หยุดชาร์จ",
      "action.sync": "ซิงก์",
      "action.unlock": "ปลดล็อก",
      "action.vent": "ระบายอากาศ",
      "boot.boot": "กระโปรงท้าย",
      "boot.trunk": "ท้ายรถ",
      "chip.charge_ready": "ชาร์จเสร็จ {at} · เหลือ {left}",
      "chip.climate_on": "แอร์เปิดอยู่",
      "chip.driving": "กำลังขับ",
      "chip.locked": "ล็อกแล้ว",
      "chip.n_open": "เปิดอยู่ {count} จุด",
      "chip.parked": "จอดอยู่",
      "chip.plugged_in": "เสียบปลั๊กอยู่",
      "chip.unlocked": "ปลดล็อกแล้ว",
      "label.battery_fuel_pct": "{batt}% · {fuel}% น้ำมัน",
      "label.driver": "คนขับ",
      "label.electric_range": "ระยะวิ่งไฟฟ้า",
      "label.end": "สิ้นสุด",
      "label.ev_short": "{n} ไฟฟ้า",
      "label.fresh_air": "อากาศบริสุทธิ์",
      "label.fuel_short": "{n} น้ำมัน",
      "label.hood": "ฝากระโปรง",
      "label.inside": "ภายใน",
      "label.maps": "แผนที่",
      "label.parking_comfort": "โหมดจอดสบาย",
      "label.passenger": "ผู้โดยสาร",
      "label.range": "ระยะวิ่ง",
      "label.seat_cooling": "เบาะระบายความร้อน",
      "label.seat_heat": "เบาะทำความร้อน",
      "label.shade": "ม่านบังแดด",
      "label.start": "เริ่ม",
      "label.sunroof": "ซันรูฟ",
      "label.windows": "กระจก",
      "label.synced": "ซิงก์แล้ว {time}",
      "label.temp_in": "{temp}° ภายใน",
      "label.temp_out": "{temp}° ภายนอก",
      "label.wheel_heat": "พวงมาลัยอุ่น",
      "level.high": "สูง",
      "level.low": "ต่ำ",
      "level.medium": "กลาง",
      "level.off": "ปิด",
      "row.battery_12v": "แบตเตอรี่ 12 โวลต์",
      "row.charger": "เครื่องชาร์จ",
      "row.combined_range": "ระยะวิ่งรวม",
      "row.complete_at": "ชาร์จเสร็จเมื่อ",
      "row.efficiency": "ประสิทธิภาพ",
      "row.engine": "เครื่องยนต์",
      "row.fuel_level": "ระดับน้ำมัน",
      "row.fuel_range": "ระยะวิ่งน้ำมัน",
      "row.lifetime_avg": "ค่าเฉลี่ยตลอดอายุ",
      "row.odometer": "เลขไมล์",
      "row.pack_power": "กำลังแพ็คแบตเตอรี่",
      "row.power": "กำลังไฟ",
      "row.range_at_full": "ระยะวิ่งเมื่อชาร์จเต็ม 100%",
      "row.schedule": "ตารางเวลา",
      "row.schedule_off": "{range} (ปิดใช้งานอยู่)",
      "row.service_in": "ครบกำหนดบริการใน",
      "row.time_to_full": "เวลาชาร์จเต็ม",
      "row.trip_meter": "เลขไมล์ทริป",
      "section.charging": "การชาร์จ",
      "section.fuel": "น้ำมัน",
      "section.locate": "ตำแหน่งของรถ",
      "section.navigate": "นำทางไปยังรถ",
      "section.seat_cooling": "เบาะระบายความร้อน",
      "section.seat_heating": "เบาะทำความร้อน",
      "section.tires": "ยาง",
      "section.trip_health": "ทริปและสุขภาพรถ",
      "state.engine_off": "ดับอยู่",
      "state.engine_running": "กำลังทำงาน",
      "state.locking": "กำลังล็อก",
      "state.unavailable": "ไม่พร้อมใช้งาน",
      "state.unknown": "ไม่ทราบสถานะ",
      "state.unlocking": "กำลังปลดล็อก",
      "state.unplugged": "ไม่ได้เสียบปลั๊ก",
      "status.charging_line": "กำลังชาร์จ{power}",
      "status.driving_body": "สั่งงานระยะไกลไม่ได้จนกว่ารถจะจอด",
      "status.driving_line": "กำลังขับ{speed}",
      "status.driving_locked": "กำลังขับ · คำสั่งถูกล็อก",
      "status.driving_title": "กำลังขับ",
      "status.n_openings_open": "เปิดอยู่ {count} จุด",
      "status.no_vehicle_body": "ไม่พบรถ Geely ตั้งค่า <code>prefix:</code> เป็นชื่อเอนทิตีของคุณ เช่น <code>my_geely_ex5</code> สำหรับ <code>sensor.my_geely_ex5_battery</code>",
      "status.no_vehicle_title": "Geely Connect",
      "status.parked_locked": "จอดอยู่ · ล็อกแล้ว",
      "status.tire_low": "ลมยางต่ำ",
      "status.tire_flat": "ยางรั่ว · ตรวจสอบยาง",
      "status.render_failed": "แสดงผลไม่สำเร็จ: {error}",
      "time.hours_minutes": "{h}ชม. {m}นาที",
      "time.minutes": "{m}นาที",
      "tooltip.charging_toggle": "เริ่ม / หยุดการชาร์จ",
      "tooltip.cooler": "เย็นลง",
      "tooltip.cover_close": "ปิด {label}",
      "tooltip.cover_open": "เปิด {label}",
      "tooltip.fresh_air": "อากาศบริสุทธิ์ (G-Clean)",
      "tooltip.lifetime_avg": "ค่าเฉลี่ยตั้งแต่รถยังใหม่ หน้าจอในรถมักแสดงค่าทริปปัจจุบันแทน ซึ่งจะน้อยกว่านี้ - นั่นคือเอนทิตี Trip Consumption ไม่ใช่ตัวนี้",
      "tooltip.navigate_with": "นำทางไปยังรถด้วย {app}",
      "tooltip.open_the_full_card": "เปิดการ์ดแบบเต็ม",
      "tooltip.parking_comfort": "โหมดจอดสบาย: แสดงสถานะโหมดแคมป์ของรถ ยังไม่พบว่าการสั่งเปิด/ปิดจากระยะไกลเปลี่ยนสถานะของรถได้",
      "tooltip.rapid_cool": "เย็นเร็ว: โหมดสำเร็จรูปของรถ ปรับอุณหภูมิไปที่ค่าต่ำสุด ระบายความร้อนเบาะคู่หน้าทั้งสองฝั่ง และเปิดกระจกเล็กน้อย",
      "tooltip.rapid_heat": "อุ่นเร็ว: โหมดสำเร็จรูปของรถ ปรับอุณหภูมิไปที่ค่าสูงสุดและอุ่นเบาะคู่หน้าทั้งสองฝั่ง รวมถึงพวงมาลัยในรุ่นที่มี",
      "tooltip.schedule_toggle": "ตั้งเวลาชาร์จ เปิด / ปิด",
      "tooltip.show_in": "แสดงตำแหน่งรถใน {app}",
      "tooltip.trunk_release": "ปลดล็อกสลัก{word} - ไม่ได้เปิด{word}ด้วยไฟฟ้า ยกขึ้นด้วยมือ หรือใช้กุญแจรีโมท ภายในไม่กี่วินาทีก่อนที่จะล็อกกลับเอง ถ้ายกไม่ขึ้น ลองกดปุ่มที่{word}",
      "tooltip.warmer": "อุ่นขึ้น",
      "tooltip.wheel_heat": "เปิด / ปิดพวงมาลัยไฟฟ้า ยืนยันแล้วบนรถจริง การอ่านค่าช้า ปุ่มจึงค้างสถานะไว้สักครู่",
      "tooltip.windows_menu": "เปิดหรือปิดกระจก",
      "topview.closed": "ปิด",
      "topview.open": "เปิด",
      "topview.unknown": "—",
      "topview.tire_low": "ต่ำ",
      "toast.command": "คำสั่ง",
      "toast.retry_dropped": "{command}: ไม่ได้ลองใหม่ เพราะมีการส่งคำสั่งอื่นไปแล้ว",
      "toast.retry_driving": "{command}: ไม่ได้ลองใหม่ เพราะกำลังขับอยู่",
      "toast.busy": "{command}: ไม่ได้ดำเนินการ เพราะรถยังทำคำสั่งก่อนหน้าอยู่ ลองอีกครั้งในอีกประมาณหนึ่งนาที",
      "topview.tire_flat": "แบน",
      "section.home_charger": "เครื่องชาร์จที่บ้าน",
      "charger.available": "พร้อมใช้",
      "charger.plugged": "เสียบอยู่",
      "charger.charging": "กำลังชาร์จ",
      "charger.finished": "เสร็จแล้ว",
      "charger.fault": "ขัดข้อง",
      "charger.start": "เริ่ม",
      "charger.stop": "หยุด",
      "charger.ask_start": "เริ่มเครื่องชาร์จที่บ้านไหม?",
      "charger.ask_stop": "หยุดเครื่องชาร์จที่บ้านไหม?",
      "charger.power": "กำลัง",
      "charger.energy": "รอบนี้",
      "charger.current": "กระแส",
    },
    it: {
      "action.charging": "Ricarica",
      "action.climate": "Clima",
      "action.close": "Chiudi",
      "action.confirm_tap": "sicuro?",
      "action.defrost": "Sbrinamento",
      "action.find": "Trova",
      "action.frunk": "Bagagliaio anteriore",
      "action.lock": "Blocca",
      "action.open": "Apri",
      "action.rapid_cool": "Raffreddamento rapido",
      "action.rapid_heat": "Riscaldamento rapido",
      "action.schedule": "Programma",
      "action.start_charging": "Avvia la ricarica",
      "action.stop_charging": "Ferma la ricarica",
      "action.sync": "Sincronizza",
      "action.unlock": "Sblocca",
      "action.vent": "Ventilazione",
      "boot.boot": "Portellone",
      "boot.trunk": "Bagagliaio",
      "chip.charge_ready": "Pronto {at} · {left} rimanenti",
      "chip.climate_on": "Clima acceso",
      "chip.driving": "In marcia",
      "chip.locked": "Bloccata",
      "chip.n_open": "{count} aperti",
      "chip.parked": "Parcheggiata",
      "chip.plugged_in": "Collegata",
      "chip.unlocked": "Sbloccata",
      "label.battery_fuel_pct": "{batt}% · {fuel}% carburante",
      "label.driver": "Guidatore",
      "label.electric_range": "Autonomia elettrica",
      "label.end": "Fine",
      "label.ev_short": "{n} elettrico",
      "label.fresh_air": "Aria fresca",
      "label.fuel_short": "{n} carburante",
      "label.hood": "Cofano",
      "label.inside": "interno",
      "label.maps": "Mappe",
      "label.parking_comfort": "Comfort parcheggio",
      "label.passenger": "Passeggero",
      "label.range": "Autonomia",
      "label.seat_cooling": "Ventilazione sedile",
      "label.seat_heat": "Riscaldamento sedile",
      "label.shade": "Tendina",
      "label.start": "Inizio",
      "label.sunroof": "Tettuccio",
      "label.synced": "Sincronizzato {time}",
      "label.temp_in": "{temp}° interno",
      "label.temp_out": "{temp}° esterno",
      "label.wheel_heat": "Riscaldamento volante",
      "label.windows": "Finestrini",
      "level.high": "Alto",
      "level.low": "Basso",
      "level.medium": "Medio",
      "level.off": "Spento",
      "row.battery_12v": "Batteria 12 V",
      "row.charger": "Caricatore",
      "row.combined_range": "Autonomia combinata",
      "row.complete_at": "Completa alle",
      "row.efficiency": "Efficienza",
      "row.engine": "Motore",
      "row.fuel_level": "Livello carburante",
      "row.fuel_range": "Autonomia carburante",
      "row.lifetime_avg": "Media complessiva",
      "row.odometer": "Contachilometri",
      "row.pack_power": "Potenza pacco batteria",
      "row.power": "Potenza",
      "row.range_at_full": "Autonomia al 100%",
      "row.schedule": "Programmazione",
      "row.schedule_off": "{range} (off)",
      "row.service_in": "Tagliando tra",
      "row.time_to_full": "Tempo a piena carica",
      "row.trip_meter": "Contachilometri parziale",
      "section.charging": "Ricarica",
      "section.fuel": "Carburante",
      "section.locate": "Dov'è l'auto",
      "section.navigate": "Naviga verso l'auto",
      "section.seat_cooling": "Ventilazione sedili",
      "section.seat_heating": "Riscaldamento sedili",
      "section.tires": "Pneumatici",
      "section.trip_health": "Viaggio e salute",
      "state.engine_off": "Spento",
      "state.engine_running": "Acceso",
      "state.locking": "Blocco in corso",
      "state.unavailable": "Non disponibile",
      "state.unknown": "Sconosciuto",
      "state.unlocking": "Sblocco in corso",
      "state.unplugged": "Scollegata",
      "status.charging_line": "In carica{power}",
      "status.driving_body": "I comandi remoti non sono disponibili finché l'auto non è parcheggiata",
      "status.driving_line": "In marcia{speed}",
      "status.driving_locked": "In marcia · comandi bloccati",
      "status.driving_title": "In marcia",
      "status.n_openings_open": "Aperture aperte: {count}",
      "status.no_vehicle_body": "Nessun veicolo Geely trovato. Imposta <code>prefix:</code> con il tuo suffisso entità, es. <code>my_geely_ex5</code> per <code>sensor.my_geely_ex5_battery</code>.",
      "status.no_vehicle_title": "Geely Connect",
      "status.parked_locked": "Parcheggiata · Bloccata",
      "status.tire_low": "Pressione pneumatici bassa",
      "status.tire_flat": "Foratura · controlla lo pneumatico",
      "status.render_failed": "Rendering non riuscito: {error}",
      "time.hours_minutes": "{h}h {m}min",
      "time.minutes": "{m}min",
      "tooltip.charging_toggle": "Avvia / interrompi la ricarica",
      "tooltip.cooler": "Più fresco",
      "tooltip.cover_close": "Chiudi {label}",
      "tooltip.cover_open": "Apri {label}",
      "tooltip.fresh_air": "Aria fresca (G-Clean)",
      "tooltip.lifetime_avg": "Media dall'acquisto dell'auto. Lo schermo dell'auto di solito mostra il viaggio corrente, che risulta più basso - quella è l'entità Consumo Viaggio, non questa.",
      "tooltip.navigate_with": "Naviga verso l'auto con {app}",
      "tooltip.open_the_full_card": "Apri la scheda completa",
      "tooltip.parking_comfort": "Comfort parcheggio: mostra la modalità Camping dell'auto; non si è ancora visto il comando remoto on/off cambiare nulla in un'auto.",
      "tooltip.rapid_cool": "Raffreddamento rapido: il preset dell'auto - porta il setpoint al minimo, ventila entrambi i sedili anteriori e abbassa leggermente i finestrini",
      "tooltip.rapid_heat": "Riscaldamento rapido: il preset dell'auto - porta il setpoint al massimo e riscalda entrambi i sedili anteriori, oltre al volante dove presente",
      "tooltip.schedule_toggle": "Ricarica programmata on / off",
      "tooltip.show_in": "Mostra l'auto in {app}",
      "tooltip.trunk_release": "Sblocca il fermo {word} - non lo apre elettricamente. Sollevalo a mano, o usa il telecomando, entro pochi secondi prima che si blocchi di nuovo da solo. Se non si solleva, prova a premere il pulsante sul {word}.",
      "tooltip.warmer": "Più caldo",
      "tooltip.wheel_heat": "Riscaldamento volante on / off. Confermato su un'auto reale; la lettura è lenta, quindi il pulsante mantiene lo stato per un momento.",
      "tooltip.windows_menu": "Apri o chiudi i finestrini",
      "topview.closed": "Chiuso",
      "topview.open": "Aperto",
      "topview.unknown": "—",
      "topview.tire_low": "BASSA",
      "toast.command": "Comando",
      "toast.retry_dropped": "{command}: nessun nuovo tentativo, è stato inviato un altro comando",
      "toast.retry_driving": "{command}: nessun nuovo tentativo, l'auto è in marcia",
      "toast.busy": "{command}: non eseguito, perché l'auto è ancora occupata con il comando precedente. Riprovare tra circa un minuto",
      "topview.tire_flat": "FORATA",
      "section.home_charger": "Caricatore di casa",
      "charger.available": "Disponibile",
      "charger.plugged": "Collegato",
      "charger.charging": "In carica",
      "charger.finished": "Completata",
      "charger.fault": "Guasto",
      "charger.start": "Avvia",
      "charger.stop": "Ferma",
      "charger.ask_start": "Avviare il caricatore di casa?",
      "charger.ask_stop": "Fermare il caricatore di casa?",
      "charger.power": "Potenza",
      "charger.energy": "Sessione",
      "charger.current": "Corrente",
    },
    bg: {
      "action.charging": "Зареждане",
      "action.climate": "Климатик",
      "action.close": "Затвори",
      "action.confirm_tap": "Сигурни?",
      "action.defrost": "Размразяване",
      "action.find": "Намери",
      "action.frunk": "Преден багажник",
      "action.lock": "Заключи",
      "action.open": "Отвори",
      "action.rapid_cool": "Бързо охлаждане",
      "action.rapid_heat": "Бързо затопляне",
      "action.schedule": "График",
      "action.start_charging": "Започни зареждане",
      "action.stop_charging": "Спри зареждането",
      "action.sync": "Обнови",
      "action.unlock": "Отключи",
      "action.vent": "Проветри",
      "boot.boot": "Багажник",
      "boot.trunk": "Багажник",
      "chip.charge_ready": "Готова в {at} · остават {left}",
      "chip.climate_on": "Климатик вкл.",
      "chip.driving": "В движение",
      "chip.locked": "Заключена",
      "chip.n_open": "{count} отворени",
      "chip.parked": "Паркирана",
      "chip.plugged_in": "Включен кабел",
      "chip.unlocked": "Отключена",
      "label.battery_fuel_pct": "{batt}% · {fuel}% гориво",
      "label.driver": "Шофьор",
      "label.electric_range": "Електрически пробег",
      "label.end": "Край",
      "label.ev_short": "{n} ел.",
      "label.fresh_air": "Свеж въздух",
      "label.fuel_short": "{n} гориво",
      "label.hood": "Преден капак",
      "label.inside": "Вътре",
      "label.maps": "Карти",
      "label.parking_comfort": "Комфорт при паркиране",
      "label.passenger": "Пътник",
      "label.range": "Пробег",
      "label.seat_cooling": "Охлаждане на седалка",
      "label.seat_heat": "Отопление на седалка",
      "label.shade": "Щора",
      "label.start": "Начало",
      "label.sunroof": "Люк",
      "label.windows": "Прозорци",
      "label.synced": "Обновено {time}",
      "label.temp_in": "{temp}° вътре",
      "label.temp_out": "{temp}° навън",
      "label.wheel_heat": "Отопление на волана",
      "level.high": "Високо",
      "level.low": "Ниско",
      "level.medium": "Средно",
      "level.off": "Изкл.",
      "row.battery_12v": "12V акумулатор",
      "row.charger": "Зарядно",
      "row.combined_range": "Общ пробег",
      "row.complete_at": "Готово в",
      "row.efficiency": "Ефективност",
      "row.engine": "Двигател",
      "row.fuel_level": "Ниво на горивото",
      "row.fuel_range": "Пробег с гориво",
      "row.lifetime_avg": "Среден (общо)",
      "row.odometer": "Километраж",
      "row.pack_power": "Мощност на батерията",
      "row.power": "Мощност",
      "row.range_at_full": "Пробег при 100%",
      "row.schedule": "График",
      "row.schedule_off": "{range} (изключен)",
      "row.service_in": "Обслужване след",
      "row.time_to_full": "До пълно зареждане",
      "row.trip_meter": "Дневен километраж",
      "section.charging": "Зареждане",
      "section.fuel": "Гориво",
      "section.locate": "Къде е колата",
      "section.navigate": "Навигация до колата",
      "section.seat_cooling": "Охлаждане на седалките",
      "section.seat_heating": "Отопление на седалките",
      "section.tires": "Гуми",
      "section.trip_health": "Пътуване и състояние",
      "state.engine_off": "Изключен",
      "state.engine_running": "Работи",
      "state.locking": "Заключва се",
      "state.unavailable": "Недостъпно",
      "state.unknown": "Неизвестно",
      "state.unlocking": "Отключва се",
      "state.unplugged": "Изключен кабел",
      "status.charging_line": "Зарежда{power}",
      "status.driving_body": "Дистанционните команди са недостъпни, докато колата не бъде паркирана",
      "status.driving_line": "В движение{speed}",
      "status.driving_locked": "В движение · командите са заключени",
      "status.driving_title": "В движение",
      "status.n_openings_open": "Отворени: {count}",
      "status.no_vehicle_body": "Не е намерен автомобил Geely. Задайте <code>prefix:</code> с идентификатора на обектите си, напр. <code>my_geely_ex5</code> за <code>sensor.my_geely_ex5_battery</code>.",
      "status.no_vehicle_title": "Geely Connect",
      "status.parked_locked": "Паркирана · Заключена",
      "status.tire_low": "Ниско налягане в гумите",
      "status.tire_flat": "Спукана гума · проверете",
      "status.render_failed": "Грешка при показване: {error}",
      "time.hours_minutes": "{h}ч {m}мин",
      "time.minutes": "{m}мин",
      "tooltip.charging_toggle": "Старт / стоп на зареждането",
      "tooltip.cooler": "По-студено",
      "tooltip.cover_close": "{label}: затвори",
      "tooltip.cover_open": "{label}: отвори",
      "tooltip.fresh_air": "Свеж въздух (G-Clean)",
      "tooltip.lifetime_avg": "Среден разход откакто колата е нова. Екранът в колата обикновено показва текущото пътуване, което е по-ниско - това е обектът Trip Consumption, а не този.",
      "tooltip.navigate_with": "Навигация до колата с {app}",
      "tooltip.open_the_full_card": "Отвори пълната карта",
      "tooltip.parking_comfort": "Комфорт при паркиране: показва режима Camping на колата; досега не е забелязано дистанционното включване/изключване да промени нещо в кола.",
      "tooltip.rapid_cool": "Бързо охлаждане: вграден режим на колата - задава минимална температура, вентилира двете предни седалки и открехва прозорците",
      "tooltip.rapid_heat": "Бързо затопляне: вграден режим на колата - задава максимална температура и затопля двете предни седалки, както и волана, ако има отопление",
      "tooltip.schedule_toggle": "Зареждане по график вкл. / изкл.",
      "tooltip.show_in": "Покажи колата в {app}",
      "tooltip.trunk_release": "Отключва багажника - не го отваря електрически. Повдигнете го ръчно или използвайте ключа до няколко секунди, преди да се заключи отново. Ако не се повдига, опитайте с бутона на багажника.",
      "tooltip.warmer": "По-топло",
      "tooltip.wheel_heat": "Отопление на волана вкл. / изкл. Потвърдено на реална кола; показанието се обновява бавно, затова бутонът задържа състоянието си за момент.",
      "tooltip.windows_menu": "Отваряне или затваряне на прозорците",
      "topview.closed": "Затворено",
      "topview.open": "Отворено",
      "topview.unknown": "—",
      "topview.tire_low": "НИСКО",
      "toast.command": "Команда",
      "toast.retry_dropped": "{command}: без повторен опит, защото е изпратена друга команда",
      "toast.retry_driving": "{command}: без повторен опит, защото колата се движи",
      "toast.busy": "{command}: не е изпълнено, защото колата още изпълнява предишната команда. Опитайте отново след около минута",
      "topview.tire_flat": "СПУКАНА",
      "section.home_charger": "Домашно зарядно",
      "charger.available": "Свободно",
      "charger.plugged": "Включено",
      "charger.charging": "Зарежда",
      "charger.finished": "Готово",
      "charger.fault": "Повреда",
      "charger.start": "Старт",
      "charger.stop": "Стоп",
      "charger.ask_start": "Да се пусне ли домашното зарядно?",
      "charger.ask_stop": "Да се спре ли домашното зарядно?",
      "charger.power": "Мощност",
      "charger.energy": "Сесия",
      "charger.current": "Ток",
    },
    pt: {
      "action.charging": "Carga",
      "action.climate": "Clima",
      "action.close": "Fechar",
      "action.confirm_tap": "certeza?",
      "action.defrost": "Desembaçar",
      "action.find": "Localizar",
      "action.frunk": "Porta-malas dianteiro",
      "action.lock": "Travar",
      "action.open": "Abrir",
      "action.rapid_cool": "Resfriar rápido",
      "action.rapid_heat": "Aquecer rápido",
      "action.schedule": "Agendar",
      "action.start_charging": "Iniciar carga",
      "action.stop_charging": "Parar carga",
      "action.sync": "Sincronizar",
      "action.unlock": "Destravar",
      "action.vent": "Ventilar",
      "boot.boot": "Porta-malas",
      "boot.trunk": "Porta-malas",
      "chip.charge_ready": "Pronto {at} · faltam {left}",
      "chip.climate_on": "Clima ligado",
      "chip.driving": "Em movimento",
      "chip.locked": "Travado",
      "chip.n_open": "{count} aberto(s)",
      "chip.parked": "Estacionado",
      "chip.plugged_in": "Conectado",
      "chip.unlocked": "Destravado",
      "label.battery_fuel_pct": "{batt}% · {fuel}% combustível",
      "label.driver": "Motorista",
      "label.electric_range": "Autonomia elétrica",
      "label.end": "Fim",
      "label.ev_short": "{n} elétrico",
      "label.fresh_air": "Ar externo",
      "label.fuel_short": "{n} combustível",
      "label.hood": "Capô",
      "label.inside": "interno",
      "label.maps": "Mapas",
      "label.parking_comfort": "Conforto na vaga",
      "label.passenger": "Passageiro",
      "label.range": "Autonomia",
      "label.seat_cooling": "Ventilação do banco",
      "label.seat_heat": "Aquecimento do banco",
      "label.shade": "Cortina",
      "label.start": "Início",
      "label.sunroof": "Teto solar",
      "label.windows": "Vidros",
      "label.synced": "Sincronizado {time}",
      "label.temp_in": "{temp}° interno",
      "label.temp_out": "{temp}° externo",
      "label.wheel_heat": "Volante aquecido",
      "level.high": "Alto",
      "level.low": "Baixo",
      "level.medium": "Médio",
      "level.off": "Desligado",
      "row.battery_12v": "Bateria 12 V",
      "row.charger": "Carregador",
      "row.combined_range": "Autonomia combinada",
      "row.complete_at": "Completa às",
      "row.efficiency": "Eficiência",
      "row.engine": "Motor",
      "row.fuel_level": "Nível de combustível",
      "row.fuel_range": "Autonomia a combustível",
      "row.lifetime_avg": "Média total",
      "row.odometer": "Hodômetro",
      "row.pack_power": "Potência da bateria",
      "row.power": "Potência",
      "row.range_at_full": "Autonomia a 100%",
      "row.schedule": "Agendamento",
      "row.schedule_off": "{range} (desligado)",
      "row.service_in": "Revisão em",
      "row.time_to_full": "Tempo até completar",
      "row.trip_meter": "Hodômetro parcial",
      "section.charging": "Carga",
      "section.fuel": "Combustível",
      "section.locate": "Onde está o carro",
      "section.navigate": "Navegar até o carro",
      "section.seat_cooling": "Ventilação dos bancos",
      "section.seat_heating": "Aquecimento dos bancos",
      "section.tires": "Pneus",
      "section.trip_health": "Viagem e saúde",
      "state.engine_off": "Desligado",
      "state.engine_running": "Ligado",
      "state.locking": "Travando",
      "state.unavailable": "Indisponível",
      "state.unknown": "Desconhecido",
      "state.unlocking": "Destravando",
      "state.unplugged": "Desconectado",
      "status.charging_line": "Carregando{power}",
      "status.driving_body": "Os comandos remotos ficam indisponíveis até o carro estacionar",
      "status.driving_line": "Em movimento{speed}",
      "status.driving_locked": "Em movimento · comandos bloqueados",
      "status.driving_title": "Em movimento",
      "status.n_openings_open": "Aberturas abertas: {count}",
      "status.no_vehicle_body": "Nenhum veículo Geely encontrado. Defina <code>prefix:</code> com o slug das suas entidades, por exemplo <code>my_geely_ex5</code> para <code>sensor.my_geely_ex5_battery</code>.",
      "status.no_vehicle_title": "Geely Connect",
      "status.parked_locked": "Estacionado · Travado",
      "status.tire_low": "Pressão do pneu baixa",
      "status.tire_flat": "Furo · verifique o pneu",
      "status.render_failed": "Falha ao renderizar: {error}",
      "time.hours_minutes": "{h}h {m}min",
      "time.minutes": "{m}min",
      "tooltip.charging_toggle": "Iniciar / parar a carga",
      "tooltip.cooler": "Mais frio",
      "tooltip.cover_close": "Fechar {label}",
      "tooltip.cover_open": "Abrir {label}",
      "tooltip.fresh_air": "Ar externo (G-Clean)",
      "tooltip.lifetime_avg": "Média desde que o carro era novo. A tela do carro costuma mostrar a viagem atual, que marca menos - essa é a entidade Trip Consumption, não esta.",
      "tooltip.navigate_with": "Navegar até o carro com {app}",
      "tooltip.open_the_full_card": "Abrir o card completo",
      "tooltip.parking_comfort": "Conforto na vaga: mostra o modo Camping do carro; ainda não se viu o liga/desliga remoto mudar o estado de um carro.",
      "tooltip.rapid_cool": "Resfriamento rápido: predefinição do próprio carro - leva a temperatura ao mínimo, ventila os dois bancos dianteiros e entreabre os vidros",
      "tooltip.rapid_heat": "Aquecimento rápido: predefinição do próprio carro - leva a temperatura ao máximo e aquece os dois bancos dianteiros, além do volante nos carros que têm",
      "tooltip.schedule_toggle": "Carga agendada ligada / desligada",
      "tooltip.show_in": "Mostrar o carro no {app}",
      "tooltip.trunk_release": "Destrava a trava do {word} - não abre o {word} eletricamente. Levante com a mão, ou use a chave, em poucos segundos antes que ele trave de novo. Se não levantar, tente o botão no {word}.",
      "tooltip.warmer": "Mais quente",
      "tooltip.wheel_heat": "Aquecimento do volante ligado / desligado. Confirmado em um carro real; a leitura é lenta, então o botão mantém o estado por um instante.",
      "tooltip.windows_menu": "Abrir ou fechar os vidros",
      "topview.closed": "Fechado",
      "topview.open": "Aberto",
      "topview.unknown": "—",
      "topview.tire_low": "BAIXA",
      "toast.command": "Comando",
      "toast.retry_dropped": "{command}: sem nova tentativa, pois outro comando foi enviado",
      "toast.retry_driving": "{command}: sem nova tentativa, pois o carro está em movimento",
      "toast.busy": "{command}: não executado, pois o carro ainda está ocupado com o comando anterior. Tente de novo em cerca de um minuto",
      "topview.tire_flat": "FURADO",
      "section.home_charger": "Carregador de casa",
      "charger.available": "Disponível",
      "charger.plugged": "Ligado",
      "charger.charging": "Carregando",
      "charger.finished": "Concluído",
      "charger.fault": "Falha",
      "charger.start": "Iniciar",
      "charger.stop": "Parar",
      "charger.ask_start": "Iniciar o carregador de casa?",
      "charger.ask_stop": "Parar o carregador de casa?",
      "charger.power": "Potência",
      "charger.energy": "Sessão",
      "charger.current": "Corrente",
    },
    he: {
      "action.charging": "טעינה",
      "action.climate": "מיזוג",
      "action.close": "סגירה",
      "action.confirm_tap": "לאשר?",
      "action.defrost": "הפשרת שמשות",
      "action.find": "צפירה והבהוב",
      "action.frunk": "מכסה מנוע",
      "action.lock": "נעילה",
      "action.open": "פתיחה",
      "action.rapid_cool": "קירור מהיר",
      "action.rapid_heat": "חימום מהיר",
      "action.schedule": "תזמון",
      "action.start_charging": "התחלת טעינה",
      "action.stop_charging": "עצירת טעינה",
      "action.sync": "סנכרון",
      "action.unlock": "פתיחת נעילה",
      "action.vent": "חלונות לאוורור",
      "boot.boot": "תא מטען",
      "boot.trunk": "תא מטען",
      "chip.charge_ready": "מוכן ב-{at} · עוד {left}",
      "chip.climate_on": "המיזוג פועל",
      "chip.driving": "בנסיעה",
      "chip.locked": "נעול",
      "chip.n_open": "פתוחים: {count}",
      "chip.parked": "חונה",
      "chip.plugged_in": "מחובר לטעינה",
      "chip.unlocked": "לא נעול",
      "label.battery_fuel_pct": "\u2068{batt}%\u2069 · \u2068{fuel}%\u2069 דלק",
      "label.driver": "נהג",
      "label.electric_range": "טווח חשמלי",
      "label.end": "סיום",
      "label.ev_short": "{n} בחשמל",
      "label.fresh_air": "אוויר צח",
      "label.fuel_short": "{n} בדלק",
      "label.hood": "מכסה מנוע",
      "label.inside": "בפנים",
      "label.maps": "מפות",
      "label.parking_comfort": "נוחות בזמן חניה",
      "label.passenger": "נוסע",
      "label.range": "טווח",
      "label.seat_cooling": "קירור מושב",
      "label.seat_heat": "חימום מושב",
      "label.shade": "וילון",
      "label.start": "התחלה",
      "label.sunroof": "חלון גג",
      "label.windows": "חלונות",
      "label.synced": "סונכרן ב-{time}",
      "label.temp_in": "\u2068{temp}°\u2069 בפנים",
      "label.temp_out": "\u2068{temp}°\u2069 בחוץ",
      "label.wheel_heat": "חימום הגה",
      "level.high": "חזק",
      "level.low": "חלש",
      "level.medium": "בינוני",
      "level.off": "כבוי",
      "row.battery_12v": "מצבר 12V",
      "row.charger": "חיבור לטעינה",
      "row.combined_range": "טווח משולב",
      "row.complete_at": "שעת סיום",
      "row.efficiency": "יעילות",
      "row.engine": "מנוע בנזין",
      "row.fuel_level": "מפלס דלק",
      "row.fuel_range": "טווח בדלק",
      "row.lifetime_avg": "צריכה ממוצעת כוללת",
      "row.odometer": "מד מרחק",
      "row.pack_power": "הספק הסוללה",
      "row.power": "הספק הטעינה",
      "row.range_at_full": "טווח ב-100%",
      "row.schedule": "תזמון",
      "row.schedule_off": "{range} (כבוי)",
      "row.service_in": "טיפול בעוד",
      "row.time_to_full": "זמן עד טעינה מלאה",
      "row.trip_meter": "מונה נסיעה",
      "section.charging": "טעינה",
      "section.fuel": "דלק",
      "section.locate": "מיקום הרכב",
      "section.navigate": "ניווט אל הרכב",
      "section.seat_cooling": "קירור מושבים",
      "section.seat_heating": "חימום מושבים",
      "section.tires": "צמיגים",
      "section.trip_health": "נסיעה ומצב הרכב",
      "state.engine_off": "כבוי",
      "state.engine_running": "פועל",
      "state.locking": "מתבצעת נעילה",
      "state.unavailable": "לא זמין",
      "state.unknown": "לא ידוע",
      "state.unlocking": "מתבצעת פתיחת נעילה",
      "state.unplugged": "לא מחובר",
      "status.charging_line": "הסוללה בטעינה{power}",
      "status.driving_body": "פעולות מרחוק לא זמינות עד שהרכב יחנה",
      "status.driving_line": "בנסיעה{speed}",
      "status.driving_locked": "בנסיעה · הפעולות חסומות",
      "status.driving_title": "בנסיעה",
      "status.n_openings_open": "פתוחים ברכב: {count}",
      "status.no_vehicle_body": "לא נמצא רכב Geely. יש להגדיר <code dir='ltr'>prefix:</code> לפי תחילת מזהי הישויות, למשל <code dir='ltr'>my_geely_ex5</code> עבור <code dir='ltr'>sensor.my_geely_ex5_battery</code>.",
      "status.no_vehicle_title": "Geely Connect",
      "status.parked_locked": "חונה · נעול",
      "status.tire_low": "לחץ אוויר נמוך בצמיג",
      "status.tire_flat": "תקר · יש לבדוק את הצמיג",
      "status.render_failed": "הצגת הכרטיס נכשלה: \u2068{error}\u2069",
      "time.hours_minutes": "{h} שע׳ {m} דק׳",
      "time.minutes": "{m} דק׳",
      "tooltip.charging_toggle": "התחלה / עצירה של הטעינה",
      "tooltip.cooler": "קר יותר",
      "tooltip.cover_close": "סגירת {label}",
      "tooltip.cover_open": "פתיחת {label}",
      "tooltip.fresh_air": "אוויר צח (G-Clean)",
      "tooltip.lifetime_avg": "צריכה ממוצעת מאז שהרכב היה חדש. מסך הרכב מציג בדרך כלל את הממוצע של הנסיעה הנוכחית, ולרוב המספר שם נמוך יותר. הממוצע ההוא נמצא בישות Trip Consumption, לא כאן.",
      "tooltip.navigate_with": "ניווט אל הרכב עם {app}",
      "tooltip.open_the_full_card": "פתיחת הכרטיס המלא",
      "tooltip.parking_comfort": "נוחות בזמן חניה: הכפתור מציג את מצב Camping של הרכב. עד היום לא נמצא רכב שבו הפעלה או כיבוי מרחוק שינו משהו.",
      "tooltip.rapid_cool": "קירור מהיר: תוכנית של הרכב עצמו - מורידה את הטמפרטורה למינימום, מקררת את שני המושבים הקדמיים ופותחת מעט את החלונות",
      "tooltip.rapid_heat": "חימום מהיר: תוכנית של הרכב עצמו - מעלה את הטמפרטורה למקסימום ומחממת את שני המושבים הקדמיים, וגם את ההגה ברכב שיש בו חימום הגה",
      "tooltip.schedule_toggle": "הפעלה / כיבוי של תזמון הטעינה",
      "tooltip.show_in": "הצגת הרכב באמצעות {app}",
      "tooltip.trunk_release": "{word}: שחרור הנעילה בלבד, בלי פתיחה חשמלית. בתוך כמה שניות יש להרים את דלת תא המטען ביד, או להשתמש בשלט הרכב, לפני שהנעילה חוזרת מעצמה. אם דלת תא המטען לא עולה, אפשר לנסות את הכפתור שעליה.",
      "tooltip.warmer": "חם יותר",
      "tooltip.wheel_heat": "הפעלה / כיבוי של חימום ההגה. נבדק ברכב אמיתי. הרכב מדווח באיחור, ולכן הכפתור מציג לרגע את המצב שנבחר.",
      "tooltip.windows_menu": "פתיחה או סגירה של החלונות",
      "topview.closed": "סגור",
      "topview.open": "פתוח",
      "topview.unknown": "—",
      "topview.tire_low": "נמוך",
      "toast.command": "הפעולה שנבחרה",
      "toast.retry_dropped": "{command}: הפקודה לא בוצעה ולא תישלח שוב מעצמה, כי נשלחה פקודה אחרת",
      "toast.retry_driving": "{command}: הפקודה לא בוצעה ולא תישלח שוב מעצמה, כי הרכב בנסיעה",
      "toast.busy": "{command}: הפקודה לא בוצעה, כי הרכב עדיין מבצע את הפקודה הקודמת. אפשר לנסות שוב בעוד כדקה",
      "topview.tire_flat": "תקר",
      "section.home_charger": "עמדת טעינה ביתית",
      "charger.available": "פנויה",
      "charger.plugged": "מחוברת",
      "charger.charging": "טוענת",
      "charger.finished": "הסתיימה",
      "charger.fault": "תקלה",
      "charger.start": "התחלה",
      "charger.stop": "עצירה",
      "charger.ask_start": "להפעיל את עמדת הטעינה הביתית?",
      "charger.ask_stop": "לעצור את עמדת הטעינה הביתית?",
      "charger.power": "הספק",
      "charger.energy": "הטעינה הנוכחית",
      "charger.current": "זרם",
    },
  };

  /* The other languages: card_words/<code>.json beside this file, with the
   * words of the 3D card and of the form in it too. A page fetches the ones
   * its cards are read in and no other, so however many there are, they cost
   * the rest nothing. */
  const MORE_WORDS = ["ar", "cs", "da", "de", "el", "es", "fi", "fr", "hr", "hu",
    "id", "nb", "nl", "pl", "ro", "ru", "sk", "sl", "sr", "sv", "tr", "uk", "vi", "zh"];
  /* The longest a card's first drawing waits for its words: after it the card
   * is there in English, and is drawn again when they come. */
  const WORDS_WAIT_MS = 1000;
  /* How long after a file could not be had it is asked for again; twice as
   * long each time, up to an hour. */
  const WORDS_AGAIN_MS = 60000;
  const wordFiles = {};
  /* Has `card` to wait for the words of `lang`? Only one with nothing on it
   * does (_safeRender). It is drawn when they are here, and when it is clear
   * that they are not coming for now. */
  const wordsComing = (lang, card) => {
    if (STR[lang] || !MORE_WORDS.includes(lang)) return false;
    let file = wordFiles[lang];
    if (!file) {
      file = wordFiles[lang] = { hold: true, cards: new Set(), again: WORDS_AGAIN_MS };
      askForWords(lang, file);
    }
    file.cards.add(card);
    return file.hold;
  };
  const askForWords = (lang, file) => {
    const draw = () => {
      file.hold = false;
      file.cards.forEach((c) => { c._sig = ""; c._update(); });
    };
    const late = file.hold && setTimeout(draw, WORDS_WAIT_MS);
    Promise.resolve()
      .then(() => {
        const at = new URL(SRC || "/geely_connect/geely-card.js", location.href);
        return fetch(new URL(`card_words/${lang}.json${at.search}`, at).href);
      })
      .then((resp) => {
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return resp.json();
      })
      .then((words) => {
        if (!words || !words["action.lock"]) throw new Error("no words in it");
        STR[lang] = words;
      })
      .catch((err) => {
        console.warn(`geely-card: in English, as its ${lang} words could not be had: ${err.message}`);
        setTimeout(() => {
          // For the cards that are still there.
          file.cards.forEach((c) => { if (!c.isConnected) file.cards.delete(c); });
          if (file.cards.size) askForWords(lang, file);
          else delete wordFiles[lang];
        }, file.again);
        file.again = Math.min(file.again * 2, 3600000);
      })
      .then(() => {
        clearTimeout(late);
        if (file.hold || STR[lang]) draw();
        if (STR[lang]) file.cards.clear();         // and lets go of the cards
      });
  };

  /* The languages Home Assistant lays a page out from the right for. The
   * cards read from the right in one that STR has (_fromRight). */
  const RIGHT_TO_LEFT = new Set(["ar", "fa", "he", "ur"]);

  /* The states a card shows as words, by the word (_word): the charger's, the
   * engine's as either platform spells it, and a lock's between the two. */
  const STATE_WORDS = {
    "Disconnected": "state.unplugged", "Plugged in": "chip.plugged_in", "Charging": "action.charging",
    "Off": "state.engine_off", "engine-off": "state.engine_off",
    "Running": "state.engine_running", "engine-running": "state.engine_running",
    "locking": "state.locking", "unlocking": "state.unlocking",
    "unavailable": "state.unavailable", "unknown": "state.unknown",
  };

  const DEFAULT_COOLDOWN_S = 3;
  /* How long the temperature stepper waits for the tapping to stop. */
  const TEMP_SETTLE_MS = 1100;
  /* A time field's `input` or `change` this soon after a key pressed in the
   * field, or a press of the pointer on it, came from that key or press
   * (_wireTime): the browser fires it while it handles them, so a few
   * milliseconds would do. A picker's choice comes with no key pressed in
   * the field; one made this soon after the tap that opened the picker
   * waits for the field to be left, as a typed time does. */
  const TYPED_MS = 500;
  /* How long after a key pressed in one of the card's time fields an
   * update waits to be drawn while one of them has the focus
   * (_holdDrawing): long enough for a pause in the middle of a time, and
   * the most a field left with the focus in it can keep the card from
   * showing a new reading. */
  const TYPING_MS = 30000;
  /* The longest a press on the card holds a drawing back (_followPress):
   * a click held down longer than a deliberate one, or a press whose end
   * goes unseen, lets the card be drawn again. */
  const PRESS_MS = 3000;
  /* How long after the pointer goes up a press waits for its click
   * (_followPress): a touch's comes a few milliseconds later. */
  const CLICK_WAIT_MS = 500;
  /* The least time between the tap that arms a two-tap action and the tap
   * that confirms it, measured between the taps themselves. A double tap, or
   * a click that bounces, puts its second half on the "sure?" the first half
   * has just drawn, inside this; 500 ms is Windows' default double-click
   * time, the longest of the common ones. */
  const CONFIRM_GAP_MS = 500;
  /* What `_send` resolves with when it sent nothing: the controls were held,
   * there is no car to send to, or a second try was no longer wanted.
   * Nothing else resolves with it. */
  const NOT_SENT = Symbol("not sent");
  const VEHICLE_STATE = new WeakMap();
  /* Counts every command sent from this page, so that two records can say
   * which of their commands went out later (_send). */
  let lastStamp = 0;
  const GLOBAL_VEHICLE_SCOPE = {};
  /* Commands that secure the car, each with the commands that would undo
   * it, as `domain.service.suffix` (_call). Refused as busy, one of these
   * gives way only to a newer command from its own list that opens
   * something, or to itself again: sent late over anything else - Find, a
   * seat, the climate - it undoes nothing the owner asked for since, and
   * dropping it would leave the car open (_send). The rapid preset is listed
   * for the windows because starting rapid cooling cracks them; its other
   * presets do not open anything, and do not count. */
  const SECURING = {
    "lock.lock.doors": ["lock.unlock.doors", "button.press.unlock_trunk",
                        "button.press.unlock_frunk"],
    "cover.close_cover.all_windows": ["cover.open_cover.all_windows",
                                      "switch.toggle.window_ventilation",
                                      "climate.set_preset_mode.climate"],
    "cover.close_cover.sunroof": ["cover.open_cover.sunroof"],
    "cover.close_cover.sunshade": ["cover.open_cover.sunshade"],
  };
  /* How many holds on its own card a Lock or a Close waits out before it is
   * given up with a toast. A command holds the controls from its press and
   * again from its answer, so one command can take two; a third covers one
   * more command whose answer lands meanwhile. The limit keeps a pile-up
   * from holding a retry back without end. */
  const SECURING_WAITS = 3;

  /* The buttons that send switch.toggle, each with its switch's suffix
   * (_onAction): which way one goes is the switch's state when it lands,
   * so a press is checked against the state its button showed
   * (_shownStale). */
  const TOGGLED = {
    gclean: "g_clean", pcomfort: "parking_comfort", swheel: "steering_wheel_heat",
    charging_sw: "charging", sched_sw: "scheduled_charging", defrost: "defrost",
    vent: "window_ventilation",
  };

  const ALWAYS_WATCHED = [
    "sensor.speed", "sensor.engine_state",
    // _isDriving's exception for remote climate on the park brake (#72).
    "binary_sensor.park_brake_engaged", "climate.climate",
    // The Parking Comfort button lights with its switch (#45).
    "switch.parking_comfort",
    // The Frunk button is drawn only where the car has this one (#135): the
    // full and top cards' action row, and any card whose `buttons:` lists it.
    "button.unlock_frunk",
    // The propulsion split: _carState() reads these for every card, so a
    // card that did not watch them would freeze a hybrid's fuel bar and
    // headline exactly the way the door count froze once.
    "sensor.fuel_level", "sensor.fuel_level_percent", "sensor.fuel_range",
    "sensor.combined_range",
  ];

  /* Read by _carBody for the photo overlay only, so watched only when a
   * photo is shown - a drawn card keeps its existing signature. The overlay
   * reads the park brake too, which every card watches for the driving lock. */
  const PHOTO_WATCHED = ["binary_sensor.charger_plug",
    "binary_sensor.plugged_in_reported"];

  /* CHARGER_HELPERS_BEGIN
   * Home EV charger (wallbox / EVSE) on the cards. Shown only when a charging
   * station is available: explicit `charger:` config wins; otherwise a
   * conservative auto-detect. Nothing reliable leaves the card as it was. */
  const CHARGER_KEYS = ["switch", "start", "stop", "status", "power", "energy", "current"];
  const CHARGER_PLATFORMS = {
    openevse: 1, ocpp: 1, wallbox: 1, easee: 1, zaptec: 1,
    goecharger: 1, goecharger_mqtt: 1, goecharger_api: 1, goe: 1,
    beny: 1, beny_wifi: 1, keba: 1,
  };
  const CHARGER_MAKERS = [
    "openevse", "open evse", "wallbox", "easee", "zaptec", "go-e", "goe charger",
    "beny", "keba", "ocpp",
  ];
  const CHARGER_SWITCH_KEYS = {
    charging: 1, charge: 1, enable: 1, enabled: 1, available: 1, charger: 1,
    evse: 1, charge_control: 1, charging_enabled: 1,
  };
  const CHARGER_START_KEYS = { start: 1, start_charging: 1, resume: 1, remote_start: 1 };
  const CHARGER_STOP_KEYS = { stop: 1, stop_charging: 1, pause: 1, remote_stop: 1 };
  const CHARGER_STATUS_KEYS = {
    status: 1, state: 1, charger_status: 1, ocpp_status: 1, charging_state: 1,
    evse_status: 1, connector_status: 1,
  };
  const CHARGER_POWER_KEYS = {
    power: 1, charging_power: 1, charge_power: 1, active_power: 1, current_power: 1,
  };
  const CHARGER_ENERGY_KEYS = {
    session_energy: 1, energy_session: 1, current_session: 1, this_session: 1,
    charging_energy: 1, session: 1,
  };
  const CHARGER_CURRENT_KEYS = {
    current: 1, max_current: 1, charging_current: 1, charge_current: 1,
    max_charging_current: 1,
  };

  const chargerId = (value) => {
    if (typeof value !== "string") return "";
    const id = value.trim().toLowerCase();
    return /^[a-z0-9_]+\.[a-z0-9_]+$/.test(id) ? id : "";
  };

  const parseChargerConfig = (config) => {
    const cfg = config || {};
    const raw = cfg.charger;
    if (raw === false || raw === "false" || raw === "off" || raw === "none") {
      return { off: true };
    }
    const fromObject = (obj) => {
      const out = { auto: false };
      CHARGER_KEYS.forEach((key) => {
        const id = chargerId(obj[key]);
        if (id) out[key] = id;
      });
      return out;
    };
    let parsed = null;
    if (raw && typeof raw === "object" && !Array.isArray(raw)) parsed = fromObject(raw);
    else if (typeof raw === "string") {
      const id = chargerId(raw);
      if (id) {
        parsed = { auto: false };
        const domain = id.split(".")[0];
        if (domain === "switch" || domain === "input_boolean") parsed.switch = id;
        else if (domain === "button") parsed.start = id;
        else parsed.status = id;
      }
    }
    CHARGER_KEYS.forEach((key) => {
      const id = chargerId(cfg["charger_" + key]);
      if (!id) return;
      if (!parsed) parsed = { auto: false };
      parsed.auto = false;
      if (!parsed[key]) parsed[key] = id;
    });
    if (parsed && CHARGER_KEYS.some((key) => parsed[key])) return parsed;
    return { auto: true };
  };

  const chargerState = (hass, id) => (hass && hass.states && id && hass.states[id]) || null;
  const chargerReg = (hass, id) => ((hass && hass.entities) || {})[id] || null;
  const chargerPlatform = (hass, id) => {
    const reg = chargerReg(hass, id);
    return String((reg && reg.platform) || "");
  };
  const chargerKey = (hass, id) => {
    const reg = chargerReg(hass, id);
    return String((reg && (reg.translation_key || "")) || "").toLowerCase();
  };
  const chargerClass = (hass, id) => {
    const st = chargerState(hass, id);
    return String(((st && st.attributes) || {}).device_class || "").toLowerCase();
  };
  const chargerUnit = (hass, id) => {
    const st = chargerState(hass, id);
    return String(((st && st.attributes) || {}).unit_of_measurement || "").toLowerCase();
  };
  const chargerDomain = (id) => String(id || "").split(".")[0];
  const chargerDevice = (hass, id) => {
    const reg = chargerReg(hass, id);
    const devices = (hass && hass.devices) || {};
    return (reg && reg.device_id && devices[reg.device_id]) || null;
  };
  const chargerMaker = (device) => {
    if (!device) return "";
    const ids = Array.isArray(device.identifiers)
      ? device.identifiers.map((row) => (Array.isArray(row) ? row.join(" ") : String(row))).join(" ")
      : "";
    return [device.manufacturer, device.model, device.name, device.name_by_user, ids]
      .join(" ").toLowerCase();
  };
  const chargerIsGeely = (hass, id) => chargerPlatform(hass, id) === "geely_connect";

  const chargerDeviceLooksKnown = (hass, deviceId, ids) => {
    if (ids.some((id) => chargerIsGeely(hass, id))) return false;
    if (ids.some((id) => CHARGER_PLATFORMS[chargerPlatform(hass, id)])) return true;
    const maker = chargerMaker(((hass && hass.devices) || {})[deviceId]);
    return CHARGER_MAKERS.some((name) => maker.indexOf(name) !== -1);
  };

  const chargerPick = (hass, ids, test) => {
    const hits = ids.filter(test);
    return hits.length === 1 ? hits[0] : "";
  };

  const chargerCluster = (hass, ids, known) => {
    const live = ids.filter((id) => chargerState(hass, id) && !chargerIsGeely(hass, id));
    if (!live.length) return null;
    const switches = live.filter((id) => chargerDomain(id) === "switch"
      || chargerDomain(id) === "input_boolean");
    const buttons = live.filter((id) => chargerDomain(id) === "button");
    const sensors = live.filter((id) => chargerDomain(id) === "sensor");
    const binaries = live.filter((id) => chargerDomain(id) === "binary_sensor");
    const numbers = live.filter((id) => chargerDomain(id) === "number"
      || chargerDomain(id) === "input_number");

    let sw = chargerPick(hass, switches, (id) => CHARGER_SWITCH_KEYS[chargerKey(hass, id)]);
    if (!sw && known && switches.length === 1) sw = switches[0];

    let start = chargerPick(hass, buttons, (id) => CHARGER_START_KEYS[chargerKey(hass, id)]);
    let stop = chargerPick(hass, buttons, (id) => CHARGER_STOP_KEYS[chargerKey(hass, id)]);

    let status = chargerPick(hass, sensors, (id) => CHARGER_STATUS_KEYS[chargerKey(hass, id)]
      || chargerClass(hass, id) === "enum");
    if (!status) {
      status = chargerPick(hass, binaries, (id) => chargerClass(hass, id) === "plug"
        || chargerKey(hass, id) === "vehicle_connected" || chargerKey(hass, id) === "plug");
    }

    const powerHits = sensors.filter((id) => chargerClass(hass, id) === "power"
      && /^(w|kw)$/.test(chargerUnit(hass, id)));
    let power = chargerPick(hass, powerHits, (id) => CHARGER_POWER_KEYS[chargerKey(hass, id)]);
    if (!power && powerHits.length === 1) power = powerHits[0];

    const energyHits = sensors.filter((id) => chargerClass(hass, id) === "energy"
      && /^(wh|kwh)$/.test(chargerUnit(hass, id)));
    let energy = chargerPick(hass, energyHits, (id) => CHARGER_ENERGY_KEYS[chargerKey(hass, id)]);
    if (!energy && energyHits.length === 1) energy = energyHits[0];

    const currentHits = numbers.filter((id) => chargerUnit(hass, id) === "a"
      || CHARGER_CURRENT_KEYS[chargerKey(hass, id)]);
    let current = chargerPick(hass, currentHits, (id) => CHARGER_CURRENT_KEYS[chargerKey(hass, id)]);
    if (!current && currentHits.length === 1) current = currentHits[0];

    const control = !!(sw || (start && stop));
    const reading = !!(status || power);
    if (known) {
      if (!control || !reading) return null;
    } else if (!(sw && status && power)) {
      return null;
    }
    const out = { auto: true };
    if (sw) out.switch = sw;
    if (start) out.start = start;
    if (stop) out.stop = stop;
    if (status) out.status = status;
    if (power) out.power = power;
    if (energy) out.energy = energy;
    if (current) out.current = current;
    return out;
  };

  const detectCharger = (hass) => {
    if (!hass || !hass.states) return null;
    const ents = hass.entities || {};
    if (!Object.keys(ents).length) return null;
    const byDevice = {};
    Object.keys(ents).forEach((id) => {
      const reg = ents[id];
      if (!reg || !reg.device_id || !hass.states[id]) return;
      (byDevice[reg.device_id] || (byDevice[reg.device_id] = [])).push(id);
    });
    const found = [];
    Object.keys(byDevice).forEach((deviceId) => {
      const ids = byDevice[deviceId];
      const known = chargerDeviceLooksKnown(hass, deviceId, ids);
      const cluster = chargerCluster(hass, ids, known);
      if (cluster) found.push(cluster);
    });
    return found.length === 1 ? found[0] : null;
  };

  const resolveCharger = (hass, config) => {
    const parsed = parseChargerConfig(config);
    if (parsed.off) return null;
    if (!parsed.auto) {
      const present = CHARGER_KEYS.some((key) => parsed[key] && chargerState(hass, parsed[key]));
      return present ? parsed : null;
    }
    return detectCharger(hass);
  };

  const chargerStatusKind = (raw) => {
    const s = String(raw || "").trim().toLowerCase().replace(/[\s-]+/g, "_");
    if (!s || s === "unknown" || s === "unavailable" || s === "none") return "";
    if (s === "e" || s === "f" || /fault|error|fail|problem/.test(s)) return "fault";
    if (s === "c" || s === "d" || ((/charg/.test(s) && !/not_charg|no_charg|await/.test(s)))) {
      return "charging";
    }
    if (/finish|complet|done|ended/.test(s)) return "finished";
    if (s === "b" || /plug|connect|prepar|vehicle|cable|occup|suspend|pause|wait_car|await/.test(s)) {
      return "plugged";
    }
    if (s === "a" || /avail|ready|idle|disconnect|unplug|sleep|wait/.test(s)) return "available";
    if (s === "on" || s === "true" || s === "1") return "plugged";
    if (s === "off" || s === "false" || s === "0") return "available";
    return "";
  };

  const chargerPowerText = (st) => {
    if (!st || st.state === "unknown" || st.state === "unavailable") return "";
    const n = Number(st.state);
    if (!isFinite(n)) return "";
    const unit = String((st.attributes || {}).unit_of_measurement || "kW");
    const kw = /^w$/i.test(unit) ? n / 1000 : n;
    const rounded = Math.round(kw * 10) / 10;
    return `${rounded} kW`;
  };

  const chargerEnergyText = (st) => {
    if (!st || st.state === "unknown" || st.state === "unavailable") return "";
    const n = Number(st.state);
    if (!isFinite(n)) return "";
    const unit = String((st.attributes || {}).unit_of_measurement || "kWh");
    const kwh = /^wh$/i.test(unit) ? n / 1000 : n;
    const rounded = Math.round(kwh * 10) / 10;
    return `${rounded} kWh`;
  };
  /* CHARGER_HELPERS_END */

  const ACCENT = "var(--geely-accent, #2fd6a4)";
  const AMBER = "var(--geely-warn, #e8a13a)";
  /* The accent, the amber and the red as words rather than marks. Bare, they
   * are 1.9, 2.2 and 3 to 1 on a white card, where WCAG asks 4.5 of words this
   * small, so BASE_CSS draws them toward the theme's own text colour: half way
   * on a light theme, and a quarter on a dark one, as the lit buttons were. */
  const ON_TEXT = "var(--geely-on)";
  const WARN_TEXT = "var(--geely-look)";
  const BAD_TEXT = "var(--geely-bad)";
  const inked = (colour, keep) =>
    `color-mix(in srgb, ${colour} ${keep}%, var(--primary-text-color, #1c1c1e))`;
  /* Which theme a text lies on, by the colour the page gives it, and not by
   * Home Assistant's own flag (hass.themes.darkMode), which is false of a dark
   * theme whose file names no modes, as many an older one's does not. A view
   * can wear a theme of its own as well. */
  const _textColour = (el) => (el ? getComputedStyle(el).color : "");
  const _isBright = (css) => {
    // As browsers write one: rgb(0-255), color(space 0-1), oklab and oklch by
    // a lightness of 0-1, lab and lch of 0-100. Anything else is not bright.
    const n = (css.replace(/^color\(\S+/, "color(").match(/-?[\d.]+(?:e[-+]?\d+)?/g) || []).map(Number);
    const mean = .2126 * n[0] + .7152 * n[1] + .0722 * n[2];
    return (/^rgb/.test(css) ? mean / 255 : /^color/.test(css) ? mean
      : /^ok/.test(css) ? n[0] : /^l(ab|ch)/.test(css) ? n[0] / 100 : 0) > .5;
  };

  /* ------------------------------------------------------------ helpers -- */

  const NUM = (st) => {
    if (!st) return null;
    const v = parseFloat(st.state);
    return Number.isFinite(v) ? v : null;
  };
  const OK = (st) => st && st.state !== "unavailable" && st.state !== "unknown";
  const UNIT = (st) => (st && st.attributes.unit_of_measurement) || "";
  /* A power reading in kW, whatever unit it is shown in. Home Assistant
   * writes a power sensor's state in the unit picked in the entity's
   * settings - mW, W, kW, MW, GW, TW or BTU/h, its PowerConverter's - so
   * the number is kW only where nobody changed it. A unit not among those,
   * one set through customize say, keeps the number as it is. */
  const POWER_IN_KW = { mW: 1e-6, W: 1e-3, kW: 1, MW: 1e3, GW: 1e6, TW: 1e9,
    "BTU/h": 0.29307107e-3 };
  const KW = (st) => {
    const n = NUM(st);
    if (n == null) return null;
    const unit = UNIT(st);
    return Object.prototype.hasOwnProperty.call(POWER_IN_KW, unit)
      ? n * POWER_IN_KW[unit] : n;
  };
  const esc = (s) =>
    String(s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

  /* A line of a card's own, in the direction of its own words. A page that
   * reads right to left - a Hebrew, an Arabic or a Persian profile's - draws
   * a value, and an English line that starts with a number, in pieces, with
   * the number past the words it goes with: "256 EV · 480 fuel" as EV · 480
   * fuel 256, a cabin at -5° as 5°-. The element takes its direction from the
   * first letter in it, and the line's place on the card stays the page's. A
   * value among Hebrew words needs marks of its own besides (_iso). */
  const bdi = (text) => `<bdi>${esc(text)}</bdi>`;

  /* The 12- or 24-hour clock the frontend reads for a language
   * (use_am_pm.ts): ten in the evening, written in that language, shows a
   * 10 only on a 12-hour clock - so a language the browser writes in its
   * own digits, such as Bengali, reads as 24-hour, as in Home Assistant
   * (Chromium 148 writes Arabic in Latin digits, so there Arabic reads as
   * 12-hour).
   * Remembered per tag; a tag the browser refuses gives null, which keeps
   * the browser's clock and, in `_clockLang()`, the browser's language. */
  const LANG_CYCLE = new Map();
  const langCycle = (lang) => {
    if (!lang || typeof lang !== "string") return null;
    if (!LANG_CYCLE.has(lang)) {
      let cycle = null;
      try {
        const test = new Date("January 1, 2023 22:00:00").toLocaleString(lang);
        cycle = test.includes("10") ? "h12" : "h23";
      } catch (err) { /* RangeError: not a language tag */ }
      LANG_CYCLE.set(lang, cycle);
    }
    return LANG_CYCLE.get(lang);
  };

  /* --------------------------------------------------------- the car ----- */
  /* A generic electric crossover, side profile, drawn here - painted body,
   * glass band with a reflection streak, aero wheels, LED lamps, a charge
   * port that lights while charging, and amber indicator dots over the
   * hood / doors / trunk that appear when something is open.
   * Gradient ids are safe: each card lives in its own shadow root. */
  const CAR_SVG = (cls, open = {}) => `
    <svg class="car ${cls}" viewBox="0 0 760 300" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="gp" x1="0" y1="29" x2="0" y2="262" gradientUnits="userSpaceOnUse">
          <stop offset="0" stop-color="#dde2e8"/>
          <stop offset=".42" stop-color="#b3bac4"/>
          <stop offset=".78" stop-color="#87909b"/>
          <stop offset="1" stop-color="#6d7681"/>
        </linearGradient>
        <linearGradient id="gg" x1="0" y1="33" x2="0" y2="100" gradientUnits="userSpaceOnUse">
          <stop offset="0" stop-color="#3d4653"/>
          <stop offset="1" stop-color="#1c222b"/>
        </linearGradient>
        <linearGradient id="gr" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#e7ebef"/>
          <stop offset="1" stop-color="#b9c0c8"/>
        </linearGradient>
        <filter id="soft" x="-40%" y="-40%" width="180%" height="180%">
          <feGaussianBlur stdDeviation="7"/>
        </filter>
        <clipPath id="gc">
          <path d="M149 73 C165 56 190 45 220 40 C280 35 360 34 430 38
            C444 39 452 41 458 44 C478 55 504 74 520 88 L521 97
            C462 96 400 95 340 94 C300 93 260 92 230 90
            C200 88 170 82 149 73 Z"/>
        </clipPath>
        <mask id="arches">
          <rect x="0" y="0" width="760" height="300" fill="#fff"/>
          <circle cx="186" cy="199" r="70" fill="#000"/>
          <circle cx="574" cy="199" r="70" fill="#000"/>
        </mask>
      </defs>

      <ellipse class="shadow" cx="381" cy="268" rx="320" ry="11" filter="url(#soft)"/>
      <ellipse class="glow" cx="381" cy="263" rx="300" ry="9" filter="url(#soft)"/>

      <g mask="url(#arches)">
        <path class="paint" d="
          M70 189
          C62 176 60 170 60 165
          C60 152 60 145 61 138
          C63 128 66 121 70 117
          L80 100
          C84 86 94 64 108 52
          C112 44 114 40 118 36
          C126 32 140 33 159 34
          C210 30 300 29 360 31
          C400 31 435 33 462 38
          C486 50 512 74 536 88
          C566 96 604 103 639 110
          C658 113 676 120 690 130
          C698 137 701 148 701 160
          C701 175 700 185 697 196
          C694 206 688 213 676 217
          C640 220 600 221 560 221
          L240 221
          C180 220 130 218 101 215
          C88 212 76 201 70 189 Z"/>
        <path class="rocker" d="M248 209 L510 209 L510 222 L248 222 Z"/>
      </g>

      <path class="cladding" d="M116 210 A70 70 0 0 1 256 210"/>
      <path class="cladding" d="M504 210 A70 70 0 0 1 644 210"/>

      <path class="paint" d="M466 35 C460 26 450 24 442 27 L443 35 Z"/>

      <path class="crease" d="M121 109 C250 106 500 106 632 111"/>
      <path class="haunch" d="M246 143 C320 158 430 152 502 136"/>

      <path class="glass" d="M149 73 C165 56 190 45 220 40 C280 35 360 34 430 38
        C444 39 452 41 458 44 C478 55 504 74 520 88 L521 97
        C462 96 400 95 340 94 C300 93 260 92 230 90
        C200 88 170 82 149 73 Z"/>
      <path class="streak" clip-path="url(#gc)" d="M380 42 L330 92 M420 41 L368 93"/>

      <path class="mirror" d="M506 90 C502 82 509 76 518 77 C526 78 529 84 526 90
        L524 96 C516 98 509 96 506 90 Z"/>

      <rect class="handle" x="214" y="110" width="26" height="5" rx="2.5"/>
      <rect class="handle" x="350" y="111" width="26" height="5" rx="2.5"/>
      <rect class="handle" x="646" y="192" width="46" height="23" rx="7"/>

      <path class="headlight" d="M634 111 C655 114 672 119 684 126 L679 135
        C665 128 648 123 630 120 Z"/>
      <path class="taillight" d="M63 103 L118 108 L117 117 L64 113 Z"/>
      <rect class="port" x="510" y="118" width="13" height="12" rx="4"/>
      <circle class="portdot" cx="516.5" cy="124" r="3"/>

      <g class="wheel-g" transform="translate(186 199)">${_WHEEL}</g>
      <g class="wheel-g" transform="translate(574 199)">${_WHEEL}</g>

      <circle class="ind ${open.trunk ? "on" : ""}" cx="95" cy="92" r="7"/>
      <circle class="ind ${open.rear ? "on" : ""}" cx="258" cy="120" r="7"/>
      <circle class="ind ${open.front ? "on" : ""}" cx="392" cy="118" r="7"/>
      <circle class="ind ${open.hood ? "on" : ""}" cx="598" cy="116" r="7"/>
    </svg>`;

  /* ------------------------------------------- the owner's own car ----- */
  /* A photograph instead of the drawing. The drawing is live UI - lamps and
   * open-panel markers - and a flat image is not, so the state is put back as
   * an overlay: percentages of the image box rather than SVG coordinates, so
   * one set of positions fits any side profile of roughly the same crop.
   *
   * Measured against a manufacturer side render, front at the LEFT, which is
   * how these are almost always shot. `car_image_facing: right` mirrors them
   * for an image of a car facing the other way - the way the drawing faces -
   * and `car_image_hotspots` overrides any of them for an image framed
   * differently. `ground` is where the drawing's shadow and charge glow sit:
   * the bottom edge, because a transparent cut-out is cropped at the tyres. */
  const PHOTO_SPOTS = {
    // Measured off the lamps themselves rather than judged by eye: the tail
    // lamp from its red pixels, the headlight from the dark lens, the charge
    // flap from the two vertical edges of its outline in the quarter panel.
    headlight: [8.5, 45.5], taillight: [94.3, 37.3], port: [86.2, 39.5],
    hood: [15, 38], front: [50, 37], rear: [75, 37], trunk: [91, 24],
    ground: [50, 100],
  };

  const CAR_PHOTO = (cls, open, cfg, lamps) => {
    const right = String(cfg.car_image_facing || "").toLowerCase() === "right";
    const base = {};
    for (const k in PHOTO_SPOTS) {
      const [x, y] = PHOTO_SPOTS[k];
      base[k] = [right ? Math.round((100 - x) * 10) / 10 : x, y];
    }
    const S = Object.assign({}, base, cfg.car_image_hotspots || {});
    // A hotspot is a pair of percentages. Anything else in the config - a
    // string, a null, a missing half - falls back to the measured default, so
    // a typo can neither throw nor put text into a style attribute.
    const pct = (k, i) => {
      const raw = Array.isArray(S[k]) ? S[k][i] : null;
      const own = raw == null || raw === "" || typeof raw === "boolean" ? NaN : Number(raw);
      return Number.isFinite(own) ? own : base[k][i];
    };
    const at = (k) => `left:${pct(k, 0)}%; top:${pct(k, 1)}%`;
    const lamp = (k, on) =>
      `<i class="lamp ${k}${on ? " on" : ""}" style="${at(k)}"></i>`;
    const ind = (k) =>
      `<i class="pind${open[k] ? " on" : ""}" style="${at(k)}"></i>`;
    return `
      <div class="photo ${cls}">
        <i class="ground shadow" style="${at("ground")}"></i>
        <i class="ground glow" style="${at("ground")}"></i>
        <img src="${esc(cfg.car_image)}" alt="">
        <span class="lamps">
          ${lamp("headlight", lamps.head)}${lamp("taillight", lamps.tail)}
          <i class="lamp port" style="${at("port")}"></i>
          ${ind("hood")}${ind("front")}${ind("rear")}${ind("trunk")}
        </span>
      </div>`;
  };

  const _WHEEL = `
      <circle class="tire" r="62"/>
      <circle class="disc" r="42"/>
      <g class="spokes">
        <path d="M-6 -40 L-1 -41 L3 -12 L-4 -11 Z"/>
        <path d="M2 -41 L7 -40 L6 -32 L4 -13 Z" opacity=".45"/>
        <path d="M-6 -40 L-1 -41 L3 -12 L-4 -11 Z" transform="rotate(72)"/>
        <path d="M2 -41 L7 -40 L6 -32 L4 -13 Z" opacity=".45" transform="rotate(72)"/>
        <path d="M-6 -40 L-1 -41 L3 -12 L-4 -11 Z" transform="rotate(144)"/>
        <path d="M2 -41 L7 -40 L6 -32 L4 -13 Z" opacity=".45" transform="rotate(144)"/>
        <path d="M-6 -40 L-1 -41 L3 -12 L-4 -11 Z" transform="rotate(216)"/>
        <path d="M2 -41 L7 -40 L6 -32 L4 -13 Z" opacity=".45" transform="rotate(216)"/>
        <path d="M-6 -40 L-1 -41 L3 -12 L-4 -11 Z" transform="rotate(288)"/>
        <path d="M2 -41 L7 -40 L6 -32 L4 -13 Z" opacity=".45" transform="rotate(288)"/>
      </g>
      <circle class="rimring" r="42"/>
      <circle class="hubcap" r="8"/>`;


  /* Top view for the cockpit card: the EX5 from above, 4615 x 1901 mm, front
   * up. It has a tapered nose and tail, a raked windscreen with wipers, side
   * glass on the doors, a glass roof whose front pane slides back, and a
   * tailgate hinged at the roof's end. Each door swings on its front hinge.
   * An open window shows its gap. The hood and the tailgate rise toward the
   * viewer. The live state arrives as classes on the root (see
   * GeelyCardTop._topClasses), so a change animates instead of jumping. Words
   * sit where they always have: pressures beside each wheel, doors by their
   * sills, hood, sunroof and boot on their panels. */
  const TOP_BODY = "M200 34 C162 34 128 37 108 44 C90 50 79 62 74 80 C71 92 70 110 69.5 130 " +
    "C69 150 69 175 70 200 C70.8 215 72 230 72 250 C72 320 72 400 72 460 C72 480 70.5 495 69.5 515 " +
    "C69 540 69 565 70 590 C71 615 74 638 82 656 C92 675 124 686 200 687 C276 686 308 675 318 656 " +
    "C326 638 329 615 330 590 C331 565 331 540 330.5 515 C329.5 495 328 480 328 460 C328 400 328 320 " +
    "328 250 C328 230 329.2 215 330 200 C331 175 331 150 330.5 130 C330 110 329 92 326 80 " +
    "C321 62 310 50 292 44 C272 37 238 34 200 34 Z";
  const TOP_HOOD = "M120 50 C150 44 250 44 280 50 C290 95 297 150 300 208 C250 203 150 203 100 208 " +
    "C103 150 110 95 120 50 Z";
  const TOP_WIND = "M99 215 C150 210 250 210 301 215 L290 316 C250 310 150 310 110 316 Z";
  const TOP_ROOF = "M110 316 C150 310 250 310 290 316 L291.6 430 C291.6 490 289 540 284 572 " +
    "C250 578 150 578 116 572 C111 540 108.4 490 108.4 430 Z";
  const TOP_GLASSROOF = "M118 324 C152 319 248 319 282 324 L283.6 430 C283.6 486 281.6 532 278 560 " +
    "C248 565 152 565 122 560 C118.4 532 116.4 486 116.4 430 Z";
  const TOP_GATE = "M116 573 C150 579 250 579 284 573 L291 608 C294 630 292 648 285 662 " +
    "C258 671 142 671 115 662 C108 648 106 630 109 608 Z";
  const TOP_REARWIN = "M116 575 C150 581 250 581 284 575 L290 608 C250 615 150 615 110 608 Z";
  const TOP_MIRROR = {
    l: "M73 226 C64 222 52 221 45 225 C41 229 42 236 48 238 C56 241 66 240 73 237 Z",
    r: "M327 226 C336 222 348 221 355 225 C359 229 358 236 352 238 C344 241 334 240 327 237 Z",
  };
  // Each door with its window. The hinge is the door's front outer corner, and
  // CSS turns it there (see .cartop .door).
  const TOP_DOOR = {
    "fl": { d: "M72 232 L93 229.5 C99 256 105 290 110 316 L108.5 382 L72 382 Z",
          glass: "M92 229.8 C96 258 104 290 110 316 L108.6 380 L87.7 380 L87.6 330 C87.6 290 89 256 92 229.8 Z",
          edge: "M72 232 L72 382", dot: [80, 307], seat: [96, 272, 13, 70], mirror: "l",
          air: "M58 270 C48 280 48 290 56 300 M54 292 C44 304 46 314 54 322",
          word: [62, 312, "end"] },
    "rl": { d: "M72 382 L108.5 382 L108.4 430 C108.4 455 108.6 478 109 500 L72 500 Z",
          glass: "M87.7 386 L108.6 386 L108.4 430 C108.4 455 108.6 478 109 498 L88.1 498 C88 480 87.8 440 87.7 386 Z",
          edge: "M72 382 L72 500", dot: [80, 441], seat: [96, 404, 13, 74], mirror: "",
          air: "M58 404 C48 414 48 424 56 434 M54 426 C44 438 46 448 54 456",
          word: [62, 446, "end"] },
    "fr": { d: "M328 232 L307 229.5 C301 256 295 290 290 316 L291.5 382 L328 382 Z",
          glass: "M308 229.8 C304 258 296 290 290 316 L291.4 380 L312.3 380 L312.4 330 C312.4 290 311 256 308 229.8 Z",
          edge: "M328 232 L328 382", dot: [320, 307], seat: [291, 272, 13, 70], mirror: "r",
          air: "M342 270 C352 280 352 290 344 300 M346 292 C356 304 354 314 346 322",
          word: [338, 312, "start"] },
    "rr": { d: "M328 382 L291.5 382 L291.6 430 C291.6 455 291.4 478 291 500 L328 500 Z",
          glass: "M312.3 386 L291.4 386 L291.6 430 C291.6 455 291.4 478 291 498 L311.9 498 C312 480 312.2 440 312.3 386 Z",
          edge: "M328 382 L328 500", dot: [320, 441], seat: [291, 404, 13, 74], mirror: "",
          air: "M342 404 C352 414 352 424 344 434 M346 426 C356 438 354 448 346 456",
          word: [338, 446, "start"] },
  };
  const TOP_TYRE = { fl: [50, 105], fr: [326, 105], rl: [50, 486], rr: [326, 486] };

  const CAR_TOP_SVG = (cls, d) => {
    const w = d.words;
    const ts = d.tireState || {};
    const stat = (open) => (open == null ? w.unknown : open ? w.open : w.closed);
    const aperture = (k) => {
      const g = TOP_DOOR[k];
      return `<path class="inside" d="${g.d}"/>` +
        `<rect class="seat2" x="${g.seat[0]}" y="${g.seat[1]}" width="${g.seat[2]}" height="${g.seat[3]}" rx="5"/>`;
    };
    const door = (k) => {
      const g = TOP_DOOR[k];
      const win = d.windows[k];
      const m = g.mirror ? TOP_MIRROR[g.mirror] : "";
      return `<g class="door ${k}">
        <path class="paint panel" d="${g.d}"/><path class="fall" d="${g.d}"/>
        <path class="sideglass win ${win ? "open" : ""}" d="${g.glass}"/>
        ${win ? `<path class="win-open" d="${g.glass}"/>` : ""}
        <path class="edge" d="${g.edge}"/>
        <circle class="ind ${d.doors[k] ? "on" : ""}" cx="${g.dot[0]}" cy="${g.dot[1]}" r="5.5"/>
        ${m ? `<g class="mirror-g ${g.mirror}"><path class="paint panel" d="${m}"/><path class="shade" d="${m}"/></g>` : ""}
      </g>${win ? `<path class="air" d="${g.air}"/>` : ""}`;
    };
    const tyre = (k) => {
      const [x, y] = TOP_TYRE[k];
      return `<g class="tyre ${k} ${ts[k] || ""}">
        <rect class="tyre-glow" x="${x - 6}" y="${y - 6}" width="36" height="108" rx="14" filter="url(#tglow)"/>
        <rect class="tire" x="${x}" y="${y}" width="24" height="96" rx="10"/>
        <rect class="tyre-ring" x="${x - 3}" y="${y - 3}" width="30" height="102" rx="12"/></g>`;
    };
    // The pressure, then what is wrong with it or its unit and corner. The two
    // stay adjacent: the label is read as the value's next sibling.
    const tyreWords = (k, x, y, corner) => {
      const st = ts[k];
      const tag = st === "low" ? w.tireLow : st === "flat" ? w.tireFlat
        : `${d.tires[k].unit.toUpperCase()} ${corner}`;
      const value = st === "na" ? w.unknown : d.tires[k].value;
      return `<text class="tv-val ${st || ""}" x="${x}" y="${y}" text-anchor="middle">${esc(value)}</text>` +
        `<text class="tv-lab ${st || ""}" x="${x}" y="${y + 16}" text-anchor="middle">${esc(tag)}</text>`;
    };
    // An open door says so by standing open, so only a shut or unread one is
    // worded - the words would sit where the open door swings. Each is set by
    // its end next to the car, and which end that is goes by the direction:
    // the drawing has its own (.cartop), or a right-to-left page would lay the
    // words on the car.
    const doorWord = (k) => {
      if (d.doors[k] === true) return "";
      const [x, y, anchor] = TOP_DOOR[k].word;
      return `<text class="tv-stat" x="${x}" y="${y}" text-anchor="${anchor}">${esc(stat(d.doors[k]))}</text>`;
    };
    const wheelX = d.rhd ? 244 : 156;
    return `
    <svg class="cartop ${cls}" viewBox="0 0 400 720" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="tp" x1="70" y1="0" x2="330" y2="0" gradientUnits="userSpaceOnUse">
          <stop offset="0" stop-color="#7d8692"/><stop offset=".1" stop-color="#b9c0c8"/>
          <stop offset=".3" stop-color="#dfe3e8"/><stop offset=".5" stop-color="#eceff2"/>
          <stop offset=".7" stop-color="#dfe3e8"/><stop offset=".9" stop-color="#b9c0c8"/>
          <stop offset="1" stop-color="#7d8692"/>
        </linearGradient>
        <linearGradient id="tpv" x1="0" y1="34" x2="0" y2="687" gradientUnits="userSpaceOnUse">
          <stop offset="0" stop-color="#000" stop-opacity=".22"/><stop offset=".05" stop-color="#000" stop-opacity="0"/>
          <stop offset=".93" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".26"/>
        </linearGradient>
        <linearGradient id="tg" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="#46505d"/><stop offset=".55" stop-color="#202832"/><stop offset="1" stop-color="#11161c"/>
        </linearGradient>
        <linearGradient id="tsg" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#151b22"/><stop offset="1" stop-color="#2c3540"/>
        </linearGradient>
        <linearGradient id="tbeam" x1="0" y1="56" x2="0" y2="-10" gradientUnits="userSpaceOnUse">
          <stop offset="0" stop-color="#fffbe8" stop-opacity=".75"/><stop offset="1" stop-color="#fffbe8" stop-opacity="0"/>
        </linearGradient>
        <radialGradient id="theat" cx=".5" cy=".5" r=".6"><stop offset="0" stop-color="#ff9a3d"/><stop offset="1" stop-color="#ff9a3d" stop-opacity="0"/></radialGradient>
        <radialGradient id="tcool" cx=".5" cy=".5" r=".6"><stop offset="0" stop-color="#5cc8ff"/><stop offset="1" stop-color="#5cc8ff" stop-opacity="0"/></radialGradient>
        <filter id="tsh" x="-0.3" y="-0.3" width="1.6" height="1.6"><feGaussianBlur stdDeviation="7"/></filter>
        <filter id="tsoft" x="-0.4" y="-0.4" width="1.8" height="1.8"><feGaussianBlur stdDeviation="9"/></filter>
        <filter id="tglow" x="-0.8" y="-0.8" width="2.6" height="2.6"><feGaussianBlur stdDeviation="3.5"/></filter>
        <clipPath id="tgr"><path d="${TOP_GLASSROOF}"/></clipPath>
        <clipPath id="tws"><path d="${TOP_WIND}"/></clipPath>
      </defs>

      <path class="lane" d="M10 -20 V740 M390 -20 V740"/>
      <circle class="rip r1" cx="200" cy="360" r="150"/><circle class="rip r2" cx="200" cy="360" r="150"/>
      <circle class="rip r3" cx="200" cy="360" r="150"/>
      <ellipse class="glow" cx="200" cy="362" rx="150" ry="334" filter="url(#tsoft)"/>
      <path class="beam" d="M84 70 L36 -10 L170 -10 L140 46 Z" fill="url(#tbeam)"/>
      <path class="beam" d="M316 70 L364 -10 L230 -10 L260 46 Z" fill="url(#tbeam)"/>
      <path class="carshadow" d="${TOP_BODY}" filter="url(#tsh)" transform="translate(0 5)"/>

      ${tyre("fl")}${tyre("fr")}${tyre("rl")}${tyre("rr")}

      <path class="paint" d="${TOP_BODY}"/><path class="fall" d="${TOP_BODY}"/><path class="outline" d="${TOP_BODY}"/>

      <path class="inside" d="${TOP_HOOD}"/>
      <rect x="146" y="60" width="108" height="60" rx="14" class="bay"/>
      <circle cx="126" cy="94" r="6.5" class="bay-cap"/><rect x="262" y="78" width="20" height="30" rx="3" class="bay-box"/>
      <g class="hood-panel">
        <path class="paint panel" d="${TOP_HOOD}"/><path class="fall" d="${TOP_HOOD}"/>
        <ellipse cx="200" cy="128" rx="58" ry="66" class="sheen" filter="url(#tsoft)"/>
        <path class="crease" d="M142 54 C136 100 131 160 129 203 M258 54 C264 100 269 160 271 203"/>
        <path class="lift" d="${TOP_HOOD}"/>
      </g>

      <path class="hl-glow" d="M78 76 C88 60 110 48 140 43 L142 50 C114 55 94 66 84 82 Z" filter="url(#tglow)"/>
      <path class="hl-glow" d="M322 76 C312 60 290 48 260 43 L258 50 C286 55 306 66 316 82 Z" filter="url(#tglow)"/>
      <path class="headlight" d="M78 76 C88 60 110 48 140 43 L142 50 C114 55 94 66 84 82 Z"/>
      <path class="headlight" d="M322 76 C312 60 290 48 260 43 L258 50 C286 55 306 66 316 82 Z"/>
      <path class="lightbar" d="M142 46 C175 43 225 43 258 46"/>
      <path class="tl-glow" d="M84 650 C92 666 108 678 130 683 L131 677 C112 672 98 662 90 648 Z M316 650 C308 666 292 678 270 683 L269 677 C288 672 302 662 310 648 Z" filter="url(#tglow)"/>
      <path class="tail" d="M84 650 C92 666 108 678 130 683 L131 677 C112 672 98 662 90 648 Z"/>
      <path class="tail" d="M316 650 C308 666 292 678 270 683 L269 677 C288 672 302 662 310 648 Z"/>

      <path class="cowl" d="M100 208 C150 203 250 203 300 208 L301 215 C250 210 150 210 99 215 Z"/>
      <path class="glass" d="${TOP_WIND}"/>
      <g clip-path="url(#tws)"><path class="streak" d="M150 200 L120 330 M190 200 L160 330"/></g>
      <path class="clim heat" d="${TOP_WIND}" fill="url(#theat)"/>
      <path class="clim cool" d="${TOP_WIND}" fill="url(#tcool)"/>
      <path class="wiper" d="M118 224 L176 215 M198 222 L262 213"/>
      <path class="sideglass" d="M88.1 502 L109 502 C109.6 530 112 552 116 572 C112 584 106 594 100 600 C93 570 88.5 530 88.1 502 Z"/>
      <path class="sideglass" d="M311.9 502 L291 502 C290.4 530 288 552 284 572 C288 584 294 594 300 600 C307 570 311.5 530 311.9 502 Z"/>
      <path class="pillar" d="M87.7 380 L108.6 380 L108.6 386 L87.7 386 Z M312.3 380 L291.4 380 L291.4 386 L312.3 386 Z"/>

      <path class="paint" d="${TOP_ROOF}"/>
      <g clip-path="url(#tgr)">
        <rect class="inside" x="110" y="318" width="180" height="250"/>
        <ellipse class="wheel" cx="${wheelX}" cy="330" rx="19" ry="6"/>
        <rect class="seat" x="132" y="338" width="50" height="66" rx="13"/><rect class="seat2" x="138" y="388" width="38" height="12" rx="5"/>
        <rect class="seat" x="218" y="338" width="50" height="66" rx="13"/><rect class="seat2" x="224" y="388" width="38" height="12" rx="5"/>
        <rect class="console" x="187" y="332" width="26" height="78" rx="7"/>
        <rect class="glass" x="110" y="432" width="180" height="140"/>
        <g class="sunpanel"><rect class="glass" x="110" y="318" width="180" height="116"/>
          <rect class="sunline" x="122" y="431" width="156" height="2.5" rx="1.25"/></g>
        <path class="streak wide" d="M110 520 L300 380 M110 560 L300 420"/>
        <rect class="clim heat" x="110" y="318" width="180" height="250" fill="url(#theat)"/>
        <rect class="clim cool" x="110" y="318" width="180" height="250" fill="url(#tcool)"/>
      </g>
      <path class="rim" d="${TOP_GLASSROOF}"/>
      <path class="fin" d="M200 561 C203.5 562.5 205 567 204.5 573 L195.5 573 C195 567 196.5 562.5 200 561 Z"/>

      <path class="inside" d="${TOP_GATE}"/>
      <path class="ribs" d="M112 622 H288 M110 638 H290 M113 654 H287"/>
      <path class="gate-shadow" d="M116 600 C160 606 240 606 284 600 L288 630 C250 640 150 640 112 630 Z" filter="url(#tsoft)"/>
      <g class="tailgate">
        <path class="paint panel" d="${TOP_GATE}"/><path class="fall" d="${TOP_GATE}"/>
        <path class="glass" d="${TOP_REARWIN}"/>
        <path class="tailbar" d="M122 656 C160 662 240 662 278 656"/>
        <path class="lift" d="${TOP_GATE}"/>
      </g>
      <path class="clim heat" d="${TOP_REARWIN}" fill="url(#theat)"/>
      <path class="clim cool" d="${TOP_REARWIN}" fill="url(#tcool)"/>

      ${aperture("fl")}${aperture("rl")}${aperture("fr")}${aperture("rr")}
      ${door("fl")}${door("rl")}${door("fr")}${door("rr")}

      <path class="cable" d="M58 560 C36 562 26 596 8 606 C-2 612 -14 612 -26 612"/>
      <path class="cable-flow" d="M-26 612 C-14 612 -2 612 8 606 C26 596 36 562 58 560"/>
      <rect class="plug" x="52" y="553" width="15" height="14" rx="4"/>
      <rect class="port" x="66" y="552" width="10" height="15" rx="4"/>
      <circle class="portdot" cx="71" cy="559.5" r="3"/>

      <ellipse class="blink" cx="82" cy="74" rx="9" ry="6" filter="url(#tglow)"/>
      <ellipse class="blink" cx="318" cy="74" rx="9" ry="6" filter="url(#tglow)"/>
      <ellipse class="blink" cx="92" cy="660" rx="9" ry="6" filter="url(#tglow)"/>
      <ellipse class="blink" cx="308" cy="660" rx="9" ry="6" filter="url(#tglow)"/>

      ${tyreWords("fl", 42, 84, "FL")}${tyreWords("fr", 358, 84, "FR")}
      ${tyreWords("rl", 42, 612, "RL")}${tyreWords("rr", 358, 612, "RR")}
      ${doorWord("fl")}${doorWord("rl")}${doorWord("fr")}${doorWord("rr")}
      ${d.hood === true
        ? `<text class="tv-lab onglass" x="200" y="82" text-anchor="middle">${esc(w.hood)}</text>
           <text class="tv-stat open onglass" x="200" y="102" text-anchor="middle">${esc(w.open)}</text>`
        : `<text class="tv-lab onbody" x="200" y="128" text-anchor="middle">${esc(w.hood)}</text>
           <text class="tv-stat onbody" x="200" y="148" text-anchor="middle">${esc(stat(d.hood))}</text>`}
      ${d.sunroof == null ? "" : `
      <text class="tv-lab onglass" x="200" y="372" text-anchor="middle">${esc(w.sunroof)}</text>
      <text class="tv-stat onglass ${d.sunroof ? "open" : ""}" x="200" y="392" text-anchor="middle">${esc(stat(d.sunroof))}</text>`}
      <text class="tv-lab ${d.trunk === true ? "onglass" : "onbody"}" x="200" y="632" text-anchor="middle">${esc(d.bootWord)}</text>
      <text class="tv-stat ${d.trunk === true ? "open onglass" : "onbody"}" x="200" y="650" text-anchor="middle">${esc(stat(d.trunk))}</text>
    </svg>`;
  };

  /* ----------------------------------------------------------- icons ----- */
  /* One cohesive hand-drawn stroke set - 24px grid, 1.8 stroke, round caps. */

  const ICONS = {
    nav: `<path d="M20 4 10.5 20l-1.2-6.3L3 12.5z"/>`,
    // Parking Comfort is the car's Camping mode, a cabin kept liveable while
    // the car sits, which is what mdi:sleep says on the switch itself - so a
    // crescent, not the climate fan it was borrowing.
    sleep: `<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a7.5 7.5 0 1 0 10.5 10.5z"/>`,
    driving: `<path d="M3.5 14.5h17M5 14.5l1.7-4.6A2 2 0 0 1 8.6 8.5h6.8a2 2 0 0 1 1.9 1.4l1.7 4.6"/>
              <path d="M4.5 14.5v3h3v-3M16.5 14.5v3h3v-3"/>
              <circle cx="7.5" cy="15.6" r="1.1"/><circle cx="16.5" cy="15.6" r="1.1"/>`,
    lock: `<rect x="5" y="10.5" width="14" height="9.5" rx="2.5"/>
           <path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/><circle cx="12" cy="15.2" r="1.4"/>`,
    unlock: `<rect x="5" y="10.5" width="14" height="9.5" rx="2.5"/>
             <path d="M16 10.5V7.5a4 4 0 0 0-7.6-1.7"/><circle cx="12" cy="15.2" r="1.4"/>`,
    climate: `<circle cx="12" cy="12" r="1.9"/>
              <path d="M12 9.7C12 6.6 10.9 4.6 8.9 4.8 7.2 5 6.9 7 8.3 8.3c.9.9 2.2 1.3 3.7 1.4z"/>
              <path d="M12 9.7C12 6.6 10.9 4.6 8.9 4.8 7.2 5 6.9 7 8.3 8.3c.9.9 2.2 1.3 3.7 1.4z" transform="rotate(120 12 12)"/>
              <path d="M12 9.7C12 6.6 10.9 4.6 8.9 4.8 7.2 5 6.9 7 8.3 8.3c.9.9 2.2 1.3 3.7 1.4z" transform="rotate(240 12 12)"/>`,
    defrost: `<path d="M4.5 12.5c0-4.5 3.4-7.5 7.5-7.5s7.5 3 7.5 7.5"/>
              <path d="M8.3 12c-1 2-1 3.5 0 5.5M12 12c-1 2-1 3.5 0 5.5M15.7 12c-1 2-1 3.5 0 5.5"/>`,
    vent: `<rect x="4.5" y="5" width="15" height="12" rx="2"/>
           <path d="M4.5 9.5h15M12 21v-6.2M9.6 17.2 12 14.8l2.4 2.4"/>`,
    trunk: `<path d="M4.5 19v-6l3-2h9l3 3v5"/><path d="M4.5 16h15"/>
            <path d="M7.5 11 12 4.8l7 3.2"/><circle cx="16.5" cy="18" r="0"/>`,
    // A car from the side with its front lid up. Not the trunk's glyph
    // mirrored, which reads the same at button size: the strip and the mini
    // draw no labels, so the icon alone tells the two lids apart there.
    frunk: `<path d="M3.2 16.5v-3.8l2.3-.9 2.5-3.3h5.6l2.5 3.3"/>
            <path d="M16.1 11.8h3.6l1.1 1.1v3.6"/><path d="M9.3 16.5h5.4M3.2 16.5h2M19.1 16.5h1.7"/>
            <circle cx="7.3" cy="16.5" r="1.9"/><circle cx="16.9" cy="16.5" r="1.9"/>
            <path d="M16.1 11.8 20.2 7.4"/>`,
    find: `<path d="M12 20.5s-6-5.1-6-9.5a6 6 0 0 1 12 0c0 4.4-6 9.5-6 9.5z"/>
           <circle cx="12" cy="10.8" r="2.2"/>`,
    refresh: `<path d="M18.6 9A7 7 0 1 0 19 13"/><path d="M19.2 4.6V9h-4.4"/>`,
    bolt: `<path d="M12.8 3.5 6.5 13h4l-1.3 7.5L15.5 11h-4z"/>`,
    charge: `<path d="M7 20v-9.5a5 5 0 0 1 10 0V20"/><path d="M9.5 6V3.5M14.5 6V3.5"/>
             <path d="M12.7 11.5 10.4 15h3.2l-2.3 3.5"/>`,
    tire: `<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.2"/>
           <path d="M12 4v2.6M12 17.4V20M4 12h2.6M17.4 12H20"/>`,
    heat: `<path d="M12 4c2 3.2 5 5 5 8.6a5 5 0 0 1-10 0C7 9 10 7.2 12 4z"/>
           <path d="M12 20.5v-3"/>`,
    seatheat: `<path d="M6.5 4.5v7.5a2.5 2.5 0 0 0 2.5 2.5h6"/>
               <path d="M6.5 12h6a3 3 0 0 1 3 3v4.5"/>
               <path d="M13 5c-.8 1.2-.8 2 0 3.2M16.5 5c-.8 1.2-.8 2 0 3.2"/>`,
    seatvent: `<path d="M6.5 4.5v7.5a2.5 2.5 0 0 0 2.5 2.5h6"/>
               <path d="M6.5 12h6a3 3 0 0 1 3 3v4.5"/>
               <path d="M13.5 5l2.5 2.5M16 5l-2.5 2.5"/>`,
    roof: `<path d="M4 14.5c0-5 3.6-8.5 8-8.5s8 3.5 8 8.5"/>
           <path d="M8 10.5h8M9.5 6.9v3.6M14.5 6.9v3.6"/>`,
    shade: `<path d="M4 14.5c0-5 3.6-8.5 8-8.5s8 3.5 8 8.5"/>
            <path d="M6 12h12M8.5 12c0 2.5 1.5 4 3.5 4s3.5-1.5 3.5-4"/>`,
    window: `<rect x="4" y="6.5" width="16" height="11" rx="1.5"/>
             <path d="M12 6.5v11M4 12h16"/>`,
    fresh: `<path d="M5 9.5c2.5 0 2.5-2 5-2s2.5 2 5 2 2.5-2 5-2"/>
            <path d="M5 14c2.5 0 2.5-2 5-2s2.5 2 5 2 2.5-2 5-2"/>
            <path d="M5 18.5c2.5 0 2.5-2 5-2s2.5 2 5 2 2.5-2 5-2"/>`,
    steering: `<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2"/>
               <path d="M12 4v6M6.2 15l4.4-2.5M17.8 15l-4.4-2.5"/>`,
    minus: `<path d="M6 12h12"/>`,
    plus: `<path d="M12 6v12M6 12h12"/>`,
    cool: `<path d="M12 3.5v17M4.6 7.75l14.8 8.5M19.4 7.75 4.6 16.25"/>`,
    trip: `<path d="M5 19c6 0 3-7 9-7 4.5 0 3.5-5.5 5-7"/>
           <circle cx="5" cy="19" r="1.6"/><circle cx="19" cy="5" r="1.6"/>`,
    fuel: `<path d="M5.5 20V6a2 2 0 0 1 2-2h5a2 2 0 0 1 2 2v14"/><path d="M4 20h10.5"/>
           <path d="M14.5 10h2l2 2v5a1.5 1.5 0 0 1-3 0v-7.5"/><path d="M6.5 7h5v4h-5z"/>`,
  };
  const icon = (name) =>
    `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
          stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;
  const iconFilled = (name) =>
    `<svg viewBox="0 0 24 24" fill="currentColor" stroke="none" aria-hidden="true">${ICONS[name]}</svg>`;

  /* Home Assistant's dialog for a new card stands them side by side, in rows as
   * tall as the tallest: the full card's 1400 px pushed the small ones out of
   * sight. There a card shows the top of itself. */
  const GLANCE_CSS = `:host([glance]) { max-height: 400px; overflow: hidden;
      -webkit-mask-image: linear-gradient(#000 376px, transparent 400px);
      mask-image: linear-gradient(#000 376px, transparent 400px); }`;
  const glance = (el) => {
    const at = el.getRootNode().host;
    if (at && ["hui-card-picker", "hui-suggestion-card"].includes(at.localName)) el.setAttribute("glance", "");
  };

  const BASE_CSS = `${GLANCE_CSS}
    :host { display: block; }
    /* Words in a colour (ON_TEXT and the two after it). \`dark\` is the
     * card's (_readTone); a <dialog> is the windows menu, outside it. The
     * first line is for a browser without color-mix() - Chromium has it from
     * 111, Firefox from 113, Safari from 16.2: a colour it cannot work out is
     * none, and a text of the drawing that has none is not drawn. */
    :host, dialog { --geely-on: var(--primary-text-color, #1c1c1e);
      --geely-look: var(--primary-text-color, #1c1c1e); --geely-bad: #ff5a60; }
    @supports (color: color-mix(in srgb, red, blue)) {
      :host, dialog { --geely-on: ${inked(ACCENT, 50)};
        --geely-look: ${inked(AMBER, 50)};
        --geely-bad: ${inked("#ff4a51", 72)}; }
      :host([dark]), dialog[dark] { --geely-on: ${inked(ACCENT, 76)};
        --geely-look: ${inked(AMBER, 76)}; }
    }
    * { box-sizing: border-box; margin: 0; }
    .shell {
      position: relative; overflow: hidden;
      /* Makes the card itself the thing narrow-width rules are measured
       * against - see the @container rule below. The card is as narrow inside
       * a desktop dashboard column as it is on a phone, and a viewport media
       * query cannot tell the two apart. */
      container-type: inline-size;
      border-radius: var(--ha-card-border-radius, 12px);
      background:
        radial-gradient(120% 90% at 85% -10%,
          color-mix(in srgb, ${ACCENT} 9%, transparent), transparent 60%),
        var(--ha-card-background, var(--card-background-color, #fff));
      border: 1px solid var(--divider-color, rgba(120,130,140,.2));
      color: var(--primary-text-color, #1c1c1e);
      padding: 18px 20px 16px;
      font-family: var(--ha-card-font-family, var(--paper-font-body1_-_font-family, inherit));
    }
    .micro {
      font-size: 10px; font-weight: 600; letter-spacing: .18em;
      text-transform: uppercase; color: var(--secondary-text-color, #7a7f87);
      display: flex; align-items: center; gap: 6px;
    }
    .micro svg { width: 13px; height: 13px; opacity: .8; }
    .hairline { border: 0; border-top: 1px solid var(--divider-color, rgba(120,130,140,.18)); margin: 14px 0 12px; }
    .num { font-weight: 200; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; line-height: 1; }

    .car { width: 100%; height: auto; display: block; }
    /* The compact card's car is a doorway to the full one. */
    .carwrap.expandable { cursor: pointer; border-radius: 10px; outline: none;
      transition: transform .18s ease, filter .18s ease; }
    .carwrap.expandable:hover { transform: translateY(-1px); filter: brightness(1.06); }
    .carwrap.expandable:focus-visible { box-shadow: 0 0 0 2px ${ACCENT}; }
    /* the photo variant - see CAR_PHOTO */
    /* isolation: the ground shadow sits at z-index -1, behind the image but
     * still inside this box. The bottom margin is the room the drawing keeps
     * under its tyres for the same shadow. */
    .photo { position: relative; width: 100%; line-height: 0; isolation: isolate;
      margin-bottom: 3%; }
    .photo img { width: 100%; height: auto; display: block; }
    /* A wrong path must not leave lamps floating over a broken-image glyph. */
    .photo.broken img { visibility: hidden; }
    .photo.broken .lamps, .photo.broken .ground { display: none; }
    /* CAR_SVG's .shadow and .glow ellipses, in the photo's proportions. */
    .photo .ground { position: absolute; z-index: -1; border-radius: 50%;
      transform: translate(-50%,-50%); filter: blur(5px); }
    .photo .ground.shadow { width: 84%; height: 7%; background: rgba(0,0,0,.28); }
    .photo .ground.glow { width: 79%; height: 6%; background: transparent; }
    .photo.charging .ground.glow {
      background: color-mix(in srgb, ${ACCENT} 38%, transparent); }
    .photo .lamps { position: absolute; inset: 0; pointer-events: none; }
    .photo .lamp, .photo .pind {
      position: absolute; transform: translate(-50%,-50%); border-radius: 50%;
    }
    .photo .lamp { opacity: 0; transition: opacity .45s ease; }
    .photo .lamp.on { opacity: 1; }
    .photo .lamp.headlight { width: 13%; height: 19%; filter: blur(2px);
      background: radial-gradient(ellipse at center,
        rgba(255,250,235,.95), rgba(205,230,255,.4) 45%, transparent 70%); }
    .photo .lamp.taillight { width: 11%; height: 17%; filter: blur(2px);
      background: radial-gradient(ellipse at center,
        rgba(255,80,80,.95), rgba(225,40,40,.4) 45%, transparent 70%); }
    .photo .lamp.port { width: 9%; height: 17%; filter: blur(1.5px);
      background: radial-gradient(ellipse at center,
        ${ACCENT}, transparent 65%); }
    .photo.plugged .lamp.port { opacity: .4; }
    .photo.braked .lamp.taillight { opacity: .38; }
    .photo .lamp.taillight.on { opacity: 1; }
    .photo.charging .lamp.port { opacity: 1; }
    .photo .pind { width: 13px; height: 13px; background: ${AMBER};
      opacity: 0; transition: opacity .3s ease;
      box-shadow: 0 0 9px 2px ${AMBER}; }
    .photo .pind.on { opacity: 1; animation: geely-blink 1.4s ease infinite; }
    .car .shadow { fill: rgba(0,0,0,.28); }
    .car .glow { fill: transparent; transition: fill .5s ease; }
    .car .paint { fill: var(--geely-car-paint, url(#gp)); stroke: rgba(0,0,0,.18); stroke-width: 1.5; }
    .car .rocker { fill: rgba(0,0,0,.18); }
    .car .crease { stroke: rgba(255,255,255,.4); stroke-width: 1.6; fill: none; }
    .car .glass { fill: url(#gg); }
    .car .streak { stroke: rgba(255,255,255,.14); stroke-width: 7; stroke-linecap: round; }
    .car .ducktail { stroke: rgba(0,0,0,.4); stroke-width: 4; stroke-linecap: round; }
    .car .haunch { stroke: rgba(255,255,255,.28); stroke-width: 2.5; fill: none; }
    .car .pillar { stroke: rgba(0,0,0,.4); stroke-width: 4; }
    .car .mirror { fill: #6d7681; stroke: rgba(0,0,0,.2); }
    .car .handle { fill: rgba(0,0,0,.25); }
    .car .headlight { fill: #eef4fa; stroke: rgba(0,0,0,.12); }
    .car .taillight { fill: #d05252; opacity: .9; }
    .car .port { fill: rgba(0,0,0,.22); }
    .car .portdot { fill: rgba(255,255,255,.35); transition: fill .3s ease; }
    .car .tire { fill: #20242a; }
    .car .disc { fill: none; stroke: #4a525b; stroke-width: 9; }
    .car .hubcap { fill: #cfd5db; }
    .car .cladding { stroke: #262b31; stroke-width: 14; fill: none; }
    .car .mirror { fill: #3a424d; }
    .car .spokes path { fill: #cfd5db; }
    .car .disc { fill: #23272d; }
    .car .rimring { fill: none; stroke: #b9c0c8; stroke-width: 2.5; }
    .car .ind { fill: ${AMBER}; opacity: 0; transition: opacity .3s ease; }
    .car .ind.on { opacity: 1; animation: geely-blink 1.4s ease infinite; }
    @keyframes geely-blink { 50% { opacity: .35; } }
    .car.charging .glow { fill: color-mix(in srgb, ${ACCENT} 38%, transparent); }
    .car.charging .portdot { fill: ${ACCENT}; filter: drop-shadow(0 0 4px ${ACCENT}); }

    .chips { display: flex; flex-wrap: wrap; gap: 6px; }
    .chip {
      display: inline-flex; align-items: center; gap: 5px;
      font: inherit; letter-spacing: inherit; line-height: inherit;
      font-size: 11px; font-weight: 500; padding: 4px 10px; border-radius: 999px;
      border: 1px solid var(--divider-color, rgba(120,130,140,.25));
      color: var(--secondary-text-color, #7a7f87); white-space: nowrap;
    }
    .chip svg { width: 12px; height: 12px; }
    .chip.on {
      color: ${ON_TEXT};
      border-color: color-mix(in srgb, ${ACCENT} 55%, transparent);
      background: color-mix(in srgb, ${ACCENT} 15%, transparent);
      font-weight: 600;
    }
    .chip.warn {
      color: ${WARN_TEXT};
      border-color: color-mix(in srgb, ${AMBER} 55%, transparent);
      background: color-mix(in srgb, ${AMBER} 15%, transparent);
      font-weight: 600;
    }
    /* A clickable chip whose lit fraction (--lvl 0..1) shows how far open the
     * windows are - a vent crack lights a sliver, fully down lights it all. */
    .chip.lvl {
      color: ${ON_TEXT}; font-weight: 600; cursor: pointer;
      border-color: color-mix(in srgb, ${ACCENT} 55%, transparent);
      background: linear-gradient(to right,
        color-mix(in srgb, ${ACCENT} 22%, transparent) calc(var(--lvl, 0) * 100%),
        transparent calc(var(--lvl, 0) * 100%));
    }
    .chip.lvl:hover { border-color: color-mix(in srgb, ${ACCENT} 80%, transparent); }
    .win-menu { background: var(--ha-card-background, var(--card-background-color, #1c1c1e));
      color: var(--primary-text-color, #e6e6e6); border-radius: 16px; padding: 16px;
      display: flex; flex-direction: column; gap: 10px; min-width: 220px;
      box-shadow: 0 18px 50px -12px rgba(0,0,0,.6); }
    .win-menu h4 { margin: 0 0 2px; font-size: 13px; font-weight: 600; }
    .win-menu button { font: inherit; padding: 12px; border-radius: 12px; cursor: pointer;
      border: 1px solid color-mix(in srgb, ${ACCENT} 45%, transparent);
      background: color-mix(in srgb, ${ACCENT} 14%, transparent); color: ${ON_TEXT}; }
    .win-menu button:hover { background: color-mix(in srgb, ${ACCENT} 26%, transparent); }
    .actions { display: flex; gap: 8px; justify-content: space-between; }
    .act {
      flex: 1; display: flex; flex-direction: column; align-items: center; gap: 5px;
      padding: 10px 2px 8px; border-radius: 14px; border: 1px solid var(--divider-color, rgba(120,130,140,.2));
      background: transparent; color: var(--primary-text-color); cursor: pointer;
      transition: transform .08s ease, border-color .15s ease, color .15s ease;
      -webkit-tap-highlight-color: transparent;
    }
    .act svg { width: 21px; height: 21px; }
    .act span { font-size: 9.5px; font-weight: 600; letter-spacing: .08em; text-transform: uppercase;
                color: var(--secondary-text-color); }
    .act:active { transform: scale(.94); }
    .act:hover { border-color: color-mix(in srgb, currentColor 35%, transparent); }
    /* Active state. It used to be a 45%-tinted outline and a coloured icon,
     * which on the mini and strip cards - where the labels are hidden - left an
     * "on" button almost indistinguishable from an off one. A state worth
     * showing is worth showing properly: a filled tint so it reads as solid, a
     * firmer edge, a soft lift, and the label joining in rather than staying
     * grey. Same language for amber, so "active" and "needs a look" are told
     * apart by hue and never by intensity. */
    .act.on {
      color: ${ON_TEXT};
      border-color: color-mix(in srgb, ${ACCENT} 60%, transparent);
      background: color-mix(in srgb, ${ACCENT} 16%, transparent);
      box-shadow: inset 0 0 0 1px color-mix(in srgb, ${ACCENT} 22%, transparent),
                  0 3px 14px -8px color-mix(in srgb, ${ACCENT} 90%, transparent);
    }
    .act.on span { color: ${ON_TEXT}; }
    .act.on svg { opacity: 1; }
    .act.on:hover { background: color-mix(in srgb, ${ACCENT} 24%, transparent); }
    .act.armed {
      color: ${WARN_TEXT};
      border-color: ${AMBER};
      background: color-mix(in srgb, ${AMBER} 18%, transparent);
      animation: geely-arm 1s ease infinite;
    }
    .act.armed span { color: ${WARN_TEXT}; letter-spacing: 0; }
    .act[disabled] { opacity: .35; pointer-events: none; }
    /* A row too wide for the card (_fitActions). First its labels give up
     * their letter spacing (snug), which is often enough. The compact card's
     * line of buttons goes in two after that (half), and gives up the spacing
     * there as well (close) before it gives up a letter. A row still too
     * wide goes tight: its buttons share the width equally and a label too
     * long for its button ends in an ellipsis, rather than the last buttons
     * running past the card's edge. A button's least width is otherwise its
     * label's longest word, in the full and top cards' grid as in the compact
     * card's row; at 0 the grid's 1fr columns and the row's flex: 1 share the
     * width equally. Cut across only, so an accent above a capital is never
     * cut. */
    .actions.snug .act span, .actions.close .act span, .actions.tight .act span { letter-spacing: 0; }
    /* Arabic letters are joined, and spacing pulls them apart. */
    :host([arabic]) * { letter-spacing: 0 !important; }
    .actions.half, .actions.close, .actions.line.tight {
      display: grid; grid-template-columns: repeat(var(--half), 1fr); }
    .actions.tight .act { min-width: 0; }
    .actions.tight .act span { max-width: 100%; overflow-x: clip;
      text-overflow: ellipsis; }

    /* Navigation links. Deliberately quieter than the command buttons beside
     * them: they open a map app rather than doing anything to the car. */
    .cbtn.nav { text-decoration: none; color: var(--secondary-text-color); }
    .cbtn.nav:hover { color: var(--primary-text-color); }
    /* The same link as an icon button (#87). An anchor inherits what a button
     * does not - the underline and the card's line height - and either would
     * set it apart from the buttons beside it. */
    .act.nav { text-decoration: none; line-height: normal; }

    /* The second bar, on a car with a tank. Deliberately not the accent
     * colour: the two bars must not be mistaken for one another at a glance. */
    .bar.fuel { margin-top: 4px; }
    .bar.fuel i { background: var(--geely-fuel, #8b93a1); }

    /* While the car is moving. Amber rather than red: nothing is wrong, the
     * controls are simply not available yet. */
    .driving {
      display: flex; align-items: center; gap: 10px;
      margin: 0 0 14px; padding: 9px 12px;
      border-radius: 12px;
      border: 1px solid color-mix(in srgb, ${AMBER} 40%, transparent);
      background: color-mix(in srgb, ${AMBER} 12%, transparent);
      color: ${WARN_TEXT};
    }
    .driving svg { width: 20px; height: 20px; flex: none; }
    .driving span {
      display: flex; flex-direction: column; gap: 1px; min-width: 0;
      font-size: 11px; line-height: 1.35;
      color: var(--secondary-text-color, #7a7f87);
    }
    .driving b {
      font-size: 10px; font-weight: 700; letter-spacing: .18em;
      text-transform: uppercase; color: ${WARN_TEXT};
    }
    /* Every disabled control reads the same, whichever class the card used. */
    .blocked { opacity: .35 !important; pointer-events: none; filter: saturate(.4); }
    @keyframes geely-arm { 50% { border-color: color-mix(in srgb, ${AMBER} 35%, transparent); } }
    .bar { position: relative; height: 5px; border-radius: 999px; overflow: hidden;
           background: color-mix(in srgb, currentColor 12%, transparent); }
    .bar > i { position: absolute; inset: 0 auto 0 0; border-radius: 999px;
               background: ${ACCENT}; transition: width .6s ease; }
    .bar.low > i { background: ${AMBER}; }
    .bar.charging > i::after {
      content: ""; position: absolute; inset: 0;
      background: linear-gradient(90deg, transparent, rgba(255,255,255,.5), transparent);
      animation: geely-shimmer 1.6s linear infinite;
    }
    @keyframes geely-shimmer { from { transform: translateX(-100%);} to { transform: translateX(100%);} }
    .unavail { opacity: .5; }
    .crow { display:flex; gap:8px; align-items:stretch; margin-top:8px; }
    .crow.wrap { flex-wrap: wrap; }
    .temp { display:flex; align-items:center; gap:2px; flex:none;
            border:1px solid var(--divider-color, rgba(120,130,140,.25));
            border-radius:14px; padding:2px; }
    .temp.on {
      border-color: color-mix(in srgb, ${ACCENT} 60%, transparent);
      background: color-mix(in srgb, ${ACCENT} 12%, transparent);
    }
    .temp.on .tval { color: ${ON_TEXT}; }
    .temp .tval { min-width:52px; text-align:center; font-size:16px; font-weight:600;
                  font-variant-numeric: tabular-nums; }
    .csub { margin-top:10px; }
    .cstep { border:none; background:none; color:var(--primary-text-color);
             width:40px; height:40px; border-radius:12px; cursor:pointer;
             display:flex; align-items:center; justify-content:center;
             -webkit-tap-highlight-color: transparent; }
    .cstep:active { transform: scale(.92); }
    .cstep svg { width:16px; height:16px; }
    .cbtn { display:flex; align-items:center; gap:6px; padding:10px 12px;
            border:1px solid var(--divider-color, rgba(120,130,140,.25));
            border-radius:14px; background:none; cursor:pointer;
            color: var(--primary-text-color); font: inherit; font-size:12px;
            min-height:40px; -webkit-tap-highlight-color: transparent;
            transition: transform .1s ease; }
    .cbtn:active { transform: scale(.95); }
    .cbtn svg { width:17px; height:17px; }
    .cbtn b { font-weight:600; font-size:11px; color: var(--secondary-text-color); }
    .cbtn.on {
      color:${ON_TEXT};
      border-color: color-mix(in srgb, ${ACCENT} 60%, transparent);
      background: color-mix(in srgb, ${ACCENT} 16%, transparent);
      box-shadow: 0 3px 14px -8px color-mix(in srgb, ${ACCENT} 90%, transparent);
    }
    /* The level - Low / Medium / High - is the whole point of a seat button, so
     * it gets the strongest treatment on the card. */
    .cbtn.on b { color:${ON_TEXT}; font-weight: 700; }
    /* Seat / wheel heat show their LEVEL as a proportional fill: full at the
     * top level (identical to .on), a third and two-thirds of the button
     * width at the lower ones, nothing when off - so the setting reads at a
     * glance, not just from the label. --lvl is 0..1. The button carries both
     * the on and lvl classes; defined after .on, this rule wins the background,
     * and the on class keeps it counting as an active button everywhere else. */
    .cbtn.lvl {
      color:${ON_TEXT};
      border-color: color-mix(in srgb, ${ACCENT} 60%, transparent);
      background: linear-gradient(to right,
        color-mix(in srgb, ${ACCENT} 16%, transparent) calc(var(--lvl, 0) * 100%),
        transparent calc(var(--lvl, 0) * 100%));
      box-shadow: 0 3px 14px -8px color-mix(in srgb, ${ACCENT} 90%, transparent);
      transition: background .3s ease;
    }
    .cbtn.lvl b { color:${ON_TEXT}; font-weight: 700; }
    @media (hover: hover) {
      .cstep:hover, .cmini:hover { background: rgba(120,130,140,.15); }
    }
    /* The temperature stepper and the two rapid presets are one row, and on a
     * phone the third one dropped to a line of its own, leaving a gap beside
     * the second (#29). A row that would (_fitActions) is pinned to a single
     * line and the horizontal padding pays for it - nothing vertical changes,
     * so every tap target keeps its height, and the steppers keep their
     * width. A label that is still too long takes a second line inside its
     * button. Where that is not enough either - a column of 300px, or a
     * language with longer words - the two presets go to a line of their own
     * together, with no gap beside them (split).
     *
     * Only this row. The seat and air rows carry three to five buttons and are
     * meant to wrap; forcing them onto one line would truncate every label. */
    .crow.temprow.pinned { flex-wrap: nowrap; gap: 6px; }
    .crow.temprow.pinned .cbtn { padding: 10px 9px; min-width: 0; }
    .crow.temprow.pinned .cbtn span {
      overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical;
      -webkit-line-clamp: 2; line-height: 1.2; text-align: start; hyphens: auto;
    }
    .crow.temprow.pinned .temp .tval { min-width: 46px; }
    .crow.temprow.split > * { flex: 1 1 40%; justify-content: center; }
    .crow.temprow.split .temp { flex-basis: 100%; }
    .cpair { display:flex; align-items:center; gap:6px; padding:4px 6px 4px 12px;
             border:1px solid var(--divider-color, rgba(120,130,140,.25));
             border-radius:14px; font-size:12px; }
    .cpair svg { width:17px; height:17px; }
    .cpair.on {
      color:${ON_TEXT};
      border-color: color-mix(in srgb, ${ACCENT} 60%, transparent);
      background: color-mix(in srgb, ${ACCENT} 14%, transparent);
    }
    .ctime { display:flex; align-items:center; gap:7px; padding:0 6px 0 12px;
             border:1px solid var(--divider-color, rgba(120,130,140,.25));
             border-radius:14px; font-size:12px; color: var(--secondary-text-color); }
    .ctime input { border:none; background:none; color: var(--primary-text-color);
                   font: inherit; font-size:13px; font-variant-numeric: tabular-nums;
                   padding:9px 2px; min-height:38px; cursor:pointer; width:74px; }
    .ctime input:focus { outline:none; }
    .ctime input::-webkit-calendar-picker-indicator { filter: invert(.5); cursor:pointer; }
    .wallbox { margin:10px 0 4px; padding:10px 12px; border-radius:14px;
      border:1px solid var(--divider-color, rgba(120,130,140,.22)); }
    .wallbox .wb-head { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
    .wallbox .wb-head b { font-size:13px; font-weight:600; }
    .wallbox .wb-state { font-size:12px; color: var(--secondary-text-color); }
    .wallbox.charging .wb-state { color:${ON_TEXT}; font-weight:600; }
    .wallbox.fault .wb-state { color:${BAD_TEXT}; font-weight:600; }
    .wallbox .wb-read { display:flex; gap:12px; margin-top:4px; font-size:12px;
      color: var(--secondary-text-color); }
    .wallbox .wb-acts { display:flex; gap:8px; margin-top:8px; }
    .wallbox .wb-acts .cbtn { flex:1; justify-content:center; }
    .wallbox .cbtn.armed { border-color: color-mix(in srgb, ${AMBER} 70%, transparent); }
    .cmini { border:1px solid var(--divider-color, rgba(120,130,140,.3));
             background:none; color:var(--primary-text-color); font:inherit;
             font-size:11.5px; padding:8px 11px; min-height:34px; border-radius:10px;
             cursor:pointer; -webkit-tap-highlight-color: transparent; }
    .cmini:active { transform: scale(.95); }
    /* As wide as the longer of "Open" and "sure?", whichever it says: one that
     * grew as it asked could send its pair to the next line, and the second
     * tap to another cover. */
    .cmini[data-room]::after { content: attr(data-room); display: block;
             height: 0; overflow: hidden; visibility: hidden; }
    .cmini.armed, .win-menu button.armed {
      color: ${WARN_TEXT};
      border-color: ${AMBER};
      background: color-mix(in srgb, ${AMBER} 18%, transparent);
    }
    .cartop { display: block; width: 100%; overflow: visible; direction: ltr; }
    .cartop .paint { fill: var(--geely-car-paint, url(#tp)); }
    .cartop .fall { fill: url(#tpv); }
    .cartop .panel { stroke: rgba(0,0,0,.22); stroke-width: 1.2; }
    .cartop .outline { fill: none; stroke: rgba(0,0,0,.22); stroke-width: 1.3; }
    .cartop .carshadow { fill: #000; opacity: .45; }
    .cartop .glass { fill: url(#tg); }
    .cartop .sideglass { fill: url(#tsg); }
    .cartop .streak { stroke: #fff; stroke-opacity: .08; stroke-width: 16; }
    .cartop .streak.wide { stroke-opacity: .07; stroke-width: 26; }
    .cartop .rim { fill: none; stroke: rgba(0,0,0,.3); stroke-width: 1.2; }
    .cartop .cowl { fill: #14181d; }
    .cartop .wiper { stroke: #0c0f12; stroke-width: 2.2; stroke-linecap: round; }
    .cartop .pillar, .cartop .fin { fill: #0c0f13; }
    .cartop .shade { fill: #000; opacity: .2; }
    .cartop .sheen { fill: #fff; opacity: .2; }
    .cartop .crease { stroke: #fff; stroke-opacity: .55; stroke-width: 1.3; fill: none; }
    .cartop .tire { fill: #2e333b; stroke: rgba(255,255,255,.07); }
    .cartop .headlight { fill: #eef4fa; stroke: rgba(0,0,0,.15); }
    .cartop .lightbar { stroke: #eef4fa; stroke-width: 2; stroke-linecap: round; fill: none; }
    .cartop .hl-glow { fill: #fffbe8; opacity: 0; }
    .cartop .tail { fill: #c43c42; }
    .cartop .tl-glow { fill: #ff3b3b; opacity: 0; }
    .cartop .tailbar { stroke: #d24b50; stroke-width: 2.6; stroke-linecap: round; fill: none; }
    .cartop .port { fill: rgba(0,0,0,.3); }
    .cartop .portdot { fill: rgba(255,255,255,.35); }
    .cartop .inside { fill: #0b0e12; }
    .cartop .seat { fill: #232931; }
    .cartop .seat2 { fill: #2c333c; }
    .cartop .console { fill: #161b21; }
    .cartop .wheel { fill: none; stroke: #3a424c; stroke-width: 3.5; }
    .cartop .bay { fill: #151a20; stroke: #262c34; }
    .cartop .bay-cap { fill: #2b6f8c; }
    .cartop .bay-box { fill: #1d2228; }
    .cartop .ribs { stroke: #1a1f26; stroke-width: 2; }
    .cartop .sunline { fill: rgba(255,255,255,.22); }
    .cartop .ind { fill: ${AMBER}; opacity: 0; }
    .cartop .ind.on { opacity: 1; animation: geely-blink 1.4s ease infinite; }
    .cartop .edge { stroke: ${AMBER}; stroke-width: 2.4; fill: none; opacity: 0; transition: opacity .4s ease; }
    .cartop .win.open { fill: #050608; }
    .cartop .win-open { fill: none; stroke: ${AMBER}; stroke-width: 1.4; stroke-dasharray: 3 2.5; }
    /* Moving dashes - the air through an open window, the charge along the
     * cable, the road while driving - repaint the drawing on every frame,
     * so they run for a few seconds each time the card draws rather than for
     * a whole charge or drive. */
    .cartop .air { fill: none; stroke: #9fd8ff; stroke-width: 1.4; stroke-linecap: round; opacity: .8;
                   stroke-dasharray: 10 40; animation: geely-air 1.6s linear 4; }
    .cartop .glow { fill: transparent; transition: fill .5s ease; }
    .cartop .beam, .cartop .blink, .cartop .rip, .cartop .clim, .cartop .lane { opacity: 0; }
    .cartop .blink { fill: #ffb347; }
    .cartop .rip { fill: none; stroke: ${ACCENT}; stroke-width: 2; }
    .cartop .lane { stroke: var(--secondary-text-color); stroke-width: 3; stroke-dasharray: 26 22; fill: none; }
    .cartop .cable, .cartop .plug, .cartop .cable-flow { opacity: 0; transition: opacity .4s ease; }
    .cartop .cable { stroke: #59626d; stroke-width: 6; fill: none; stroke-linecap: round; }
    .cartop .cable-flow { stroke: ${ACCENT}; stroke-width: 2; fill: none; stroke-linecap: round; stroke-dasharray: 3 11; }
    .cartop .plug { fill: #2a2f36; stroke: rgba(255,255,255,.18); }
    .cartop .lift { fill: #fff; opacity: 0; transition: opacity .6s ease; }
    .cartop .gate-shadow { fill: #000; opacity: 0; transition: opacity .6s ease; }
    .cartop .tyre-ring { fill: none; stroke-width: 2.5; opacity: 0; }
    .cartop .tyre-glow { opacity: 0; }
    /* What moves turns about its own hinge, written as translate, turn and
     * translate back, so no browser has to agree on a transform origin. */
    .cartop .door, .cartop .mirror-g, .cartop .hood-panel, .cartop .tailgate, .cartop .sunpanel,
    .cartop .tire, .cartop .rip { transform-box: view-box; transform-origin: 0 0; }
    .cartop .door, .cartop .mirror-g, .cartop .hood-panel, .cartop .tailgate, .cartop .sunpanel,
    .cartop .tire { transition: transform .8s cubic-bezier(.22,.8,.2,1); }
    .cartop .door.fl { transform: translate(72px,232px) rotate(0deg) translate(-72px,-232px); }
    .cartop.d-fl .door.fl { transform: translate(72px,232px) rotate(20deg) translate(-72px,-232px); }
    .cartop .door.rl { transform: translate(72px,382px) rotate(0deg) translate(-72px,-382px); }
    .cartop.d-rl .door.rl { transform: translate(72px,382px) rotate(20deg) translate(-72px,-382px); }
    .cartop .door.fr { transform: translate(328px,232px) rotate(0deg) translate(-328px,-232px); }
    .cartop.d-fr .door.fr { transform: translate(328px,232px) rotate(-20deg) translate(-328px,-232px); }
    .cartop .door.rr { transform: translate(328px,382px) rotate(0deg) translate(-328px,-382px); }
    .cartop.d-rr .door.rr { transform: translate(328px,382px) rotate(-20deg) translate(-328px,-382px); }
    .cartop.d-fl .door.fl .edge, .cartop.d-rl .door.rl .edge,
    .cartop.d-fr .door.fr .edge, .cartop.d-rr .door.rr .edge { opacity: .95; }
    .cartop .mirror-g.l { transform: translate(73px,231px) rotate(0deg) translate(-73px,-231px); }
    .cartop.locked .mirror-g.l { transform: translate(73px,231px) rotate(-60deg) translate(-73px,-231px); }
    .cartop .mirror-g.r { transform: translate(327px,231px) rotate(0deg) translate(-327px,-231px); }
    .cartop.locked .mirror-g.r { transform: translate(327px,231px) rotate(60deg) translate(-327px,-231px); }
    .cartop .hood-panel { transform: translate(0px,208px) scale(1,1) translate(0px,-208px); }
    .cartop.hood .hood-panel { transform: translate(0px,208px) scale(1,.5) translate(0px,-208px); }
    .cartop.hood .hood-panel .lift, .cartop.trunk .tailgate .lift { opacity: .22; }
    /* The tailgate swings up on its roof hinge, so from above it shortens toward that hinge. */
    .cartop .tailgate { transform: translate(200px,573px) scale(1,1) translate(-200px,-573px); }
    .cartop.trunk .tailgate { transform: translate(200px,573px) scale(1.05,.42) translate(-200px,-573px); }
    .cartop.trunk .gate-shadow { opacity: .6; }
    .cartop .sunpanel { transform: translate(0px,0px); }
    .cartop.sun .sunpanel { transform: translate(0px,96px); }
    .cartop.sun .sunline { fill: ${AMBER}; }
    .cartop.lights .hl-glow, .cartop.lights .tl-glow { opacity: 1; }
    .cartop.lights .beam { opacity: .9; transition: opacity .6s ease .25s; }
    .cartop.lights .headlight { fill: #fff; }
    .cartop.lights .tail { fill: #ff4d4d; }
    .cartop.lights .tailbar { stroke: #ff5a5a; }
    .cartop.power .hl-glow { animation: geely-poweron .9s ease-out 1; }
    .cartop.flash .blink, .cartop.flash .hl-glow,
    .cartop.find .blink, .cartop.find .hl-glow { animation: geely-flash 1.5s steps(1) 1; }
    .cartop.find .rip { animation: geely-ripple 2s ease-out 1; }
    .cartop.find .rip.r2 { animation-delay: .35s; }
    .cartop.find .rip.r3 { animation-delay: .7s; }
    .cartop.plugged .cable, .cartop.plugged .plug,
    .cartop.charging .cable, .cartop.charging .plug { opacity: 1; }
    .cartop.plugged .portdot { fill: #8fe8cd; }
    .cartop.charging .portdot { fill: ${ACCENT}; filter: drop-shadow(0 0 4px ${ACCENT}); }
    .cartop.charging .glow { fill: color-mix(in srgb, ${ACCENT} 30%, transparent);
                             animation: geely-breathe 2.8s ease-in-out infinite; }
    .cartop.charging .cable-flow { opacity: 1; animation: geely-flow 1.1s linear 6; }
    .cartop.cl-heat .clim.heat, .cartop.cl-cool .clim.cool { opacity: .5; animation: geely-breathe 3.4s ease-in-out infinite; }
    .cartop.moving .lane { opacity: .45; animation: geely-lane .7s linear 10; }
    /* Tires: low reads amber, flat reads red and bulging, and one silent
     * sensor among reporting ones gets a dashed ring. */
    .cartop .tyre.fl .tire { transform: translate(62px,153px) scale(1,1) translate(-62px,-153px); }
    .cartop .tyre.fl.flat .tire { transform: translate(62px,153px) scale(1.32,.96) translate(-62px,-153px); }
    .cartop .tyre.fr .tire { transform: translate(338px,153px) scale(1,1) translate(-338px,-153px); }
    .cartop .tyre.fr.flat .tire { transform: translate(338px,153px) scale(1.32,.96) translate(-338px,-153px); }
    .cartop .tyre.rl .tire { transform: translate(62px,534px) scale(1,1) translate(-62px,-534px); }
    .cartop .tyre.rl.flat .tire { transform: translate(62px,534px) scale(1.32,.96) translate(-62px,-534px); }
    .cartop .tyre.rr .tire { transform: translate(338px,534px) scale(1,1) translate(-338px,-534px); }
    .cartop .tyre.rr.flat .tire { transform: translate(338px,534px) scale(1.32,.96) translate(-338px,-534px); }
    .cartop .tyre.low .tire { fill: #5a4318; }
    .cartop .tyre.low .tyre-ring { stroke: ${AMBER}; opacity: 1; }
    .cartop .tyre.low .tyre-glow { fill: ${AMBER}; opacity: .55; animation: geely-pulse 1.8s ease-in-out infinite; }
    .cartop .tyre.flat .tire { fill: #5c1d21; }
    .cartop .tyre.flat .tyre-ring { stroke: #ff5a60; opacity: 1; }
    .cartop .tyre.flat .tyre-glow { fill: #ff4d55; opacity: .7; animation: geely-pulse .9s ease-in-out infinite; }
    .cartop .tyre.na .tire { opacity: .35; }
    .cartop .tyre.na .tyre-ring { stroke: var(--secondary-text-color); stroke-dasharray: 5 4; opacity: 1; }
    .cartop text { font-family: inherit; }
    .tv-val { font-size: 21px; font-weight: 600; fill: var(--primary-text-color);
              font-variant-numeric: tabular-nums; }
    .tv-lab { font-size: 12.5px; letter-spacing: .1em; fill: var(--secondary-text-color); }
    .tv-val.low, .tv-lab.low { fill: ${WARN_TEXT}; }
    .tv-val.flat, .tv-lab.flat { fill: ${BAD_TEXT}; }
    .tv-val.low, .tv-val.flat { animation: geely-blink 1.4s ease infinite; }
    .tv-stat { font-size: 17px; font-weight: 700; fill: var(--primary-text-color); }
    .tv-lab.onbody { fill: #5b6370; }
    .tv-stat.onbody { fill: #3a4149; }
    .tv-stat.open.onbody { fill: #b97a14; }
    .tv-stat.open { fill: ${AMBER}; font-weight: 600; animation: geely-blink 1.4s ease infinite; }
    .tv-lab.onglass { fill: rgba(255,255,255,.6); }
    .tv-stat.onglass { fill: rgba(255,255,255,.88); }
    .tv-stat.open.onglass { fill: ${AMBER}; }
    @keyframes geely-air { from { stroke-dashoffset: 50; } to { stroke-dashoffset: 0; } }
    @keyframes geely-pulse { 0%, 100% { opacity: .25; } 50% { opacity: .8; } }
    @keyframes geely-breathe { 0%, 100% { opacity: .55; } 50% { opacity: 1; } }
    @keyframes geely-flow { to { stroke-dashoffset: -28; } }
    @keyframes geely-lane { to { stroke-dashoffset: -48; } }
    @keyframes geely-flash { 0% { opacity: 1; } 16% { opacity: 0; } 33% { opacity: 1; } 50% { opacity: 0; }
                             66% { opacity: 1; } 83%, 100% { opacity: 0; } }
    @keyframes geely-poweron { 0% { opacity: 0; } 12% { opacity: 1; } 20% { opacity: .2; } 32%, 100% { opacity: 1; } }
    @keyframes geely-ripple {
      0% { opacity: .9; transform: translate(200px,360px) scale(.4) translate(-200px,-360px); }
      100% { opacity: 0; transform: translate(200px,360px) scale(2.3) translate(-200px,-360px); } }
    /* animations: false in the card's options, or the system's reduced motion:
     * every state still shows, at once and still. */
    .cartop.noanim, .cartop.noanim * { animation: none !important; transition: none !important; }
    @media (prefers-reduced-motion: reduce) {
      .cartop, .cartop * { animation: none !important; transition: none !important; }
    }
  `;

  /* ------------------------------------------------------------ base ----- */

  // ::backdrop cannot be set inline, so the expand dialog's backdrop needs a
  // real stylesheet rule. Injected once into the document head (the dialog
  // lives in document.body, not a shadow root - see _openFullCard).
  let _expandBackdropDone = false;
  const _ensureExpandBackdropStyle = () => {
    if (_expandBackdropDone) return;
    _expandBackdropDone = true;
    const st = document.createElement("style");
    st.textContent = "dialog.geely-expand::backdrop{background:rgba(0,0,0,.62)}";
    document.head.appendChild(st);
  };

  /* showModal() focuses the first control inside a dialog - a button of the
   * pop-up's card, or Open in the windows menu - where Enter, held or meant
   * for something else, would send it. The dialog itself takes the focus
   * instead; Tab still reaches every control and Escape still closes it. */
  const _showModalUnfocused = (dlg) => {
    dlg.tabIndex = -1;
    dlg.style.outline = "none";
    if (!dlg.dataset.noRepeat) {
      dlg.dataset.noRepeat = "1";
      dlg.addEventListener("keydown", _dropRepeatedPress, true);
    }
    dlg.showModal();
    dlg.focus();
  };

  /* A key held down repeats, and a repeated Enter presses the focused button
   * once per repeat: enough for a held key to arm a two-tap action and
   * confirm it. Only a fresh press counts. (Space presses on release, once;
   * its repeats are dropped too, which costs nothing.) */
  function _dropRepeatedPress(ev) {
    if (ev.repeat && (ev.key === "Enter" || ev.key === " ")) ev.preventDefault();
  }

  class GeelyCardBase extends HTMLElement {
    static getStubConfig() { return {}; }
    static getConfigElement() { return formFor(this); }

    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      // A held Enter repeats, and each repeat presses the focused button
      // again: an armed Unlock would confirm itself (_guarded).
      this.shadowRoot.addEventListener("keydown", _dropRepeatedPress, true);
      // A drawing in the middle of a press on one of the card's buttons
      // loses the press (_followPress).
      this.shadowRoot.addEventListener("pointerdown", () => this._followPress(), true);
      this.shadowRoot.addEventListener("keydown", (ev) => {
        if (ev.key === " " && !ev.repeat) this._followPress();
      }, true);
      // The picker (and some dashboards) set `hass` before `setConfig` -
      // every field the render path touches must already exist.
      this._config = {};
      this._prefix = null;
      this._hass = null;
      this._map = {};
      this._numbered = {};
      this._mapFor = null;
      this._armed = null;          // suffix of the armed destructive action
      this._fits = {};             // each row's step, by its buttons (_fitRow)
      this._armedAt = 0;           // when the arming tap happened (event time)
      this._armedTimer = null;
      // Moved on when the card changes cars: a try still waiting for the old
      // car is not sent to the new one (setConfig, _send).
      this._commandContext = 0;
      this._visualHoldUntil = 0;   // greyed, not held (see _send)
      this._retryTimers = new Set();
      this._sig = "";
      this._fmtFn = null;          // the formatter the next update is compared with (set hass)
      this._timeTyped = null;      // the time field typed into, its time not sent yet (_wireTime)
      this._own = "";              // the language on the card, where it has a `language:` of its own
      this._lastKeyAt = -Infinity; // the last key pressed in a time field (_holdDrawing)
      this._heldDraw = null;       // draws a held-back update when the hold runs out (_holdDrawing)
      this._pressAt = -Infinity;   // a press on the card began, until it is over (_followPress)
      this._pressOver = null;      // ends the press being followed
      this._afterPressQueue = [];  // what waits for the press to end (_afterPress)
      this._afterPressTimer = null;
      this._drawnHass = null;      // the state the last drawing showed (_shownStale)
      this._shownTemp = NaN;       // the temperature on screen (_showPendingTemp)
      this._wasRemoved = false;    // taken off the page since (connectedCallback)
      this._tickWanted = false;    // the last drawing showed a countdown (_ensureMinuteTick)
      this._sizeWatch = null;      // measures the action rows again on a resize (_watchSize)
      this._fitFrame = 0;
    }

    /* On the page. Home Assistant's hui-card hands a new card its state
     * before it puts the card on the page, so the first drawing is made off
     * it - and a card a condition has hidden since the dashboard loaded may
     * come on much later, still showing that drawing. A countdown is drawn
     * again here, so its time left is current, and that drawing starts its
     * minute tick, which runs only on the page. Any other card keeps its
     * first drawing.
     *
     * Back on the page after leaving it, the card is drawn again. Home
     * Assistant's masonry view takes every card out and puts it back when its
     * column count changes (a phone turned on its side, the sidebar docked on
     * a wide screen), and a view left and opened again comes back the same
     * way. The way out drops an armed button's arm and stops the countdown's
     * minute tick, so the card read "sure?" with no arm behind it until Home
     * Assistant's next update, and a countdown stood still until a watched
     * state changed (an update with nothing new draws nothing). */
    connectedCallback() {
      glance(this);
      this._watchSize(true);
      // And a frame later: Home Assistant puts a view back first, and the
      // theme of its own on it after.
      this._readTone();
      requestAnimationFrame(() => this._readTone());
      // A drawing made off the page could not measure its rows (_fitActions).
      // A card drawn again here measures them as it draws; any other card
      // measures them now. Either way the first frame painted has them
      // fitted, not the frame after the observer reports the card's size.
      if (!this._wasRemoved) {
        if (this._tickWanted && this._hass) this._safeRender();
        else this._fitActions();
        return;
      }
      this._wasRemoved = false;
      if (this._hass) this._safeRender();
      else this._fitActions();
    }

    disconnectedCallback() {
      this._wasRemoved = true;
      this._watchSize(false);
      // A pending arm-timeout must not fire a render on a removed card.
      clearTimeout(this._armedTimer);
      this._armed = null;
      // A charging countdown must not keep re-rendering a removed card.
      this._ensureMinuteTick(false);
      // A time typed into a field and not sent leaves with the field
      // (_wireTime), a press under way is no longer followed, and an
      // update held back is drawn when the card comes back.
      this._timeTyped = null;
      if (this._pressOver) this._pressOver();
      this._pressAt = -Infinity;
      clearTimeout(this._heldDraw);
      this._heldDraw = null;
      // The expand dialog lives in document.body, so it will not be removed
      // with the card's own DOM - take it with us.
      this._dropExpandDialog();
      // So does the compact card's windows menu. Left up when the card left
      // the page, it stayed over whatever came next, still sending for this
      // card. A card that is only moved - taken out and put back before the
      // next task - keeps it.
      const menu = this._windowsMenu;
      if (menu) {
        setTimeout(() => {
          if (!this.isConnected && this._windowsMenu === menu) menu.close();
        }, 0);
      }
    }

    _dropExpandDialog() {
      if (!this._expandDialog) return;
      try { this._expandDialog.close(); } catch (e) { /* not open */ }
      this._expandDialog.remove();
      this._expandDialog = null;
      this._expandCard = null;
    }

    // A once-a-minute self-render so a charging countdown ticks down between
    // polls (the car reports new data only every few minutes). Idempotent: a
    // render calls this each time and it keeps the single running timer.
    // Only on the page: hui-card takes a card a visibility condition hides
    // off the page and still passes it every update. One that changed what
    // the card shows drew it and started the tick, which re-rendered the
    // hidden card each minute - and, if the card was then dropped for good,
    // ran on with nothing left to stop it. connectedCallback draws the card
    // when it arrives with a countdown or comes back, which starts the tick.
    _ensureMinuteTick(on) {
      this._tickWanted = !!on;
      on = this._tickWanted && this.isConnected;
      if (on && !this._minuteTick) {
        this._minuteTick = setInterval(() => this._tick(), 60000);
      } else if (!on && this._minuteTick) {
        clearInterval(this._minuteTick);
        this._minuteTick = null;
      }
    }

    // The minute tick's drawing is held back like an update's
    // (_holdDrawing), and owed to whatever draws next.
    _tick() {
      if (this._holdDrawing()) this._sig = "";
      else this._safeRender();
    }

    /* A row of buttons wider than the card. The full and top cards set their
     * buttons four to a row and the compact card in one row, in columns that
     * let a long word take room from the others while the row still fits.
     * Past that the row ran into the card's padding and then beyond its edge,
     * where the card's overflow cut its last buttons off - measured in
     * Chromium with the default buttons and Arial as their font, the compact
     * card's below 540px in Italian, 487px in Bulgarian and 328px in English,
     * and the full card's below 332px in Italian, 333px in Bulgarian and
     * 243px in English; the widths move with the platform's font. Such a row
     * goes snug, and if that is not enough tight (BASE_CSS); a row that fits
     * is left as it was. A row not laid out - the card hidden, as a closed
     * pop-up's is, or off the page - is not measured and keeps the fit it
     * had; one drawn while the card is hidden starts with none, and is
     * measured when the card's size comes back. Measured after each drawing,
     * when the card is put on the page, as the pop-up opens, and a frame
     * after the card's size changes (_watchSize).
     * The readings of the full and top cards go the same way, though the
     * name is older than they are. On a card wider than about 420px they
     * stand two to a row, and a column takes from the other the room its
     * widest reading needs; past that the readings ran into the card's
     * padding and beyond its edge, where the card's overflow cut them -
     * measured in Chromium with Arial, the Italian charging rows on a card
     * 425 to 450px wide. Such a grid goes to one column (`single`), as a
     * narrower card's does; one that fits keeps two. */
    _fitActions() {
      this.shadowRoot.querySelectorAll(".actions").forEach((row) => {
        const line = row.classList.contains("line");
        if (line) row.style.setProperty("--half", Math.ceil(row.childElementCount / 2));
        this._fitRow(row, () => row.scrollWidth > row.clientWidth + 1,
          line ? ["snug", "half", "close", "tight"] : ["snug", "tight"]);
      });
      this.shadowRoot.querySelectorAll(".temprow").forEach((row) =>
        this._fitRow(row, () => row.lastElementChild.offsetTop > row.firstElementChild.offsetTop + 9
          || [...row.querySelectorAll(".cbtn span")].some((word) =>
            word.scrollHeight > word.clientHeight + 1 || word.scrollWidth > word.clientWidth + 1),
        ["pinned", "split"]));
      this.shadowRoot.querySelectorAll(".grid").forEach((grid) =>
        this._fitRow(grid, () => grid.scrollWidth > grid.clientWidth + 1, ["single"]));
    }

    /* One row's fit, for the rows and grids above and the strip's line: a
     * row that is too wide (`over`) takes the first of `steps`, and while it
     * is still too wide each next one in its place. A row with no width is
     * not laid out and keeps the fit it had. So does one with a button that
     * asks "sure?": that is shorter or longer than the button's own word, and
     * in a row that went from two lines to one, or back, the second tap would
     * land on another button. */
    _fitRow(row, over, steps = ["snug", "tight"]) {
      if (!row.clientWidth) return;
      row.classList.remove(...steps);
      const acts = [...row.querySelectorAll("[data-act]")].map((b) => b.dataset.act).join();
      let step = acts && this._armed ? this._fits[acts] : undefined;
      if (step === undefined) {
        for (step = 0; step < steps.length && over(); step += 1) {
          if (step) row.classList.remove(steps[step - 1]);
          row.classList.add(steps[step]);
        }
        this._fits[acts] = step;
      } else if (step) row.classList.add(steps[step - 1]);
    }

    /* The card's size changes without a drawing - a window resized, a
     * sections view's column grown or shrunk - so the rows are measured
     * again then, a frame later: changing the layout inside the observer's
     * own callback would change the size it watches, which the browser
     * reports as a loop. Only on the page. */
    _watchSize(on) {
      if (typeof ResizeObserver !== "function") return;
      if (!on) {
        if (this._sizeWatch) this._sizeWatch.disconnect();
        cancelAnimationFrame(this._fitFrame);
        this._fitFrame = 0;
        return;
      }
      if (!this._sizeWatch) {
        this._sizeWatch = new ResizeObserver(() => {
          if (this._fitFrame) return;
          this._fitFrame = requestAnimationFrame(() => {
            this._fitFrame = 0;
            this._fitActions();
          });
        });
      }
      this._sizeWatch.observe(this);
    }

    setConfig(config) {
      const previousVehicle = this._hass && this._vehicleBinding();
      this._config = config || {};
      // YAML hands over a bare number for `prefix: 2024`; _title() and the
      // entity ids need a string.
      this._prefix = this._config.prefix ? String(this._config.prefix) : null;
      this._sig = "";
      if (this._hass) {
        this._prefix = this._prefix || this._detectPrefix(this._hass);
        if (previousVehicle !== this._vehicleBinding()) {
          this._commandContext += 1;
          this._dropPendingTemp();
          this._clearRetries();
          clearTimeout(this._armedTimer);
          this._armed = null;
          // The windows menu, armed or not, and the cached pop-up were made
          // for the old car; so was the hold its answer would start.
          if (this._windowsMenu) this._windowsMenu.close();
          this._dropExpandDialog();
          this._gateCommand = null;
          clearTimeout(this._holdTimer);
          this._holdUntil = 0;
          this._visualHoldUntil = 0;
        }
        this._safeRender();
      }
    }

    _vehicleBinding() {
      const entity = this._eid("sensor", "battery");
      const registered = (this._hass.entities || {})[entity];
      if (registered && registered.device_id) return registered.device_id;
      this._ensureMap();
      const strict = `sensor.${this._prefix}_battery`;
      if (this._hass.states[strict]) return this._exactDeviceId || strict;
      return this._deviceId || entity;
    }

    _vehicleKey(entity) {
      const ents = (this._hass && this._hass.entities) || {};
      const registered = entity && ents[entity];
      if (registered && registered.device_id) return registered.device_id;
      return (this._hass && this._vehicleBinding()) || this._prefix || "";
    }

    set hass(hass) {
      this._hass = hass;
      if (hass && hass.themes !== this._themes) {
        this._themes = hass.themes;
        requestAnimationFrame(() => this._readTone());     // once the page wears it
      }
      // An open pop-up is a full card of its own and draws entities this one
      // never watches - seats, covers, most switches - so it is fed every update,
      // before the check below can skip this card's own render. Fed only on a
      // re-render here it froze while open: a seat stayed Off on screen after
      // Low was sent, and the next tap sent Low again. Its own check keeps an
      // unchanged update cheap.
      if (this._expandCard && this._expandDialog && this._expandDialog.open) {
        try { this._expandCard.hass = hass; } catch (err) { /* its own failure */ }
      }
      // Let go of a dialled-in temperature once the entity reports it, so the
      // card stops preferring a value that is no longer pending.
      if (this._pendingTemp != null) {
        const a = ((this._st("climate.climate") || {}).attributes) || {};
        if (Number(a.temperature) === this._pendingTemp) this._pendingTemp = null;
      }
      this._update();
    }

    /* Draw the card again if Home Assistant's last update changed what it
     * shows - unless a time is being typed into one of its fields, or a
     * press on the card is under way: then the drawing waits
     * (_holdDrawing) for the first update after the field is left, or
     * TYPING_MS after the last key (_wireTime), and for the end of the
     * press (_followPress). */
    _update() {
      const hass = this._hass;
      // Nothing in here may throw: an exception from the setter happens
      // outside the render safety net and leaves the card picker's preview
      // spinning.
      try {
        if (!this._prefix) this._prefix = this._detectPrefix(hass);
        const sig = this._signature(hass);
        // A value printed through the frontend's formatter (_fmt, _tire)
        // follows the entity's display precision and the profile's number
        // format and language. A change to one of them moves no state: it
        // reaches the card as a new formatter. A new one that prints an
        // entity the card watches (_watchList) otherwise than the last one
        // draws the card again; one that prints them all alike draws nothing.
        const fmt = hass.formatEntityState;
        if (sig === this._sig) {
          if (fmt === this._fmtFn) return;
          if (this._printsAlike(this._fmtFn, fmt)) {
            this._fmtFn = fmt;
            return;
          }
        }
        // Held back, the signature and the formatter stay the ones last
        // drawn, so whatever comes next still finds the drawing owed.
        if (this._holdDrawing()) return;
        this._sig = sig;
        this._fmtFn = fmt;
      } catch (err) {
        this._sig = "error";
      }
      this._safeRender();
    }

    /* Is a time being typed, or a press on the card under way? A time is
     * typed while one of the time fields has the focus and a key was
     * pressed in one of them less than TYPING_MS ago; a press lasts from
     * the pointer or Space going down on the card to the end of its click
     * (_followPress), PRESS_MS at most. A drawing would put the fields
     * back to the car's times and take the focus with the old field: a
     * time typed into the start or the end was lost to a poll, to the
     * update after a command's hold ends, and with `cooldown: 0` to the
     * start's new time landing while the end was typed. And it replaces
     * the button being pressed, and the press is lost. So the drawing is
     * held back: the end of the press draws it, and a timer when the
     * longer of the two runs out, if nothing has drawn it first. A car
     * that starts moving is drawn at once, its controls greyed. */
    _holdDrawing() {
      const now = performance.now();
      const at = this.shadowRoot.activeElement;
      const typing = at && at.matches("input[data-time]")
        ? TYPING_MS - (now - this._lastKeyAt) : 0;
      const left = Math.max(typing, PRESS_MS - (now - this._pressAt));
      if (!(left > 0) || this._isDriving()) return false;
      clearTimeout(this._heldDraw);
      this._heldDraw = setTimeout(() => {
        this._heldDraw = null;
        this._update();
      }, left);
      return true;
    }

    /* A drawing replaces every button, and one in the middle of a press
     * on a button lost the press: no click came, in Chromium and Firefox,
     * when the card was drawn while a mouse button or Space was held down
     * on it, or inside their release. An update landing in the middle of
     * a tap on Lock, and the card sent nothing, without a word. So the
     * card follows each press, from the pointer or Space going down on
     * it, and holds its drawings back (_holdDrawing) until the press's
     * click has been handled - a touch's comes a few milliseconds after
     * the finger lifts, aimed at what is under it then; a press let go
     * off its button gets one too, on what holds both - or the press has
     * ended without one (a scroll, a right-hand button), and then draws
     * what it held back. What waited for the press (_afterPress) goes
     * first. The drawings a press makes itself, inside its click (a
     * two-tap action's arm), are not held. A press on the compact card's
     * windows menu is followed the same way (_openWindowsMenu). */
    _followPress() {
      this._pressAt = performance.now();
      if (this._pressOver) return;
      let wait = null;
      const over = () => {
        clearTimeout(wait);
        ends.forEach(([type, fn]) => window.removeEventListener(type, fn, true));
        this._pressOver = null;
        // The click is handled in this task: in the next, unless another
        // press has begun by then, what waited for the press goes, and
        // then the drawing it held back.
        setTimeout(() => {
          if (this._pressOver) return;
          this._pressAt = -Infinity;
          this._runAfterPress();
          if (!this._heldDraw) return;
          clearTimeout(this._heldDraw);
          this._heldDraw = null;
          // The drawing replaces the button that had the focus - the one
          // a Space press pressed - and the focus went to the page, so a
          // keyboard user had to find the button again. The new button
          // takes it, as after an arm, without a scroll
          // (_renderKeepingFocus).
          const was = this.shadowRoot.activeElement;
          const key = was && was.dataset ? was.dataset.act : null;
          this._update();
          if (!key || this.shadowRoot.activeElement) return;
          const now = this.shadowRoot.querySelector(`[data-act="${key}"]`);
          if (now) now.focus({ preventScroll: true });
        }, 0);
      };
      const ends = [
        ["click", over],
        ["pointercancel", over],
        ["keyup", (ev) => { if (ev.key === " ") over(); }],
        ["pointerup", () => {
          clearTimeout(wait);
          wait = setTimeout(over, CLICK_WAIT_MS);
        }],
      ];
      ends.forEach(([type, fn]) => window.addEventListener(type, fn, true));
      this._pressOver = over;
    }

    /* Is a press on the card under way (_followPress)? From the pointer
     * or Space going down on it to its click, PRESS_MS at most. */
    _pressing() {
      return !!this._pressOver && performance.now() - this._pressAt < PRESS_MS;
    }

    /* Runs `fn` now, or, while a press on the card is under way, once the
     * press's click has been handled (_followPress), and PRESS_MS after
     * the press began at the latest. Gives what `fn` gives, or a promise
     * of it. A command sent in the middle of a press, or the hold an
     * answer starts again (_send), greyed the pressed button before its
     * click came (_applyGate), and the press was lost without a word: a
     * typed time sent as the press on Lock left its field, a temperature
     * that settled, a busy command's second try coming due, the answer
     * to a slow one. Now the press goes first, and what waited for it
     * meets the hold the press began, as anything sent after it does. */
    _afterPress(fn) {
      if (!this._pressing()) return fn();
      return new Promise((resolve, reject) => {
        this._afterPressQueue.push(() => {
          try {
            resolve(fn());
          } catch (err) {
            reject(err);
          }
        });
        this._armAfterPress();
      });
    }

    // What waits for a press goes PRESS_MS after the press began at the
    // latest, as a drawing held back for it does (_holdDrawing).
    _armAfterPress() {
      clearTimeout(this._afterPressTimer);
      this._afterPressTimer = setTimeout(() => {
        if (this._pressing()) this._armAfterPress();
        else this._runAfterPress();
      }, Math.max(0, PRESS_MS - (performance.now() - this._pressAt)));
    }

    _runAfterPress() {
      clearTimeout(this._afterPressTimer);
      this._afterPressTimer = null;
      const waited = this._afterPressQueue;
      this._afterPressQueue = [];
      waited.forEach((run) => run());
    }

    /* A render that throws would leave the card picker's preview spinning
     * forever - fail visibly instead. */
    _safeRender() {
      // A drawing puts each time field back to the car's time, so a time
      // typed into one and not sent yet is given up with it (_wireTime).
      // An update waits while a time is typed or a press is under way
      // (_holdDrawing); any drawing shows what it held back.
      this._timeTyped = null;
      clearTimeout(this._heldDraw);
      this._heldDraw = null;
      if (this._hass && wordsComing(this._lang(this._hass), this) && !this._drawnHass) return;
      // What the drawing shows, for a press on it (_shownStale).
      this._drawnHass = this._hass;
      // With a `language:` of its own a card is laid out from the side its
      // words are read from, whatever the page's, and says which they are:
      // the browser's capitals and a screen reader go by it.
      const lang = this._lang(this._hass), own = !this._config.language ? "" : STR[lang] ? lang : "en";
      if (own !== this._own) {
        this._own = own;
        this.lang = own;
        this.dir = this._fromRight() ? "rtl" : "ltr";
        // An empty `lang` would say that nobody knows the language.
        if (!own) ["lang", "dir"].forEach((name) => this.removeAttribute(name));
      }
      try {
        this._render();
        this.toggleAttribute("arabic", !!STR.ar && this._lang(this._hass) === "ar");
        this._wirePhoto();
        this._wireExpand();
        this._readTone();
        this._fitActions();
      } catch (err) {
        this.shadowRoot.innerHTML = `<style>${BASE_CSS}</style>
          <div class="shell"><p class="micro">Geely Card</p>
          <p style="margin-top:8px;font-size:12px">${esc(this._t("status.render_failed",
            "Render failed: {error}", { error: err && err.message }))}</p></div>`;
      }
    }

    /* The styles go by it (BASE_CSS). Looked at after each drawing, when the
     * card comes on the page and when Home Assistant changes its theme. Off
     * the page a card has no colours yet. */
    _readTone() {
      const css = _textColour(this.shadowRoot.querySelector(".shell"));
      if (css) this.toggleAttribute("dark", _isBright(css));
    }

    _detectPrefix(hass) {
      // The battery sensor exists on every Geely; its object_id carries the
      // device slug this integration derives every other entity id from.
      const ents = hass.entities || {};
      const fromPlatform = Object.keys(ents).find(
        (id) =>
          ents[id].platform === "geely_connect" &&
          id.startsWith("sensor.") && id.endsWith("_battery") &&
          // The 12V battery also ends in _battery, and whichever the
          // registry lists first would win - binding every card lookup to
          // the wrong prefix while looking perfectly plausible (#16).
          !id.endsWith("_12v_battery"),
      );
      if (fromPlatform) {
        return fromPlatform.slice("sensor.".length, -"_battery".length);
      }
      // Battery renamed? Recover the slug from any platform entity whose id
      // still ends in a known suffix (longest suffix wins, so _12v_battery
      // cannot masquerade as _battery).
      for (const id in ents) {
        if (ents[id].platform !== "geely_connect") continue;
        const object = id.split(".")[1] || "";
        for (const s of SUFFIXES) {
          if (object.length > s.length + 1 && object.endsWith("_" + s)) {
            return object.slice(0, -(s.length + 1));
          }
        }
      }
      // Nothing of this integration's in the registry, or no registry yet:
      // no car. Guessing from state ids - any battery sensor with a climate
      // beside it - bound the card to another maker's car, Unlock included.
      // The registry arrives with a later update, and this runs again then.
      return null;
    }

    /* Entity resolution: the fast path joins prefix + suffix; when a user has
     * hand-renamed an entity id, a lazily-built suffix map over the
     * integration's own entities takes over, so one rename never blanks the
     * card.
     *
     * The map is scoped to the one device behind the prefix. A missing entity
     * is not always a rename: a battery-only car has no fuel or combined-range
     * sensors at all, and a map over every Geely entity in the registry would
     * hand its card the hybrid's next to it - a fuel bar and a "combined
     * range" the car cannot have (#102). Only when no registered entity carries
     * the prefix (every id renamed) is the whole platform consulted.
     *
     * An id the registry gives to another integration is never this car's,
     * whatever its name says: a template lock, or another car's integration,
     * at `lock.<prefix>_doors` would otherwise take the Unlock button.
     *
     * `hass` is the one to read from: _isDriving() asks the page's live one,
     * which can be newer than the card's. */
    _ensureMap(hass = this._hass) {
      if (this._mapFor === hass.entities && this._mapPrefix === this._prefix) return;
      this._mapFor = hass.entities;
      this._mapPrefix = this._prefix;
      this._map = {};
      const ents = hass.entities || {};
      const head = `${this._prefix}_`;
      let device = (ents[`sensor.${head}battery`] || {}).device_id;
      // Which car the prefix names when its battery sensor does not say:
      // the one device with an id that is the prefix plus a known suffix,
      // or else the one device whose ids merely start with it. Taking the
      // first match in registry order picked either of two cars whose
      // slugs both begin with a shortened prefix.
      const cars = new Set(), exact = new Set(), loose = new Set();
      for (const id in ents) {
        const e = ents[id];
        if (e.platform !== "geely_connect" || !e.device_id) continue;
        cars.add(e.device_id);
        const object = id.split(".")[1] || "";
        if (!object.startsWith(head)) continue;
        (SUFFIXES.includes(object.slice(head.length)) ? exact : loose)
          .add(e.device_id);
      }
      const only = (set) => (set.size === 1 ? [...set][0] : undefined);
      if (!device) device = only(exact) || (exact.size ? undefined : only(loose));
      // A prefix that names no one car, in a home with more than one: the
      // whole-platform map below would hand this card another car's
      // entities - its battery on screen and its lock under the Unlock
      // button (#117). There the card says no vehicle was found instead.
      // With one car the map still finds it whatever the prefix says.
      this._lost = !device && cars.size > 1;
      this._exactDeviceId = (ents[`sensor.${head}battery`] || {}).device_id || only(exact) || null;
      this._deviceId = device || (cars.size === 1 ? only(cars) : null);
      this._numbered = {};
      for (const id in ents) {
        if (this._lost) break;
        if (ents[id].platform !== "geely_connect") continue;
        if (device && ents[id].device_id !== device) continue;
        const [dom, object] = id.split(".");
        const bare = object.replace(/_\d+$/, "");
        for (const s of SUFFIXES) {
          const key = `${dom}.${s}`;
          if (object === s || object.endsWith("_" + s)) {
            if (!(key in this._map)) this._map[key] = id;
            break;
          }
          if (bare !== object && (bare === s || bare.endsWith("_" + s))) {
            if (!(key in this._numbered)) this._numbered[key] = id;
            break;
          }
        }
      }
    }

    _eid(domain, suffix, hass = this._hass) {
      const strict = `${domain}.${this._prefix}_${suffix}`;
      const reg = (hass.entities || {})[strict];
      const foreign = !!reg && reg.platform !== "geely_connect";
      if (hass.states[strict] && !foreign) return strict;
      this._ensureMap(hass);
      const key = `${domain}.${suffix}`;
      if (this._map[key]) return this._map[key];
      // Not found, and the strict id names nothing to read or send to:
      if (!foreign) return strict;
      // ...unless another integration holds it. Home Assistant then gave this
      // car's entity the id with "_2" (or "_3" ...) added - only then, since
      // a numbered id is also one of this car's own (Trip Meter 2). With
      // none, an id Home Assistant refuses as invalid ("__"), so the press
      // fails with that error and nothing reaches the other entity.
      return this._numbered[key] || `${strict}__not_geely`;
    }

    /* True when the prefix names no one car and the home has more than one
     * (see _eid): the card then shows the no-vehicle text and sends nothing. */
    _lostCar() {
      if (!this._hass || !this._prefix) return false;
      if (this._hass.states[`sensor.${this._prefix}_battery`]) return false;
      this._eid("sensor", "battery");
      return !!this._lost;
    }

    _liveHass() {
      const ha = document.querySelector("home-assistant");
      if (ha && ha.hass && ha.hass.states) return ha.hass;
      return this._hass;
    }

    _st(entity, hass = this._hass) {
      const [domain, suffix] = entity.split(".");
      return hass.states[this._eid(domain, suffix, hass)];
    }

    /* The entities a card draws, by domain and suffix, for _signature() and
     * _printsAlike(). ALWAYS_WATCHED is added to whatever the card listed.
     * The driving banner and the action lock are rendered by this base class
     * for every card, so a card that forgot to watch these would freeze
     * its banner on screen - exactly how the door count and the charging
     * label froze before. One rule here cannot be forgotten by the sixth
     * card. */
    _watchList() {
      return [...new Set(this._watched().concat(ALWAYS_WATCHED,
        this._config.car_image ? PHOTO_WATCHED : [], this._navWatched()))];
    }

    _signature(hass) {
      // Before Home Assistant's entity list arrives no car can be found
      // (_detectPrefix), and the card says nothing yet (_missing); after it,
      // with still no car, the card says so - a different signature, or the
      // render that says it would be skipped.
      if (!this._prefix) {
        return Object.keys(hass.entities || {}).length ? "no-prefix" : "no-registry";
      }
      return this._watchList()
        .map((e) => {
          const st = this._st(e);
          if (!st) return "-";
          // The climate panel renders two ATTRIBUTES - target temperature
          // and preset - and the entity's state alone never changes when
          // they do, which froze the stepper until something else moved.
          if (e.startsWith("climate.")) {
            const a = st.attributes || {};
            return `${st.state}~${a.temperature}~${a.preset_mode}`;
          }
          // Likewise the position: the tracker's state is a zone name, and
          // "not_home" stays "not_home" while the car moves across town.
          if (e.startsWith("device_tracker.")) {
            const a = st.attributes || {};
            return `${st.state}~${a.latitude}~${a.longitude}`;
          }
          // And a cover's: the windows stay "open" while a second one opens
          // or one goes further down, and the cards draw both.
          if (e.startsWith("cover.")) {
            const a = st.attributes || {};
            const wins = Array.isArray(a.open_windows) ? a.open_windows.join(",") : "";
            return `${st.state}~${a.current_position}~${wins}`;
          }
          // And the unit, which the cards print with the number: changed
          // while the state's text stayed the same, it stayed the old one on
          // screen.
          return `${st.state}~${(st.attributes || {}).unit_of_measurement}`;
        })
        .join("|") + `|${this._armed || ""}|${this._pendingTemp}`
        + `|${this._waiting() ? "wait" : ""}|${this._lang(hass)}${STR[this._lang(hass)] ? "" : "?"}`
        + `|${JSON.stringify([this._clockLang(hass), this._clockOptions(hass)])}`
        + `|${this._chargerSignature(hass)}`;
    }

    _chargerSignature(hass) {
      const charger = resolveCharger(hass, this._config);
      if (!charger) return "";
      return CHARGER_KEYS.map((key) => {
        const id = charger[key];
        const st = id && hass.states[id];
        if (!st) return "-";
        return `${id}:${st.state}~${(st.attributes || {}).unit_of_measurement || ""}`;
      }).join(",");
    }

    /* Whether two of the frontend's formatters print each entity the card
     * watches (_watchList) alike, each handed the entity's state as _fmt and
     * _tire hand it. Either one missing, or a throw from either, counts as a
     * difference: the card then draws, and _fmt and _tire fall back as they
     * do. */
    _printsAlike(a, b) {
      if (typeof a !== "function" || typeof b !== "function") return false;
      try {
        return this._watchList().every((e) => {
          const st = this._st(e);
          return !st || a(st) === b(st);
        });
      } catch (err) {
        return false;
      }
    }

    /* The frontend's own language, resolved the same way for `_signature()`
     * and `_t()` so the two can never disagree. `_signature()` folds this in
     * because a language-only change moves no watched entity: without it,
     * `set hass()` would compare an unchanged signature, skip the render,
     * and a user who switched languages without a full page reload would
     * see this card keep showing the old one - the same class of bug as
     * #12's frozen banner, just triggered by a setting instead of a state.
     * `language:` in the card's config goes before the profile's. */
    _lang(hass) {
      return String(this._config.language
          || (hass && ((hass.locale && hass.locale.language) || hass.language)) || "en")
        .split(/[-_]/)[0].toLowerCase();
    }

    /* How a time of day reads on these cards - the charging countdown's
     * ready time, Complete at, Synced and the charging schedule - resolved
     * the same way for `_clock()`, `_clockOf()` and `_signature()`, which
     * folds it in for the reason it folds in `_lang()`: a change in the
     * profile moves no entity.
     * Home Assistant shows a time with the clock and in the zone the
     * user's profile picks (the frontend's format_time.ts). These cards
     * took the browser's own: a profile set to 24 hours read 10:30 AM in
     * a US-English browser, one set to 12 hours read 15:30 in a British
     * one, and one set to the server's time zone read the browser's hour
     * wherever the two zones differ. Those choices are followed now - the
     * 12- or 24-hour clock as an hourCycle, as the frontend sets it
     * (midnight reads 00:05). A profile left on its language's format,
     * the default, takes the clock the frontend reads for that language
     * (langCycle): an Italian profile read 06:05 PM in a US-English
     * browser where Home Assistant shows 18:05. One left on the system's
     * keeps the browser's own clock, which takes saying in a card with a
     * `language:` of its own. The language the time is written in is
     * `_clockLang()`'s. */
    _clockOptions(hass) {
      const locale = (hass && hass.locale) || {};
      const opts = { hour: "2-digit", minute: "2-digit" };
      if (locale.time_format === "12") opts.hourCycle = "h12";
      else if (locale.time_format === "24") opts.hourCycle = "h23";
      else {
        const cycle = langCycle(locale.time_format === "language" ? locale.language
          : this._config.language && navigator.language);
        if (cycle) opts.hourCycle = cycle;
      }
      const server = hass && hass.config && hass.config.time_zone;
      if (locale.time_zone === "server" && server && typeof server === "string") {
        opts.timeZone = server;
      }
      return opts;
    }

    /* The language a time of day is written in. Home Assistant writes it
     * in the profile's (format_time.ts formats with locale.language); these
     * cards wrote it in the browser's, so an English profile set to 12
     * hours, or left on English's own format, read 06:05 p. m. in a Spanish
     * browser and the day period in Korean, before the time, in a Korean
     * one, where Home Assistant writes 6:05 PM. On a profile set to 12 or
     * 24 hours or left on its language's format the words around the time,
     * its separator and its digits follow the profile's whole tag now: en
     * writes PM, en-GB pm on 12 hours, fi 18.05, fa its own digits. A tag
     * the browser refuses (langCycle's null) keeps the browser's language,
     * [], as before, and so do a profile left on the system's format and
     * one with no format - for the system's, the cards' own choice: Home
     * Assistant writes that one in the profile's language too, with the
     * clock its use_am_pm.ts reads from the browser's language. A card with a
     * `language:` of its own writes the time in that. */
    _clockLang(hass) {
      const own = String(this._config.language || "").replace("_", "-");
      if (langCycle(own)) return own;
      const locale = (hass && hass.locale) || {};
      if (!["12", "24", "language"].includes(locale.time_format)) return [];
      return langCycle(locale.language) ? locale.language : [];
    }

    /* A time of day, as above. A zone the browser does not know throws,
     * and a throw here would leave the card blank: the browser's own zone
     * then, with the clock and the language still the ones the profile
     * picks. The tag does not throw: `_clockLang()` hands on only a tag
     * the browser took. */
    _clock(d) {
      const lang = this._clockLang(this._hass);
      const opts = this._clockOptions(this._hass);
      try {
        return d.toLocaleTimeString(lang, opts);
      } catch (err) {
        delete opts.timeZone;
        return d.toLocaleTimeString(lang, opts);
      }
    }

    /* A time of day a time entity holds - the charging schedule's start and
     * end, "22:00:00" - written as `_clock()` writes the others, with the
     * profile's clock and in its language, as Home Assistant shows the
     * entity itself (compute_state_display.ts writes such a state with
     * formatTime). The schedule printed the state's own 22:00, so a profile
     * on a 12-hour clock read 06:05 PM in Complete at above 22:00-06:00.
     * Such a time is not an instant and belongs to no zone - Home Assistant
     * writes it in the zone it reads it in - so it is written in UTC from a
     * UTC date: a profile on the server's zone moves no schedule, and no
     * change of the clocks skips an hour. A state that does not start with
     * an hour and a minute keeps its first five characters, as before. */
    _clockOf(state) {
      const s = String(state);
      const m = /^(\d\d):(\d\d)/.exec(s);
      if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return s.slice(0, 5);
      const opts = { ...this._clockOptions(this._hass), timeZone: "UTC" };
      return new Date(Date.UTC(2023, 0, 1, Number(m[1]), Number(m[2])))
        .toLocaleTimeString(this._clockLang(this._hass), opts);
    }

    /* Minutes, written as hours and minutes in the card's language. */
    _hoursMinutes(mins) {
      const h = Math.floor(mins / 60), m = mins % 60;
      return h > 0 ? this._t("time.hours_minutes", "{h}h {m}m", { h, m })
        : this._t("time.minutes", "{m}m", { m });
    }

    /* The schedule's row in the full and top cards: its start and end, and
     * "(off)" while the schedule is not armed. Each time goes between
     * isolate marks, as the ready chip's and Synced's do, and keeps its day
     * period beside its digits: without them a right-to-left page would
     * draw an English range as PM-06:00 AM 10:00, the start's PM on the far
     * side of the end, and a left-to-right page a Persian range's day
     * periods away from their digits. The start is on the left in every
     * page and language (_chargingRows gives the row that direction). Who
     * reads from the right may take a range from either end, so in a
     * right-to-left page - Home Assistant sets the document's direction, and
     * `language:` the card's - an arrow says which way it goes. */
    _schedule(start, end, on) {
      if (!start || !end || !OK(start) || !OK(end)) return null;
      const time = (st) => "\u2068" + this._clockOf(st.state) + "\u2069";
      const to = (this.dir || document.dir) === "rtl" ? " \u2192 " : "\u2013";
      const range = `${time(start)}${to}${time(end)}`;
      return on && on.state === "on" ? range
        : this._t("row.schedule_off", "{range} (off)", { range });
    }

    /* How long to hold the controls after a command, in milliseconds.
     * `cooldown:` in the card config, in seconds; 0 disables the wait. */
    _cooldownMs() {
      const c = this._config.cooldown;
      const secs = c == null ? DEFAULT_COOLDOWN_S : Number(c);
      return isFinite(secs) && secs >= 0 ? secs * 1000 : DEFAULT_COOLDOWN_S * 1000;
    }

    _waiting() {
      return this._holdUntil != null && Date.now() < this._holdUntil;
    }

    _controlsHeld() {
      return this._waiting()
        || (this._visualHoldUntil != null && Date.now() < this._visualHoldUntil);
    }

    _clearRetries() {
      for (const cancel of [...this._retryTimers]) cancel();
      this._retryTimers.clear();
    }

    /* The name a toast gives a command that was not carried out. The two
     * "not retried" ones are about a second try that was given up, so never
     * Refresh Data, and never one that opens the car, which gets none
     * (_send); a car that is still busy can refuse any. */
    _commandLabel(domain, service, entitySuffix, data = {}) {
      // Which of two opposites it was: "not carried out" is not to say Lock
      // of an Unlock, nor leave open whether the windows are.
      if (domain === "lock") {
        return service === "unlock" ? this._t("action.unlock", "Unlock") : this._t("action.lock", "Lock");
      }
      if (domain === "button") {
        if (entitySuffix === "find_car") return this._t("action.find", "Find");
        if (entitySuffix === "unlock_trunk") return this._bootWord();
        if (entitySuffix === "unlock_frunk") return this._t("action.frunk", "Frunk");
        if (entitySuffix === "refresh_data") return this._t("action.sync", "Sync");
      }
      if (domain === "climate") {
        if (data.preset_mode === "Rapid Warming") return this._t("action.rapid_heat", "Rapid heat");
        if (data.preset_mode === "Rapid Cooling") return this._t("action.rapid_cool", "Rapid cool");
        return this._t("action.climate", "Climate");
      }
      if (domain === "cover") {
        const label = entitySuffix === "all_windows" ? this._t("label.windows", "Windows")
          : entitySuffix === "sunroof" ? this._t("label.sunroof", "Sunroof")
          : this._t("label.shade", "Shade");
        return service === "open_cover" ? this._t("tooltip.cover_open", "Open {label}", { label })
          : this._t("tooltip.cover_close", "Close {label}", { label });
      }
      if (domain === "select") {
        if (entitySuffix && entitySuffix.indexOf("seat_vent") === 0) {
          return this._t("label.seat_cooling", "Seat cooling");
        }
        if (entitySuffix && entitySuffix.indexOf("seat_heat") === 0) {
          return this._t("label.seat_heat", "Seat heat");
        }
      }
      if (domain === "switch") {
        if (entitySuffix === "defrost") return this._t("action.defrost", "Defrost");
        if (entitySuffix === "window_ventilation") return this._t("action.vent", "Vent");
        if (entitySuffix === "steering_wheel_heat") return this._t("label.wheel_heat", "Wheel heat");
        if (entitySuffix === "charging") return this._t("action.charging", "Charging");
        if (entitySuffix === "scheduled_charging") return this._t("action.schedule", "Schedule");
        if (entitySuffix === "parking_comfort") return this._t("label.parking_comfort", "Parking comfort");
        if (entitySuffix === "g_clean") return this._t("label.fresh_air", "Fresh air");
      }
      if (domain === "time") return this._t("action.schedule", "Schedule");
      return this._t("toast.command", "Command");
    }

    _toastNotRetried(label, driving = false) {
      const command = label || this._t("toast.command", "Command");
      this._toast(driving
        ? this._t("toast.retry_driving",
          "{command} was not retried: the car is being driven", { command })
        : this._t("toast.retry_dropped",
          "{command} was not retried: another command was sent", { command }));
    }

    /* Does this rejection mean "the car is still busy" rather than "no"? The
     * integration's error says so by its key (helpers.car_refused). Not by
     * any 8070 in the text, which a VIN or an address can have. */
    _isBusyError(err) {
      if (!err) return false;
      return err.translation_key === "car_busy" || String(err.code) === "8070"
        || /has not yet been executed/i.test(`${err.message || err.error || err}`);
    }

    _call(domain, service, entitySuffix, data = {}, still = null, opens = false) {
      // notifyOnError false: Home Assistant would otherwise raise its own
      // "Failed to perform the action" toast before we get a chance to see
      // whether the car simply wanted another moment. We surface the failures
      // that matter ourselves, in _send.
      const entity = this._eid(domain, entitySuffix);
      return this._send(() => this._hass.callService(
        domain, service,
        { entity_id: entity, ...data },
        undefined, false), false, still, opens, {
        isRefresh: domain === "button" && entitySuffix === "refresh_data",
        label: this._commandLabel(domain, service, entitySuffix, data),
        entity,
        vehicle: this._vehicleKey(entity),
        request: JSON.stringify([domain, service, entity, data]),
        kind: `${domain}.${service}.${entitySuffix}`,
      });
    }

    /* A command that opens the car: the doors, the tailgate, the front trunk,
     * the windows, the roof and its shade, the window vent - and starting
     * rapid cooling, which cracks the windows (its `_call` passes the flag
     * itself). Sent at once and never again by a timer - see _send. */
    _open(domain, service, entitySuffix) {
      return this._call(domain, service, entitySuffix, {}, null, true);
    }

    /* Write the stepper's number without rebuilding the card. */
    _showPendingTemp() {
      const el = this.shadowRoot && this.shadowRoot.querySelector(".tval");
      if (!el) return;
      const shown = this._pendingTemp != null ? this._pendingTemp
        : Number(((this._st("climate.climate") || {}).attributes || {}).temperature);
      this._shownTemp = shown;
      el.textContent = isFinite(shown)
        ? `${String(shown).replace(/\.0$/, "")}°` : "—°";
    }

    /* Give up a dialled-in temperature the car has not confirmed, and put the
     * car's own number back on screen. */
    _dropPendingTemp() {
      if (this._pendingTemp == null) return;
      clearTimeout(this._tempTimer);
      this._pendingTemp = null;
      this._showPendingTemp();
    }

    /* Tell the user, the way Home Assistant's own cards do.
     *
     * Home Assistant shows these from its own root element, so the toast goes
     * straight to that element. Bubbling there from the card fails for a card
     * outside it: the summary cards' pop-up, which sits in a dialog under
     * <body>, and a card taken off the page while its command was still in
     * flight. The toast is the only sign that a refused command that opens
     * the car did not go out (see _send). With no root - a bare test page -
     * the card dispatches it itself, or <body> once it is off the page. */
    _toast(message) {
      const target = document.querySelector("home-assistant")
        || (this.isConnected ? this : (document.body || this));
      target.dispatchEvent(new CustomEvent("hass-notification", {
        // Ten seconds, as Home Assistant's own for a failed press: the four
        // it gives a message that names no time are over before this is read.
        detail: { message: `Geely: ${message}`, duration: 10000 },
        bubbles: true, composed: true,
      }));
    }

    /* Every visible label on the card goes through here. `key` looks up
     * `STR[lang][key]`, where `lang` is the frontend's own language (not
     * `translations/*.json` - a custom `card` category there is never
     * fetched into the frontend, so `hass.localize()` cannot see it; see the
     * note on `STR` above). `fallback` is the English text this card shipped
     * with before translation existed, and is the last resort when `STR.en`
     * itself is missing the key (should not happen, but a button must never
     * go empty just because a dictionary has a gap) - `STR.en` is tried
     * before it, so a language missing a key still reads in English rather
     * than falling straight to the coded fallback.
     *
     * `subs` is a flat {token: value} map substituted into whichever string
     * was chosen, `{token}` -> value - the same placeholder style
     * `translations/*.json` uses elsewhere (`{email}`), so a translator
     * sees one convention across the integration. */
    _t(key, fallback, subs) {
      const dict = STR[this._lang(this._hass)] || STR.en;
      let out = dict[key];
      if (out == null) out = STR.en[key];
      if (out == null) out = fallback;
      if (subs) for (const k in subs) out = out.split(`{${k}}`).join(subs[k]);
      return out;
    }

    /* A state that is a word and not a number, in the card's language: Home
     * Assistant has it in the profile's, or in English alone. Nothing for any
     * other. */
    _word(st) {
      const key = STATE_WORDS[st.state];
      return key && this._t(key);
    }

    /* A word in capitals, as its language writes them: a Greek one loses its
     * accent, and a Turkish i keeps its dot. */
    _caps(word) {
      const lang = this._lang(this._hass);
      return STR[lang] ? word.toLocaleUpperCase(lang) : word.toUpperCase();
    }

    /* Whether the card's words are read from the right. An Arabic page is
     * too, but has the English words as long as STR has no Arabic ones. */
    _fromRight() {
      const lang = this._lang(this._hass);
      return RIGHT_TO_LEFT.has(lang) && !!STR[lang];
    }

    /* A value that goes into a line of the card's words, in one piece. In a
     * line that reads from the right "7.4 kW" is drawn as kW 7.4, so there it
     * goes between isolate marks, as the times do in every language. */
    _iso(value) {
      return this._fromRight() ? `\u2068${value}\u2069` : value;
    }

    /* Counts kept per car rather than per card, so that every card on this
     * page that commands the same car - a pop-up, a second dashboard view -
     * sees what the others sent. Keyed by Home Assistant's connection: two
     * cards on one page share it; nothing outside this browser tab is seen. */
    _vehicleState(vehicleKey) {
      const scope = (this._hass && (this._hass.connection || this._hass.callService))
        || GLOBAL_VEHICLE_SCOPE;
      let byVehicle = VEHICLE_STATE.get(scope);
      if (!byVehicle) {
        byVehicle = new Map();
        VEHICLE_STATE.set(scope, byVehicle);
      }
      let state = byVehicle.get(vehicleKey);
      if (!state) {
        state = { last: null, byKind: new Map(), tempSeq: 0, tempGiveUps: 0 };
        byVehicle.set(vehicleKey, state);
      }
      return state;
    }

    /* One command at a time, with a gap after it.
     *
     * The car executes one remote command at a time and refuses the next with
     * "the last request has not yet been executed" - and a refused command is
     * dropped, not queued, so the tap is simply lost and the user gets an error
     * toast. Two quick taps on the temperature stepper produced exactly that.
     *
     * There is no way to know when the car has finished: the gateway
     * acknowledges receipt, not execution, and nothing in the payload reports
     * a command completing. So this is a timer, not a status - held for
     * `cooldown` from the press, and again for `cooldown` after the call
     * resolves, with the controls visibly waiting. A slow call does not hold
     * them for its whole round trip: a Refresh Data press waits for a whole
     * poll, and Lock must not wait behind it.
     *
     * A command the car refused *because it was busy* is retried once, after
     * twice the wait. That is not the double-fire this project reverted in
     * v1.21.5: that one sent a second command while the first was still
     * running, whereas this one never ran at all, and a retry is the only way
     * it happens.
     *
     * The try is given up when a newer command has gone to the same car since,
     * from this card or another on the page (_vehicleState): sent late, a Lock
     * would land on top of the owner's newer Unlock. A toast says so, unless
     * the newer command was this one again. A newer command that was refused
     * still gets the toast: its own toast says nothing about this one. Refresh
     * Data is not a newer command, and a retry is not held back by its wait.
     * A try that comes due while the car reads as driving is given up with a
     * toast too; one for a card that changed cars, quietly.
     *
     * A Lock or a Close (SECURING) gives way only to a newer command that
     * would undo it, or to itself again. Given up for a Find or a seat, it
     * would leave the car open for nothing. Held back when it comes due by
     * another command's hold on this card, it waits for the hold to end and
     * goes; any other try held back is given up with a toast.
     *
     * `still` is the caller's answer, asked when that second try comes due,
     * to "is this command still wanted?". Only the temperature gives one: a
     * number given up in the meantime - the climate switched off, a rapid
     * preset - would otherwise arrive seconds later as a start, and one
     * followed by a newer dial the stepper already tried to send is out of
     * date: sent, it would go over that newer number. A temperature is given
     * up only for those, quietly; another command does not stop it.
     *
     * A command that `opens` the car is never retried. The try comes due
     * seconds later without knowing what happened since - a Lock from this
     * card, from another one, from the Geely app - and an Unlock sent over
     * that Lock left the car open. A vent toggle is one too: which way it
     * goes is decided when it lands. So is starting rapid cooling, which
     * cracks the windows. Refused as busy, such a command is said like any
     * refusal (_toast), and the owner presses again.
     *
     * `cmd` comes from _call: whether this is Refresh Data, the name for a
     * toast, the entity and the car it goes to, and the request itself.
     */
    _send(fire, retried = false, still = null, opens = false, cmd = {}) {
      cmd = { context: this._commandContext, isRefresh: false, label: null,
              request: null, ...cmd };
      if (!("vehicle" in cmd)) cmd.vehicle = this._vehicleKey();
      // Sent in the middle of a press on the card, by anything but the
      // press's own click, it waits for the press (_afterPress), still for
      // the car it was sent to: one the card has left meanwhile
      // (setConfig) gets nothing.
      if (this._pressing()) {
        return this._afterPress(() => this._send(fire, retried, still, opens, cmd));
      }
      const affectsCar = !cmd.isRefresh;
      // No car to send to: a dialog left open from before the prefix went
      // stale must not fire at an id that names nothing, and neither may a
      // card that has found no car at all.
      const gateIsRefresh = Boolean(this._gateCommand && this._gateCommand.isRefresh);
      const blocked = this._waiting() && !(retried && affectsCar && gateIsRefresh);
      if (cmd.context !== this._commandContext || blocked || !this._prefix || this._lostCar()
          || (affectsCar && this._isDriving())) return Promise.resolve(NOT_SENT);
      const vstate = this._vehicleState(cmd.vehicle);
      // A retry is the owner's old command, not a newer one: counted, it would
      // give up the retry of a Lock pressed after it. It keeps the first
      // attempt's record, so its refusal is the one a later check sees.
      const sentAs = (retried && cmd.sentAs)
        || { request: cmd.request, kind: cmd.kind, opens, stamp: 0 };
      if (affectsCar && !retried) {
        sentAs.stamp = ++lastStamp;
        vstate.last = cmd.sentAs = sentAs;
        // The newest of each command, kept apart when it opens something, so
        // that a later rapid warming cannot hide an earlier rapid cooling.
        vstate.byKind.set(opens ? `${cmd.kind}!` : cmd.kind, sentAs);
      }
      const undoneBy = SECURING[cmd.kind];
      // Given up for a newer command to the same car? Said, unless the newer
      // one was this again. Said even when the newer one was refused: its own
      // toast does not tell the owner that this one will not come.
      // The car is looked up again as well: before Home Assistant's entity
      // registry arrives it is known by its battery sensor's id, and after,
      // by its device, so a newer Unlock may be in the other record.
      // A Lock or a Close looks up the newest of itself and of each command
      // that opens what it closes: the newest command of all could be a Find
      // sent after an Unlock.
      const superseded = () => {
        if (still || !affectsCar) return false;
        const now = cmd.entity ? this._vehicleState(this._vehicleKey(cmd.entity)) : vstate;
        const newer = (undoneBy
          ? [vstate, now].flatMap((rec) => [cmd.kind, ...undoneBy.map((k) => `${k}!`)]
            .map((key) => rec.byKind.get(key)))
          : [vstate.last, now.last])
          .filter((last) => last && last.stamp > sentAs.stamp)
          .sort((a, b) => b.stamp - a.stamp)[0];
        if (!newer) return false;
        const said = cmd.request && newer.request === cmd.request;
        if (!said) this._toastNotRetried(cmd.label);
        return true;
      };
      const hold = this._cooldownMs();
      const command = { isRefresh: cmd.isRefresh };
      this._gateCommand = command;
      // A hold that an answer starts in the middle of a press waits for the
      // press (_afterPress): a newer command sent by its click takes the
      // gate over.
      const gate = (delay, visualOnly = false) => void this._afterPress(() => {
        if (this._gateCommand !== command) return;
        clearTimeout(this._holdTimer);
        this._holdTimer = null;
        if (delay > 0) {
          const until = Date.now() + delay;
          this._holdUntil = visualOnly ? 0 : until;
          this._visualHoldUntil = visualOnly ? until : 0;
          this._holdTimer = setTimeout(() => {
            if (this._gateCommand !== command) return;
            this._holdTimer = null;
            this._holdUntil = 0;
            this._visualHoldUntil = 0;
            this._applyGate();
          }, delay);
        } else {
          this._holdUntil = 0;
          this._visualHoldUntil = 0;
        }
        this._applyGate();
      });
      const release = () => gate(hold);
      release();
      // Fired now rather than on a microtask: a command should leave the moment
      // the button is pressed, and only its *result* is handled asynchronously.
      let sent;
      try {
        sent = fire();
      } catch (err) {
        release();
        throw err;
      }
      return Promise.resolve(sent)
        .then(release, (err) => {
          if (!retried && !opens && this._isBusyError(err)) {
            // Retried quietly: the car was busy, the command never ran, and a
            // toast for something that is about to work on its own is noise.
            // The controls stay greyed for the cooldown, as before, without
            // holding back a temperature that settles meanwhile.
            gate(hold, true);
            if (cmd.context !== this._commandContext) return NOT_SENT;
            if (still && !still()) return NOT_SENT;
            if (superseded()) return NOT_SENT;
            if (!affectsCar && this._gateCommand !== command) return NOT_SENT;
            // True once `ms` have passed; false if the card was changed to
            // another car first (_clearRetries).
            const wait = (ms) => new Promise((resolve) => {
              let timer;
              const cancel = () => {
                clearTimeout(timer);
                this._retryTimers.delete(cancel);
                resolve(false);
              };
              this._retryTimers.add(cancel);
              timer = setTimeout(() => {
                this._retryTimers.delete(cancel);
                resolve(true);
              }, ms);
            });
            const due = (ready, waits) => {
              if (!ready || cmd.context !== this._commandContext) return NOT_SENT;
              if (still && !still()) return NOT_SENT;
              if (superseded()) return NOT_SENT;
              if (affectsCar && this._isDriving()) {
                this._toastNotRetried(cmd.label, true);
                return NOT_SENT;
              }
              // Held for another command that went out meanwhile (a retry of
              // its own): a Lock or a Close waits for the hold to end and runs
              // the checks above again, for up to SECURING_WAITS holds (an
              // answer that lands meanwhile starts a new one); anything else
              // is said, as above. A temperature goes back quietly.
              if (affectsCar && !still && this._waiting()
                  && !(this._gateCommand && this._gateCommand.isRefresh)) {
                if (undoneBy && waits < SECURING_WAITS) {
                  return wait(Math.max(0, this._holdUntil - Date.now()))
                    .then((again) => this._afterPress(() => due(again, waits + 1)));
                }
                this._toastNotRetried(cmd.label);
                return NOT_SENT;
              }
              return this._send(fire, true, still, opens, cmd);
            };
            // Coming due in the middle of a press, the second try waits for
            // it (_afterPress), and these checks see what its click sent.
            return wait(hold * 2).then((ready) => this._afterPress(() => due(ready, 0)));
          }
          release();
          // Anything else is the car saying no, or saying no twice. Hiding that
          // would leave the owner believing a command worked. "Busy" is the
          // one an owner meets, so that one is said in the card's language.
          this._toast(this._isBusyError(err)
            ? this._t("toast.busy", "{command} was not carried out: the car is still busy with the previous command. Try again in about a minute",
              { command: cmd.label || this._t("toast.command", "Command") })
            : `${(err && (err.message || err.error)) || "command failed"}`.replace(/^Geely /, ""));
          throw err;
        });
    }

    /* Actions that open the car arm on the first tap and fire on the second.
     *
     * The second tap counts only once CONFIRM_GAP_MS have passed since the
     * first. A double tap used to confirm on its own: its second half landed
     * on the "sure?" the first had drawn, before anyone could read it. Such a
     * tap is now ignored, the button stays armed, and a later tap confirms.
     * `at` is when the tap happened (the event's timeStamp), not when this
     * runs: on a slow tablet the second half of a double tap waits behind
     * the render the first one caused, and arrives here seconds later. */
    _guarded(key, fire, at = performance.now()) {
      if (this._armed === key) {
        if (at - this._armedAt < CONFIRM_GAP_MS) return;
        clearTimeout(this._armedTimer);
        this._armed = null;
        fire();
        this._renderKeepingFocus(key);
        return;
      }
      this._armed = key;
      this._armedAt = at;
      clearTimeout(this._armedTimer);
      this._armedTimer = setTimeout(() => {
        this._armed = null;
        // While a time is typed or a press is under way the drawing waits
        // like an update's (_holdDrawing). The arm is part of the card's
        // signature, so the next update draws it, the one at the end of
        // the hold included; a tap on the "sure?" meanwhile arms again.
        if (!this._holdDrawing()) this._renderKeepingFocus(key);
      }, 3000);
      this._renderKeepingFocus(key);
    }

    /* A render replaces every button, and the focus with it. A keyboard user
     * who armed a button with Enter had to find it again to confirm, so the
     * new button takes the focus the old one had. A held Enter cannot then
     * confirm on its own: the card drops repeated keys (constructor).
     * The page is not scrolled to the button: focus() scrolls one that is
     * not wholly in view, Firefox to the middle of the window, so a tap on
     * a sliver of the button at the window's edge moved the page under the
     * pointer, and the next tap at the same spot - the confirming one -
     * missed the button. */
    _renderKeepingFocus(key) {
      const was = this.shadowRoot.activeElement;
      const keep = !!was && !!was.dataset && was.dataset.act === key;
      this._sig = ""; this._safeRender();
      if (!keep) return;
      const now = this.shadowRoot.querySelector(`[data-act="${key}"]`);
      if (now) now.focus({ preventScroll: true });
    }

    /* Is the car being driven?
     *
     * Engine running OR any speed, as the integration's own poller reads it.
     * Speed alone reads 0 at every red light, so a card keyed on it would
     * unlock its buttons at each stop; the ignition state stays on through
     * those, and on a trim that never reports it this reduces to the speed
     * test on its own.
     *
     * One exception the poller does not need: an E2 reports its engine running
     * for as long as remote climate runs, so starting the AC from this card
     * locked every control, including the one that turns it off (#72). With
     * no speed, the park brake engaged and remote climate running, the car is
     * parked; the E2 took the climate-off command in exactly that state.
     * Remote climate ends when the car is started, and the park brake is
     * released at a red light, so a car being driven still locks. A car that
     * reports no park brake is unchanged.
     *
     * `sensor.engine_state` is a display value ("Running"), but a trim whose
     * raw value is not in the map passes it through unchanged, so both
     * spellings count - and Geely EM's, which has a hyphen: engine-running.
     */
    _isDriving() {
      // An escape hatch, because the failure mode is total: this integration
      // already knows the engine flag can stick - `_STUCK_POLLS` in the poller
      // exists for "a stuck flag, a driver sitting in the car with the ignition
      // on for an hour" - and a stuck flag here would grey out every control on
      // every card with no way back. `driving_lock: false` gives that back.
      if (this._config.driving_lock === false) return false;
      const hass = this._liveHass();
      const speed = NUM(this._st("sensor.speed", hass));
      // No unit needed here: "is it moving" is the same question in mph.
      if (speed != null && speed > 0) return true;
      const eng = this._st("sensor.engine_state", hass);
      const raw = eng ? String(eng.state).trim().toLowerCase().replace(/-/g, "_") : "";
      if (!DRIVING_STATES.has(raw)) return false;
      const brake = this._st("binary_sensor.park_brake_engaged", hass);
      const preClimate = this._climateOn(this._st("climate.climate", hass));
      return !(brake && brake.state === "on" && preClimate);
    }

    /* On is anything but off - and an entity the cloud has lost (unavailable)
     * or never read (unknown) is not on: in an outage the cards said "Climate
     * on" and lit the climate button, and a tap asked to turn it off. */
    _climateOn(c) {
      return !!c && !["off", "unavailable", "unknown"].includes(c.state);
    }

    /* The parked status line's last word. Unlocked only when the car says so:
     * any other state - an outage, no reading yet, the "locking" a Lock tap
     * shows for forty seconds - is named as what it is. */
    _lockLine(s) {
      if (!s.locked) return this._t("chip.parked", "Parked");
      if (s.locked.state === "locked") return this._t("chip.locked", "Locked");
      if (s.locked.state === "unlocked") return this._t("chip.unlocked", "Unlocked");
      return this._word(s.locked) || this._fmt(s.locked);
    }

    /* The banner every card shows while the car is moving. Rendered by each
     * card at the top of its shell, so it reads the same everywhere. */
    _drivingNotice() {
      if (!this._isDriving()) return "";
      return `<div class="driving" role="status">${icon("driving")}
        <span><b>${esc(this._t("status.driving_title", "Driving"))}</b>${esc(this._t(
          "status.driving_body", "Remote actions are unavailable until the car is parked"))}</span>
      </div>`;
    }

    /* What a press on a control that follows the car's state decides by,
     * in the state `hass` holds: whether the climate is on, whether that
     * rapid preset runs, a seat's level, whether a switch is on (the card
     * sends switch.toggle, which flips it whichever way it is). Undefined
     * for a control that sends the same command whatever the state. The
     * entity is the one the card sends to now. */
    _decidedBy(key, hass) {
      const st = (domain, suffix) => hass.states[this._eid(domain, suffix)];
      switch (key) {
        case "climate":
          return this._climateOn(st("climate", "climate"));
        case "rapidheat": case "rapidcool": {
          const c = st("climate", "climate");
          return (c && c.attributes && c.attributes.preset_mode)
            === (key === "rapidheat" ? "Rapid Warming" : "Rapid Cooling");
        }
        case "seat_heat_driver": case "seat_heat_passenger":
        case "seat_vent_driver": case "seat_vent_passenger": {
          const s = st("select", key);
          return s ? s.state : null;
        }
        default: {
          if (!(key in TOGGLED)) return undefined;
          const s = st("switch", TOGGLED[key]);
          return s ? s.state === "on" : null;
        }
      }
    }

    /* While a drawing is held back - a time typed, a press under way
     * (_holdDrawing) - the card goes on showing the state it was drawn
     * with, and a press on a control that follows the car's state acted
     * on the state as it was by then: Vent, shown open and pressed to
     * close it after it was closed elsewhere, sent the toggle that opened
     * the windows, and Climate shown off sent turn_off. Such a press now
     * sends nothing and draws the card, now or at the end of the press,
     * so that it shows the car as it is: the car is already where the
     * press asked, or the owner sees the change and presses again. A seat
     * does the same. With nothing held back, the card was drawn with the
     * state it reads, and a press goes as before. */
    _shownStale(key) {
      const drawn = this._drawnHass;
      if (!drawn || drawn === this._hass) return false;
      const shown = this._decidedBy(key, drawn);
      if (shown === undefined || shown === this._decidedBy(key, this._hass)) return false;
      this._drawInstead(key);
      return true;
    }

    // A press that sends nothing because the card showed an old state
    // draws it, unless a drawing is held back, which then draws it.
    _drawInstead(key) {
      this._sig = "";
      if (!this._holdDrawing()) this._renderKeepingFocus(key);
    }

    /* `confirmed` is for a control that asked its own second tap - the
     * compact card's windows menu - so the card does not ask for another.
     * `at` is when the tap happened (see _guarded). */
    _onAction(key, confirmed = false, at = performance.now()) {
      if (String(key || "").indexOf("charger_") === 0) {
        this._onChargerAction(key, confirmed, at);
        return;
      }
      // The buttons are disabled while driving, but a disabled button is a
      // styling promise, not a lock: keyboard activation and anything that
      // reaches this method another way would still fire a command the car is
      // going to refuse. Refresh locks, opens and starts nothing, and live data
      // is exactly what is wanted mid-drive, so it stays.
      if (key !== "refresh" && this._isDriving()) return;
      if (this._shownStale(key)) return;
      const guarded = (k, fire) => (confirmed ? fire() : this._guarded(k, fire, at));
      switch (key) {
        case "lock": this._call("lock", "lock", "doors"); break;
        case "unlock": guarded("unlock", () => this._open("lock", "unlock", "doors")); break;
        case "trunk": guarded("trunk", () => this._open("button", "press", "unlock_trunk")); break;
        case "frunk": guarded("frunk", () => this._open("button", "press", "unlock_frunk")); break;
        case "climate": {
          const on = this._climateOn(this._st("climate.climate"));
          // A temperature dialled in just before, and not sent yet, goes to
          // the car as a start: following this it would switch the climate
          // back on. So would one refused as busy and waiting for its second
          // try, which is given up here as well.
          if (on) {
            this._vehicleState(this._vehicleKey(this._eid("climate", "climate"))).tempGiveUps += 1;
            this._dropPendingTemp();
          }
          this._call("climate", on ? "turn_off" : "turn_on", "climate");
          break;
        }
        case "tempdown": case "tempup": {
          // Each tap moves the number on screen at once and the car is told
          // once, after the tapping stops. Sending per tap is what produced
          // "the last request has not yet been executed" while stepping from
          // 22 to 25 - three commands, two of them dropped, one error toast.
          const c = this._st("climate.climate");
          if (!c || !c.attributes) break;
          const a = c.attributes;
          const step = Number(a.target_temp_step) || 0.5;
          const base = this._pendingTemp != null ? this._pendingTemp
            : Number(a.temperature);
          if (!isFinite(base)) break;
          // A step goes from the number on screen. One that is not the
          // car's - a target set elsewhere while a drawing was held back
          // (_shownStale) - is drawn again instead, and nothing steps.
          if (this._pendingTemp == null && base !== this._shownTemp) {
            this._drawInstead(key);
            break;
          }
          const next = Math.min(Number(a.max_temp) || 30,
            Math.max(Number(a.min_temp) || 16,
              base + (key === "tempup" ? step : -step)));
          this._pendingTemp = Math.round(next * 10) / 10;
          // The number is written straight into the element rather than
          // re-rendering the card, so a run of taps does not make it jump.
          this._showPendingTemp();
          clearTimeout(this._tempTimer);
          const entity = this._eid("climate", "climate");
          const vehicleKey = this._vehicleKey(entity);
          const vstate = this._vehicleState(vehicleKey);
          const context = this._commandContext;
          const giveUps = vstate.tempGiveUps;
          // Settling in the middle of a press, the number waits for it
          // (_afterPress); a tap meanwhile sends its own once it settles.
          const timer = this._tempTimer = setTimeout(() => this._afterPress(() => {
            if (this._tempTimer !== timer) return;
            const target = this._pendingTemp;
            if (target == null) return;
            if (context !== this._commandContext
                || entity !== this._eid("climate", "climate")
                || vstate.tempGiveUps !== giveUps) {
              this._dropPendingTemp();
              return;
            }
            // Held, NOT cleared on firing. Clearing it here made the display
            // fall back to the entity's old target for as long as the round
            // trip took - so the number the user had just dialled in visibly
            // jumped backwards and then forwards again. It is released when the
            // entity catches up, or if the command fails.
            //
            // Refused as busy, it gets one more try a few seconds on - but
            // not after it was given up (the climate switched off, a rapid
            // preset), and not after a newer dial has gone to _send itself,
            // which the older number would otherwise follow. A dropped try
            // does not hold the controls, so what its hold would have stopped
            // goes out instead, as after any command that is not sent. A
            // newer dial still waiting to settle does not count; there the
            // try goes out as before.
            const mine = ++vstate.tempSeq;
            const wanted = () => vstate.tempSeq === mine && vstate.tempGiveUps === giveUps;
            this._call("climate", "set_temperature", "climate",
                       { temperature: target }, wanted)
              .then((out) => {
                // Never sent: another button pressed before the tapping
                // settled was holding the controls - or held them when a busy
                // retry came due - and _send drops such a command without a
                // word. The number stayed on screen as if the car had been
                // told (#117). Unless the stepper has been tapped again since,
                // it goes back to the car's.
                if (out === NOT_SENT && this._tempTimer === timer) this._dropPendingTemp();
              }, () => {
                // Refused: the car's number again - unless a newer dial,
                // perhaps for another car, has been tapped in since.
                if (this._tempTimer === timer) this._dropPendingTemp();
              });
          }), TEMP_SETTLE_MS);
          break;
        }
        case "rapidheat": case "rapidcool": {
          const want = key === "rapidheat" ? "Rapid Warming" : "Rapid Cooling";
          const c = this._st("climate.climate");
          const cur = c && c.attributes && c.attributes.preset_mode;
          // Either tap supersedes a temperature dialled in just before, and
          // one waiting for its second try: a rapid preset carries its own,
          // and ending one is the climate's off.
          this._vehicleState(this._vehicleKey(this._eid("climate", "climate"))).tempGiveUps += 1;
          this._dropPendingTemp();
          // Rapid cooling cracks the windows, so starting it is a command
          // that opens the car (see _send). Ending it, and rapid warming,
          // open nothing.
          if (cur === want) this._call("climate", "turn_off", "climate");
          else this._call("climate", "set_preset_mode", "climate", { preset_mode: want },
                          null, key === "rapidcool");
          break;
        }
        case "seat_heat_driver": case "seat_heat_passenger":
        case "seat_vent_driver": case "seat_vent_passenger": {
          // Tap cycles Off -> Low -> Medium -> High -> Off.
          const st = this._st(`select.${key}`);
          if (!st || !st.attributes || !Array.isArray(st.attributes.options)
              || !st.attributes.options.length) break;
          const opts = st.attributes.options;
          const next = opts[(opts.indexOf(st.state) + 1) % opts.length];
          this._call("select", "select_option", key, { option: next });
          break;
        }
        // The windows and the sunroof open the car to anyone passing, so they
        // take two taps, like Unlock. The shade is inside the glass.
        case "sunroof_open":
          guarded("sunroof_open", () => this._open("cover", "open_cover", "sunroof")); break;
        case "sunroof_close": this._call("cover", "close_cover", "sunroof"); break;
        case "shade_open": this._open("cover", "open_cover", "sunshade"); break;
        case "shade_close": this._call("cover", "close_cover", "sunshade"); break;
        case "windows_open":
          guarded("windows_open", () => this._open("cover", "open_cover", "all_windows")); break;
        case "windows_close": this._call("cover", "close_cover", "all_windows"); break;
        case "windows_menu": this._openWindowsMenu(); break;
        case "gclean": this._call("switch", "toggle", "g_clean"); break;
        case "pcomfort": this._call("switch", "toggle", "parking_comfort"); break;
        case "swheel": this._call("switch", "toggle", "steering_wheel_heat"); break;
        case "charging_sw": this._call("switch", "toggle", "charging"); break;
        case "sched_sw": this._call("switch", "toggle", "scheduled_charging"); break;
        case "defrost": this._call("switch", "toggle", "defrost"); break;
        case "vent": this._open("switch", "toggle", "window_ventilation"); break;
        case "find":
          this._call("button", "press", "find_car");
          if (this._onFind) this._onFind();
          break;
        case "refresh": this._call("button", "press", "refresh_data"); break;
      }
    }

    /* What the trunk button actually does, spelled out where it is pressed.
     *
     * The button says BOOT or TRUNK next to a tailgate icon, so anyone would
     * expect it to open one. It does not: it releases the latch, and the gate
     * still has to be lifted by hand. Four owners across three trims have now
     * confirmed the official app does exactly the same - there is no powered
     * open anywhere in this API - so the honest place to set that expectation is
     * on the control itself, not only in the README nobody reads first.
     *
     * On an Australian EX2 on Geely EM, after a press as after the app's own
     * tailgate button, a pull by hand did not open the gate and the button on
     * the tailgate did (#135), so the tooltip suggests that button when the
     * gate does not lift.
     */
    _bootTitle() {
      const word = this._bootWord().toLowerCase();
      return this._t("tooltip.trunk_release",
        "Unlocks the {word} latch - it does not open the {word} electrically. "
        + "Lift it by hand, or use the key fob, within a few seconds before it re-locks itself. "
        + "If it does not lift, try the button on the {word}.",
        { word });
    }

    /* "Boot" or "Trunk"? Home Assistant's country setting decides, and
     * `boot: true/false` in the card config overrides it. Asked for by an
     * Australian owner (#14), and it costs nothing: the label is ours.
     * `.toUpperCase()` is a no-op on scripts without letter case (Thai,
     * Arabic, Hebrew), so `caps` only changes anything for a Latin word. */
    _bootWord(caps = false) {
      const cfg = this._config.boot;
      const c = this._hass && this._hass.config && this._hass.config.country;
      const boot = typeof cfg === "boolean"
        ? cfg
        : !!c && BOOT_COUNTRIES.has(String(c).toUpperCase());
      const word = boot ? this._t("boot.boot", "Boot") : this._t("boot.trunk", "Trunk");
      return caps ? this._caps(word) : word;
    }

    /* Right-hand-drive? `rhd: true/false` in the card config overrides;
     * otherwise Home Assistant's own country setting decides. */
    _isRHD() {
      if (typeof this._config.rhd === "boolean") return this._config.rhd;
      const c = this._hass && this._hass.config && this._hass.config.country;
      return !!c && RHD_COUNTRIES.has(String(c).toUpperCase());
    }

    _wire() {
      this.shadowRoot.querySelectorAll("[data-act]").forEach((el) =>
        el.addEventListener("click", (ev) => this._onAction(
          el.dataset.act, false, ev.timeStamp || performance.now())));
      this.shadowRoot.querySelectorAll("input[data-time]").forEach((el) =>
        this._wireTime(el));
      // Two reasons the controls stand down, and they read the same: the car is
      // moving, or it is still working through the last command.
      this._applyGate();
    }

    /* The schedule's start or end (_chargingControls) goes to the car once,
     * when the owner is done with the field.
     *
     * Chromium and Firefox fire `change` while a time is typed, each time
     * the field holds a whole time: Chromium after every key, Firefox after
     * the hour and after the minutes. The card sent each one, and the hold
     * after a command (_send) greyed the field and lost the keys after it:
     * 15:30 typed over 23:00 went to the car as 01:00 in Chromium on a
     * 24-hour field and as 15:00 in Firefox. A typed time now goes when the
     * owner leaves the field, and Enter leaves it. A time chosen with no key
     * pressed in the field - a phone's picker - goes at once, as before,
     * unless it comes within TYPED_MS of the tap that opened the picker.
     *
     * Firefox holds a digit that a second one could follow, shows it while
     * the field's value lacks it, and commits it only when the owner moves
     * on, to another part of the field or out of it: Enter blurs the field,
     * so that what goes is what the field shows. It also commits a held
     * digit as the card greys the field, with no key just before, so a
     * change on a greyed field is held like typing (a picker's choice that
     * lands on a greyed field waits too). Firefox also commits a held digit
     * as the pointer goes down on another part of the field, however long
     * after the last key: 1, a pause and a click on the minutes sent 13:00,
     * and the minutes typed after it were lost, so a press of the pointer
     * on the field counts as a key. A window that loses the focus while
     * Firefox holds a digit has not been measured.
     * Playwright's WebKit fires `input` for each key and `change` only when
     * the time is committed, so `input` marks a typed field as well.
     *
     * Only a blur that leaves the field on the page, live and no longer
     * focused, is the owner leaving it: the browser also blurs a field that
     * the card greys (_applyGate), Chromium one that a drawing removes, and
     * a window that loses the focus blurs its field. Closing the pop-up
     * leaves the field. An update that comes while a time is typed waits
     * (_holdDrawing), and the first update after the field is left draws
     * it, or the end of the press on the card that left it - not the
     * leave: a drawing there replaced the button whose press had left the
     * field, and the press was lost. Left by a press on the card, the time
     * goes after that press (_afterPress): one that sent a command first
     * holds the controls, and the time is not sent and its field shows the
     * car's time again (_sendTime). A time that went stays in its field
     * until the next drawing, which shows the car's time: the old one,
     * until the update that brings the new. A drawing that comes
     * anyway - the car starting to move, TYPING_MS after the last key,
     * the card's settings changed - gives the typed time up
     * (_safeRender), and so does the card leaving the page; a field
     * greyed while a time is typed goes on showing it, unsent, until the
     * next drawing, and it goes if the owner comes back to the field and
     * leaves it first.
     */
    _wireTime(el) {
      let keyAt = -Infinity;
      const typed = () => performance.now() - keyAt < TYPED_MS;
      // The time the card put in the field, or last sent from it (_sendTime).
      el.dataset.shown = el.value;
      const done = () => {
        if (this._timeTyped !== el) return;
        this._timeTyped = null;
        this._sendTime(el);
      };
      el.addEventListener("keydown", (ev) => {
        keyAt = performance.now();
        this._lastKeyAt = keyAt;
        if (ev.key === "Enter") el.blur();
      });
      el.addEventListener("pointerdown", () => { keyAt = performance.now(); });
      el.addEventListener("input", () => {
        if (typed()) this._timeTyped = el;
      });
      el.addEventListener("change", () => {
        if (typed() || el.disabled) {
          this._timeTyped = el;
          return;
        }
        if (this._timeTyped === el) this._timeTyped = null;
        this._sendTime(el);
      });
      el.addEventListener("blur", () => queueMicrotask(() => {
        if (el.isConnected && !el.disabled
            && this.shadowRoot.activeElement !== el) done();
      }));
    }

    /* Send a time field's time to the car: a whole time, not the one the
     * car has, and not the one the card put in the field or last sent
     * from it. While a drawing is held back (_holdDrawing) a field can
     * show an old time: set elsewhere meanwhile, the car's time had not
     * reached it, and keys that ended where they began sent the old time
     * over the new one. Not sent (_send: the controls held, the car
     * moving) or refused, the field goes back to the car's time rather
     * than go on showing one the car does not have - unless the owner has
     * typed into it again meanwhile. */
    _sendTime(el) {
      const suffix = el.dataset.time;
      const car = () => {
        const st = this._st(`time.${suffix}`);
        return st && /^\d\d:\d\d/.test(st.state) ? st.state.slice(0, 5) : null;
      };
      const back = () => {
        const was = car();
        if (was == null) return;
        el.dataset.shown = was;
        if (this._timeTyped !== el && el.isConnected) el.value = was;
      };
      if (!/^\d\d:\d\d$/.test(el.value) || el.value === car()
          || el.value === el.dataset.shown) {
        back();
        return;
      }
      el.dataset.shown = el.value;
      this._call("time", "set_value", suffix, { time: `${el.value}:00` })
        .then((out) => { if (out === NOT_SENT) back(); }, back);
    }

    /* Grey out or restore every control, on the DOM that is already there.
     *
     * Two reasons the controls stand down - the car is moving, or it is still
     * working through the last command - and they read the same.
     *
     * Deliberately NOT a re-render. Rebuilding the shadow root replaces
     * everything including the car drawing, and doing that on every tap made the
     * card visibly jump: one press cost two full renders and three taps on the
     * temperature stepper cost five. Toggling attributes in place costs none.
     *
     * Refresh survives the driving lock, because it locks, opens and starts
     * nothing; it can still wake the car for fresh data. It does not survive
     * the wait, because the wait blocks every command including that one, and
     * a button that looks live while being silently dropped is worse than one
     * that looks held.
     */
    _applyGate() {
      const driving = this._isDriving();
      const waiting = this._controlsHeld();
      this.shadowRoot.querySelectorAll("[data-act]").forEach((el) => {
        const charger = String(el.dataset.act || "").indexOf("charger_") === 0;
        const off = charger ? false : waiting || (driving && el.dataset.act !== "refresh");
        el.toggleAttribute("disabled", off);
        el.classList.toggle("blocked", off);
        if (off) el.setAttribute("aria-disabled", "true");
        else el.removeAttribute("aria-disabled");
      });
      this.shadowRoot.querySelectorAll("input[data-time]").forEach((el) => {
        const off = driving || waiting;
        el.toggleAttribute("disabled", off);
        el.classList.toggle("blocked", off);
      });
      // The compact card's windows menu is a dialog under <body>, outside
      // this shadow root, and it stays up while a slow answer starts a hold
      // or the car starts moving. Its Open and Close are greyed whenever the
      // card's own controls are, the wait after a busy refusal included.
      // Left live through a hold, Close, or Open's confirming tap, closed the
      // menu and sent nothing - _send drops a held command, and _onAction one
      // while driving - without a word.
      if (this._windowsMenu) {
        this._windowsMenu.querySelectorAll(".win-menu button").forEach((el) => {
          const off = driving || waiting;
          el.toggleAttribute("disabled", off);
          el.classList.toggle("blocked", off);
          if (off) el.setAttribute("aria-disabled", "true");
          else el.removeAttribute("aria-disabled");
        });
      }
    }

    _preset() {
      const c = this._st("climate.climate");
      return (c && c.attributes && c.attributes.preset_mode) || "none";
    }

    /* Charging on/off and the schedule arm - the two switches the charging
     * section reads about but could not touch (#15). Hidden entirely on a
     * car with no charging switches. */
    _chargingControls() {
      const sw = this._st("switch.charging");
      const sched = this._st("switch.scheduled_charging");
      if (!sw && !sched) return "";
      // The start / end editors appear only while the schedule is armed
      // (#15) - native time inputs, so phones get their own picker.
      const timeBox = (suffix, label) => {
        const st = this._st(`time.${suffix}`);
        if (!st || !/^\d\d:\d\d/.test(st.state)) return "";
        return `<label class="ctime">${esc(label)}
          <input type="time" data-time="${suffix}" value="${esc(st.state.slice(0, 5))}"></label>`;
      };
      const schedOn = sched && sched.state === "on";
      return `<div class="crow wrap" style="margin:2px 0 6px">
        ${sw ? `<button class="cbtn ${sw.state === "on" ? "on" : ""}" data-act="charging_sw"
          title="${esc(this._t("tooltip.charging_toggle", "Start / stop charging"))}">${icon("bolt")}<span>${esc(this._t("action.charging", "Charging"))}</span></button>` : ""}
        ${sched ? `<button class="cbtn ${schedOn ? "on" : ""}" data-act="sched_sw"
          title="${esc(this._t("tooltip.schedule_toggle", "Scheduled charging on / off"))}">${icon("charge")}<span>${esc(this._t("action.schedule", "Schedule"))}</span></button>` : ""}
        ${schedOn ? timeBox("scheduled_charging_start", this._t("label.start", "Start")) : ""}
        ${schedOn ? timeBox("scheduled_charging_end", this._t("label.end", "End")) : ""}
      </div>`;
    }

    _charger() {
      return resolveCharger(this._hass, this._config);
    }

    _chargerKind(charger) {
      const st = charger && charger.status && chargerState(this._hass, charger.status);
      if (st) {
        const kind = chargerStatusKind(st.state);
        if (kind) return kind;
      }
      const sw = charger && charger.switch && chargerState(this._hass, charger.switch);
      if (sw && sw.state === "on") return "charging";
      if (sw && sw.state === "off") return "available";
      return "";
    }

    _chargerPanel() {
      const charger = this._charger();
      if (!charger) return "";
      const kind = this._chargerKind(charger);
      const stateWord = kind === "available" ? this._t("charger.available", "Available")
        : kind === "plugged" ? this._t("charger.plugged", "Plugged")
        : kind === "charging" ? this._t("charger.charging", "Charging")
        : kind === "finished" ? this._t("charger.finished", "Finished")
        : kind === "fault" ? this._t("charger.fault", "Fault")
        : this._t("state.unknown", "Unknown");
      const power = charger.power ? chargerPowerText(chargerState(this._hass, charger.power)) : "";
      const energy = charger.energy ? chargerEnergyText(chargerState(this._hass, charger.energy)) : "";
      const currentSt = charger.current ? chargerState(this._hass, charger.current) : null;
      const current = currentSt && currentSt.state !== "unknown" && currentSt.state !== "unavailable"
        ? `${currentSt.state} A` : "";
      const sure = this._t("action.confirm_tap", "sure?");
      const startArmed = this._armed === "charger_start";
      const stopArmed = this._armed === "charger_stop";
      const canStart = !!(charger.switch || charger.start);
      const canStop = !!(charger.switch || charger.stop);
      const showStart = canStart && kind !== "charging";
      const showStop = canStop && (kind === "charging" || kind === "plugged" || !kind || !canStart);
      const btn = (key, label, armed) => `<button class="cbtn${armed ? " armed" : ""}" data-act="${key}">
          <span>${esc(armed ? sure : label)}</span></button>`;
      const reads = [
        power ? `${esc(this._t("charger.power", "Power"))} ${esc(power)}` : "",
        energy ? `${esc(this._t("charger.energy", "Session"))} ${esc(energy)}` : "",
        current ? `${esc(this._t("charger.current", "Current"))} ${esc(current)}` : "",
      ].filter(Boolean).join(" · ");
      const currentBtns = charger.current && currentSt ? `<div class="wb-acts">
          <button class="cbtn" data-act="charger_current_down"><span>−</span></button>
          <button class="cbtn" data-act="charger_current_up"><span>+</span></button>
        </div>` : "";
      return `<div class="wallbox ${esc(kind)}" data-charger="1">
        <div class="wb-head">
          <b>${esc(this._t("section.home_charger", "Home charger"))}</b>
          <span class="wb-state">${esc(stateWord)}</span>
        </div>
        ${reads ? `<div class="wb-read">${reads}</div>` : ""}
        ${(showStart || showStop) ? `<div class="wb-acts">
          ${showStart ? btn("charger_start", this._t("charger.start", "Start"), startArmed) : ""}
          ${showStop ? btn("charger_stop", this._t("charger.stop", "Stop"), stopArmed) : ""}
        </div>` : ""}
        ${currentBtns}
      </div>`;
    }

    _sendCharger(domain, service, entity, data) {
      if (!this._hass || typeof this._hass.callService !== "function" || !entity) return;
      const payload = { entity_id: entity };
      if (data) Object.keys(data).forEach((k) => { payload[k] = data[k]; });
      try {
        const out = this._hass.callService(domain, service, payload, undefined, false);
        if (out && typeof out.then === "function") {
          out.catch((err) => this._toast(String((err && (err.message || err.error)) || "command failed")));
        }
      } catch (err) {
        this._toast(String((err && err.message) || err));
      }
    }

    _onChargerAction(key, confirmed, at) {
      const charger = this._charger();
      if (!charger) return;
      const guarded = (k, fire) => (confirmed ? fire() : this._guarded(k, fire, at));
      if (key === "charger_start") {
        guarded("charger_start", () => {
          if (charger.switch) this._sendCharger(chargerDomain(charger.switch), "turn_on", charger.switch);
          else if (charger.start) this._sendCharger("button", "press", charger.start);
        });
        return;
      }
      if (key === "charger_stop") {
        guarded("charger_stop", () => {
          if (charger.switch) this._sendCharger(chargerDomain(charger.switch), "turn_off", charger.switch);
          else if (charger.stop) this._sendCharger("button", "press", charger.stop);
        });
        return;
      }
      if (key === "charger_current_up" || key === "charger_current_down") {
        const st = charger.current && chargerState(this._hass, charger.current);
        if (!st) return;
        const a = st.attributes || {};
        const step = Number(a.step) || 1;
        const min = a.min != null ? Number(a.min) : 0;
        const max = a.max != null ? Number(a.max) : 32;
        const now = Number(st.state);
        if (!isFinite(now)) return;
        const next = Math.min(max, Math.max(min, now + (key === "charger_current_up" ? step : -step)));
        if (next === now) return;
        this._sendCharger(chargerDomain(charger.current), "set_value", charger.current, { value: next });
      }
    }

    /* The full climate panel: temperature stepper, the car's own rapid
     * presets, seat heat/vent cycling, cabin air, and the roof. Every block
     * hides itself when its entity does not exist on this trim - the API has
     * no fan-speed control at all, so none is offered. */
    _climatePanel() {
      const c = this._st("climate.climate");
      if (!c) return "";
      const a = c.attributes || {};
      const on = this._climateOn(c);
      const target = this._pendingTemp != null ? this._pendingTemp
        : Number(a.temperature);
      this._shownTemp = target;
      const preset = a.preset_mode;
      const seat = (key, label, ic, mode) => {
        const st = this._st(`select.${key}`);
        if (!st) return "";
        // The same guard the tap handler uses: a non-array `options` must not
        // take the whole card down.
        const opts = Array.isArray(st.attributes && st.attributes.options)
          ? st.attributes.options : [];
        // "unavailable"/"unknown" must read as Off, not as an active level.
        const lvl = opts.includes(st.state) ? st.state : "Off";
        // Fill the button in proportion to the level: High fills it (same as
        // the old on-state), Medium/Low fill two-thirds / one-third, Off none.
        // Derived from the option's position so it fits whatever levels the
        // select actually offers.
        const idx = Math.max(0, opts.indexOf(lvl));
        const frac = opts.length > 1 ? idx / (opts.length - 1)
          : (lvl !== "Off" ? 1 : 0);
        // `lvl` itself stays the entity's own English option string - it drives
        // `_onAction`'s cycling logic and must keep matching `opts` exactly.
        // Only the text shown to the user is translated, and only for the
        // four levels this integration actually offers; an option this
        // integration never defined (a future trim, a renamed option) falls
        // back to showing the raw value rather than guessing at a translation.
        const lvlWord = this._t(`level.${lvl.toLowerCase()}`, lvl);
        return `<button class="cbtn ${frac > 0 ? "on lvl" : ""}" style="--lvl:${frac}"
            data-act="${key}"
            title="${esc(mode)} - ${esc(label)}: ${esc(lvlWord)}">${icon(ic)}<span>${esc(label)}</span>
            <b>${esc(lvlWord)}</b></button>`;
      };
      const cover = (suffix, openKey, closeKey, label, ic) => {
        const st = this._st(`cover.${suffix}`);
        if (!st) return "";
        const isOpen = st.state === "open" || st.state === "opening";
        // A partly-open cover that reports a position (the windows do: a vent
        // crack is ~8%) shows how far, so "cracked" reads differently from
        // "fully down". Whole open/closed covers (sunroof, shade) show nothing.
        const pos = st.attributes && st.attributes.current_position;
        const pct = (isOpen && typeof pos === "number" && pos > 0 && pos < 100)
          ? ` ${pos}%` : "";
        // Armed by a first tap (the windows and the sunroof, see _onAction),
        // the open button asks before it sends, as Unlock does.
        const armed = this._armed === openKey;
        const openWord = this._t("action.open", "Open"), sure = this._t("action.confirm_tap", "sure?");
        const room = openKey === "shade_open" ? "" : ` data-room="${esc(armed ? openWord : sure)}"`;
        const closeWord = this._t("action.close", "Close");
        return `<div class="cpair ${isOpen ? "on" : ""}">
            ${icon(ic)}<span>${esc(label)}${pct}</span>
            <button class="cmini${armed ? " armed" : ""}" data-act="${openKey}"${room} title="${esc(this._t("tooltip.cover_open", "Open {label}", { label }))}">${bdi(armed ? sure : openWord)}</button>
            <button class="cmini" data-act="${closeKey}" title="${esc(this._t("tooltip.cover_close", "Close {label}", { label }))}">${esc(closeWord)}</button>
          </div>`;
      };
      const gclean = this._st("switch.g_clean");
      const pcomfort = this._st("switch.parking_comfort");
      const swheel = this._st("switch.steering_wheel_heat");
      const driverWord = this._t("label.driver", "Driver");
      const passengerWord = this._t("label.passenger", "Passenger");
      const seatHeatMode = this._t("label.seat_heat", "Seat heat");
      const seatCoolMode = this._t("label.seat_cooling", "Seat cooling");
      const heatRow = this._hidden("seat_heating") ? ""
        : seat("seat_heat_driver", driverWord, "seatheat", seatHeatMode) +
          seat("seat_heat_passenger", passengerWord, "seatheat", seatHeatMode);
      const ventRow = this._hidden("seat_cooling") ? ""
        : seat("seat_vent_driver", driverWord, "seatvent", seatCoolMode) +
          seat("seat_vent_passenger", passengerWord, "seatvent", seatCoolMode);
      /* Parking Comfort is the car's Camping mode, a cabin kept liveable while
       * the car sits, so it belongs beside the cabin-air controls rather than
       * among the one-shot actions (the button shows that mode; the remote
       * write has not been seen to change a car, #45).
       *
       * It is wired to the state like every other button here. It used to be
       * unable to light up, while the switch read unknown on every car; it was
       * left as a normal comparison rather than hard-coded off, so now that the
       * switch reads parkComfortState 2 as on (#45), it lights with the car. */
      const sunroofWord = this._t("label.sunroof", "Sunroof");
      const shadeWord = this._t("label.shade", "Shade");
      const windowsWord = this._t("label.windows", "Windows");
      const airRow = (gclean ? `<button class="cbtn ${gclean.state === "on" ? "on" : ""}"
            data-act="gclean" title="${esc(this._t("tooltip.fresh_air", "Fresh air (G-Clean)"))}">${icon("fresh")}<span>${esc(this._t("label.fresh_air", "Fresh air"))}</span></button>` : "") +
        (pcomfort ? `<button class="cbtn ${pcomfort.state === "on" ? "on" : ""}"
            data-act="pcomfort" title="${esc(this._t("tooltip.parking_comfort", PCOMFORT_HINT))}">${icon("sleep")}<span>${esc(this._t("label.parking_comfort", "Parking comfort"))}</span></button>` : "") +
        (swheel ? `<button class="cbtn ${swheel.state === "on" ? "on lvl" : ""}"
            style="--lvl:${swheel.state === "on" ? 1 : 0}"
            data-act="swheel" title="${esc(this._t("tooltip.wheel_heat", SWHEEL_HINT))}">${icon("steering")}<span>${esc(this._t("label.wheel_heat", "Wheel heat"))}</span></button>` : "") +
        cover("sunroof", "sunroof_open", "sunroof_close", sunroofWord, "roof") +
        cover("sunshade", "shade_open", "shade_close", shadeWord, "shade") +
        cover("all_windows", "windows_open", "windows_close", windowsWord, "window");
      return `
        <hr class="hairline">
        <p class="micro">${icon("climate")} ${esc(this._t("action.climate", "Climate"))}</p>
        <div class="crow wrap temprow">
          <div class="temp ${on ? "on" : ""}">
            <button class="cstep" data-act="tempdown" title="${esc(this._t("tooltip.cooler", "Cooler"))}">${icon("minus")}</button>
            <span class="tval" dir="auto">${isFinite(target) ? String(target).replace(/\.0$/, "") : "—"}°</span>
            <button class="cstep" data-act="tempup" title="${esc(this._t("tooltip.warmer", "Warmer"))}">${icon("plus")}</button>
          </div>
          <button class="cbtn ${preset === "Rapid Warming" ? "on" : ""}" data-act="rapidheat"
            title="${esc(this._t("tooltip.rapid_heat", RAPID_HEAT_HINT))}">${icon("heat")}<span dir="auto">${esc(this._t("action.rapid_heat", "Rapid heat"))}</span></button>
          <button class="cbtn ${preset === "Rapid Cooling" ? "on" : ""}" data-act="rapidcool"
            title="${esc(this._t("tooltip.rapid_cool", RAPID_COOL_HINT))}">${icon("cool")}<span dir="auto">${esc(this._t("action.rapid_cool", "Rapid cool"))}</span></button>
        </div>
        ${heatRow ? `<p class="micro csub">${icon("seatheat")} ${esc(this._t("section.seat_heating", "Seat heating"))}</p>
        <div class="crow wrap">${heatRow}</div>` : ""}
        ${ventRow ? `<p class="micro csub">${icon("seatvent")} ${esc(this._t("section.seat_cooling", "Seat cooling"))}</p>
        <div class="crow wrap">${ventRow}</div>` : ""}
        ${airRow ? `<div class="crow wrap" style="margin-top:10px">${airRow}</div>` : ""}`;
    }

    /* The value as Home Assistant itself would print it - unit and the user's
     * display precision included.
     *
     * `st.state` is the raw value, which reads fine until Home Assistant
     * converts one: an odometer switched to miles arrives as
     * 7730.479002662467 and the card printed every digit (#42). The chosen
     * precision lives in the entity registry, not on the state, and
     * formatEntityState is the frontend's own way to apply it - so the card
     * asks rather than reimplementing rounding it would get subtly wrong
     * across distances, pressures and temperatures.
     *
     * The raw pair remains the fallback for a Home Assistant too old to offer
     * the helper, which is what the value looked like before this. */
    _fmt(st) {
      const hass = this._hass;
      if (hass && typeof hass.formatEntityState === "function") {
        try {
          const out = hass.formatEntityState(st);
          if (out) return out;
        } catch (err) { /* fall through to the raw pair */ }
      }
      return `${st.state}${UNIT(st) ? " " + UNIT(st) : ""}`;
    }

    /* The charging power on the compact, strip and mini cards, as Home
     * Assistant prints it (_fmt), as on the full and top cards since #49:
     * in the unit picked in the entity's settings, with its display
     * precision and the profile's number format - 7.68 kW, or 7,68 kW in
     * German. In kW, a formatter that prints no unit - the frontend's
     * stand-in before its own is built hands back the bare state - leaves
     * the one decimal these cards always showed, 7.7 kW, and so does a
     * reading with no unit at all, taken for the integration's kW. With no
     * formatter at all, or one that throws, _fmt's raw pair goes out, the
     * state and its unit, as on the full and top cards. Null with no
     * number. */
    _powerShort(st) {
      const n = NUM(st);
      if (n == null) return null;
      const unit = UNIT(st);
      if (unit && unit !== "kW") return this._fmt(st);
      const text = unit ? String(this._fmt(st)) : "";
      return text.endsWith("kW") ? text : n.toFixed(1) + " kW";
    }

    _tire(suffix) {
      const st = this._st(`sensor.tire_${suffix}`);
      const n = NUM(st);
      if (!OK(st) || n == null) return { value: "—", unit: "" };
      // customize hands the unit over as whatever its YAML parsed to, and the
      // top view upper-cases it: a number there would blank the whole card.
      const unit = String(UNIT(st));
      // Keep HA's chosen precision and locale, but render the unit separately
      // in the small tire labels. Splitting on spaces loses localized spacing
      // (NBSP) and grouped numbers, so remove only the known trailing unit.
      const hass = this._hass;
      if (hass && typeof hass.formatEntityState === "function") {
        try {
          const text = hass.formatEntityState(st);
          if (text && (!unit || text.endsWith(unit))) {
            return { value: unit ? text.slice(0, -unit.length).trimEnd() : text, unit };
          }
        } catch (err) { /* older frontend: use the sensor's unit convention */ }
      }
      const digits = { bar: 2, psi: 1, kPa: 0 }[unit];
      return { value: digits == null ? st.state : n.toFixed(digits), unit };
    }

    /* Days and distance to the next service. Each half shows on its own: an
     * E2's cloud sends a placeholder day count that the integration reads as
     * unknown (#130), while its distance stays real, so the row keeps the
     * distance. Before that, the whole row read "—". */
    _serviceIn(days) {
      const dist = this._st("sensor.distance_to_service");
      if (!OK(days) && !OK(dist)) return "—";
      return `${OK(days) ? this._fmt(days) : "—"} / ${OK(dist) ? this._fmt(dist) : "—"}`;
    }

    /* A reading's label and its value, each in the direction of its own text
     * (see bdi), or the value in the one `opts.dir` names: on the elements
     * themselves here, so that one too long for its place is cut short at
     * its end, not at its beginning. */
    _row(label, st, opts = {}) {
      if (!st && !opts.value) return "";
      const value = opts.value != null ? opts.value
        : OK(st) ? this._word(st) || this._fmt(st) : "—";
      const title = opts.title ? ` title="${esc(opts.title)}"` : "";
      return `<div class="row ${opts.accent ? "accent" : ""} ${opts.warn ? "warn" : ""}"${title}>
          <span dir="auto">${esc(label)}</span><b dir="${opts.dir || "auto"}">${esc(value)}</b></div>`;
    }

    /* The charging rows of the full and top cards, which the 3D card shows
     * at its charge port. */
    _chargingRows(s) {
      const sched = this._schedule(this._st("time.scheduled_charging_start"),
        this._st("time.scheduled_charging_end"), this._st("switch.scheduled_charging"));
      return `<div class="grid sec">
            ${this._row(this._t("row.charger", "Charger"), s.conn)}
            ${this._row(this._t("row.power", "Power"), this._st("sensor.charging_power"),
              { accent: s.charging })}
            ${this._row(this._t("row.time_to_full", "Time to full"), this._st("sensor.time_to_full_charge"), {
              // charge_time_format: "min" (default, e.g. "249 min") or "hm"
              // (e.g. "4h 9m"). The car reports minutes; "hm" just reshapes it.
              value: (() => {
                const st = this._st("sensor.time_to_full_charge");
                if (!OK(st)) return "—";
                const fmt = this._config.charge_time_format;
                if (fmt === "hm" || fmt === "hours" || fmt === "hours_min") {
                  const mins = Math.round(NUM(st));
                  if (mins == null || isNaN(mins)) return this._fmt(st);
                  return this._hoursMinutes(mins);
                }
                return this._fmt(st);
              })() })}
            ${this._row(this._t("row.complete_at", "Complete at"), this._st("sensor.charge_complete"), {
              value: (() => { const st = this._st("sensor.charge_complete");
                if (!OK(st)) return "—";
                const d = new Date(st.state);
                return isNaN(d) ? st.state : this._clock(d);
              })() })}
            ${this._row(this._t("row.range_at_full", "Range at 100%"), this._st("sensor.range_at_full_charge"))}
            ${sched ? this._row(this._t("row.schedule", "Schedule"), null, { value: sched, dir: "ltr" }) : ""}
            ${this._row(this._t("row.pack_power", "Pack power"), this._st("sensor.pack_power"))}
          </div>`;
    }

    /* What the full and top cards have in common below their car: charging
     * and, on a car with a tank, fuel... */
    _chargingSection(s) {
      return `<p class="micro">${icon("charge")} ${esc(this._t("section.charging", "Charging"))}</p>
          ${this._chargingControls()}
          ${this._chargerPanel()}
          ${this._chargingRows(s)}

          ${s.hybrid ? `
          <hr class="hairline">
          ${this._fuelSection(s)}` : ""}`;
    }

    _fuelSection(s) {
      return `<p class="micro">${icon("fuel")} ${esc(this._t("section.fuel", "Fuel"))}</p>
          <div class="grid sec">
            ${this._row(this._t("row.fuel_level", "Fuel level"), this._st("sensor.fuel_level"))}
            ${this._row(this._t("row.fuel_range", "Fuel range"), this._st("sensor.fuel_range"))}
            ${/* The headline already IS the combined figure whenever the car
                  reports one, so repeating it here wastes the row. On a trim
                  that only reports the two halves it is worth showing. */""}
            ${s.rangeKind === "combined" ? "" :
              this._row(this._t("row.combined_range", "Combined range"), this._st("sensor.combined_range"),
                { accent: true })}
            ${/* Only a car with an engine has an engine to report, and whether
                  it is running is the fact a hybrid owner cannot get anywhere
                  else on these cards. */""}
            ${this._row(this._t("row.engine", "Engine"), this._st("sensor.engine_state"))}
          </div>`;
    }

    // ...and the trip and the car's health...
    _tripRows() {
      const days = this._st("sensor.days_to_service");
      return `<div class="grid sec">
            ${this._row(this._t("row.odometer", "Odometer"), this._st("sensor.total_mileage"))}
            ${this._row(this._t("row.trip_meter", "Trip meter"), this._st("sensor.trip_meter"))}
            ${this._row(this._t("row.lifetime_avg", "Lifetime avg"), this._st("sensor.average_consumption"), { title: this._t("tooltip.lifetime_avg", LIFETIME_HINT) })}
            ${this._row(this._t("row.efficiency", "Efficiency"), this._st("sensor.efficiency"))}
            ${this._row(this._t("row.battery_12v", "12 V battery"), this._st("sensor.12v_battery"))}
            ${this._row(this._t("row.service_in", "Service in"), days, {
              warn: OK(days) && NUM(days) != null && NUM(days) <= 30,
              value: this._serviceIn(days) })}
          </div>`;
    }

    // ...under their heading, with the foot of the card.
    _tripSection() {
      return `<p class="micro">${icon("trip")} ${esc(this._t("section.trip_health", "Trip & health"))}</p>
          ${this._tripRows()}

          <div class="footer">
            <span class="micro">Geely Connect</span>
            <span class="micro" dir="auto">${(() => { const st = this._st("sensor.last_updated");
              if (!OK(st)) return "";
              const d = new Date(st.state);
              // In a right-to-left page "Synced 06:05" drew as one
              // left-to-right piece and a day period in a right-to-left
              // script went past it, to the far side of the label. The
              // time goes in isolated, as on the ready chip, and dir="auto"
              // lays the line out in its label's direction: the day period
              // stays beside its digits, and a time such as 06:05 PM or
              // 18:05 draws as before in a page of either direction.
              return isNaN(d) ? "" : esc(this._t("label.synced", "Synced {time}",
                { time: "\u2068" + this._clock(d) + "\u2069" }));
            })()}</span>
          </div>`;
    }

    /* The icon buttons on the strip and mini cards, chosen with `buttons:`
     * (#83), and on the compact card when it is set (#87). An owner who
     * unlocks the car and stops the charge every morning had a strip whose
     * buttons were rapid heat and cool - fixed, and not the two they press.
     * Names, drawn in the order given: lock (follows the car: Lock or Unlock),
     * heat, cool, defrost, trunk, frunk, find, charging, climate, refresh -
     * and the map apps of `nav:`, maps, waze, apple and here, as links that
     * open the car's position in that app (see _navLink).
     * An unknown name is skipped rather than drawn as a dead button, and so
     * is a name whose entity this car does not have - `charging` needs the
     * Charging switch, which a car with no start/stop control (#72) no longer
     * gets, and `frunk` the Unlock Frunk button, which only a car with a
     * front trunk has (#135) - and a map link before the car has reported
     * where it is. The defaults are exactly what each card drew before the
     * option. */
    _iconButtons(s, defaults) {
      const names = Array.isArray(this._config.buttons) ? this._config.buttons : defaults;
      const locked = s.locked && s.locked.state === "locked";
      const preset = this._preset();
      const out = [];
      for (const raw of names) {
        const name = String(raw).toLowerCase();
        if (IS_NAV(name)) {
          const at = this._carAt();
          if (at) out.push(this._navLink(name, at, "act nav"));
          continue;
        }
        switch (name) {
          case "lock":
            out.push(locked
              ? this._actBtn("unlock", this._t("action.unlock", "Unlock"), "unlock")
              : this._actBtn("lock", this._t("action.lock", "Lock"), "lock"));
            break;
          case "heat":
            out.push(this._actBtn("rapidheat", this._t("action.rapid_heat", "Rapid heat"), "heat",
              { title: this._t("tooltip.rapid_heat", RAPID_HEAT_HINT), on: preset === "Rapid Warming" }));
            break;
          case "cool":
            out.push(this._actBtn("rapidcool", this._t("action.rapid_cool", "Rapid cool"), "cool",
              { title: this._t("tooltip.rapid_cool", RAPID_COOL_HINT), on: preset === "Rapid Cooling" }));
            break;
          case "defrost": {
            const d = this._st("switch.defrost");
            if (!d) break;
            out.push(this._actBtn("defrost", this._t("action.defrost", "Defrost"), "defrost",
              { on: d.state === "on" }));
            break;
          }
          case "trunk":
            out.push(this._actBtn("trunk", this._bootWord(), "trunk", { title: this._bootTitle() }));
            break;
          case "frunk":
            if (!this._hasFrunk()) break;
            out.push(this._actBtn("frunk", this._t("action.frunk", "Frunk"), "frunk"));
            break;
          case "find":
            out.push(this._actBtn("find", this._t("action.find", "Find"), "find"));
            break;
          case "charging": {
            const sw = this._st("switch.charging");
            if (!sw) break;
            const on = sw.state === "on";
            out.push(this._actBtn("charging_sw",
              on ? this._t("action.stop_charging", "Stop charging")
                 : this._t("action.start_charging", "Start charging"),
              "bolt", { on, title: this._t("tooltip.charging_toggle", "Start / stop charging") }));
            break;
          }
          case "climate": {
            const c = this._st("climate.climate");
            if (!c) break;
            out.push(this._actBtn("climate", this._t("action.climate", "Climate"), "climate",
              { on: this._climateOn(c) }));
            break;
          }
          case "refresh":
            out.push(this._actBtn("refresh", this._t("action.sync", "Sync"), "refresh"));
            break;
        }
      }
      return out.join("");
    }

    /* Whether the car has an Unlock Frunk button to press (#135). One the
     * integration no longer provides - a start-up whose catalogue read failed,
     * a Geely EM entry whose vehicle token was removed - keeps a restored
     * state reading "unavailable", and a press on it would do nothing. A live
     * one never reads that: the button has no availability of its own. */
    _hasFrunk() {
      const st = this._st("button.unlock_frunk");
      return !!st && st.state !== "unavailable";
    }

    /* `hide:` on the full and top cards - a part this card leaves out (#92).
     * An owner whose car has no heated seats and opens its tailgate by hand
     * hides those two on their own card; nothing goes away for anyone who
     * does not list it. Names: the action row's lock, unlock, climate,
     * defrost, vent, trunk, frunk, find and refresh, and the climate panel's
     * seat_heating and seat_cooling rows; on the 3D card header and details
     * too, all that is above the car and all that is under it. An unknown
     * name is ignored. */
    _hidden(name) {
      const hide = this._config.hide;
      return Array.isArray(hide) && hide.some((h) => String(h).toLowerCase() === name);
    }

    /* The full and top cards' action row, less whatever `hide:` lists. Frunk
     * comes after the trunk on a car that has the Unlock Frunk button (#135),
     * and is left out on every other car, which keeps the eight it had. */
    _actionRow(s, climateOn, defrost, vent) {
      return [
        ["lock", () => this._actBtn("lock", this._t("action.lock", "Lock"), "lock", { on: s.locked && s.locked.state === "locked" })],
        ["unlock", () => this._actBtn("unlock", this._t("action.unlock", "Unlock"), "unlock")],
        ["climate", () => this._actBtn("climate", this._t("action.climate", "Climate"), "climate", { on: climateOn })],
        ["defrost", () => this._actBtn("defrost", this._t("action.defrost", "Defrost"), "defrost", { on: defrost && defrost.state === "on" })],
        ["vent", () => this._actBtn("vent", this._t("action.vent", "Vent"), "vent", { on: vent && vent.state === "on" })],
        ["trunk", () => this._actBtn("trunk", this._bootWord(), "trunk", { title: this._bootTitle() })],
        ["frunk", () => (this._hasFrunk()
          ? this._actBtn("frunk", this._t("action.frunk", "Frunk"), "frunk") : "")],
        ["find", () => this._actBtn("find", this._t("action.find", "Find"), "find")],
        ["refresh", () => this._actBtn("refresh", this._t("action.sync", "Sync"), "refresh")],
      ].filter(([name]) => !this._hidden(name)).map(([, draw]) => draw()).join("");
    }

    _actBtn(key, label, ic, opts = {}) {
      const cls = [
        "act",
        opts.on ? "on" : "",
        this._armed === key ? "armed" : "",
      ].join(" ").trim();
      const text = this._armed === key ? this._t("action.confirm_tap", "sure?") : label;
      return `<button class="${cls}" data-act="${key}" ${opts.disabled ? "disabled" : ""}
                title="${esc(opts.title || label)}">${icon(ic)}<span dir="auto">${esc(text)}</span></button>`;
    }

    /* The car drawing, or the owner's own photo of it when `car_image` is set.
     * The drawing carries live state, so the photo has to as well: headlamps
     * while the car is moving, tail lamps while it is moving or held on the
     * park brake, and the charge port lit steadily while charging, as the
     * drawing's port dot is, with a dim glow while merely plugged in. The
     * ground shadow under it turns the accent colour while charging, as the
     * drawing's does (#85). */
    _carBody(cls) {
      const open = this._openMap();
      if (!this._config.car_image) return CAR_SVG(cls, open);
      const on = (d) => {
        const st = this._st(`binary_sensor.${d}`);
        return !!st && st.state === "on";
      };
      const driving = this._isDriving();
      // The car's own cable flag counts too: on an E2 whose wallbox a relay
      // switches off, Charger Plug reads unplugged with the cable in (#129).
      const plugged = on("charger_plug") || on("plugged_in_reported");
      // Two levels, the same shape as the charge port: full while the car is
      // moving, a dim ember while it sits on the park brake. The brake is
      // engaged the whole time a car is parked, so lighting it fully would
      // leave the tail lamps burning in every screenshot of a stationary car.
      const braked = on("park_brake_engaged");
      return CAR_PHOTO(
        `${cls}${plugged ? " plugged" : ""}${braked ? " braked" : ""}`,
        open, this._config, { head: driving, tail: driving });
    }

    /* Tapping the car on a summary card opens the full card in a modal, rather
     * than sending the user off to another view. The dialog hosts a real
     * <geely-card>, so it is the same card with the same behaviour - not a
     * second rendering of it that could drift. Built once, then kept fed with
     * every hass update so it stays live while open. */
    _wireExpand() {
      const wrap = this.shadowRoot.querySelector(".carwrap.expandable");
      if (!wrap || wrap.dataset.wired) return;
      wrap.dataset.wired = "1";
      const open = (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        this._openFullCard();
      };
      wrap.addEventListener("click", open);
      wrap.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") open(ev);
      });
    }

    /* The side this card is laid out from, for a pop-up on the page's body.
     * Home Assistant says which way the page reads on its own element and
     * keeps the body from left to right, whatever document.dir is: a Hebrew
     * card opened a pop-up that was laid out the other way round. */
    _sideNow() {
      return getComputedStyle(this).direction;
    }

    _openFullCard() {
      if (!this._expandDialog) {
        const dlg = document.createElement("dialog");
        dlg.className = "geely-expand";
        // Centre it ourselves with inline styles. The dialog is appended to
        // document.body (below), not the shadow root, so the <style> in this
        // card's shadow DOM does not reach it - and it MUST live outside the
        // card, because a modal <dialog> promoted to the top layer centres
        // against its containing block, and Lovelace's masonry/section layouts
        // put a `transform` on an ancestor of the card. Inside the shadow root
        // that transform becomes the containing block, so the dialog lands in
        // a corner instead of the viewport. In document.body there is no such
        // ancestor, and `inset:0; margin:auto` centres it on both axes.
        dlg.style.cssText = [
          "position:fixed", "inset:0", "margin:auto",
          "width:min(520px,96vw)", "max-height:92vh", "overflow-y:auto",
          "overscroll-behavior:contain", "border:none", "padding:0",
          "background:transparent", "color:inherit",
        ].join(";");
        _ensureExpandBackdropStyle();
        const card = document.createElement("geely-card");
        try {
          // The car this card already shows, not one the pop-up finds for
          // itself: with no `prefix:` configured each detected its own, and
          // after the registry's order changed a card showing one car opened
          // a pop-up that showed, and unlocked, another.
          card.setConfig({ ...(this._config || {}), prefix: this._prefix });
        } catch (err) {
          console.warn("geely-card: could not build the expanded card:", err);
          return;
        }
        // Click the backdrop to dismiss. Escape is native to <dialog>.
        dlg.addEventListener("click", (ev) => { if (ev.target === dlg) dlg.close(); });
        dlg.appendChild(card);
        document.body.appendChild(dlg);
        this._expandDialog = dlg;
        this._expandCard = card;
      }
      this._expandCard.hass = this._hass;
      this._expandDialog.dir = this._sideNow();
      _showModalUnfocused(this._expandDialog);
      // Drawn, or last measured, while the dialog was closed: measured as it
      // shows, not a frame or two later (_fitActions).
      this._expandCard._fitActions();
    }

    /* A small Open / Close menu for the compact card's windows chip. Appended
     * to document.body (not the shadow root) for the same top-layer/centring
     * reason as _openFullCard. Its buttons route through _onAction. Its chip
     * is greyed, and _onAction refuses it, while driving, so it opens only
     * when parked; it can stay up while the car starts moving or the
     * controls are held again, and its buttons are greyed then like the
     * card's own (_applyGate). A press on it is followed as one on the
     * card is (_followPress). */
    _openWindowsMenu() {
      const dlg = document.createElement("dialog");
      dlg.dir = this._sideNow();
      if (this._own) dlg.lang = this.lang;
      dlg.style.cssText = [
        "position:fixed", "inset:0", "margin:auto", "border:none",
        "padding:0", "background:transparent", "color:inherit",
        "width:max-content", "max-width:92vw",
      ].join(";");
      _ensureExpandBackdropStyle();
      const panel = document.createElement("div");
      panel.className = "win-menu";
      const title = document.createElement("h4");
      title.textContent = this._t("label.windows", "Windows");
      panel.appendChild(title);
      // Open asks twice, as the full card's windows row does (see _guarded),
      // and the menu stays up for the second tap: armed through _onAction,
      // the "sure?" would have gone to a card button that is not on screen.
      const add = (label, act, twoTaps) => {
        const b = document.createElement("button");
        b.dir = "auto";
        b.textContent = label;
        let armedAt = null;   // when the arming tap happened (see _guarded)
        let disarm = null;
        b.addEventListener("click", (ev) => {
          const at = ev.timeStamp || performance.now();
          if (twoTaps) {
            if (armedAt === null) {
              armedAt = at;
              b.textContent = this._t("action.confirm_tap", "sure?");
              b.classList.add("armed");
              disarm = setTimeout(() => {
                armedAt = null;
                b.textContent = label;
                b.classList.remove("armed");
              }, 3000);
              return;
            }
            if (at - armedAt < CONFIRM_GAP_MS) return;
            clearTimeout(disarm);
          }
          dlg.close();
          this._onAction(act, twoTaps);
        });
        panel.appendChild(b);
      };
      add(this._t("action.open", "Open"), "windows_open", true);
      add(this._t("action.close", "Close"), "windows_close", false);
      // The panel needs the card's theme tokens and its own class rules, so
      // carry a copy of the card CSS into the dialog's own scope.
      const style = document.createElement("style");
      style.textContent = this.shadowRoot.querySelector("style")
        ? this.shadowRoot.querySelector("style").textContent : "";
      dlg.append(style, panel);
      dlg.addEventListener("click", (ev) => { if (ev.target === dlg) dlg.close(); });
      // The menu is outside the card's shadow root, where the card follows
      // a press (constructor): the answer to a slow command, landing while
      // Close was held down, started its hold and greyed Close under the
      // pointer (_applyGate), and the press was lost without a word. A
      // press on the menu is followed too, so the hold waits for it.
      dlg.addEventListener("pointerdown", () => this._followPress(), true);
      dlg.addEventListener("keydown", (ev) => {
        if (ev.key === " " && !ev.repeat) this._followPress();
      }, true);
      dlg.addEventListener("close", () => {
        dlg.remove();
        if (this._windowsMenu === dlg) this._windowsMenu = null;
      });
      document.body.appendChild(dlg);
      // Of the page's theme there, not of the view's the card is in.
      dlg.toggleAttribute("dark", _isBright(_textColour(panel)));
      this._windowsMenu = dlg;
      this._applyGate();
      _showModalUnfocused(dlg);
    }

    /* An unreachable image must fail quietly rather than leaving lamps hovering
     * over a broken-image glyph. Inline handlers are avoided because a strict
     * CSP would drop them silently. */
    _wirePhoto() {
      const img = this.shadowRoot.querySelector(".photo img");
      if (!img || img.dataset.wired) return;
      img.dataset.wired = "1";
      const fail = () => {
        const box = img.closest(".photo");
        if (box) box.classList.add("broken");
      };
      if (img.complete && img.naturalWidth === 0) fail();
      img.addEventListener("error", fail, { once: true });
    }

    _openMap() {
      const on = (d) => { const st = this._st(`binary_sensor.${d}`); return st && st.state === "on"; };
      return {
        hood: on("hood"),
        front: on("door_driver") || on("door_passenger"),
        rear: on("door_rear_left") || on("door_rear_right"),
        trunk: on("trunk"),
      };
    }

    _carState() {
      const conn = this._st("sensor.charger_connection");
      // Real power flowing counts too: DC fast charge can hold the connection
      // field at "Plugged in" for a whole session (#10). The 0.3 is kW, in
      // whatever unit the entity is shown: the bare number let any reading in
      // W above 0.3 W pass it, and in MW a 7 kW charge (0.007) fell short of
      // it whenever the connection field did not say Charging.
      const chargePower = KW(this._st("sensor.charging_power"));
      const charging = (conn && conn.state === "Charging") ||
        (chargePower != null && chargePower > 0.3);
      const battery = NUM(this._st("sensor.battery"));
      const electric = this._st("sensor.electric_range");
      const fuelLevel = this._st("sensor.fuel_level");
      const fuelPct = this._st("sensor.fuel_level_percent");
      const fuelRange = this._st("sensor.fuel_range");
      const combined = this._st("sensor.combined_range");
      // A car with a tank is a different car to read, and the integration only
      // creates these entities when the propulsion verdict says the tank is
      // there - so their presence *is* the verdict, and the card needs no second
      // guess at what it is looking at. One id is shared: with every raw field
      // made a sensor, the 0 an EX5 sends as its fuelLevel has the litres' id
      // (#77). The litres have a unit, with no data as well; a raw field none.
      const hybrid = !!(UNIT(fuelLevel) || fuelPct || fuelRange);
      // The headline has to be the number this driver plans a journey with. On a
      // car with a tank the electric range alone understates how far it can go
      // by hundreds of kilometres; on a battery-only car it is the whole story.
      // Falling back through the three keeps a trim that reports only some of
      // them readable instead of showing a dash.
      const range = !hybrid ? electric
        : OK(combined) ? combined
        : OK(electric) ? electric
        : fuelRange;
      const rangeKind = !hybrid ? "electric"
        : OK(combined) ? "combined"
        : OK(electric) ? "electric"
        : "fuel";
      const locked = this._st("lock.doors");
      const climate = this._st("climate.climate");
      const doorsOpen = ["door_driver", "door_passenger", "door_rear_left",
        "door_rear_right", "trunk", "hood"]
        .filter((d) => { const st = this._st(`binary_sensor.${d}`); return st && st.state === "on"; });
      return { conn, charging, battery, range, rangeKind, hybrid, electric,
               fuelLevel, fuelPct, fuelRange, combined, locked, climate, doorsOpen };
    }

    /* "61% · 48% fuel" - the percentage line. On a car with a tank a lone
     * battery percentage reads as the whole story and is not: 8% battery with a
     * full tank is a car that will happily drive you home. */
    _levels(s, batt) {
      if (!s.hybrid || !OK(s.fuelPct)) return `${batt}%`;
      return this._t("label.battery_fuel_pct", "{batt}% · {fuel}% fuel",
        { batt, fuel: Math.round(NUM(s.fuelPct)) });
    }

    /* Where the car is, as "lat,lon" for a map link - or "" until the car has
     * actually reported a position, because a link to 0,0 is worse than none. */
    _carAt() {
      const st = this._st("device_tracker.location");
      const a = (st && st.attributes) || {};
      const lat = Number(a.latitude);
      const lon = Number(a.longitude);
      if (!isFinite(lat) || !isFinite(lon) || (lat === 0 && lon === 0)) return "";
      return `${lat.toFixed(6)},${lon.toFixed(6)}`;
    }

    /* `nav_mode: locate` - a pin where the car is, rather than a route to it
     * (#87). Someone who knows the way only wants to see where it is. */
    _locating() {
      return String(this._config.nav_mode || "").toLowerCase() === "locate";
    }

    /* One map link, the same on the full card's row and among the icon
     * buttons, so the two can never send you to different places.
     *
     * Links, not commands: they open a map and never touch the car, which is
     * also why the driving lock leaves them alone - that disables `[data-act]`
     * controls and these are plain anchors. */
    _navLink(key, at, cls) {
      const app = NAV_APPS[key];
      // "Maps" (Google Maps) is generic wording on the button, not a brand
      // name the way "Waze" / "Apple Maps" / "HERE" are - Yossi named it
      // explicitly alongside Lock/Climate/Odometer as a label needing a key.
      const label = key === "maps" ? this._t("label.maps", app.label) : app.label;
      const locate = this._locating();
      // A pin has no route, so there is no travel mode to pass.
      const mode = !locate && this._config.nav_travel
        ? String(this._config.nav_travel).toLowerCase() : "";
      const href = locate ? app.locate(at) : app.url(at, mode);
      const title = locate
        ? this._t("tooltip.show_in", "Show the car in {app}", { app: label })
        : this._t("tooltip.navigate_with", "Navigate to the car with {app}", { app: label });
      return `<a class="${cls}" href="${esc(href)}" target="_blank"
          rel="noopener noreferrer"
          title="${esc(title)}">${icon("nav")}<span>${esc(label)}</span></a>`;
    }

    /* Navigate to where the car is parked, in whichever app the owner has. */
    _navRow() {
      const at = this._carAt();
      if (!at) return "";
      const want = Array.isArray(this._config.nav) ? this._config.nav
        : DEFAULT_NAV;
      const chosen = want
        .map((k) => String(k).toLowerCase())
        .filter(IS_NAV);
      if (!chosen.length) return "";
      const heading = this._locating()
        ? this._t("section.locate", "Where the car is")
        : this._t("section.navigate", "Navigate to the car");
      return `<p class="micro csub" style="margin-top:12px">${icon("nav")} ${esc(heading)}</p>
        <div class="crow wrap">${chosen.map((k) => this._navLink(k, at, "cbtn nav")).join("")}</div>`;
    }

    /* A map link drawn among the icon buttons moves with the car, so the card
     * has to watch the position (folded into _signature for every card) - and
     * only when one is drawn, so every other card keeps the signature it had. */
    _navWatched() {
      const names = Array.isArray(this._config.buttons) ? this._config.buttons : [];
      return names.some((k) => IS_NAV(String(k).toLowerCase()))
        ? ["device_tracker.location"] : [];
    }

    /* What to call the headline number, so it never means two things. */
    _rangeLabel(s) {
      if (s.rangeKind === "combined") return this._t("row.combined_range", "Combined range");
      if (s.rangeKind === "fuel") return this._t("row.fuel_range", "Fuel range");
      return s.hybrid ? this._t("label.electric_range", "Electric range")
        : this._t("label.range", "Range");
    }

    /* "212 EV · 480 fuel" - the two halves behind a combined figure. Without it
     * the headline is a number a hybrid driver cannot act on, because it does
     * not say how far the car gets before the engine has to start. */
    _rangeSplit(s) {
      if (!s.hybrid) return "";
      const parts = [];
      if (OK(s.electric)) parts.push(this._t("label.ev_short", "{n} EV",
        { n: Math.round(NUM(s.electric)) }));
      if (OK(s.fuelRange)) parts.push(this._t("label.fuel_short", "{n} fuel",
        { n: Math.round(NUM(s.fuelRange)) }));
      return parts.length > 1 ? parts.join(" · ") : "";
    }

    /* The energy bars: one on a battery-only car, two on a car with a tank.
     * A hybrid driver reading a single bar cannot tell which tank it means, and
     * a plug-in on an empty battery with a full tank is not "nearly out".
     * Drawn here rather than in each card so that they all agree. */
    _bars(s, style = "") {
      const clamp = (v) => Math.max(0, Math.min(100, v));
      const bar = (pct, cls) => `<div class="bar ${cls}" style="${style}">
            <i style="width:${pct == null ? 0 : clamp(pct)}%"></i>
          </div>`;
      const batt = s.battery == null ? null : Math.round(s.battery);
      const fuel = NUM(s.fuelPct);
      const low = batt != null && batt <= 20;
      // A hybrid with no traction battery to speak of gets the fuel bar alone,
      // rather than an empty battery bar implying it cannot move.
      if (batt == null && fuel != null) return bar(fuel, "fuel");
      const first = bar(batt, `${low ? "low" : ""} ${s.charging ? "charging" : ""}`);
      return s.hybrid && fuel != null ? first + bar(fuel, "fuel") : first;
    }

    _title() {
      if (this._config.name) return this._config.name;
      const st = this._st("sensor.battery");
      const dev = st && this._hass.entities && this._hass.entities[st.entity_id];
      const device = dev && this._hass.devices && this._hass.devices[dev.device_id];
      return (device && (device.name_by_user || device.name)) ||
        this._prefix.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
    }

    _missing() {
      // Home Assistant draws a dashboard before its entity list arrives, and
      // without `prefix:` the car is found only through that list: saying no
      // car was found then would flash on every page load.
      const early = !this._prefix
        && !Object.keys((this._hass && this._hass.entities) || {}).length;
      // A 3D card with no background shows no box until then either.
      const unseen = early && this._config.transparent ? ` style="visibility:hidden"` : "";
      this.shadowRoot.innerHTML = `<style>${BASE_CSS}</style>
        <div class="shell"${unseen}><p class="micro">${esc(this._t("status.no_vehicle_title", "Geely Connect"))}</p>
        ${early ? "" : `<p style="margin-top:8px;font-size:13px">
          <bdi>${this._t("status.no_vehicle_body",
            "No Geely vehicle found. Set <code>prefix:</code> to your entity slug, "
            + "e.g. <code>my_geely_ex5</code> for <code>sensor.my_geely_ex5_battery</code>.")}</bdi>
        </p>`}</div>`;
    }
  }

  /* ------------------------------------------------------------ compact -- */

  class GeelyCardCompact extends GeelyCardBase {
    _watched() {
      const w = ["sensor.battery", "sensor.electric_range", "sensor.charger_connection",
        // Watched because the head row prints it (#52). A value the card
        // draws but does not watch freezes on screen - the render is
        // skipped whenever the signature is unchanged.
        "sensor.interior_temperature",
        "sensor.charging_power", "lock.doors", "climate.climate", "switch.defrost",
        "binary_sensor.door_driver", "binary_sensor.door_passenger",
        "binary_sensor.door_rear_left", "binary_sensor.door_rear_right",
        "binary_sensor.trunk", "binary_sensor.hood", "binary_sensor.connected",
        // The windows chip and its percentage read this cover.
        "cover.all_windows"];
      // Only the opt-in countdown reads the finish time, so it is only watched
      // when that option is on - default cards keep their existing signature.
      if (this._config.charging_countdown) w.push("sensor.charge_complete");
      // Likewise a charging button: it reads the Charging switch (#83, #87).
      // Matched the way the buttons are drawn, whatever the case.
      if (Array.isArray(this._config.buttons) &&
          this._config.buttons.some((k) => String(k).toLowerCase() === "charging")) {
        w.push("switch.charging");
      }
      return w;
    }

    getCardSize() { return 4; }

    _render() {
      if (!this._prefix || this._lostCar()) return this._missing();
      const s = this._carState();
      const power = this._powerShort(this._st("sensor.charging_power"));
      const range = OK(s.range) ? Math.round(NUM(s.range)) : "—";
      const batt = s.battery == null ? "—" : Math.round(s.battery);
      const split = this._rangeSplit(s);
      const driving = this._isDriving();
      // #52: the compact card carried the percentages and no cabin
      // reading; the mini carried the reading and no percentages. Each
      // head row was missing the half the other one had.
      const inTemp = NUM(this._st("sensor.interior_temperature"));
      const climateOn = this._climateOn(s.climate);
      const defrost = this._st("switch.defrost");
      const online = this._st("binary_sensor.connected");

      // Header customisation (all opt-in; unset keeps today's layout).
      const hideName = !!this._config.hide_name;
      const battSize = Number(this._config.battery_size) || 0;  // px, 0 = off
      const showParked = !!this._config.show_parked;
      const battBold = this._config.battery_bold !== false;  // default bold

      const drivingWord = this._t("chip.driving", "Driving");
      const parkedWord = this._t("chip.parked", "Parked");
      const chargingWord = this._t("action.charging", "Charging");
      const windowsWord = this._t("label.windows", "Windows");
      const windowsCover = this._st("cover.all_windows");
      const windowsOpen = windowsCover &&
        (windowsCover.state === "open" || windowsCover.state === "opening");
      const winPos = windowsCover && windowsCover.attributes
        ? windowsCover.attributes.current_position : null;
      const winFrac = typeof winPos === "number"
        ? Math.max(0, Math.min(1, winPos / 100)) : 1;

      // Opt-in charging countdown (`charging_countdown: true`): the live power
      // moves up to a status line under the title (as the full card shows it),
      // and the chip below becomes a "ready by + time left" readout that ticks
      // down each minute. Off by default, so an unset card is unchanged.
      const countdown = !!this._config.charging_countdown;
      const chargeComplete = countdown ? this._st("sensor.charge_complete") : null;
      const chargingLine = countdown && s.charging
        ? this._t("status.charging_line", "Charging{power}",
            { power: power != null ? " · " + this._iso(power) : "" })
        : "";
      const readyChip = (() => {
        if (!countdown || !s.charging) return null;
        if (chargeComplete && OK(chargeComplete)) {
          const d = new Date(chargeComplete.state);
          if (!isNaN(d)) {
            // The time goes in isolated (FSI U+2068 ... PDI U+2069): a day
            // period in a right-to-left script, as an Arabic profile writes
            // it on a 12-hour clock (an Arabic browser on the system's
            // format), would pull the separator and the hours left after it
            // into its own run, scrambling the chip.
            const at = "\u2068" + this._clock(d) + "\u2069";
            const mins = Math.max(0, Math.round((d.getTime() - Date.now()) / 60000));
            const left = this._hoursMinutes(mins);
            return this._t("chip.charge_ready", "Ready {at} · {left} left", { at, left });
          }
        }
        return chargingWord;
      })();
      // Tick the "time left" down each minute while a countdown is on screen.
      this._ensureMinuteTick(!!(readyChip && chargeComplete && OK(chargeComplete)));

      const chips = [
        // First, and only while it is true: the compact card falls back to a
        // "Parked" chip when nothing else applies, which on a moving car was the
        // same contradiction as #25 on its bigger siblings.
        driving && `<span class="chip warn">${esc(drivingWord)}</span>`,
        showParked && !driving && `<span class="chip">${esc(parkedWord)}</span>`,
        // Unlocked in the warning colour only when the car says unlocked: an
        // outage (unavailable), no reading (unknown) and the forty seconds of
        // "locking" after a tap all read as an amber Unlocked here.
        s.locked && `<span class="chip ${s.locked.state === "unlocked" ? "warn" : ""}">
            ${esc(s.locked.state === "locked" ? this._t("chip.locked", "Locked")
              : s.locked.state === "unlocked" ? this._t("chip.unlocked", "Unlocked")
              : this._word(s.locked) || this._fmt(s.locked))}</span>`,
        s.charging && `<span class="chip on">${iconFilled("bolt")} ${bdi(countdown ? readyChip : power != null ? power : chargingWord)}</span>`,
        !s.charging && s.conn && s.conn.state === "Plugged in" && `<span class="chip">${esc(this._t("chip.plugged_in", "Plugged in"))}</span>`,
        climateOn && `<span class="chip on">${esc(this._t("chip.climate_on", "Climate on"))}</span>`,
        s.doorsOpen.length > 0 && `<span class="chip warn">${bdi(this._t("chip.n_open", "{count} open", { count: s.doorsOpen.length }))}</span>`,
        // Windows: only while open, the lit fraction shows how far, and a tap
        // opens a small Open / Close menu (blocked while driving like any action).
        windowsOpen && `<button type="button" class="chip lvl" style="--lvl:${winFrac}" data-act="windows_menu" title="${esc(this._t("tooltip.windows_menu", "Open or close the windows"))}">${icon("window")} ${esc(windowsWord)}${typeof winPos === "number" ? ` ${winPos}%` : ""}</button>`,
      ].filter(Boolean).join("");

      // `buttons:` picks them, as on the strip and mini (#87). Unset, it is
      // the six this card has always drawn - including the separate Lock and
      // Unlock, a pair a list does not spell: `lock` in one follows the car,
      // as it does on every card.
      const actions = Array.isArray(this._config.buttons)
        ? this._iconButtons(s, [])
        : [
          this._actBtn("lock", this._t("action.lock", "Lock"), "lock", { on: s.locked && s.locked.state === "locked" }),
          this._actBtn("unlock", this._t("action.unlock", "Unlock"), "unlock"),
          this._actBtn("rapidheat", this._t("action.rapid_heat", "Rapid heat"), "heat", { title: this._t("tooltip.rapid_heat", RAPID_HEAT_HINT), on: this._preset() === "Rapid Warming" }),
          this._actBtn("rapidcool", this._t("action.rapid_cool", "Rapid cool"), "cool", { title: this._t("tooltip.rapid_cool", RAPID_COOL_HINT), on: this._preset() === "Rapid Cooling" }),
          this._actBtn("defrost", this._t("action.defrost", "Defrost"), "defrost", { on: defrost && defrost.state === "on" }),
          this._actBtn("trunk", this._bootWord(), "trunk", { title: this._bootTitle() }),
        ].join("");

      this.shadowRoot.innerHTML = `<style>${BASE_CSS}
        .head { display:flex; align-items:baseline; justify-content:space-between; }
        .title { font-size:13px; font-weight:600; letter-spacing:.02em; display:flex; align-items:center; gap:7px; }
        .dot { width:6px; height:6px; border-radius:50%; background:${ACCENT}; }
        .dot.off { background:${AMBER}; }
        .status { font-size:12px; color: var(--secondary-text-color); margin-top:3px; }
        .status.charging { color:${ON_TEXT}; font-weight:600; }
        .hero { display:flex; align-items:center; gap:14px; margin:8px 0 2px; }
        .hero .n { font-size:44px; }
        .hero .u { font-size:13px; color: var(--secondary-text-color); margin-left:3px; }
        .hero .sub { margin-top:4px; }
        .battpct { color: var(--primary-text-color); margin:-8px 0 2px; }
        .carwrap { flex:1; max-width:300px; margin-left:auto; }
        </style>
        <div class="shell">
          ${this._drivingNotice()}
          <div class="head">
            <div class="title">
              ${hideName ? "" : `<i class="dot ${online && (online.state === "off" || !OK(online)) ? "off" : ""}"></i>${bdi(this._title())}`}
            </div>
            <span class="micro">${bdi([
              battSize ? "" : this._levels(s, batt),
              (battSize || inTemp == null) ? "" : this._t("label.temp_in", "{temp}° in", { temp: Math.round(inTemp) }),
            ].filter(Boolean).join(" · "))}</span>
          </div>
          ${chargingLine ? `<div class="status charging">${esc(chargingLine)}</div>` : ""}
          <div class="hero">
            <div>
              ${battSize ? `<div class="battpct num" style="font-size:${battSize}px;font-weight:${battBold ? 700 : 400}">${bdi(`${batt}%${inTemp == null ? "" : ` · ${Math.round(inTemp)}°`}`)}</div>` : ""}
              <div class="num n ${OK(s.range) ? "" : "unavail"}"><bdi>${range}<span class="u">${esc(UNIT(s.range) || "km")}</span></bdi></div>
              <div class="micro sub">${esc(this._rangeLabel(s))}</div>
              ${split ? `<div class="micro sub">${bdi(split)}</div>` : ""}
            </div>
            <div class="carwrap expandable" role="button" tabindex="0"
                 title="${esc(this._t("tooltip.open_the_full_card", "Open the full card"))}">${this._carBody(s.charging ? "charging" : "")}</div>
          </div>
          <div style="margin:2px 0 10px">${this._bars(s)}</div>
          <div class="chips" style="margin-bottom:12px">${chips || `<span class="chip">${driving ? esc(drivingWord) : esc(parkedWord)}</span>`}</div>
          ${this._chargerPanel()}
          <div class="actions line">${actions}</div>
        </div>`;
      this._wire();
    }
  }

  /* ------------------------------------------------------------- full ---- */

  class GeelyCard extends GeelyCardBase {
    _watched() {
      return ["sensor.battery", "sensor.electric_range", "sensor.charger_connection",
        "sensor.charging_power", "sensor.charge_voltage", "sensor.charge_current",
        "sensor.time_to_full_charge", "sensor.charge_complete",
        "sensor.range_at_full_charge", "sensor.interior_temperature",
        "sensor.exterior_temperature", "sensor.tire_front_left",
        "sensor.tire_front_right", "sensor.tire_rear_left", "sensor.tire_rear_right",
        "sensor.total_mileage", "sensor.trip_meter", "sensor.average_consumption",
        "sensor.efficiency", "sensor.12v_battery", "sensor.days_to_service",
        "sensor.distance_to_service", "sensor.last_updated", "sensor.speed",
        "sensor.fuel_level", "sensor.fuel_range", "sensor.combined_range",
        "sensor.pack_power",
        "lock.doors", "climate.climate", "switch.defrost", "switch.charging",
        "switch.window_ventilation", "switch.scheduled_charging",
        "select.seat_heat_driver", "select.seat_heat_passenger",
        "select.seat_vent_driver", "select.seat_vent_passenger",
        "cover.sunroof", "cover.sunshade", "cover.all_windows", "switch.g_clean",
        "switch.steering_wheel_heat",
        "time.scheduled_charging_start", "time.scheduled_charging_end",
        "binary_sensor.door_driver", "binary_sensor.door_passenger",
        "binary_sensor.door_rear_left", "binary_sensor.door_rear_right",
        "binary_sensor.trunk", "binary_sensor.hood", "binary_sensor.connected",
        "binary_sensor.charger_plug"];
    }

    getCardSize() { return 9; }

    _render() {
      if (!this._prefix || this._lostCar()) return this._missing();
      const s = this._carState();
      const batt = s.battery == null ? "—" : Math.round(s.battery);
      const split = this._rangeSplit(s);
      const driving = this._isDriving();
      const range = OK(s.range) ? Math.round(NUM(s.range)) : "—";
      const climateOn = this._climateOn(s.climate);
      const defrost = this._st("switch.defrost");
      const vent = this._st("switch.window_ventilation");
      const online = this._st("binary_sensor.connected");
      const power = this._st("sensor.charging_power");
      const interior = this._st("sensor.interior_temperature");
      const exterior = this._st("sensor.exterior_temperature");
      const speed = NUM(this._st("sensor.speed"));
      // Home Assistant converts the value when an owner sets this entity to
      // mph; the label has to follow it or the card reads "60 km/h" over a
      // number that is miles (#37).
      const speedUnit = UNIT(this._st("sensor.speed")) || "km/h";

      const tire = (suffix) => {
        const { value, unit } = this._tire(suffix);
        return `${esc(value)}${unit ? `<i>${esc(unit)}</i>` : ""}`;
      };
      // Driving comes from the same composite as the banner and the action lock,
      // not from the raw speed. Keyed on speed, this line said "Parked" on a car
      // whose banner two lines above said Driving and whose buttons were greyed
      // out (#25) - and #21 showed why it happens so often: that owner's speed
      // field read 0 for twenty-five minutes of a drive. The speed is still
      // shown when the car actually reports one.
      const statusLine = s.charging
        ? this._t("status.charging_line", "Charging{power}",
            { power: OK(power) ? " · " + this._iso(this._fmt(power)) : "" })
        : driving
        ? this._t("status.driving_line", "Driving{speed}",
            { speed: speed != null && speed > 0 ? ` · ${this._iso(`${Math.round(speed)} ${speedUnit}`)}` : "" })
        : s.doorsOpen.length ? this._t("status.n_openings_open",
            "{count} opening{plural} open",
            { count: s.doorsOpen.length, plural: s.doorsOpen.length > 1 ? "s" : "" })
        : s.locked && s.locked.state === "locked" ? this._t("status.parked_locked", "Parked · Locked")
        : this._t("chip.parked", "Parked");

      this.shadowRoot.innerHTML = `<style>${BASE_CSS}
        .head { display:flex; align-items:baseline; justify-content:space-between; }
        .title { font-size:14px; font-weight:600; letter-spacing:.02em; display:flex; align-items:center; gap:8px; }
        .dot { width:6px; height:6px; border-radius:50%; background:${ACCENT}; }
        .dot.off { background:${AMBER}; }
        .status { font-size:12px; color: var(--secondary-text-color); margin-top:3px; }
        .status.charging { color:${ON_TEXT}; }
        .hero { display:flex; align-items:flex-end; gap:16px; margin:14px 0 6px; }
        .hero .n { font-size:62px; }
        .hero .u { font-size:15px; color: var(--secondary-text-color); margin-left:4px; }
        .hero .side { margin-left:auto; text-align:right; }
        .hero .side .num { font-size:26px; }
        .hero .side .u2 { font-size:11px; color: var(--secondary-text-color); }
        .carwrap { margin:10px auto 0; max-width:470px; }
        .actions { display:grid; grid-template-columns:repeat(4, 1fr); }
        .grid { display:grid; grid-template-columns:1fr 1fr; gap:2px 26px; }
        .row { display:flex; justify-content:space-between; align-items:baseline; gap:8px;
               font-size:12.5px; padding:5px 0; color: var(--secondary-text-color); }
        .row span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        .row b { font-weight:500; color: var(--primary-text-color);
                 font-variant-numeric: tabular-nums; white-space:nowrap; }
        /* Two columns stop fitting here: measured, the first label and
         * value start ellipsising at 380px and a second pair follows by 340px
         * (#47). One column at full width clips nothing at any width tested,
         * so the pair stacks instead of being shortened. */
        @container (max-width: 380px) {
          .grid { grid-template-columns:minmax(0,1fr); }
          .row b { overflow:hidden; text-overflow:ellipsis; }
        }
        /* Wider, a grid whose readings do not fit two to a row (_fitActions). */
        .grid.single { grid-template-columns:minmax(0,1fr); }
        .grid.single .row b { overflow:hidden; text-overflow:ellipsis; }
        .row.accent b { color:${ON_TEXT}; }
        .row.warn b { color:${WARN_TEXT}; }
        .tires { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; text-align:center; }
        .tires .t { border:1px solid var(--divider-color, rgba(120,130,140,.2));
                    border-radius:12px; padding:8px 4px 6px; }
        .tires .t b { font-size:15px; font-weight:400; font-variant-numeric:tabular-nums; }
        .tires .t i { font-style:normal; font-size:9px; color:var(--secondary-text-color); margin-left:2px; }
        .tires .t .micro { margin-top:3px; font-size:8.5px; justify-content:center; }
        .sec { margin-top:2px; }
        .footer { display:flex; justify-content:space-between; margin-top:10px; }
        .footer .micro { letter-spacing:.1em; }
        </style>
        <div class="shell">
          ${this._drivingNotice()}
          <div class="head">
            <div>
              <div class="title">
                ${this._config.hide_name ? "" : `<i class="dot ${online && (online.state === "off" || !OK(online)) ? "off" : ""}"></i>${bdi(this._title())}`}
              </div>
              <div class="status ${s.charging ? "charging" : ""}">${bdi(statusLine)}</div>
            </div>
            <span class="micro">${bdi(this._levels(s, batt))}</span>
          </div>

          <div class="hero">
            <div>
              <div class="num n ${OK(s.range) ? "" : "unavail"}"><bdi>${range}<span class="u">${esc(UNIT(s.range) || "km")}</span></bdi></div>
              <div class="micro" style="margin-top:5px">${esc(this._rangeLabel(s))}</div>
              ${split ? `<div class="micro" style="margin-top:3px">${bdi(split)}</div>` : ""}
            </div>
            <div class="side">
              ${OK(interior) ? `<div class="num">${bdi(`${Math.round(NUM(interior))}°`)}</div>
                <div class="u2">${esc(this._t("label.inside", "inside"))}${OK(exterior) ? ` · ${esc(this._t("label.temp_out", "{temp}° out", { temp: Math.round(NUM(exterior)) }))}` : ""}</div>` : ""}
            </div>
          </div>
          ${this._bars(s)}

          <div class="carwrap">${this._carBody(s.charging ? "charging" : "")}</div>

          <div class="actions" style="margin-top:8px">
            ${this._actionRow(s, climateOn, defrost, vent)}
          </div>
          ${this._navRow()}
          ${this._climatePanel()}

          <hr class="hairline">
          ${this._chargingSection(s)}

          <hr class="hairline">
          <p class="micro">${icon("tire")} ${esc(this._t("section.tires", "Tires"))}</p>
          <div class="tires" style="margin-top:8px">
            <div class="t"><b>${tire("front_left")}</b><div class="micro">FL</div></div>
            <div class="t"><b>${tire("front_right")}</b><div class="micro">FR</div></div>
            <div class="t"><b>${tire("rear_left")}</b><div class="micro">RL</div></div>
            <div class="t"><b>${tire("rear_right")}</b><div class="micro">RR</div></div>
          </div>

          <hr class="hairline">
          ${this._tripSection()}
        </div>`;
      this._wire();
    }
  }

  // As a module there is no document.currentScript, and import.meta is a
  // syntax error in the classic-script fallback - so find this file's own
  // tag in the DOM. The version is what tells a screenshot which build ran.
  const SRC = (() => {
    const src = (document.currentScript && document.currentScript.src) || "";
    if (src) return src;
    const tag = [...document.querySelectorAll('script[src*="geely-card.js"]')].pop();
    return (tag && tag.src) || "";
  })();
  const VERSION = (() => {
    const m = /[?&]v=([^&]+)/.exec(SRC);
    if (!m) return "?";
    // A resource URL written by hand can carry a malformed escape, and a throw
    // here stops the whole file before any card is defined.
    try { return decodeURIComponent(m[1]); } catch (e) { return m[1]; }
  })();

  const T0 = Date.now();
  const STATUS = {
    version: VERSION, swaps: 0, losses: 0, defineError: "", firstDefine: null,
    lastLossAt: null, lastFixAt: null,
    line() {
      const missing = CARD_TAGS.filter((n) => !window.customElements.get(n));
      const ms = (t) => (t === null ? "?" : `${t}ms`);
      return [
        `v${this.version}`,
        "script ran",
        missing.length ? `MISSING: ${missing.join(", ")}` : `all ${CARD_TAGS.length} cards OK`,
        `first define ${this.firstDefine === false ? "FAILED" : ms(this.firstDefine)}`,
        this.losses ? `lost x${this.losses} (last at ${ms(this.lastLossAt)})` : "never lost",
        this.swaps ? `registry swapped x${this.swaps}` : "no registry swap",
        this.lastFixAt !== null ? `restored at ${ms(this.lastFixAt)}` : null,
        this.defineError ? `define error: ${this.defineError}` : null,
      ].filter(Boolean).join(" · ");
    },
  };

  // This file is delivered both as a Lovelace resource (module) and as an
  // extra script, so it can execute twice in one page. The guard handles the
  // common case; the try absorbs anything the platform throws anyway, because
  // a failed re-define must never abort the run before customCards is filled.
  const defineOnce = (tag, cls) => {
    try {
      if (!customElements.get(tag)) customElements.define(tag, cls);
    } catch (err) {
      STATUS.defineError = String(err && err.message || err).slice(0, 80);
      console.warn(`geely-card: define(${tag}) skipped:`, err);
    }
  };
  /* ---------------------------------------------------------- strip ----- */

  class GeelyCardStrip extends GeelyCardBase {
    _watched() {
      return ["sensor.battery", "sensor.electric_range", "sensor.charging_power",
        "sensor.charger_connection", "switch.charging", "switch.defrost",
        "lock.doors", "climate.climate", "binary_sensor.connected",
        "binary_sensor.door_driver", "binary_sensor.door_passenger",
        "binary_sensor.door_rear_left", "binary_sensor.door_rear_right",
        "binary_sensor.trunk", "binary_sensor.hood"];
    }

    getCardSize() { return 2; }

    static getGridOptions() {
      return { columns: 12, rows: 2, min_columns: 6, min_rows: 1 };
    }

    _render() {
      if (!this._prefix || this._lostCar()) return this._missing();
      const s = this._carState();
      const range = OK(s.range) ? Math.round(NUM(s.range)) : "—";
      const batt = s.battery == null ? "—" : Math.round(s.battery);
      const split = this._rangeSplit(s);
      const power = this._powerShort(this._st("sensor.charging_power"));
      const online = this._st("binary_sensor.connected");
      // Driving outranks everything else on this line. These two cards are one
      // row tall by design, so the banner the larger cards show would double
      // their height: the status line carries the same message instead, and the
      // buttons beside it are greyed out either way.
      const driving = this._isDriving();
      const statusLine = driving
        ? this._t("status.driving_locked", "Driving · actions locked")
        : s.charging
        ? this._t("status.charging_line", "Charging{power}",
            { power: power != null ? " · " + this._iso(power) : "" })
        : s.doorsOpen.length ? this._t("chip.n_open", "{count} open", { count: s.doorsOpen.length })
        : this._lockLine(s);

      this.shadowRoot.innerHTML = `<style>${BASE_CSS}
        .shell { padding: 12px 16px 10px; }
        .rowline { display:flex; align-items:center; gap:14px; }
        .left { flex:1; min-width:0; }
        .topline { display:flex; align-items:baseline; gap:8px; min-width:0; }
        .dot { width:5px; height:5px; border-radius:50%; background:${ACCENT};
               flex:none; align-self:center; }
        .dot.off { background:${AMBER}; }
        .rng { font-size:24px; white-space:nowrap; }
        .rng .u { font-size:11px; color: var(--secondary-text-color); margin-left:2px; }
        .pct { font-size:12px; color: var(--secondary-text-color);
               font-variant-numeric: tabular-nums; white-space:nowrap; }
        .status { font-size:11px; color: var(--secondary-text-color); margin-top:1px;
                  overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        /* Cut short at the line's own end, not at the page's. */
        .status > bdi { display:block; width:fit-content; max-width:100%;
                        overflow:hidden; text-overflow:ellipsis; }
        .status.charging { color:${ON_TEXT}; }
        .status.warn { color:${WARN_TEXT}; }
        .actions { display:flex; gap:6px; flex:none; }
        .act { width:44px; padding:8px 0 7px; border-radius:12px; }
        .act span { display:none; }
        .act svg { width:19px; height:19px; }
        .bar { margin-top:9px; }
        /* A line too narrow for the range and the buttons (_fitActions), in
         * three steps, each taken only when the one before is not enough.
         * Snug: the range line keeps its width - the status line under it
         * is left out of that width, as it ends in an ellipsis anyway - and
         * the buttons narrow to make room, down to 24px, the least size WCAG
         * 2.2 asks of a target. Tight: the percentages leave the line, whole
         * rather than cut to a digit, and the buttons take back the room; the
         * bars under the line still show the levels. The percentages keep
         * their place in the line's height and in the accessibility tree:
         * no width, their text clipped, and their gap taken back.
         * Tighter: the buttons stay at 24px and the range gives way. */
        .rowline.snug, .rowline.tight, .rowline.tighter { gap:10px; }
        .rowline.snug .actions, .rowline.tight .actions,
        .rowline.tighter .actions { gap:4px; }
        .rowline.snug .left, .rowline.tight .left { flex:1 0 auto; }
        .rowline.snug .status, .rowline.tight .status { width:0; min-width:100%; }
        .rowline.snug .actions, .rowline.tight .actions { flex:0 1 auto; min-width:0; }
        .rowline.snug .act, .rowline.tight .act { min-width:24px; }
        .rowline.tighter .act { width:24px; }
        .rowline.tight .pct, .rowline.tighter .pct { width:0; min-width:0;
          overflow:hidden; margin-inline-start:-8px; }
        </style>
        <div class="shell">
          <div class="rowline">
            <div class="left">
              <div class="topline">
                <i class="dot ${online && (online.state === "off" || !OK(online)) ? "off" : ""}"></i>
                <span class="num rng ${OK(s.range) ? "" : "unavail"}"><bdi>${range}<span class="u">${esc(UNIT(s.range) || "km")}</span></bdi></span>
                <span class="pct">${bdi(this._levels(s, batt))}</span>
              </div>
              <div class="status ${driving ? "warn" : s.charging ? "charging" : s.doorsOpen.length ? "warn" : ""}">${bdi(statusLine)}</div>
            </div>
            <div class="actions">
              ${this._iconButtons(s, ["lock", "heat", "cool", "trunk", "find"])}
            </div>
          </div>
          ${this._bars(s)}
        </div>`;
      this._wire();
    }

    /* The strip's one line holds the range line and, beside it, the buttons
     * at 44px each. On a card too narrow for both - measured in Chromium with
     * Arial and the default five - the range line ran under the first
     * buttons at 376px and below, so on a 360px phone, the status line went
     * from view at 292px, and from 275px down the last button was cut off at
     * the card's edge. A hybrid's longer percentages wrapped first, the card
     * growing a line at a time - in Italian from 486px - and an unavailable
     * range, a dash, wrapped too. Neither wraps now: a line that does not fit
     * takes the steps in the CSS above, and stays one row, so the card keeps
     * its height. The strip's buttons carry no labels, so this line is the
     * only row it fits; it is measured when the other cards' rows are. */
    _fitActions() {
      const line = this.shadowRoot.querySelector(".rowline");
      const top = line && line.querySelector(".topline");
      if (!top) return;
      const over = (el) => el.scrollWidth > el.clientWidth + 1;
      this._fitRow(line, () => over(top) || over(line), ["snug", "tight", "tighter"]);
    }
  }

  /* ----------------------------------------------------------- mini ----- */

  class GeelyCardMini extends GeelyCardBase {
    _watched() {
      // Everything _carState() reads has to be here: the render is skipped
      // when the signature is unchanged, so an entity that is drawn but not
      // watched freezes on screen - the door count and the charging label
      // both did.
      return ["sensor.battery", "sensor.electric_range",
        "sensor.interior_temperature", "sensor.charging_power",
        "sensor.charger_connection", "switch.charging", "switch.defrost",
        "lock.doors", "climate.climate", "binary_sensor.connected",
        "binary_sensor.door_driver", "binary_sensor.door_passenger",
        "binary_sensor.door_rear_left", "binary_sensor.door_rear_right",
        "binary_sensor.trunk", "binary_sensor.hood"];
    }

    getCardSize() { return 3; }

    static getGridOptions() {
      return { columns: 6, rows: 3, min_columns: 4, min_rows: 3 };
    }

    _render() {
      if (!this._prefix || this._lostCar()) return this._missing();
      const s = this._carState();
      const range = OK(s.range) ? Math.round(NUM(s.range)) : "—";
      const temp = NUM(this._st("sensor.interior_temperature"));
      const power = this._powerShort(this._st("sensor.charging_power"));
      const preset = this._preset();
      const online = this._st("binary_sensor.connected");
      // Driving outranks everything else on this line. These two cards are one
      // row tall by design, so the banner the larger cards show would double
      // their height: the status line carries the same message instead, and the
      // buttons beside it are greyed out either way.
      const driving = this._isDriving();
      const statusLine = driving
        ? this._t("status.driving_locked", "Driving · actions locked")
        : s.charging
        ? this._t("status.charging_line", "Charging{power}",
            { power: power != null ? " · " + this._iso(power) : "" })
        : s.doorsOpen.length ? this._t("chip.n_open", "{count} open", { count: s.doorsOpen.length })
        : this._lockLine(s);

      this.shadowRoot.innerHTML = `<style>${BASE_CSS}
        .shell { padding: 14px 16px 12px; }
        .head { display:flex; align-items:center; justify-content:space-between; gap:10px; }
        .title { font-size:12px; font-weight:600; letter-spacing:.02em;
                 display:flex; align-items:center; gap:6px; min-width:0; flex:1; }
        .title em { font-style:normal; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        .dot { width:5px; height:5px; border-radius:50%; background:${ACCENT}; flex:none; }
        .dot.off { background:${AMBER}; }
        /* In the climate stepper's frame, which has buttons to keep its words
         * off the edge. */
        .temp { font-size:12px; color: var(--secondary-text-color); flex:none;
                font-variant-numeric: tabular-nums; padding:2px 8px; }
        .mid { margin:8px 0 2px; }
        .mid .n { font-size:34px; }
        .mid .u { font-size:12px; color: var(--secondary-text-color); margin-left:2px; }
        .status { font-size:11px; color: var(--secondary-text-color); margin-top:1px; }
        .status.charging { color:${ON_TEXT}; }
        .status.warn { color:${WARN_TEXT}; }
        .actions { display:flex; gap:6px; margin-top:10px; }
        .act { flex:1; padding:8px 0 7px; border-radius:12px; }
        .act span { display:none; }
        .act svg { width:19px; height:19px; }
        </style>
        <div class="shell">
          <div class="head">
            <div class="title">
              <i class="dot ${online && (online.state === "off" || !OK(online)) ? "off" : ""}"></i>
              <em dir="auto">${this._config.hide_name ? "" : esc(this._title())}</em>
            </div>
            <span class="temp">${bdi([
              s.battery == null ? "" : Math.round(s.battery) + "%",
              temp == null ? "" : this._t("label.temp_in", "{temp}° in", { temp: Math.round(temp) }),
            ].filter(Boolean).join(" · "))}</span>
          </div>
          <div class="mid">
            <bdi><span class="num n ${OK(s.range) ? "" : "unavail"}">${range}</span><span class="u">${esc(UNIT(s.range) || "km")}</span></bdi>
            <div class="status ${driving ? "warn" : s.charging ? "charging" : s.doorsOpen.length ? "warn" : ""}">${bdi(statusLine)}</div>
          </div>
          <div class="actions">
            ${this._iconButtons(s, ["lock", "heat", "cool"])}
          </div>
        </div>`;
      this._wire();
    }
  }

  /* ------------------------------------------------------------ top ----- */

  class GeelyCardTop extends GeelyCardBase {
    _watched() {
      return ["sensor.battery", "sensor.electric_range", "sensor.charger_connection",
        "sensor.charging_power", "sensor.time_to_full_charge", "sensor.charge_complete",
        "sensor.range_at_full_charge", "sensor.interior_temperature",
        "sensor.exterior_temperature", "sensor.tire_front_left",
        "sensor.tire_front_right", "sensor.tire_rear_left", "sensor.tire_rear_right",
        "sensor.total_mileage", "sensor.trip_meter", "sensor.average_consumption",
        "sensor.efficiency", "sensor.12v_battery", "sensor.days_to_service",
        "sensor.distance_to_service", "sensor.last_updated", "sensor.speed",
        "sensor.fuel_level", "sensor.fuel_range", "sensor.combined_range",
        "sensor.pack_power", "lock.doors", "climate.climate", "switch.defrost",
        "switch.charging", "switch.window_ventilation", "switch.scheduled_charging",
        "select.seat_heat_driver", "select.seat_heat_passenger",
        "select.seat_vent_driver", "select.seat_vent_passenger",
        "time.scheduled_charging_start", "time.scheduled_charging_end",
        "cover.sunroof", "cover.sunshade", "switch.g_clean", "switch.steering_wheel_heat",
        "binary_sensor.door_driver", "binary_sensor.door_passenger",
        "binary_sensor.door_rear_left", "binary_sensor.door_rear_right",
        "binary_sensor.trunk", "binary_sensor.hood", "binary_sensor.connected",
        "cover.all_windows", "binary_sensor.charger_plug",
        "binary_sensor.plugged_in_reported"];
    }

    getCardSize() { return 10; }

    /* How each tire reads against the thresholds, in kPa whatever unit Home
     * Assistant shows: "low" under tire_low (190 by default), "flat" under
     * tire_flat (100), and a threshold of 0 turns that alarm off. A sensor
     * with no reading - unknown, unavailable or 0 - is never a puncture. It is
     * "na" only while another tire does report, since then that one corner
     * has lost its sensor. A car that reports no tire at all, such as an E2,
     * stays plain. The integration's tire sensors carry the reading in kPa as
     * an attribute, which no display unit can relabel; the unit is the
     * fallback for a sensor without it. */
    _tireStates() {
      const corners = { fl: "front_left", fr: "front_right", rl: "rear_left", rr: "rear_right" };
      const limit = (v, dflt) => {
        const n = v === undefined || v === null || v === "" ? NaN : Number(v);
        return isFinite(n) ? n : dflt;
      };
      const low = limit(this._config.tire_low, 190);
      const flat = limit(this._config.tire_flat, 100);
      const kpa = {};
      for (const k in corners) {
        const st = this._st(`sensor.tire_${corners[k]}`);
        const n = NUM(st);
        const attr = st && st.attributes ? Number(st.attributes.kPa) : NaN;
        const unit = String(UNIT(st) || "kPa").toLowerCase();
        kpa[k] = !OK(st) || n == null ? null
          : st.attributes && st.attributes.kPa != null && isFinite(attr) ? attr
          : unit === "bar" ? n * 100 : unit === "psi" ? n * 6.894757 : unit === "kpa" ? n : NaN;
      }
      const reading = Object.keys(kpa).some((k) => kpa[k] != null && kpa[k] > 0);
      const out = {};
      for (const k in kpa) {
        const v = kpa[k];
        out[k] = v == null || v === 0 ? (reading ? "na" : "")
          : isNaN(v) || v < 0 ? "" : v < flat ? "flat" : v < low ? "low" : "";
      }
      return out;
    }

    /* Plugged in without a charge flowing: the cable shows, without its glow.
     * The car's own cable flag counts too: on an E2 whose wallbox a relay
     * switches off, the connection reads unplugged with the cable in (#129). */
    _plugged(s) {
      if (s.charging) return true;
      const on = (id) => { const st = this._st(id); return !!st && st.state === "on"; };
      if (on("binary_sensor.charger_plug") || on("binary_sensor.plugged_in_reported")) return true;
      return !!(s.conn && s.conn.state === "Plugged in");
    }

    /* Warm or cool light in the cabin while the climate runs. A rapid preset
     * says which. Otherwise the target is compared with the cabin, and with
     * either one unknown, or the cabin within a degree of the target, the
     * glass shows no tint rather than flipping as the cabin crosses it. */
    _cabinTint(s) {
      if (!this._climateOn(s.climate)) return "";
      const preset = this._preset();
      if (preset === "Rapid Cooling") return "cool";
      if (preset === "Rapid Warming") return "heat";
      const target = Number(s.climate.attributes && s.climate.attributes.temperature);
      const inside = NUM(this._st("sensor.interior_temperature"));
      if (!isFinite(target) || inside == null || Math.abs(target - inside) < 1) return "";
      return target < inside ? "cool" : "heat";
    }

    /* The drawing's state as classes on its root. A change between two
     * renders is applied a frame after the drawing appears, so the doors,
     * hood, tailgate, roof and mirrors move instead of jumping. The mirrors
     * fold on a parked, locked car: one that locks itself at speed keeps them
     * out while it drives. */
    _topClasses(s, d, driving, locked) {
      const c = [];
      ["fl", "fr", "rl", "rr"].forEach((k) => { if (d.doors[k] === true) c.push("d-" + k); });
      if (d.hood === true) c.push("hood");
      if (d.trunk === true) c.push("trunk");
      if (d.sunroof === true) c.push("sun");
      if (driving) c.push("lights", "moving");
      if (locked && !driving) c.push("locked");
      if (s.charging) c.push("charging");
      else if (this._plugged(s)) c.push("plugged");
      const tint = this._cabinTint(s);
      if (tint) c.push("cl-" + tint);
      if (this._config.animations === false) c.push("noanim");
      return c.join(" ");
    }

    /* A moment rather than a state - the indicators flashing on a lock or an
     * unlock, the lamps coming on, the ripple of Find - played once on the
     * drawing that is showing. */
    _oneShot(svg, name, ms) {
      svg.classList.remove(name);
      void svg.getBoundingClientRect();
      svg.classList.add(name);
      setTimeout(() => svg.classList.remove(name), ms);
    }

    _onFind() {
      const svg = this.shadowRoot && this.shadowRoot.querySelector(".cartop");
      if (svg) this._oneShot(svg, "find", 2200);
    }

    _render() {
      if (!this._prefix || this._lostCar()) return this._missing();
      const s = this._carState();
      const batt = s.battery == null ? "—" : Math.round(s.battery);
      const split = this._rangeSplit(s);
      const driving = this._isDriving();
      const range = OK(s.range) ? Math.round(NUM(s.range)) : "—";
      const climateOn = this._climateOn(s.climate);
      const defrost = this._st("switch.defrost");
      const vent = this._st("switch.window_ventilation");
      const online = this._st("binary_sensor.connected");
      const power = this._st("sensor.charging_power");
      const interior = this._st("sensor.interior_temperature");
      const exterior = this._st("sensor.exterior_temperature");
      const speed = NUM(this._st("sensor.speed"));
      // Home Assistant converts the value when an owner sets this entity to
      // mph; the label has to follow it or the card reads "60 km/h" over a
      // number that is miles (#37).
      const speedUnit = UNIT(this._st("sensor.speed")) || "km/h";

      // Unavailable or unknown is "—", not Closed: in an outage every door,
      // the hood and the trunk read Closed, and a sunroof whose status the car
      // marks invalid - the cover then stays unknown - blinked amber as Open.
      const isOpen = (suffix) => {
        const st = this._st(`binary_sensor.${suffix}`);
        return st && OK(st) ? st.state === "on" : null;
      };
      const sunroofSt = this._st("cover.sunroof");
      const tire = (suffix) => this._tire(suffix);
      const tireState = this._tireStates();
      const flats = ["fl", "fr", "rl", "rr"].filter((k) => tireState[k] === "flat").length;
      const lows = ["fl", "fr", "rl", "rr"].filter((k) => tireState[k] === "low").length;
      // Driving comes from the same composite as the banner and the action lock,
      // not from the raw speed. Keyed on speed, this line said "Parked" on a car
      // whose banner two lines above said Driving and whose buttons were greyed
      // out (#25) - and #21 showed why it happens so often: that owner's speed
      // field read 0 for twenty-five minutes of a drive. The speed is still
      // shown when the car actually reports one.
      // A puncture outranks everything, charging included. A low tire waits
      // behind the states a driver acts on first.
      const statusLine = flats ? this._t("status.tire_flat", "Puncture · check tire")
        : s.charging
        ? this._t("status.charging_line", "Charging{power}",
            { power: OK(power) ? " · " + this._iso(this._fmt(power)) : "" })
        : driving
        ? this._t("status.driving_line", "Driving{speed}",
            { speed: speed != null && speed > 0 ? ` · ${this._iso(`${Math.round(speed)} ${speedUnit}`)}` : "" })
        : s.doorsOpen.length ? this._t("status.n_openings_open",
            "{count} opening{plural} open",
            { count: s.doorsOpen.length, plural: s.doorsOpen.length > 1 ? "s" : "" })
        : lows ? this._t("status.tire_low", "Tire pressure low")
        : s.locked && s.locked.state === "locked" ? this._t("status.parked_locked", "Parked · Locked")
        : this._t("chip.parked", "Parked");
      const statusCls = flats ? "danger" : s.charging ? "charging"
        : !driving && !s.doorsOpen.length && lows ? "warn" : "";
      // The driver sits left in LHD markets and right in RHD ones; the rear
      // door sensors are side-named already and never swap.
      const rhd = this._isRHD();
      // The tires never swap either. Their fields are worded driver and
      // passenger like the front doors', and this view mirrored all four on
      // that reasoning - but the front pair names sides: on a
      // right-hand-drive EX5 the soft tire was front right on the car's own
      // screen and in tire_front_right, and this view drew it front left
      // while the full card, which never mirrored, had it right (#122). The
      // rear pair read alike that day, so nothing was seen for it; it stays
      // where its entities' names put it, as on the full card.
      // The windows by the doors' words (cover.all_windows' open_windows), so
      // the front pair swaps on a right-hand-drive car exactly as the doors do.
      // A car or an older integration without the attribute opens none.
      const wins = this._st("cover.all_windows");
      const openWins = wins && OK(wins) && wins.attributes && Array.isArray(wins.attributes.open_windows)
        ? wins.attributes.open_windows : [];
      const winOpen = (role) => openWins.indexOf(role) >= 0;
      const d = {
        tires: { fl: tire("front_left"), fr: tire("front_right"),
                 rl: tire("rear_left"), rr: tire("rear_right") },
        tireState,
        rhd,
        windows: { fl: winOpen(rhd ? "passenger" : "driver"), fr: winOpen(rhd ? "driver" : "passenger"),
                   rl: winOpen("rear_left"), rr: winOpen("rear_right") },
        doors: { fl: isOpen(rhd ? "door_passenger" : "door_driver"),
                 fr: isOpen(rhd ? "door_driver" : "door_passenger"),
                 rl: isOpen("door_rear_left"), rr: isOpen("door_rear_right") },
        hood: isOpen("hood"),
        trunk: isOpen("trunk"),
        bootWord: this._bootWord(true),
        sunroof: sunroofSt && OK(sunroofSt)
          ? sunroofSt.state === "open" || sunroofSt.state === "opening" : null,
        words: {
          hood: this._caps(this._t("label.hood", "Hood")),
          sunroof: this._caps(this._t("label.sunroof", "Sunroof")),
          open: this._t("topview.open", "Open"),
          closed: this._t("topview.closed", "Closed"),
          unknown: this._t("topview.unknown", "—"),
          tireLow: this._t("topview.tire_low", "LOW"),
          tireFlat: this._t("topview.tire_flat", "FLAT"),
        },
      };
      // The previous render, for this car only: a card pointed at another
      // car starts from that car's drawing, not from a move between the two.
      const prev = this._topPrev && this._topPrev.prefix === this._prefix ? this._topPrev : null;
      // An unread lock - unavailable in an outage, unknown at a restart - is
      // neither locked nor unlocked: the mirrors stay as last read, and only
      // a change between two read states flashes the indicators.
      const lockSt = s.locked;
      const lockNow = lockSt && (lockSt.state === "locked" || lockSt.state === "unlocked")
        ? lockSt.state === "locked" : null;
      const lastLock = prev ? prev.lastLock : null;
      const topCls = this._topClasses(s, d, driving, lockNow != null ? lockNow : lastLock === true);

      this.shadowRoot.innerHTML = `<style>${BASE_CSS}
        .head { display:flex; align-items:baseline; justify-content:space-between; }
        .title { font-size:14px; font-weight:600; letter-spacing:.02em; display:flex; align-items:center; gap:8px; }
        .dot { width:6px; height:6px; border-radius:50%; background:${ACCENT}; }
        .dot.off { background:${AMBER}; }
        .status { font-size:12px; color: var(--secondary-text-color); margin-top:3px; }
        .status.charging { color:${ON_TEXT}; }
        .status.warn { color:${WARN_TEXT}; }
        .status.danger { color:${BAD_TEXT}; }
        .hero { display:flex; align-items:flex-end; gap:16px; margin:12px 0 6px; }
        .hero .n { font-size:46px; }
        .hero .u { font-size:14px; color: var(--secondary-text-color); margin-left:4px; }
        .hero .side { margin-left:auto; text-align:right; }
        .hero .side .num { font-size:24px; }
        .hero .side .u2 { font-size:11px; color: var(--secondary-text-color); }
        .carwrap { margin:12px auto 0; max-width:250px; }
        .actions { display:grid; grid-template-columns:repeat(4, 1fr); margin-top:10px; }
        .grid { display:grid; grid-template-columns:1fr 1fr; gap:2px 26px; }
        .row { display:flex; justify-content:space-between; align-items:baseline; gap:8px;
               font-size:12.5px; padding:5px 0; color: var(--secondary-text-color); }
        .row span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        .row b { font-weight:500; color: var(--primary-text-color);
                 font-variant-numeric: tabular-nums; white-space:nowrap; }
        /* Two columns stop fitting here: measured, the first label and
         * value start ellipsising at 380px and a second pair follows by 340px
         * (#47). One column at full width clips nothing at any width tested,
         * so the pair stacks instead of being shortened. */
        @container (max-width: 380px) {
          .grid { grid-template-columns:minmax(0,1fr); }
          .row b { overflow:hidden; text-overflow:ellipsis; }
        }
        /* Wider, a grid whose readings do not fit two to a row (_fitActions). */
        .grid.single { grid-template-columns:minmax(0,1fr); }
        .grid.single .row b { overflow:hidden; text-overflow:ellipsis; }
        .row.accent b { color:${ON_TEXT}; }
        .row.warn b { color:${WARN_TEXT}; }
        .sec { margin-top:2px; }
        .footer { display:flex; justify-content:space-between; margin-top:10px; }
        .footer .micro { letter-spacing:.1em; }
        ${/* WebKit sets the letters of a spaced word of a drawing one by one,
           * from the left: a Hebrew one came out mirrored. A theme can space
           * the page's, and so the words that have no spacing of their own. */
          this._fromRight() ? ".cartop text { letter-spacing:0; }" : ""}
        </style>
        <div class="shell">
          ${this._drivingNotice()}
          <div class="head">
            <div>
              <div class="title">
                ${this._config.hide_name ? "" : `<i class="dot ${online && (online.state === "off" || !OK(online)) ? "off" : ""}"></i>${bdi(this._title())}`}
              </div>
              <div class="status ${statusCls}">${bdi(statusLine)}</div>
            </div>
            <span class="micro">${bdi(this._levels(s, batt))}</span>
          </div>

          <div class="hero">
            <div>
              <div class="num n ${OK(s.range) ? "" : "unavail"}"><bdi>${range}<span class="u">${esc(UNIT(s.range) || "km")}</span></bdi></div>
              <div class="micro" style="margin-top:5px">${esc(this._rangeLabel(s))}</div>
              ${split ? `<div class="micro" style="margin-top:3px">${bdi(split)}</div>` : ""}
            </div>
            <div class="side">
              ${OK(interior) ? `<div class="num">${bdi(`${Math.round(NUM(interior))}°`)}</div>
                <div class="u2">${esc(this._t("label.inside", "inside"))}${OK(exterior) ? ` · ${esc(this._t("label.temp_out", "{temp}° out", { temp: Math.round(NUM(exterior)) }))}` : ""}</div>` : ""}
            </div>
          </div>
          ${this._bars(s)}

          <div class="actions">
            ${this._actionRow(s, climateOn, defrost, vent)}
          </div>

          <div class="carwrap">${CAR_TOP_SVG(prev ? prev.cls : topCls, d)}</div>
          ${this._navRow()}
          ${this._climatePanel()}

          <hr class="hairline">
          ${this._chargingSection(s)}

          <hr class="hairline">
          ${this._tripSection()}
        </div>`;
      this._wire();
      // The drawing appears as it was, then takes the new state a frame
      // later, so what changed moves. The first render shows the state as it
      // is, and plays no moment.
      // The switch is skipped only when a newer render has replaced this
      // drawing. A card that Home Assistant has taken off the page while a
      // condition hides it still gets its new state, or it would come back
      // drawing the old one.
      const svg = this.shadowRoot.querySelector(".cartop");
      const shots = [];
      if (prev && lockNow != null && lastLock != null && lockNow !== lastLock) shots.push(["flash", 1500]);
      if (prev && !prev.lights && driving) shots.push(["power", 900]);
      this._topPrev = { prefix: this._prefix, cls: topCls,
        lastLock: lockNow != null ? lockNow : lastLock, lights: driving };
      if (svg && prev && (prev.cls !== topCls || shots.length)) {
        requestAnimationFrame(() => requestAnimationFrame(() => {
          if (svg !== this.shadowRoot.querySelector(".cartop")) return;
          svg.setAttribute("class", `cartop ${topCls}`);
          shots.forEach(([name, ms]) => this._oneShot(svg, name, ms));
        }));
      }
    }
  }

  /* ------------------------------------------------------------- 3D ----- */

  /* The car in 3D is drawn by a file of its own, geely-card-3d.js: a model of
   * the car, a WebGL view and their words, more than half as much again as
   * this file. Nobody pays for it who does not use it: it is asked for the
   * first time that card is about to be seen, and until then all there is of
   * it is this block. It comes from beside this file and with the same
   * version, so that the two match, and hands over a function that makes the
   * card's class out of what the two share. */
  let Car3D = null;                      // the class, once its file has run
  let car3DFile = null;                  // the file on its way
  // Whether this browser can draw it, as far as is known: a context is not
  // asked for here, as the first one of a page can take it a while. Asked
  // when a card is put up, not as this file runs: the first mention of
  // WebGL's interface has the browser build it, which is most of a
  // millisecond for a page that has no use for it.
  let drawsCar3D = true;
  const canDraw = () => drawsCar3D
    && !!(window.WebGLRenderingContext && window.IntersectionObserver && window.ResizeObserver);
  window.addEventListener("geely-car-3d", (ev) => {
    if (Car3D || typeof ev.detail !== "function") return;
    Car3D = ev.detail({ GeelyCardTop, BASE_CSS, NOT_SENT, CONFIRM_GAP_MS, STR, ICONS,
      ACCENT, AMBER, ON_TEXT, WARN_TEXT, BAD_TEXT, NUM, OK, UNIT, esc, icon });
  });
  /* A script that lies beside this one, asked for with the same version, so
   * that the two match. `ran` says whether it did what it is there for. */
  const loadBeside = (name, ran) => new Promise((done, fail) => {
    const at = new URL(SRC || "/geely_connect/geely-card.js", location.href);
    const tag = document.createElement("script");
    tag.src = new URL(`${name}${at.search}`, at).href;
    tag.onload = () => (ran() ? done() : fail(new Error(`${tag.src} did not run`)));
    tag.onerror = () => fail(new Error(`${tag.src} could not be loaded`));
    document.head.appendChild(tag);
  });
  const loadCar3D = () => {
    if (Car3D) return Promise.resolve();
    if (!car3DFile) {
      car3DFile = loadBeside("geely-card-3d.js", () => Car3D);
      car3DFile.catch(() => { car3DFile = null; });          // the next card asks again
    }
    return car3DFile;
  };

  /* The form for a card's options in Home Assistant's card editor is a file of
   * its own as well, geely-card-form.js, asked for when a card is edited. With
   * no form to be had the editor offers its YAML, as it always did. */
  const FORM = "geely-card-form";
  let formFile = null;
  window.addEventListener(FORM, (ev) => {
    if (typeof ev.detail === "function") defineOnce(FORM, ev.detail({ STR, MORE_WORDS, wordsComing, base: GeelyCardBase.prototype }));
  });
  const formFor = (cls) => {
    if (!formFile) {
      formFile = loadBeside("geely-card-form.js", () => customElements.get(FORM));
      formFile.catch(() => { formFile = null; });
    }
    return formFile.then(() => {
      const form = document.createElement(FORM);
      form.card = CARD_TAGS.find((tag) => customElements.get(tag) === cls) || CARD_TAGS[0];
      return form;
    }, (err) => {
      console.warn(`geely-card: the card editor has YAML only: ${err.message}`);
    });
  };

  /* What the dashboards and the card picker know as the 3D card. It loads the
   * file above when it is about to be seen and holds the card that comes with
   * it. Where the browser cannot draw it, or the file cannot be had, it holds
   * the card from above instead, and says why in the console: for good on
   * this page in the first case, and until the card is next put on it in the
   * second. */
  class GeelyCard3D extends HTMLElement {
    static getStubConfig() { return {}; }
    static getConfigElement() { return formFor(this); }

    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this.shadowRoot.innerHTML = `<style>${BASE_CSS}</style>
        <div class="shell" style="min-height:360px"></div>`;
      this._config = {};
      this._hass = null;
      this._card = null;
      this._near = null;                 // sees the card coming into sight
    }

    /* About its height in rows of 50px, less what `hide:` leaves off. The
     * card from above, where it stands in - or will, in a browser that draws
     * no 3D - is whole, whatever `hide:` says. */
    getCardSize() {
      const above = this._card ? this._card.localName === "geely-card-top" : !canDraw();
      if (above) return GeelyCardTop.prototype.getCardSize();
      const off = (name) => GeelyCardBase.prototype._hidden.call(this, name);
      return 11 - (off("details") ? 4 : 0) - (off("header") ? 2 : 0);
    }

    connectedCallback() {
      glance(this);
      if (this._card && this._card.localName === "geely-car-3d") return;
      if (!canDraw()) {
        this._put("geely-card-top");
        return;
      }
      this._near = new IntersectionObserver((seen) => {
        if (!seen.some((s) => s.isIntersecting)) return;
        this._leave();                   // once near, no more to watch for
        loadCar3D().then(() => this._put("geely-car-3d"), (err) => this._instead(err.message));
      }, { rootMargin: "100%" });
      this._near.observe(this);
    }

    disconnectedCallback() { this._leave(); }

    _leave() {
      if (this._near) this._near.disconnect();
      this._near = null;
    }

    setConfig(config) {
      this._config = config || {};
      if (this._card) this._card.setConfig(this._config);
      // The empty box that keeps its place until then shows no more of a
      // card than the card will.
      else this.shadowRoot.querySelector(".shell").style.visibility = this._config.transparent ? "hidden" : "";
    }

    set hass(hass) {
      this._hass = hass;
      if (this._card) this._card.hass = hass;
    }

    _instead(why) {
      console.warn(`geely-card-3d: showing the car from above instead: ${why}`);
      this._put("geely-card-top");
    }

    _put(tag) {
      if (this._card && this._card.localName === tag) return;
      if (tag === "geely-car-3d") defineOnce(tag, Car3D);
      const card = this._card = document.createElement(tag);
      card.addEventListener("geely-no-3d", (ev) => {
        drawsCar3D = false;
        this._instead(ev.detail);
      });
      card.setConfig(this._config);
      if (this._hass) card.hass = this._hass;
      this.shadowRoot.innerHTML = `<style>:host { display: block; } ${GLANCE_CSS}</style>`;
      this.shadowRoot.appendChild(card);
    }
  }

  // The elements this file owns, named once. The watchdog, the banner and the
  // status line all count them, and a list that disagrees with reality is how
  // #12 was misdiagnosed from a console banner claiming two cards.
  const CARD_TAGS = ["geely-card", "geely-card-compact", "geely-card-top",
                     "geely-card-3d", "geely-card-mini", "geely-card-strip"];

  const registerElements = () => {
    defineOnce("geely-card-compact", GeelyCardCompact);
    defineOnce("geely-card-top", GeelyCardTop);
    defineOnce("geely-card-3d", GeelyCard3D);
    defineOnce("geely-card-mini", GeelyCardMini);
    defineOnce("geely-card-strip", GeelyCardStrip);
    defineOnce("geely-card", GeelyCard);
  };
  registerElements();
  STATUS.firstDefine = window.customElements.get("geely-card")
    ? Date.now() - T0 : false;

  // Some cards (anything built on lit's scoped registries - Mushroom,
  // button-card and friends) ship the scoped-custom-element-registry
  // polyfill, which REPLACES window.customElements wholesale. Definitions
  // made on the original registry are invisible to the replacement's get(),
  // so if this file runs first - and as an extra script it usually does -
  // the card picker asks the new registry, finds nothing, and spins forever.
  // Watch for the swap for a while and re-register through whichever
  // registry is current; the polyfill scopes its native names, so the old
  // definition does not block the new one.
  /* Reproduced against the real polyfill: after it loads,
   * customElements.get("geely-card") returns undefined even though the
   * definition succeeded moments earlier - it does not carry earlier
   * registrations across. Redefining the same name afterwards is allowed and
   * restores it, so the whole fix is noticing the moment it happens.
   *
   * The card picker gives a custom element two seconds and never retries: a
   * rejected lookup leaves its preview tile spinning until the dialog is
   * reopened. So the check is cheap (one map lookup) and runs often enough
   * that the gap cannot outlast that window. */
  let knownRegistry = window.customElements;
  let knownDefine = window.customElements.define;

  const ensureRegistered = () => {
    const swapped = window.customElements !== knownRegistry ||
      window.customElements.define !== knownDefine;
    const lost = CARD_TAGS.some((tag) => !window.customElements.get(tag));
    if (swapped || lost) {
      if (lost) {
        STATUS.losses += 1;
        STATUS.lastLossAt = Date.now() - T0;
      }
      if (swapped) {
        STATUS.swaps += 1;
        console.info(
          "geely-card: the custom element registry was replaced (a scoped-registry " +
          "polyfill, shipped by some cards) - re-registering");
      }
      knownRegistry = window.customElements;
      knownDefine = window.customElements.define;
      registerElements();
      if (lost && window.customElements.get("geely-card")) {
        STATUS.lastFixAt = Date.now() - T0;
      }
    }
    if (statusEntry) statusEntry.description = STATUS.line();
  };

  // Fast while the page is still pulling in resources - that is when the
  // polyfill lands - then slow, and stop after a minute.
  let fastLeft = 100;                       // 100 x 50 ms = five seconds
  const fast = setInterval(() => {
    ensureRegistered();
    if (--fastLeft <= 0) {
      clearInterval(fast);
      let slowLeft = 110;                   // + 110 x 500 ms = one minute
      const slow = setInterval(() => {
        ensureRegistered();
        if (--slowLeft <= 0) clearInterval(slow);
      }, 500);
    }
  }, 50);
  // Late-loading resources can still land after that: re-check whenever the
  // page finishes loading and whenever the tab comes back to the foreground.
  window.addEventListener("load", ensureRegistered);
  document.addEventListener("visibilitychange", ensureRegistered);

  // A breadcrumb for support: when a dashboard says "Custom element not
  // found: geely-card", this line's presence (or absence) in the browser
  // console separates "the file never ran" from "it ran and something else
  // is wrong" - the two have opposite fixes.
  console.info(
    `%c GEELY-CARD %c ${VERSION} loaded - ${CARD_TAGS.length} cards registered`,
    "background:#2fd6a4;color:#0b2b22;font-weight:600;border-radius:3px 0 0 3px",
    "background:#0b2b22;color:#2fd6a4;border-radius:0 3px 3px 0");

  window.customCards = window.customCards || [];
  /* A status tile that renders as plain text in the picker (preview: false
   * never creates an element, so it shows even when everything else is
   * broken) - live diagnosis for phone-only users, no console needed. */

  class GeelyCardStatus extends HTMLElement {
    setConfig() {}
    set hass(_h) {
      this.innerHTML = `<ha-card style="padding:12px;font-size:12px">
        Geely card status: ${esc(STATUS.line())}</ha-card>`;
    }
    getCardSize() { return 1; }
  }
  try {
    if (!customElements.get("geely-card-status")) {
      customElements.define("geely-card-status", GeelyCardStatus);
    }
  } catch (err) { /* status must never break the file */ }

  /* Home Assistant's service worker answers with its own copy of a file, up to
   * 24 hours old, so a page can genuinely run an older copy of this script beside
   * a newer one - which is how a fixed card keeps behaving like the broken
   * one. Whoever is newer wins: drop the other copy's picker entries instead
   * of skipping ours. */
  const OURS = [...CARD_TAGS, "geely-card-status"];
  const rank = (v) => String(v || "0").split(".").reduce(
    (acc, part) => acc * 1000 + (parseInt(part, 10) || 0), 0);
  const previous = window.__geelyCardVersion;
  if (previous !== undefined && rank(previous) > rank(VERSION)) {
    console.info(`geely-card: v${previous} already loaded, not downgrading to v${VERSION}`);
  } else {
    if (previous !== undefined) {
      console.info(`geely-card: replacing the v${previous} picker entries with v${VERSION}`);
    }
    window.__geelyCardVersion = VERSION;
    // Mutate in place. Home Assistant imports this array once and keeps that
    // reference, so assigning a new array hands it a list it will never read
    // again - the cards then vanish from the picker entirely. (Caught by the
    // picker test after doing exactly that.)
    for (let i = window.customCards.length - 1; i >= 0; i--) {
      if (OURS.includes(window.customCards[i].type)) window.customCards.splice(i, 1);
    }
    // The question mark in the card editor.
    const ABOUT = "https://github.com/YossiKon/geely-connect";
    window.customCards.push(
      {
        type: "geely-card",
        name: "Geely Card",
        description: "The full Geely cockpit: battery, charging, climate, tires, trip and one-tap controls.",
        preview: true,
        documentationURL: `${ABOUT}#card-options`,
      },
      {
        type: "geely-card-compact",
        name: "Geely Card (compact)",
        description: "Battery, range and the controls that matter - lock, rapid heat / cool, defrost, trunk by default, or the buttons you choose with buttons:, a map app among them.",
        preview: true,
        documentationURL: `${ABOUT}#card-options`,
      },
      {
        type: "geely-card-top",
        name: "Geely Card (top view)",
        description: "The car from above: tire pressures at each wheel, and live status on every door, the hood, the sunroof and the trunk.",
        preview: true,
        documentationURL: `${ABOUT}#card-options`,
      },
      {
        type: "geely-card-3d",
        name: "Geely Card (3D)",
        description: "The car itself, to turn and zoom: every opening, tire, seat and the climate shown on it. Tap a part for its state, hold it for its actions.",
        // No live preview: the picker draws one for whoever opens it, and
        // this one would load the 3D file and a graphics context for them.
        preview: false,
        documentationURL: `${ABOUT}#the-3d-card`,
      },
      {
        type: "geely-card-mini",
        name: "Geely Card (mini)",
        description: "A small square: range, cabin temperature, status, a lock button that follows the car, and quick heat / cool.",
        preview: true,
        documentationURL: `${ABOUT}#card-options`,
      },
      {
        type: "geely-card-strip",
        name: "Geely Card (strip)",
        description: "One row: range, battery, lock state - and icon buttons you choose with buttons: (lock, rapid heat / cool, trunk and find by default; defrost, frunk, charging, climate, refresh and the map apps available).",
        preview: true,
        documentationURL: `${ABOUT}#card-options`,
      },
      {
        type: "geely-card-status",
        name: `Geely Card (status v${VERSION})`,
        description: STATUS.line(),
        preview: false,
      },
    );
  }

  /* Home Assistant's dialog for a new card starts from an entity (from 2026.6
   * on) and asks each card whether it is one for it. These are for what they
   * show of a car, and come set to the entity's car where there are two. */
  const forEntity = (type) => (hass, id) => {
    const ents = (hass && hass.entities) || {}, own = ents[id];
    if (!own || own.platform !== "geely_connect") return null;
    const what = SUFFIXES.find((s) => id.endsWith(`_${s}`));
    if (!what || ["average_speed", "engine_speed", "engine_coolant_temperature"].includes(what)) return null;
    const car = {};
    let two = false;
    for (const e in ents) {
      if (ents[e].platform !== "geely_connect" || !ents[e].device_id) continue;
      if (ents[e].device_id === own.device_id) car[e] = ents[e];
      else two = true;
    }
    const prefix = two ? GeelyCardBase.prototype._detectPrefix({ entities: car }) : null;
    return { config: { type: `custom:${type}`, ...(prefix ? { prefix } : {}) } };
  };
  window.customCards.forEach((c) => {
    if (CARD_TAGS.includes(c.type)) c.getEntitySuggestion = forEntity(c.type);
  });

  const statusEntry = window.customCards.find((c) => c.type === "geely-card-status");
})();
