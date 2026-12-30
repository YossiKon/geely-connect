"""Command context and keyboard regressions in Chromium, with fake HA services."""
from contextlib import contextmanager

from run import skip
from test_cards_in_a_browser import _evaluate, _load, _two_more_cars


def test_a_settled_temperature_rechecks_driving_and_returns_to_the_cars_number():
    got = _evaluate("""() => new Promise(done => {
      const el = document.createElement('geely-card');
      document.body.appendChild(el); el.setConfig({});
      const hass = window.mkHass({}); el.hass = hass;
      el._onAction('tempup');
      hass.states['sensor.car_speed'].state = '40'; el.hass = hass;
      setTimeout(() => done({calls: hass.serviceCalls,
        shown: el.shadowRoot.querySelector('.tval').textContent}), 1400);
    })""")
    assert got == {"calls": [], "shown": "22°"}, got


def test_reconfiguring_the_card_does_not_send_a_pending_temperature_to_another_car():
    got = _evaluate("""() => new Promise(done => {
      const el = document.createElement('geely-card');
      document.body.appendChild(el); el.setConfig({prefix: 'car'});
      const hass = window.mkHass({});
    """ + _two_more_cars() + """
      el.hass = hass; el._onAction('tempup'); el._onAction('unlock');
      el.setConfig({prefix: 'fleet_b'}); el._onAction('unlock');
      setTimeout(() => done(hass.serviceCalls), 1400);
    })""")
    assert got == [], got


def test_busy_retries_recheck_driving_and_reconfiguration():
    for change in ("hass.states['sensor.car_speed'].state = '40'; el.hass = hass;",
                   "el.setConfig({prefix: 'fleet_b', cooldown: 0.05});"):
        got = _evaluate("""() => new Promise(done => {
          const el = document.createElement('geely-card');
          document.body.appendChild(el); el.setConfig({prefix:'car', cooldown:0.05});
          const hass = window.mkHass({});
        """ + _two_more_cars() + """
          let calls = [];
          hass.callService = (d, s, data) => {
            calls.push([d, s, data.entity_id]);
            return calls.length === 1 ? Promise.reject({code:8070}) : Promise.resolve();
          };
          el.hass = hass; el._onAction('lock');
          """ + change + """
          setTimeout(() => done(calls), 250);
        })""")
        assert got == [["lock", "lock", "lock.car_doors"]], got


def test_closing_the_popup_still_sends_the_temperature_the_owner_dialled():
    got = _evaluate("""() => new Promise(done => {
      const el = document.createElement('geely-card');
      document.body.appendChild(el); el.setConfig({});
      const hass = window.mkHass({}); el.hass = hass;
      el._onAction('tempup'); el.remove();
      setTimeout(() => done(hass.serviceCalls.map(c => c[2].temperature)), 1400);
    })""")
    assert got == [22.5], got


@contextmanager
def _keyboard_page():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip("playwright not installed")
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as err:
            skip(f"chromium unavailable: {str(err)[:60]}")
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            _load(page, False)
            page.wait_for_function("() => !!customElements.get('geely-card')")
            yield page
            assert not errors, errors
        finally:
            browser.close()


def _hold_enter(page, repeats=3):
    """Send a real Chromium Enter press followed by auto-repeated keydowns.

    The repeats start 600 ms after the press - past the confirm gap, inside
    the 3 s disarm - so only the dropping of repeated keys keeps them from
    confirming what the press armed."""
    cdp = page.context.new_cdp_session(page)
    try:
        base = {
            "key": "Enter",
            "code": "Enter",
            "windowsVirtualKeyCode": 13,
            "nativeVirtualKeyCode": 13,
        }
        cdp.send("Input.dispatchKeyEvent", {**base, "type": "rawKeyDown", "autoRepeat": False})
        cdp.send("Input.dispatchKeyEvent", {**base, "type": "char", "text": "\r", "autoRepeat": False})
        page.wait_for_timeout(600)
        for _ in range(repeats):
            cdp.send("Input.dispatchKeyEvent", {**base, "type": "rawKeyDown", "autoRepeat": True})
            cdp.send("Input.dispatchKeyEvent", {**base, "type": "char", "text": "\r", "autoRepeat": True})
        cdp.send("Input.dispatchKeyEvent", {**base, "type": "keyUp", "autoRepeat": False})
    finally:
        cdp.detach()


def test_unlock_can_be_confirmed_with_two_keyboard_presses():
    for key in ("Enter", "Space"):
        with _keyboard_page() as page:
            page.evaluate("""() => {
              window.el = document.createElement('geely-card');
              document.body.appendChild(el); el.setConfig({});
              window.hass = window.mkHass({}); el.hass = hass;
            }""")
            unlock = page.locator("geely-card [data-act='unlock']").first
            unlock.focus()
            page.keyboard.press(key)
            assert page.evaluate("hass.serviceCalls.length") == 0
            # The confirming press must come CONFIRM_GAP_MS after the arming
            # one, timed by the events' own timestamps: real time, not a
            # mocked clock.
            page.wait_for_timeout(600)
            page.keyboard.press(key)
            assert page.evaluate("hass.serviceCalls.map(c => [c[0],c[1],c[2].entity_id])") == [
                ["lock", "unlock", "lock.car_doors"]]


def test_mouse_click_unlock_does_not_confirm_on_space_or_after_disarm():
    for tag in ("geely-card", "geely-card-compact", "geely-card-mini"):
        with _keyboard_page() as page:
            page.clock.install()
            page.evaluate(f"""() => {{
              window.el = document.createElement('{tag}');
              document.body.appendChild(el); el.setConfig({{}});
              window.hass = window.mkHass({{}}); el.hass = hass;
            }}""")
            unlock = page.locator(f"{tag} [data-act='unlock']").first
            unlock.click()
            assert page.evaluate("el._armed") == "unlock", tag
            page.keyboard.press("Space")
            assert page.evaluate("hass.serviceCalls") == [], tag
            # Wait past the 3 s disarm timer, then press Space twice.
            page.clock.run_for(3100)
            assert page.evaluate("el._armed") is None, tag
            page.keyboard.press("Space")
            page.keyboard.press("Space")
            assert page.evaluate("hass.serviceCalls") == [], tag


def test_held_enter_repeat_cannot_arm_and_confirm_unlock_or_trunk():
    for action, expected in (
        ("unlock", ["lock", "unlock", "lock.car_doors"]),
        ("trunk", ["button", "press", "button.car_unlock_trunk"]),
    ):
        with _keyboard_page() as page:
            page.evaluate("""() => {
              window.el = document.createElement('geely-card');
              document.body.appendChild(el); el.setConfig({});
              window.hass = window.mkHass({}); el.hass = hass;
            }""")
            btn = page.locator(f"geely-card [data-act='{action}']").first
            btn.focus()
            _hold_enter(page)
            assert page.evaluate("el._armed") == action, action
            assert page.evaluate("hass.serviceCalls") == [], action
            # A second distinct Enter, past the confirm gap, still confirms.
            page.wait_for_timeout(600)
            page.keyboard.press("Enter")
            assert page.evaluate("hass.serviceCalls.map(c => [c[0],c[1],c[2].entity_id])") == [
                expected], action


def test_the_windows_chip_opens_its_menu_with_enter_or_space():
    for key in ("Enter", "Space"):
        with _keyboard_page() as page:
            page.evaluate("""() => {
              const el = document.createElement('geely-card-compact');
              document.body.appendChild(el); el.setConfig({});
              el.hass = window.mkHass({covers:{windows:'open', windowsPos:50}});
            }""")
            page.locator("geely-card-compact [data-act='windows_menu']").focus()
            page.keyboard.press(key)
            assert page.locator("dialog[open] .win-menu").count() == 1


def test_held_enter_on_windows_chip_opens_menu_without_triggering_open_cover():
    with _keyboard_page() as page:
        page.evaluate("""() => {
          window.el = document.createElement('geely-card-compact');
          document.body.appendChild(el); el.setConfig({});
          window.hass = window.mkHass({covers:{windows:'open', windowsPos:50}});
          el.hass = hass;
        }""")
        page.locator("geely-card-compact [data-act='windows_menu']").focus()
        _hold_enter(page)
        assert page.locator("dialog[open] .win-menu").count() == 1
        assert page.evaluate("hass.serviceCalls") == []
        # The menu opens with the focus on itself. Open, reached with Tab,
        # takes two distinct presses, the second past the confirm gap.
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.textContent") == "Open"
        page.keyboard.press("Enter")
        assert page.evaluate("hass.serviceCalls") == []
        page.wait_for_timeout(600)
        page.keyboard.press("Enter")
        assert page.evaluate("hass.serviceCalls.map(c => [c[0],c[1],c[2].entity_id])") == [
            ["cover", "open_cover", "cover.car_all_windows"]]


_MENU = """() => [...document.querySelectorAll('dialog[open] .win-menu button')]
  .map((b) => [b.textContent, !b.disabled])"""
_MENU_CLOSE = """() => [...document.querySelectorAll('dialog[open] .win-menu button')]
  .find((b) => b.textContent === 'Close').click()"""
_MENU_GREY = """() => [...document.querySelectorAll('dialog[open] .win-menu button')]
  .map((b) => b.classList.contains('blocked'))"""


