#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""Stateless CLI that drives one long-lived Firefox through geckodriver + Marionette.

`start` launches Firefox with a throwaway profile in `.ff-profile/`.
It uses the Firefox copy in `.ff-app/Firefox.app` when it exists (see `app-copy`),
else /Applications/Firefox.app. Chrome-layer installs go only into the copy.
Every other command opens a short WebDriver session with
`geckodriver --connect-existing`, does one thing, and ends the session.
The browser stays open between commands.

The harness never touches the user's real Firefox profile.

Parallel runs (harness/run_tests.py) give each test its own instance with these variables:
FF_PROFILE (a profile folder in .ff-profiles/), FF_APP (a Firefox.app clone in .ff-app/)
and FF_MARIONETTE_PORT.

Tests import this file and call `run(...)`: the same commands in-process, with one geckodriver
for all calls. Each command still opens a new WebDriver session, like the CLI.
"""

from __future__ import annotations

import argparse
import atexit
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import warnings
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NoReturn

from app_version import app_version, version_warning

ROOT = Path(__file__).resolve().parent.parent
SYSTEM_APP = Path("/Applications/Firefox.app")
APP_COPY = ROOT / ".ff-app" / "Firefox.app"
PORT = int(os.environ.get("FF_MARIONETTE_PORT", "2829"))
INSTANCES = ROOT / ".ff-profiles"


def instance_profile() -> Path:
    """The throwaway profile: .ff-profile/, or FF_PROFILE (only a folder in .ff-profiles/)."""
    env = os.environ.get("FF_PROFILE")
    if not env:
        return ROOT / ".ff-profile"
    path = Path(env).resolve()
    if path.parent != INSTANCES:
        sys.exit(f"ff: FF_PROFILE must be a folder in {INSTANCES}: {path}")
    return path


PROFILE = instance_profile()
DEFAULT_STATE = ROOT / ".ff-state.json"
STATE = DEFAULT_STATE if PROFILE == ROOT / ".ff-profile" else INSTANCES / f"{PROFILE.name}.state.json"

PREFS = {
    "marionette.port": PORT,
    "toolkit.legacyUserProfileCustomizations.stylesheets": True,
    "devtools.chrome.enabled": True,
    "devtools.debugger.remote-enabled": True,
    "browser.shell.checkDefaultBrowser": False,
    "browser.startup.page": 0,
    "browser.startup.homepage": "about:blank",
    "browser.startup.homepage_override.mstone": "ignore",
    "startup.homepage_welcome_url": "",
    "startup.homepage_welcome_url.additional": "",
    "browser.aboutwelcome.enabled": False,
    "trailhead.firstrun.didSeeAboutWelcome": True,
    "browser.tabs.warnOnClose": False,
    "browser.warnOnQuit": False,
    "browser.sessionstore.resume_from_crash": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "datareporting.policy.firstRunURL": "",
    "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.enabled": False,
    "toolkit.telemetry.unified": False,
    "toolkit.telemetry.archive.enabled": False,
    "app.normandy.enabled": False,
    "app.shield.optoutstudies.enabled": False,
    "app.update.auto": False,
    "app.update.disabledForTesting": True,
    "browser.newtabpage.activity-stream.feeds.telemetry": False,
    "browser.newtabpage.activity-stream.telemetry": False,
    "browser.ping-centre.telemetry": False,
    "extensions.pocket.enabled": False,
}

MODIFIERS = {
    "cmd": "COMMAND",
    "command": "COMMAND",
    "meta": "META",
    "accel": "COMMAND",
    "ctrl": "CONTROL",
    "control": "CONTROL",
    "macctrl": "CONTROL",
    "alt": "ALT",
    "option": "ALT",
    "opt": "ALT",
    "shift": "SHIFT",
}
NAMED_KEYS = {
    "enter": "ENTER",
    "return": "RETURN",
    "esc": "ESCAPE",
    "escape": "ESCAPE",
    "tab": "TAB",
    "space": "SPACE",
    "backspace": "BACKSPACE",
    "delete": "DELETE",
    "up": "ARROW_UP",
    "down": "ARROW_DOWN",
    "left": "ARROW_LEFT",
    "right": "ARROW_RIGHT",
    "home": "HOME",
    "end": "END",
    "pageup": "PAGE_UP",
    "pagedown": "PAGE_DOWN",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}


def die(msg: str, code: int = 1) -> NoReturn:
    print(f"ff: {msg}", file=sys.stderr)
    sys.exit(code)


def read_state() -> dict | None:
    try:
        return json.loads(STATE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def pid_alive(pid: int) -> bool:
    # A Firefox started by `run("start")` is a child of this process: reap it, or it stays as a zombie.
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def default_app() -> Path:
    if env := os.environ.get("FF_APP"):
        return Path(env).resolve()
    return APP_COPY if APP_COPY.exists() else SYSTEM_APP


def test_app() -> Path:
    """The Firefox copy for the chrome layer: FF_APP, else .ff-app/Firefox.app."""
    return Path(os.environ["FF_APP"]).resolve() if os.environ.get("FF_APP") else APP_COPY


def binary(app: Path) -> Path:
    return app / "Contents" / "MacOS" / "firefox"


def running_binary() -> Path:
    state = read_state()
    return Path(state["binary"]) if state and "binary" in state else binary(default_app())


def find_pid(firefox: Path | None = None) -> int | None:
    """Find the main Firefox process that uses our profile.

    Firefox can apply a staged update at launch and relaunch itself under a
    new pid, so the Popen pid is not reliable.
    """
    # The end anchor: .ff-profile must not match .ff-profiles/<name>.
    pattern = f"{re.escape(str(firefox or running_binary()))} .*--profile {re.escape(str(PROFILE))}( |$)"
    out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


def write_profile(in_process_extensions: bool = False, restore_session: bool = False) -> None:
    PROFILE.mkdir(exist_ok=True)
    # Always write this pref: prefs.js keeps a value from an earlier start.
    # Test-only workaround: on this macOS host the parent cannot grant the sandboxed
    # extension process file access, so moz-extension documents (popups) load empty.
    prefs = {**PREFS, "extensions.webextensions.remote": not in_process_extensions}
    # 3 = "Open previous windows and tabs", like a user who turned on session restore.
    if restore_session:
        prefs["browser.startup.page"] = 3
    lines = [f"user_pref({json.dumps(k)}, {json.dumps(v)});" for k, v in prefs.items()]
    (PROFILE / "user.js").write_text("\n".join(lines) + "\n")


def visible(args: argparse.Namespace) -> bool:
    return bool(args.visible) or os.environ.get("FF_VISIBLE") == "1"


def cmd_start(args: argparse.Namespace) -> None:
    state = read_state()
    if state and pid_alive(state["pid"]):
        print(f"already running: pid {state['pid']}, marionette port {state['port']}")
        return
    app = Path(args.app).resolve() if args.app else default_app()
    firefox = binary(app)
    if not firefox.exists():
        die(f"Firefox binary not found: {firefox}")
    if app == APP_COPY and (warning := version_warning(APP_COPY)):
        print(warning, file=sys.stderr)
    if port_open(PORT):
        die(f"port {PORT} is busy; set FF_MARIONETTE_PORT")
    drop_gecko()
    if args.fresh and PROFILE.exists():
        shutil.rmtree(PROFILE)
    write_profile(args.in_process_extensions, args.restore_session)
    (PROFILE / "MarionetteActivePort").unlink(missing_ok=True)
    cmd = [str(firefox), "--marionette", "--new-instance", "--no-remote", "--profile", str(PROFILE)]
    # Headless by default: a headless Firefox is a "BackgroundOnly" app on macOS. It has no Dock icon and
    # never takes the focus from the user. --visible / FF_VISIBLE=1 shows the window (debugging only).
    if not visible(args):
        cmd.append("--headless")
    # A link from another app at a cold start: macOS gives it to Firefox as "-url URL" (STATE_INITIAL_LAUNCH).
    for url in args.url or []:
        cmd += ["-url", url]
    log = open(PROFILE / "firefox.log", "ab")
    # Killed test runs count as startup crashes. After 3, Firefox shows a safe-mode prompt
    # before Marionette starts, and `start` hangs.
    env = {**os.environ, "MOZ_REMOTE_ALLOW_SYSTEM_ACCESS": "1", "MOZ_DISABLE_AUTO_SAFE_MODE": "1"}
    # Headless: the window size of a headed harness window on a laptop screen (default 1366x768).
    env.setdefault("MOZ_HEADLESS_WIDTH", "1280")
    env.setdefault("MOZ_HEADLESS_HEIGHT", "1017")
    proc = subprocess.Popen(cmd, stdout=log, stderr=log, env=env, start_new_session=True)
    deadline = time.time() + 120
    while time.time() < deadline:
        if proc.poll() not in (None, 0):
            die(f"Firefox exited with code {proc.returncode}; see {PROFILE / 'firefox.log'}")
        if port_open(PORT) and (pid := find_pid(firefox)):
            break
        time.sleep(0.3)
    else:
        if pid := find_pid(firefox):
            os.kill(pid, signal.SIGTERM)
        die("Marionette did not open its port in 120 s")
    STATE.write_text(json.dumps({"pid": pid, "port": PORT, "binary": str(firefox)}))
    restored = restore_urlbar_defaults()
    mode = "visible" if visible(args) else "headless"
    print(f"started: pid {pid}, {mode}, marionette port {PORT}, app {app}, profile {PROFILE}")
    print(f"restored Firefox urlbar defaults: {', '.join(restored) or 'none'}")


# Marionette's "recommended prefs" change default prefs of the urlbar: no search suggestions,
# no Firefox Suggest (Merino). A real profile has the Firefox defaults, so put them back.
# Marionette keeps the old default of each pref it changed in `alteredPrefs`.
RESTORE_URLBAR_DEFAULTS_JS = """
const { RecommendedPreferences } = ChromeUtils.importESModule(
  "chrome://remote/content/shared/RecommendedPreferences.sys.mjs");
