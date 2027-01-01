/* The home charger's panel on Geely Connect's cards.
 *
 * geely-card.js asks for this file when a card that has the panel is given
 * `charger:`, and a dashboard without one never loads it. The panel is an
 * element of its own in a slot of the card's, and draws itself: a wallbox that
 * reports every few seconds leaves the card as it stands, and a drawing of the
 * card leaves a press on the panel, and the keyboard's place on it, as they
 * are (two things take the card's help: _place and _holdDrawing). It shows
 * the entities its owner named and no others, in Home Assistant's own words,
 * and Start and Stop ask for the cards' second tap. */
"use strict";

(() => {
  // As the cards have it: the second tap counts from half a second after the
  // first, which waits for it three seconds.
  const GAP_MS = 500, ASK_MS = 3000;
  const PRESSED = ["switch", "start", "stop"], SHOWN = ["status", "power", "energy"];
  const domainOf = (id) => id.split(".")[0];
  /* What a press of Start or Stop calls, for what can be named in their place. */
  const pressed = (domain) => (domain === "script" ? "turn_on"
    : domain === "button" || domain === "input_button" ? "press" : "");

  const parse = (raw) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const out = {};
    PRESSED.concat(SHOWN).forEach((key) => {
      const id = typeof raw[key] === "string" ? raw[key].trim().toLowerCase() : "";
      if (!/^[a-z0-9_]+\.[a-z0-9_]+$/.test(id)) return;
      const domain = domainOf(id);
      if (key === "switch" && domain !== "switch" && domain !== "input_boolean") return;
      if ((key === "start" || key === "stop") && !pressed(domain)) return;
      out[key] = id;
    });
    return Object.keys(out).length ? out : null;
  };

  /* [domain, service, entity] of Start or Stop, or null: it has no such button. */
  const command = (charger, what) => {
    const id = charger.switch || charger[what];
    if (!id) return null;
    const domain = domainOf(id);
    return [domain, charger.switch ? (what === "start" ? "turn_on" : "turn_off") : pressed(domain), id];
  };

  // A number and its unit keep their order among words read from the right.
  const iso = (text) => `\u2068${text}\u2069`;
  const put = (node, text) => {
    if (node.textContent !== text) node.textContent = text;
    node.hidden = !text;
  };

  class HomeCharger extends HTMLElement {
    constructor() {
      super();
      const root = this.attachShadow({ mode: "open" });
      root.innerHTML = `<style>
        :host { display:block; margin:10px 0; padding:10px 12px; border-radius:14px; font-size:12px;
          border:1px solid var(--divider-color, rgba(120,130,140,.22)); }
        :host([hidden]), [hidden] { display:none !important; }
        .head { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
        b { flex:none; font-size:13px; font-weight:600; }
        bdi { color: var(--secondary-text-color); overflow-wrap:anywhere; }
        .read { margin-top:4px; }
        .acts { display:flex; gap:8px; margin-top:8px; }
        button { flex:1; padding:10px 12px; min-height:40px; border-radius:14px; background:none;
          border:1px solid var(--divider-color, rgba(120,130,140,.25)); color: var(--primary-text-color);
          font:inherit; cursor:pointer; -webkit-tap-highlight-color:transparent; transition:transform .1s ease; }
        button:active { transform:scale(.95); }
        button[disabled] { opacity:.35; pointer-events:none; }
        button.armed { color: var(--geely-look); border-color: var(--geely-warn, #e8a13a);
          background: color-mix(in srgb, var(--geely-warn, #e8a13a) 18%, transparent); }</style>
        <div class="head"><b></b><bdi></bdi></div>
        <div class="read"><bdi></bdi></div>
        <div class="acts"><button type="button"></button><button type="button"></button></div>`;
      const [start, stop] = root.querySelectorAll("button");
      this._buttons = { start, stop };
      [this._state, this._read] = root.querySelectorAll("bdi");
      this._title = root.querySelector("b");
      this._acts = root.querySelector(".acts");
      this._of = "";               // the charger that was named when it was last drawn
      this._armed = null;
      this._armedAt = 0;
      ["start", "stop"].forEach((what) => this._buttons[what].addEventListener("click",
        (ev) => this._press(what, ev.timeStamp || performance.now())));
      // (The repeats of a held Enter are dropped by the card it stands in.)
    }

    connectedCallback() { if (this.card) this.draw(); }
    disconnectedCallback() { this._arm(null); }

    /* The state of an entity its owner named, where there is one. */
    _st(id) {
      const states = this.card._hass && this.card._hass.states;
      return (id && states && states[id]) || null;
    }

    /* A command to what is not there, or not reached, is dropped without a word. */
    _reached(id) {
      const st = this._st(id);
      return !!st && st.state !== "unavailable";
    }

    /* What holds now, into the nodes that stand: none of them is replaced. */
    draw() {
      const card = this.card, charger = parse(card._config.charger), of = JSON.stringify(charger);
      // A tap waits for its second one on the charger that was named then.
      if (of !== this._of) this._arm(null);
      this._of = of;
      this.hidden = !charger;
      if (!charger) return;
      const [state, power, energy] = SHOWN.map((key) => {
        const st = this._st(charger[key]);
        return st ? card._fmt(st) : "";
      });
      put(this._title, card._t("section.home_charger", "Home charger"));
      put(this._state, state);
      put(this._read, [power && `${card._t("charger.power", "Power")} ${iso(power)}`,
        energy && `${card._t("charger.energy", "Charged")} ${iso(energy)}`].filter(Boolean).join(" · "));
      const words = { start: card._t("charger.start", "Start"), stop: card._t("charger.stop", "Stop") };
      let any = false;
      ["start", "stop"].forEach((what) => {
        const button = this._buttons[what], does = command(charger, what), armed = this._armed === what;
        any = any || !!does;
        put(button, !does ? "" : armed ? card._t("action.confirm_tap", "sure?") : words[what]);
        button.disabled = !does || !this._reached(does[2]);
        button.classList.toggle("armed", armed);
      });
      this._acts.hidden = !any;
      // As on the card (_pointed), what a pointer pressed is not left for Space,
      // pressed later to scroll the page.
      const at = this.shadowRoot.activeElement;
      if (at && card._pointed && !this._armed) at.blur();
    }

    _arm(what, at) {
      clearTimeout(this._armedTimer);
      this._armed = what;
      this._armedAt = at;
      if (what) this._armedTimer = setTimeout(() => { this._arm(null); this.draw(); }, ASK_MS);
    }

    _press(what, at) {
      const charger = parse(this.card._config.charger), does = charger && command(charger, what);
      if (!does || !this._reached(does[2])) return;
      if (this._armed !== what) this._arm(what, at);
      else if (at - this._armedAt < GAP_MS) return;        // the second half of a double tap
      else {
        this._arm(null);
        // What is refused Home Assistant says itself, in its own words.
        Promise.resolve(this.card._hass.callService(does[0], does[1], { entity_id: does[2] })).catch(() => {});
      }
      this.draw();
    }
  }

  // geely-card.js listens for this while it loads the file, and defines it.
  window.dispatchEvent(new CustomEvent("geely-home-charger", { detail: HomeCharger }));
})();