def test_the_windows_menu_is_held_with_the_cards_controls():
    """The compact card's windows menu is a dialog under <body>, outside the
    shadow root the hold greys. Opened in the gap a slow Refresh Data leaves
    between its press hold and its answer, its Close stayed live once the
    answer held the controls again: a tap closed the menu and sent nothing,
    and nothing said so. Open and Close are greyed for the hold now, and come
    back with the card's own controls."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card-compact');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({covers: {windows: 'open', windowsPos: 50}});
          window.calls = [];
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            if (s === 'press') return new Promise((resolve) => setTimeout(resolve, 5000));
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('refresh');
        }""")
        page.clock.run_for(3500)  # the press hold is over, the answer is not in
        page.locator("geely-card-compact [data-act='windows_menu']").click()
        assert page.evaluate(_MENU) == [["Open", True], ["Close", True]]
        page.clock.run_for(2000)  # t = 5.5 s: the answer holds them until 8 s
        assert page.evaluate(_MENU) == [["Open", False], ["Close", False]]
        assert page.evaluate(_MENU_GREY) == [True, True]
        assert page.locator("geely-card-compact [data-act='windows_menu']").is_disabled()
        page.evaluate(_MENU_CLOSE)
        assert page.evaluate("calls") == ["button.press"]
        assert page.evaluate(_MENU) == [["Open", False], ["Close", False]]
        page.clock.run_for(2600)  # t = 8.1 s
        assert page.evaluate(_MENU) == [["Open", True], ["Close", True]]
        assert page.evaluate(_MENU_GREY) == [False, False]
        assert page.locator("geely-card-compact [data-act='windows_menu']").is_enabled()
        page.evaluate(_MENU_CLOSE)
        assert page.evaluate("calls") == ["button.press", "cover.close_cover"]
        assert page.evaluate(_MENU) == []


def test_the_windows_menu_is_held_while_the_car_is_moving():
    """Opened while parked, the menu stays up when the car starts moving. Its
    Close tapped then closed the menu and sent nothing, without a word; now
    it is greyed like the card's own controls, and live again once the car
    is parked."""
    with _keyboard_page() as page:
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card-compact');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({covers: {windows: 'open', windowsPos: 50}});
          el.hass = hass;
        }""")
        page.locator("geely-card-compact [data-act='windows_menu']").click()
        assert page.evaluate(_MENU) == [["Open", True], ["Close", True]]
        page.evaluate("() => { hass.states['sensor.car_speed'].state = '40'; el.hass = {...hass}; }")
        assert page.evaluate(_MENU) == [["Open", False], ["Close", False]]
        assert page.evaluate(_MENU_GREY) == [True, True]
        page.evaluate(_MENU_CLOSE)
        assert page.evaluate("hass.serviceCalls") == []
        page.evaluate("() => { hass.states['sensor.car_speed'].state = '0'; el.hass = {...hass}; }")
        assert page.evaluate(_MENU) == [["Open", True], ["Close", True]]
        assert page.evaluate(_MENU_GREY) == [False, False]
        page.evaluate(_MENU_CLOSE)
        assert page.evaluate("hass.serviceCalls.map(c => [c[0], c[1]])") == [
            ["cover", "close_cover"]]
        assert page.evaluate(_MENU) == []


def test_a_request_that_never_settles_holds_only_for_the_cooldown():
    """A call still waiting for its answer holds the controls for `cooldown`
    from the press and no longer: Lock must not wait behind a slow call."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate("""() => {
          window.el=document.createElement('geely-card'); document.body.append(el);
          el.setConfig({cooldown:1.5}); window.hass=mkHass({}); window.calls=0;
          hass.callService=()=>{ calls++; return new Promise(()=>{}); };
          el.hass=hass; el.shadowRoot.querySelector('[data-act="find"]').click();
        }""")
        page.clock.run_for(1400)
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.clock.run_for(101)
        assert page.locator("geely-card [data-act='find']").is_enabled()
        page.locator("geely-card [data-act='find']").click()
        assert page.evaluate('calls') == 2


def test_slow_round_trips_free_the_controls_and_the_answer_holds_them_again():
    for outcome in ('success', 'busy', 'failure'):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate("""() => {
              window.el=document.createElement('geely-card'); document.body.append(el);
              el.setConfig({cooldown:1.5}); window.hass=mkHass({}); window.calls=[];
              hass.callService=(d,s)=>{ calls.push(s); return new Promise((resolve,reject)=>{
                window.settle=resolve; window.refuse=reject;
              }); };
              el.hass=hass; el._call("lock","lock","doors").catch(()=>{});
            }""")
            page.clock.run_for(2000)
            page.evaluate("hass.states['sensor.car_battery'].state='62'; el.hass={...hass};")
            assert page.locator("geely-card [data-act='find']").is_enabled()
            page.clock.run_for(500)
            if outcome == 'success':
                page.evaluate('settle()')
            else:
                page.evaluate("refuse({code:8070})" if outcome == 'busy' else "refuse({message:'rejected'})")
            assert page.locator("geely-card [data-act='find']").is_disabled()
            if outcome == 'busy':
                page.clock.run_for(3001)
                assert page.evaluate('calls') == ['lock', 'lock']
            else:
                page.clock.run_for(1501)
                assert page.locator("geely-card [data-act='find']").is_enabled()


def test_lock_goes_out_while_a_slow_call_is_still_waiting():
    """A Refresh Data press waits for a whole poll, which can take 20 s; a
    Find can be as slow. Lock tapped 5 s in goes out at once. Tapped inside
    the cooldown from the press, it is held as after any command: the poll a
    Refresh press starts wakes the car with a remote command of its own."""
    for slow in ('refresh', 'find'):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""(slow) => {
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({});
              window.hass = mkHass({});
              window.calls = [];
              hass.callService = (d, s) => {
                calls.push(s);
                if (s === 'press') return new Promise((resolve) => setTimeout(resolve, 20000));
                return Promise.resolve();
              };
              el.hass = hass;
              el._onAction(slow);
            }""", slow)
            page.clock.run_for(1000)
            page.evaluate("() => el._onAction('lock')")
            assert page.evaluate("calls") == ["press"], slow
            page.clock.run_for(4000)
            assert page.locator("geely-card [data-act='lock']").is_enabled(), slow
            page.locator("geely-card [data-act='lock']").click()
            assert page.evaluate("calls") == ["press", "lock"], slow


def test_same_vehicle_config_preserves_dial_confirmation_and_busy_retry():
    for changed in ({'prefix':'car','cooldown':0.1},
                    {'prefix':'car','title':'New title','cooldown':0.1},
                    {'prefix':'shortened','cooldown':0.1}):
        for action in ('dial', 'arm', 'retry'):
            with _keyboard_page() as page:
                page.clock.install()
                page.evaluate("""() => {
                  window.el=document.createElement('geely-card'); document.body.append(el);
                  el.setConfig({prefix:'car',cooldown:0.1}); window.hass=mkHass({});
                  window.calls=[];
                  // HA's entity registry includes the controls too; the battery-
                  // only fixture otherwise cannot resolve a renamed prefix.
                  for (const id of Object.keys(hass.states)) {
                    hass.entities[id]={platform:'geely_connect',device_id:'d'};
                  }
                  hass.callService=(d,s,data)=>{
                    calls.push([s,data]);
                    return calls.length===1 && window.busy ? Promise.reject({code:8070}):Promise.resolve();
                  }; el.hass=hass;
                }""")
                if action == 'dial':
                    page.evaluate("el._onAction('tempup')")
                elif action == 'arm':
                    page.evaluate("el._onAction('unlock')")
                else:
                    page.evaluate("window.busy=true; el._onAction('lock')")
                # An arm must be older than the confirm gap for the second
                # tap to count; the dial and the retry are still waiting.
                page.clock.run_for(600 if action == 'arm' else 50)
                page.evaluate('(cfg)=>el.setConfig(cfg)',changed)
                if action == 'arm':
                    page.evaluate("el._onAction('unlock')")
                page.clock.run_for(1500)
                calls=page.evaluate('calls')
                assert [c[0] for c in calls] == ({'dial':['set_temperature'], 'arm':['unlock'], 'retry':['lock','lock']}[action]), (changed, action, calls)
                assert all(c[1]['entity_id'].startswith(('climate.car_', 'lock.car_')) for c in calls)


def test_native_windows_chip_inherits_the_same_font_as_its_siblings():
    got = _evaluate("""() => {
      const el = document.createElement('geely-card-compact');
      el.style.letterSpacing = '0.4px';
      el.style.lineHeight = '1.4';
      document.body.append(el);
      el.setConfig({}); el.hass = mkHass({covers:{windows:'open', windowsPos:50}});
      const chips = [...el.shadowRoot.querySelectorAll('.chip')];
      const styles = chips.map(b => {
        const cs = getComputedStyle(b);
        return [cs.fontFamily, cs.letterSpacing, cs.lineHeight];
      });
      const btn = el.shadowRoot.querySelector('button[data-act="windows_menu"]');
      const probe = document.createElement('span');
      probe.className = btn.className;
      probe.innerHTML = btn.innerHTML;
      btn.parentNode.appendChild(probe);
      const widths = [btn.getBoundingClientRect().width, probe.getBoundingClientRect().width];
      probe.remove();
      return { styles, widths };
    }""")
    assert len({tuple(s) for s in got["styles"]}) == 1, got
    assert abs(got["widths"][0] - got["widths"][1]) < 0.01, got


