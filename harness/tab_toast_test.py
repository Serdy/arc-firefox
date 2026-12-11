#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the new tab toast (chrome/arc/arc-tab-toast.uc.js).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
All pages come from a local HTTP server in this process (test host names via network.dns.localDomains).
No other network. Checks, with real mouse events where possible:

- Cmd+click, middle click and the context menu "Open Link in New Tab" open a background tab:
  the toast "New Tab Created" shows at the top right of the content area, then goes after ~1.5 s;
- tab dedup (0017): a background link to a page that is open in the space: "Tab Already Open";
- no toast: Cmd+Shift+click (foreground), a plain click, target=_blank, the Cmd+T box with a URL,
  Undo Close Tab, tabs that our code opens (arc* options, lazy tabs), pref arc.toast.newTab = false;
- the Arc layout, light and dark theme (screenshots), reduced motion (no transition).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ff as ffcli  # noqa: E402
from essentials_test import async_js, check, chrome, chrome_json, ff, wait_for  # noqa: E402
from peek_test import click_link  # noqa: E402
from space_rules_test import Server  # noqa: E402

APP = ffcli.test_app()
ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "tab-toast"
HOSTS = ["site.example", "other.example"]
ALL_TABS = "[...gBrowser.tabs].filter((t) => !t.closing)"

STATE_JS = """
const toast = document.getElementById("arc-tab-toast");
const r = toast.getBoundingClientRect();
const area = document.getElementById("tabbrowser-tabpanels").getBoundingClientRect();
const cs = getComputedStyle(toast);
return JSON.stringify({
  shownCount: arcTabToast.shown,
  last: arcTabToast.last,
  shown: toast.hasAttribute("arc-shown"),
  kind: toast.getAttribute("arc-kind"),
  text: toast.textContent,
  opacity: Number(cs.opacity),
  transition: cs.transitionDuration,
  inArea: r.width > 0 && r.left >= area.left && r.right <= area.right && r.top >= area.top
    && r.bottom <= area.bottom,
  rightGap: area.right - r.right,
  topGap: r.top - area.top,
  tabs: [...gBrowser.tabs].filter((t) => !t.closing).length,
  selected: gBrowser.selectedBrowser.currentURI.spec,
});
"""

# Real right-click on a point of the page, then "Open Link in New Tab" in the content context menu.
CONTEXT_MENU_JS = """
const [x, y] = %s;
const b = gBrowser.selectedBrowser.getBoundingClientRect();
const menu = document.getElementById("contentAreaContextMenu");
const shown = new Promise((res) => {
  menu.addEventListener("popupshown", () => res(true), { once: true });
  setTimeout(() => res(false), 3000);
});
const send = (type) => window.synthesizeMouseEvent(type, b.x + x, b.y + y, { button: 2 },
  { isDOMEventSynthesized: false });
send("mousedown"); send("contextmenu"); send("mouseup");
if (!(await shown)) return JSON.stringify({ opened: false });
const item = document.getElementById("context-openlinkintab");
const visible = !item.hidden;
const hidden = new Promise((res) => menu.addEventListener("popuphidden", () => res(true), { once: true }));
menu.activateItem(item);
await hidden;
await new Promise((res) => setTimeout(res, 300));
return JSON.stringify({ opened: true, visible });
"""

# Middle click: button 1. The page gets mousedown/mouseup; Firefox sends auxclick to the link handler.
MIDDLE_CLICK_JS = """
const [x, y] = %s;
const b = gBrowser.selectedBrowser.getBoundingClientRect();
const send = (type) => window.synthesizeMouseEvent(type, b.x + x, b.y + y, { button: 1, clickCount: 1 },
  { isDOMEventSynthesized: false });
send("mousemove"); send("mousedown"); send("mouseup");
await new Promise((res) => setTimeout(res, 400));
return 1;
"""


def state() -> dict:
    return chrome_json(STATE_JS)


def shown_count() -> int:
    return chrome("return arcTabToast.shown")


def link_point(selector: str) -> list[float]:
    return json.loads(
        ff(
            "eval-content",
            f"const b = document.querySelector({json.dumps(selector)}).getBoundingClientRect();"
            " return [b.x + b.width / 2, b.y + b.height / 2]",
        )
    )


def tab_count() -> int:
    return chrome(f"return {ALL_TABS}.length")


def open_page(url: str) -> None:
    chrome(
        f"const t = gBrowser.addTrustedTab({json.dumps(url)}, {{arcSkipRoute: true}});"
        " gBrowser.selectedTab = t; return 1"
    )
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)}"
        " && !gBrowser.selectedBrowser.webProgress.isLoadingDocument"
        " && gBrowser.selectedBrowser.contentPrincipal.isContentPrincipal ? 1 : 0",
        f"{url} loads",
    )