const branch = Services.prefs.getDefaultBranch("");
const restored = [];
for (const [name, value] of RecommendedPreferences.alteredPrefs) {
  if (!name.startsWith("browser.urlbar.") || value === undefined || value === null) continue;
  if (typeof value === "boolean") branch.setBoolPref(name, value);
  else if (typeof value === "number") branch.setIntPref(name, value);
  else branch.setStringPref(name, value);
  restored.push(name);
}
return restored;
"""


def restore_urlbar_defaults() -> list[str]:
    with session() as d, d.context(d.CONTEXT_CHROME):
        return d.execute_script(RESTORE_URLBAR_DEFAULTS_JS)


def cmd_app_copy(args: argparse.Namespace) -> None:
    src = Path(args.source).resolve()
    if not binary(src).exists():
        die(f"not a Firefox.app: {src}")
    if APP_COPY.exists():
        if not args.force:
            die(f"{APP_COPY} exists; use --force to replace it")
        shutil.rmtree(APP_COPY)
    APP_COPY.parent.mkdir(exist_ok=True)
    subprocess.run(["ditto", str(src), str(APP_COPY)], check=True)
    # A quarantined copy needs a Gatekeeper prompt at launch.
    subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(APP_COPY)], check=False)
    print(f"copied {src} -> {APP_COPY} (Firefox {app_version(APP_COPY)})")


def cmd_install_chrome(args: argparse.Namespace) -> None:
    app = Path(args.app).resolve() if args.app else test_app()
    # Security rule: the chrome layer goes only into a Firefox copy inside this repo.
    if not app.is_relative_to(ROOT):
        die(f"refusing to install into {app}: use a copy inside the repo (ff app-copy)")
    if not binary(app).exists():
        die(f"Firefox copy not found: {app}; run `ff app-copy` first")
    PROFILE.mkdir(exist_ok=True)
    cmd = [str(ROOT / "scripts" / "install.sh"), "--app", str(app), "--profile", str(PROFILE)]
    if args.uninstall:
        cmd.append("--uninstall")
    subprocess.run(cmd, check=True)


def cmd_stop(_: argparse.Namespace) -> None:
    drop_gecko()
    state = read_state()
    pid = state["pid"] if state and pid_alive(state["pid"]) else find_pid()
    if not pid:
        STATE.unlink(missing_ok=True)
        print("not running")
        return
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        if not pid_alive(pid):
            break
        time.sleep(0.2)
    else:
        os.kill(pid, signal.SIGKILL)
    STATE.unlink(missing_ok=True)
    print(f"stopped pid {pid}")


_gecko = None  # one geckodriver for all sessions of this process


def gecko_service(port: int):
    """A geckodriver that stays up after a session ends.

    A new session costs ~20 ms, a new geckodriver ~200 ms.
    """
    global _gecko
    from selenium.webdriver.firefox.service import Service

    class KeptService(Service):
        def start(self) -> None:
            if not self.is_connectable():
                super().start()

        def stop(self) -> None:
            pass

        def shutdown(self) -> None:
            Service.stop(self)

    if _gecko and _gecko.port_arg == port:
        return _gecko
    drop_gecko()
    gecko = shutil.which("geckodriver") or die("geckodriver not found; run `brew install geckodriver`")
    _gecko = KeptService(
        executable_path=gecko,
        service_args=["--connect-existing", "--marionette-port", str(port)],
        log_output=str(PROFILE / "geckodriver.log"),
    )
    _gecko.port_arg = port
    return _gecko


def drop_gecko() -> None:
    global _gecko
    if _gecko:
        try:
            _gecko.shutdown()
        except Exception:
            pass
        _gecko = None


atexit.register(drop_gecko)


@contextmanager
def session():
    """Open one WebDriver session against the running Firefox, then end it.

    Each session does what Marionette newSession does: it uses the most recent browser window
    and focuses the page. Tests depend on this (see CLAUDE.md, "Findings").
    """
    from selenium import webdriver

    state = read_state()
    if not state or not pid_alive(state["pid"]):
        die("Firefox is not running; run `ff start` first")
    driver = webdriver.Firefox(service=gecko_service(state["port"]), options=webdriver.FirefoxOptions())
    try:
        yield driver
    finally:
        # With --connect-existing, ending the session leaves the browser open.
        driver.quit()


def as_script(js: str) -> str:
    return js if "return" in js else f"return ({js});"


def print_result(value) -> None:
    print(json.dumps(value, indent=2, default=str))


def do_open(d, args: argparse.Namespace) -> None:
    if args.new_tab:
        d.switch_to.new_window("tab")
    d.get(args.url)
    print_result({"url": d.current_url, "title": d.title})


def do_eval_content(d, args: argparse.Namespace) -> None:
    print_result(d.execute_script(as_script(args.js)))


def do_eval_chrome(d, args: argparse.Namespace) -> None:
    with d.context(d.CONTEXT_CHROME):
        print_result(d.execute_script(as_script(args.js)))


# Chrome screenshots miss popup panels: each panel is its own OS widget.
# This script draws open extension popups onto the window screenshot.
COMPOSITE_POPUPS_JS = """
const [winPng, done] = [arguments[0], arguments[arguments.length - 1]];
(async () => {
  const dpr = window.devicePixelRatio;
  const img = new Image();
  img.src = "data:image/png;base64," + winPng;
  await img.decode();
  const canvas = document.createElementNS("http://www.w3.org/1999/xhtml", "canvas");
  canvas.width = img.width;
  canvas.height = img.height;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(img, 0, 0);
  let popups = 0;
  for (const b of document.querySelectorAll("browser.webextension-popup-browser")) {
    const panel = b.closest("panel");
    if (!panel || panel.state !== "open" || !b.browsingContext?.currentWindowGlobal) continue;
    const bmp = await b.browsingContext.currentWindowGlobal.drawSnapshot(null, dpr, "white");
    const x = (b.screenX - window.mozInnerScreenX) * dpr;
    const y = (b.screenY - window.mozInnerScreenY) * dpr;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.45)";
    ctx.shadowBlur = 24 * dpr;
    ctx.fillRect(x, y, bmp.width, bmp.height);
    ctx.restore();
    ctx.drawImage(bmp, x, y);
    popups++;
  }
  done({ popups, png: popups ? canvas.toDataURL("image/png").split(",")[1] : null });
})().catch((e) => done({ error: String(e) }));
"""


def do_shot(d, args: argparse.Namespace) -> None:
    import base64

    out = Path(args.file).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.content:
        png = d.get_screenshot_as_png()
    else:
        with d.context(d.CONTEXT_CHROME):
            b64 = d.get_screenshot_as_base64()
            res = d.execute_async_script(COMPOSITE_POPUPS_JS, b64)
        if res.get("error"):
            print(f"ff: popup composite failed: {res['error']}", file=sys.stderr)
        png = base64.b64decode(res.get("png") or b64)
    out.write_bytes(png)
    print(out)


def cmd_install_ext(args: argparse.Namespace) -> None:
    path = Path(args.path).resolve()
    if not path.exists():
        die(f"not found: {path}")
    with session() as d:
        with warnings.catch_warnings():
            # install_web_extension() has no temporary flag; keep the classic call.
            warnings.simplefilter("ignore", DeprecationWarning)
            addon_id = d.install_addon(str(path), temporary=True)
    print_result({"id": addon_id})


def parse_combo(combo: str) -> tuple[list[str], str]:
    from selenium.webdriver.common.keys import Keys

    parts = [p for p in combo.replace(" ", "").split("+") if p]
    if not parts:
        die(f"bad key combo: {combo!r}")
    *mods, key = parts
    mod_keys = []
    for m in mods:
        name = MODIFIERS.get(m.lower()) or die(f"unknown modifier: {m}")
        mod_keys.append(getattr(Keys, name))
    if key.lower() in NAMED_KEYS:
        key = getattr(Keys, NAMED_KEYS[key.lower()])
    elif len(key) == 1:
        key = key.lower()
    else:
        die(f"unknown key: {key}")
    return mod_keys, key


DOM_MODIFIERS = {
    "COMMAND": "Meta",
    "META": "Meta",
    "CONTROL": "Control",
    "ALT": "Alt",
    "SHIFT": "Shift",
}
DOM_KEYS = {
    "enter": "Enter",
    "return": "Enter",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": " ",
    "backspace": "Backspace",
    "delete": "Delete",
    "up": "ArrowUp",
    "down": "ArrowDown",
    "left": "ArrowLeft",
    "right": "ArrowRight",
    "home": "Home",
    "end": "End",
    "pageup": "PageUp",
    "pagedown": "PageDown",
}

# Chrome-context WebDriver keys do not reach a popup panel.
# This sends real key events into the open extension popup with nsITextInputProcessor.
POPUP_KEYS_JS = """
const [mods, keys] = arguments;
const b = [...document.querySelectorAll("browser.webextension-popup-browser")]
  .find((x) => x.closest("panel")?.state === "open");
