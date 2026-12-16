#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the window check in autoconfig/config.js: our UI loads only in normal browser windows.

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (127.0.0.1). The test makes no other network calls.
Vertical tabs and auto-hide are on. None of these windows gets our scripts, attributes or styles:

- a popup of a page (window.open with a size),
- an extension popup window,
- a mini window (Firefox 162 and later),
- the popups that session restore opens after a quit and a start.

The normal window keeps the Arc layout.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import Server, check, chrome, chrome_json, ff, wait_for  # noqa: E402
from pin_restore_test import QUIT, later  # noqa: E402

APP = ffcli.test_app()

PREFS_JS = """
for (const name of ["sidebar.verticalTabs", "arc.sidebar.autohide"]) Services.prefs.setBoolPref(name, true);
Services.prefs.setBoolPref("dom.disable_open_during_load", false);
return 1;
"""
WINDOWS_JS = """
return JSON.stringify([...Services.wm.getEnumerator("navigator:browser")].map((w) => {
  const root = w.document.documentElement;
  return {
    page: w.gBrowser.currentURI.spec.split("/").pop(),
    scripts: Object.keys(w).filter((k) => k.startsWith("arc")).length,
    attributes: root.getAttributeNames().filter((n) => n.startsWith("arc-")),
    styles: w.getComputedStyle(root).getPropertyValue("--arc-card-gap").trim(),
  };
}));
"""
EXTENSION_POPUP_JS = """
const options = Cc["@mozilla.org/hash-property-bag;1"].createInstance(Ci.nsIWritablePropertyBag2);
options.setPropertyAsBool("web-extension-popup-window", true);
const url = Cc["@mozilla.org/supports-string;1"].createInstance(Ci.nsISupportsString);
url.data = %r;
const args = Cc["@mozilla.org/array;1"].createInstance(Ci.nsIMutableArray);
args.appendElement(url);
args.appendElement(options);
Services.ww.openWindow(null, AppConstants.BROWSER_CHROME_URL, "_blank",
  "chrome,dialog,resizable,minimizable,titlebar,close,width=600,height=223", args);
return 1;
"""
MINI_JS = """
const { MiniWindowManager } = ChromeUtils.importESModule(
  "moz-src:///browser/components/miniwindow/MiniWindowManager.sys.mjs");
const main = [...Services.wm.getEnumerator("navigator:browser")].find((w) => w.arcSidebar);
MiniWindowManager.popTab(main.gBrowser.addTrustedTab(%r), "test");
return 1;
"""


def wait_page(page: str) -> None:
    # A window gets its scripts at the end of its delayed startup, so wait for that too.
    wait_for(
        'const w = [...Services.wm.getEnumerator("navigator:browser")]'
        f'.find((w) => w.gBrowser?.currentURI.spec.endsWith("/{page}"));'
        " return w?.gBrowserInit.delayedStartupFinished ? 1 : 0",
        f"the window with /{page} is ready",
        15,
    )


def check_windows(pages: list[str], what: str) -> None:
    windows = {w["page"]: w for w in chrome_json(WINDOWS_JS)}
    check(sorted(windows) == sorted(["main", *pages]), f"{what}: windows: {sorted(windows)}")
    main = windows["main"]
    check(
        main["scripts"] > 5 and {"arc-sidebar", "arc-autohide"} <= set(main["attributes"]) and main["styles"],
        f"{what}: the normal window has the Arc layout: {main}",
    )
    for page in pages:
        w = windows[page]
        check(not w["scripts"] and not w["attributes"] and not w["styles"], f"{what}: no arc UI in {w}")


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    srv = Server()
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    try:
        ff("start", "--restore-session")
        chrome(PREFS_JS)
        ff("open", srv.url("/p/main"))
        wait_for('return document.documentElement.hasAttribute("arc-autohide") ? 1 : 0', "the Arc layout")

        ff("eval-content", f"window.open({srv.url('/p/popup')!r}, 'popup', 'width=600,height=223'); return 1")
        wait_page("popup")
        chrome(EXTENSION_POPUP_JS % srv.url("/p/extension"))
        wait_page("extension")
        check_windows(["popup", "extension"], "live")

        if chrome('return Services.prefs.getBoolPref("browser.mini-window.enabled", false) ? 1 : 0'):
            chrome(MINI_JS % srv.url("/p/mini"))
            wait_page("mini")
            check_windows(["popup", "extension", "mini"], "mini window")

        pid = ffcli.read_state()["pid"]
        later(QUIT)
        deadline = time.time() + 20
        while ffcli.pid_alive(pid):
            if time.time() > deadline:
                raise SystemExit("FAIL: Firefox does not quit")
            time.sleep(0.1)
        ff("stop")
        ff("start", "--restore-session")
        wait_page("popup")
        wait_page("extension")
        wait_page("main")
        check_windows(["popup", "extension"], "session restore")
    finally:
        ff("stop")
        srv.stop()
    print("PASS")


if __name__ == "__main__":
    main()