def select(url: str) -> None:
    chrome(
        f"const u = {json.dumps(url)};"
        f" gBrowser.selectedTab = {ALL_TABS}.find((t) => t.linkedBrowser.currentURI.spec === u); return 1"
    )


def close_tabs(url: str) -> None:
    chrome(
        f"for (const t of {ALL_TABS}.filter((t) => t.linkedBrowser.currentURI.spec === {json.dumps(url)}))"
        " gBrowser.removeTab(t, { animate: false }); return 1"
    )


def wait_hidden() -> None:
    wait_for(
        'return document.getElementById("arc-tab-toast").hasAttribute("arc-shown") ? 0 : 1',
        "the toast goes",
        timeout=4,
    )


def expect_toast(what: str, kind: str, n_before: int, tabs: int, page: str) -> dict:
    st = state()
    text = {"created": "New Tab Created", "existing": "Tab Already Open"}[kind]
    check(
        st["shownCount"] == n_before + 1 and st["shown"] and st["kind"] == kind and st["text"] == text,
        f"{what}: toast {text!r}: {st}",
    )
    check(
        st["tabs"] == tabs and st["selected"] == page, f"{what}: tabs {st['tabs']} (want {tabs}), page stays"
    )
    check(st["inArea"] and 0 < st["rightGap"] < 40 and 0 < st["topGap"] < 40, f"{what}: top right: {st}")
    return st


def expect_none(what: str, n_before: int) -> None:
    check(shown_count() == n_before, f"{what}: no toast ({shown_count() - n_before})")


def test_links(srv: Server) -> None:
    target = srv.url("site.example", "/target")
    page = srv.url("other.example", f"/links?blank={target}&same={target}")
    open_page(page)

    # Cmd+click: a background tab (browser.tabs.loadInBackground = true by default).
    n, tabs = shown_count(), tab_count()
    click_link("#same", "meta")
    wait_for(f"return {ALL_TABS}.length === {tabs + 1} ? 1 : 0", "Cmd+click: a new tab")
    st = expect_toast("Cmd+click", "created", n, tabs + 1, page)
    check(st["opacity"] > 0.5, f"toast visible (opacity {st['opacity']})")
    ff("shot", str(SHOTS / "new-tab-dark.png"))
    wait_hidden()
    close_tabs(target)

    # Middle click.
    n, tabs = shown_count(), tab_count()
    chrome(async_js(MIDDLE_CLICK_JS % json.dumps(link_point("#same"))))
    wait_for(f"return {ALL_TABS}.length === {tabs + 1} ? 1 : 0", "middle click: a new tab")
    expect_toast("middle click", "created", n, tabs + 1, page)
    close_tabs(target)

    # Context menu "Open Link in New Tab".
    n, tabs = shown_count(), tab_count()
    res = chrome_json(async_js(CONTEXT_MENU_JS % json.dumps(link_point("#same"))))
    check(res.get("opened") and res.get("visible"), f"context menu with Open Link in New Tab: {res}")
    wait_for(f"return {ALL_TABS}.length === {tabs + 1} ? 1 : 0", "context menu: a new tab")
    expect_toast("context menu", "created", n, tabs + 1, page)

    # Tab dedup: the page is open now. Cmd+click again: no new tab, "Tab Already Open".
    n, tabs = shown_count(), tab_count()
    chrome("arcTabDedup.last = null; return 1")
    click_link("#same", "meta")
    wait_for("return arcTabDedup.last?.how === 'addTab' ? 1 : 0", "dedup")
    expect_toast("Cmd+click, the page is open (dedup)", "existing", n, tabs, page)
    ff("shot", str(SHOTS / "already-open-dark.png"))
    close_tabs(target)

    # Cmd+Shift+click: a foreground tab. No toast.
    n, tabs = shown_count(), tab_count()
    click_link("#same", "meta", "shift")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(target)} ? 1 : 0", "foreground"
    )
    expect_none("Cmd+Shift+click (foreground)", n)
    close_tabs(target)
    select(page)

    # target=_blank: a foreground tab. No toast.
    n = shown_count()
    click_link("#blank")
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(target)} ? 1 : 0", "_blank")
    expect_none("target=_blank", n)

    # Undo Close Tab (session restore of a tab). No toast.
    n = shown_count()
    close_tabs(target)
    chrome("SessionStore.undoCloseTab(window, 0); return 1")
    wait_for(
        f"return {ALL_TABS}.some((t) => t.linkedBrowser.currentURI.spec === {json.dumps(target)}) ? 1 : 0",
        "undo close tab",
    )
    expect_none("Undo Close Tab", n)
    close_tabs(target)
    select(page)

    # A plain click: the tab navigates. No toast.
    n = shown_count()
    click_link("#same")
    wait_for(
        f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(target)} ? 1 : 0", "plain click"
    )
    expect_none("plain click", n)


