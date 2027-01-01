/* The home charger panel for Geely Connect's cards.
 *
 * geely-card.js asks for this file only when a card's config has `charger:`.
 * A dashboard that does not name a charger never loads it. The panel shows
 * the charger's state in Home Assistant's own words, its power and session
 * energy, and Start / Stop, each asked with the cards' two-tap confirmation. */
"use strict";

(() => {
  const KEYS = ["switch", "start", "stop", "status", "power", "energy"];

  const entityId = (value) => {
    if (typeof value !== "string") return "";
    const id = value.trim().toLowerCase();
    return /^[a-z0-9_]+\.[a-z0-9_]+$/.test(id) ? id : "";
  };

  const parse = (config) => {
    const raw = config && config.charger;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const out = {};
    KEYS.forEach((key) => {
      const id = entityId(raw[key]);
      if (id) out[key] = id;
    });
    return KEYS.some((key) => out[key]) ? out : null;
  };

  const stateOf = (hass, id) => (hass && hass.states && id && hass.states[id]) || null;

  const domainOf = (id) => String(id || "").split(".")[0];

  const formatted = (card, st) => {
    if (!st) return "";
    const hass = card._hass;
    if (hass && typeof hass.formatEntityState === "function") {
      try {
        const out = hass.formatEntityState(st);
        if (out) return out;
      } catch (err) { /* the raw state below */ }
    }
    const unit = st.attributes && st.attributes.unit_of_measurement;
    return `${st.state}${unit ? " " + unit : ""}`;
  };

  const install = ({ esc }) => {
    const css = `
    .wallbox { margin:10px 0 4px; padding:10px 12px; border-radius:14px;
      border:1px solid var(--divider-color, rgba(120,130,140,.22)); }
    .wallbox .wb-head { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
    .wallbox .wb-head b { font-size:13px; font-weight:600; }
    .wallbox .wb-state { font-size:12px; color: var(--secondary-text-color); }
    .wallbox .wb-read { display:flex; gap:12px; margin-top:4px; font-size:12px;
      color: var(--secondary-text-color); }
    .wallbox .wb-acts { display:flex; gap:8px; margin-top:8px; }
    .wallbox .wb-acts .cbtn { flex:1; justify-content:center; }
    .wallbox .cbtn.armed { border-color: color-mix(in srgb, var(--geely-warn, #e8a13a) 70%, transparent); }`;

    const panel = (card) => {
      const charger = parse(card._config);
      if (!charger) return "";
      const status = charger.status && stateOf(card._hass, charger.status);
      const stateWord = status ? formatted(card, status) : "";
      const power = charger.power ? formatted(card, stateOf(card._hass, charger.power)) : "";
      const energy = charger.energy ? formatted(card, stateOf(card._hass, charger.energy)) : "";
      const sure = card._t("action.confirm_tap", "sure?");
      const startArmed = card._armed === "charger_start";
      const stopArmed = card._armed === "charger_stop";
      const canStart = !!(charger.switch || charger.start);
      const canStop = !!(charger.switch || charger.stop);
      const btn = (key, label, armed) => `<button class="cbtn${armed ? " armed" : ""}" data-act="${key}">
          <span>${esc(armed ? sure : label)}</span></button>`;
      const reads = [
        power ? `${esc(card._t("charger.power", "Power"))} ${esc(power)}` : "",
        energy ? `${esc(card._t("charger.energy", "Session"))} ${esc(energy)}` : "",
      ].filter(Boolean).join(" · ");
      return `<style>${css}</style><div class="wallbox" data-charger="1">
        <div class="wb-head">
          <b>${esc(card._t("section.home_charger", "Home charger"))}</b>
          ${stateWord ? `<span class="wb-state">${esc(stateWord)}</span>` : ""}
        </div>
        ${reads ? `<div class="wb-read">${reads}</div>` : ""}
        ${(canStart || canStop) ? `<div class="wb-acts">
          ${canStart ? btn("charger_start", card._t("charger.start", "Start"), startArmed) : ""}
          ${canStop ? btn("charger_stop", card._t("charger.stop", "Stop"), stopArmed) : ""}
        </div>` : ""}
      </div>`;
    };

    const send = (card, domain, service, entity) => {
      if (!card._hass || typeof card._hass.callService !== "function" || !entity) return;
      try {
        const out = card._hass.callService(domain, service, { entity_id: entity }, undefined, false);
        if (out && typeof out.then === "function") {
          out.catch((err) => card._toast(String((err && (err.message || err.error)) || "command failed")));
        }
      } catch (err) {
        card._toast(String((err && err.message) || err));
      }
    };

    const act = (card, key, confirmed, at) => {
      const charger = parse(card._config);
      if (!charger) return;
      const guarded = (k, fire) => (confirmed ? fire() : card._guarded(k, fire, at));
      if (key === "charger_start") {
        guarded("charger_start", () => {
          if (charger.switch) send(card, domainOf(charger.switch), "turn_on", charger.switch);
          else if (charger.start) send(card, "button", "press", charger.start);
        });
        return;
      }
      if (key === "charger_stop") {
        guarded("charger_stop", () => {
          if (charger.switch) send(card, domainOf(charger.switch), "turn_off", charger.switch);
          else if (charger.stop) send(card, "button", "press", charger.stop);
        });
      }
    };

    const signature = (hass, config) => {
      const charger = parse(config);
      if (!charger) return "";
      return KEYS.map((key) => {
        const id = charger[key];
        const st = id && hass && hass.states && hass.states[id];
        if (!st) return "-";
        return `${id}:${st.state}~${(st.attributes || {}).unit_of_measurement || ""}`;
      }).join(",");
    };

    return { parse, panel, act, signature };
  };

  window.dispatchEvent(new CustomEvent("geely-card-charger", { detail: install }));
})();