def test_a_late_answer_does_not_move_a_newer_commands_hold():
    """Lock is still waiting for its answer when Find goes out at 1.6 s and
    answers at once, holding the controls until 3.1 s. Lock's late answer at
    1.7 s - accepted, busy or refused - must neither end that hold early nor
    stretch it to its own 3.2 s."""
    for outcome in ('success', 'busy', 'failure'):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate("""() => {
              window.el=document.createElement('geely-card'); document.body.append(el);
              el.setConfig({cooldown:1.5}); window.hass=mkHass({}); window.calls=[];
              window.answer=null;
              hass.callService=(d,s)=>{ calls.push(s);
                if (s !== 'lock') return Promise.resolve();
                return new Promise((resolve,reject)=>{ answer={resolve,reject}; });
              };
              el.hass=hass; el._call('lock','lock','doors').catch(()=>{});
            }""")
            page.clock.run_for(1600)
            page.locator("geely-card [data-act='find']").click()
            assert page.evaluate('calls') == ['lock', 'press']
            page.clock.run_for(100)
            if outcome == 'success':
                page.evaluate('answer.resolve()')
            else:
                page.evaluate("answer.reject({code:8070})" if outcome == 'busy'
                              else "answer.reject({message:'rejected'})")
            page.clock.run_for(1399)  # t = 3.099 s
            assert page.locator("geely-card [data-act='find']").is_disabled(), outcome
            page.evaluate("el._onAction('find')")
            assert page.evaluate('calls') == ['lock', 'press'], outcome
            page.clock.run_for(1)     # t = 3.1 s
            assert page.locator("geely-card [data-act='find']").is_enabled(), outcome


def test_earlier_hold_timer_cannot_release_a_later_in_flight_command():
    """Real-path stale-_holdTimer regression: with cooldown: 1.5, a temperature
    refused busy at 1.2 s arms a cooldown timer for 2.7 s; Lock dispatched at
    1.7 s (held until 3.2 s, answering at 3.5 s) must clear that earlier timer
    so Find at 2.8 s stays held, and again from Lock's answer until 5.0 s."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate("""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ cooldown: 1.5 });
          window.hass = mkHass({});
          window.calls = [];
          hass.callService = (d, s) => {
            calls.push(s);
            if (s === 'set_temperature') {
              return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 100));
            }
            if (s === 'lock') {
              return new Promise((resolve) => setTimeout(resolve, 1800));
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('tempup');
        }""")
        # 1.1 s settle + 0.1 s round trip -> busy refusal at 1.2 s (old release
        # timer would fire at 2.7 s). Lock dispatches at 1.7 s and answers at 3.5 s.
        page.clock.run_for(1700)
        assert page.evaluate("calls") == ["set_temperature"]
        page.evaluate("el._onAction('lock')")
        assert page.evaluate("calls") == ["set_temperature", "lock"]
        assert page.locator("geely-card [data-act='find']").is_disabled()
        # At 2.8 s (past 2.7 s, inside Lock's own hold until 3.2 s):
        # controls must stay held and Find must not go out.
        page.clock.run_for(1100)
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.locator("geely-card [data-act='find']").evaluate("(b) => b.click()")
        page.evaluate("el._onAction('find')")
        assert page.evaluate("calls") == ["set_temperature", "lock"]
        # Lock answers at 3.5 s and holds through its 1.5 s cooldown (5.0 s).
        page.clock.run_for(2100)
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.clock.run_for(101)
        assert page.locator("geely-card [data-act='find']").is_enabled()
        page.locator("geely-card [data-act='find']").click()
        assert page.evaluate("calls") == ["set_temperature", "lock", "press"]


def test_busy_refusal_keeps_controls_held_through_cooldown():
    """With default cooldown (3 s), Lock refused busy at 0.3 s keeps Find and
    Climate visibly held at 1.0 s, so the Lock retry at 6.3 s runs cleanly."""
    for other, busy_other in (("find", False), ("climate", True)):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(f"""() => {{
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({{}});
              window.hass = mkHass({{}});
              window.calls = [];
              let locks = 0;
              hass.callService = (d, s) => {{
                calls.push(s);
                if (s === 'lock' && ++locks === 1) {{
                  return new Promise((_, reject) => setTimeout(() => reject({{ code: 8070 }}), 300));
                }}
                if (s === 'press') {{
                  return new Promise((resolve) => setTimeout(resolve, 2500));
                }}
                if ({'true' if busy_other else 'false'} && d === 'climate') {{
                  return Promise.reject({{ code: 8070 }});
                }}
                return Promise.resolve();
              }};
              el.hass = hass;
              el.shadowRoot.querySelector('[data-act="lock"]').click();
            }}""")
            page.clock.run_for(1000)
            assert page.locator(f"geely-card [data-act='{other}']").is_disabled(), other
            page.locator(f"geely-card [data-act='{other}']").evaluate("(b) => b.click()")
            assert page.evaluate("calls") == ["lock"], other
            page.clock.run_for(2301)
            assert page.locator(f"geely-card [data-act='{other}']").is_enabled(), other
            page.clock.run_for(3000)
            assert page.evaluate("calls") == ["lock", "lock"], other




def test_busy_retry_drops_with_toast_when_another_command_was_sent():
    """Once a newer command that would undo it is sent after a busy refusal,
    the waiting retry must never run (whether the newer command still holds
    controls or has already finished) and must tell the owner with a toast -
    unless the newer command was the same one again, which went out. A newer
    command that was refused gets its own toast as well. A Lock or a Close is
    not given up for anything else: it waits out the newer command's hold
    and goes."""
    dropped = "Geely: Lock was not retried: another command was sent"
    cases = (
        # Commands that open the car are never retried (f8890e0), so the
        # refused command here is always one that still gets its second try.
        ("lock", "unlock", ["lock.lock", "lock.unlock"], [dropped]),
        ("lock", "trunk", ["lock.lock", "button.press:unlock_trunk"], [dropped]),
        ("windows_close", "windows_open", ["cover.close_cover", "cover.open_cover"],
         ["Geely: Close Windows was not retried: another command was sent"]),
        ("lock", "lock", ["lock.lock", "lock.lock"], []),
        # Nothing here undoes the refused command: its retry, due at 6.3 s
        # under the newer command's hold, goes when that hold ends at 7.5 s.
        ("lock", "find", ["lock.lock", "button.press:find_car", "lock.lock"], []),
        ("lock", "find_refused", ["lock.lock", "button.press:find_car", "lock.lock"],
         ["Geely: rejected"]),
        ("lock", "windows_open", ["lock.lock", "cover.open_cover", "lock.lock"], []),
        ("windows_close", "lock", ["cover.close_cover", "lock.lock", "cover.close_cover"], []),
        # The climate's presets undo a windows Close only when the preset
        # opens something: starting rapid cooling cracks the windows, rapid
        # warming does not.
        ("windows_close", "rapidheat",
         ["cover.close_cover", "climate.set_preset_mode", "cover.close_cover"], []),
        ("windows_close", "rapidcool", ["cover.close_cover", "climate.set_preset_mode"],
         ["Geely: Close Windows was not retried: another command was sent"]),
    )
    for first, second, expected_calls, expected_toasts in cases:
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(rf"""() => {{
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({{}});
              window.hass = mkHass({{}});
              window.calls = [];
              window.toasts = [];
              el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              let count = 0;
              hass.callService = (d, s, data) => {{
                const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
                calls.push(d === 'button' ? `${{d}}.${{s}}:${{suffix}}` : `${{d}}.${{s}}`);
                if (++count === 1) {{
                  return new Promise((_, reject) => setTimeout(() => reject({{ code: 8070 }}), 300));
                }}
                if (window.refuse && d === 'button') {{
                  return new Promise((_, reject) => setTimeout(() => reject({{ message: 'rejected' }}), 500));
                }}
                return new Promise((resolve) => setTimeout(resolve, 500));
              }};
              el.hass = hass;
              const fire = (act) => {{
                if (act === 'find_refused') {{
                  window.refuse = true;
                  el._call('button', 'press', 'find_car').catch(() => {{}});
                }} else if (['unlock', 'trunk', 'windows_open'].includes(act)) {{
                  // Armed, then confirmed by a tap past the confirm gap.
                  const at = performance.now();
                  el._onAction(act, false, at);
                  el._onAction(act, false, at + 600);
                }} else {{
                  el._onAction(act);
                }}
              }};
              window.fire = fire;
              fire({first!r});
            }}""")
            # First call refused at 0.3 s (visual hold until 3.3 s, retry at 6.3 s).
            # Second call tapped at 4.0 s, answers at 4.5 s, holds until 7.5 s.
            page.clock.run_for(4000)
            page.evaluate(f"() => window.fire({second!r})")
            page.clock.run_for(5000)  # t = 9.0 s, well past both 6.3 s and 7.5 s
            assert page.evaluate("calls") == expected_calls, (first, second)
            assert page.evaluate("toasts") == expected_toasts, (first, second)


def test_busy_retry_still_drops_after_newer_command_hold_already_ended():
    """Even if the newer command answers fast and its cooldown ends before
    the earlier retry timer fires, the older retry must still be dropped
    with a toast. The newer command is an Unlock, which a late Lock would
    undo."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ cooldown: 1 });
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let locks = 0;
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            if (s === 'lock' && ++locks === 1) {
              return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('lock');
        }""")
        # With cooldown: 1, Lock is refused busy at 0.3 s (visual hold ends
        # at 1.3 s, retry at 2.3 s, and _waiting() is already false). Sending
        # Unlock at 1.25 s with an instant answer ends its cooldown at 2.25 s,
        # before Lock's retry comes due at 2.3 s.
        page.clock.run_for(1250)  # t = 1.25 s
        page.evaluate("""() => {
          const at = performance.now();
          el._onAction('unlock', false, at);
          el._onAction('unlock', false, at + 600);
        }""")
        page.clock.run_for(1500)  # t = 2.75 s
        assert page.evaluate("calls") == ["lock.lock", "lock.unlock"]
        assert page.evaluate("toasts") == [
            "Geely: Lock was not retried: another command was sent"
        ]


def test_refresh_data_does_not_cancel_or_block_a_waiting_busy_retry():
    """Refresh Data is not a newer command. Its poll does send the car one
    remote command - the position wake, on the same telematics endpoint as
    Lock - but that only asks the car to report, and says nothing about what
    the owner wants. So pressing it between a busy refusal and its retry must
    neither drop the retry nor raise a retry-dropped toast."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let locks = 0;
          hass.callService = (d, s, data) => {
            const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
            calls.push(`${d}.${s}:${suffix}`);
            if (s === 'lock' && ++locks === 1) {
              return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
            }
            return new Promise((resolve) => setTimeout(resolve, 500));
          };
          el.hass = hass;
          el._onAction('lock');
        }""")
        # Lock refused at 0.3 s (retry due at 6.3 s); Refresh tapped at 4.0 s
        # answers at 4.5 s and holds UI until 7.5 s.
        page.clock.run_for(4000)
        page.locator("geely-card [data-act='refresh']").click()
        assert page.evaluate("calls") == ["lock.lock:doors", "button.press:refresh_data"]
        page.clock.run_for(2500)  # t = 6.5 s (past 6.3 s retry, inside Refresh hold)
        assert page.evaluate("calls") == [
            "lock.lock:doors",
            "button.press:refresh_data",
            "lock.lock:doors",
        ]
        assert page.evaluate("toasts") == []


def test_busy_refusal_after_another_command_took_the_gate_shows_toast():
    """When a command that would undo it has already taken the gate before a
    busy refusal arrives (with cooldown: 0, or once the cooldown from the
    press has run out), the card must not retry and must show the same
    retry-dropped toast. Find taking the gate does not undo a Lock, which
    still goes out, and Refresh Data taking the gate must not trigger that
    drop."""
    newer_unlock = """() => {
      const at = performance.now();
      el._onAction('unlock', false, at);
      el._onAction('unlock', false, at + 600);
    }"""
    for cooldown, wait_ms, newer, calls, toasts in (
        (0, 100, newer_unlock, ["lock.lock", "lock.unlock"],
         ["Geely: Lock was not retried: another command was sent"]),
        (3, 3500, newer_unlock, ["lock.lock", "lock.unlock"],
         ["Geely: Lock was not retried: another command was sent"]),
        (0, 100, "() => el._onAction('find')", ["lock.lock", "button.press", "lock.lock"], []),
        (3, 3500, "() => el._onAction('find')", ["lock.lock", "button.press", "lock.lock"], []),
    ):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(rf"""() => {{
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({{ cooldown: {cooldown} }});
              window.hass = mkHass({{}});
              window.calls = [];
              window.toasts = [];
              el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              let rejectLock;
              window.rejectLock = () => rejectLock({{ code: 8070 }});
              hass.callService = (d, s) => {{
                calls.push(`${{d}}.${{s}}`);
                if (s === 'lock') {{
                  return new Promise((_, reject) => {{ rejectLock = reject; }});
                }}
                return Promise.resolve();
              }};
              el.hass = hass;
              el._onAction('lock');
            }}""")
            page.clock.run_for(wait_ms)
            page.evaluate(newer)
            page.evaluate("() => rejectLock()")
            page.clock.run_for(10000)
            assert page.evaluate("calls") == calls, (cooldown, newer)
            assert page.evaluate("toasts") == toasts, (cooldown, newer)

    # With cooldown: 0, Refresh Data taking the gate must still let Lock retry.
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ cooldown: 0 });
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let rejectLock;
          let locks = 0;
          window.rejectLock = () => rejectLock({ code: 8070 });
          hass.callService = (d, s, data) => {
            const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
            calls.push(`${d}.${s}:${suffix}`);
            if (s === 'lock' && ++locks === 1) {
              return new Promise((_, reject) => { rejectLock = reject; });
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('lock');
        }""")
        page.clock.run_for(50)
        page.locator("geely-card [data-act='refresh']").click()
        page.evaluate("() => rejectLock()")
        page.clock.run_for(100)
        assert page.evaluate("calls") == [
            "lock.lock:doors",
            "button.press:refresh_data",
            "lock.lock:doors",
        ]
        assert page.evaluate("toasts") == []