def test_not_links(srv: Server) -> None:
    url = srv.url("site.example", "/typed")
    # The Cmd+T box with a typed URL (real keys): Firefox opens a foreground tab.
    n = shown_count()
    ff("steps", "key Cmd+T", f"type {url}", "key Enter")
    wait_for(f"return gBrowser.selectedBrowser.currentURI.spec === {json.dumps(url)} ? 1 : 0", "Cmd+T")
    expect_none("Cmd+T + URL", n)

    # Tabs that our code opens: arc* options (import, live folders, Essentials), lazy tabs. Also with the page
    # principal and inBackground, like a link.
    n = shown_count()
    chrome(
        "const p = gBrowser.selectedBrowser.contentPrincipal;"
        f" gBrowser.addTab({json.dumps(url + '?a')}, {{ inBackground: true, triggeringPrincipal: p,"
        " originPrincipal: p, arcSkipRoute: true });"
        f" gBrowser.addTrustedTab({json.dumps(url + '?b')}, {{ inBackground: true, createLazyBrowser: true,"
        " lazyTabTitle: 'b' }); return 1"
    )
    expect_none("our tabs (arc* options, lazy)", n)
    # A bookmark or history item in a background tab: openLinkIn without originPrincipal.
    n = shown_count()
    chrome(f"openTrustedLinkIn({json.dumps(url + '?c')}, 'tab', {{ inBackground: true }}); return 1")
    expect_none("bookmark in a background tab (no originPrincipal)", n)


def test_pref_off(srv: Server) -> None:
    target = srv.url("site.example", "/off")
    page = srv.url("other.example", f"/off-links?same={target}")
    open_page(page)
    chrome('Services.prefs.setBoolPref("arc.toast.newTab", false); return 1')
    try:
        n, tabs = shown_count(), tab_count()
        click_link("#same", "meta")
        wait_for(f"return {ALL_TABS}.length === {tabs + 1} ? 1 : 0", "pref off: a new tab")
        expect_none("pref arc.toast.newTab = false", n)
    finally:
        chrome('Services.prefs.clearUserPref("arc.toast.newTab"); return 1')


def test_arc_layout_light_and_motion(srv: Server) -> None:
    chrome(
        'Services.prefs.setBoolPref("sidebar.verticalTabs", true);'
        ' Services.prefs.setIntPref("ui.systemUsesDarkTheme", 0); return 1'
    )
    wait_for('return document.documentElement.hasAttribute("arc-sidebar") ? 1 : 0', "Arc layout")
    target = srv.url("site.example", "/arc")
    page = srv.url("other.example", f"/arc-links?same={target}")
    open_page(page)
    n, tabs = shown_count(), tab_count()
    click_link("#same", "meta")
    wait_for(f"return {ALL_TABS}.length === {tabs + 1} ? 1 : 0", "Arc layout: a new tab")
    st = expect_toast("Arc layout", "created", n, tabs + 1, page)
    check(st["transition"] != "0s", f"transition with normal motion: {st['transition']}")
    ff("shot", str(SHOTS / "new-tab-light-arc.png"))
    wait_hidden()

    close_tabs(target)
    select(page)
    chrome('Services.prefs.setIntPref("ui.prefersReducedMotion", 1); return 1')
    try:
        n, tabs = shown_count(), tab_count()
        click_link("#same", "meta")
        wait_for(f"return {ALL_TABS}.length === {tabs + 1} ? 1 : 0", "reduced motion: a new tab")
        st = expect_toast("reduced motion", "created", n, tabs + 1, page)
        check(st["transition"] == "0s", f"reduced motion: no transition ({st['transition']})")
    finally:
        chrome('Services.prefs.clearUserPref("ui.prefersReducedMotion"); return 1')


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = Server()
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        chrome(
            f'Services.prefs.setStringPref("network.dns.localDomains", {json.dumps(",".join(HOSTS))});'
            ' Services.prefs.setIntPref("ui.systemUsesDarkTheme", 1); return 1'
        )
        loaded = chrome("window.arcLoaderFiles")
        need = ["arc-tab-toast.uc.js", "arc-tab-toast.uc.css", "arc-toast.uc.css"]
        check(all(f in loaded for f in need), f"loader: {loaded}")
        check(chrome("return Services.prefs.getBoolPref('arc.toast.newTab', true)"), "pref default: on")
        test_links(srv)
        test_not_links(srv)
        test_pref_off(srv)
        test_arc_layout_light_and_motion(srv)
        print("PASS")
    finally:
        ff("stop")
        srv.stop()


if __name__ == "__main__":
    main()