if (!b) return {ok: false, error: "no open extension popup"};
const w = b.contentWindow;
if (!w) return {ok: false, error: "popup is out of process; start with --in-process-extensions"};
// Firefox is not the active app in tests, so the popup gets no focus by itself.
const doc = w.document;
const active = doc.activeElement !== doc.body ? doc.activeElement : null;
const target = active || doc.querySelector("[autofocus], input, textarea");
if (target) Services.focus.setFocus(target, Services.focus.FLAG_NOSCROLL);
const tip = Cc["@mozilla.org/text-input-processor;1"].createInstance(Ci.nsITextInputProcessor);
if (!tip.beginInputTransactionForTests(w)) return {ok: false, error: "no input transaction"};
const ev = (key) => new w.KeyboardEvent("", {key});
for (const m of mods) tip.keydown(ev(m));
for (const k of keys) { tip.keydown(ev(k)); tip.keyup(ev(k)); }
for (const m of [...mods].reverse()) tip.keyup(ev(m));
return {ok: true};
"""


def popup_keys(d, mods: list[str], keys: list[str]) -> None:
    with d.context(d.CONTEXT_CHROME):
        res = d.execute_script(POPUP_KEYS_JS, mods, keys)
    if not res.get("ok"):
        die(res.get("error", "popup keys failed"))


def do_key(d, args: argparse.Namespace) -> None:
    from selenium.webdriver.common.action_chains import ActionChains

    if args.popup:
        *mods, key = [p for p in args.combo.replace(" ", "").split("+") if p] or [""]
        dom_mods = []
        for m in mods:
            name = MODIFIERS.get(m.lower()) or die(f"unknown modifier: {m}")
            dom_mods.append(DOM_MODIFIERS[name])
        dom_key = DOM_KEYS.get(key.lower()) or (key.lower() if len(key) == 1 else None)
        if not dom_key:
            die(f"unknown key: {key}")
        popup_keys(d, dom_mods, [dom_key])
        print(f"sent {args.combo} (popup)")
        return
    mods, key = parse_combo(args.combo)
    ctx = d.CONTEXT_CONTENT if args.content else d.CONTEXT_CHROME
    with d.context(ctx):
        chain = ActionChains(d)
        for m in mods:
            chain.key_down(m)
        chain.send_keys(key)
        for m in reversed(mods):
            chain.key_up(m)
        chain.perform()
    print(f"sent {args.combo} ({'content' if args.content else 'chrome'} context)")


def do_type(d, args: argparse.Namespace) -> None:
    from selenium.webdriver.common.action_chains import ActionChains

    if args.popup:
        popup_keys(d, [], list(args.text))
        print(f"typed {len(args.text)} chars (popup)")
        return
    with d.context(d.CONTEXT_CONTENT if args.content else d.CONTEXT_CHROME):
        ActionChains(d).send_keys(args.text).perform()
    print(f"typed {len(args.text)} chars ({'content' if args.content else 'chrome'} context)")


def cmd_ext_command(args: argparse.Namespace) -> None:
    js = """
    const [id, name] = arguments;
    const policy = WebExtensionPolicy.getByID(id);
    if (!policy) return {ok: false, error: "extension not found: " + id};
    const ext = policy.extension;
    if (!ext.shortcuts) return {ok: false, error: "extension has no commands"};
    ext.shortcuts.onCommand(name);
    return {ok: true};
    """
    with session() as d, d.context(d.CONTEXT_CHROME):
        res = d.execute_script(js, args.id, args.name)
    print_result(res)
    if not res.get("ok"):
        sys.exit(1)


def do_click(d, args: argparse.Namespace) -> None:
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.by import By

    with d.context(d.CONTEXT_CONTENT if args.content else d.CONTEXT_CHROME):
        el = d.find_element(By.CSS_SELECTOR, args.selector)
        if args.offset:
            ActionChains(d).move_to_element_with_offset(el, *args.offset).click().perform()
        else:
            ActionChains(d).move_to_element(el).click().perform()
    print(f"clicked {args.selector}")


def do_move(d, args: argparse.Namespace) -> None:
    """Move the mouse to a point in the window (CSS pixels from the top left), with real pointer events."""
    from selenium.webdriver.common.actions.action_builder import ActionBuilder

    with d.context(d.CONTEXT_CHROME):
        actions = ActionBuilder(d, duration=0)
        actions.pointer_action.move_to_location(args.x, args.y)
        actions.perform()
    print(f"moved to {args.x},{args.y}")


def do_sleep(_d, args: argparse.Namespace) -> None:
    time.sleep(args.seconds)


def in_session(fn):
    """Wrap a do_* step so it runs in its own WebDriver session."""

    def run(args: argparse.Namespace) -> None:
        with session() as d:
            fn(d, args)

    return run


def cmd_steps(args: argparse.Namespace) -> None:
    """Run many steps in one WebDriver session.

    Each new session focuses the page (Marionette newSession), so a urlbar or popup
    opened by one `ff key` call loses focus before the next call. Use `steps` for such flows.
    """
    import shlex

    parser = build_parser(steps_only=True)
    parsed = [parser.parse_args(shlex.split(step)) for step in args.step]
    with session() as d:
        for step in parsed:
            step.do(d, step)


def cmd_status(_: argparse.Namespace) -> None:
    state = read_state()
    running = bool(state and pid_alive(state["pid"]))
    print_result({"running": running, **(state or {}), "profile": str(PROFILE)})


def add_step_commands(sub, wrap) -> None:
    """Commands that need a WebDriver session. They can also run inside `ff steps`."""
    s = sub.add_parser("open", help="load a URL in the current tab")
    s.add_argument("url")
    s.add_argument("--new-tab", action="store_true")
    s.set_defaults(**wrap(do_open))

    s = sub.add_parser("eval-content", help="run JS in the page; prints JSON result")
    s.add_argument("js")
    s.set_defaults(**wrap(do_eval_content))

    s = sub.add_parser("eval-chrome", help="run JS in the browser UI (gBrowser, Services, ...)")
    s.add_argument("js")
    s.set_defaults(**wrap(do_eval_chrome))

    s = sub.add_parser("shot", help="screenshot; full window with browser UI by default")
    s.add_argument("file")
    s.add_argument("--content", action="store_true", help="page viewport only")
    s.set_defaults(**wrap(do_shot))

    s = sub.add_parser("key", help="send a key combo, e.g. Cmd+Shift+Y")
    s.add_argument("combo")
    s.add_argument("--content", action="store_true", help="send in content context")
    s.add_argument("--popup", action="store_true", help="send into the open extension popup")
    s.set_defaults(**wrap(do_key))

    s = sub.add_parser("type", help="type text into the focused element")
    s.add_argument("text")
    s.add_argument("--content", action="store_true", help="send in content context")
    s.add_argument("--popup", action="store_true", help="type into the open extension popup")
    s.set_defaults(**wrap(do_type))

    s = sub.add_parser("click", help="click the centre of an element (CSS selector)")
    s.add_argument("selector")
    s.add_argument("--content", action="store_true", help="selector is in the page")
    s.add_argument("--offset", nargs=2, type=int, metavar=("DX", "DY"), help="pixels from the centre")
    s.set_defaults(**wrap(do_click))

    s = sub.add_parser("move", help="move the mouse to a window point (CSS pixels), browser UI context")
    s.add_argument("x", type=int)
    s.add_argument("y", type=int)
    s.set_defaults(**wrap(do_move))

    s = sub.add_parser("sleep", help="wait N seconds")
    s.add_argument("seconds", type=float)
    s.set_defaults(**wrap(do_sleep))


def build_parser(steps_only: bool = False) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ff", description=__doc__.splitlines()[0], exit_on_error=not steps_only)
    sub = p.add_subparsers(dest="cmd", required=True)
    if steps_only:
        add_step_commands(sub, lambda fn: {"do": fn})
        return p
    add_step_commands(sub, lambda fn: {"fn": in_session(fn)})

    s = sub.add_parser("steps", help="run many steps in one session, e.g. 'key Cmd+T' 'type pra'")
    s.add_argument("step", nargs="+", help="one quoted ff command per argument")
    s.set_defaults(fn=cmd_steps)

    s = sub.add_parser("start", help="launch Firefox with the throwaway profile")
    s.add_argument("--visible", action="store_true", help="show the window; or FF_VISIBLE=1")
    # Headless is the default. The flag stays for old calls.
    s.add_argument("--headless", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--fresh", action="store_true", help="delete .ff-profile/ first")
    s.add_argument(
        "--in-process-extensions",
        action="store_true",
        help="test only: run extension pages in the parent process (popups render)",
    )
    s.add_argument(
        "--restore-session",
        action="store_true",
        help="restore the windows and tabs of the last run (browser.startup.page=3)",
    )
    s.add_argument("--url", action="append", help="open this URL like a link from another app (repeatable)")
    s.add_argument("--app", help="Firefox.app (default: .ff-app/Firefox.app if present)")
    s.set_defaults(fn=cmd_start)

    s = sub.add_parser("app-copy", help="copy a Firefox.app to .ff-app/ for chrome-layer tests")
    s.add_argument("--source", default=str(SYSTEM_APP))
    s.add_argument("--force", action="store_true", help="replace an existing copy")
    s.set_defaults(fn=cmd_app_copy)

    s = sub.add_parser("install-chrome", help="install autoconfig + chrome/arc into the copy and .ff-profile")
    s.add_argument("--app", help="Firefox.app copy inside the repo (default: .ff-app/Firefox.app)")
    s.add_argument("--uninstall", action="store_true")
    s.set_defaults(fn=cmd_install_chrome)

    sub.add_parser("stop", help="stop the harness Firefox").set_defaults(fn=cmd_stop)
    sub.add_parser("status", help="show harness state").set_defaults(fn=cmd_status)

    s = sub.add_parser("install-ext", help="install a temporary add-on (dir or .xpi)")
    s.add_argument("path")
    s.set_defaults(fn=cmd_install_ext)

    s = sub.add_parser("ext-command", help="fire an extension command without keys")
    s.add_argument("id", help="add-on id")
    s.add_argument("name", help="command name from manifest `commands`")
    s.set_defaults(fn=cmd_ext_command)

    return p


def run(*argv: str) -> str:
    """Run one ff command in this process. Returns its stdout without the end spaces.

    A failed command raises SystemExit("FAIL: ff <command> ..."), like a failed `uv run harness/ff.py`.
    """
    out, err = io.StringIO(), io.StringIO()
    t0 = time.monotonic()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            args = build_parser().parse_args(list(argv))
            args.fn(args)
    except SystemExit as e:
        if e.code not in (None, 0):
            msg = e.code if isinstance(e.code, str) else ""
            raise SystemExit(f"FAIL: ff {' '.join(argv)}\n{out.getvalue()}{err.getvalue()}{msg}") from None
    except Exception as e:
        detail = f"{out.getvalue()}{err.getvalue()}{type(e).__name__}: {e}"
        raise SystemExit(f"FAIL: ff {' '.join(argv)}\n{detail}") from None
    finally:
        if trace := os.environ.get("FF_TRACE"):
            with open(trace, "a") as f:
                f.write(json.dumps({"cmd": argv[0], "s": round(time.monotonic() - t0, 3)}) + "\n")
    return out.getvalue().strip()


def main() -> None:
    args = build_parser().parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