def test_waiting_busy_retry_is_dropped_while_driving_or_after_a_car_change():
    """A waiting busy retry is not sent if the car starts moving or the card
    switches cars. Driving is said with a toast, as Lock must not vanish
    without a word; a card that now shows another car drops it quietly."""
    for interrupt, toasts in (
        ("hass.states['sensor.car_speed'].state = '40'; el.hass = {...hass};",
         ["Geely: Lock was not retried: the car is being driven"]),
        ("el.setConfig({ prefix: 'fleet_b' });", []),
    ):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""() => {
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({ prefix: 'car' });
              window.hass = mkHass({});
            """ + _two_more_cars() + r"""
              window.calls = [];
              window.toasts = [];
              el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              let locks = 0;
              hass.callService = (d, s) => {
                calls.push(s);
                if (s === 'lock' && ++locks === 1) {
                  return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
                }
                return Promise.resolve();
              };
              el.hass = hass;
              el.shadowRoot.querySelector('[data-act="lock"]').click();
            }""")
            page.clock.run_for(3500)
            page.evaluate(interrupt)
            page.clock.run_for(4000)
            assert page.evaluate("calls") == ["lock"], interrupt
            assert page.evaluate("toasts") == toasts, interrupt


def test_cross_card_newer_command_drops_earlier_cards_waiting_busy_retry():
    """Two cards bound to the same vehicle device (with different configured
    prefixes, both with and without a registered battery entity) share command
    sequencing: Lock refused busy on compact followed by Unlock on full must
    drop Lock's retry with a toast."""
    for register_battery in (True, False):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(rf"""() => {{
              window.compact = document.createElement('geely-card-compact');
              window.full = document.createElement('geely-card');
              document.body.append(compact, full);
              compact.setConfig({{ prefix: 'car' }});
              full.setConfig({{ prefix: 'shortened' }});
              window.hass = mkHass({{}});
              if ({str(register_battery).lower()}) {{
                hass.states['sensor.shortened_battery'] = hass.states['sensor.car_battery'];
                hass.entities['sensor.shortened_battery'] = {{ platform: 'geely_connect', device_id: 'd' }};
              }} else {{
                delete hass.entities['sensor.car_battery'];
              }}
              hass.entities['lock.car_doors'] = {{ platform: 'geely_connect', device_id: 'd' }};
              window.calls = [];
              window.toasts = [];
              compact.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              let locks = 0;
              hass.callService = (d, s) => {{
                calls.push(`${{d}}.${{s}}`);
                if (s === 'lock' && ++locks === 1) {{
                  return new Promise((_, reject) => setTimeout(() => reject({{ code: 8070 }}), 300));
                }}
                return Promise.resolve();
              }};
              compact.hass = hass;
              full.hass = hass;
              compact._onAction('lock');
            }}""")
            page.clock.run_for(4000)
            page.evaluate("""() => {
              const at = performance.now();
              full._onAction('unlock', false, at);
              full._onAction('unlock', false, at + 600);
            }""")
            page.clock.run_for(5000)
            assert page.evaluate("calls") == ["lock.lock", "lock.unlock"]
            assert page.evaluate("toasts") == [
                "Geely: Lock was not retried: another command was sent"
            ]


def test_zero_cooldown_temperature_still_retries_after_climate_turn_on():
    """With cooldown: 0, set_temperature followed by climate turn_on before
    a late 8070 refusal arrives must still retry temperature (matching #117)."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ cooldown: 0 });
          window.hass = mkHass({ climate: 'off' });
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let rejectTemp;
          let temps = 0;
          window.rejectTemp = () => rejectTemp({ code: 8070 });
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            if (s === 'set_temperature' && ++temps === 1) {
              return new Promise((_, reject) => { rejectTemp = reject; });
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('tempup');
        }""")
        page.clock.run_for(1200)
        page.evaluate("() => el._onAction('climate')")
        page.evaluate("() => rejectTemp()")
        page.clock.run_for(100)
        assert page.evaluate("calls") == [
            "climate.set_temperature",
            "climate.turn_on",
            "climate.set_temperature",
        ]
        assert page.evaluate("toasts") == []


def test_a_slow_refresh_still_does_not_block_a_car_retry():
    """A slow Refresh Data call that answers while a car-command retry is
    waiting starts a cooldown that still belongs to Refresh and must not
    block the retry."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let rejectLock;
          let resolveRefresh;
          let locks = 0;
          window.rejectLock = () => rejectLock({ code: 8070 });
          window.resolveRefresh = () => resolveRefresh();
          hass.callService = (d, s, data) => {
            const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
            calls.push(`${d}.${s}:${suffix}`);
            if (s === 'lock' && ++locks === 1) {
              return new Promise((_, reject) => { rejectLock = reject; });
            }
            if (s === 'press' && suffix === 'refresh_data') {
              return new Promise((resolve) => { resolveRefresh = resolve; });
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('lock');
        }""")
        # Refresh at 3.5 s, past Lock's hold; Lock refused busy at 4.0 s
        # (retry due at 10.0 s); Refresh answers at 9.0 s (held to 12.0 s).
        page.clock.run_for(3500)
        page.evaluate("() => el._onAction('refresh')")
        page.clock.run_for(500)
        page.evaluate("() => rejectLock()")
        page.clock.run_for(5000)
        page.evaluate("() => resolveRefresh()")
        page.clock.run_for(1500)
        assert page.evaluate("calls") == [
            "lock.lock:doors",
            "button.press:refresh_data",
            "lock.lock:doors",
        ]
        assert page.evaluate("toasts") == []


