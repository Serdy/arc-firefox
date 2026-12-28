#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["selenium>=4.20"]
# ///
"""End-to-end test of the Arc window look (chrome/arc/arc-sidebar.uc.js and .uc.css).

Runs only on the Firefox copy in .ff-app/Firefox.app (`ff app-copy`) and a fresh throwaway profile.
Installs the chrome layer with `ff install-chrome`, then checks:

- vertical tabs on (set at runtime, like the user does in Settings),
- the toolbar row order: sidebar button, back, forward, reload,
- the top toolbar row is gone: the toolbox sits on top of the sidebar, the page starts at the top,
  the normal urlbar is off screen, extra toolbar buttons are hidden, the extensions button is in the sidebar,
- the page is a rounded card,
- the Firefox tool buttons and the "Customize sidebar" gear at the bottom of the sidebar are hidden,
  the space row is at the bottom, Cmd+B and Cmd+Shift+H still open the sidebar panels,
  and without the layout the tools show,
- the URL pill shows the host, and a click opens the floating box for the current tab (Cmd+L),
- "+ New Tab" opens the floating box for a new tab (Cmd+T) and adds no tab,
- F6 (Firefox focuses the hidden urlbar) opens the floating box,
- back and forward work and the pill follows,
- auto-hide (pref arc.sidebar.autohide): the sidebar button, Cmd+S and Ctrl+Z hide the sidebar fully,
  the page card fills the window, the mouse at x=1 slides the sidebar in over the page (the page does not
  resize), it hides 300 ms after the mouse leaves, it stays while the Cmd+T box or a menu is open,
  a single fast jump to x=0, a jump to outside the window and a window exit on the left show it,
  a native collapse never shows the icon strip, and the state survives a restart.

Screenshots of the full window, dark and light, on a page and on about:newtab, and of each
auto-hide state: shots/arc-sidebar/.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import ff as ffcli

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "shots" / "arc-sidebar"
APP = ffcli.test_app()
PAGE = "https://example.com/"
PAGE2 = "https://www.iana.org/help/example-domains"

LAYOUT_JS = """
const rect = (sel) => {
  const el = document.querySelector(sel);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { x: r.x, y: r.y, w: r.width, h: r.height, display: getComputedStyle(el).display };
};
return JSON.stringify({
  layout: document.documentElement.hasAttribute("arc-sidebar"),
  toolbox: rect("#navigator-toolbox"),
  navbar: rect("#nav-bar"),
  sidebar: rect("sidebar-main"),
  tabbox: rect("#tabbrowser-tabbox"),
  urlbar: rect("#urlbar-container"),
  pill: rect("#arc-url-pill"),
  ext: rect("#unified-extensions-button"),
  back: rect("#back-button"),
  row: ["#sidebar-button", "#back-button", "#forward-button", "#reload-button"].map((s) => {
    const r = document.querySelector(s)?.getBoundingClientRect();
    return r && r.width > 0 && r.y < 60 ? Math.round(r.x) : null;
  }),
  fxa: rect("#fxa-toolbar-menu-button"),
  alltabs: rect("#alltabs-button"),
  radius: getComputedStyle(document.getElementById("tabbrowser-tabbox")).borderTopLeftRadius,
  pillText: document.getElementById("arc-url-pill-label")?.value,
});
"""

STATE_JS = (
    "return JSON.stringify({mode: arcFloatingUrlbar.mode(), focused: gURLBar.focused, value: gURLBar.value,"
    " tabs: gBrowser.tabs.length, url: gBrowser.currentURI.spec,"
    " backX: document.getElementById('back-button').getBoundingClientRect().x,"
    " pill: document.getElementById('arc-url-pill-label').value})"
)


def ff(*args: str) -> str:
    return ffcli.run(*args)


def ff_json(*args: str):
    return json.loads(ff(*args))


def last_json(out: str):
    """The last JSON value printed by `ff steps` (eval-chrome prints a JSON string)."""
    line = [ln for ln in out.splitlines() if ln.startswith('"{')][-1]
    return json.loads(json.loads(line))


def check(cond: bool, msg: str) -> None:
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def layout() -> dict:
    return json.loads(ff_json("eval-chrome", LAYOUT_JS))


def state_after(*steps: str) -> dict:
    return last_json(ff("steps", *steps, f"eval-chrome {json.dumps(STATE_JS)}", "key Escape"))


AUTOHIDE_JS = """
const r = (id) => document.getElementById(id).getBoundingClientRect();
const root = document.documentElement;
return JSON.stringify({
  layout: root.hasAttribute("arc-sidebar"),
  autohide: root.hasAttribute("arc-autohide"),
  peek: root.hasAttribute("arc-sidebar-peek"),
  pref: Services.prefs.getBoolPref("arc.sidebar.autohide", false),
  expanded: document.querySelector("sidebar-main").hasAttribute("expanded"),
  sidebar: (({ x, right, width }) => ({ x, right, w: width }))(r("sidebar-container")),
  toolboxRight: r("navigator-toolbox").right,
  page: (({ x, y, width }) => ({ x, y, w: width }))(r("tabbrowser-tabbox")),
  win: root.clientWidth,
  floating: root.hasAttribute("arc-floating-urlbar"),
  box: (({ x, width }) => ({ x, w: width }))(r("urlbar")),
  boxVisible: getComputedStyle(document.getElementById("urlbar")).visibility === "visible",
});
"""
AUTOHIDE_STEP = "eval-chrome " + shlex.quote(" ".join(AUTOHIDE_JS.split()))


def autohide_state() -> dict:
    return json.loads(ff_json("eval-chrome", AUTOHIDE_JS))


def autohide_steps(*steps: str) -> list[dict]:
    """Run steps in one session. Each AUTOHIDE_STEP in them adds one state to the result."""
    out = ff("steps", *steps)
    return [json.loads(json.loads(ln)) for ln in out.splitlines() if ln.startswith('"{')]


def check_hidden(st: dict, what: str) -> None:
    check(st["autohide"] and not st["peek"], f"{what}: auto-hide on, sidebar not shown")
    check(st["sidebar"]["right"] <= 0 and st["toolboxRight"] <= 0, f"{what}: sidebar and toolbar off screen")
    check(st["page"]["y"] <= 12, f"{what}: no toolbar row on top, page y={st['page']['y']}")
    check(
        st["page"]["x"] <= 10 and st["page"]["w"] >= st["win"] - 20,
        f"{what}: page card fills the window: {st['page']}",
    )


def check_docked(st: dict, what: str) -> None:
    check(
        st["layout"] and not st["autohide"] and st["expanded"] and st["sidebar"]["x"] == 0,
        f"{what}: expanded Arc layout",
    )
    check(st["page"]["x"] >= st["sidebar"]["w"] - 1, f"{what}: page is right of the sidebar")


def check_box_centred(st: dict, what: str) -> None:
    box = st["box"]
    centred = abs(box["x"] + box["w"] / 2 - st["win"] / 2) < 2
    check(st["floating"] and st["boxVisible"] and centred, f"{what}: box open, visible, centred: {box}")


# One synthetic mouse event straight from the page middle to x. No events in between, like a fast
# real move. x < 0 is outside the window: Gecko hit-tests it to the root element.
JUMP_JS = """
const x = %s;
arcSidebar.hide();
synthesizeMouseEvent("mousemove", 700, 400, {}, { isDOMEventSynthesized: false });
synthesizeMouseEvent("mousemove", x, 400, {}, { isDOMEventSynthesized: false });
return new Promise((r) => setTimeout(() => r(arcSidebar.peeking()), 400));
"""

# A real exit from the window gives only a mouseout with relatedTarget null on the last element.
# sendNativeMouseEvent does not reach Firefox on this host, so the test dispatches that mouseout.
EXIT_JS = """
const x = %s;
arcSidebar.hide();
synthesizeMouseEvent("mousemove", 700, 400, {}, { isDOMEventSynthesized: false });
const init = { bubbles: true, clientX: x, clientY: 400, relatedTarget: null };
gBrowser.selectedBrowser.dispatchEvent(new MouseEvent("mouseout", init));
return new Promise((r) => setTimeout(() => r(arcSidebar.peeking()), 400));
"""

HIT_JS = """
const edge = document.getElementById("arc-sidebar-edge").getBoundingClientRect();
const card = document.getElementById("tabbrowser-tabbox").getBoundingClientRect();
return JSON.stringify({ edge: edge.width, overlap: Math.max(0, edge.right - card.left) });
"""


def peeks(js: str) -> bool:
    return ff_json("eval-chrome", js)


def test_fast_jump() -> None:
    """Fast moves to the left edge: no event on the way, maybe the last one outside the window."""
    hit = json.loads(ff_json("eval-chrome", HIT_JS))
    check(8 <= hit["edge"] <= 12, f"hot zone is 8-12px wide: {hit['edge']}")
    check(hit["overlap"] <= 2, f"hot zone covers at most 2px of the page card: {hit['overlap']}")
    for x in (0, 5, -10):
        check(peeks(JUMP_JS % x) is True, f"one jump from the page middle to x={x} shows the sidebar")
    check(peeks(JUMP_JS % 40) is False, "one jump to x=40 (page) does not show the sidebar")
    check(peeks(EXIT_JS % -3) is True, "the mouse leaves the window on the left: sidebar shows")
    check(peeks(EXIT_JS % 1400) is False, "the mouse leaves the window on the right: no sidebar")
    (jump,) = autohide_steps(
        "move 700 400", "move 0 400", "sleep 0.4", AUTOHIDE_STEP, "move 700 400", "sleep 0.5"
    )
    check(jump["peek"], "WebDriver: one pointer move from x=700 to x=0 shows the sidebar")
    check_hidden(autohide_state(), "after the fast-jump checks")


def test_autohide() -> None:
    ff("open", PAGE)
    ff("click", "#sidebar-button")
    ff("sleep", "0.5")
    st = autohide_state()
    check(st["pref"], "sidebar button turns on arc.sidebar.autohide")
    check_hidden(st, "sidebar button")
    hidden_page = st["page"]
    ff("shot", str(SHOTS / "autohide-hidden.png"))

    # The mouse at the left edge slides the sidebar in over the page.
    peek, early, late = autohide_steps(
        "move 600 400",
        "move 1 400",
        "sleep 0.4",
        AUTOHIDE_STEP,
        f"shot {SHOTS / 'autohide-peek.png'}",
        "move 120 300",
        "move 700 400",
        "sleep 0.1",
        AUTOHIDE_STEP,
        "sleep 0.5",
        AUTOHIDE_STEP,
    )
    check(peek["peek"] and peek["sidebar"]["x"] == 0, f"mouse at x=1 shows the sidebar: {peek['sidebar']}")
    check(peek["toolboxRight"] > 100, "the toolbar row (window buttons, back, reload) shows with it")
    check(peek["page"] == hidden_page, f"page does not resize under the overlay: {peek['page']}")
    check(early["peek"], "100 ms after the mouse leaves: still shown (hide delay)")
    check_hidden(late, "600 ms after the mouse leaves")

    test_fast_jump()

    # The Cmd+T box keeps it open. Closing the box lets it hide.
    box, box_closed = autohide_steps(
        "move 1 400",
        "sleep 0.3",
        "move 120 300",
        "key Cmd+T",
        "sleep 0.3",
        "move 700 400",
        "sleep 0.6",
        AUTOHIDE_STEP,
        f"shot {SHOTS / 'autohide-cmd-t.png'}",
        "key Escape",
        "sleep 0.6",
        AUTOHIDE_STEP,
    )
    check(box["peek"] and box["toolboxRight"] > 100, "sidebar and toolbar stay while the Cmd+T box is open")
    check_box_centred(box, "Cmd+T over the sidebar")
    check(not box_closed["floating"] and not box_closed["peek"], "sidebar hides after the box closes")

    # Cmd+T with the sidebar hidden: the box shows, the sidebar stays hidden.
    (box_hidden,) = autohide_steps(
        "move 700 400",
        "key Cmd+T",
        "sleep 0.4",
        AUTOHIDE_STEP,
        f"shot {SHOTS / 'autohide-cmd-t-hidden.png'}",
        "key Escape",
    )
    check(not box_hidden["peek"], "Cmd+T with the sidebar hidden: sidebar stays hidden")
    check_box_centred(box_hidden, "Cmd+T with the sidebar hidden")

    # A menu opened from the sidebar keeps it open.
    open_menu = (
        'eval-chrome \'document.getElementById("tabContextMenu")'
        '.openPopup(gBrowser.selectedTab, "after_start"); return 1\''
    )
    close_menu = "eval-chrome 'document.getElementById(\"tabContextMenu\").hidePopup(); return 1'"
    menu, menu_closed = autohide_steps(
        "move 1 400",
        "sleep 0.3",
        "move 120 300",
        open_menu,
        "sleep 0.3",
        "move 700 400",
        "sleep 0.6",
        AUTOHIDE_STEP,
        close_menu,
        # An open menu gets all mouse events, so the sidebar keeps :hover. The next move reaches the page.
        "move 710 400",
        "sleep 0.6",
        AUTOHIDE_STEP,
    )
    check(menu["peek"], "sidebar stays while the tab context menu is open")
    check(not menu_closed["peek"], "sidebar hides after the menu closes")

    # The sidebar button in the overlay docks the sidebar again.
    (docked,) = autohide_steps("move 1 400", "sleep 0.3", "click #sidebar-button", "sleep 0.5", AUTOHIDE_STEP)
    check(not docked["pref"], "sidebar button in the overlay turns auto-hide off")
    check_docked(docked, "toggle back")

    # Cmd+S and Ctrl+Z toggle too.
    st = autohide_steps("key Cmd+S", "sleep 0.4", AUTOHIDE_STEP, "key Cmd+S", "sleep 0.4", AUTOHIDE_STEP)
    check_hidden(st[0], "Cmd+S")
    check_docked(st[1], "Cmd+S again")
    st = autohide_steps("key Ctrl+Z", "sleep 0.4", AUTOHIDE_STEP, "key Ctrl+Z", "sleep 0.4", AUTOHIDE_STEP)
    check_hidden(st[0], "Ctrl+Z")
    check_docked(st[1], "Ctrl+Z again")

    # Another path collapses the launcher: no icon strip, auto-hide instead.
    ff("eval-chrome", "SidebarController._state.launcherExpanded = false; return 1")
    ff("sleep", "0.5")
    check_hidden(autohide_state(), "native collapse")
    check(autohide_state()["expanded"], "native collapse: the sidebar is expanded again (no icon strip)")
    ff("shot", str(SHOTS / "autohide-after-collapse.png"))

    # The state survives a restart.
    ff("stop")
    ff("start")
    ff("open", PAGE)
    ff("sleep", "0.5")
    check_hidden(autohide_state(), "after restart")
    ff("key", "Cmd+S")
    ff("sleep", "0.4")
    check_docked(autohide_state(), "Cmd+S after restart")
    ff("shot", str(SHOTS / "autohide-docked.png"))


TOOLS_JS = """
const main = document.querySelector("sidebar-main");
const sr = main.shadowRoot;
const shown = (el) => !!el && getComputedStyle(el).display !== "none" && el.getBoundingClientRect().width > 0;
const tools = [...sr.querySelectorAll(".buttons-wrapper moz-button")];
const bar = document.getElementById("arc-spaces-bar")?.getBoundingClientRect();
return JSON.stringify({
  attr: main.hasAttribute("arc-hide-tools"),
  tools: tools.length,
  shownTools: tools.filter(shown).map((b) => b.getAttribute("view") ?? b.className),
  gear: !!sr.querySelector('moz-button[view="viewCustomizeSidebar"]'),
  splitter: shown(sr.querySelector("#sidebar-tools-and-extensions-splitter")),
  barGap: bar ? main.getBoundingClientRect().bottom - bar.bottom : null,
  panel: SidebarController.isOpen ? SidebarController.currentID : null,
});
"""


def tools_state() -> dict:
    return json.loads(ff_json("eval-chrome", TOOLS_JS))


def test_sidebar_tools() -> None:
    st = tools_state()
    check(
        st["attr"] and st["tools"] > 0 and st["gear"], f"sidebar-main has the tool buttons and the gear: {st}"
    )
    check(not st["shownTools"] and not st["splitter"], f"tool buttons and gear are hidden: {st}")
    check(st["barGap"] is not None and st["barGap"] < 12, f"the space row is at the sidebar bottom: {st}")
    ff("shot", str(SHOTS / "sidebar-bottom.png"))
    for keys, view in (("Cmd+B", "viewBookmarksSidebar"), ("Cmd+Shift+H", "viewHistorySidebar")):
        ff("key", keys)
        ff("sleep", "0.5")
        st = tools_state()
        check(st["panel"] == view, f"{keys} opens the {view} panel: {st}")
        ff("eval-chrome", "SidebarController.hide(); return 1")
        ff("sleep", "0.3")
    ff("eval-chrome", 'Services.prefs.setBoolPref("sidebar.verticalTabs", false); return 1')
    ff("sleep", "1")
    st = tools_state()
    check(not st["attr"], f"without the Arc layout the tools are not hidden: {st}")
    ff("eval-chrome", 'Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
    ff("sleep", "1")
    check(tools_state()["attr"], "vertical tabs on again: the tools are hidden again")


def set_dark(dark: bool) -> None:
    ff("eval-chrome", f'Services.prefs.setIntPref("ui.systemUsesDarkTheme", {int(dark)}); return 1')
    ff("sleep", "0.5")


def main() -> None:
    if not (APP / "Contents" / "MacOS" / "firefox").exists():
        raise SystemExit(f"FAIL: {APP} not found; run `uv run harness/ff.py app-copy`")
    SHOTS.mkdir(parents=True, exist_ok=True)
    ff("stop")
    ff("start", "--fresh")
    ff("stop")
    ff("install-chrome")
    print(ff("start"))
    try:
        # Like the user: Settings > Tabs and browsing > Browser layout > Vertical tabs.
        ff("eval-chrome", 'Services.prefs.setBoolPref("sidebar.verticalTabs", true); return 1')
        ff("sleep", "1")
        loaded = ff_json("eval-chrome", "window.arcLoaderFiles")
        check("arc-sidebar.uc.js" in loaded and "arc-sidebar.uc.css" in loaded, f"loader: {loaded}")

        ff("open", PAGE)
        lay = layout()
        check(lay["layout"], "Arc layout is on ([arc-sidebar])")
        row = lay["row"]
        ordered = None not in row and row == sorted(row) and row[-1] < lay["sidebar"]["w"]
        check(ordered, f"toolbar row: sidebar, back, forward, reload in the sidebar: {row}")
        check(
            lay["toolbox"]["y"] == 0 and abs(lay["toolbox"]["w"] - lay["sidebar"]["w"]) < 1,
            f"toolbox sits on the sidebar top: {lay['toolbox']}",
        )
        check(
            lay["tabbox"]["y"] <= 12,
            f"page starts at the window top (no nav-bar row): y={lay['tabbox']['y']}",
        )
        check(lay["tabbox"]["x"] >= lay["sidebar"]["w"] - 1, "page is right of the sidebar")
        check(lay["urlbar"]["x"] + lay["urlbar"]["w"] < 0, "normal urlbar is off screen")
        check(lay["back"]["x"] < lay["sidebar"]["w"], "back button is in the sidebar")
        check(lay["fxa"] is None or lay["fxa"]["display"] == "none", "account button is hidden")
        check(lay["alltabs"] is None or lay["alltabs"]["display"] == "none", "all-tabs button is hidden")
        ext = lay["ext"]
        check(
            ext["w"] > 0 and ext["x"] + ext["w"] <= lay["sidebar"]["w"] + 1,
            "extensions button is in the sidebar",
        )
        check(
            lay["pill"]["w"] > 80 and lay["pill"]["y"] > lay["navbar"]["y"],
            "URL pill is under the toolbar row",
        )
        check(lay["radius"] == "10px", f"page card has round corners: {lay['radius']}")
        check(lay["pillText"] == "example.com", f"pill shows the host: {lay['pillText']}")
        test_sidebar_tools()

        for dark in (True, False):
            name = "dark" if dark else "light"
            set_dark(dark)
            ff("open", PAGE)
            ff("shot", str(SHOTS / f"{name}-page.png"))
            ff("open", "about:newtab")
            ff("shot", str(SHOTS / f"{name}-newtab.png"))
            check(
                layout()["pillText"] == "Search or Enter URL…",
                f"{name}: pill shows the placeholder on about:newtab",
            )
        set_dark(True)

        ff("open", PAGE)
        tabs = ff_json("eval-chrome", "gBrowser.tabs.length")
        st = state_after("click #arc-url-pill", "sleep 0.5", f"shot {SHOTS / 'pill-click.png'}")
        check(st["mode"] == "current" and st["focused"], f"pill click opens the Cmd+L box: {st}")
        check(st["value"] == "example.com", f"the box has the page URL: {st['value']}")
        check(
            0 < st["backX"] < lay["sidebar"]["w"],
            f"the toolbar row stays while the box is open: {st['backX']}",
        )

        st = state_after("click #arc-pins-newtab", "sleep 0.5", f"shot {SHOTS / 'new-tab-click.png'}")
        check(st["mode"] == "new" and st["focused"], f"+ New Tab opens the Cmd+T box: {st}")
        check(st["tabs"] == tabs, "+ New Tab adds no tab")

        st = state_after("key F6", "sleep 0.5")
        check(st["mode"] == "current", f"F6 opens the floating box: {st}")

        ff("open", PAGE2)
        st = state_after("click #back-button", "sleep 2")
        check(st["url"] == PAGE and st["pill"] == "example.com", f"back: {st['url']} / {st['pill']}")
        st = state_after("click #forward-button", "sleep 2")
        check(st["url"] == PAGE2 and st["pill"] == "iana.org", f"forward: {st['url']} / {st['pill']}")

        test_autohide()
        print("PASS")
    finally:
        ff(
            "eval-chrome",
            'Services.prefs.clearUserPref("ui.systemUsesDarkTheme");'
            ' Services.prefs.clearUserPref("arc.sidebar.autohide"); return 1',
        )
        ff("stop")


if __name__ == "__main__":
    main()
