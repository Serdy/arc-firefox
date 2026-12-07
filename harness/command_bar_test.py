#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the command bar extension in the harness Firefox.

Builds nothing: run `npm run build` first. Starts Firefox with the throwaway profile
and `--in-process-extensions` (see CLAUDE.md "Findings"), installs dist/*.xpi, then:
opens the bar on a web page, searches tabs and history, switches a tab,
opens the bar on about:newtab, closes a tab, opens a URL with Cmd+Enter,
and opens the bar on a PDF and on about:addons. Screenshots go to shots/command-bar/.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import ff as ffcli

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "command-bar"
PDF = "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf"

ROWS_JS = """
const b = [...document.querySelectorAll("browser.webextension-popup-browser")]
  .find((x) => x.closest("panel")?.state === "open");
if (!b?.contentDocument) return null;
return [...b.contentDocument.querySelectorAll("#results .row")].map((r) => ({
  kind: r.dataset.kind,
  title: r.querySelector(".title").textContent,
  selected: r.getAttribute("aria-selected") === "true",
}));
"""
TABS_JS = """
return {
  active: gBrowser.selectedBrowser.currentURI.spec,
  tabs: gBrowser.tabs.map((t) => t.linkedBrowser.currentURI.spec),
};
"""
# Web pages and extensions cannot open about:addons, so chrome JS opens it.
SYSTEM_TAB_JS = """
gBrowser.selectedTab = gBrowser.addTab("about:addons", {
  triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(),
});
return true;
"""


def ff(*args: str) -> str:
    return ffcli.run(*args)


def ff_json(*args: str):
    return json.loads(ff(*args))


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def shot(name: str) -> None:
    ff("shot", str(SHOTS / f"{name}.png"))


def rows() -> list[dict]:
    return ff_json("eval-chrome", ROWS_JS) or []


def tabs() -> dict:
    return ff_json("eval-chrome", TABS_JS)


# Close an open extension popup. Escape does not reach a popup that has no focus (headless runs).
CLOSE_POPUP_JS = """
for (const b of document.querySelectorAll("browser.webextension-popup-browser")) {
  const panel = b.closest("panel");
  if (panel?.state === "open") panel.hidePopup();
}
return true;
"""


def open_bar() -> None:
    ff("eval-chrome", CLOSE_POPUP_JS)
    ff("key", "Cmd+Shift+K")
    for _ in range(20):
        if rows():
            return
        time.sleep(0.2)
    raise SystemExit("FAIL: the command bar did not open")


def search(text: str) -> list[dict]:
    ff("key", "--popup", "Cmd+a")
    ff("type", "--popup", text)
    time.sleep(0.5)
    return rows()


def main() -> None:
    xpis = sorted((ROOT / "dist").glob("arc-command-bar-*.xpi"))
    if not xpis:
        raise SystemExit("FAIL: no dist/arc-command-bar-*.xpi; run `npm run build`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    ff("stop")
    print(ff("start", "--fresh", "--in-process-extensions"))
    try:
        ff("install-ext", str(xpis[-1]))
        ff("open", "https://www.iana.org/help/example-domains")
        ff("open", "https://www.mozilla.org/en-US/firefox/")
        ff("open", "https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions", "--new-tab")
        ff("open", "https://www.wikipedia.org/", "--new-tab")
        ff("open", "https://example.com/", "--new-tab")

        open_bar()
        shot("01-open-example")
        r = rows()
        check(sum(x["kind"] == "tab" for x in r) == 4, "bar on example.com lists 4 open tabs")
        check(r[-1]["kind"] == "history", "history rows come after tab rows")

        r = search("mdn ext")
        shot("02-search-tabs")
        check(r[0]["kind"] == "tab" and "MDN" in r[0]["title"], "'mdn ext' finds the MDN tab first")

        r = search("iana")
        shot("03-search-history")
        top = r[0]
        check(top["kind"] == "history" and "Example Domains" in top["title"], "'iana' finds history")

        r = search("wiki")
        shot("04a-switch-before")
        check(r[0]["title"] == "Wikipedia", "'wiki' selects the Wikipedia tab")
        ff("key", "--popup", "Enter")
        time.sleep(1)
        shot("04b-switch-after")
        check(tabs()["active"] == "https://www.wikipedia.org/", "Enter switches to the Wikipedia tab")

        ff("key", "Cmd+t")
        time.sleep(1)
        check(tabs()["active"] == "about:newtab", "a new tab page is open")
        open_bar()
        shot("05-open-newtab")
        check(len(rows()) > 0, "bar opens on about:newtab")

        r = search("firefox")
        shot("06a-close-before")
        check(r[0]["kind"] == "tab" and "Firefox" in r[0]["title"], "'firefox' selects the Firefox tab")
        before = len(tabs()["tabs"])
        ff("key", "--popup", "Cmd+Backspace")
        time.sleep(0.8)
        shot("06b-close-after")
        after = tabs()
        check(len(after["tabs"]) == before - 1, "Cmd+Backspace closes the selected tab")
        check(after["active"] == "about:newtab", "the current tab stays active")
        check(rows()[0]["kind"] != "tab", "the closed tab is gone from the results")

        search("example.org")
        shot("07-cmd-enter-url")
        ff("key", "--popup", "Cmd+Enter")
        time.sleep(2)
        t = tabs()
        check(t["active"] == "https://example.org/", "Cmd+Enter opens the typed URL")
        check("about:newtab" not in t["tabs"], "Cmd+Enter reuses the new tab page")

        ff("open", PDF, "--new-tab")
        time.sleep(2)
        open_bar()
        shot("08-open-pdf")
        check(len(rows()) > 0, "bar opens on a PDF")

        ff_json("eval-chrome", SYSTEM_TAB_JS)
        time.sleep(1.5)
        open_bar()
        shot("09-open-about-addons")
        check(len(rows()) > 0, "bar opens on about:addons")
        ff("key", "Escape")
    finally:
        ff("stop")
    print(f"PASS  screenshots: {SHOTS}")


if __name__ == "__main__":
    sys.exit(main())