def test_disconnect_and_reattach_preserve_waiting_busy_retry():
    """Lovelace detaches and reattaches cached views: removing a card while a
    busy retry is waiting (with or without reattaching before it comes due)
    must still fire the retry at 6.3 s."""
    for reattach_at in (None, 2000):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""() => {
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({});
              window.hass = mkHass({});
              window.calls = [];
              window.toasts = [];
              const start = Date.now();
              el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              let locks = 0;
              hass.callService = (d, s) => {
                calls.push([s, Date.now() - start]);
                if (s === 'lock' && ++locks === 1) {
                  return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
                }
                return Promise.resolve();
              };
              el.hass = hass;
              el.shadowRoot.querySelector('[data-act="lock"]').click();
            }""")
            # Lock refused busy at 0.3 s; card removed at 1.0 s.
            page.clock.run_for(1000)
            page.evaluate("() => el.remove()")
            if reattach_at is not None:
                page.clock.run_for(reattach_at - 1000)
                page.evaluate("() => document.body.append(el)")
                # Visual hold from the busy refusal runs until 3.3 s.
                assert page.locator("geely-card [data-act='find']").is_disabled()
                page.clock.run_for(1300)  # t = 3.3 s
                assert page.locator("geely-card [data-act='find']").is_enabled()
                page.clock.run_for(3000)  # t = 6.3 s
            else:
                page.clock.run_for(5300)  # t = 6.3 s
            assert page.evaluate("calls") == [["lock", 0], ["lock", 6300]], reattach_at
            assert page.evaluate("toasts") == [], reattach_at


def test_disconnect_and_reattach_keep_active_cooldown_hold():
    """Lock answered at 0.5 s, card removed at 1.0 s and back at 1.5 s, Find
    tapped at 2.0 s: Find stays held until the 3.5 s cooldown ends, then
    controls re-enable."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          const start = Date.now();
          hass.callService = (d, s, data) => {
            const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
            calls.push([suffix === 'find_car' ? 'find' : s, Date.now() - start]);
            if (s === 'lock') {
              return new Promise((resolve) => setTimeout(resolve, 500));
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el.shadowRoot.querySelector('[data-act="lock"]').click();
        }""")
        page.clock.run_for(1000)  # t = 1.0 s (answered at 0.5 s, cooldown ends at 3.5 s)
        page.evaluate("() => el.remove()")
        page.clock.run_for(500)   # t = 1.5 s
        page.evaluate("() => document.body.append(el)")
        page.clock.run_for(500)   # t = 2.0 s
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.evaluate("() => el._onAction('find')")
        assert page.evaluate("calls") == [["lock", 0]]
        page.clock.run_for(1499)  # t = 3.499 s
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.clock.run_for(1)     # t = 3.5 s
        assert page.locator("geely-card [data-act='find']").is_enabled()


def test_disconnect_and_reattach_keep_the_hold_until_answer_plus_cooldown():
    """Lock in flight for 2.5 s, card removed at 0.5 s and back at 1.0 s, Find
    tapped at 1.5 s: Find stays held until Lock answers (2.5 s) plus its
    cooldown (5.5 s)."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          const start = Date.now();
          hass.callService = (d, s, data) => {
            const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
            calls.push([suffix === 'find_car' ? 'find' : s, Date.now() - start]);
            if (s === 'lock') {
              return new Promise((resolve) => setTimeout(resolve, 2500));
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el.shadowRoot.querySelector('[data-act="lock"]').click();
        }""")
        page.clock.run_for(500)   # t = 0.5 s
        page.evaluate("() => el.remove()")
        page.clock.run_for(500)   # t = 1.0 s
        page.evaluate("() => document.body.append(el)")
        page.clock.run_for(500)   # t = 1.5 s
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.evaluate("() => el._onAction('find')")
        assert page.evaluate("calls") == [["lock", 0]]
        page.clock.run_for(3999)  # t = 5.499 s (answered at 2.5 s, cooldown ends at 5.5 s)
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.evaluate("() => el._onAction('find')")
        assert page.evaluate("calls") == [["lock", 0]]
        page.clock.run_for(1)     # t = 5.5 s
        assert page.locator("geely-card [data-act='find']").is_enabled()


def test_reattaching_card_after_cooldown_expires_restores_buttons():
    """Detaching a card during a settled command's cooldown and reattaching
    after the cooldown expires (with unchanged hass) leaves controls enabled."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          hass.callService = () => Promise.resolve();
          el.hass = hass;
          el._onAction('lock');
        }""")
        assert page.locator("geely-card [data-act='find']").is_disabled()
        page.clock.run_for(1000)  # t = 1.0 s (cooldown ends at 3.0 s)
        page.evaluate("() => el.remove()")
        page.clock.run_for(2500)  # t = 3.5 s (past cooldown expiry while detached)
        page.evaluate("() => document.body.append(el)")
        assert page.locator("geely-card [data-act='find']").is_enabled()


def test_disconnect_before_temperature_busy_refusal_still_retries():
    """A temperature request sent before disconnect whose 8070 busy refusal
    arrives after disconnect must still retry (matching origin/main)."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let rejectTemp;
          let temps = 0;
          window.rejectTemp = () => rejectTemp({ code: 8070 });
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            if (s === 'set_temperature' && ++temps === 1) {
              return new Promise((_, reject) => { rejectTemp = reject; });
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('tempup');
        }""")
        page.clock.run_for(1200)  # sent before disconnect
        assert page.evaluate("calls") == ["climate.set_temperature"]
        page.evaluate("() => el.remove()")
        page.evaluate("() => rejectTemp()")
        page.clock.run_for(6000)
        assert page.evaluate("calls") == [
            "climate.set_temperature",
            "climate.set_temperature",
        ]
        assert page.evaluate("toasts") == []


def test_localized_retry_dropped_toasts():
    """Retry-dropped toasts use label-first phrasing in Thai, Italian,
    Bulgarian, Portuguese and Hebrew."""
    cases = (
        ("th", "Geely: ล็อก: ไม่ได้ลองใหม่ เพราะมีการส่งคำสั่งอื่นไปแล้ว"),
        ("it", "Geely: Blocca: nessun nuovo tentativo, è stato inviato un altro comando"),
        ("bg", "Geely: Заключи: без повторен опит, защото е изпратена друга команда"),
        ("pt", "Geely: Travar: sem nova tentativa, pois outro comando foi enviado"),
        ("he", "Geely: נעילה: הפקודה לא בוצעה ולא תישלח שוב מעצמה, כי נשלחה פקודה אחרת"),
    )
    for lang, expected_toast in cases:
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(rf"""() => {{
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({{}});
              window.hass = mkHass({{}});
              hass.locale = {{ language: {lang!r} }};
              window.calls = [];
              window.toasts = [];
              el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              let locks = 0;
              hass.callService = (d, s) => {{
                calls.push(`${{d}}.${{s}}`);
                if (s === 'lock' && ++locks === 1) {{
                  return new Promise((_, reject) => setTimeout(() => reject({{ code: 8070 }}), 300));
                }}
                return Promise.resolve();
              }};
              el.hass = hass;
              el._onAction('lock');
            }}""")
            page.clock.run_for(4000)
            page.evaluate("""() => {
              const at = performance.now();
              el._onAction('unlock', false, at);
              el._onAction('unlock', false, at + 600);
            }""")
            page.clock.run_for(3000)
            assert page.evaluate("calls") == ["lock.lock", "lock.unlock"], lang
            assert page.evaluate("toasts") == [expected_toast], lang


def test_superseded_retry_on_detached_card_still_notifies_dashboard():
    """If card A gets a busy refusal, is detached on a Lovelace view switch,
    and card B sends a newer command for the same car that undoes it, the
    retry-dropped toast must still reach the connected dashboard host
    (<home-assistant> or body)."""
    for with_ha_host in (True, False):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(rf"""() => {{
              const host = {str(with_ha_host).lower()}
                ? document.createElement('home-assistant')
                : document.body;
              if (host !== document.body) document.body.append(host);
              window.toasts = [];
              host.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              window.cardA = document.createElement('geely-card');
              window.cardB = document.createElement('geely-card');
              host.append(cardA, cardB);
              cardA.setConfig({{ prefix: 'car' }});
              cardB.setConfig({{ prefix: 'car' }});
              window.hass = mkHass({{}});
              window.calls = [];
              let locks = 0;
              hass.callService = (d, s) => {{
                calls.push(`${{d}}.${{s}}`);
                if (s === 'lock' && ++locks === 1) {{
                  return new Promise((_, reject) => setTimeout(() => reject({{ code: 8070 }}), 300));
                }}
                return Promise.resolve();
              }};
              cardA.hass = hass;
              cardB.hass = hass;
              cardA._onAction('lock');
            }}""")
            page.clock.run_for(1000)  # Lock refused at 0.3 s; detach card A at 1.0 s
            page.evaluate("() => cardA.remove()")
            page.clock.run_for(3000)  # t = 4.0 s: Unlock sent from card B
            page.evaluate("""() => {
              const at = performance.now();
              cardB._onAction('unlock', false, at);
              cardB._onAction('unlock', false, at + 600);
            }""")
            page.clock.run_for(3000)  # t = 7.0 s: Lock's 6.3 s retry comes due
            assert page.evaluate("calls") == ["lock.lock", "lock.unlock"], with_ha_host
            assert page.evaluate("toasts") == [
                "Geely: Lock was not retried: another command was sent"
            ], with_ha_host


def test_detached_card_rechecks_dashboard_hass_before_retrying_while_driving():
    """If a card is detached after a busy refusal and only the dashboard
    (<home-assistant>.hass) receives a driving update — whether the card stays
    detached or is reattached before its own hass push, and even if the speed
    sensor was renamed in the registry during the wait — the delayed retry must
    read the dashboard's live hass, and abort with a toast."""
    for reattach, rename_speed in (
        (False, False),
        (True, False),
        (False, True),
        (True, True),
    ):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""() => {
              window.ha = document.createElement('home-assistant');
              document.body.append(ha);
              window.toasts = [];
              ha.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              window.el = document.createElement('geely-card');
              ha.append(el);
              el.setConfig({ prefix: 'car' });
              window.hass = mkHass({});
              window.calls = [];
              let locks = 0;
              hass.callService = (d, s) => {
                calls.push(`${d}.${s}`);
                if (s === 'lock' && ++locks === 1) {
                  return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
                }
                return Promise.resolve();
              };
              ha.hass = hass;
              el.hass = hass;
              el._onAction('lock');
            }""")
            page.clock.run_for(1000)  # Lock refused at 0.3 s; detach card at 1.0 s
            page.evaluate(rf"""() => {{
              el.remove();
              // Only <home-assistant>.hass updates; the card keeps its parked snapshot.
              const drivingStates = Object.assign({{}}, hass.states);
              const drivingEntities = Object.assign({{}}, hass.entities);
              if ({str(rename_speed).lower()}) {{
                delete drivingStates['sensor.car_speed'];
                drivingStates['sensor.custom_speed'] = Object.assign(
                  {{}}, hass.states['sensor.car_speed'],
                  {{ entity_id: 'sensor.custom_speed', state: '40' }},
                );
                drivingEntities['sensor.custom_speed'] = {{
                  platform: 'geely_connect', device_id: 'd',
                }};
              }} else {{
                drivingStates['sensor.car_speed'] = Object.assign(
                  {{}}, hass.states['sensor.car_speed'], {{ state: '40' }},
                );
              }}
              ha.hass = Object.assign({{}}, hass, {{
                states: drivingStates,
                entities: drivingEntities,
              }});
              if ({str(reattach).lower()}) ha.append(el);
            }}""")
            page.clock.run_for(6000)  # past 6.3 s retry time
            assert page.evaluate("calls") == ["lock.lock"], (reattach, rename_speed)
            assert page.evaluate("toasts") == [
                "Geely: Lock was not retried: the car is being driven"
            ], (reattach, rename_speed)


def test_detached_temperature_retry_is_superseded_by_climate_off_on_another_card():
    """Climate Off on card B for the same vehicle must cancel both an unsettled
    temperature dial and a waiting busy temperature retry on card A (even when
    card A is detached), with no extra call and no toast."""
    for settled_before_off in (True, False):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""() => {
              window.ha = document.createElement('home-assistant');
              document.body.append(ha);
              window.toasts = [];
              ha.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              window.cardA = document.createElement('geely-card');
              window.cardB = document.createElement('geely-card');
              ha.append(cardA, cardB);
              cardA.setConfig({ prefix: 'car' });
              cardB.setConfig({ prefix: 'car' });
              window.hass = mkHass({ climate: 'heat_cool' });
              window.calls = [];
              let temps = 0;
              hass.callService = (d, s, data) => {
                calls.push(`${d}.${s}:${data && data.temperature != null ? data.temperature : ''}`);
                if (s === 'set_temperature' && ++temps === 1) {
                  return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
                }
                return Promise.resolve();
              };
              ha.hass = hass;
              cardA.hass = hass;
              cardB.hass = hass;
              cardA._onAction('tempup');
            }""")
            if settled_before_off:
                page.clock.run_for(1200)  # dial settles and sends set_temperature(22.5)
                page.clock.run_for(1000)  # refused busy at 1.5 s; detach card A at 2.2 s
                page.evaluate("() => cardA.remove()")
                page.clock.run_for(2500)  # t = 4.7 s: Climate Off on card B
                page.evaluate("() => cardB._onAction('climate')")
                page.clock.run_for(4000)  # past 7.5 s retry time
                assert page.evaluate("calls") == [
                    "climate.set_temperature:22.5",
                    "climate.turn_off:",
                ]
            else:
                page.clock.run_for(400)   # still debouncing; detach card A and press Off on card B
                page.evaluate("() => { cardA.remove(); cardB._onAction('climate'); }")
                page.clock.run_for(1500)  # past 1.2 s debounce settle
                assert page.evaluate("calls") == ["climate.turn_off:"]
            assert page.evaluate("toasts") == [], settled_before_off


