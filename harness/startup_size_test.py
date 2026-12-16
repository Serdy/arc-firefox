#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the start size of normal windows (autoconfig/config.js, decision 0002 "Start size").

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). The test makes no other network calls.
A recorder in the test copy of config.js reads the size of each window every 15 ms, from the start of Firefox.
No normal window may have the height of a popup at any time:

- the main window closes, a popup stays open, quit, start (Firefox restores the popup into a normal window),
- two small maximized windows from an older session: they start large, with all tabs.

A window with a usual size and a popup next to a normal window keep their sizes.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import Server, check, chrome, chrome_json, ff, wait_for  # noqa: E402
from pin_restore_test import later  # noqa: E402

APP = ffcli.test_app()
CONFIG = APP / "Contents" / "Resources" / "config.js"
MIN_HEIGHT = 400

RECORDER_JS = """
(function () {
  const sizes = new Set();
  const timer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
  timer.initWithCallback(() => {
    for (const w of Services.wm.getEnumerator("navigator:browser")) {
      if (w.gBrowser) {
        sizes.add(`${w.toolbar.visible ? "normal" : "popup"} ${w.outerWidth} ${w.outerHeight}`);
      }
    }
    Services.prefs.setStringPref("arc.test.sizes", JSON.stringify([...sizes]));
  }, 15, Ci.nsITimer.TYPE_REPEATING_SLACK);
})();
"""
PREFS_JS = """
Services.prefs.setBoolPref("sidebar.verticalTabs", true);
Services.prefs.setBoolPref("dom.disable_open_during_load", false);
return 1;
"""
WINDOWS_JS = """
return JSON.stringify([...Services.wm.getEnumerator("navigator:browser")].map((w) => ({
  popup: !w.toolbar.visible,
  size: [w.outerWidth, w.outerHeight],
  mode: w.document.documentElement.getAttribute("sizemode"),
  pages: w.gBrowser.tabs.map((t) => w.arcEssentials?.tabUrl(t) ?? t.linkedBrowser.currentURI.spec)
    .filter((u) => u.startsWith("http")).map((u) => u.split("/").pop()),
})));
"""
SMALL_WINDOW_JS = """
const w = OpenBrowserWindow();
w.addEventListener("load", () => w.setTimeout(() => {
  w.gBrowser.selectedTab = w.gBrowser.addTrustedTab(%r);
  w.resizeTo(300, 223);
  w.setTimeout(() => w.maximize(), 300);
}, 1000), { once: true });
return 1;
"""
CLOSE_MAIN_QUIT = "await closeAll((w) => !popup(w)); await sleep(500); quit();"


def restart(steps: str, windows: int) -> list[tuple[str, int, int]]:
    """Quit with these steps, start with session restore. Returns all sizes that the windows had."""
    pid = ffcli.read_state()["pid"]
    later(steps)
    deadline = time.time() + 20
    while ffcli.pid_alive(pid):
        if time.time() > deadline:
            raise SystemExit("FAIL: Firefox does not quit")
        time.sleep(0.1)
    ff("stop")
    ff("start", "--restore-session")
    wait_for(
        'const all = [...Services.wm.getEnumerator("navigator:browser")];'
        f" return all.length === {windows}"
        ' && all.every((w) => w.gBrowser?.selectedBrowser.currentURI.spec.startsWith("http")) ? 1 : 0',
        f"{windows} restored windows",
        15,
    )
    ff("sleep", "0.5")
    sizes = json.loads(chrome('return Services.prefs.getStringPref("arc.test.sizes")'))
    return [(kind, int(w), int(h)) for kind, w, h in (s.split() for s in sizes)]


def no_small(sizes: list[tuple[str, int, int]], what: str) -> None:
    normal = [s for s in sizes if s[0] == "normal"]
    check(
        bool(normal) and all(h >= MIN_HEIGHT for _, _, h in normal),
        f"{what}: no small normal window: {sizes}",
    )


def open_popup(url: str) -> None:
    ff("eval-content", f"window.open({url!r}, 'photo', 'width=378,height=180'); return 1")
    wait_for(
        'return [...Services.wm.getEnumerator("navigator:browser")]'
        '.some((w) => !w.toolbar.visible && w.gBrowser?.currentURI.spec.endsWith("/photo")) ? 1 : 0',
        "the popup opens",
    )
    ff("sleep", "0.5")


def fresh(srv: Server) -> None:
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    CONFIG.write_text(CONFIG.read_text() + RECORDER_JS)
    ff("start", "--restore-session")
    chrome(PREFS_JS)
    ff("open", srv.url("/p/main"))


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    srv = Server()
    try:
        fresh(srv)
        open_popup(srv.url("/p/photo"))
        no_small(restart(CLOSE_MAIN_QUIT, 1), "the main window closed before the popup")
        no_small(restart("quit();", 1), "the next start")

        fresh(srv)
        for name in ("one", "two"):
            chrome(SMALL_WINDOW_JS % srv.url(f"/p/{name}"))
            ff("sleep", "2.5")
        no_small(restart("quit();", 3), "two small maximized windows")
        windows = chrome_json(WINDOWS_JS)
        check(
            sorted(w["pages"] for w in windows) == [["main"], ["one"], ["two"]],
            f"all windows keep their tabs: {windows}",
        )
        modes = {w["pages"][0]: w["mode"] for w in windows}
        check(modes["one"] == modes["two"] == "maximized", f"the windows stay maximized: {modes}")

        fresh(srv)
        chrome("window.resizeTo(900, 700); return 1")
        open_popup(srv.url("/p/photo"))
        size = next(w["size"] for w in chrome_json(WINDOWS_JS) if w["popup"])
        sizes = restart("quit();", 2)
        no_small(sizes, "a normal window and a popup")
        after = {w["popup"]: w["size"] for w in chrome_json(WINDOWS_JS)}
        check(after == {False: [900, 700], True: size}, f"both windows keep their size: {after}")
    finally:
        ff("stop")
        srv.stop()
    print("PASS")


if __name__ == "__main__":
    main()