def test_switching_armed_card_between_cars_without_battery_registry_disarms_unlock():
    """If car A and car B both have battery states without battery registry
    entries (both when both locks are registered and when only A is
    registered), switching an armed card from A to B must disarm Unlock so B's
    first press sends nothing and B's second press targets B. The arm is aged
    past the confirm gap first: otherwise the press after the switch would be
    ignored as half of a double tap, whatever the switch did."""
    for register_b_lock in (True, False):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(rf"""() => {{
              window.el = document.createElement('geely-card');
              document.body.append(el);
              window.hass = mkHass({{}});
              """ + _two_more_cars() + rf"""
              delete hass.entities['sensor.car_battery'];
              delete hass.entities['sensor.fleet_b_battery'];
              hass.entities['lock.car_doors'] = {{ platform: 'geely_connect', device_id: 'dev_a' }};
              if ({str(register_b_lock).lower()}) {{
                hass.entities['lock.fleet_b_doors'] = {{ platform: 'geely_connect', device_id: 'dev_b' }};
              }} else {{
                delete hass.entities['lock.fleet_b_doors'];
              }}
              window.calls = [];
              hass.callService = (d, s, data) => {{
                calls.push(`${{d}}.${{s}}:${{data && data.entity_id}}`);
                return Promise.resolve();
              }};
              el.setConfig({{ prefix: 'car' }});
              el.hass = hass;
              el._ensureMap();
              el._onAction('unlock');
            }}""")
            page.clock.run_for(600)
            page.evaluate("""() => {
              el.setConfig({ prefix: 'fleet_b' });
              el._onAction('unlock');
            }""")
            assert page.evaluate("calls") == [], register_b_lock
            page.clock.run_for(600)
            page.evaluate("() => el._onAction('unlock')")
            assert page.evaluate("calls") == ["lock.unlock:lock.fleet_b_doors"], register_b_lock


def test_overlapping_prefix_switch_disarms_unlock_when_only_longer_prefix_is_registered():
    """With overlapping prefixes `fleet` and `fleet_b` that both have strict
    battery states, a loose prefix match on `lock.fleet_b_doors` must not
    prove `fleet` is the same vehicle as `fleet_b`: switching from `fleet`
    to `fleet_b` must disarm Unlock. The arm is aged past the confirm gap
    first, so the press after the switch would confirm it if it survived."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          window.hass = mkHass({});
          """ + _two_more_cars() + r"""
          hass.states['sensor.fleet_battery'] = Object.assign({}, hass.states['sensor.car_battery'], { entity_id: 'sensor.fleet_battery' });
          hass.states['lock.fleet_doors'] = Object.assign({}, hass.states['lock.car_doors'], { entity_id: 'lock.fleet_doors' });
          hass.entities = {
            'lock.fleet_b_doors': { platform: 'geely_connect', device_id: 'dev_b' },
          };
          window.calls = [];
          hass.callService = (d, s, data) => {
            calls.push(`${d}.${s}:${data && data.entity_id}`);
            return Promise.resolve();
          };
          el.setConfig({ prefix: 'fleet' });
          el.hass = hass;
          el._ensureMap();
          el._onAction('unlock');
        }""")
        page.clock.run_for(600)
        page.evaluate("""() => {
          el.setConfig({ prefix: 'fleet_b' });
          el._onAction('unlock');
        }""")
        assert page.evaluate("calls") == []
        page.clock.run_for(600)
        page.evaluate("() => el._onAction('unlock')")
        assert page.evaluate("calls") == ["lock.unlock:lock.fleet_b_doors"]


def test_cards_share_what_was_sent_through_home_assistants_connection():
    """In Home Assistant every card on a page gets its own `hass` object but
    the same `hass.connection`, and that is what the cards share what they
    sent through. With a shared connection and a separate callService each,
    Lock refused busy on one card is dropped with a toast once the other card
    sends Unlock. With no connection and separate callService functions,
    nothing is shared, and the retry goes out."""
    for shared, calls, toasts in (
        (True, ["lock.lock", "lock.unlock"],
         ["Geely: Lock was not retried: another command was sent"]),
        (False, ["lock.lock", "lock.unlock", "lock.lock"], []),
    ):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""(shared) => {
              window.toasts = [];
              window.calls = [];
              const base = mkHass({});
              const connection = shared ? {} : undefined;
              let locks = 0;
              const service = () => (d, s) => {
                calls.push(`${d}.${s}`);
                if (s === 'lock' && ++locks === 1) {
                  return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
                }
                return Promise.resolve();
              };
              const cards = ['geely-card', 'geely-card-compact'].map((tag) => {
                const el = document.createElement(tag);
                document.body.append(el);
                el.setConfig({ prefix: 'car' });
                el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
                el.hass = { ...base, connection, callService: service() };
                return el;
              });
              [window.cardA, window.cardB] = cards;
              cardA._onAction('lock');
            }""", shared)
            page.clock.run_for(4000)
            page.evaluate("""() => {
              const at = performance.now();
              cardB._onAction('unlock', false, at);
              cardB._onAction('unlock', false, at + 600);
            }""")
            page.clock.run_for(3000)
            assert page.evaluate("calls") == calls, shared
            assert page.evaluate("toasts") == toasts, shared


def test_a_held_tab_on_the_expandable_car_moves_on():
    """The picture that opens the full card in a pop-up must not swallow a
    held Tab: only a repeated Enter or Space is dropped."""
    got = _evaluate("""() => {
      const el = document.createElement('geely-card-compact');
      document.body.append(el);
      el.setConfig({});
      el.hass = mkHass({});
      const wrap = el.shadowRoot.querySelector('.carwrap.expandable');
      if (!wrap) return 'no expandable picture';
      const ev = new KeyboardEvent('keydown', {
        key: 'Tab', repeat: true, bubbles: true, cancelable: true, composed: true,
      });
      wrap.dispatchEvent(ev);
      return ev.defaultPrevented;
    }""")
    assert got is False, got


def test_a_temperature_retry_does_not_give_up_a_newer_locks_retry():
    """Temperature refused busy on one card, then Lock refused busy on
    another for the same car. The temperature's retry is the owner's older
    command, not a newer one: Lock's retry still goes out, without a toast."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.toasts = [];
          window.calls = [];
          const base = mkHass({});
          const connection = {};
          const seen = {};
          const service = () => (d, s) => {
            calls.push(`${d}.${s}`);
            seen[s] = (seen[s] || 0) + 1;
            if (seen[s] === 1) return Promise.reject({ code: 8070 });
            return Promise.resolve();
          };
          const cards = ['geely-card', 'geely-card-compact'].map((tag) => {
            const el = document.createElement(tag);
            document.body.append(el);
            el.setConfig({ prefix: 'car' });
            el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
            el.hass = { ...base, connection, callService: service() };
            return el;
          });
          [window.cardA, window.cardB] = cards;
          cardA._onAction('tempup');
        }""")
        # The dial settles and is refused at 1.1 s (retry at 7.1 s); Lock is
        # refused at 2.0 s (retry at 8.0 s).
        page.clock.run_for(2000)
        page.evaluate("() => cardB._onAction('lock')")
        page.clock.run_for(7000)
        assert page.evaluate("calls") == [
            "climate.set_temperature", "lock.lock",
            "climate.set_temperature", "lock.lock",
        ]
        assert page.evaluate("toasts") == []


def test_changing_cars_closes_the_windows_menu_and_the_popup():
    """The windows menu, armed on one car, and the pop-up cached for it must
    not carry over to the car the card is changed to: the menu closes with
    nothing sent, and the pop-up opens again for the new car."""
    with _keyboard_page() as page:
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card-compact');
          document.body.append(el);
          el.setConfig({ prefix: 'car' });
          window.hass = mkHass({ covers: { windows: 'open', windowsPos: 50 } });
        """ + _two_more_cars() + r"""
          el.hass = hass;
          el._onAction('windows_menu');
          document.querySelector('dialog[open] .win-menu button').click();
          el._openFullCard();
        }""")
        assert page.evaluate("document.querySelector('dialog[open] .win-menu button').textContent") == "sure?"
        page.evaluate("() => el.setConfig({ prefix: 'fleet_b' })")
        page.wait_for_timeout(50)
        got = page.evaluate("""() => {
          const menus = document.querySelectorAll('dialog .win-menu').length;
          const popup = el._expandDialog;
          el._openFullCard();
          return { menus, popup, prefix: el._expandCard._prefix,
                   calls: hass.serviceCalls.length };
        }""")
        assert got == {"menus": 0, "popup": None, "prefix": "fleet_b", "calls": 0}, got


def test_a_command_held_for_a_press_goes_nowhere_once_the_card_changes_cars():
    """A command sent in the middle of a press on the card waits for the
    press to end (_afterPress). The card changed to another car meanwhile,
    it is not sent: not to the car it was sent for, which the card no
    longer shows, and not to the new one."""
    with _keyboard_page() as page:
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ prefix: 'car' });
          window.hass = mkHass({});
        """ + _two_more_cars() + r"""
          el.hass = hass;
          el.shadowRoot.querySelector('[data-act="find"]').dispatchEvent(
            new PointerEvent('pointerdown', { bubbles: true, composed: true }));
          window.out = [];
          el._call('lock', 'lock', 'doors').then((o) => out.push(String(o)));
          el.setConfig({ prefix: 'fleet_b' });
          window.dispatchEvent(new PointerEvent('pointercancel'));
        }""")
        page.wait_for_timeout(100)
        got = page.evaluate("() => ({ calls: hass.serviceCalls.length, out })")
        assert got == {"calls": 0, "out": ["Symbol(not sent)"]}, got


def test_the_old_cars_answer_does_not_hold_the_new_cars_controls():
    """A slow Refresh on one car answers after the card was changed to
    another: the new car's controls are not held for the old one's cooldown."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ prefix: 'car' });
          window.hass = mkHass({});
        """ + _two_more_cars() + r"""
          window.calls = [];
          hass.callService = (d, s, data) => {
            calls.push(`${s}:${data.entity_id}`);
            if (s === 'press') return new Promise((resolve) => setTimeout(resolve, 4000));
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('refresh');
        }""")
        page.clock.run_for(3500)
        page.evaluate("() => el.setConfig({ prefix: 'fleet_b' })")
        page.clock.run_for(600)  # the old car's Refresh answers at 4.0 s
        assert page.locator("geely-card [data-act='lock']").is_enabled()
        page.locator("geely-card [data-act='lock']").click()
        assert page.evaluate("calls") == [
            "press:button.car_refresh_data", "lock:lock.fleet_b_doors"]


def test_a_retry_held_back_by_an_older_retry_waits_if_it_secures_and_says_so_if_not():
    """On one card: temperature refused busy at 1.1 s, then Lock or Find
    refused busy at 4.3 s. The temperature's retry goes out at 7.1 s and
    answers at 8.9 s, holding the controls through 11.9 s, so the second
    command's retry, due at 10.3 s, cannot go out then. A Lock waits for
    that hold to end and goes at 11.9 s. A Find must say so rather than
    vanish."""
    for second, calls, toasts in (
        ("lock", ["climate.set_temperature", "lock.lock",
                  "climate.set_temperature", "lock.lock"], []),
        ("find", ["climate.set_temperature", "button.press", "climate.set_temperature"],
         ["Geely: Find was not retried: another command was sent"]),
    ):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""() => {
              window.el = document.createElement('geely-card');
              document.body.append(el);
              el.setConfig({});
              window.hass = mkHass({});
              window.calls = [];
              window.toasts = [];
              el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
              const seen = {};
              hass.callService = (d, s) => {
                calls.push(`${d}.${s}`);
                seen[s] = (seen[s] || 0) + 1;
                if (seen[s] === 1) return Promise.reject({ code: 8070 });
                return new Promise((resolve) => setTimeout(resolve, 1800));
              };
              el.hass = hass;
              el._onAction('tempup');
            }""")
            page.clock.run_for(4300)
            page.evaluate(f"() => el._onAction({second!r})")
            page.clock.run_for(7500)  # t = 11.8 s: the hold has not ended
            assert page.evaluate("calls") == calls[:3], second
            page.clock.run_for(500)  # t = 12.3 s
            assert page.evaluate("calls") == calls, second
            assert page.evaluate("toasts") == toasts, second


def test_a_newer_find_refused_for_good_does_not_give_up_a_slow_lock():
    """Lock is slow to answer. A newer Find is refused busy, retried, and
    refused for good, with its own toast. When Lock's own busy refusal
    arrives after it, the Lock still gets its retry: a Find would not undo
    it, and giving it up would leave the car open."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let finds = 0;
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            if (s === 'lock') {
              return new Promise((_, reject) => { window.rejectLock = reject; });
            }
            return Promise.reject(++finds === 1 ? { code: 8070 } : { message: 'rejected' });
          };
          el.hass = hass;
          el._onAction('lock');
        }""")
        page.clock.run_for(3500)
        page.evaluate("() => { el._call('button', 'press', 'find_car').catch(() => {}); }")
        page.clock.run_for(6100)  # Find's retry is refused at 9.5 s
        page.evaluate("() => rejectLock({ code: 8070 })")
        page.clock.run_for(5900)  # t = 15.5 s: Lock's retry is due at 15.6 s
        assert page.evaluate("calls") == ["lock.lock", "button.press", "button.press"]
        page.clock.run_for(1100)
        assert page.evaluate("calls") == [
            "lock.lock", "button.press", "button.press", "lock.lock"]
        assert page.evaluate("toasts") == ["Geely: rejected"]


def test_a_lock_given_up_for_an_unlock_the_car_also_refused_says_so():
    """Lock is refused busy on card A; an Unlock confirmed on card B is
    refused busy too (sent as the confirmed press sends it) and, opening the
    car, is not retried. The Lock is given
    up all the same (it would land on an Unlock the owner pressed later), and
    both toasts show: the Unlock's answer, and that the Lock will not come."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.a = document.createElement('geely-card');
          window.b = document.createElement('geely-card');
          document.body.append(a, b);
          a.setConfig({}); b.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          document.body.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            return new Promise((_, reject) => setTimeout(
              () => reject({ message: 'the last request has not yet been executed' }), 300));
          };
          a.hass = hass; b.hass = hass;
          a._onAction('lock');
        }""")
        page.clock.run_for(4000)
        page.evaluate("() => { b._open('lock', 'unlock', 'doors').catch(() => {}); }")
        page.clock.run_for(6000)
        assert page.evaluate("calls") == ["lock.lock", "lock.unlock"]
        assert page.evaluate("toasts") == [
            "Geely: Unlock was not carried out: the car is still busy with the previous command."
            " Try again in about a minute",
            "Geely: Lock was not retried: another command was sent"]


def test_the_old_cars_refused_temperature_does_not_clear_the_new_cars_dial():
    """Car A's temperature is refused after the card was changed to car B
    and B's stepper tapped: B's number stays, and is sent to B."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({ prefix: 'car' });
          window.hass = mkHass({});
        """ + _two_more_cars() + r"""
          hass.states['climate.fleet_b_climate'].attributes = {
            ...hass.states['climate.car_climate'].attributes };
          window.calls = [];
          hass.callService = (d, s, data) => {
            calls.push(`${data.entity_id}:${data.temperature}`);
            if (data.entity_id === 'climate.car_climate') {
              return new Promise((_, reject) => setTimeout(() => reject({ message: 'rejected' }), 900));
            }
            return Promise.resolve();
          };
          el.hass = hass;
          el._onAction('tempup');
        }""")
        page.clock.run_for(1500)  # A's dial sent at 1.1 s, refused at 2.0 s
        page.evaluate("() => { el.setConfig({ prefix: 'fleet_b' }); el._onAction('tempup'); }")
        page.clock.run_for(1500)
        calls = page.evaluate("calls")
        assert len(calls) == 2 and calls[0].startswith("climate.car_climate:"), calls
        assert calls[1].startswith("climate.fleet_b_climate:"), calls


def test_a_lock_refused_before_the_registry_arrives_gives_way_to_a_later_unlock():
    """With `prefix:` set, a card works before Home Assistant's entity
    registry arrives, and knows the car by its battery sensor until then; after,
    by its device. Lock refused busy before the registry, Unlock confirmed on
    another card after it: Lock's retry must give way, so Unlock is the last
    command the car gets - also when the battery sensor has been renamed, so
    the card's id for it changes when the registry arrives."""
    for renamed in (False, True):
        with _keyboard_page() as page:
            page.clock.install(time=1_000_000)
            page.clock.pause_at(1_001_000)
            page.evaluate(r"""(renamed) => {
              window.toasts = [];
              window.calls = [];
              window.full = mkHass({});
              if (renamed) {
                const st = full.states['sensor.car_battery'];
                delete full.states['sensor.car_battery'];
                full.states['sensor.traction_battery'] = { ...st, entity_id: 'sensor.traction_battery' };
                full.entities['sensor.traction_battery'] = full.entities['sensor.car_battery'];
                delete full.entities['sensor.car_battery'];
              }
              const connection = {};
              let locks = 0;
              const callService = (d, s, data) => {
                calls.push(`${s}:${data.entity_id}`);
                if (s === 'lock' && ++locks === 1) return Promise.reject({ code: 8070 });
                return Promise.resolve();
              };
              window.cards = ['geely-card', 'geely-card-compact'].map((tag) => {
                const el = document.createElement(tag);
                document.body.append(el);
                el.setConfig({ prefix: 'car' });
                el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
                el.hass = { ...full, entities: {}, connection, callService };
                return el;
              });
              window.registry = () => cards.forEach((el) => {
                el.hass = { ...full, connection, callService };
              });
              cards[0]._onAction('lock');
            }""", renamed)
            page.clock.run_for(3500)
            page.evaluate("""() => {
              registry();
              const at = performance.now();
              cards[1]._onAction('unlock', false, at);
              cards[1]._onAction('unlock', false, at + 600);
            }""")
            page.clock.run_for(4000)
            assert page.evaluate("calls") == [
                "lock:lock.car_doors", "unlock:lock.car_doors"], renamed
            assert page.evaluate("toasts") == [
                "Geely: Lock was not retried: another command was sent"], renamed


def test_a_command_to_another_car_does_not_give_up_this_cars_retry():
    """Two cars on one page: Lock on car A refused busy, then Lock on car B.
    B's command says nothing about A, so A's Lock retries, without a toast."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.toasts = [];
          window.calls = [];
          window.hass = mkHass({});
        """ + _two_more_cars() + r"""
          hass.connection = {};
          let first = true;
          hass.callService = (d, s, data) => {
            calls.push(`${s}:${data.entity_id}`);
            if (first) { first = false; return Promise.reject({ code: 8070 }); }
            return Promise.resolve();
          };
          window.cards = ['car', 'fleet_b'].map((prefix) => {
            const el = document.createElement('geely-card');
            document.body.append(el);
            el.setConfig({ prefix });
            el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
            el.hass = hass;
            return el;
          });
          cards[0]._onAction('lock');
        }""")
        page.clock.run_for(3500)
        page.evaluate("() => cards[1]._onAction('lock')")
        page.clock.run_for(3000)
        assert page.evaluate("calls") == [
            "lock:lock.car_doors", "lock:lock.fleet_b_doors", "lock:lock.car_doors"]
        assert page.evaluate("toasts") == []


def _two_cards_one_car(first_refused_kind):
    """Cards A and B on one car and one connection. The first call of
    `first_refused_kind` ("lock" or "close_cover") is refused busy at 0.3 s;
    every other call answers after 0.5 s."""
    return r"""() => {
      window.toasts = [];
      window.calls = [];
      window.hass = mkHass({ covers: { windows: 'open', windowsPos: 50 } });
      document.body.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
      let refused = false;
      hass.callService = (d, s, data) => {
        const suffix = (data && data.entity_id || '').replace(/^[^.]+\.car_/, '');
        calls.push(d === 'button' ? `${d}.${s}:${suffix}` : `${d}.${s}`);
        if (s === '""" + first_refused_kind + r"""' && !refused) {
          refused = true;
          return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
        }
        return new Promise((resolve) => setTimeout(resolve, 500));
      };
      window.a = document.createElement('geely-card');
      window.b = document.createElement('geely-card');
      document.body.append(a, b);
      a.setConfig({}); b.setConfig({});
      a.hass = hass; b.hass = hass;
    }"""


def test_a_lock_gives_way_to_an_unlock_even_with_a_find_sent_after_it():
    """Lock refused busy on card A; card B sends Unlock, then Find. The
    newest command, Find, would not undo a Lock, but the Unlock before it
    would: sent at 6.3 s, the Lock would lock the car the owner unlocked."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(_two_cards_one_car("lock"))
        page.evaluate("() => a._onAction('lock')")
        page.clock.run_for(1000)  # t = 1.0 s: Unlock from B, answered at 1.5 s
        page.evaluate("""() => {
          const at = performance.now();
          b._onAction('unlock', false, at);
          b._onAction('unlock', false, at + 600);
        }""")
        page.clock.run_for(4000)  # t = 5.0 s: B's hold ended at 4.5 s
        page.evaluate("() => b._onAction('find')")
        page.clock.run_for(3000)  # t = 8.0 s
        assert page.evaluate("calls") == [
            "lock.lock", "lock.unlock", "button.press:find_car"]
        assert page.evaluate("toasts") == [
            "Geely: Lock was not retried: another command was sent"]


def test_rapid_warming_after_rapid_cooling_still_gives_the_close_up():
    """Closing the windows refused busy on card A; card B starts rapid
    cooling, which cracks the windows, then rapid warming. The warming is the
    newer preset, but the cooling before it would be undone: the Close is
    given up with a toast."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(_two_cards_one_car("close_cover"))
        page.evaluate("() => a._onAction('windows_close')")
        page.clock.run_for(1000)  # t = 1.0 s: rapid cooling, answered at 1.5 s
        page.evaluate("() => b._onAction('rapidcool')")
        page.clock.run_for(4000)  # t = 5.0 s: B's hold ended at 4.5 s
        page.evaluate("() => b._onAction('rapidheat')")
        page.clock.run_for(3000)  # t = 8.0 s
        assert page.evaluate("calls") == [
            "cover.close_cover", "climate.set_preset_mode", "climate.set_preset_mode"]
        assert page.evaluate("toasts") == [
            "Geely: Close Windows was not retried: another command was sent"]


def test_a_refused_close_still_goes_out_after_a_lock_from_another_card():
    """Closing the windows refused busy on card A, then Lock from card B: the
    Lock does not undo the close, so the windows still close at 6.3 s rather
    than leaving a locked car with its windows open."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(_two_cards_one_car("close_cover"))
        page.evaluate("() => a._onAction('windows_close')")
        page.clock.run_for(1000)
        page.evaluate("() => b._onAction('lock')")
        page.clock.run_for(5200)  # t = 6.2 s
        assert page.evaluate("calls") == ["cover.close_cover", "lock.lock"]
        page.clock.run_for(200)  # t = 6.4 s
        assert page.evaluate("calls") == [
            "cover.close_cover", "lock.lock", "cover.close_cover"]
        assert page.evaluate("toasts") == []


def test_a_lock_waits_again_when_the_hold_it_waited_for_is_renewed():
    """Lock refused busy at 0.3 s; a slow Find from the same card at 4.0 s
    holds the controls until 7.0 s and answers at 6.8 s, which holds them
    again until 9.8 s. The Lock's retry, due at 6.3 s, waits for the first
    hold, finds the second, and goes when that one ends."""
    with _keyboard_page() as page:
        page.clock.install(time=1_000_000)
        page.clock.pause_at(1_001_000)
        page.evaluate(r"""() => {
          window.el = document.createElement('geely-card');
          document.body.append(el);
          el.setConfig({});
          window.hass = mkHass({});
          window.calls = [];
          window.toasts = [];
          el.addEventListener('hass-notification', (ev) => toasts.push(ev.detail.message));
          let locks = 0;
          hass.callService = (d, s) => {
            calls.push(`${d}.${s}`);
            if (s === 'lock' && ++locks === 1) {
              return new Promise((_, reject) => setTimeout(() => reject({ code: 8070 }), 300));
            }
            return new Promise((resolve) => setTimeout(resolve, s === 'press' ? 2800 : 500));
          };
          el.hass = hass;
          el._onAction('lock');
        }""")
        page.clock.run_for(4000)
        page.evaluate("() => el._onAction('find')")
        page.clock.run_for(5700)  # t = 9.7 s
        assert page.evaluate("calls") == ["lock.lock", "button.press"]
        page.clock.run_for(200)  # t = 9.9 s
        assert page.evaluate("calls") == ["lock.lock", "button.press", "lock.lock"]
        assert page.evaluate("toasts") == []
